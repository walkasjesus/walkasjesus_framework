import csv
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.management import CommandError, call_command
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from walkasjesus_app.models import Commandment, LawOfMessiahDrawing, PrimaryBibleReference, Question, Song
from walkasjesus_app.models.media_review import MediaReviewRequest, MobileMediaRemovalRequest, MobileMediaSubmission
from walkasjesus_app.views.mobile_catalog import mobile_catalog
from walkasjesus_app.views.mobile_bible import passage_texts


@override_settings(MOBILE_REVIEW_SERVICE_KEY='test-service-key', DEBUG=False)
class MobileMediaReviewTests(TestCase):
    def setUp(self):
        Commandment.objects.create(pk=1, title='Example')
        self.path = f'/api/mobile/v1/media-review/{uuid4()}/'
        self.payload = {'step_id': 1, 'title': 'Example', 'url': 'https://example.org/song',
                        'media_type': 'song', 'language': 'en'}
        self.auth = {'HTTP_AUTHORIZATION': 'Bearer test-service-key'}

    def post(self, payload, **headers):
        return self.client.post(self.path, data=json.dumps(payload), content_type='application/json', secure=True, **headers)

    def test_media_export_import_preserves_unapproved_submissions_and_published_ids(self):
        self.post(self.payload, **self.auth)
        first = MobileMediaSubmission.objects.get()
        first.review.status = MediaReviewRequest.STATUS_REJECTED
        first.review.save(update_fields=['status'])
        self.path = f'/api/mobile/v1/media-review/{uuid4()}/'
        self.post(self.payload, **self.auth)
        second = MobileMediaSubmission.objects.exclude(pk=first.pk).get()
        published = LawOfMessiahDrawing.objects.create(
            commandment_id=1, title='Published', url='https://example.org/published',
            media_type='song', language='en', is_public=True,
        )
        review = MediaReviewRequest.objects.create(resource_id=published.pk, status=MediaReviewRequest.STATUS_APPROVED)
        MobileMediaSubmission.objects.create(submission_id=uuid4(), review=review, payload={})
        private = LawOfMessiahDrawing.objects.create(
            commandment_id=1, title='Private curated', url='https://example.org/private',
            media_type='song', language='en', is_public=False,
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            output = path.with_suffix('.yaml')
            call_command('export_media', str(path), yaml_destination=output)
            with path.open(encoding='utf-8', newline='') as handle:
                exported = list(csv.DictReader(handle, delimiter=';'))
            ids = {row['media_id'] for row in exported}
            self.assertEqual(ids, {str(published.public_id), str(private.public_id)})
            self.assertNotIn(str(first.review.resource.public_id), output.read_text(encoding='utf-8'))
            call_command('import_media', str(path))
            self.assertEqual(MobileMediaSubmission.objects.count(), 3)
            self.assertEqual(MediaReviewRequest.objects.count(), 3)
            self.assertTrue(LawOfMessiahDrawing.objects.filter(pk=second.review.resource_id).exists())
            path.write_text(
                path.read_text(encoding='utf-8').replace(str(published.public_id), str(first.review.resource.public_id)),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(CommandError, 'unapproved app submission'):
                call_command('import_media', str(path))
            published.refresh_from_db()
            self.assertIn(str(published.public_id), ids)

    def test_sync_ignores_unapproved_submissions_without_merging_them(self):
        self.post(self.payload, **self.auth)
        self.path = f'/api/mobile/v1/media-review/{uuid4()}/'
        self.post(self.payload, **self.auth)
        Song.objects.create(commandment_id=1, title=self.payload['title'], url=self.payload['url'],
                            language='en', is_public=False)
        call_command('sync_media_resources')
        self.assertEqual(MobileMediaSubmission.objects.count(), 2)
        self.assertEqual(LawOfMessiahDrawing.objects.filter(title=self.payload['title']).count(), 3)
        call_command('sync_media_resources')
        self.assertEqual(LawOfMessiahDrawing.objects.filter(title=self.payload['title']).count(), 3)

    def test_export_still_rejects_duplicate_curated_media_without_writing(self):
        for description in ('First\r\nsecond', 'First\nsecond'):
            LawOfMessiahDrawing.objects.create(commandment_id=1, title='Duplicate',
                                               url='https://example.org/duplicate', media_type='song',
                                               description=description)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            path.write_text('existing data', encoding='utf-8')
            with self.assertRaisesRegex(CommandError, 'Duplicate media records.*Duplicate'):
                call_command('export_media', str(path))
            self.assertEqual(path.read_text(encoding='utf-8'), 'existing data')

    def test_media_export_preserves_order_for_multiline_descriptions(self):
        for title, description in (('Z', 'First\r\nsecond'), ('A', 'Other')):
            LawOfMessiahDrawing.objects.create(commandment_id=1, title=title, description=description,
                                               url=f'https://example.org/{title}', media_type='song')
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            call_command('export_media', str(path))
            with path.open(encoding='utf-8', newline='') as handle:
                reader = csv.DictReader(handle, delimiter=';')
                columns, rows = reader.fieldnames, list(reader)
            with path.open('w', encoding='utf-8', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=columns, delimiter=';')
                writer.writeheader()
                writer.writerows(reversed(rows))
            call_command('export_media', str(path))
            with path.open(encoding='utf-8', newline='') as handle:
                self.assertEqual([row['media_title'] for row in csv.DictReader(handle, delimiter=';')], ['Z', 'A'])
            first = path.read_bytes()
            call_command('export_media', str(path))
            self.assertEqual(path.read_bytes(), first)

    def test_roundtrip_preserves_equivalent_nulls_newlines_and_original_url(self):
        media = LawOfMessiahDrawing.objects.create(
            commandment_id=1, title='Existing', media_type='song',
            url='https://www.youtube.com/watch?v=4Jn5Yz1m1sc',
        )
        original_url = 'https://www.youtube.com/watch?v=4Jn5Yz1m1sc'
        LawOfMessiahDrawing.objects.filter(pk=media.pk).update(
            url=original_url, img_url=None, description='First\r\nsecond',
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            call_command('export_media', str(path))
            first = path.read_bytes()
            call_command('import_media', str(path))
            media.refresh_from_db()
            self.assertEqual((media.url, media.img_url, media.description),
                             (original_url, None, 'First\r\nsecond'))
            call_command('export_media', str(path))
            self.assertEqual(path.read_bytes(), first)

    def test_authentication_and_validation_fail_closed(self):
        self.assertEqual(self.post(self.payload).status_code, 401)
        self.assertEqual(self.post({**self.payload, 'group': 'private'}, **self.auth).status_code, 400)
        for field, value in (('step_id', 78), ('url', 'https://user:pass@example.org/'),
                             ('media_type', 'drawing'), ('language', 'unknown')):
            with self.subTest(field=field):
                self.assertEqual(self.post({**self.payload, field: value}, **self.auth).status_code, 400)
        self.assertFalse(MobileMediaSubmission.objects.exists())
        with override_settings(MOBILE_REVIEW_SERVICE_KEY=''):
            self.assertEqual(self.post(self.payload, **self.auth).status_code, 503)

    def test_idempotent_private_submission_and_review_status(self):
        self.assertEqual(self.post(self.payload, **self.auth).json()['status'], 'pending')
        self.assertEqual(self.post(self.payload, **self.auth).json()['status'], 'pending')
        self.assertEqual(self.post({**self.payload, 'title': 'Changed'}, **self.auth).status_code, 409)
        self.assertEqual(MobileMediaSubmission.objects.count(), 1)
        review = MediaReviewRequest.objects.get()
        self.assertFalse(review.resource.is_public)
        review.status = 'rejected'
        review.rejection_reason = 'too_many_resources'
        review.review_notes = 'Internal reviewer note'
        review.save(update_fields=['status', 'rejection_reason', 'review_notes'])
        response = self.client.get(self.path, secure=True, **self.auth)
        self.assertEqual(response.json(), {'status': 'rejected', 'rejection_reason': 'too_many_resources',
                                           'removal_requested': False, 'is_public': False,
                                           'applicant_feedback': '', 'published_step_id': None})
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        review.status = 'approved'
        review.applicant_feedback = 'Moved to a more suitable step.'
        review.resource.commandment = Commandment.objects.create(pk=2, title='Another step')
        review.resource.save(update_fields=['commandment'])
        review.save(update_fields=['status', 'applicant_feedback'])
        response = self.client.get(self.path, secure=True, **self.auth)
        self.assertEqual(response.json()['applicant_feedback'], 'Moved to a more suitable step.')
        self.assertEqual(response.json()['published_step_id'], 2)
        self.assertNotIn('Internal reviewer note', response.content.decode())

    def test_shorts_can_be_submitted_for_review(self):
        response = self.post({**self.payload, 'media_type': 'shorts',
                              'url': 'https://www.youtube.com/shorts/11kJeSU_jJg'}, **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MediaReviewRequest.objects.get().resource.media_type, 'shorts')
        self.assertFalse(MediaReviewRequest.objects.get().resource.is_public)

    def test_optional_source_author_is_preserved_and_retries_remain_idempotent(self):
        payload = {**self.payload, 'author': 'Fictional creator'}
        self.assertEqual(self.post(payload, **self.auth).status_code, 200)
        self.assertEqual(self.post(payload, **self.auth).status_code, 200)
        submission = MobileMediaSubmission.objects.get()
        self.assertEqual(submission.review.resource.author, 'Fictional creator')
        self.assertEqual(submission.payload, payload)
        self.assertFalse(submission.review.resource.is_public)
        self.assertEqual(self.post({**payload, 'author': 'Other creator'}, **self.auth).status_code, 409)

    def test_source_author_validation_and_legacy_empty_author_retries(self):
        for author in (None, 42, 'a' * 65):
            self.assertEqual(self.post({**self.payload, 'author': author}, **self.auth).status_code, 400)
        self.assertEqual(self.post(self.payload, **self.auth).status_code, 200)
        self.assertEqual(self.post({**self.payload, 'author': ''}, **self.auth).status_code, 200)
        self.assertEqual(MobileMediaSubmission.objects.count(), 1)

    def test_shorts_review_rejects_non_shorts_links(self):
        response = self.post({**self.payload, 'media_type': 'shorts',
                              'url': 'https://www.youtube.com/watch?v=11kJeSU_jJg'}, **self.auth)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MobileMediaSubmission.objects.exists())

    def test_removal_requires_review_and_is_idempotent_until_handled(self):
        self.post(self.payload, **self.auth)
        removal_path = self.path + 'removal/'
        self.assertEqual(self.client.post(removal_path, secure=True).status_code, 401)
        self.assertEqual(self.client.post(removal_path, secure=True, **self.auth).status_code, 409)
        reviewer = get_user_model().objects.create_superuser(username='reviewer', password='test-password')
        review = MediaReviewRequest.objects.get()
        review.approve(reviewer)
        response = self.client.post(removal_path, secure=True, **self.auth)
        self.assertTrue(response.json()['removal_requested'])
        self.assertTrue(self.client.post(removal_path, secure=True, **self.auth).json()['removal_requested'])
        self.assertEqual(MobileMediaRemovalRequest.objects.count(), 1)
        review.resource.refresh_from_db()
        self.assertTrue(review.resource.is_public)
        self.client.force_login(reviewer)
        dashboard = reverse('admin:media_review_dashboard')
        self.assertContains(self.client.get(dashboard, secure=True), 'Example')
        removal = MobileMediaRemovalRequest.objects.get()
        self.client.post(dashboard, {'action': 'resolve_removal', 'removal_id': removal.pk}, secure=True)
        removal.refresh_from_db()
        self.assertIsNotNone(removal.resolved_at)
        self.assertEqual(removal.resolved_by, reviewer)
        self.assertFalse(self.client.get(self.path, secure=True, **self.auth).json()['removal_requested'])
        self.assertTrue(self.client.post(removal_path, secure=True, **self.auth).json()['removal_requested'])
        self.assertEqual(MobileMediaRemovalRequest.objects.count(), 2)
        review.resource.is_public = False
        review.resource.save(update_fields=['is_public'])
        self.assertFalse(self.client.get(self.path, secure=True, **self.auth).json()['is_public'])
        self.assertEqual(self.client.post(removal_path, secure=True, **self.auth).status_code, 409)


class MobileCatalogTests(TestCase):
    def setUp(self):
        indexes = {
            edition: {'Matthew': {(1, 1): f'{edition} text'}}
            for edition in ('asv', 'statenvertaling', 'openvertaling', 'openvertaling-parafrase')
        }
        patcher = patch('walkasjesus_app.views.mobile_catalog.catalog_bibles', return_value=indexes)
        patcher.start()
        self.addCleanup(patcher.stop)
        Commandment.objects.bulk_create([
            Commandment(id=number, title=f'Example step {number}') for number in range(1, 78)
        ])
        self.step = Commandment.objects.get(pk=1)
        Question.objects.create(commandment=self.step, text='Example question?')
        PrimaryBibleReference.objects.create(
            commandment=self.step, book='Matthew', begin_chapter=1, begin_verse=1,
        )
        LawOfMessiahDrawing.objects.bulk_create([
            LawOfMessiahDrawing(commandment=self.step, title='Public', url='https://example.org/public',
                                media_type='book', language='en', target_audience='adults', is_public=True),
            LawOfMessiahDrawing(commandment=self.step, title='Private', url='https://example.org/private',
                                media_type='book', language='en', target_audience='adults', is_public=False),
            LawOfMessiahDrawing(commandment=self.step, title='Children', url='https://example.org/children',
                                media_type='book', language='en', target_audience='kids', is_public=True),
            LawOfMessiahDrawing(commandment=self.step, title='Image', url='https://example.org/image',
                                media_type='picture', language='en', target_audience='any', is_public=True),
        ])

    def test_complete_public_versioned_catalog(self):
        response = self.client.get('/api/mobile/v1/catalog/')
        self.assertEqual(response.status_code, 200)
        catalog = response.json()
        self.assertEqual(catalog['schema_version'], 1)
        self.assertEqual([step['id'] for step in catalog['steps']], list(range(1, 78)))
        first = catalog['steps'][0]
        self.assertEqual(first['translations']['en']['title'], 'Example step 1')
        self.assertTrue(first['translations']['nl']['fallback'])
        self.assertEqual(first['questions'][0]['en']['text'], 'Example question?')
        self.assertIn('Matthew', first['references'][0]['display']['en']['text'])
        self.assertEqual(first['references'][0]['passages']['asv'], '1:1 asv text')
        self.assertEqual(first['references'][0]['source']['book'], 'Matthew')
        self.assertEqual([item['title'] for item in first['media']], ['Public'])
        self.assertEqual(first['media'][0]['id'], str(LawOfMessiahDrawing.objects.get(title='Public').public_id))
        self.assertIn('/step/1/', first['urls']['en'])
        self.assertEqual(catalog['revision'], self.client.get('/api/mobile/v1/catalog/').json()['revision'])
        self.step.title = 'Changed example'
        self.step.save(update_fields=['title'])
        self.assertNotEqual(catalog['revision'], self.client.get('/api/mobile/v1/catalog/').json()['revision'])

    def test_reviewed_question_translations_are_exported(self):
        Question.objects.create(commandment=self.step, text='Reviewed question?',
                                reviewed_translations={'en': 'Reviewed question?', 'nl': 'Beoordeelde vraag?'})
        questions = self.client.get('/api/mobile/v1/catalog/').json()['steps'][0]['questions']
        self.assertIn({'en': {'text': 'Reviewed question?', 'fallback': False},
                       'nl': {'text': 'Beoordeelde vraag?', 'fallback': False}}, questions)

    def test_public_media_author_is_exported_without_changing_identity(self):
        item = LawOfMessiahDrawing.objects.get(title='Public')
        before = self.client.get('/api/mobile/v1/catalog/').json()
        item.author = 'Example artist'
        item.save(update_fields=['author'])
        after = self.client.get('/api/mobile/v1/catalog/').json()
        medium = after['steps'][0]['media'][0]
        self.assertEqual(medium['author'], 'Example artist')
        self.assertEqual(medium['id'], str(item.public_id))
        self.assertNotEqual(before['revision'], after['revision'])
        self.assertEqual(len(after['steps'][0]['media']), 1)

    def test_public_shorts_are_available_in_the_mobile_catalog(self):
        short = LawOfMessiahDrawing.objects.create(
            commandment=self.step, title='Short', url='https://example.org/short',
            media_type='shorts', language='en', target_audience='any', is_public=True,
        )
        media = self.client.get('/api/mobile/v1/catalog/').json()['steps'][0]['media']
        self.assertTrue(any(item['type'] == 'shorts' and item['id'] == str(short.public_id) for item in media))

    def test_media_identity_survives_csv_roundtrip_and_rejects_rebinding(self):
        item = LawOfMessiahDrawing.objects.get(title='Public')
        identity = item.public_id
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            call_command('export_media', str(path))
            self.assertIn(str(item.public_id), path.read_text(encoding='utf-8'))
            call_command('import_media', str(path))
            item.refresh_from_db()
            self.assertIn(str(item.public_id), path.read_text(encoding='utf-8'))
            replacement = 'abcdefghij' if item.public_id != 'abcdefghij' else '0123456789'
            path.write_text(path.read_text(encoding='utf-8').replace(item.public_id, replacement), encoding='utf-8')
            with self.assertRaises(CommandError):
                call_command('import_media', str(path))
            item.refresh_from_db()
            self.assertEqual(item.public_id, identity)

    def test_import_restores_identity_and_updates_changed_metadata(self):
        item = LawOfMessiahDrawing.objects.get(title='Public')
        identity = item.public_id
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            call_command('export_media', str(path))
            item.delete()
            call_command('import_media', str(path))
            self.assertEqual(LawOfMessiahDrawing.objects.get(title='Public').public_id, identity)
            path.write_text(path.read_text(encoding='utf-8').replace(';Public;', ';Renamed;'), encoding='utf-8')
            call_command('import_media', str(path))
            self.assertEqual(LawOfMessiahDrawing.objects.get(title='Renamed').public_id, identity)

    def test_missing_step_never_publishes_partial_catalog(self):
        Commandment.objects.filter(pk=77).delete()
        self.assertEqual(self.client.get('/api/mobile/v1/catalog/').status_code, 503)

    def test_unavailable_bible_data_fails_export(self):
        with patch('walkasjesus_app.views.mobile_catalog.catalog_bibles', side_effect=OSError('missing')):
            with self.assertLogs('walkasjesus_app.views.mobile_catalog', level='ERROR'):
                self.assertEqual(self.client.get('/api/mobile/v1/catalog/').status_code, 503)

    def test_passages_use_the_selected_edition_numbering_and_report_missing_verses(self):
        reference = PrimaryBibleReference(book='Psalms', begin_chapter=3, begin_verse=1, end_chapter=3, end_verse=2)
        indexes = {
            'asv': {'Psalms': {(3, 1): 'English first', (3, 2): 'English second'}},
            'openvertaling': {'Psalms': {(3, 1): 'Dutch heading', (3, 2): 'Dutch first'}},
            'openvertaling-parafrase': {'Psalms': {(3, 1): 'Heading'}},
            'statenvertaling': {'Psalms': {(3, 1): '', (3, 2): 'Dutch first'}},
        }
        result = passage_texts(reference, indexes)
        self.assertEqual(result['asv'], '3:1 English first\n3:2 English second')
        self.assertEqual(result['openvertaling'], '3:1 Dutch heading\n3:2 Dutch first')
        self.assertIsNone(result['openvertaling-parafrase'])
        self.assertIsNone(result['statenvertaling'])

    def test_incomplete_range_is_not_presented_as_complete(self):
        reference = PrimaryBibleReference(book='Psalms', begin_chapter=3, begin_verse=1, end_chapter=3, end_verse=3)
        indexes = {'asv': {'Psalms': {(3, 1): 'first', (3, 3): 'third'}}}
        self.assertIsNone(passage_texts(reference, indexes)['asv'])
        reference.end_chapter = 5
        reference.end_verse = 1
        indexes['asv']['Psalms'] = {(3, 1): 'first', (5, 1): 'next'}
        self.assertIsNone(passage_texts(reference, indexes)['asv'])

    def test_export_prefetches_related_data(self):
        request = RequestFactory().get('/api/mobile/v1/catalog/')
        with self.assertNumQueries(11):
            self.assertEqual(mobile_catalog(request).status_code, 200)

    def test_only_permitted_public_drawing_is_exported_with_attribution(self):
        LawOfMessiahDrawing.objects.bulk_create([
            LawOfMessiahDrawing(commandment=self.step, author='Other artist', img_url='/media/other.jpg',
                                media_type='drawing', target_audience='any', is_public=True),
            LawOfMessiahDrawing(commandment=self.step, author='Jenske Visser', img_url='/media/private.jpg',
                                media_type='drawing', target_audience='any', is_public=False),
            LawOfMessiahDrawing(commandment=self.step, author='Jenske Visser', img_url='/media/drawing.jpg',
                                media_type='drawing', target_audience='any', is_public=True),
        ])
        with patch('walkasjesus_app.views.mobile_catalog.media_file_exists', return_value=True):
            steps = self.client.get('/api/mobile/v1/catalog/').json()['steps']
        drawing = LawOfMessiahDrawing.objects.get(img_url='/media/drawing.jpg')
        self.assertEqual(steps[0]['drawing'], {
            'url': f'http://testserver/api/mobile/v1/drawings/{drawing.pk}/', 'author': 'Jenske Visser',
        })
        self.assertIsNone(steps[1]['drawing'])

    def test_drawing_route_checks_access_before_thumbnail_redirect(self):
        drawing = LawOfMessiahDrawing.objects.create(
            commandment=self.step, author='Jenske Visser', img_url='/media/drawing.jpg',
            media_type='drawing', target_audience='any', is_public=True,
        )
        url = f'/api/mobile/v1/drawings/{drawing.pk}/'
        with patch('walkasjesus_app.views.mobile_catalog.media_file_exists', return_value=True), \
             patch.object(LawOfMessiahDrawing, 'thumbnail_url', return_value='/media/cache/drawing.jpg'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response['Location'], '/media/cache/drawing.jpg')
            self.assertEqual(response['Cache-Control'], 'no-store')
            drawing.is_public = False
            drawing.save(update_fields=['is_public'])
            self.assertEqual(self.client.get(url).status_code, 404)
        with patch('walkasjesus_app.views.mobile_catalog.media_file_exists', return_value=False):
            drawing.is_public = True
            drawing.save(update_fields=['is_public'])
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_drawing_thumbnail_is_recreated_after_cache_removal(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            image_path = Path(directory) / 'drawing.png'
            Image.new('RGB', (40, 60), 'red').save(image_path)
            drawing = LawOfMessiahDrawing.objects.create(
                commandment=self.step, author='Jenske Visser', img_url='/media/drawing.png',
                media_type='drawing', target_audience='any', is_public=True,
            )
            url = f'/api/mobile/v1/drawings/{drawing.pk}/'
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            thumbnail = Path(directory) / response['Location'].removeprefix('/media/')
            self.assertTrue(thumbnail.is_file())
            for _ in range(2):
                thumbnail.unlink()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(Path(directory) / response['Location'].removeprefix('/media/'), thumbnail)
                self.assertTrue(thumbnail.is_file())
