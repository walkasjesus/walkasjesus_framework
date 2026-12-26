import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import requests
from bible_lib import BibleBooks as BibleLibBibleBooks
from bs4 import BeautifulSoup
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.core.cache import cache
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.template.loader import get_template, render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.safestring import mark_safe

from walkasjesus_app.admin import MediaResourceAdmin
from walkasjesus_app.management.commands.import_media_lessons import Command as ImportLessonMediaCommand
from walkasjesus_app.models import AbstractBibleReference, DirectBibleReference, Commandment, Lesson, LawOfMessiah, LawOfMessiahDrawing
from walkasjesus_app.models import PrimaryBibleReference, BibleBooks
from walkasjesus_app.models.bibles import (
    BibleTranslationMetaData,
    BibleTranslation,
    LocalCompleteJewishBible,
    LocalStatenvertalingBible,
)
from walkasjesus_app.models.sword_commentary import SwordCommentaryEntry, SwordCommentarySource
from walkasjesus_app.models.bible_usage import BibleTranslationUsageDaily, PageVisitDaily
from walkasjesus_app.models.law_of_messiah_media import MediaResource
from walkasjesus_app.models.commandment_media import Song
from walkasjesus_app.models.commandment import media_badge_tooltip
from walkasjesus_app.models.media_review import MediaReviewRequest
from walkasjesus_app.lib.bible_api_rate_limit import BibleApiRateLimitExceeded, consume_bible_api_quota
from walkasjesus_app.lib.ncv_links import _ncv_occurrences, ncv_strong_url
from walkasjesus_app.lib.strongs_service import (
    _candidate_payload,
    _hebrew_morphology_details,
    _related_root_words,
    _refine_kjv_assignments,
    _step_reference_to_display,
    _stepbible_rows_for_verse,
    _translate_original_glosses,
    english_alignment_payload,
    localized_original_text_payload,
    original_text_payload,
    search_result_word_study,
)
from walkasjesus_app.context_processors import cache_settings
from walkasjesus_app.lib.media_cache_version import MEDIA_CACHE_VERSION_KEY, get_media_cache_version
from walkasjesus_app.templatetags.media_extras import is_youtube_url_filter, youtube_captions_url
from walkasjesus_app.views.admin.admin_bible_usage_view import AdminBibleUsageView
from walkasjesus_app.views.admin.admin_page_usage_view import AdminPageUsageView
from walkasjesus_app.views.detail_view import (
    _allowed_media_languages,
    _allowed_target_audiences,
    _collect_shared_media_by_type,
    _filter_grouped_media_by_audience,
    _lesson_allowed_target_audiences,
)
from walkasjesus_app.views.law_of_messiah_view import (
    LawOfMessiahDetailView,
    _collect_law_media_by_type,
    _find_primary_drawing,
)
from walkasjesus_app.views.user_preferences import (
    ScripturaCommentaryProxyView,
    _append_unique_commentary,
    _translate_commentary_text,
    _translate_google_batch,
)
from walkasjesus_app.views.user_preferences import BibleTranslationsForLanguageView


class MockBibleStudyBible:
    def __init__(self, bible_id, name, language, verses_by_ref, copyright=''):
        self.id = bible_id
        self.name = name
        self.language = language
        self.copyright = copyright
        self._verses_by_ref = verses_by_ref

    def verses(self, book, start_chapter, start_verse, end_chapter, end_verse):
        return self._verses_by_ref.get((book.name, start_chapter, start_verse), '')


class BibleTranslationTestCase(TestCase):
    # Checking the exact number is not working because it can change over time.
    # This just gives an indication.
    approximate_bible_count = 100

    def _available_bible_id(self):
        disabled_ids = {
            str(item).strip()
            for item in getattr(settings, 'DISABLED_BIBLE_TRANSLATIONS', [])
            if str(item).strip()
        }
        disabled_ids.update(
            str(meta_data.bible_id).strip()
            for meta_data in BibleTranslationMetaData.objects.all()
            if str(meta_data.bible_id).strip()
        )

        for bible in BibleTranslation().all():
            bible_id = str(getattr(bible, 'id', '')).strip()
            if bible_id and bible_id not in disabled_ids:
                return bible_id

        self.fail('No non-disabled Bible translation available for this test.')

    def test_all(self):
        all_bibles = BibleTranslation().all()
        self.assertGreaterEqual(len(all_bibles), self.approximate_bible_count)

    def test_all_in_supported_languages(self):
        all_bibles = len(BibleTranslation().all())
        all_in_supported_languages = len(BibleTranslation().all_in_supported_languages())
        self.assertGreater(all_in_supported_languages, 10)
        self.assertLess(all_in_supported_languages, all_bibles)

    def test_all_in_supported_languages_excludes_database_disabled_bibles(self):
        with override_settings(DISABLED_BIBLE_TRANSLATIONS=[], FORCE_ENABLED_BIBLE_TRANSLATIONS=[]):
            target_bible = BibleTranslation().all_in_supported_languages()[0]
            self._disable(target_bible.id)
            supported_ids = {bible.id for bible in BibleTranslation().all_in_supported_languages()}

        self.assertNotIn(target_bible.id, supported_ids)

    def test_all_enabled_with_no_explicit_disabled_ones(self):
        with override_settings(DISABLED_BIBLE_TRANSLATIONS=[], FORCE_ENABLED_BIBLE_TRANSLATIONS=[]):
            all_bibles = len(BibleTranslation().all())
            all_enabled = len(BibleTranslation().all_enabled())
            self.assertEqual(all_enabled, all_bibles)

    def test_all_enabled_with_disabled_one(self):
        with override_settings(DISABLED_BIBLE_TRANSLATIONS=[], FORCE_ENABLED_BIBLE_TRANSLATIONS=[]):
            all_bibles = len(BibleTranslation().all())
            self.assertGreaterEqual(all_bibles, self.approximate_bible_count)
            target_id = self._available_bible_id()
            self._disable(target_id)
            all_enabled = len(BibleTranslation().all_enabled())
            self.assertEqual(all_enabled, all_bibles-1)

    @override_settings(DISABLED_BIBLE_TRANSLATIONS=['de4e12af7f28f599-01'])
    def test_all_enabled_respects_settings_disabled_ids(self):
        enabled_ids = {b.id for b in BibleTranslation().all_enabled()}
        self.assertNotIn('de4e12af7f28f599-01', enabled_ids)

    def test_all_disabled(self):
        with override_settings(DISABLED_BIBLE_TRANSLATIONS=[], FORCE_ENABLED_BIBLE_TRANSLATIONS=[]):
            before_count = len(BibleTranslation().all_disabled())
            target_id = self._available_bible_id()
            self._disable(target_id)
            after_count = len(BibleTranslation().all_disabled())
            self.assertEqual(before_count+1, after_count)

    def test_all_disabled_uses_loaded_bibles_without_rebuilding_factory(self):
        with override_settings(DISABLED_BIBLE_TRANSLATIONS=[], FORCE_ENABLED_BIBLE_TRANSLATIONS=[]):
            target_id = self._available_bible_id()
            self._disable(target_id)

            with patch.object(BibleTranslation._bible_factory, 'create', side_effect=AssertionError('factory create should not be called')):
                disabled_ids = {bible.id for bible in BibleTranslation().all_disabled()}

        self.assertIn(target_id, disabled_ids)

    def _disable(self, bible_id: str):
        meta_data = BibleTranslationMetaData()
        meta_data.is_enabled = False
        meta_data.bible_id = bible_id
        meta_data.save()


class TestBibleReference(TestCase):
    def test_str(self):
        """ Test the to string method works """
        reference = DirectBibleReference()
        reference.book = BibleBooks.Daniel.name
        reference.begin_chapter = 2
        reference.begin_verse = 15

        self.assertEqual('Daniel 2:15', str(reference))


class UniqueModelConstraintsTestCase(TestCase):
    def setUp(self):
        Commandment.objects.create(id=1)

    def test_single_primary_bible_reference(self):
        """ Test to see that we can only have one primary reference """
        reference1 = PrimaryBibleReference(commandment_id=1)
        reference2 = PrimaryBibleReference(commandment_id=1)

        reference1.save()
        with self.assertRaises(IntegrityError):
            reference2.save()

    def test_unique_direct_bible_references(self):
        """ Test to see if the unique constraint works"""
        reference1 = self.create_bible_reference(1, 1)
        reference2 = self.create_bible_reference(1, 2)

        reference1.save()

        self.assertIsNotNone(reference1.id)
        self.assertIsNone(reference2.id)

    def test_different_direct_bible_references(self):
        """ Test with the inverse of the unique test to see if the tests work at all. """
        reference1 = self.create_bible_reference(1, 1)
        reference2 = self.create_bible_reference(1, 2)

        reference1.save()
        reference2.save()

        self.assertIsNotNone(reference1.id)
        self.assertIsNotNone(reference2.id)

    def create_bible_reference(self, chapter, verse):
        bible_ref = DirectBibleReference(commandment_id=1)
        bible_ref.book = BibleBooks.John
        bible_ref.start_chapter = chapter
        bible_ref.start_verse = verse
        bible_ref.end_chapter = chapter
        bible_ref.end_verse = verse
        return bible_ref


class MediaBadgeTranslationTestCase(SimpleTestCase):
    def test_badge_uses_translated_singular_and_plural_labels(self):
        with translation.override('nl'):
            self.assertEqual(media_badge_tooltip('movie', 1), '1 bron gevonden: Film')
            self.assertEqual(media_badge_tooltip('movie', 2), '2 bronnen gevonden: Films')
        with translation.override('en'):
            self.assertEqual(media_badge_tooltip('movie', 2), '2 Movies resources found')


class StudyPanelCatalogTranslationTestCase(SimpleTestCase):
    def test_study_ui_uses_catalog_for_an_additional_language(self):
        def translated(context, message):
            if context == 'Bible study' and message == 'Search results':
                return 'FUTURE_RESULTS'
            return message

        with translation.override('fr'), patch('django.template.base.pgettext_lazy', side_effect=translated):
            rendered = render_to_string('bible_study/_study_panels_script.html')
        self.assertIn("'FUTURE_RESULTS'", rendered)

    def test_alignment_hints_use_the_ui_catalog(self):
        def translated(context, message):
            if context == 'Bible study' and message == 'Inferred link (sources agree)':
                return 'FUTURE_ALIGNMENT'
            return message

        with translation.override('fr'), patch('django.template.base.pgettext_lazy', side_effect=translated):
            rendered = render_to_string('bible_study/_bible_study_script.html')
        self.assertIn("'FUTURE_ALIGNMENT'", rendered)

    def test_shared_messages_are_translated_and_javascript_escaped(self):
        with translation.override('nl'):
            rendered = render_to_string('bible_study/_ui_messages.html')
        self.assertIn("loading_commentary: 'Commentaar laden...'", rendered)
        self.assertIn("loading_commentator: '{name} laden...'", rendered)

        def translated(context, message):
            if context == 'Study interface' and message == 'Loading {name}...':
                return mark_safe("Future's {name}\nloading")
            return message

        with translation.override('fr'), patch('django.template.base.pgettext_lazy', side_effect=translated):
            rendered = render_to_string('bible_study/_ui_messages.html')
        self.assertIn(r"loading_commentator: 'Future\u0027s {name}\u000Aloading'", rendered)

    def test_keyword_error_messages_are_localized(self):
        with translation.override('nl'):
            rendered = render_to_string('bible_study/_detail_keywords.html')
        keywords = BeautifulSoup(rendered, 'html.parser').select_one('.detail-study-keywords')
        self.assertEqual(keywords['data-loading-text'], 'Kernwoorden laden...')
        self.assertEqual(keywords['data-error-text'], 'Kernwoorden konden niet worden voorbereid. Probeer het opnieuw.')
        self.assertEqual(keywords['data-retry-text'], 'Opnieuw proberen')


class KidsModeMediaFilterTestCase(SimpleTestCase):
    def test_kids_mode_keeps_kids_and_audience_neutral_media(self):
        grouped = {
            'superbook': [
                {'target_audience': 'kids', 'title': 'Kids only'},
                {'target_audience': 'adults', 'title': 'Adults only'},
                {'target_audience': 'any', 'title': 'Everyone'},
            ]
        }

        filtered = _filter_grouped_media_by_audience(grouped, {'any', 'kids'})

        self.assertEqual(
            [item['title'] for item in filtered['superbook']],
            ['Kids only', 'Everyone'],
        )

    def test_default_mode_keeps_adults_and_any_media(self):
        grouped = {
            'shortmovie': [
                {'target_audience': 'kids', 'title': 'Kids only'},
                {'target_audience': 'adults', 'title': 'Adults only'},
                {'target_audience': 'any', 'title': 'Everyone'},
            ]
        }

        filtered = _filter_grouped_media_by_audience(grouped, {'adults', 'any'})

        self.assertEqual(
            [item['title'] for item in filtered['shortmovie']],
            ['Adults only', 'Everyone'],
        )

    def test_filter_respects_language_policy(self):
        grouped = {
            'song': [
                {'language': 'en', 'target_audience': 'any', 'title': 'English'},
                {'language': 'nl', 'target_audience': 'any', 'title': 'Dutch'},
                {'language': 'any', 'target_audience': 'any', 'title': 'Language independent'},
            ]
        }

        filtered = _filter_grouped_media_by_audience(grouped, {'any', 'adults'}, {'any', 'unknown', 'en'})

        self.assertEqual(
            [item['title'] for item in filtered['song']],
            ['English', 'Language independent'],
        )


class KidsModeCacheSettingsTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_cache_settings_include_default_mode_key(self):
        request = self.factory.get('/')
        request.session = self.client.session

        self.assertEqual(cache_settings(request)['cache_on_kids_mode'], 'default')
        self.assertEqual(_allowed_target_audiences(request), {'any', 'adults'})

    def test_cache_settings_include_kids_mode_key(self):
        request = self.factory.get('/', HTTP_COOKIE='jc_kids_mode=true')
        request.session = self.client.session
        request.COOKIES['jc_kids_mode'] = 'true'

        self.assertEqual(cache_settings(request)['cache_on_kids_mode'], 'kids')
        self.assertEqual(_allowed_target_audiences(request), {'any', 'kids', 'adults'})

    def test_lesson_mode_always_uses_kids_and_any(self):
        self.assertEqual(_lesson_allowed_target_audiences(), {'any', 'kids'})

    @override_settings(DAVID_STERN_COMMENTARY_FOOTER_TEXT='Custom Stern footer')
    def test_cache_settings_include_david_stern_footer(self):
        request = self.factory.get('/')
        request.session = self.client.session

        self.assertEqual(cache_settings(request)['david_stern_commentary_footer_text'], 'Custom Stern footer')

    @override_settings(COMMENTARY_DISABLED_SOURCES=['matthew-henry'], DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=False, CJB_BIBLE_ENABLED=True)
    def test_cache_settings_include_scriptura_disabled_commentators(self):
        request = self.factory.get('/')
        request.session = self.client.session

        self.assertEqual(cache_settings(request)['scriptura_disabled_commentators'], 'matthew-henry')

    def test_cache_settings_include_sword_commentator_metadata_for_active_language(self):
        SwordCommentarySource.objects.create(
            source_id='sword-kingcomments-en',
            module_name='KingComments',
            display_name='King',
            language='en',
            is_enabled=True,
            copyright_text='Copyrighted; Free non-commercial distribution',
        )
        request = self.factory.get('/')
        request.session = self.client.session

        with translation.override('en'):
            payload = cache_settings(request)

        commentators = json.loads(payload['sword_commentators_json'])
        self.assertEqual(len(commentators), 1)
        self.assertEqual(commentators[0]['id'], 'sword-kingcomments-en')
        self.assertTrue(commentators[0]['auto_translate'])
        self.assertEqual(commentators[0]['native_language'], 'en')
        self.assertTrue(payload['sword_commentary_enabled'])
    @override_settings(SWORD_COMMENTARY_IMPORT_SOURCES=[
        {
            'id': 'sword-lightfoot-en',
            'enabled': True,
            'native_language': 'en',
            'auto_translate': True,
        }
    ])
    def test_cache_settings_include_auto_translated_lightfoot_for_dutch_ui(self):
        SwordCommentarySource.objects.create(
            source_id='sword-lightfoot-en',
            module_name='Lightfoot',
            display_name='John Lightfoot',
            language='en',
            is_enabled=True,
            copyright_text='Public Domain',
        )
        request = self.factory.get('/')
        request.session = self.client.session

        with translation.override('nl'):
            payload = cache_settings(request)

        commentators = json.loads(payload['sword_commentators_json'])
        self.assertEqual(len(commentators), 1)
        self.assertEqual(commentators[0]['id'], 'sword-lightfoot-en')
        self.assertTrue(commentators[0]['auto_translate'])
        self.assertEqual(commentators[0]['native_language'], 'en')

    @override_settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=True)
    def test_cache_settings_hide_david_stern_for_anonymous_when_login_required(self):
        request = self.factory.get('/')
        request.session = self.client.session
        request.user = AnonymousUser()

        self.assertFalse(cache_settings(request)['david_stern_commentary_available'])


class MediaLanguagePolicyTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_english_ui_uses_english_media_only(self):
        with translation.override('en'):
            request = self.factory.get('/')
            self.assertEqual(_allowed_media_languages(request), {'any', 'unknown', 'en'})

    def test_dutch_ui_uses_dutch_and_english_media(self):
        with translation.override('nl'):
            request = self.factory.get('/')
            self.assertEqual(_allowed_media_languages(request), {'any', 'unknown', 'nl', 'en'})


class AdminUsageReportViewTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = self._create_staff_user()

    def _create_staff_user(self):
        return get_user_model().objects.create_user(username='admin-reports', email='admin@example.com', password='secret', is_staff=True, is_active=True)

    def _request(self, path='/?year=2024'):
        request = self.factory.get(path)
        request.user = self.user
        request.session = self.client.session
        return request

    def test_page_usage_view_includes_monthly_breakdown_and_chart(self):
        PageVisitDaily.objects.create(usage_date='2024-01-02', page_path='/home', page_label='Home', language_code='en', user_kind='authenticated', user_key='u1', visit_count=3)
        PageVisitDaily.objects.create(usage_date='2024-02-05', page_path='/home', page_label='Home', language_code='en', user_kind='anonymous', user_key='u2', visit_count=5)

        response = AdminPageUsageView.as_view()(self._request())
        content = response.content.decode('utf-8')
        self.assertIn('January', content)
        self.assertIn('February', content)
        self.assertIn('<svg', content)

    def test_bible_usage_view_includes_monthly_breakdown_and_chart(self):
        BibleTranslationUsageDaily.objects.create(usage_date='2024-01-03', bible_id='eng-1', bible_name='English', bible_language='en', source='api', endpoint='verses_api', user_kind='authenticated', user_key='u1', request_count=4, verse_count=10)
        BibleTranslationUsageDaily.objects.create(usage_date='2024-02-04', bible_id='eng-1', bible_name='English', bible_language='en', source='cache', endpoint='study_page', user_kind='anonymous', user_key='u2', request_count=6, verse_count=8)

        response = AdminBibleUsageView.as_view()(self._request())
        content = response.content.decode('utf-8')
        self.assertIn('January', content)
        self.assertIn('February', content)
        self.assertIn('<svg', content)


class BibleApiRateLimitTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    def _request(self, remote_addr='203.0.113.10'):
        request = self.factory.get('/', REMOTE_ADDR=remote_addr, HTTP_USER_AGENT='rate-limit-test')
        request.user = AnonymousUser()
        request.session = self.client.session
        return request

    @override_settings(BIBLE_API_RATE_LIMIT_ENABLED=True, BIBLE_API_DAILY_CALL_LIMIT=1, BIBLE_API_RATE_LIMIT_WHITELIST=[])
    def test_rate_limit_blocks_and_records_usage(self):
        bible = SimpleNamespace(id='eng-1', name='English', language='en')
        request = self._request()

        consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)

        with self.assertRaises(BibleApiRateLimitExceeded):
            consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)

        blocked = BibleTranslationUsageDaily.objects.get(source=BibleTranslationUsageDaily.SOURCE_BLOCKED)
        self.assertEqual(blocked.bible_id, 'eng-1')
        self.assertEqual(blocked.endpoint, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
        self.assertEqual(blocked.request_count, 1)

    @override_settings(BIBLE_API_RATE_LIMIT_ENABLED=True, BIBLE_API_DAILY_CALL_LIMIT=1, BIBLE_API_RATE_LIMIT_WHITELIST=['10.80.80.0/24'])
    def test_rate_limit_skips_whitelisted_ip(self):
        bible = SimpleNamespace(id='eng-1', name='English', language='en')
        request = self._request(remote_addr='10.80.80.140')

        consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
        consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)

        self.assertFalse(BibleTranslationUsageDaily.objects.filter(source=BibleTranslationUsageDaily.SOURCE_BLOCKED).exists())


class MediaReviewWorkflowTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.reviewer = get_user_model().objects.create_user(
            username='media-reviewer',
            email='reviewer@example.com',
            password='secret',
            is_staff=True,
            is_active=True,
        )
        self.reviewer.user_permissions.add(
            Permission.objects.get(codename='can_review_media_resources'),
            Permission.objects.get(codename='change_mediaresource'),
        )
        self.reviewer.save()
        self.applicant = get_user_model().objects.create_user(
            username='media-applicant',
            email='applicant@example.com',
            password='secret',
            is_staff=True,
            is_active=True,
        )

    def test_approval_sets_resource_public_and_sends_mail(self):
        resource = MediaResource.objects.create(
            title='New video',
            author='Test author',
            media_type='movie',
            description='A test media resource',
            is_public=False,
        )
        review_request = MediaReviewRequest.objects.create(resource=resource, applicant=self.applicant)

        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse('admin:media_review_dashboard'),
            {'request_id': review_request.pk, 'action': 'approve', 'review_notes': 'Looks good'}
        )

        review_request.refresh_from_db()
        resource.refresh_from_db()
        self.assertEqual(review_request.status, 'approved')
        self.assertTrue(resource.is_public)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('approved', mail.outbox[0].subject.lower())

    def test_contributor_save_forces_private_and_creates_review_request(self):
        contributor = get_user_model().objects.create_user(
            username='media-contributor',
            email='contributor@example.com',
            password='secret',
            is_staff=True,
            is_active=True,
        )
        contributor.user_permissions.add(
            Permission.objects.get(codename='add_mediaresource', content_type__app_label='commandments_app'),
            Permission.objects.get(codename='change_mediaresource', content_type__app_label='commandments_app'),
            Permission.objects.get(codename='view_mediaresource', content_type__app_label='commandments_app'),
            Permission.objects.get(codename='view_commandment', content_type__app_label='commandments_app'),
            Permission.objects.get(codename='view_lesson', content_type__app_label='commandments_app'),
            Permission.objects.get(codename='view_lawofmessiah', content_type__app_label='commandments_app'),
        )
        contributor.save()

        request = self.factory.get('/')
        request.user = contributor
        request.session = self.client.session

        resource = MediaResource(title='Contributor video', author='Tester', media_type='movie', description='Needs review')
        admin_instance = MediaResourceAdmin(MediaResource, admin.site)
        admin_instance.save_model(request, resource, form=None, change=False)

        resource.refresh_from_db()
        self.assertFalse(resource.is_public)
        self.assertTrue(MediaReviewRequest.objects.filter(resource=resource, applicant=contributor, status='pending').exists())

    def test_approval_saves_reviewed_resource_fields(self):
        resource = MediaResource.objects.create(
            title='Needs editing',
            author='Original author',
            media_type='movie',
            description='Original description',
            is_public=False,
        )
        review_request = MediaReviewRequest.objects.create(resource=resource, applicant=self.applicant)

        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse('admin:media_review_dashboard'),
            {
                'request_id': review_request.pk,
                'action': 'approve',
                'review_notes': 'Looks good',
                'title': 'Edited title',
                'description': 'Edited description',
                'author': 'Updated author',
                'media_type': 'shortmovie',
                'language': 'en',
                'target_audience': 'adults',
            },
        )

        resource.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(resource.title, 'Edited title')
        self.assertEqual(resource.description, 'Edited description')
        self.assertEqual(resource.author, 'Updated author')
        self.assertEqual(resource.media_type, 'shortmovie')
        self.assertTrue(resource.is_public)

    def test_step_reassignment_and_private_submitter_feedback(self):
        first = Commandment.objects.create(pk=1, title='First step')
        second = Commandment.objects.create(pk=2, title='Second step')
        resource = MediaResource.objects.create(commandment=first, title='Example', media_type='song', is_public=False)
        review = MediaReviewRequest.objects.create(resource=resource, applicant=self.applicant)
        self.client.force_login(self.reviewer)
        dashboard = reverse('admin:media_review_dashboard')
        response = self.client.get(dashboard)
        self.assertContains(response, f'value="{first.pk}" selected')
        response = self.client.post(dashboard, {'request_id': review.pk, 'action': 'approve',
            'commandment': str(second.pk), 'applicant_feedback': 'Moved to a better fitting step.'})
        self.assertEqual(response.status_code, 302)
        resource.refresh_from_db()
        review.refresh_from_db()
        self.assertEqual(resource.commandment_id, second.pk)
        self.assertTrue(resource.is_public)
        self.assertEqual(review.applicant_feedback, 'Moved to a better fitting step.')

    def test_invalid_step_does_not_change_or_approve_resource(self):
        first = Commandment.objects.create(pk=1, title='First step')
        resource = MediaResource.objects.create(commandment=first, title='Example', media_type='song', is_public=False)
        review = MediaReviewRequest.objects.create(resource=resource, applicant=self.applicant)
        self.client.force_login(self.reviewer)
        self.client.post(reverse('admin:media_review_dashboard'), {
            'request_id': review.pk, 'action': 'approve', 'commandment': '999999',
        })
        resource.refresh_from_db()
        review.refresh_from_db()
        self.assertEqual(resource.commandment_id, first.pk)
        self.assertFalse(resource.is_public)
        self.assertEqual(review.status, MediaReviewRequest.STATUS_PENDING)

    def test_rejection_saves_submitter_feedback_separately_from_internal_notes(self):
        resource = MediaResource.objects.create(title='Example', media_type='song', is_public=False)
        review = MediaReviewRequest.objects.create(resource=resource, applicant=self.applicant)
        self.client.force_login(self.reviewer)
        self.client.post(reverse('admin:media_review_dashboard'), {
            'request_id': review.pk, 'action': 'reject', 'rejection_reason': 'too_many_resources',
            'review_notes': 'Internal note', 'applicant_feedback': 'Please choose another resource.',
        })
        review.refresh_from_db()
        self.assertEqual(review.status, MediaReviewRequest.STATUS_REJECTED)
        self.assertEqual(review.review_notes, 'Internal note')
        self.assertEqual(review.applicant_feedback, 'Please choose another resource.')


class EnglishWordAlignmentTestCase(TestCase):
    def _word_index_for(self, tokens, english_word):
        for token in tokens:
            if token['text'].lower() == english_word:
                return token['word_index']
        return None

    def test_kjv_group_words_align_with_their_own_hebrew_words(self):
        text = (
            'And Leah conceived, and bare a son, and she called his name Reuben: '
            'for she said, Surely the LORD hath looked upon my affliction; '
            'now therefore my husband will love me.'
        )
        original = localized_original_text_payload('Genesis', 29, 32, 'en')
        alignment = english_alignment_payload('Genesis', 29, 32, text, tagged_source='kjv')
        items = [token for token in alignment['tokens'] if token['text'].strip()]
        for token, code in [('And', 'H2029'), ('Leah', 'H3812'), ('now', 'H6258'), ('therefore', 'H3588')]:
            with self.subTest(token=token):
                mapped = next(item for item in items if item['text'] == token)
                self.assertGreaterEqual(mapped['word_index'], 0)
                word = original['words'][mapped['word_index']]
                self.assertIn(code, [candidate['strongs_number'] for candidate in word['candidates']])
                parts = word['display_gloss_parts']
                self.assertTrue(any(part['text'].casefold() == token.casefold() for part in parts))
        leah = original['words'][self._word_index_for(alignment['tokens'], 'leah')]
        self.assertEqual([part['text'] for part in leah['display_gloss_parts']], ['Leah'])
        now = next(word for word in original['words'] if any(
            candidate['strongs_number'] == 'H6258' for candidate in word['candidates']))
        self.assertEqual(now['display_gloss_parts'], [{'text': 'now', 'role': 'root', 'realigned': True}])

    def test_kjv_group_can_split_an_exact_multiword_hebrew_gloss(self):
        text = 'And God said, Let there be light: and there was light.'
        original = localized_original_text_payload('Genesis', 1, 3, 'en')
        alignment = english_alignment_payload('Genesis', 1, 3, text, tagged_source='kjv')
        selected = [(token['text'], token['word_index']) for token in alignment['tokens'] if token['text'].isalpha()]
        ending = selected[-4:]
        self.assertEqual([text for text, _ in ending], ['and', 'there', 'was', 'light'])
        self.assertEqual(len({index for _, index in ending[:3]}), 1)
        self.assertNotEqual(ending[2][1], ending[3][1])
        word = original['words'][ending[0][1]]
        self.assertEqual([(part['text'], part['role']) for part in word['display_gloss_parts']], [
            ('and', 'grammatical'), ('there', 'grammatical'), ('was', 'root'),
        ])

    def test_refined_kjv_links_are_used_in_reverse_search(self):
        text = (
            'And Leah conceived, and bare a son, and she called his name Reuben: '
            'for she said, Surely the LORD hath looked upon my affliction; '
            'now therefore my husband will love me.'
        )
        result = search_result_word_study([
            {'book': 'Genesis', 'chapter': 29, 'verse': 32, 'reference': 'Gen.29:32', 'text': text},
        ], 'now', tagged_source='kjv')
        self.assertEqual([candidate['strongs_number'] for candidate in result['candidates']], ['H6258'])

    def test_ambiguous_or_already_tagged_neighbors_are_not_reassigned(self):
        root = {'role': 'root'}
        waw = {'role': 'prefix', 'strongs_number': 'H9001'}
        words = [
            {'clickable': True, 'context_gloss': 'and he came', 'word_components': [waw, root]},
            {'clickable': True, 'context_gloss': 'Leah', 'word_components': [root]},
            {'clickable': True, 'context_gloss': 'and she spoke', 'word_components': [waw, root]},
        ]
        assignments = [(1, ['And', 'Leah']), (0, ['came']), (2, ['spoke'])]
        refined = _refine_kjv_assignments(assignments, words)
        self.assertEqual(refined, [(-1, ['And']), (1, ['Leah']), (0, ['came']), (2, ['spoke'])])
        self.assertEqual(assignments[0], (1, ['And', 'Leah']))

        words = [
            {'clickable': True, 'context_gloss': 'now', 'word_components': [root]},
            {'clickable': True, 'context_gloss': 'for', 'word_components': [root]},
        ]
        assignments = [(1, ['now', 'therefore']), (0, ['now'])]
        self.assertEqual(_refine_kjv_assignments(assignments, words), [
            (1, ['now']), (1, ['therefore']), (0, ['now']),
        ])

    def test_hebrew_verse_aligns_kjv_words_to_original_tokens(self):
        payload = english_alignment_payload(
            'Exodus', 1, 1,
            'Now these are the names of the children of Israel, which came into Egypt; '
            'every man and his household came with Jacob.',
        )
        original = original_text_payload('Exodus', 1, 1)
        tokens = payload['tokens']

        self.assertGreater(payload['aligned_count'], 10)
        children_index = self._word_index_for(tokens, 'children')
        self.assertIsNotNone(children_index)
        self.assertIn('H1121', [
            candidate['strongs_number']
            for candidate in original['words'][children_index]['candidates']
        ])
        self.assertEqual(self._word_index_for(tokens, 'now'), -1)
        self.assertEqual(
            ''.join(token['text'] for token in tokens),
            'Now these are the names of the children of Israel, which came into Egypt; '
            'every man and his household came with Jacob.',
        )

    def test_greek_verse_aligns_kjv_words_to_original_tokens(self):
        payload = english_alignment_payload(
            'John', 3, 16,
            'For God so loved the world, that he gave his only begotten Son, that whosoever '
            'believeth in him should not perish, but have everlasting life.',
        )
        original = original_text_payload('John', 3, 16)

        self.assertGreater(payload['aligned_count'], 10)
        loved_index = self._word_index_for(payload['tokens'], 'loved')
        self.assertIsNotNone(loved_index)
        self.assertIn('G0025', [
            candidate['strongs_number']
            for candidate in original['words'][loved_index]['candidates']
        ])

    def test_tagged_kjv_source_uses_direct_strongs_lookup(self):
        payload = english_alignment_payload(
            'Genesis', 1, 1,
            'In the beginning God created the heaven and the earth.',
            tagged_source='kjv',
        )

        self.assertEqual(payload['method'], 'tagged')
        # The KJV reorders "God created" relative to the Hebrew, which only a tag lookup resolves.
        self.assertEqual(self._word_index_for(payload['tokens'], 'created'), 1)
        self.assertEqual(self._word_index_for(payload['tokens'], 'god'), 2)

    def test_unknown_tagged_source_falls_back_to_lexicon_alignment(self):
        payload = english_alignment_payload(
            'Genesis', 1, 1,
            'In the beginning God created the heaven and the earth.',
            tagged_source='does-not-exist',
        )

        self.assertEqual(payload['method'], 'lexicon')
        self.assertGreater(payload['aligned_count'], 5)

    def test_dutch_verse_uses_statenvertaling_tagging(self):
        payload = english_alignment_payload(
            'Genesis', 1, 1,
            'In het begin schiep God de hemel en de aarde.',
            tagged_source='svv',
            allow_scoring=False,
        )

        self.assertEqual(payload['method'], 'tagged')
        self.assertEqual(self._word_index_for(payload['tokens'], 'schiep'), 1)
        self.assertEqual(self._word_index_for(payload['tokens'], 'god'), 2)

    def test_untagged_non_english_verse_returns_no_alignment(self):
        payload = english_alignment_payload(
            'Genesis', 1, 1,
            'Am Anfang schuf Gott Himmel und Erde.',
            allow_scoring=False,
        )

        self.assertEqual(payload['aligned_count'], 0)
        self.assertEqual(payload['tokens'], [])

    def test_source_anchors_follow_moved_content_and_supported_phrases(self):
        from walkasjesus_app.lib.strongs_service import _source_anchor_alignment

        mapping, method, evidence = _source_anchor_alignment(
            ['Ruben', 'kreeg', 'zijn', 'naam'],
            [('SV', ['zij', 'noemde', 'zijn', 'naam', 'Ruben'], [0, 0, 1, 1, 2]),
             ('OV', ['zij', 'gaf', 'hem', 'de', 'naam', 'Ruben'], [0, 0, 1, 1, 1, 2])],
            'nl',
        )
        self.assertEqual(mapping, [2, -1, 1, 1])
        self.assertEqual(method, 'anchored')
        self.assertEqual(evidence[0], {'inferred': True, 'confidence': 'high', 'sources': ['OV', 'SV']})
        self.assertEqual(evidence[2]['confidence'], 'medium')
        self.assertEqual(evidence[3]['confidence'], 'high')

    def test_source_anchors_reject_conflicts_repetition_and_similar_spelling(self):
        from walkasjesus_app.lib.strongs_service import _source_anchor_alignment

        for target, sources in [
            (['nieuw', 'licht'], [('SV', ['licht'], [0]), ('OV', ['licht'], [1])]),
            (['licht', 'licht'], [('SV', ['licht'], [0])]),
            (['verlicht', 'hij'], [('SV', ['licht', 'hij'], [0, 1])]),
            (['zijn', 'naam'], [('SV', ['zijn', 'naam', 'zijn', 'naam'], [0, 0, 1, 1])]),
        ]:
            with self.subTest(target=target):
                mapping, _, evidence = _source_anchor_alignment(target, sources, 'nl')
                self.assertEqual(mapping, [-1] * len(target))
                self.assertEqual(evidence, {})

    def test_source_anchors_preserve_existing_exact_source_links(self):
        from walkasjesus_app.lib.strongs_service import _source_anchor_alignment

        mapping, method, evidence = _source_anchor_alignment(
            ['zijn', 'naam'], [('SV', ['zijn', 'naam'], [0, 0]), ('OV', ['naam'], [1])],
            'nl', [0, 0], 'tagged',
        )
        self.assertEqual(mapping, [0, 0])
        self.assertEqual(method, 'tagged')
        self.assertEqual(evidence, {})

    def test_other_dutch_translation_uses_openvertaling_even_with_low_overlap(self):
        text = 'Lea werd zwanger; daarna koos ze Ruben als naam.'
        payload = english_alignment_payload(
            'Genesis', 29, 32, text, tagged_source='svv', allow_scoring=False, anchor_language='nl',
        )
        self.assertEqual(payload['method'], 'anchored')
        self.assertGreaterEqual(payload['aligned_count'], 3)
        self.assertEqual(''.join(token['text'] for token in payload['tokens']), text)
        original = original_text_payload('Genesis', 29, 32)['words']
        for term, code in [('Lea', 'H3812'), ('zwanger', 'H2029'), ('naam', 'H8034')]:
            token = next(token for token in payload['tokens'] if token['text'] == term)
            self.assertGreaterEqual(token['word_index'], 0)
            self.assertIn(code, [item['strongs_number'] for item in original[token['word_index']]['candidates']])
            self.assertTrue(token['inferred'])
        self.assertEqual(self._word_index_for(payload['tokens'], 'koos'), -1)
        reverse = search_result_word_study(
            [{'book': 'Genesis', 'chapter': 29, 'verse': 32, 'reference': 'Gen.29:32', 'text': text}],
            'zwanger', tagged_source='svv',
        )
        self.assertEqual([item['strongs_number'] for item in reverse['candidates']], ['H2029'])

    def test_other_english_translation_uses_kjv_anchors_without_lexicon_guesses(self):
        text = 'Leah conceived; Reuben was the chosen name.'
        payload = english_alignment_payload('Genesis', 29, 32, text, anchor_language='en')
        self.assertEqual(payload['method'], 'anchored')
        original = original_text_payload('Genesis', 29, 32)['words']
        for term, code in [('Leah', 'H3812'), ('conceived', 'H2029'), ('Reuben', 'H7205'), ('name', 'H8034')]:
            token = next(token for token in payload['tokens'] if token['text'] == term)
            self.assertGreaterEqual(token['word_index'], 0)
            self.assertIn(code, [item['strongs_number'] for item in original[token['word_index']]['candidates']])
            self.assertTrue(token['inferred'])
            self.assertEqual(token['confidence'], 'medium')
        self.assertEqual(self._word_index_for(payload['tokens'], 'chosen'), -1)

    def test_exact_source_anchors_keep_direct_links_including_divine_name_variant(self):
        from walkasjesus_app.lib.strongs_service import _source_anchor_alignment

        mapping, method, evidence = _source_anchor_alignment(
            ['YHWH', 'zag'], [('OpenVertaling', ['JAHWEH', 'zag'], [2, 1])],
            'nl', [0, -1], 'lexicon',
        )
        self.assertEqual(mapping, [2, 1])
        self.assertEqual(method, 'tagged')
        self.assertEqual(evidence, {})
        payload = english_alignment_payload(
            'Genesis', 1, 1, 'In the beginning God created the heaven and the earth.', anchor_language='en',
        )
        self.assertEqual(payload['method'], 'tagged')
        self.assertIn('KJV', payload['tagging_source'])
        self.assertEqual(self._word_index_for(payload['tokens'], 'created'), 1)


@override_settings(CACHES={
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'dutch-original-text-tests',
    },
})
class DutchOriginalTextTestCase(TestCase):
    @patch('walkasjesus_app.views.user_preferences._translate_google_batch')
    def test_original_gloss_translations_are_reused_across_verses(self, translate):
        cache.clear()
        translate.side_effect = [['een', 'twee'], ['drie']]
        self.assertEqual(_translate_original_glosses(['one', 'two'], 'nl'), ['een', 'twee'])
        self.assertEqual(_translate_original_glosses(['two', 'three'], 'nl'), ['twee', 'drie'])
        self.assertEqual(translate.call_count, 2)
        translate.assert_called_with(['three'], 'nl', batch_only=True)

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch')
    @patch('walkasjesus_app.lib.strongs_service._add_openvertaling_usage')
    @patch('walkasjesus_app.lib.strongs_service._original_display_glosses')
    @patch('walkasjesus_app.lib.strongs_service._tagged_usage_index', return_value={})
    @patch('walkasjesus_app.lib.strongs_service._tagged_run_assignments', return_value=[])
    @patch('walkasjesus_app.lib.strongs_service._tagged_segments', return_value=[])
    @patch('walkasjesus_app.lib.strongs_service.original_text_payload')
    def test_translation_timeout_returns_text_without_caching_incomplete_translation(
        self, original, segments, assignments, usage, glosses, add_usage, translate,
    ):
        cache.clear()
        original.return_value = {'words': [{
            'text': 'word', 'clickable': True, 'context_gloss': 'beginning',
            'candidates': [], 'word_components': [], 'hebrew_letters': [], 'grammar_details': [],
        }]}
        glosses.side_effect = lambda payload, *args: payload
        add_usage.side_effect = lambda payload: {**payload, 'openvertaling_usage_unavailable': False}
        translate.side_effect = [requests.Timeout('timeout'), ['begin']]

        with self.assertLogs('walkasjesus_app.lib.strongs_service', level='ERROR'):
            first = localized_original_text_payload('Genesis', 1, 1, 'nl')
        self.assertEqual(first['words'][0]['text'], 'word')
        second = localized_original_text_payload('Genesis', 1, 1, 'nl')
        self.assertEqual(second['words'][0]['local_gloss'], 'begin')
        self.assertEqual(translate.call_count, 2)
        self.assertTrue(translate.call_args.kwargs['batch_only'])

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch', side_effect=lambda texts, lang, **kwargs: texts)
    def test_localized_payload_uses_linked_openvertaling_without_replacing_concordance(self, translate):
        payload = localized_original_text_payload('Genesis', 29, 32, 'nl')
        word = next(word for word in payload['words'] if any(
            candidate['strongs_number'] == 'H7121' for candidate in word['candidates']))
        self.assertEqual(word['display_gloss_source'], 'OpenVertaling')
        self.assertEqual([part['text'] for part in word['display_gloss_parts']], ['en', 'zij', 'noemde'])
        self.assertTrue(word['local_gloss'])
        self.assertTrue(word['candidates'][0]['local_usage'])
        english = localized_original_text_payload('Genesis', 29, 32, 'en')
        word = next(word for word in english['words'] if any(
            candidate['strongs_number'] == 'H7121' for candidate in word['candidates']))
        self.assertEqual(word['display_gloss_source'], 'KJV')
        self.assertIn('called', [part['text'] for part in word['display_gloss_parts']])

    @patch('walkasjesus_app.lib.strongs_service.original_text_payload')
    @patch('walkasjesus_app.lib.strongs_service.cache')
    def test_localized_cache_hit_does_not_load_original_payload(self, mocked_cache, original):
        mocked_cache.get.return_value = {'words': [{'text': 'cached'}]}
        result = localized_original_text_payload('Genesis', 1, 1, 'nl')
        self.assertEqual(result, {'words': [{'text': 'cached'}]})
        original.assert_not_called()

    @patch('walkasjesus_app.lib.strongs_service._tagged_usage_index', return_value={'H1': [['een', 3, ['Gen.1:1']]]})
    @patch('walkasjesus_app.lib.strongs_service._tagged_run_assignments', return_value=[])
    @patch('walkasjesus_app.lib.strongs_service._tagged_segments', return_value=[])
    @patch('walkasjesus_app.lib.strongs_service.cache')
    @patch('walkasjesus_app.lib.strongs_service.original_text_payload')
    def test_localization_does_not_mutate_original_payload(self, original, mocked_cache, segments, assignments, usage):
        import copy

        payload = {
            'words': [{
                'text': 'word', 'clickable': True, 'candidates': [{'strongs_number': 'H1'}],
                'word_components': [], 'grammar_details': [],
                'hebrew_letters': [{'name': 'Aleph', 'traditional_image': 'Ox'}],
            }],
        }
        before = copy.deepcopy(payload)
        original.return_value = payload
        mocked_cache.get.return_value = None
        localized = localized_original_text_payload('Genesis', 1, 1, 'nl')
        self.assertEqual(payload, before)
        self.assertEqual(localized['words'][0]['candidates'][0]['local_usage'][0]['label'], 'een')
        self.assertIn('name_local', localized['words'][0]['hebrew_letters'][0])

    def test_reference_set_preserves_reviewed_letter_roles(self):
        from walkasjesus_app.lib.strongs_service import _hebrew_letter_data

        reference_path = Path(settings.BASE_DIR) / 'walkasjesus_app/testdata/hebrew_segmentation_reference.json'
        reference = json.loads(reference_path.read_text(encoding='utf-8'))
        for case in reference['cases']:
            with self.subTest(reference=f"{case['book']} {case['chapter']}:{case['verse']}", word=case['prefix']):
                words = original_text_payload(case['book'], case['chapter'], case['verse'])['words']
                matches = [word for word in words if word['text'].startswith(case['prefix'])]
                self.assertEqual(len(matches), 1)
                expected = [
                    (letter['glyph'], role)
                    for role, text in case['parts'] for letter in _hebrew_letter_data(text)
                ]
                actual = [
                    (letter['glyph'], part['role'])
                    for part in matches[0]['word_components'] for letter in part['letters']
                ]
                self.assertEqual(actual, expected, msg=f"Source: {case['source']}")

    def test_incomplete_hebrew_analysis_is_reported_without_claiming_certainty(self):
        cases = (
            ('Hosea', 2, 3, 'וְשַׁתִּ', True),
            ('Deuteronomy', 4, 2, 'תֹסִ', False),
            ('Job', 1, 4, 'אַחְי', False),
            ('Ruth', 2, 12, 'כְּנָפָ', False),
            ('Psalms', 23, 1, 'אֶחְסָ', False),
            ('Genesis', 4, 22, 'נְחֹ', False),
        )
        for book, chapter, verse, start, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse, word=start):
                word = next(word for word in original_text_payload(book, chapter, verse)['words']
                            if word['text'].startswith(start))
                self.assertEqual(word['hebrew_analysis_may_be_incomplete'], expected)

    def test_incomplete_analysis_handles_missing_data_and_partial_inflections(self):
        from walkasjesus_app.lib.strongs_service import (
            _fallback_token_payload,
            _hebrew_analysis_may_be_incomplete,
            _hebrew_letter_data,
            _parse_hebrew_word_components,
        )

        raw = '{H3789=כָּתַב=write}'
        surface = 'תִּכְתְּבו'
        parts = _parse_hebrew_word_components(raw, surface, 'HVqi2mp')
        self.assertTrue(_hebrew_analysis_may_be_incomplete(surface, 'HVqi2mp', parts))
        partial = [
            {'role': 'prefix', 'strongs_number': '', 'morphology_code': 'HVqi2mp',
             'letters': _hebrew_letter_data('תִּ')},
            {'role': 'root', 'strongs_number': 'H3789', 'letters': _hebrew_letter_data('כְתְּבוּ')},
        ]
        self.assertTrue(_hebrew_analysis_may_be_incomplete('תִּכְתְּבוּ', 'HVqi2mp', partial))
        self.assertTrue(_hebrew_analysis_may_be_incomplete('כָּתַב', 'HVqp3ms', []))
        untagged_grammar = _parse_hebrew_word_components(raw, 'כָּתַב', '')
        self.assertTrue(any(part['role'] == 'root' for part in untagged_grammar))
        self.assertTrue(_hebrew_analysis_may_be_incomplete('כָּתַב', '', untagged_grammar))
        self.assertFalse(_hebrew_analysis_may_be_incomplete('׃', '', []))
        self.assertTrue(_fallback_token_payload('כָּתַב', 'hebrew')['hebrew_analysis_may_be_incomplete'])
        self.assertFalse(_fallback_token_payload('λόγος', 'greek')['hebrew_analysis_may_be_incomplete'])

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch', return_value=[])
    def test_incomplete_analysis_survives_localization(self, mock_translate):
        word = next(word for word in localized_original_text_payload('Hosea', 2, 3, 'nl')['words']
                    if word['text'].startswith('וְשַׁתִּ'))
        self.assertTrue(word['hebrew_analysis_may_be_incomplete'])
        root = next(part for part in word['word_components'] if part['role'] == 'root')
        self.assertEqual(root['analysis_origin'], 'stepbible')
        self.assertEqual(root['letters'][-1]['possible_overlap_role'], 'suffix')

    def test_possible_fused_ending_and_component_origins(self):
        word = next(word for word in original_text_payload('Hosea', 2, 3)['words']
                    if word['text'].startswith('וְשַׁתִּ'))
        components = word['word_components']
        self.assertEqual([part['analysis_origin'] for part in components], ['stepbible'] * 3)
        root = next(part for part in components if part['role'] == 'root')
        self.assertEqual([letter.get('possible_overlap_role') for letter in root['letters']], [None, 'suffix'])
        self.assertEqual(
            [letter['glyph'] for part in components for letter in part['letters']],
            [letter['glyph'] for letter in word['hebrew_letters']],
        )
        self.assertTrue(word['hebrew_analysis_may_be_incomplete'])

        split_word = next(word for word in original_text_payload('Genesis', 26, 35)['words']
                          if word['text'].startswith('וַתִּהְ'))
        self.assertEqual(
            [part['analysis_origin'] for part in split_word['word_components']],
            ['stepbible', 'inferred', 'stepbible', 'inferred'],
        )

    def test_possible_fused_ending_requires_matching_morphology_and_spelling(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        raw = 'H9001=ו=&/{H7896G=שִׁית=make}/H9034=Os3f=her'
        cases = (
            ('וְ/שַׁתִּ/הָ', 'Hc/Vqq1cs/Sp3fs', True),
            ('וְ/שַׁתִ/הָ', 'Hc/Vqq1cs/Sp3fs', False),
            ('וְ/שַׁתִּ/הָ', 'Hc/Vqq3ms/Sp3fs', False),
            ('וְ/שַׁתִּ/הָ', 'Hc/Vqq1cs', False),
        )
        for surface, grammar, expected in cases:
            with self.subTest(surface=surface, grammar=grammar):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual(
                    any(letter.get('possible_overlap_role') == 'suffix'
                        for part in parts for letter in part['letters']),
                    expected,
                )
        different_lemma = raw.replace('שִׁית', 'שָׁתַק')
        parts = _parse_hebrew_word_components(different_lemma, 'וְ/שַׁתִּ/הָ', 'Hc/Vqq1cs/Sp3fs')
        self.assertFalse(any(letter.get('possible_overlap_role') for part in parts for letter in part['letters']))

    def test_hitpael_word_components_explain_stem_prefix(self):
        word = original_text_payload('Genesis', 6, 9)['words'][11]

        self.assertEqual(
            [(part['role'], part['surface']) for part in word['word_components'] if part['surface']],
            [('prefix', 'הִֽתְ'), ('root', 'הַלֶּךְ')],
        )
        prefix, root = word['word_components'][:2]
        self.assertEqual(prefix['strongs_number'], '')
        self.assertIn('Hitpael', prefix['morphology_description'])
        self.assertIn('not a separate word', prefix['morphology_description'])
        self.assertEqual(root['strongs_number'], 'H1980I')

    def test_hitpael_components_cover_participles_and_attached_conjunctions(self):
        words = original_text_payload('Genesis', 3, 8)['words']
        self.assertEqual(
            [(part['role'], part['surface']) for part in words[5]['word_components']],
            [('prefix', 'מִתְ'), ('root', 'הַלֵּ֥ךְ')],
        )
        self.assertEqual(
            [(part['role'], part['surface']) for part in words[9]['word_components']],
            [('prefix', 'וַ'), ('prefix', 'יִּתְ'), ('root', 'חַבֵּ֨א')],
        )

    def test_imperfect_verb_person_prefixes_are_separated_from_the_root(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        word = next(
            word for word in original_text_payload('Genesis', 8, 3)['words']
            if any(candidate['strongs_number'] == 'H2637' for candidate in word['candidates'])
        )
        self.assertEqual(
            [(part['role'], part['surface']) for part in word['word_components']],
            [('prefix', 'וַ'), ('prefix', 'יַּ'), ('root', 'חְסְר֣'), ('suffix', 'וּ')],
        )

        aleph_form = _parse_hebrew_word_components(
            '{H1696=דָּבַר=to speak}',
            'אֲדַבֵּר',
            'HVqi1cs',
        )
        self.assertEqual(
            [(part['role'], part['surface']) for part in aleph_form],
            [('prefix', 'אֲ'), ('root', 'דַבֵּר')],
        )

        nun_form = _parse_hebrew_word_components(
            '{H3789=כָּתַב=to write}',
            'נִכְתֹּב',
            'HVqi1cp',
        )
        self.assertEqual(
            [(part['role'], part['surface']) for part in nun_form],
            [('prefix', 'נִ'), ('root', 'כְתֹּב')],
        )

    def test_missing_lemma_letters_are_compared_without_changing_the_word(self):
        cases = (
            ('Numbers', 6, 25, 'H0215', 'אור', 'ו'),
            ('Numbers', 6, 25, 'H6440', 'פנה', 'ה'),
            ('Numbers', 6, 26, 'H5375', 'נשא', 'נ'),
            ('Numbers', 6, 26, 'H7760', 'שום', 'ו'),
            ('Numbers', 6, 26, 'H6440', 'פנה', 'ה'),
            ('Genesis', 1, 7, 'H6213', 'עשה', 'ה'),
        )
        for book, chapter, verse, code, lemma, missing in cases:
            with self.subTest(code=code):
                word = next(
                    word for word in original_text_payload(book, chapter, verse)['words']
                    if any(part.get('strongs_number', '').startswith(code) for part in word['word_components'])
                )
                root = next(part for part in word['word_components'] if part['role'] == 'root')
                comparison = root['lemma_letter_comparisons'][0]['letters']
                self.assertEqual(''.join(letter['glyph'] for letter in comparison), lemma)
                self.assertEqual([letter['glyph'] for letter in comparison if letter['missing']], [missing])
                self.assertEqual([item['source'] for item in root['lemma_letter_comparisons']], ['stepbible'])
                self.assertEqual(
                    [letter['glyph'] for part in word['word_components'] for letter in part['letters']],
                    [letter['glyph'] for letter in word['hebrew_letters']],
                )
                self.assertEqual(word['gematria_value'], sum(letter['value'] for letter in word['hebrew_letters']))

    def test_missing_final_he_in_noun_lemma_requires_an_identified_ending(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        for surface, grammar in (
            ('פָּנָי/ו', 'HNcmpc/Sp3ms'),
            ('פָּנִים', 'HNcmpa'),
        ):
            with self.subTest(surface=surface):
                components = _parse_hebrew_word_components(
                    '{H6440=פָּנֶה=face}/H9023=Ps3m=his' if '/' in surface else '{H6440=פָּנֶה=face}',
                    surface, grammar,
                )
                root = next(part for part in components if part['role'] == 'root')
                letters = root['lemma_letter_comparisons'][0]['letters']
                self.assertEqual(''.join(letter['glyph'] for letter in letters), 'פנה')
                self.assertEqual([letter['glyph'] for letter in letters if letter['missing']], ['ה'])
        for surface, grammar in (('פָּנָי', 'HNcmsa'), ('פָּנֶה', 'HNcmsa'), ('פָּנָי', 'ANcmpc')):
            with self.subTest(surface=surface, grammar=grammar):
                root = _parse_hebrew_word_components('{H6440=פָּנֶה=face}', surface, grammar)[0]
                self.assertNotIn('lemma_letter_comparisons', root)

    def test_missing_lemma_letters_in_varied_verb_forms(self):
        cases = (
            (12, 1, 'לֶךְ', 'H1980', 'הלך', 'ה'),
            (12, 4, 'וַי', 'H1980', 'הלך', 'ה'),
            (2, 15, 'וַי', 'H3947', 'לקח', 'ל'),
            (4, 1, 'וַת', 'H3205', 'ילד', 'י'),
            (1, 22, 'פ', 'H6509', 'פרה', 'ה'),
            (1, 14, 'וְהָי', 'H1961', 'היה', 'ה'),
            (2, 2, 'וַי', 'H3615', 'כלה', 'ה'),
            (1, 9, 'יִק', 'H6960', 'קוה', 'ה'),
            (6, 21, 'קַח', 'H3947', 'לקח', 'ל'),
            (8, 16, 'צֵ', 'H3318', 'יצא', 'י'),
            (3, 16, 'ת', 'H3205', 'ילד', 'י'),
        )
        for chapter, verse, start, code, lemma, missing in cases:
            with self.subTest(chapter=chapter, verse=verse, code=code):
                word = next(
                    word for word in original_text_payload('Genesis', chapter, verse)['words']
                    if word['text'].startswith(start)
                    and any(part.get('strongs_number', '').startswith(code) for part in word['word_components'])
                )
                root = next(part for part in word['word_components'] if part['role'] == 'root')
                letters = root['lemma_letter_comparisons'][0]['letters']
                self.assertEqual(''.join(letter['glyph'] for letter in letters), lemma)
                self.assertEqual([letter['glyph'] for letter in letters if letter['missing']], [missing])
                self.assertEqual(
                    [letter['glyph'] for part in word['word_components'] for letter in part['letters']],
                    [letter['glyph'] for letter in word['hebrew_letters']],
                )

    def test_missing_lemma_letter_requires_unambiguous_supported_verb_form(self):
        from walkasjesus_app.lib.strongs_service import _hebrew_letter_data, _hebrew_missing_lemma_letter

        prefix = {'role': 'prefix', 'analysis_origin': 'inferred', 'morphology_code': 'HVqi3ms', 'surface': 'יִ'}
        for lemma, surface, changes in (
            ('נשא', 'שׂא', {}),
            ('אור', 'אר', {}),
            ('ננן', 'נּן', {}),
            ('נשא', 'שּׂא', {'analysis_origin': 'stepbible'}),
            ('נשא', 'שּׂא', {'morphology_code': 'HNcmsa'}),
        ):
            with self.subTest(lemma=lemma, surface=surface, changes=changes):
                component = {'lemma': lemma, 'letters': _hebrew_letter_data(surface)}
                self.assertEqual(_hebrew_missing_lemma_letter(component, {**prefix, **changes}), [])

    def test_niphal_perfect_segments_prefix_and_endings(self):
        cases = (
            ('Genesis', 3, 5, 'וְנִפְ', [
                ('prefix', 'וְ'), ('prefix', 'נִ'), ('root', 'פְקְח֖'), ('suffix', 'וּ'),
            ]),
            ('Genesis', 9, 14, 'וְנִרְאֲ', [
                ('prefix', 'וְ'), ('prefix', 'נִ'), ('root', 'רְאֲ'), ('suffix', 'תָ֥ה'),
            ]),
            ('Joshua', 7, 14, 'וְנִקְרַ', [
                ('prefix', 'וְ'), ('prefix', 'נִ'), ('root', 'קְרַבְ'), ('suffix', 'תֶּ֥ם'),
            ]),
            ('Joshua', 11, 11, 'נוֹתַ', [
                ('prefix', 'נ'), ('root', 'וֹתַ֖ר'),
            ]),
            ('Job', 21, 6, 'וְנִבְ', [
                ('prefix', 'וְ'), ('prefix', 'נִ'), ('root', 'בְהָ֑לְ'), ('suffix', 'תִּי'),
            ]),
        )
        for book, chapter, verse, start, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse):
                word = next(word for word in original_text_payload(book, chapter, verse)['words']
                            if word['text'].startswith(start))
                self.assertEqual([(part['role'], part['surface']) for part in word['word_components']], expected)

    def test_niphal_perfect_weak_forms_and_unmatched_forms(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H5358=נָקַם=avenge}', 'נִקַּמְתִּי', 'HVNp1cs',
             [('prefix', 'נִ'), ('root', 'קַּמְ'), ('suffix', 'תִּי')]),
            ('{H1540=גָּלָה=reveal}', 'נִגְלֵיתִי', 'HVNp1cs',
             [('prefix', 'נִ'), ('root', 'גְלֵי'), ('suffix', 'תִי')]),
            ('{H5352=נָקָה=clear}', 'נִקָּתָה', 'HVNp3fs',
             [('prefix', 'נִ'), ('root', 'קָּ'), ('suffix', 'תָה')]),
            ('{H5162=נָחַם=relent}', 'נִחַם', 'HVNp3ms',
             [('prefix', 'נִ'), ('root', 'חַם')]),
            ('{H5437=סָבַב=turn}', 'נָסַבּוּ', 'HVNp3cp',
             [('prefix', 'נָ'), ('root', 'סַבּ'), ('suffix', 'וּ')]),
            ('{H3498=יָתַר=remain}', 'נֹתְרוּ', 'HVNp3cp',
             [('prefix', 'נֹ'), ('root', 'תְר'), ('suffix', 'וּ')]),
            ('{H6381=פָּלָא=marvel}', 'נִפְלְאַתָה', 'HVNp3fs',
             [('prefix', 'נִ'), ('root', 'פְלְאַ'), ('suffix', 'תָה')]),
            ('{H5358=נָקַם=avenge}', 'נִקַמְתִּי', 'HVNp1cs',
             [('root', 'נִקַמְתִּי')]),
            ('{H5437=סָבַב=turn}', 'נְסַבוּ', 'HVNp3cp',
             [('root', 'נְסַבוּ')]),
            ('{H6491=פָּקַח=open}', 'נִפְקְחוּ', 'HVqp3cp',
             [('root', 'נִפְקְחוּ')]),
            ('{H3789=כָּתַב=write}', 'נִפְקְחוּ', 'HVNp3cp',
             [('root', 'נִפְקְחוּ')]),
            ('{H6491=פָּקַח=open}', 'נִפְקַח', 'HVNp3cp',
             [('root', 'נִפְקַח')]),
            ('{H3045=יָדַע=know}', 'נְוָדַע', 'HVNp3ms',
             [('root', 'נְוָדַע')]),
        )
        for raw, surface, grammar, expected in cases:
            with self.subTest(surface=surface, grammar=grammar, raw=raw):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], expected)

    def test_genesis_26_35_segments_inflections_and_section_marker(self):
        words = original_text_payload('Genesis', 26, 35)['words']
        self.assertEqual(
            [[(part['role'], part['surface']) for part in word['word_components'] if part['surface']]
             for word in words],
            [
                [('prefix', 'וַ'), ('prefix', 'תִּ'), ('root', 'הְיֶ֖י'), ('suffix', 'ןָ')],
                [('root', 'מֹ֣רַ'), ('suffix', 'ת')],
                [('root', 'ר֑וּחַ')],
                [('prefix', 'לְ'), ('root', 'יִצְחָ֖ק')],
                [('prefix', 'וּ'), ('prefix', 'לְ'), ('root', 'רִבְקָֽה'), ('grammatical', 'ס')],
            ],
        )
        self.assertEqual(words[-1]['hebrew_letters'][-1]['is_section_marker'], True)
        self.assertEqual(words[-1]['gematria_value'], 343)
        self.assertEqual(words[-1]['text'], 'וּלְרִבְקָֽה׃ ס')

    def test_inflection_splitting_is_guarded_by_grammar_and_lemma(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H7392=רָכַב=ride}', 'תִּרְכַּ֙בְנָה֙', 'HVqw3fp',
             [('prefix', 'תִּ'), ('root', 'רְכַּ֙בְ'), ('suffix', 'נָה֙')]),
            ('{H5397=נְשָׁמָה=breath}', 'נִשְׁמַ֣ת', 'HNcfsc',
             [('root', 'נִשְׁמַ֣'), ('suffix', 'ת')]),
            ('{H5397=נְשָׁמָה=breath}', 'נִשְׁמַ֣ת', 'HNcfsa',
             [('root', 'נִשְׁמַ֣ת')]),
            ('{H1980=הָלַךְ=walk}', 'תִּרְכַּ֙בְנָה֙', 'HVqw3fp',
             [('root', 'תִּרְכַּ֙בְנָה֙')]),
        )
        for raw, surface, grammar, expected in cases:
            with self.subTest(surface=surface, grammar=grammar, raw=raw):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], expected)

    def test_paragraph_marker_is_not_a_word_letter(self):
        word = original_text_payload('Genesis', 1, 5)['words'][-1]
        self.assertEqual(word['word_components'][-1]['strongs_number'], 'H9017')
        self.assertEqual(word['word_components'][-1]['role'], 'grammatical')
        self.assertTrue(word['hebrew_letters'][-1]['is_section_marker'])
        self.assertEqual(word['gematria_value'], 13)

    def test_tagged_hebrew_punctuation_is_shown_as_its_actual_symbol(self):
        cases = (
            ('Hosea', 2, 3, 'hebrew', 'H9016', '׃'),
            ('Genesis', 1, 2, 'english', 'H9014', '־'),
            ('Genesis', 1, 5, 'english', 'H9015', '׀'),
            ('Genesis', 1, 5, 'english', 'H9017', 'פ'),
            ('Genesis', 26, 35, 'english', 'H9018', 'ס'),
            ('Numbers', 10, 34, 'english', 'H9019', '׆'),
        )
        for book, chapter, verse, system, code, symbol in cases:
            with self.subTest(code=code):
                words = original_text_payload(book, chapter, verse, system)['words']
                word = next(word for word in words if any(part['strongs_number'] == code for part in word['word_components']))
                component = next(part for part in word['word_components'] if part['strongs_number'] == code)
                self.assertIn(symbol, word['text'])
                self.assertEqual(component.get('display_surface') or component['surface'], symbol)
                self.assertEqual(component['role'], 'grammatical')
                self.assertEqual(component['gematria_value'], 0)

    def test_missing_tagged_punctuation_is_not_invented(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        parts = _parse_hebrew_word_components('{H0001=אָב=father}\\H9016=׃=verseEnd', 'אָב', 'HNcmsa')
        self.assertNotIn('display_surface', parts[-1])

    def test_prepositions_and_particles_use_grammar_when_components_align(self):
        cases = (
            ('Genesis', 24, 61, 'עַל', [('grammatical', 'עַל')]),
            ('Genesis', 8, 3, 'מֵעַ', [('prefix', 'מֵ'), ('grammatical', 'עַ֥ל')]),
            ('Leviticus', 19, 18, 'לֹֽא', [('grammatical', 'לֹֽא')]),
            ('Numbers', 6, 25, 'אֵלֶ', [('grammatical', 'אֵלֶ֖י'), ('suffix', 'ךָ')]),
            ('Exodus', 20, 2, 'אֲשֶׁ', [('grammatical', 'אֲשֶׁ֧ר')]),
            ('Exodus', 20, 2, 'מֵאֶ', [('prefix', 'מֵ'), ('root', 'אֶ֥רֶץ')]),
        )
        for book, chapter, verse, start, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse, start=start):
                word = next(word for word in original_text_payload(book, chapter, verse)['words']
                            if word['text'].startswith(start))
                self.assertEqual(
                    [(part['role'], part['surface']) for part in word['word_components'] if part['surface']],
                    expected,
                )

    def test_job_12_6_colors_word_parts(self):
        words = original_text_payload('Job', 12, 6)['words']
        self.assertEqual(
            [[(part['role'], part['surface']) for part in word['word_components'] if part['surface']]
             for word in words],
            [
                [('prefix', 'יִ'), ('root', 'שְׁלָ֤י'), ('suffix', 'וּ')],
                [('root', 'אֹֽהָלִ֨'), ('suffix', 'ים')],
                [('prefix', 'לְ'), ('root', 'שֹׁ֥דְדִ֗'), ('suffix', 'ים')],
                [('prefix', 'וּֽ֭'), ('root', 'בַטֻּח'), ('suffix', 'וֹת')],
                [('prefix', 'לְ'), ('prefix', 'מַ'), ('root', 'רְגִּ֣יזֵ'), ('suffix', 'י')],
                [('root', 'אֵ֑ל')],
                [('prefix', 'לַ'), ('grammatical', 'אֲשֶׁ֤ר')],
                [('prefix', 'הֵ'), ('root', 'בִ֖יא')],
                [('root', 'אֱל֣וֹהַּ')],
                [('prefix', 'בְּ'), ('root', 'יָדֽ'), ('suffix', 'וֹ')],
            ],
        )

    def test_job_12_6_inflections_require_matching_grammar_and_lemma(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H0935=בּוֹא=come}', 'הֵבִיא', 'HVqp3ms'),
            ('{H3789=כָּתַב=write}', 'הֵבִיא', 'HVhp3ms'),
            ('{H7703=שָׁדַד=ruin}', 'שֹׁדְדִים', 'HVqrmsa'),
            ('{H3789=כָּתַב=write}', 'שֹׁדְדִים', 'HVqrmpa'),
            ('{H0987=בַּטֻּחוֹת=security}', 'בַטֻּחוֹת', 'HNcfsa'),
            ('{H3789=כָּתַב=write}', 'בַטֻּחוֹת', 'HNcfpa'),
            ('{H0987=בַּטֻּחוֹת=security}', 'בַטֻּחות', 'HNcfpa'),
        )
        for raw, surface, grammar in cases:
            with self.subTest(raw=raw, surface=surface, grammar=grammar):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

    def test_hiphil_perfect_prefix_preserves_attached_object_suffix(self):
        word = next(word for word in original_text_payload('Psalms', 78, 71)['words']
                    if word['text'].startswith('הֱ֫בִיא'))
        self.assertEqual(
            [(part['role'], part['surface']) for part in word['word_components']],
            [('prefix', 'הֱ֫'), ('root', 'בִיא֥'), ('suffix', 'וֹ')],
        )
        self.assertEqual(word['word_components'][-1]['strongs_number'], 'H9033')

    def test_hiphil_participles_and_additional_imperfect_forms(self):
        cases = (
            ('Exodus', 6, 7, 'הַמּוֹצִ', [('prefix', 'הַ'), ('prefix', 'מּ'), ('root', 'וֹצִ֣יא')]),
            ('Isaiah', 8, 17, 'הַמַּסְתִּ', [('prefix', 'הַ'), ('prefix', 'מַּ'), ('root', 'סְתִּ֥יר')]),
            ('Isaiah', 8, 19, 'וְהַמַּהְ', [
                ('prefix', 'וְ'), ('prefix', 'הַ'), ('prefix', 'מַּ'), ('root', 'הְגִּ֑'), ('suffix', 'ים'),
            ]),
            ('Job', 12, 6, 'לְמַרְ', [('prefix', 'לְ'), ('prefix', 'מַ'), ('root', 'רְגִּ֣יזֵ'), ('suffix', 'י')]),
            ('Judges', 6, 12, 'וַיֵּרָ', [('prefix', 'וַ'), ('prefix', 'יֵּ'), ('root', 'רָ֥א')]),
            ('Proverbs', 3, 5, 'תִּשָּׁ', [('prefix', 'תִּ'), ('root', 'שָּׁעֵֽן')]),
            ('Joshua', 1, 9, 'תֵּחָ', [('prefix', 'תֵּ'), ('root', 'חָ֑ת')]),
            ('Ruth', 1, 16, 'תִּפְגְּ', [('prefix', 'תִּ'), ('root', 'פְגְּעִ'), ('suffix', 'י')]),
            ('Ruth', 1, 16, 'תֵּלְכִ', [('prefix', 'תֵּ'), ('root', 'לְכִ֜'), ('suffix', 'י')]),
            ('Ruth', 1, 16, 'תָּלִ', [('prefix', 'תָּ'), ('root', 'לִ֙ינִ'), ('suffix', 'י֙')]),
            ('Joshua', 1, 9, 'צִוִּ', [('root', 'צִוִּי'), ('suffix', 'תִ֙י'), ('suffix', 'ךָ֙')]),
            ('Malachi', 3, 6, 'בְּנֵ', [('root', 'בְּנֵֽ'), ('suffix', 'י')]),
            ('Isaiah', 8, 19, 'דִּרְשׁ', [('root', 'דִּרְשׁ֤'), ('suffix', 'וּ')]),
        )
        for book, chapter, verse, start, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse, start=start):
                word = next(word for word in original_text_payload(book, chapter, verse)['words']
                            if word['text'].startswith(start))
                self.assertEqual(
                    [(part['role'], part['surface']) for part in word['word_components'] if part['surface']],
                    expected,
                )

    def test_hiphil_participle_does_not_split_nominal_or_unmatched_lemmas(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H4945=מַשְׁקֶה=cupbearer}', 'מַשְׁקֶה', 'HVhrmsa'),
            ('{H3789=כָּתַב=write}', 'מּוֹצִיא', 'HVhrmsa'),
            ('{H3318=יָצָא=go out}', 'מּוֹצִיא', 'HVqrmsa'),
            ('{H3789=כָּתַב=write}', 'תִּפְגְּעִי', 'HVqi2fs'),
            ('{H1696=דָּבַר=speak}', 'מּוֹצִיא', 'HVhrmsa'),
            ('{H3789=כָּתַב=write}', 'צִוִּיתִי', 'HVpp1cs'),
            ('{H2865=חָתַת=be dismayed}', 'תֵּחֶת', 'HVNj2ms'),
            ('{H4945=מַשְׁקֶה=cupbearer}', 'מַשְׁקִים', 'HVhrmpa'),
            ('{H1121=בֵּן=son}', 'בְּנֵי', 'HNcmsc'),
            ('{H1875=דָּרַשׁ=seek}', 'דִּרְשׁו', 'HVqv2mp'),
        )
        for raw, surface, grammar in cases:
            with self.subTest(surface=surface, grammar=grammar, raw=raw):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

    def test_construct_ending_preserves_tagged_possessive_suffix(self):
        word = next(
            word for word in original_text_payload('Genesis', 2, 2)['words']
            if any(candidate['strongs_number'] == 'H4399' for candidate in word['candidates'])
        )
        self.assertEqual(
            [(part['role'], part['surface']) for part in word['word_components']],
            [('root', 'מְלַאכְ'), ('suffix', 'תּ֖'), ('suffix', 'וֹ')],
        )
        self.assertEqual(word['word_components'][-1]['strongs_number'], 'H9023')

    def test_irregular_daughter_plural_preserves_prefixes_and_possessive_suffixes(self):
        cases = (
            (28, 1, [('prefix', 'מִ'), ('root', 'בְּנ֥'), ('suffix', 'וֹת')]),
            (28, 2, [('prefix', 'מִ'), ('root', 'בְּנ֥'), ('suffix', 'וֹת')]),
            (19, 8, [('root', 'בָנ֗'), ('suffix', 'וֹת')]),
            (31, 26, [('root', 'בְּנֹ'), ('suffix', 'תַ֔'), ('suffix', 'י')]),
            (19, 14, [('root', 'בְנֹ'), ('suffix', 'תָ֗י'), ('suffix', 'ו')]),
            (31, 31, [('root', 'בְּנ'), ('suffix', 'וֹתֶ֖י'), ('suffix', 'ךָ')]),
            (29, 18, [('root', 'בִּתְּ'), ('suffix', 'ךָ֖')]),
        )
        for chapter, verse, expected in cases:
            with self.subTest(chapter=chapter, verse=verse):
                word = next(word for word in original_text_payload('Genesis', chapter, verse)['words']
                            if any(part['strongs_number'].startswith('H1323')
                                   for part in word['word_components']))
                self.assertEqual(
                    [(part['role'], part['surface']) for part in word['word_components'] if part['surface']],
                    expected,
                )

    def test_irregular_daughter_plural_requires_matching_lemma_and_grammar(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H1323G=בַּת=daughter}', 'בְּנוֹת', 'HNcfsa'),
            ('{H1121=בַּת=other}', 'בְּנוֹת', 'HNcfpc'),
            ('{H1323G=אֵם=mother}', 'בְּנוֹת', 'HNcfpc'),
            ('{H1323G=בַּת=daughter}', 'בְּנוֹת', 'HNcmpa'),
        )
        for raw, surface, grammar in cases:
            with self.subTest(raw=raw, surface=surface, grammar=grammar):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

    def test_irregular_sister_plural_preserves_possessives_and_singular(self):
        cases = (
            ('Job', 1, 4, [('root', 'אַחְיֽ'), ('suffix', 'וֹתֵי'), ('suffix', 'הֶ֔ם')]),
            ('Joshua', 2, 13, [('root', 'אַחְי'), ('suffix', 'וֹתַ֔'), ('suffix', 'י')]),
            ('ChroniclesFirstBook', 2, 16, [
                ('prefix', 'וְ'), ('root', 'אַחְי'), ('suffix', 'וֹתֵי'), ('suffix', 'הֶ֖ם'),
            ]),
            ('Hosea', 2, 1, [
                ('prefix', 'וְ'), ('prefix', 'לַ'), ('root', 'אֲחֽ'), ('suffix', 'וֹתֵי'), ('suffix', 'כֶ֖ם'),
            ]),
            ('Ezekiel', 16, 52, [('root', 'אַחְי'), ('suffix', 'וֹתֵֽ'), ('suffix', 'ךְ')]),
            ('Exodus', 2, 4, [('root', 'אֲחֹת֖'), ('suffix', 'וֹ')]),
        )
        for book, chapter, verse, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse):
                word = next(word for word in reversed(original_text_payload(book, chapter, verse)['words'])
                            if any(part['strongs_number'].startswith('H0269')
                                   for part in word['word_components']))
                self.assertEqual(
                    [(part['role'], part['surface']) for part in word['word_components'] if part['surface']],
                    expected,
                )

    def test_sister_plural_requires_matching_lemma_and_grammar(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        for raw, grammar in (
            ('{H0269=אָחוֹת=sister}', 'HNcfsc'),
            ('{H0269=אָחוֹת=sister}', 'HNcmpc'),
            ('{H1323=אָחוֹת=other}', 'HNcfpc'),
            ('{H0269=בַּת=other}', 'HNcfpc'),
        ):
            with self.subTest(raw=raw, grammar=grammar):
                parts = _parse_hebrew_word_components(raw, 'אַחְיוֹתֵי', grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', 'אַחְיוֹתֵי')])

    def test_additional_inflections_found_in_old_testament_samples(self):
        cases = (
            ('Genesis', 4, 22, 'יָֽלְדָ', [('root', 'יָֽלְדָ'), ('suffix', 'ה֙')]),
            ('Exodus', 2, 4, 'וַתֵּתַ', [
                ('prefix', 'וַ'), ('prefix', 'תֵּתַ'), ('root', 'צַּ֥ב'),
            ]),
            ('Deuteronomy', 4, 2, 'תֹסִ', [('prefix', 'תֹ'), ('root', 'סִ֗פ'), ('suffix', 'וּ')]),
            ('Deuteronomy', 4, 2, 'מְצַו', [('prefix', 'מְ'), ('root', 'צַוֶּ֣ה')]),
            ('Joshua', 2, 13, 'וְהִצַּ', [
                ('prefix', 'וְ'), ('prefix', 'הִ'), ('root', 'צַּלְ'), ('suffix', 'תֶּ֥ם'),
            ]),
            ('KingsSecondBook', 6, 16, 'רַבִּ', [('root', 'רַבִּ'), ('suffix', 'ים֙')]),
            ('Ruth', 2, 12, 'שְׁלֵמָ', [('root', 'שְׁלֵמָ֗'), ('suffix', 'ה')]),
            ('Ruth', 2, 12, 'כְּנָפָ', [('root', 'כְּנָפָֽ'), ('suffix', 'י'), ('suffix', 'ו')]),
            ('Ezekiel', 16, 52, 'שְׂאִ', [('root', 'שְׂאִ֣'), ('suffix', 'י')]),
            ('Ezekiel', 16, 52, 'בְּחַטֹּא', [
                ('prefix', 'בְּ'), ('root', 'חַטֹּא'), ('suffix', 'תַ֛יִ'), ('suffix', 'ךְ'),
            ]),
            ('Hosea', 2, 3, 'עֲרֻמָּ', [('root', 'עֲרֻמָּ֔'), ('suffix', 'ה')]),
            ('Hosea', 2, 3, 'הִוָּ', [
                ('prefix', 'הִ'), ('root', 'וָּֽלְדָ֑'), ('suffix', 'הּ'),
            ]),
        )
        for book, chapter, verse, start, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse, start=start):
                word = next(word for word in original_text_payload(book, chapter, verse)['words']
                            if word['text'].startswith(start))
                self.assertEqual(
                    [(part['role'], part['surface']) for part in word['word_components'] if part['surface']],
                    expected,
                )

    def test_additional_inflections_require_matching_grammar_and_stems(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H6213=עָשָׂה=do}', 'עָשָׂה', 'HVqp3fs'),
            ('{H3205=יָלַד=bear}', 'יָלְדָה', 'HVqp3ms'),
            ('{H5337=נָצַל=rescue}', 'הִצַלְתֶּם', 'HVhq2mp'),
            ('{H3254=יָסַף=add}', 'תַסִפוּ', 'HVhi2mp'),
            ('{H6680=צָוָה=command}', 'מְצַוֶּה', 'HVqrmsa'),
            ('{H7227=רַב=many}', 'רַבִּים', 'HNcmsa'),
            ('{H7227=רַב=many}', 'רַבִּים', 'HAafsa'),
            ('{H3789=כָּתַב=write}', 'שְׂאִי', 'HVqv2fs'),
            ('{H3320=יָצַב=stand}', 'תֵּתַצַּב', 'HVtw3ms'),
            ('{H2403=חַטָּאת=sin}', 'חַטֹּאתַיִ', 'HNcfsc'),
            ('{H0269=אָחוֹת=sister}', 'אַחְיוֹתֵי', 'HNcfsc'),
            ('{H3671=כָּנָף=wing}', 'כְּנָפָי', 'HNcfsc'),
            ('{H3205=יָלַד=bear}', 'הִוָּלְדָ', 'HVqcc'),
            ('{H3205=כָּתַב=write}', 'הִוָּלְדָ', 'HVNcc'),
        )
        for raw, surface, grammar in cases:
            with self.subTest(raw=raw, surface=surface, grammar=grammar):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

    def test_dual_absolute_ending_is_separated_only_for_dual_grammar(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        raw = '{H3671=כָּנָף=wing}'
        surface = 'כְּנָפַיִם'
        parts = _parse_hebrew_word_components(raw, surface, 'HNcfda')
        self.assertEqual([(part['role'], part['surface']) for part in parts], [
            ('root', 'כְּנָפַ'), ('suffix', 'יִם'),
        ])
        parts = _parse_hebrew_word_components(raw, surface, 'HNcfsa')
        self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

    def test_torah_inflections_preserve_lexical_and_grammatical_parts(self):
        cases = (
            ('Genesis', 8, 3, 'וַיָּשׁ', [('prefix', 'וַ'), ('prefix', 'יָּ'), ('root', 'שֻׁ֧ב'), ('suffix', 'וּ')]),
            ('Exodus', 20, 2, 'הוֹצֵא', [('prefix', 'ה'), ('root', 'וֹצֵא'), ('suffix', 'תִ֛י'), ('suffix', 'ךָ')]),
            ('Leviticus', 26, 36, 'מְנֻ', [('root', 'מְנֻֽסַ'), ('suffix', 'ת')]),
            ('Numbers', 6, 24, 'יְבָרֶ', [('prefix', 'יְ'), ('root', 'בָרֶכְ'), ('suffix', 'ךָ֥')]),
            ('Deuteronomy', 6, 5, 'וְאָ֣הַב', [('prefix', 'וְ'), ('root', 'אָ֣הַבְ'), ('suffix', 'תָּ֔')]),
            ('Genesis', 2, 2, 'וַיִּשְׁ', [('prefix', 'וַ'), ('prefix', 'יִּ'), ('root', 'שְׁבֹּת֙')]),
            ('Genesis', 24, 61, 'וַתִּרְ', [('prefix', 'וַ'), ('prefix', 'תִּ'), ('root', 'רְכַּ֙בְ'), ('suffix', 'נָה֙')]),
            ('Exodus', 20, 12, 'יַאֲרִ', [('prefix', 'יַ'), ('root', 'אֲרִכ֣'), ('suffix', 'וּ'), ('suffix', 'ן')]),
            ('Exodus', 6, 7, 'וִֽידַע', [('prefix', 'וִֽ'), ('root', 'ידַעְ'), ('suffix', 'תֶּ֗ם')]),
            ('Leviticus', 19, 18, 'וְאָֽהַב', [('prefix', 'וְ'), ('root', 'אָֽהַבְ'), ('suffix', 'תָּ֥')]),
            ('Leviticus', 19, 3, 'תִּשְׁ', [('prefix', 'תִּ'), ('root', 'שְׁמֹ֑ר'), ('suffix', 'וּ')]),
            ('Numbers', 6, 25, 'יָאֵ', [('prefix', 'יָ'), ('root', 'אֵ֨ר')]),
            ('Numbers', 15, 40, 'וַעֲשׂ', [('prefix', 'וַ'), ('root', 'עֲשִׂי'), ('suffix', 'תֶ֖ם')]),
            ('Deuteronomy', 5, 16, 'אָבִ', [('root', 'אָבִ֙י'), ('suffix', 'ךָ֙')]),
            ('Deuteronomy', 5, 16, 'יַאֲרִ', [('prefix', 'יַ'), ('root', 'אֲרִיכֻ֣'), ('suffix', 'ן')]),
            ('Deuteronomy', 6, 4, 'אֱלֹהֵ', [('root', 'אֱלֹהֵ֖י'), ('suffix', 'נוּ')]),
            ('Leviticus', 26, 36, 'וְהַנִּשְׁ', [
                ('prefix', 'וְ'), ('prefix', 'הַ'), ('prefix', 'נִּ'),
                ('root', 'שְׁאָרִ֣'), ('suffix', 'ים'),
            ]),
            ('Genesis', 24, 61, 'וַתֵּלַ', [('prefix', 'וַ'), ('prefix', 'תֵּ'), ('root', 'לַ֖כְ'), ('suffix', 'נָה')]),
            ('Genesis', 24, 61, 'וַיִּקַּ', [('prefix', 'וַ'), ('prefix', 'יִּ'), ('root', 'קַּ֥ח')]),
            ('Genesis', 24, 61, 'וְנַעֲ', [('prefix', 'וְ'), ('root', 'נַעֲרֹ'), ('suffix', 'תֶ֗י'), ('suffix', 'הָ')]),
            ('Leviticus', 19, 18, 'תִקֹּ', [('prefix', 'תִ'), ('root', 'קֹּ֤ם')]),
            ('Numbers', 6, 25, 'וִֽיחֻ', [
                ('prefix', 'וִֽ'), ('prefix', 'י'), ('root', 'חֻנֶּֽ'), ('suffix', 'ךָּ'), ('grammatical', 'ס'),
            ]),
        )
        for book, chapter, verse, start, expected in cases:
            with self.subTest(book=book, chapter=chapter, verse=verse, start=start):
                word = next(word for word in original_text_payload(book, chapter, verse)['words']
                            if word['text'].startswith(start))
                parts = [(part['role'], part['surface']) for part in word['word_components'] if part['surface']]
                self.assertEqual(parts, expected)

    def test_inflection_rules_leave_unmatched_or_incompatible_forms_intact(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        cases = (
            ('{H3045=יָדַע=know}', 'יְדַעְתֶּן', 'HVqp2fp',
             [('root', 'יְדַעְ'), ('suffix', 'תֶּן')]),
            ('{H3045=יָדַע=know}', 'יְדַעְתֶּן', 'HVqp3ms',
             [('root', 'יְדַעְתֶּן')]),
            ('{H3789=כָּתַב=write}', 'יְדַעְתֶּם', 'HVqp2mp',
             [('root', 'יְדַעְתֶּם')]),
            ('{H7604=שָׁאַר=remain}', 'נִשְׁאָרִים', 'HVqrmpa',
             [('root', 'נִשְׁאָרִים')]),
            ('{H3789=כָּתַב=write}', 'נִשְׁאָרִים', 'HVNrmpa',
             [('root', 'נִשְׁאָרִים')]),
            ('{H5358=נָקַם=avenge}', 'תִקֹם', 'HVqi2ms',
             [('root', 'תִקֹם')]),
            ('{H2603=חָנַן=be gracious}', 'יְחַנֶךָ', 'HVqi3ms',
             [('root', 'יְחַנֶךָ')]),
            ('{H0748=אָרַךְ=lengthen}', 'יַאֲרִיַכְ', 'HVhj3ms',
             [('root', 'יַאֲרִיַכְ')]),
        )
        for raw, surface, grammar, expected in cases:
            with self.subTest(surface=surface, grammar=grammar, raw=raw):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], expected)

    def test_stem_prefix_splitting_requires_morphology_and_matching_root(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        for grammar, surface in (('HVqp3ms', 'הִתְהַלֶּךְ'), ('HVtp3ms', 'הִתְחַבֵּא')):
            with self.subTest(grammar=grammar, surface=surface):
                parts = _parse_hebrew_word_components('{H1980I=הָלַךְ=walk}', surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

    def test_hebrew_letter_sounds_include_vowels_and_shin_dot(self):
        from walkasjesus_app.lib.strongs_service import _hebrew_letter_data

        for glyph, name, sound in (
            ('שָׁ', 'Shin', 'shā'), ('שָׁ', 'Shin', 'shā'),
            ('שָׂ', 'Sin', 'sā'), ('בַּ', 'Bet', 'ba'),
            ('וּ', 'Vav', 'ū'), ('וֹ', 'Vav', 'ō'),
        ):
            with self.subTest(glyph=glyph):
                letter = _hebrew_letter_data(glyph)[0]
                self.assertEqual(letter['name'], name)
                self.assertEqual(letter['sound'], sound)

    def test_hebrew_word_details_include_affixes_letters_and_gematria(self):
        leviticus_word = original_text_payload('Leviticus', 26, 36)['words'][1]

        self.assertEqual(leviticus_word['gematria_value'], 62)
        self.assertEqual(
            [(part['role'], part['surface']) for part in leviticus_word['word_components']],
            [('prefix', 'בָּ'), ('suffix', 'כֶ֔ם')],
        )
        self.assertEqual(
            leviticus_word['word_components'][1]['morphology_description'],
            'Object suffix: 2nd person masculine plural',
        )
        self.assertEqual([letter['value'] for letter in leviticus_word['hebrew_letters']], [2, 20, 40])

        genesis_word = original_text_payload('Genesis', 1, 1)['words'][0]
        self.assertEqual(genesis_word['gematria_value'], 913)
        self.assertEqual([part['role'] for part in genesis_word['word_components']], ['prefix', 'root'])
        self.assertEqual(
            [item['description'] for item in genesis_word['grammar_details']],
            ['preposition', 'common noun, feminine, singular, absolute'],
        )

        dutch_genesis_word = localized_original_text_payload('Genesis', 1, 1, 'nl')['words'][0]
        self.assertEqual(dutch_genesis_word['word_components'][1]['local_gloss'], 'beginne')

    def test_service_meanings_are_separate_from_occurrence_glosses(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        genesis = localized_original_text_payload('Genesis', 1, 1, 'nl')['words'][0]
        prefix = genesis['word_components'][0]
        self.assertEqual(prefix['strongs_number'], 'H9003')
        self.assertEqual(prefix['gloss'], 'in')
        self.assertIn('met', prefix['possible_meanings']['nl'].split(', '))
        self.assertEqual(genesis['word_components'][1]['local_gloss'], 'beginne')

        conjunction = original_text_payload('Genesis', 1, 3)['words'][0]['word_components'][0]
        self.assertEqual(conjunction['strongs_number'], 'H9001')
        self.assertEqual(conjunction['possible_meanings']['nl'].split(', '), [
            'en', 'maar', 'opdat', 'zodat', 'doordat',
        ])
        other_conjunction = original_text_payload('Genesis', 1, 2)['words'][0]['word_components'][0]
        self.assertEqual(other_conjunction['possible_meanings'], conjunction['possible_meanings'])
        for code, letter, gloss, meaning in (
            ('H9004', 'כ', 'like', 'zoals'),
            ('H9005', 'ל', 'to', 'voor'),
            ('H9006', 'מ', 'from', 'uit'),
        ):
            with self.subTest(code=code):
                part = _parse_hebrew_word_components(f'{code}={letter}={gloss}')[0]
                self.assertIn(meaning, part['possible_meanings']['nl'].split(', '))

    def test_waw_suffix_meanings_follow_morphology_not_the_letter_alone(self):
        from walkasjesus_app.lib.strongs_service import _parse_hebrew_word_components

        for raw, surface, grammar, expected in (
            ('{H3027=יָד=hand}/H9023=Ps3m=his', 'יָד/וֹ', 'HNcmsc/Sp3ms', 'zijn'),
            ('H9005=ל=to/{H9033=Os3m=him}', 'ל/וֹ', 'HR/Sp3ms', 'hem'),
            ('{H3205=יָלַד=beget}/H9043=Ss3m=he', 'הוֹלִיד/וֹ', 'HVhcc/Sp3ms', 'hij'),
            ('{H1980=הָלַךְ=walk}', 'הָלְכוּ', 'HVqp3cp', 'zij'),
            ('{H1980=הָלַךְ=walk}', 'הִלְכוּ', 'HVqv2mp', 'jullie'),
        ):
            with self.subTest(grammar=grammar):
                parts = _parse_hebrew_word_components(raw, surface, grammar)
                suffix = parts[-1]
                self.assertEqual(suffix['role'], 'suffix')
                self.assertIn(expected, suffix['possible_meanings']['nl'])

        directional = _parse_hebrew_word_components(
            '{H0776=אֶרֶץ=land}/H9011=ה=to', 'אַרְצָ/ה', 'HNcfsa/Sd'
        )[-1]
        self.assertEqual(directional['role'], 'suffix')
        self.assertIn('naar', directional['possible_meanings']['nl'])
        subject_suffix = original_text_payload('Genesis', 2, 4)['words'][4]['word_components'][-1]
        self.assertEqual(subject_suffix['strongs_number'], 'H9048')
        self.assertEqual(subject_suffix['role'], 'suffix')

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch')
    def test_dutch_payload_localizes_grammatical_component_glosses(self, mock_translate_batch):
        cache.clear()
        mock_translate_batch.side_effect = lambda texts, language, **kwargs: [f'NL: {text}' for text in texts]
        word = localized_original_text_payload('Leviticus', 26, 36, 'nl')['words'][1]

        self.assertEqual([part['local_gloss'] for part in word['word_components']], ['NL: in', 'jullie'])
        self.assertTrue(word['word_components'][1]['local_description'].startswith('NL: '))
        self.assertNotEqual(
            word['word_components'][1]['local_description'],
            word['word_components'][1]['morphology_description'],
        )
        self.assertTrue(all(item['local_description'].startswith('NL: ') for item in word['grammar_details']))

        genesis = localized_original_text_payload('Genesis', 1, 1, 'nl')['words'][0]
        self.assertEqual(genesis['local_gloss'], 'beginne')
        self.assertEqual(genesis['word_components'][1]['local_gloss'], 'beginne')

    def test_dutch_payload_adds_statenvertaling_glosses_and_usage(self):
        payload = localized_original_text_payload('Exodus', 1, 1, 'nl')
        words = payload['words']

        self.assertEqual(payload['local_language'], 'nl')
        self.assertEqual(words[2]['local_gloss'], 'zonen')
        # Untagged words still fall back to the most common Statenvertaling rendering.
        self.assertTrue(all(word['local_gloss'] for word in words if word['has_candidates']))

        candidate = words[2]['candidates'][0]
        usage = candidate['local_usage']
        self.assertGreater(len(usage), 3)
        self.assertIn('zoon', [item['label'] for item in usage])
        self.assertGreater(usage[0]['count'], usage[-1]['count'])
        self.assertGreater(len(usage[0]['references']), 100)

        # Hebrew usage outline nodes have non-zero counts and references
        self.assertGreater(candidate['usage_outline'][0]['count'], 0)
        self.assertGreater(len(candidate['usage_outline'][0]['references']), 0)

    def test_english_payload_is_unchanged(self):
        payload = localized_original_text_payload('Exodus', 1, 1, 'en')

        self.assertNotIn('local_language', payload)
        self.assertNotIn('local_gloss', payload['words'][2])


class LocalStatenvertalingBibleTestCase(SimpleTestCase):
    def test_serves_verses_from_bundled_data(self):
        bible = LocalStatenvertalingBible('svv-statenvertaling')

        self.assertEqual(bible.language, 'nl')
        self.assertEqual(bible.abbreviation, 'SV')
        self.assertTrue(bible.is_local_source)
        self.assertEqual(
            bible.verses(BibleLibBibleBooks['Genesis'], 1, 1, 1, 1),
            'In den beginne schiep God den hemel en de aarde.',
        )

    def test_is_registered_as_a_selectable_translation(self):
        bible_ids = {getattr(bible, 'id', '') for bible in BibleTranslation().all()}

        self.assertIn('svv-statenvertaling', bible_ids)


class NcvStrongLinksTestCase(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch('walkasjesus_app.lib.ncv_links._ncv_tables', return_value=Path(self.directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        _ncv_occurrences.cache_clear()
        self.addCleanup(_ncv_occurrences.cache_clear)
        tables = {
            'GrWoorden.csv': 'id,strong\n1,346\n2,1519\n3,[346]\n',
            'CGT.csv': (
                'vid,Woord,id\n40001001,1,1\n49001010,1,1\n'
                '49001010,2,2\n40001002,1,3\n'
            ),
            'HeWoorden.csv': 'id,strong\n1,7225\n2,430\n3,1254\n',
            'bhs.csv': (
                'vid,altvid,Woord,id\n1001001,1001001,1,1\n'
                '19003003,19003002,1,1\n19003004,19003002,1,2\n'
                '1001002,1001002,1,3\n19003003,19003002,2,3\n'
                '19003004,19003002,2,3\n'
            ),
        }
        for filename, contents in tables.items():
            (Path(self.directory.name) / filename).write_text(contents, encoding='utf-8')

    def test_links_use_word_occurrences_and_prefer_matching_verse(self):
        self.assertEqual(
            ncv_strong_url('G0346', [49001010]),
            'https://app.ncv-bijbelstudie.nl/?goto=49001010&tekst=CGT',
        )
        self.assertEqual(
            ncv_strong_url('G346', [40001002]),
            'https://app.ncv-bijbelstudie.nl/?goto=40001001&tekst=CGT',
        )
        self.assertEqual(
            ncv_strong_url('H7225', [19003002]),
            'https://app.ncv-bijbelstudie.nl/?goto=19003003&tekst=BHS',
        )
        self.assertEqual(
            ncv_strong_url('H1254', [19003002]),
            'https://app.ncv-bijbelstudie.nl/?goto=1001002&tekst=BHS',
        )
        self.assertEqual(ncv_strong_url('H9999'), '')
        self.assertEqual(ncv_strong_url('G346bad'), '')

    def test_missing_data_is_logged_and_does_not_make_a_link(self):
        (Path(self.directory.name) / 'CGT.csv').unlink()
        with self.assertLogs('walkasjesus_app.lib.ncv_links', level='ERROR'):
            self.assertEqual(ncv_strong_url('G346'), '')

    def test_original_and_dictionary_details_include_ncv_links(self):
        from walkasjesus_app.lib.strongs_service import strongs_word_detail

        with patch('walkasjesus_app.lib.strongs_service.cache') as mocked_cache:
            mocked_cache.get.return_value = None
            payload = original_text_payload('Ephesians', 1, 10)
        candidate = next(
            candidate for word in payload['words'] for candidate in word['candidates']
            if candidate['strongs_number'] == 'G0346'
        )
        self.assertIn('goto=49001010&tekst=CGT', candidate['ncv_url'])
        self.assertTrue(all('ncv_analysis' not in word for word in payload['words']))
        detail = strongs_word_detail('H7225')
        self.assertIn('goto=1001001&tekst=BHS', detail['words'][0]['candidates'][0]['ncv_url'])
        self.assertIn('goto=49001010&tekst=CGT', _related_root_words('from G1519', 'greek', 'G9999')[0]['ncv_url'])


class StepBibleGrammarTestCase(SimpleTestCase):
    def test_stepbible_grammar_uses_original_source_word_segments(self):
        with patch('walkasjesus_app.lib.strongs_service.cache') as mocked_cache:
            mocked_cache.get.return_value = None
            payload = original_text_payload('Psalms', 23, 3)
        noun = next(word for word in payload['words'] if word['lookup_key'] == 'נפשי')
        self.assertEqual(
            [(item['code'], item['surface']) for item in noun['grammar_details']],
            [('HNcfsc', 'נַפְשִׁ֥'), ('Sp1bs', 'י')],
        )
        verb = next(word for word in payload['words'] if word['lookup_key'] == 'ינחני')
        self.assertEqual(
            [(item['code'], item['surface']) for item in verb['grammar_details']],
            [('HVhi3ms', 'יַֽנְחֵ֥'), ('Sp1bs', 'נִי')],
        )
        ambiguous = _hebrew_morphology_details('HNcfsc/Sp1bs', 'נַפְשִׁ֥י')
        self.assertTrue(all('surface' not in item for item in ambiguous))

    def test_stepbible_verb_code_is_explained_per_component(self):
        morphology = _hebrew_morphology_details('HVpi3ms')[0]
        self.assertEqual(
            [(part['code'], part['value_nl']) for part in morphology['parts']],
            [
                ('H', 'Hebreeuws'), ('V', 'werkwoord'), ('p', 'Piel'),
                ('i', 'imperfectum (doorgaans een onvoltooide handeling)'),
                ('3', '3e persoon'), ('m', 'mannelijk'), ('s', 'enkelvoud'),
            ],
        )
        self.assertTrue(morphology['parts'][2]['is_hebrew_stem'])
        self.assertEqual(morphology['parts'][5]['value_en'], 'Masculine')

    def test_stepbible_structures_compound_and_non_finite_codes(self):
        compound = _hebrew_morphology_details('HR/Ncfsa/Sp3ms')
        self.assertEqual(
            [(part['code'], part['value_nl']) for part in compound[1]['parts']],
            [('N', 'zelfstandig naamwoord'), ('c', 'soortnaam'),
             ('f', 'vrouwelijk'), ('s', 'enkelvoud'), ('a', 'status absolutus')],
        )
        self.assertEqual(compound[2]['parts'][2]['value_nl'], '3e persoon')
        infinitive = _hebrew_morphology_details('HVqaa')[0]['parts']
        self.assertEqual([(part['code'], part['value_nl']) for part in infinitive[-2:]],
                         [('a', 'infinitief'), ('a', 'status absolutus')])
        participle = _hebrew_morphology_details('HVqrmsa')[0]['parts']
        self.assertEqual([(part['code'], part['value_nl']) for part in participle[-4:]],
                         [('r', 'deelwoord'), ('m', 'mannelijk'), ('s', 'enkelvoud'),
                          ('a', 'status absolutus')])
        aramaic = _hebrew_morphology_details('AVap3ms/Aafsa')
        self.assertEqual(aramaic[0]['parts'][0]['value_nl'], 'Aramees')
        self.assertFalse(aramaic[0]['parts'][2]['is_hebrew_stem'])
        self.assertEqual(aramaic[1]['parts'][0]['value_nl'], 'bijvoeglijk naamwoord')
        self.assertEqual(_hebrew_morphology_details('unknown')[0]['parts'], [])

    def test_original_words_have_no_ncv_analysis(self):
        with patch('walkasjesus_app.lib.strongs_service.cache') as mocked_cache:
            mocked_cache.get.return_value = None
            hebrew = original_text_payload('Psalms', 23, 3)
            greek = original_text_payload('Ephesians', 1, 10)
        self.assertTrue(all('ncv_analysis' not in word for word in hebrew['words'] + greek['words']))
        verb = next(word for word in hebrew['words'] if word['lookup_key'] == 'ישובב')
        self.assertEqual(verb['grammar_details'][0]['stem'], 'Piel')

    def test_stepbible_fallback_uses_verb_morphology_not_noun_or_aramaic(self):
        forms = (
            ('HVqaa', 'Qal'), ('HVNaa', 'Niphal'), ('HVpaa', 'Piel'),
            ('HVPaa', 'Pual'), ('HVhaa', 'Hiphil'), ('HVHaa', 'Hophal'),
            ('HVtc1cp', 'Hithpael'),
        )
        for code, expected in forms:
            with self.subTest(code=code):
                item = _hebrew_morphology_details(code)[0]
                self.assertEqual(item['stem'], expected)
                self.assertTrue(any(
                    part.get('is_hebrew_stem') and part['value_nl'] == expected
                    for part in item['parts']
                ))
        morphology = _hebrew_morphology_details('HNcfsc/AVap3ms')
        self.assertTrue(all('stem' not in item for item in morphology))

class StrongsServiceFallbackTestCase(TestCase):
    @patch('walkasjesus_app.lib.strongs_service._stepbible_rows_for_verse', return_value=[])
    def test_original_text_payload_uses_non_clickable_fallback_for_missing_stepbible_rows(self, _mock_rows):
        payload = original_text_payload('Psalms', 3, 2)

        self.assertGreater(len(payload['words']), 0)
        self.assertTrue(all(not word['clickable'] for word in payload['words']))
        self.assertTrue(all(not word['has_candidates'] for word in payload['words']))
        self.assertTrue(all(not word['detail_note'] for word in payload['words']))

    def test_step_references_preserve_primary_numbering_with_hebrew_annotations(self):
        for source, expected in (
            ('Psa.51.7(51.9)', 'Psa.51:7'),
            ('Psa.3.2(3.3)', 'Psa.3:2'),
            ('Mal.4.1(3.19)', 'Mal.4:1'),
            ('Gen.1.1', 'Gen.1:1'),
            ('Jhn.3.16', 'Jhn.3:16'),
        ):
            with self.subTest(reference=source):
                self.assertEqual(_step_reference_to_display(source), expected)

    @patch('walkasjesus_app.lib.strongs_service.BibleTranslation')
    def test_psalm_51_verses_have_tagged_hebrew_and_strongs_details(self, mock_bibles):
        mock_bibles.return_value.get.return_value = SimpleNamespace(
            name='Westminster Leningrad Codex',
            verses=lambda *args: '',
        )
        for verse in range(7, 12):
            with self.subTest(verse=verse):
                rows = _stepbible_rows_for_verse('Psalms', 51, verse)
                self.assertGreater(len(rows), 0)
                self.assertTrue(all(row.startswith(f'Psa.51.{verse}(') for row in rows))
                payload = original_text_payload('Psalms', 51, verse)
                self.assertGreater(len(payload['words']), 0)
                self.assertTrue(any(word['clickable'] and word['has_candidates'] for word in payload['words']))
                self.assertTrue(all(word['tagging_source'] == 'STEPBible' for word in payload['words']))
                self.assertIsNotNone(payload['selected_word'])
                self.assertTrue(payload['selected_word']['grammar'])
        verse_seven = original_text_payload('Psalms', 51, 7)
        self.assertTrue(any(
            candidate['strongs_number'] == 'H0231'
            for word in verse_seven['words']
            for candidate in word['candidates']
        ))

    def test_candidate_payload_exposes_structured_detail_sections(self):
        candidate = _candidate_payload('G5083', 'greek', {})
        derived_candidate = _candidate_payload('G1301', 'greek', {})
        hebrew_candidate = _candidate_payload('H8104', 'hebrew', {})
        primitive_root = _candidate_payload('H7725', 'hebrew', {})
        regular_hebrew_candidate = _candidate_payload('H7965', 'hebrew', {})
        related_roots = _related_root_words('from H7725 (שׁוּב);', 'hebrew', 'H9999')

        self.assertIn('to watch over, guard, keep, preserve', candidate['outline_meanings'])
        self.assertGreater(len(candidate['reference_groups']), 0)
        self.assertTrue(all(len(group) <= 3 for group in candidate['reference_groups']))
        self.assertGreater(len(candidate['translation_counts']), 0)
        self.assertEqual(candidate['translation_counts'][0]['label'], 'to watch over, guard, keep, preserve')
        self.assertGreater(candidate['translation_counts'][0]['count'], 0)
        self.assertGreater(len(candidate['usage_outline']), 0)
        self.assertEqual(candidate['usage_outline'][0]['label'], 'to watch over, guard, keep, preserve')
        self.assertGreater(candidate['usage_outline'][0]['count'], 0)
        self.assertEqual(candidate['usage_outline'][0]['count'], len(candidate['usage_outline'][0]['references']))
        self.assertTrue(all(len(group) <= 3 for group in candidate['usage_outline'][0]['reference_groups']))
        self.assertTrue(candidate['kjv_definition'])
        self.assertTrue(any(root_word['strongs_number'] == 'G5083' for root_word in derived_candidate['root_words']))
        self.assertGreater(len(hebrew_candidate['translation_counts']), 0)
        self.assertGreater(hebrew_candidate['translation_counts'][0]['count'], 0)
        self.assertGreater(len(hebrew_candidate['usage_outline']), 0)
        self.assertGreater(len(hebrew_candidate['references']), 0)
        self.assertTrue(any(reference.startswith('Gen.') for reference in hebrew_candidate['references']))
        self.assertEqual(primitive_root['word_type'], {'kind': 'primitive_root', 'part_of_speech': 'verb'})
        self.assertEqual([letter['value'] for letter in primitive_root['letters']], [300, 6, 2])
        self.assertEqual(primitive_root['gematria_value'], 308)
        self.assertEqual(regular_hebrew_candidate['word_type'], {'kind': 'noun', 'part_of_speech': 'noun'})
        self.assertEqual(related_roots[0]['gematria_value'], 308)
        self.assertEqual([letter['value'] for letter in related_roots[0]['letters']], [300, 6, 2])

    def test_hebrew_service_lemmas_omit_source_attachment_separators(self):
        from walkasjesus_app.lib.strongs_service import strongs_word_detail

        for code, lemma in [('H9001', 'וַ'), ('H9003', 'ב')]:
            with self.subTest(code=code):
                detail = strongs_word_detail(code)
                word = detail['words'][0]
                self.assertEqual(word['text'], lemma)
                self.assertEqual(word['word_components'][0]['surface'], lemma)
                self.assertEqual(word['candidates'][0]['lemma'], lemma)

    def test_candidate_payload_uses_nested_lexicon_outline_for_hebrew_examples(self):
        peace_candidate = _candidate_payload('H7965', 'hebrew', {})
        life_candidate = _candidate_payload('H2416', 'hebrew', {})
        tree_candidate = _candidate_payload('H6086', 'hebrew', {})
        knowledge_candidate = _candidate_payload('H1847', 'hebrew', {})

        self.assertEqual(peace_candidate['usage_outline'][0]['label'], 'completeness, soundness, welfare, peace')
        self.assertIn('peace, friendship', [child['label'] for child in peace_candidate['usage_outline'][0]['children']])
        friendship = next(child for child in peace_candidate['usage_outline'][0]['children'] if child['label'] == 'peace, friendship')
        self.assertIn('with God especially in covenant relationship', [child['label'] for child in friendship['children']])

        life_labels = [item['label'] for item in life_candidate['usage_outline']]
        self.assertIn('living, alive', life_labels)
        self.assertIn('kinsfolk', life_labels)
        self.assertIn('living thing, animal', life_labels)
        self.assertIn('life (abstract emphatic)', life_labels)
        living = next(item for item in life_candidate['usage_outline'] if item['label'] == 'living, alive')
        self.assertIn('green (of vegetation)', [child['label'] for child in living['children']])
        self.assertEqual(living['grammar_label'], 'adjective')

        self.assertEqual(tree_candidate['usage_outline'][0]['label'], 'tree, wood, timber, stock, plank, stalk, stick, gallows')
        self.assertIn('wood, pieces of wood, gallows, firewood, cedar-wood, woody flax', [child['label'] for child in tree_candidate['usage_outline'][0]['children']])

        self.assertEqual(knowledge_candidate['usage_outline'][0]['label'], 'knowledge')
        self.assertIn('discernment, understanding, wisdom', [child['label'] for child in knowledge_candidate['usage_outline'][0]['children']])

    def test_candidate_payload_uses_marker_outline_for_greek_example(self):
        candidate = _candidate_payload('G4137', 'greek', {})

        self.assertEqual(candidate['usage_outline'][0]['label'], 'to fill, make full, fill to the full, with accusative')
        self.assertIn('of things', [child['label'] for child in candidate['usage_outline'][0]['children']])
        self.assertEqual(candidate['usage_outline'][1]['label'], 'to complete')
        self.assertIn('to execute, accomplish, carry out to the full', [child['label'] for child in candidate['usage_outline'][1]['children']])
        execute = next(child for child in candidate['usage_outline'][1]['children'] if child['label'] == 'to execute, accomplish, carry out to the full')
        self.assertEqual(execute['count'], len(execute['references']))
        self.assertGreater(len(execute['references']), 20)

    def test_candidate_payload_normalizes_leading_zero_greek_strongs_and_avoids_step_artifacts(self):
        candidate = _candidate_payload('G0906', 'greek', {})

        self.assertEqual(candidate['usage_outline'][0]['label'], 'to throw, cast, put, place')
        self.assertNotIn('»', candidate['kjv_definition'])
        self.assertIn('throw', candidate['kjv_definition'])
        self.assertEqual(candidate['first_reference'], 'Mat.3:10')

    def test_original_text_word_label_prefers_kjv_definition(self):
        payload = original_text_payload('Matthew', 1, 1)
        first_word = payload['words'][0]
        abraham = next(word for word in payload['words'] if word['text'].startswith('Ἀβρα'))

        self.assertEqual(first_word['translation_label'], 'book')
        self.assertEqual(first_word['candidates'][0]['kjv_definition'], 'book')
        self.assertNotEqual(first_word['translation_label'], first_word['candidates'][0]['usage_outline'][0]['label'])
        self.assertEqual(abraham['translation_label'], 'Abraham')
        self.assertNotIn('»', abraham['translation_label'])
        self.assertEqual(abraham['candidates'][0]['strongs_number'], 'G0011')

    def test_candidate_payload_skips_name_only_hebrew_variants_in_outline(self):
        candidate = _candidate_payload('H6965', 'hebrew', {})

        self.assertEqual(candidate['usage_outline'][0]['label'], 'to rise, arise, stand, rise up, stand up')
        self.assertNotIn('Combined with lev', candidate['usage_outline'][0]['label'])

    @patch('walkasjesus_app.lib.strongs_service._lxx_greek_to_hebrew_index')
    def test_candidate_payload_exposes_lxx_hebrew_equivalents_when_index_exists(self, mock_lxx_index):
        mock_lxx_index.return_value = {
            'G3056': {
                'greekStrong': 'G3056',
                'greekLemma': 'λόγος',
                'hebrewCandidates': [
                    {
                        'strong': 'H1697',
                        'lemma': 'דבר',
                        'transliteration': 'dabar',
                        'count': 842,
                        'percentage': 81.4,
                        'confidence': 94,
                    },
                    {
                        'strong': 'H0565',
                        'lemma': 'אמר',
                        'transliteration': 'amar',
                        'count': 103,
                        'percentage': 9.9,
                        'confidence': 63,
                    },
                    {
                        'strong': 'H6258',
                        'transliteration': 'attah',
                        'count': 20,
                        'percentage': 2.0,
                        'confidence': 40,
                    },
                ],
            }
        }

        candidate = _candidate_payload('G3056', 'greek', {})

        self.assertEqual(candidate['lxx_hebrew_equivalents'][0]['strong'], 'H1697')
        self.assertEqual(candidate['lxx_hebrew_equivalents'][0]['confidence'], 94)
        self.assertTrue(candidate['lxx_hebrew_equivalents'][0]['first_reference'])
        self.assertEqual(candidate['lxx_hebrew_equivalents'][1]['transliteration'], 'amar')
        self.assertTrue(candidate['lxx_hebrew_equivalents'][0]['definition'])
        self.assertGreater(len(candidate['lxx_hebrew_equivalents'][0]['possible_meanings']), 0)
        self.assertGreater(len(candidate['lxx_hebrew_equivalents'][0]['usage_outline']), 0)
        self.assertIn('/lexicon/h1697/', candidate['lxx_hebrew_equivalents'][0]['blueletter_url'])
        equivalent = candidate['lxx_hebrew_equivalents'][2]
        self.assertEqual(equivalent['transliteration'], 'attah')
        self.assertEqual(equivalent['pronunciation'], "at-taw'")
        self.assertEqual(equivalent['word_type']['kind'], 'adverb')
        self.assertEqual(equivalent['original_occurrences'], {'count': 433, 'verse_count': 422})
        self.assertEqual(equivalent['count'], 20)

    def test_original_text_payload_dedupes_normalized_strongs_candidates(self):
        payload = original_text_payload('JohnFirstBook', 2, 3)

        for word in payload['words']:
            codes = [candidate['strongs_number'] for candidate in word['candidates']]
            self.assertEqual(codes, list(dict.fromkeys(codes)))

        g1097_words = [
            word for word in payload['words']
            if any(candidate['strongs_number'] == 'G1097' for candidate in word['candidates'])
        ]
        self.assertEqual(len(g1097_words), 2)
        self.assertTrue(all(
            [candidate['strongs_number'] for candidate in word['candidates']].count('G1097') == 1
            for word in g1097_words
        ))

    @patch('walkasjesus_app.lib.strongs_service._variant_step_codes')
    @patch('walkasjesus_app.lib.strongs_service._stepbible_usage_index')
    @patch('walkasjesus_app.lib.strongs_service._lookup_step_lexicon_entry')
    @patch('walkasjesus_app.lib.strongs_service._lookup_open_scriptures_entry')
    def test_hebrew_fallback_occurrence_labels_use_lexicon_label_when_no_variant_labels_exist(
        self,
        mock_open_scriptures,
        mock_lookup_lexicon,
        mock_usage_index,
        mock_variant_step_codes,
    ):
        mock_variant_step_codes.return_value = []
        mock_usage_index.return_value = {
            'exact': {},
            'base': {'H9999': ['Gen.1:1', 'Gen.1:2']},
        }
        mock_open_scriptures.return_value = {
            'strongs_def': 'to test',
            'kjv_def': 'test',
        }
        mock_lookup_lexicon.return_value = {
            'lemma': 'נסה',
            'transliteration': 'nasah',
            'grammar': 'H:V',
            'short_gloss': 'to test',
            'definition': 'to test',
            'full_entry': '',
            'references': [],
        }

        candidate = _candidate_payload('H9999', 'hebrew', {})

        self.assertEqual(candidate['translation_counts'][0]['label'], 'to test')
        self.assertIn('to test', candidate['outline_meanings'])
        self.assertEqual(candidate['usage_outline'][0]['label'], 'to test')
        self.assertEqual(candidate['usage_outline'][0]['count'], 2)


class LocalCompleteJewishBibleTestCase(SimpleTestCase):
    def tearDown(self):
        LocalCompleteJewishBible._index = None
        super().tearDown()

    def test_local_cjb_translation_uses_cjb_ot_and_jnt_verse_text(self):
        LocalCompleteJewishBible._index = None
        bible = LocalCompleteJewishBible('cjb-bible-com')

        genesis = bible.verses(BibleLibBibleBooks.Genesis, 1, 1, 1, 1)
        matthew = bible.verses(BibleLibBibleBooks.Matthew, 1, 1, 1, 1)

        self.assertEqual(genesis, 'In the beginning God created the heavens and the earth.')
        self.assertEqual(matthew, 'This is the genealogy of Yeshua the Messiah, son of David, son of Avraham:')


class LxxGreekToHebrewIndexCommandTestCase(SimpleTestCase):
    def test_build_command_generates_ranked_candidates_from_tsv_evidence(self):
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            evidence_path = temp_path / 'evidence.tsv'
            output_path = temp_path / 'lxx_greek_to_hebrew.json'
            evidence_path.write_text(
                '\n'.join([
                    'greek_strong\tgreek_lemma\thebrew_strong\thebrew_lemma\thebrew_transliteration\tcount',
                    'G3056\tλόγος\tH1697\tדבר\tdabar\t842',
                    'G3056\tλόγος\tH0565\tאמר\tamar\t103',
                    'G4102\tπίστις\tH0530\tאמונה\temunah\t25',
                    'G4102\tπίστις\tH0982\tבטח\tbatach\t8',
                ]) + '\n',
                encoding='utf-8',
            )

            call_command(
                'build_lxx_greek_to_hebrew_index',
                evidence_file=str(evidence_path),
                output=str(output_path),
            )

            payload = json.loads(output_path.read_text(encoding='utf-8'))
            self.assertIn('G3056', payload)
            self.assertEqual(payload['G3056']['greekLemma'], 'λόγος')
            self.assertEqual(payload['G3056']['hebrewCandidates'][0]['strong'], 'H1697')
            self.assertEqual(payload['G3056']['hebrewCandidates'][0]['count'], 842)
            self.assertEqual(payload['G3056']['hebrewCandidates'][0]['percentage'], 89.1)
            self.assertGreater(payload['G3056']['hebrewCandidates'][0]['confidence'], payload['G3056']['hebrewCandidates'][1]['confidence'])
            self.assertEqual(payload['G4102']['hebrewCandidates'][1]['transliteration'], 'batach')

    def test_build_command_falls_back_to_tbesg_lxx_notes_when_no_file_exists(self):
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            missing_path = temp_path / 'missing-evidence.tsv'
            output_path = temp_path / 'fallback-lxx-greek-to-hebrew.json'

            call_command(
                'build_lxx_greek_to_hebrew_index',
                evidence_file=str(missing_path),
                output=str(output_path),
                greek_strongs=['G0025'],
            )

            payload = json.loads(output_path.read_text(encoding='utf-8'))
            self.assertIn('G0025', payload)
            self.assertGreater(len(payload['G0025']['hebrewCandidates']), 0)
            self.assertTrue(payload['G0025']['hebrewCandidates'][0]['strong'].startswith('H'))


class DynamicUiRegressionTestCase(TestCase):
    def test_base_modal_renders_save_changes_button_alongside_auto_apply(self):
        response = self.client.get(reverse('commandments:law_of_messiah_listing'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Save changes')

    def test_base_modal_defers_auto_apply_binding_until_dom_ready(self):
        response = self.client.get(reverse('commandments:law_of_messiah_listing'))

        self.assertEqual(response.status_code, 200)
        # Function is defined in modal.html and called from base.html after jQuery loads
        self.assertContains(response, 'window.jcInitChangeLanguageModal')
        self.assertContains(response, 'jcInitChangeLanguageModal()')
        self.assertContains(response, 'changed.bs.select.jcAutoApply')

    def test_law_of_messiah_listing_renders_apply_filter_button(self):
        response = self.client.get(reverse('commandments:law_of_messiah_listing'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="law-filter-apply-btn"')

    def test_law_filter_button_uses_the_active_locale(self):
        for language, label in (('en', 'Apply filter'), ('nl', 'Filter toepassen')):
            with self.subTest(language=language), translation.override(language):
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                response = self.client.get(reverse('commandments:law_of_messiah_listing'))
                button = BeautifulSoup(response.content, 'html.parser').select_one('#law-filter-apply-btn')
                self.assertEqual(button.get_text(strip=True), label)

    def test_law_of_messiah_listing_defers_filter_auto_apply_binding_until_dom_ready(self):
        response = self.client.get(reverse('commandments:law_of_messiah_listing'))

        self.assertEqual(response.status_code, 200)
        # Filter script is in extra_body_scripts (after jQuery), not block content
        self.assertContains(response, 'changed.bs.select.jcLawFilterAutoApply')
        # No DOMContentLoaded guard needed since script is after jQuery
        self.assertNotContains(response, 'initLawOfMessiahFilterAutoApply')


class MediaTemplateFilterTestCase(SimpleTestCase):
    def test_overview_media_badges_link_to_localized_detail_sections(self):
        badge_sections = {
            'movie': 'movies',
            'shortmovie': 'short_movies',
            'wajvideo': 'waj_video',
            'sermon': 'sermons',
            'podcast': 'podcasts',
            'testimony': 'testimonies',
            'blog': 'blogs',
            'book': 'books',
        }
        badges = [{'media_type': media_type, 'tooltip': media_type} for media_type in badge_sections]
        cards = (
            ('commandments/single_commandment_overview.html', 'commandment', 4, '/stap/4/'),
            ('law_of_messiah/single_law_of_messiah_overview.html', 'law', 'GA3', '/wet_van_christus/GA3/'),
        )
        with translation.override('nl'):
            for template, context_key, pk, path in cards:
                rendered = render_to_string(
                    template, {context_key: SimpleNamespace(id=pk, media_type_badge_list=badges)},
                )
                for section in badge_sections.values():
                    with self.subTest(path=path, section=section):
                        self.assertIn(f'href="{path}#{section}"', rendered)

    def test_commandment_sermon_badge_links_to_step_sermons_section(self):
        commandment = SimpleNamespace(
            id=4,
            title='Step',
            background_drawing=SimpleNamespace(img_url=''),
            found_superbook=SimpleNamespace(title=''),
            found_henkieshow=SimpleNamespace(title=''),
            media_type_badge_list=[{'media_type': 'sermon', 'tooltip': 'Sermon found'}],
        )

        with translation.override('nl'):
            rendered = render_to_string(
                'commandments/single_commandment_overview.html',
                {'commandment': commandment},
            )
            step_url = reverse('commandments:detail', args=[4])

        self.assertIn(f'href="{step_url}#sermons"', rendered)
        self.assertIn('href="/stap/4/#sermons"', rendered)

    def test_smooth_scroll_only_intercepts_same_page_anchors(self):
        script = (Path(settings.BASE_DIR) / 'static/js/customjs.js').read_text()

        self.assertIn('this.origin === window.location.origin', script)
        self.assertIn('this.pathname === window.location.pathname', script)
        self.assertIn('this.search === window.location.search', script)

    def test_is_youtube_url_filter_only_accepts_youtube_hosts(self):
        self.assertTrue(is_youtube_url_filter('https://www.youtube.com/watch?v=Ilbh6Dv_8Yw'))
        self.assertTrue(is_youtube_url_filter('https://youtu.be/Ilbh6Dv_8Yw'))
        self.assertFalse(is_youtube_url_filter('https://example.org/podcast'))
        self.assertFalse(is_youtube_url_filter('https://youtube.com.example.org/podcast'))

    def test_youtube_captions_url_converts_watch_url_to_embed(self):
        rendered = youtube_captions_url('https://www.youtube.com/watch?v=Ilbh6Dv_8Yw', 'nl')
        parsed = urlparse(rendered)
        query = parse_qs(parsed.query)

        self.assertEqual(parsed.netloc, 'www.youtube.com')
        self.assertEqual(parsed.path, '/embed/Ilbh6Dv_8Yw')
        self.assertEqual(query.get('cc_load_policy'), ['1'])
        self.assertEqual(query.get('cc_lang_pref'), ['nl'])

    def test_youtube_captions_url_keeps_embed_and_adds_captions(self):
        rendered = youtube_captions_url('https://www.youtube.com/embed/tLae0OzoF_w', 'en')
        parsed = urlparse(rendered)
        query = parse_qs(parsed.query)

        self.assertEqual(parsed.path, '/embed/tLae0OzoF_w')
        self.assertEqual(query.get('cc_load_policy'), ['1'])
        self.assertEqual(query.get('cc_lang_pref'), ['en'])


class MediaResourceAdminValidationTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = get_user_model().objects.create_user(
            username='media-admin',
            email='media-admin@example.com',
            password='secret',
            is_staff=True,
            is_superuser=True,
        )

    def _resource_form(self):
        request = self.factory.get('/')
        request.user = self.user
        request.session = self.client.session
        admin_instance = MediaResourceAdmin(MediaResource, admin.site)
        return admin_instance.get_form(request)

    def _resource_form_data(self, url):
        return {
            'law_of_messiah': '',
            'commandment': '',
            'lesson': '',
            'media_type': 'shortmovie',
            'title': 'Test video',
            'description': 'Test description',
            'img_url': '',
            'url': url,
            'author': 'Tester',
            'target_audience': 'any',
            'language': 'en',
            'is_public': 'on',
        }

    def test_media_resource_admin_accepts_relative_and_absolute_image_urls(self):
        FormClass = self._resource_form()
        self.assertEqual(FormClass.base_fields['img_url'].widget.input_type, 'text')
        for image_url, expected in (
            ('/files/namaakgoden.jpeg', '/files/namaakgoden.jpeg'),
            ('  /files/namaakgoden.jpeg  ', '/files/namaakgoden.jpeg'),
            ('https://example.com/image.jpeg', 'https://example.com/image.jpeg'),
            ('', None),
        ):
            with self.subTest(image_url=image_url):
                data = self._resource_form_data('')
                data['img_url'] = image_url
                form = FormClass(data=data)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data['img_url'], expected)
                if image_url == '/files/namaakgoden.jpeg':
                    resource = form.save()
                    resource.refresh_from_db()
                    self.assertEqual(resource.img_url, expected)

    def test_media_resource_admin_rejects_invalid_image_urls(self):
        data = self._resource_form_data('')
        data['img_url'] = 'not a valid url'
        form = self._resource_form()(data=data)
        self.assertFalse(form.is_valid())
        self.assertIn('img_url', form.errors)

    def test_media_resource_admin_form_blocks_unembeddable_youtube_video(self):
        FormClass = self._resource_form()
        with patch('walkasjesus_app.lib.youtube_embed_validation.requests.get', return_value=Mock(status_code=403)):
            form = FormClass(data=self._resource_form_data('https://www.youtube.com/watch?v=Ilbh6Dv_8Yw'))
            is_valid = form.is_valid()

        self.assertFalse(is_valid)
        self.assertIn('cannot be embedded', str(form.errors.get('url', '')))

    def test_media_resource_admin_form_accepts_and_normalizes_embeddable_youtube_video(self):
        FormClass = self._resource_form()
        with patch('walkasjesus_app.lib.youtube_embed_validation.requests.get', return_value=Mock(status_code=200)):
            form = FormClass(data=self._resource_form_data('https://www.youtube.com/watch?v=Ilbh6Dv_8Yw'))
            is_valid = form.is_valid()

        self.assertTrue(is_valid, form.errors)
        self.assertEqual(form.cleaned_data['url'], 'https://www.youtube.com/embed/Ilbh6Dv_8Yw')

    @patch('walkasjesus_app.lib.youtube_embed_validation.requests.get', side_effect=AssertionError('Unexpected network request'))
    def test_shorts_admin_validates_locally_and_keeps_saved_youtube_embed_editable(self, _request):
        form_class = self._resource_form()
        for url in (
            'https://www.instagram.com/reel/C12Ab_cdEfg/',
            'https://www.instagram.com/reels/DhQNtYFN9iV',
            'https://www.tiktok.com/@praise.break163/video/7662173655295659277',
            'https://www.tiktok.com/@example/video/6718335390845095173',
            'https://vm.tiktok.com/ZMexample/',
            'https://www.facebook.com/reel/1234567890/',
            'https://www.facebook.com/share/r/abc123/',
        ):
            data = self._resource_form_data(url)
            data['media_type'] = 'shorts'
            form = form_class(data=data)
            self.assertTrue(form.is_valid(), form.errors)
        data = self._resource_form_data('https://www.youtube.com/shorts/11kJeSU_jJg')
        data['media_type'] = 'shorts'
        form = form_class(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        resource = form.save()
        data['url'] = resource.url
        form = form_class(data=data, instance=resource)
        self.assertTrue(form.is_valid(), form.errors)
        data['url'] = 'https://www.youtube.com/watch?v=11kJeSU_jJg'
        self.assertFalse(form_class(data=data, instance=resource).is_valid())
        data['url'] = 'https://youtube.com:0/shorts/11kJeSU_jJg'
        self.assertFalse(form_class(data=data).is_valid())

    def test_media_resource_admin_form_auto_populates_1_to_1_counterparts(self):
        step = Commandment.objects.create(id=101, title='Test Step 101')
        law = LawOfMessiah.objects.create(id='L101', title='Test Law 101')
        law.related_steps.add(step)
        lesson = Lesson.objects.create(id=101, title='Test Lesson 101', commandment=step)

        FormClass = self._resource_form()

        # 1. Given commandment only -> auto-populates law_of_messiah and lesson
        data = self._resource_form_data('')
        data['commandment'] = str(step.id)
        form = FormClass(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data.get('law_of_messiah'), law)
        self.assertEqual(form.cleaned_data.get('lesson'), lesson)

        # 2. Given law_of_messiah only -> auto-populates commandment and lesson
        data = self._resource_form_data('')
        data['law_of_messiah'] = law.id
        form = FormClass(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data.get('commandment'), step)
        self.assertEqual(form.cleaned_data.get('lesson'), lesson)

        # 3. Given lesson only -> auto-populates commandment and law_of_messiah
        data = self._resource_form_data('')
        data['lesson'] = str(lesson.id)
        form = FormClass(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data.get('commandment'), step)
        self.assertEqual(form.cleaned_data.get('law_of_messiah'), law)

    def test_media_resource_admin_does_not_auto_populate_when_not_1_to_1(self):
        step = Commandment.objects.create(id=102, title='Test Step 102')
        law1 = LawOfMessiah.objects.create(id='L102A', title='Test Law 102A')
        law2 = LawOfMessiah.objects.create(id='L102B', title='Test Law 102B')
        law1.related_steps.add(step)
        law2.related_steps.add(step)

        FormClass = self._resource_form()
        data = self._resource_form_data('')
        data['commandment'] = str(step.id)
        form = FormClass(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        # Should not auto-populate law_of_messiah since there are 2 matches
        self.assertIsNone(form.cleaned_data.get('law_of_messiah'))

    def test_media_resource_related_targets_ajax_endpoint(self):
        step = Commandment.objects.create(id=103, title='Test Step 103')
        law = LawOfMessiah.objects.create(id='L103', title='Test Law 103')
        law.related_steps.add(step)
        lesson = Lesson.objects.create(id=103, title='Test Lesson 103', commandment=step)

        self.client.force_login(self.user)
        url = reverse('admin:commandments_app_mediaresource_related_targets')

        # Query by commandment
        resp = self.client.get(url, {'commandment': str(step.id)})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('commandment', {}).get('id'), str(step.id))
        self.assertEqual(data.get('law_of_messiah', {}).get('id'), law.id)
        self.assertEqual(data.get('lesson', {}).get('id'), str(lesson.id))

        # Query by law_of_messiah
        resp = self.client.get(url, {'law_of_messiah': law.id})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('commandment', {}).get('id'), str(step.id))
        self.assertEqual(data.get('lesson', {}).get('id'), str(lesson.id))

        # Query by lesson
        resp = self.client.get(url, {'lesson': str(lesson.id)})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('commandment', {}).get('id'), str(step.id))
        self.assertEqual(data.get('law_of_messiah', {}).get('id'), law.id)


class MediaResourceCacheInvalidationTestCase(TestCase):
    def setUp(self):
        self.commandment = Commandment.objects.create(
            id=2026,
            title='Cache refresh test',
            title_negative='Cache refresh test negative',
        )

    def test_media_save_bumps_cache_version_and_normalizes_youtube_url(self):
        cache.set(MEDIA_CACHE_VERSION_KEY, 1)
        before = get_media_cache_version()

        resource = MediaResource.objects.create(
            commandment=self.commandment,
            media_type='shortmovie',
            title='New resource',
            author='Tester',
            url='https://youtu.be/Ilbh6Dv_8Yw',
            is_public=True,
        )
        resource.refresh_from_db()
        after = get_media_cache_version()

        self.assertGreater(after, before)
        self.assertEqual(resource.url, 'https://www.youtube.com/embed/Ilbh6Dv_8Yw')

    def test_media_delete_bumps_cache_version(self):
        resource = MediaResource.objects.create(
            commandment=self.commandment,
            media_type='shortmovie',
            title='Delete resource',
            author='Tester',
            url='https://example.org/video',
            is_public=True,
        )
        cache.set(MEDIA_CACHE_VERSION_KEY, 5)
        before = get_media_cache_version()

        resource.delete()
        after = get_media_cache_version()

        self.assertGreater(after, before)


class SharedMediaDeduplicationTestCase(TestCase):
    def setUp(self):
        self.commandment = Commandment.objects.create(
            id=1001,
            title='Step 1001',
            title_negative='Step 1001 negative',
        )
        self.lesson = Lesson.objects.create(
            id=1001,
            title='Lesson 1001',
            commandment=self.commandment,
        )

    def test_collect_shared_media_deduplicates_by_content(self):
        common = {
            'media_type': LawOfMessiahDrawing.MEDIA_TYPE_SONG,
            'title': 'Create in me a clean heart',
            'author': 'Keith Green',
            'url': 'https://example.org/song',
            'target_audience': 'any',
            'language': 'en',
            'is_public': True,
        }
        LawOfMessiahDrawing.objects.create(commandment=self.commandment, **common)
        LawOfMessiahDrawing.objects.create(lesson=self.lesson, **common)

        grouped = _collect_shared_media_by_type(commandment=self.commandment, lesson=self.lesson)
        songs = grouped[LawOfMessiahDrawing.MEDIA_TYPE_SONG]

        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0].title, 'Create in me a clean heart')

    def test_collect_shared_media_omits_private_items(self):
        LawOfMessiahDrawing.objects.create(
            commandment=self.commandment,
            media_type=LawOfMessiahDrawing.MEDIA_TYPE_SONG,
            title='Private song',
            author='Unknown',
            url='https://example.org/private-song',
            target_audience='any',
            language='en',
            is_public=False,
        )

        grouped = _collect_shared_media_by_type(commandment=self.commandment, lesson=self.lesson)
        songs = grouped[LawOfMessiahDrawing.MEDIA_TYPE_SONG]

        self.assertEqual(songs, [])

    def test_podcast_media_is_collected_and_shown_as_a_badge(self):
        podcast = LawOfMessiahDrawing.objects.create(
            commandment=self.commandment,
            media_type=LawOfMessiahDrawing.MEDIA_TYPE_PODCAST,
            title='Podcast episode',
            author='Podcast host',
            url='https://example.org/podcast',
            target_audience='any',
            language='en',
            is_public=True,
        )

        grouped = _collect_shared_media_by_type(commandment=self.commandment)
        badges = self.commandment.media_type_badges()
        rendered_badges = render_to_string(
            'commandments/_media_type_badges.html',
            {'media_type_badges': badges},
        )

        self.assertIn(podcast, grouped[LawOfMessiahDrawing.MEDIA_TYPE_PODCAST])
        self.assertEqual(
            [badge['media_type'] for badge in badges],
            [LawOfMessiahDrawing.MEDIA_TYPE_PODCAST],
        )
        self.assertIn('/static/images/podcast.png', rendered_badges)

        law = LawOfMessiah.objects.create(id='LPOD', title='Podcast law')
        LawOfMessiahDrawing.objects.create(
            law_of_messiah=law,
            media_type=LawOfMessiahDrawing.MEDIA_TYPE_PODCAST,
            title='Law podcast',
            url='https://example.org/law-podcast',
            is_public=True,
        )
        self.assertEqual(
            [badge['media_type'] for badge in law.media_type_badges()],
            [LawOfMessiahDrawing.MEDIA_TYPE_PODCAST],
        )

    def test_podcast_from_legacy_lesson_import_is_saved_as_shared_media(self):
        podcast = SimpleNamespace(
            type='podcast',
            title='Lesson podcast',
            description='Podcast description',
            target_audience='any',
            language='en',
            img_url='',
            url='https://example.org/lesson-podcast',
            author='Podcast host',
            is_public=True,
        )

        ImportLessonMediaCommand()._add_media(self.lesson.id, podcast)

        self.assertTrue(
            LawOfMessiahDrawing.objects.filter(
                lesson=self.lesson,
                media_type=LawOfMessiahDrawing.MEDIA_TYPE_PODCAST,
                title=podcast.title,
            ).exists()
        )

    def test_shorts_from_lesson_import_are_saved_as_shared_media(self):
        short = SimpleNamespace(
            type='shorts', title='Lesson short', description='', target_audience='any',
            language='en', img_url='', url='https://example.org/short', author='', is_public=True,
        )
        ImportLessonMediaCommand()._add_media(self.lesson.id, short)
        self.assertTrue(LawOfMessiahDrawing.objects.filter(
            lesson=self.lesson, media_type='shorts', title='Lesson short',
        ).exists())


class LawMediaPublicationTestCase(TestCase):
    def test_only_public_media_from_each_source_is_collected(self):
        law = LawOfMessiah.objects.create(id='LPUBLIC', title='Law')
        step = Commandment.objects.create(id=1191, title='Step', title_negative='Step')
        lesson = Lesson.objects.create(id=1191, title='Lesson', commandment=step)
        law.related_steps.add(step)

        for owner in ({'law_of_messiah': law}, {'commandment': step}, {'lesson': lesson}):
            for is_public in (False, True):
                LawOfMessiahDrawing.objects.create(
                    **owner,
                    media_type='song',
                    title=f'{"Public" if is_public else "Private"} {next(iter(owner))}',
                    url=f'https://example.org/{next(iter(owner))}/{is_public}',
                    is_public=is_public,
                )
        for is_public in (False, True):
            Song.objects.create(
                commandment=step,
                title=f'{"Public" if is_public else "Private"} legacy',
                url=f'https://example.org/legacy/{is_public}',
                is_public=is_public,
            )

        songs = _collect_law_media_by_type(law)['song']
        self.assertEqual(len(songs), 4)
        self.assertTrue(all(item['is_public'] for item in songs))
        self.assertTrue(all(item['title'].startswith('Public') for item in songs))

    @patch('walkasjesus_app.views.law_of_messiah_view.media_file_exists', return_value=True)
    def test_private_law_drawing_cannot_be_primary(self, _media_file_exists):
        law = LawOfMessiah.objects.create(id='LPRIVATE', title='Law')
        LawOfMessiahDrawing.objects.create(
            law_of_messiah=law,
            media_type='drawing',
            img_url='https://example.org/private.png',
            is_public=False,
        )
        self.assertIsNone(_find_primary_drawing(law))

    def test_legacy_media_publication_change_invalidates_cached_pages(self):
        step = Commandment.objects.create(id=1192, title='Step', title_negative='Step')
        song = Song.objects.create(commandment=step, title='Song', is_public=True)
        before = get_media_cache_version()
        song.is_public = False
        song.save()
        self.assertGreater(get_media_cache_version(), before)

    def test_private_duplicate_does_not_hide_public_media(self):
        law = LawOfMessiah.objects.create(id='LDUP', title='Law')
        step = Commandment.objects.create(id=1193, title='Step', title_negative='Step')
        law.related_steps.add(step)
        common = {'media_type': 'song', 'title': 'Song', 'url': 'https://example.org/song'}
        LawOfMessiahDrawing.objects.create(law_of_messiah=law, is_public=False, **common)
        LawOfMessiahDrawing.objects.create(commandment=step, is_public=True, **common)
        self.assertEqual(len(_collect_law_media_by_type(law)['song']), 1)

    def test_related_steps_do_not_add_queries_per_step(self):
        one = LawOfMessiah.objects.create(id='LONE', title='Law')
        many = LawOfMessiah.objects.create(id='LMANY', title='Law')
        steps = [
            Commandment.objects.create(id=1200 + index, title='Step', title_negative='Step')
            for index in range(3)
        ]
        one.related_steps.add(steps[0])
        many.related_steps.add(*steps)
        request = RequestFactory().get('/')
        request.session = {}
        bible = SimpleNamespace(id='test', copyright='')

        def query_count(law_id):
            with patch('walkasjesus_app.views.law_of_messiah_view.UserPreferences', return_value=SimpleNamespace(bible=bible)):
                with patch('walkasjesus_app.views.law_of_messiah_view.render'):
                    with CaptureQueriesContext(connection) as captured:
                        LawOfMessiahDetailView().get(request, law_id)
            return len(captured)

        self.assertEqual(query_count(one.id), query_count(many.id))


class PairedMediaPresentationTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.step = Commandment.objects.create(id=1210, title='Step', title_negative='Step')
        self.law = LawOfMessiah.objects.create(id='LGALLERY', title='Law')
        self.law.related_steps.add(self.step)
        for index in range(4):
            LawOfMessiahDrawing.objects.create(
                commandment=self.step,
                media_type='picture',
                title=f'Picture {index}',
                description=f'Description {index}',
                author='Photographer',
                img_url=f'/static/images/picture-{index}.png',
                language='any',
                is_public=True,
            )
        LawOfMessiahDrawing.objects.create(
            commandment=self.step,
            media_type='movie',
            title='Synthetic video',
            url='https://www.youtube.com/embed/abcdefghijk',
            language='any',
            is_public=True,
        )

    @patch('requests.sessions.Session.request', side_effect=AssertionError('Unexpected external request'))
    def test_both_details_show_all_pictures_and_defer_video(self, _request):
        for name, pk in (
            ('commandments:detail', self.step.id),
            ('commandments:law_of_messiah_detail', self.law.id),
        ):
            with self.subTest(page=name):
                response = self.client.get(reverse(name, args=[pk]))
                self.assertEqual(response.status_code, 200)
                soup = BeautifulSoup(response.content, 'html.parser')
                gallery = soup.select_one('#detail-picture-carousel')
                self.assertEqual(len(gallery.select('.carousel-item')), 4)
                self.assertEqual(len(gallery.select('.carousel-indicators li')), 4)
                self.assertEqual(gallery.select_one('.carousel-control-next .sr-only').get_text(), 'Next')
                self.assertIn('Description 3', gallery.get_text())
                videos = soup.select('iframe')
                self.assertTrue(videos)
                self.assertTrue(all(video.get('loading') == 'lazy' for video in videos))

    def test_single_picture_has_no_unusable_controls(self):
        html = render_to_string(
            'commandments/_picture_gallery.html',
            {'pictures': [{'img_url': '/picture.png', 'title': 'Picture'}]},
        )
        gallery = BeautifulSoup(html, 'html.parser')
        self.assertEqual(len(gallery.select('.carousel-item')), 1)
        self.assertFalse(gallery.select('.carousel-control-next, .carousel-control-prev'))

    @patch('requests.sessions.Session.request', side_effect=AssertionError('Unexpected external request'))
    def test_shorts_on_step_law_and_lesson_respect_publication_and_audience(self, _request):
        lesson = Lesson.objects.create(id=1210, title='Lesson', commandment=self.step)
        for title, audience, public, url in (
            ('Visible short', 'any', True, 'https://www.youtube.com/shorts/abcdefghijk'),
            ('Ordinary link', 'any', True, 'https://example.org/short'),
            ('Instagram reel', 'any', True, 'https://www.instagram.com/reels/DhQNtYFN9iV'),
            ('TikTok video', 'any', True, 'https://www.tiktok.com/@praise.break163/video/7662173655295659277'),
            ('Private short', 'any', False, 'https://example.org/private'),
            ('Kids short', 'kids', True, 'https://example.org/kids'),
            ('Unsafe short', 'any', True, 'javascript://youtube.com/shorts/abcdefghijk'),
        ):
            LawOfMessiahDrawing.objects.create(
                commandment=self.step, media_type='shorts', title=title, url=url,
                target_audience=audience, language='en', is_public=public,
            )
        for name, pk in (
            ('commandments:detail', self.step.pk),
            ('commandments:law_of_messiah_detail', self.law.pk),
            ('commandments:lessondetail', lesson.pk),
        ):
            with self.subTest(page=name):
                response = self.client.get(reverse(name, args=[pk]))
                self.assertEqual(response.status_code, 200)
                soup = BeautifulSoup(response.content, 'html.parser')
                strip = soup.select_one('#shorts .shorts-strip')
                self.assertIsNotNone(strip)
                self.assertIn('Visible short', strip.get_text())
                self.assertIn('Ordinary link', strip.get_text())
                self.assertIn('Instagram reel', strip.get_text())
                self.assertIn('TikTok video', strip.get_text())
                self.assertEqual(len(strip.select('iframe')), 1)
                players = strip.select('.shorts-external-player')
                self.assertEqual(len(players), 2)
                self.assertEqual(players[1]['data-short-player'], 'https://www.tiktok.com/player/v1/7662173655295659277')
                self.assertIn('/media/instagram/', players[0]['data-instagram-endpoint'])
                self.assertFalse(strip.select('.shorts-load-player'))
                self.assertNotIn('Loading the player connects to TikTok', strip.get_text())
                self.assertEqual(len(strip.select('a')), 2 if name == 'commandments:lessondetail' else 1)
                self.assertNotContains(response, 'Private short')
                if name != 'commandments:lessondetail':
                    self.assertNotContains(response, 'Kids short')
                iframe = strip.select_one('iframe')
                self.assertEqual(iframe['loading'], 'lazy')
                self.assertIn('youtube.com/embed/abcdefghijk', iframe['src'])
                self.assertEqual(strip.select_one('a')['href'], 'https://example.org/short')
                self.assertNotContains(response, 'javascript://youtube.com')
                self.assertContains(response, 'data-cookie-decision="allowed"')
                self.assertContains(response, 'data-cookie-decision="denied"')
                self.assertContains(response, 'data-video-toggle')
                self.assertNotContains(response, 'data-video-consent')
                analytics = soup.select_one('script[data-cookie-analytics-src]')
                self.assertEqual(analytics['type'], 'text/plain')
                self.assertNotIn('src', analytics.attrs)
        self.assertIn('shorts', [badge['media_type'] for badge in self.step.media_type_badges()])
        self.assertIn('shorts', [badge['media_type'] for badge in self.law.media_type_badges()])

    def test_tiktok_player_only_accepts_canonical_urls(self):
        from .templatetags.media_extras import tiktok_player_url

        self.assertEqual(
            tiktok_player_url('https://www.tiktok.com/@person/video/7662173655295659277?track=1'),
            'https://www.tiktok.com/player/v1/7662173655295659277',
        )
        for value in ('https://tiktok.com.evil.example/@person/video/7662173655295659277',
                      'https://vm.tiktok.com/short', 'https://user@tiktok.com/@person/video/7662173655295659277'):
            self.assertEqual(tiktok_player_url(value), '')


class KidsOnlyMediaServerRenderingTestCase(TestCase):
    """Kids-only media (any media_type, not just superbook/henkieshow) must never be
    present in the server-rendered HTML unless the jc_kids_mode cookie is set, so it
    doesn't leak to non-JS clients such as curl or search engine crawlers."""

    def setUp(self):
        self.commandment = Commandment.objects.create(
            id=1002,
            title='Step 1002',
            title_negative='Step 1002 negative',
        )
        LawOfMessiahDrawing.objects.create(
            commandment=self.commandment,
            media_type=LawOfMessiahDrawing.MEDIA_TYPE_SHORTMOVIE,
            title='Kids only shortmovie',
            author='Someone',
            url='https://example.org/kids-shortmovie',
            target_audience='kids',
            language='en',
            is_public=True,
        )
        LawOfMessiahDrawing.objects.create(
            commandment=self.commandment,
            media_type=LawOfMessiahDrawing.MEDIA_TYPE_SONG,
            title='Adults song',
            author='Someone else',
            url='https://example.org/adults-song',
            target_audience='adults',
            language='en',
            is_public=True,
        )

    def test_kids_only_media_hidden_without_kids_mode_cookie(self):
        response = self.client.get(reverse('commandments:detail', args=[self.commandment.id]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'targetaudience="kids"')
        self.assertContains(response, 'targetaudience="adults"')

    def test_kids_only_media_shown_with_kids_mode_cookie(self):
        self.client.cookies['jc_kids_mode'] = 'true'
        response = self.client.get(reverse('commandments:detail', args=[self.commandment.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'targetaudience="kids"')


class CommentaryProxyViewTestCase(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_missing_required_params_returns_400(self):
        request = self.factory.get('/commentary-scriptura/', {'book': 'John'})
        response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('error', json.loads(response.content.decode('utf-8')))

    def test_append_unique_commentary_deduplicates_sections(self):
        merged = _append_unique_commentary('Line one\n\nLine two', 'Line two\n\nLine three')

        self.assertEqual(merged, 'Line one\n\nLine two\n\nLine three')

    def test_append_unique_commentary_deduplicates_repeated_paragraphs_in_single_text(self):
        merged = _append_unique_commentary('', 'Fast. See Lk 18:12N.\n\nFast. See Lk 18:12N.')

        self.assertEqual(merged, 'Fast. See Lk 18:12N.')

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    @override_settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=False)
    def test_local_david_stern_source_uses_embedded_jnt_data(self, mock_get):
        request = self.factory.get(
            '/commentary-scriptura/',
            {
                'source': 'david-stern',
                'book': 'Matthew',
                'chapter': '1',
            },
        )

        response = ScripturaCommentaryProxyView.as_view()(request)
        payload = json.loads(response.content.decode('utf-8'))

        self.assertEqual(response.status_code, 200)
        self.assertIn('18', payload)
        self.assertIn('Ruach HaKodesh', payload['18'])
        mock_get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    @override_settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=False)
    def test_local_david_stern_source_returns_empty_for_missing_chapter(self, mock_get):
        request = self.factory.get(
            '/commentary-scriptura/',
            {
                'source': 'david-stern',
                'book': 'Matthew',
                'chapter': '999',
            },
        )

        response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content.decode('utf-8')), {})
        mock_get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    @override_settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=False)
    def test_local_david_stern_source_returns_verse_entries_not_intro_only(self, mock_get):
        request = self.factory.get(
            '/commentary-scriptura/',
            {
                'source': 'david-stern',
                'book': 'Matthew',
                'chapter': '5',
            },
        )

        response = ScripturaCommentaryProxyView.as_view()(request)
        payload = json.loads(response.content.decode('utf-8'))

        self.assertEqual(response.status_code, 200)
        self.assertIn('3', payload)
        self.assertTrue(str(payload['3']).strip())
        self.assertNotIn('\n\n\n', payload['3'])
        mock_get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_proxy_calls_configured_bijbelapi_endpoint(self, mock_get):
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {'16': 'For God so loved the world'}
        mock_get.return_value = mock_response

        request = self.factory.get(
            '/commentary-scriptura/',
            {
                'source': 'matthew-henry',
                'book': 'John',
                'chapter': '3',
                'verse': '16',
            },
        )

        with self.settings(
            COMMENTARY_API_URL='https://www.bijbelapi.com/api/commentary',
            BIJBEL_API_KEY='test-key',
        ):
            response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content.decode('utf-8')), {'16': 'For God so loved the world'})
        mock_get.assert_called_once_with(
            'https://www.bijbelapi.com/api/commentary',
            params={
                'source': 'matthew-henry',
                'book': 'John',
                'chapter': '3',
                'verse': '16',
            },
            headers={'x-api-key': 'test-key'},
            timeout=20,
        )

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_proxy_returns_404_for_disabled_commentator(self, mock_get):
        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'matthew-henry', 'book': 'John', 'chapter': '3'},
        )

        with self.settings(COMMENTARY_DISABLED_SOURCES=['matthew-henry']):
            response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 404)
        self.assertIn('error', json.loads(response.content.decode('utf-8')))
        mock_get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_proxy_returns_403_for_david_stern_when_login_required_and_anonymous(self, mock_get):
        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'david-stern', 'book': 'John', 'chapter': '3'},
        )
        request.user = AnonymousUser()

        with self.settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=True):
            response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 403)
        self.assertIn('error', json.loads(response.content.decode('utf-8')))
        mock_get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_proxy_allows_david_stern_when_login_required_and_authenticated(self, mock_get):
        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'david-stern', 'book': 'Matthew', 'chapter': '1'},
        )
        request.user = SimpleNamespace(is_authenticated=True)

        with self.settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=True):
            response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertIn('18', payload)
        mock_get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_proxy_omits_api_key_header_when_not_configured(self, mock_get):
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {'0': 'intro'}
        mock_get.return_value = mock_response

        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'matthew-henry', 'book': 'John', 'chapter': '3'},
        )

        with self.settings(BIJBEL_API_KEY=''):
            response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        mock_get.assert_called_once()
        self.assertEqual(mock_get.call_args.kwargs['headers'], {})

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_upstream_error_returns_502(self, mock_get):
        mock_get.side_effect = Exception('upstream failed')

        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'matthew-henry', 'book': 'John', 'chapter': '3'},
        )

        response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 502)
        self.assertIn('error', json.loads(response.content.decode('utf-8')))


class SwordCommentaryProxyViewTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.source = SwordCommentarySource.objects.create(
            source_id='sword-kingcomments-en',
            module_name='KingComments',
            display_name='King',
            language='en',
            is_enabled=True,
            copyright_text='Copyrighted; Free non-commercial distribution',
        )
        SwordCommentaryEntry.objects.create(
            source=self.source,
            book='Genesis',
            book_key='genesis',
            chapter=1,
            verse=1,
            text='In the beginning commentary',
        )

    def test_proxy_returns_local_sword_commentary_entries(self):
        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'sword-kingcomments-en', 'book': 'Genesis', 'chapter': '1'},
        )

        response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content.decode('utf-8')), {'1': 'In the beginning commentary'})

    def test_proxy_returns_404_for_disabled_sword_source(self):
        request = self.factory.get(
            '/commentary-scriptura/',
            {'source': 'sword-kingcomments-en', 'book': 'Genesis', 'chapter': '1'},
        )

        with self.settings(COMMENTARY_DISABLED_SOURCES=['sword-kingcomments-en']):
            response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 404)
        self.assertIn('error', json.loads(response.content.decode('utf-8')))


class BibleTranslationsForLanguageViewTestCase(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @patch('walkasjesus_app.views.user_preferences.BibleTranslation')
    def test_hides_cjb_for_anonymous_when_login_required(self, mock_bible_translation):
        mock_bible_translation.return_value.all_in_supported_languages.return_value = [
            SimpleNamespace(id='de4e12af7f28f599-01', name='KJV', language='en'),
            SimpleNamespace(id='jnt-stern-en', name='Complete Jewish Bible (David H. Stern)', language='en'),
        ]

        request = self.factory.get('/bible-translations/?language=en')
        request.user = AnonymousUser()

        with self.settings(
            DEFAULT_BIBLE_ANY_LANGUAGE='de4e12af7f28f599-01',
            DEFAULT_BIBLE_PER_LANGUAGE={'en': 'jnt-stern-en'},
            CJB_BIBLE_ID='jnt-stern-en',
            CJB_BIBLE_ENABLED=True,
            CJB_BIBLE_LOGGED_IN_ONLY=True,
            DISABLED_BIBLE_TRANSLATIONS=[],
        ):
            response = BibleTranslationsForLanguageView.as_view()(request)

        payload = json.loads(response.content.decode('utf-8'))
        returned_ids = [entry['id'] for entry in payload['bibles']]
        self.assertEqual(returned_ids, ['de4e12af7f28f599-01'])
        self.assertEqual(payload['default_bible_id'], 'de4e12af7f28f599-01')

    @patch('walkasjesus_app.views.user_preferences.BibleTranslation')
    def test_shows_cjb_for_any_authenticated_user_when_login_required(self, mock_bible_translation):
        mock_bible_translation.return_value.all_in_supported_languages.return_value = [
            SimpleNamespace(id='de4e12af7f28f599-01', name='KJV', language='en'),
            SimpleNamespace(id='jnt-stern-en', name='Complete Jewish Bible (David H. Stern)', language='en'),
        ]

        request = self.factory.get('/bible-translations/?language=en')
        request.user = SimpleNamespace(is_authenticated=True, has_perm=lambda perm: False)

        with self.settings(
            DEFAULT_BIBLE_ANY_LANGUAGE='de4e12af7f28f599-01',
            DEFAULT_BIBLE_PER_LANGUAGE={'en': 'jnt-stern-en'},
            CJB_BIBLE_ID='jnt-stern-en',
            CJB_BIBLE_ENABLED=True,
            CJB_BIBLE_LOGGED_IN_ONLY=True,
            DISABLED_BIBLE_TRANSLATIONS=[],
        ):
            response = BibleTranslationsForLanguageView.as_view()(request)

        payload = json.loads(response.content.decode('utf-8'))
        returned_ids = [entry['id'] for entry in payload['bibles']]
        self.assertEqual(returned_ids, ['jnt-stern-en', 'de4e12af7f28f599-01'])
        self.assertEqual(payload['default_bible_id'], 'jnt-stern-en')


class BibleStudySharedPanelsTestCase(SimpleTestCase):
    def test_occurrence_batch_messages_are_translated(self):
        with translation.override('nl'):
            script = render_to_string('bible_study/_bible_study_script.html')
        self.assertIn('Overige verzen laden', script)
        self.assertIn('Sommige verzen konden niet worden geladen.', script)

    def test_dictionary_comparison_controls_are_translated(self):
        with translation.override('nl'):
            script = render_to_string('bible_study/_bible_study_script.html')
        self.assertIn('Vergelijk twee woorden', script)
        self.assertIn('Een derde woord vervangt de oudste selectie.', script)

    def test_ncv_link_is_rendered_before_blb_when_available(self):
        script = render_to_string('bible_study/_study_panels_script.html')
        self.assertIn('item.ncv_url', script)
        self.assertLess(script.index('/static/images/NCV.png'), script.index('/static/images/BLB.png'))
        self.assertIn("'Open ' + strongsNumber + ' in Nederlandse Concordantie Vertaling'", script)
        self.assertNotIn('ncv_analysis', script)
        self.assertNotIn('NCV —', script)

    def test_occurrence_options_keep_text_only_controls_out_of_the_dictionary_dialog(self):
        with translation.override('nl'):
            text_options = render_to_string('bible_study/_search_options.html', {
                'modal_id': 'bsWordSearchAdvancedModal', 'search_prefix': 'bs-search',
                'strong_search': False,
            })
            occurrence_options = render_to_string('bible_study/_search_options.html', {
                'modal_id': 'bsDictionarySearchAdvancedModal', 'search_prefix': 'bs-dictionary-search',
                'strong_search': True,
            })
        self.assertIn('id="bs-search-fuzziness"', text_options)
        self.assertIn('id="bs-search-exact-phrase"', text_options)
        self.assertIn('value="relevance"', text_options)
        self.assertNotIn('-fuzziness', occurrence_options)
        self.assertNotIn('-exact-phrase', occurrence_options)
        self.assertNotIn('value="relevance"', occurrence_options)
        self.assertIn('id="bs-dictionary-search-scope"', occurrence_options)
        self.assertIn('id="bs-dictionary-search-limit"', occurrence_options)
        self.assertIn('value="reverse-canonical"', occurrence_options)
        self.assertIn('Opslaan en zoeken', text_options)
        self.assertIn('Opslaan en zoeken', occurrence_options)

    def test_origin_explanations_are_translated_without_analysis_markers(self):
        with translation.override('nl'):
            script = render_to_string('bible_study/_study_panels_script.html')
        self.assertNotIn('bs-hebrew-part-overlap', script)
        self.assertNotIn('bs-hebrew-analysis-uncertain', script)
        self.assertNotIn('De onderstreepte letter kan zowel bij de woordstam', script)
        self.assertNotIn('mogelijk onvolledige analyse', script)
        self.assertIn('Afgeleid uit grammatica en woordvorm.', script)
        self.assertNotIn('Door STEPBible gemarkeerd onderdeel', script)
        self.assertNotIn('STEPBible-tagged component; role and boundaries', script)
        self.assertNotIn('Lemma uit het woordenboek van STEPBible', script)
        self.assertNotIn('STEPBible lexicon lemma.', script)
        self.assertIn('Sof pasoek: sluit een vers af', script)
        self.assertIn('Maqqef: verbindt woorden', script)
        self.assertIn('Paseq: scheidt woorden', script)
        self.assertIn('Mogelijke betekenissen (afhankelijk van de context)', script)
        self.assertIn('component.possible_meanings', script)

    def test_shared_original_renderer_and_preview_compile_and_render(self):
        script = render_to_string('bible_study/_study_panels_script.html')
        preview = render_to_string('bible_study/_study_reference_preview.html')
        self.assertEqual(script.count('function renderOriginalWordDetail('), 1)
        self.assertIn('hebrewWordStudyHtml(selectedWord)', script)
        self.assertIn('bs-search-parts-close', script)
        self.assertIn('bs-search-candidate-disclosure', script)
        self.assertIn('if (directGloss && !isHebrew && !searchDetails)', script)
        self.assertIn('if (selectedWord.grammar && !isHebrew && !searchDetails)', script)
        self.assertNotIn(".data('word-index') || ''", script)
        self.assertIn('renderOriginalWordDetail($target, payload, 0, true)', script)
        self.assertIn('bibleStudyLocalUsageHtml(candidate', script)
        self.assertIn('class="bs-hebrew-study-disclosure bs-meaning-experiment"', script)
        self.assertIn('class="form-control form-control-sm bs-meaning-select bs-meaning-input"', script)
        self.assertIn("$events.on('focus', '.bs-meaning-input'", script)
        self.assertIn("$input.data('meaningInputFocusValue', selected).val('');", script)
        self.assertIn('usage.map', script)
        self.assertNotIn('usage.slice', script)
        self.assertNotIn('items.slice(12)', script)
        with translation.override('nl'):
            dutch_script = render_to_string('bible_study/_study_panels_script.html')
        self.assertIn('Weergaven in de Statenvertaling', dutch_script)
        self.assertIn('Weergaven in OpenVertaling', dutch_script)
        self.assertIn("$root.find('.bible-study-original-shell", script)
        self.assertIn('fetchNext(nextVerse)', script)
        self.assertIn('waj-reference-preview-template', preview)
        self.assertIn('bs-occurrences-chunks', preview)

    def test_all_page_templates_load_the_shared_panels_through_base(self):
        base = get_template('base.html').template.source
        self.assertEqual(base.count('include "bible_study/_study_panels_script.html"'), 1)
        self.assertEqual(base.count('include "bible_study/_study_reference_preview.html"'), 1)
        for name in (
            'bible_study/bible_study.html',
            'maimonides/listing.html',
            'commandments/detail.html',
            'law_of_messiah/detail.html',
            'lessons/detail.html',
        ):
            with self.subTest(template=name):
                source = get_template(name).template.source
                self.assertIn('{% extends "base.html" %}', source)

    def test_page_scripts_do_not_keep_a_second_original_renderer(self):
        page_script = get_template('bible_study/_bible_study_script.html').template.source
        detail_script = (Path(settings.BASE_DIR) / 'static/js/customjs.js').read_text()
        self.assertIn('window.WAJBibleStudyPanels.create', page_script)
        self.assertIn('window.WAJBibleStudyPanels.create', detail_script)
        self.assertNotIn('function renderOriginalWordDetail', page_script)
        self.assertNotIn('bs-search-occurrences-btn', page_script)
        self.assertNotIn('bs-search-occurrence-detail-btn', page_script)
        self.assertNotIn('Word form in the matched verse', page_script)
        self.assertNotIn('escapeHtml(candidate.transliteration', page_script)
        self.assertIn('escapeHtml(occurrence ? occurrence.text', page_script)
        self.assertIn('bsWordSelection[candidates[0].strongs_number] = true', page_script)
        self.assertIn('if (study.unaligned_results)', page_script)
        self.assertIn('Word-study results may be incomplete for this translation.', page_script)
        self.assertIn('Use the third search box', page_script)
        self.assertIn("bsActiveSearchMode === 'lexicon' ? '#bs-dictionary-search-input'", page_script)
        self.assertIn("bsActiveSearchMode = this.id === 'bs-dictionary-search-btn' ? 'lexicon' : 'text'", page_script)
        self.assertIn("bsActiveSearchMode = this.id === 'bs-dictionary-search-input' ? 'lexicon' : 'text'", page_script)
        self.assertIn("mode: 'text'", page_script)
        self.assertNotIn('bs-search-word-study-enabled', page_script)
        self.assertNotIn('bs-search-mode', page_script)
        self.assertIn("originalLanguage: bsDictionaryLanguage()", page_script)
        self.assertIn("hebrew && greek ? 'both'", page_script)
        self.assertIn("options.mode === 'lexicon' && !options.originalLanguage", page_script)
        self.assertNotIn("var dictionary = studyEnabled &&", page_script)
        self.assertNotIn('detailOriginalRenderWordDetail', detail_script)
        self.assertNotIn('detail-inline-original', detail_script)

    def test_dictionary_summary_shows_selected_codes_and_lemmas_beside_query(self):
        script = render_to_string('bible_study/_bible_study_script.html')
        self.assertIn("var selectedWordSummary = (payload.selected_strongs || []).map", script)
        self.assertIn('return item.strongs_number === code;', script)
        self.assertIn('escapeHtml(candidate.lemma)', script)
        self.assertIn("(selectedWordSummary ? ' - ' + selectedWordSummary : '')", script)
        self.assertIn("(payload.mode === 'strongs' ? '' : '<em>'", script)
        self.assertNotIn("escapeHtml((payload.selected_strongs || []).join(', '))", script)


class BibleStudyLanguageCoverageTestCase(SimpleTestCase):
    databases = {'default'}

    @patch('walkasjesus_app.context_processors.available_sword_commentators_json', return_value='[]')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_dictionary_bible_search_is_initially_off(self, registry, _commentators):
        registry.return_value.all_in_supported_languages.return_value = []
        registry.return_value.get.return_value = None
        with translation.override('nl'):
            response = self.client.get(reverse('commandments:bible_study'), HTTP_ACCEPT_LANGUAGE='nl', follow=True)
        self.assertContains(response, 'id="bs-dictionary-search-bible">')
        self.assertContains(response, 'Strong ook in de Bijbel zoeken staat standaard uit.')

    @patch('walkasjesus_app.context_processors.available_sword_commentators_json', return_value='[]')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_word_study_invitation_is_translated(self, registry, _commentators):
        registry.return_value.all_in_supported_languages.return_value = []
        registry.return_value.get.return_value = None
        for language, heading, toggle, close, hide, combined in (
            ('en', 'Would you like to study words in more depth?', 'Show verse-by-verse word study', 'Close word study suggestion', 'Do not show this suggestion again in this browser', '(turn off for verse-by-verse word study)'),
            ('nl', 'Wil je diepere woordstudie doen?', 'Woordstudie per vers tonen', 'Suggestie voor woordstudie sluiten', 'Deze melding niet meer tonen in deze browser', '(uitzetten voor diepere woordstudie per vers)'),
        ):
            with self.subTest(language=language), translation.override(language):
                response = self.client.get(reverse('commandments:bible_study'), HTTP_ACCEPT_LANGUAGE=language, follow=True)
                self.assertContains(response, heading)
                self.assertContains(response, toggle)
                self.assertContains(response, f'aria-label="{close}"')
                self.assertContains(response, hide)
                self.assertContains(response, combined)

    @patch('walkasjesus_app.context_processors.available_sword_commentators_json', return_value='[]')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_bible_study_page_renders_settings_and_results(self, mock_bible_translation, _mock_sword_commentators):
        english_bible = MockBibleStudyBible(
            'en-kjv',
            'King James Version',
            'en',
            {
                ('JohnFirstBook', 2, 3): 'That which we have seen and heard declare we unto you.',
                ('JohnFirstBook', 2, 4): 'And these things write we unto you, that your joy may be full.',
                ('JohnFirstBook', 2, 5): 'This then is the message which we have heard of him.',
                ('JohnFirstBook', 2, 6): 'If we say that we have fellowship with him, and walk in darkness.',
            },
            copyright='Public domain',
        )
        mock_bible_translation.return_value.all_in_supported_languages.return_value = [english_bible]
        mock_bible_translation.return_value.get.side_effect = lambda bible_id: english_bible if bible_id == english_bible.id else None

        with self.settings(
            DEFAULT_BIBLE_ANY_LANGUAGE='en-kjv',
            DEFAULT_BIBLE_PER_LANGUAGE={'en': 'en-kjv'},
            DISABLED_BIBLE_TRANSLATIONS=[],
            CJB_BIBLE_ENABLED=False,
            DISABLE_CACHE_FOR_DEBUG=True,
        ):
            response = self.client.get(reverse('commandments:bible_study'))
            dutch_response = self.client.get(reverse('commandments:bible_study'), HTTP_ACCEPT_LANGUAGE='nl', follow=True)

        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('id="bibleStudyForm"', html)
        self.assertIn('id="bs-results-region"', html)
        self.assertNotIn('id="bs-search-original-language"', html)
        self.assertIn('id="bs-search-hebrew" checked', html)
        self.assertIn('id="bs-search-greek"', html)
        self.assertNotIn('id="bs-search-mode"', html)
        self.assertIn('Search words in Bible translation', html)
        self.assertIn('Search words in Strong', html)
        self.assertIn('id="bs-dictionary-search-input"', html)
        self.assertIn('id="bs-dictionary-search-btn"', html)
        self.assertIn('id="bs-passage-search-btn"', html)
        self.assertEqual(html.count('class="bs-word-search-panel bs-search-method-panel"'), 3)
        self.assertIn('Use the third search box', html)
        self.assertNotIn('id="bs-search-word-study-enabled"', html)
        self.assertNotIn('Include Hebrew/Greek word study', html)
        self.assertNotIn('data-search-mode=', html)
        self.assertEqual(html.count('data-target="#bsWordSearchAdvancedModal"'), 1)
        self.assertEqual(html.count('class="col-lg-4 mb-3"'), 3)
        self.assertIn('These options apply only to searching words in Bible verses.', html)
        self.assertIn('Select Hebrew, Greek or both before searching the dictionary.', html)
        self.assertNotIn('Search original-word meanings and Strong&#x27;s numbers, then select words', html)
        self.assertIn('Check Hebrew, Greek or both', html)
        self.assertIn('The second box searches only the first selected translation', html)
        self.assertIn('A word without a link was not reliably aligned', html)
        self.assertNotIn('You can also search for words or phrases in the first selected translation and jump straight', html)
        self.assertIn('King James Version', html)
        self.assertIn('That which we have seen and heard declare we unto you.', html)
        self.assertEqual(html.count('data-bs-nav="prev" data-step="5"'), 2)
        self.assertEqual(html.count('data-bs-nav="next" data-step="5"'), 2)
        dutch_html = dutch_response.content.decode('utf-8')
        self.assertIn('Zoek woorden in het Strong-woordenboek', dutch_html)
        self.assertIn('Bijbelvertaling 1', dutch_html)
        self.assertIn('Bijbelvertaling 2', dutch_html)
        self.assertIn('Hebreeuws', dutch_html)
        self.assertIn('/static/images/StepBible.png', html)
        self.assertIn('/static/images/BLB.png', html)
        self.assertIn('https://www.stepbible.org/?q=version=KJV@strong=', html)
        self.assertIn('class="jc-tooltip-host jc-tooltip-immediate"', html)
        self.assertIn('data-jc-tooltip=', html)
        self.assertEqual(html.count('function renderOriginalWordDetail('), 1)
        self.assertIn('window.WAJBibleStudyPanels.create', html)

    @patch('walkasjesus_app.views.user_preferences.BibleTranslation')
    def test_bible_translations_endpoint_returns_bibles_for_each_language(self, mock_bible_translation):
        mock_bible_translation.return_value.all_in_supported_languages.return_value = [
            SimpleNamespace(id='en-kjv', name='KJV', language='en'),
            SimpleNamespace(id='en-nkjv', name='NKJV', language='en'),
            SimpleNamespace(id='nl-hsv', name='HSV', language='nl'),
            SimpleNamespace(id='nl-svv', name='SVV', language='nl'),
        ]

        with self.settings(
            DEFAULT_BIBLE_ANY_LANGUAGE='en-kjv',
            DEFAULT_BIBLE_PER_LANGUAGE={'en': 'en-kjv', 'nl': 'nl-hsv'},
            DISABLED_BIBLE_TRANSLATIONS=[],
            CJB_BIBLE_ENABLED=False,
        ):
            cases = [
                ('en', ['en-kjv', 'en-nkjv', 'nl-hsv', 'nl-svv'], 'en-kjv'),
                ('nl', ['nl-hsv', 'nl-svv', 'en-kjv', 'en-nkjv'], 'nl-hsv'),
            ]
            for language_code, expected_ids, expected_default in cases:
                with self.subTest(language_code=language_code):
                    response = self.client.get(
                        reverse('commandments:bible_translations_for_language'),
                        {'language': language_code},
                    )
                    self.assertEqual(response.status_code, 200)
                    payload = json.loads(response.content.decode('utf-8'))
                    self.assertEqual([entry['id'] for entry in payload['bibles']], expected_ids)
                    self.assertEqual(payload['default_bible_id'], expected_default)

    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_bible_study_verses_endpoint_returns_texts_for_english_and_dutch_bibles(self, mock_bible_translation):
        english_bible = MockBibleStudyBible(
            'en-kjv',
            'KJV',
            'en',
            {
                ('John', 3, 16): 'For God so loved the world',
                ('John', 3, 17): 'For God sent not his Son into the world to condemn the world',
            },
        )
        dutch_bible = MockBibleStudyBible(
            'nl-hsv',
            'HSV',
            'nl',
            {
                ('Genesis', 1, 1): 'In het begin schiep God de hemel en de aarde.',
                ('Genesis', 1, 2): 'De aarde nu was woest en leeg.',
            },
        )
        bible_map = {
            english_bible.id: english_bible,
            dutch_bible.id: dutch_bible,
        }
        mock_bible_translation.return_value.get.side_effect = lambda bible_id: bible_map.get(bible_id)

        with self.settings(DISABLED_BIBLE_TRANSLATIONS=[], CJB_BIBLE_ENABLED=False):
            cases = [
                ('en-kjv', 'John', 3, 16, 17, {
                    '16': 'For God so loved the world',
                    '17': 'For God sent not his Son into the world to condemn the world',
                }),
                ('nl-hsv', 'Genesis', 1, 1, 2, {
                    '1': 'In het begin schiep God de hemel en de aarde.',
                    '2': 'De aarde nu was woest en leeg.',
                }),
            ]
            for bible_id, book, chapter, start_verse, end_verse, expected_verses in cases:
                with self.subTest(bible_id=bible_id, book=book):
                    response = self.client.post(
                        reverse('commandments:bible_study_verses'),
                        {
                            'bible_id': bible_id,
                            'book': book,
                            'chapter': chapter,
                            'start_verse': start_verse,
                            'end_verse': end_verse,
                        },
                    )
                    self.assertEqual(response.status_code, 200)
                    payload = json.loads(response.content.decode('utf-8'))
                    self.assertEqual(payload['verses'], expected_verses)

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_bible_study_search_endpoint_uses_api_bible_for_first_translation(self, mock_bible_translation, mock_requests_get):
        cache.clear()
        mock_bible_translation.return_value.get.return_value = SimpleNamespace(
            id='en-kjv',
            name='King James Version',
            language='en',
        )
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            'data': {
                'total': 1,
                'verses': [
                    {
                        'id': 'REV.22.2',
                        'reference': 'Revelation 22:2',
                        'text': 'In the midst of the street of it, and on either side of the river, was there the tree of life.',
                    }
                ],
            }
        }
        mock_requests_get.return_value = mock_response

        with self.settings(DISABLED_BIBLE_TRANSLATIONS=[], CJB_BIBLE_ENABLED=False, BIBLE_API_KEY='test-key', DISABLE_CACHE_FOR_DEBUG=True):
            response = self.client.get(
                reverse('commandments:bible_study_search'),
                {'bible_id': 'en-kjv', 'query': 'Tree of life'},
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload['query'], 'Tree of life')
        self.assertEqual(payload['bible_display_name'], 'EN - King James Version')
        self.assertEqual(payload['results'][0]['reference'], 'Revelation 22:2')
        called_url = mock_requests_get.call_args.args[0]
        self.assertIn('/v1/bibles/en-kjv/search?', called_url)
        called_params = parse_qs(urlparse(called_url).query)
        self.assertEqual(called_params['query'][0], 'Tree of life')
        self.assertEqual(called_params['limit'][0], '10')
        self.assertEqual(called_params['offset'][0], '0')
        self.assertEqual(called_params['sort'][0], 'canonical')
        self.assertEqual(called_params['fuzziness'][0], 'AUTO')
        self.assertEqual(mock_requests_get.call_args.kwargs['headers']['api-key'], 'test-key')

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_bible_study_search_endpoint_accepts_advanced_api_bible_options(self, mock_bible_translation, mock_requests_get):
        cache.clear()
        mock_bible_translation.return_value.get.return_value = SimpleNamespace(
            id='en-kjv',
            name='King James Version',
            language='en',
        )
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            'data': {
                'total': 75,
                'verseCount': 64,
                'verses': [
                    {
                        'id': 'GEN.1.11',
                        'reference': 'Genesis 1:11',
                        'text': 'Let the earth bring forth grass, the herb yielding seed, and the fruit tree yielding fruit.',
                    }
                ],
            }
        }
        mock_requests_get.return_value = mock_response

        with self.settings(DISABLED_BIBLE_TRANSLATIONS=[], CJB_BIBLE_ENABLED=False, BIBLE_API_KEY='test-key', DISABLE_CACHE_FOR_DEBUG=True):
            response = self.client.get(
                reverse('commandments:bible_study_search'),
                {
                    'bible_id': 'en-kjv',
                    'query': 'tree',
                    'limit': '25',
                    'offset': '50',
                    'sort': 'canonical',
                    'fuzziness': '0',
                    'range': 'GEN.1.1-MAL.4.6',
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload['limit'], 25)
        self.assertEqual(payload['offset'], 50)
        self.assertEqual(payload['sort'], 'canonical')
        self.assertEqual(payload['fuzziness'], '0')
        self.assertEqual(payload['range'], 'GEN.1.1-MAL.4.6')
        self.assertEqual(payload['page'], 3)
        self.assertEqual(payload['page_count'], 3)
        called_params = parse_qs(urlparse(mock_requests_get.call_args_list[0].args[0]).query)
        self.assertEqual(called_params['range'][0], 'GEN.1.1-MAL.4.6')
        self.assertEqual(called_params['offset'][0], '50')
        self.assertEqual(called_params['sort'][0], 'canonical')
        self.assertEqual(called_params['fuzziness'][0], '0')

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_bible_study_search_page_labels_use_bible_order(self, mock_bible_translation, mock_requests_get):
        cache.clear()
        mock_bible_translation.return_value.get.return_value = SimpleNamespace(
            id='en-kjv',
            name='King James Version',
            language='en',
        )
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            'data': {
                'total': 2,
                'verseCount': 2,
                'verses': [
                    {'id': 'EZK.31.9', 'reference': 'Ezekiel 31:9', 'text': 'tree'},
                    {'id': 'DEU.6.11', 'reference': 'Deuteronomy 6:11', 'text': 'tree'},
                ],
            }
        }
        mock_requests_get.return_value = mock_response

        with self.settings(DISABLED_BIBLE_TRANSLATIONS=[], CJB_BIBLE_ENABLED=False, BIBLE_API_KEY='test-key', DISABLE_CACHE_FOR_DEBUG=True):
            response = self.client.get(
                reverse('commandments:bible_study_search'),
                {'bible_id': 'en-kjv', 'query': 'tree', 'limit': '2'},
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload['pages'][0]['range_label'], 'Deuteronomy 6:11–Ezekiel 31:9')


class CommentaryTranslationViewTestCase(SimpleTestCase):
    @patch('walkasjesus_app.views.user_preferences.requests.post')
    def test_batch_translation_can_translate_dutch_to_english(self, post):
        post.return_value.json.return_value = ['repentance']
        self.assertEqual(_translate_google_batch(['bekering'], 'en', batch_only=True, source_language='nl'),
                         ['repentance'])
        self.assertEqual(post.call_args.kwargs['params']['sl'], 'nl')
        self.assertEqual(post.call_args.kwargs['params']['tl'], 'en')

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    @patch('walkasjesus_app.views.user_preferences.requests.post')
    def test_original_text_batch_timeout_does_not_retry_each_word(self, post, get):
        post.side_effect = requests.Timeout('timeout')
        with self.assertLogs('walkasjesus_app.views.user_preferences', level='WARNING'):
            with self.assertRaises(requests.Timeout):
                _translate_google_batch(['one', 'two'], 'nl', batch_only=True)
        self.assertEqual(post.call_args.kwargs['timeout'], 3)
        get.assert_not_called()

    @patch('walkasjesus_app.views.user_preferences._translate_commentary_text')
    def test_translation_endpoint_machine_translates_commentary_text(self, mock_translate_commentary_text):
        cache.clear()
        mock_translate_commentary_text.return_value = 'In het begin'

        response = self.client.post(
            reverse('commandments:commentary_translate'),
            {'text': 'In the beginning', 'target_language': 'nl'},
        )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload['translated_text'], 'In het begin')
        self.assertEqual(payload['language'], 'nl')
        self.assertTrue(payload['machine_translated'])
        mock_translate_commentary_text.assert_called_once_with('In the beginning', 'nl')

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    @patch('walkasjesus_app.views.user_preferences.requests.post')
    def test_translation_provider_failure_returns_original_text(self, mock_requests_post, mock_requests_get):
        mock_requests_post.side_effect = RuntimeError('primary provider unavailable')
        mock_requests_get.side_effect = RuntimeError('fallback provider unavailable')

        self.assertEqual(
            _translate_commentary_text('In the beginning', 'nl'),
            'In the beginning',
        )

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch')
    def test_translation_endpoint_supports_batch_texts(self, mock_translate_batch):
        cache.clear()
        mock_translate_batch.return_value = ['zaad', 'zaaien']

        response = self.client.post(
            reverse('commandments:commentary_translate'),
            {'texts': json.dumps(['seed', 'sowing']), 'target_language': 'nl'},
        )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload['translations']['seed'], 'zaad')
        self.assertEqual(payload['translations']['sowing'], 'zaaien')
        mock_translate_batch.assert_called_once_with(['seed', 'sowing'], 'nl')

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch')
    def test_strict_translation_does_not_return_original_on_provider_failure(self, translate_batch):
        cache.clear()
        translate_batch.side_effect = requests.Timeout('unavailable')
        with self.assertLogs('walkasjesus_app.views.user_preferences', level='ERROR'):
            response = self.client.post(reverse('commandments:commentary_translate'), {
                'texts': json.dumps(['seed']), 'target_language': 'nl', 'strict': '1',
            })
        self.assertEqual(response.status_code, 503)
        translate_batch.assert_called_once_with(['seed'], 'nl', batch_only=True)

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch')
    def test_strict_translation_returns_translated_texts(self, translate_batch):
        cache.clear()
        translate_batch.return_value = ['zaad']
        response = self.client.post(reverse('commandments:commentary_translate'), {
            'texts': json.dumps(['seed', 'seed']), 'target_language': 'nl', 'strict': '1',
        })
        self.assertEqual(response.json()['translations'], {'seed': 'zaad'})
        translate_batch.assert_called_once_with(['seed'], 'nl', batch_only=True)
        self.client.post(reverse('commandments:commentary_translate'), {
            'texts': json.dumps(['seed']), 'target_language': 'nl', 'strict': '1',
        })
        self.assertEqual(translate_batch.call_count, 1)


class CommentaryCoverageForGenesisTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.lightfoot = SwordCommentarySource.objects.create(
            source_id='sword-lightfoot-en',
            module_name='Lightfoot',
            display_name='John Lightfoot',
            language='en',
            is_enabled=True,
            copyright_text='Public Domain',
        )
        self.king_en = SwordCommentarySource.objects.create(
            source_id='sword-kingcomments-en',
            module_name='KingComments',
            display_name='King',
            language='en',
            is_enabled=True,
            copyright_text='Copyrighted; Free non-commercial distribution',
        )
        self.king_nl = SwordCommentarySource.objects.create(
            source_id='sword-kingcomments-nl',
            module_name='DutKingComments',
            display_name='King',
            language='nl',
            is_enabled=True,
            copyright_text='Copyrighted; Free non-commercial distribution',
        )
        self.dutkant = SwordCommentarySource.objects.create(
            source_id='sword-dutkant-nl',
            module_name='DutKant',
            display_name='Statenvertaling Kanttekeningen',
            language='nl',
            is_enabled=True,
            copyright_text='Public Domain',
        )

        entries = [
            (self.lightfoot, 'John Lightfoot on Genesis 1:1'),
            (self.king_en, 'King commentary on Genesis 1:1'),
            (self.king_nl, 'King commentaar op Genesis 1:1'),
            (self.dutkant, 'Kanttekening bij Genesis 1:1'),
        ]
        for source, text in entries:
            SwordCommentaryEntry.objects.create(
                source=source,
                book='Genesis',
                book_key='genesis',
                chapter=1,
                verse=1,
                text=text,
            )

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    def test_genesis_commentary_is_available_for_all_sources_except_david_stern(self, mock_get):
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {'1': 'Matthew Henry on Genesis 1:1'}
        mock_get.return_value = mock_response

        cases = [
            ('matthew-henry', 'Matthew Henry on Genesis 1:1'),
            ('sword-lightfoot-en', 'John Lightfoot on Genesis 1:1'),
            ('sword-kingcomments-en', 'King commentary on Genesis 1:1'),
            ('sword-kingcomments-nl', 'King commentaar op Genesis 1:1'),
            ('sword-dutkant-nl', 'Kanttekening bij Genesis 1:1'),
        ]

        for source_id, expected_text in cases:
            with self.subTest(source_id=source_id):
                request = self.factory.get(
                    reverse('commandments:commentary_scriptura'),
                    {'source': source_id, 'book': 'Genesis', 'chapter': '1', 'verse': '1'},
                )
                response = ScripturaCommentaryProxyView.as_view()(request)
                self.assertEqual(response.status_code, 200)
                payload = json.loads(response.content.decode('utf-8'))
                self.assertEqual(payload.get('1'), expected_text)

    @patch('walkasjesus_app.views.user_preferences.requests.get')
    @override_settings(DAVID_STERN_COMMENTARY_LOGGED_IN_ONLY=False)
    def test_genesis_commentary_handles_david_stern_as_separate_exception(self, mock_get):
        request = self.factory.get(
            reverse('commandments:commentary_scriptura'),
            {'source': 'david-stern', 'book': 'Genesis', 'chapter': '1', 'verse': '1'},
        )

        response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content.decode('utf-8')), {})
        mock_get.assert_not_called()

    def test_lightfoot_commentary_proxy_returns_original_text_for_frontend_translation(self):
        request = self.factory.get(
            reverse('commandments:commentary_scriptura'),
            {'source': 'sword-lightfoot-en', 'book': 'Genesis', 'chapter': '1', 'verse': '1'},
        )

        response = ScripturaCommentaryProxyView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload, {'1': 'John Lightfoot on Genesis 1:1'})
