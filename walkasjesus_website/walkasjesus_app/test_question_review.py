import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from walkasjesus_app.models import Commandment, MobileQuestionSubmission, Question


@override_settings(MOBILE_REVIEW_SERVICE_KEY='key', DEBUG=False, LANGUAGES=[('en', 'English'), ('nl', 'Dutch')])
class QuestionReviewTests(TestCase):
    def setUp(self):
        self.step = Commandment.objects.create(pk=1, title='Example')
        self.url = f'/api/mobile/v1/question-review/{uuid4()}/'
        self.payload = {'step_id': 1, 'text': 'Een vraag?', 'language': 'nl', 'submitter_name': 'Private Name'}
        self.auth = {'HTTP_AUTHORIZATION': 'Bearer key'}

    def submit(self, payload, **headers):
        return self.client.post(self.url, json.dumps(payload), content_type='application/json', secure=True, **headers)

    def test_service_authentication_validation_and_idempotence(self):
        self.assertEqual(self.submit(self.payload).status_code, 401)
        self.assertEqual(self.submit({**self.payload, 'group': 'private'}, **self.auth).status_code, 400)
        self.assertEqual(self.submit(self.payload, **self.auth).json()['status'], 'pending')
        self.assertEqual(self.submit(self.payload, **self.auth).json()['status'], 'pending')
        self.assertEqual(self.submit({**self.payload, 'text': 'Different'}, **self.auth).status_code, 409)
        self.assertEqual(MobileQuestionSubmission.objects.count(), 1)
        self.assertFalse(Question.objects.exists())
        self.assertEqual(self.client.get(self.url, secure=True, **self.auth)['Cache-Control'], 'private, no-store')

    def test_submitter_erasure_is_authenticated_idempotent_and_does_not_change_published_questions(self):
        self.submit(self.payload, **self.auth)
        submission = MobileQuestionSubmission.objects.get()
        question = Question.objects.create(commandment=self.step, text='Reviewed question?')
        submission.question = question
        submission.status = 'approved'
        submission.save(update_fields=['question', 'status'])
        path = self.url + 'erase-submitter/'
        self.assertEqual(self.client.post(path, '{}', content_type='application/json', secure=True).status_code, 401)
        self.assertEqual(self.client.post(path, '{}', content_type='application/json', **self.auth).status_code, 403)
        for _ in range(2):
            response = self.client.post(path, '{}', content_type='application/json', secure=True, **self.auth)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'submitter_erased': True})
            self.assertEqual(response['Cache-Control'], 'private, no-store')
        submission.refresh_from_db()
        self.assertEqual(submission.payload, {**self.payload, 'submitter_name': ''})
        self.assertEqual((submission.status, submission.question_id), ('approved', question.pk))
        self.assertEqual(self.submit(self.payload, **self.auth).status_code, 410)
        self.assertTrue(Question.objects.filter(pk=question.pk).exists())

    def test_erasure_arriving_before_submission_prevents_later_name_reintroduction(self):
        response = self.client.post(
            self.url + 'erase-submitter/', '{}', content_type='application/json', secure=True, **self.auth,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.submit(self.payload, **self.auth).status_code, 410)
        self.assertFalse(MobileQuestionSubmission.objects.exists())

    def test_review_requires_permission_and_all_translations_and_never_publishes_name(self):
        self.submit(self.payload, **self.auth)
        dashboard = reverse('admin:question_review_dashboard')
        staff = get_user_model().objects.create_user(username='staff', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(dashboard).status_code, 403)
        reviewer = get_user_model().objects.create_superuser(username='reviewer', password='test')
        self.client.force_login(reviewer)
        self.assertContains(self.client.get(dashboard), 'Private Name')
        submission = MobileQuestionSubmission.objects.get()
        data = {'submission_id': submission.pk, 'action': 'approve', 'translation_en': 'A question?'}
        self.client.post(dashboard, data)
        self.assertFalse(Question.objects.exists())
        self.client.post(dashboard, {**data, 'translation_nl': 'Een vraag?'})
        question = Question.objects.get()
        submission.refresh_from_db()
        self.assertEqual(submission.status, 'approved')
        self.assertEqual(self.client.get(self.url, secure=True, **self.auth).json()['status'], 'approved')
        with translation.override('nl'):
            html = render_to_string('bible_study/_detail_questions.html', {'extra_questions': [question]})
        self.assertIn('Een vraag?', html)
        self.assertNotIn('Private Name', html)
        question.text = 'Changed?'
        question.save(update_fields=['text'])
        with translation.override('nl'):
            self.assertNotEqual(question.localized_text, 'Een vraag?')

    def test_reviewed_translation_export_import_is_idempotent_and_conflicts_are_atomic(self):
        Question.objects.create(commandment=self.step, text='Example?', reviewed_translations={'en': 'Example?', 'nl': 'Voorbeeld?'})
        output = StringIO()
        call_command('export_reviewed_questions', stdout=output)
        exported = output.getvalue()
        self.assertNotIn('Private Name', exported)
        Question.objects.all().delete()
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'questions.json'
            path.write_text(exported, encoding='utf-8')
            call_command('import_reviewed_questions', str(path), stdout=StringIO())
            call_command('import_reviewed_questions', str(path), stdout=StringIO())
            self.assertEqual(Question.objects.get().reviewed_translations['nl'], 'Voorbeeld?')
            data = json.loads(exported)
            data['questions'].insert(0, {'step_id': 1, 'text': 'Other?', 'translations': {'en': 'Other?', 'nl': 'Anders?'}})
            data['questions'][1]['translations']['nl'] = 'Conflict?'
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(CommandError):
                call_command('import_reviewed_questions', str(path), stdout=StringIO())
            self.assertEqual(Question.objects.count(), 1)
            call_command('import_reviewed_questions', str(path), update_existing=True, stdout=StringIO())
            self.assertEqual(Question.objects.get(text='Example?').reviewed_translations['nl'], 'Conflict?')
