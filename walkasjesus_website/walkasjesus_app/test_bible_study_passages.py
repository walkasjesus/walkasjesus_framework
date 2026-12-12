import json
import gzip
import re
import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from bible_lib import BibleBooks as BibleLibBibleBooks
from bible_lib.bible_api.api_bible import ApiBible
from bible_lib.simple_cache import SimpleCache
from django.core.cache import cache
from django.core.management import call_command, CommandError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from walkasjesus_app.views.bible_study_view import (
    BibleStudyNaslagView,
    _study_naslag_index,
    _study_naslag_index_for_file,
    _CANONICAL_CHAPTER_COUNTS,
    _load_chapter_index,
    _primary_chapter_index_bible_id,
    _study_verse_references,
    _study_reference_metadata,
    _study_verse_text,
    _study_section_headings,
)
from walkasjesus_app.lib.strongs_service import (
    _stepbible_rows_for_verse,
    english_alignment_payload,
    english_hebrew_references,
    hebrew_english_references,
    hebrew_reference_metadata,
    psalm_english_reference,
    psalm_hebrew_reference,
    psalm_verse_mapping,
)
from walkasjesus_app.lib.sefaria import _topic_excerpt, jewish_word_explanation
from walkasjesus_app.views.detail_jewish_sources_view import _primary_passage_text, detail_keywords
from walkasjesus_app.models import Commandment, LawOfMessiah, LawOfMessiahBibleReference, PrimaryBibleReference
from walkasjesus_app.models.bibles import LocalOpenVertalingBible, LocalStatenvertalingBible
from walkasjesus_app.views.admin.admin_bible_view import AdminBibleView


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'detail-jewish-tests'}})
class DetailJewishSourcesTest(TestCase):
    topics = [
        {'slug': 'teshuvah', 'title': 'Repentance (Teshuvah)', 'names': ['Repentance', 'Repent']},
        {'slug': 'faith', 'title': 'Faith', 'names': ['Faith', 'Belief', 'Believing']},
        {'slug': 'love', 'title': 'Love', 'names': ['Love']},
        {'slug': 'prayer', 'title': 'Prayer', 'names': ['Prayer']},
        {'slug': 'forgiveness', 'title': 'Forgiveness', 'names': ['Forgiveness', 'Forgiving']},
        {'slug': 'justice', 'title': 'Justice', 'names': ['Justice', 'Righteousness']},
        {'slug': 'mercy', 'title': 'Mercy', 'names': ['Mercy']},
        {'slug': 'hope', 'title': 'Hope', 'names': ['Hope']},
        {'slug': 'wisdom', 'title': 'Wisdom', 'names': ['Wisdom']},
        {'slug': 'god', 'title': 'God', 'names': ['God']},
        {'slug': 'beliefs', 'title': 'Beliefs', 'names': ['Belief', 'Believing']},
        {'slug': 'hands', 'title': 'Hands', 'names': ['Hands']},
        {'slug': 'time', 'title': 'Time', 'names': ['Time']},
        {'slug': 'jesus', 'title': 'Jesus', 'names': ['Jesus']},
    ]

    @classmethod
    def setUpTestData(cls):
        cls.step = Commandment.objects.create(id=9876, title='Repent and believe the gospel')
        PrimaryBibleReference.objects.create(
            commandment=cls.step, book='Mark',
            begin_chapter=1, begin_verse=15, end_chapter=1, end_verse=15,
        )
        cls.law = LawOfMessiah.objects.create(id='TEST-JEW', title='Love your neighbor')
        cls.nt = LawOfMessiahBibleReference.objects.create(
            law_of_messiah=cls.law, reference_type=LawOfMessiahBibleReference.TYPE_KEY_NT,
            book='Mark', begin_chapter=1, begin_verse=15, end_chapter=1, end_verse=15,
        )
        cls.ot = LawOfMessiahBibleReference.objects.create(
            law_of_messiah=cls.law, reference_type=LawOfMessiahBibleReference.TYPE_KEY_OT,
            book='Leviticus', begin_chapter=19, begin_verse=18, end_chapter=19, end_verse=18,
        )

    def setUp(self):
        cache.clear()

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_keywords_use_title_and_primary_passage_without_topic_index(self, topic_index):
        topic_index.return_value = self.topics
        keywords = detail_keywords(
            'Repent and believe the gospel', 'Repent ye and believe. Love your neighbor. Be righteous. Godhead.',
        )
        self.assertEqual([item['query'] for item in keywords], ['Repent', 'Believe', 'Gospel', 'Love', 'Neighbor', 'Righteous'])
        self.assertEqual([item['source'] for item in keywords], ['both', 'both', 'title', 'primary', 'primary', 'primary'])
        topic_index.assert_not_called()

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_narrative_idioms_do_not_become_unrelated_keywords(self, topic_index):
        topic_index.return_value = self.topics
        keywords = detail_keywords(
            'Repent', 'From that time Jesus began to preach: Repent, for the kingdom of heaven is at hand.',
        )
        self.assertEqual([item['query'] for item in keywords], ['Repent', 'Preach', 'Kingdom', 'Heaven'])
        explicit = detail_keywords('Time', 'From that time Jesus began to preach.')
        self.assertEqual(explicit[0]['query'], 'Time')

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_treat_keyword_precedes_meaningless_topic_matches_for_step_38(self, topic_index):
        topic_index.return_value = self.topics + [
            {'slug': 'therefore', 'title': 'Therefore', 'names': ['Therefore']},
            {'slug': 'like-jacob', 'title': 'Like Jacob', 'names': ['Like Jacob']},
        ]
        self.step.title = 'Treat others as you would like to be treated yourself'
        self.step.save(update_fields=['title'])
        reference = self.step.primarybiblereference_set.first()
        reference.book = 'Matthew'
        reference.begin_chapter = reference.end_chapter = 7
        reference.begin_verse = reference.end_verse = 12
        reference.save()
        for language in ('nl', 'en'):
            with self.subTest(language=language), translation.override(language):
                self.client.cookies['django_language'] = language
                response = self.client.get(reverse('commandments:commandment_jewish_sources', args=[self.step.pk]))
                self.assertEqual(response.status_code, 200)
                keywords = response.json()['keywords']
                self.assertEqual(keywords[0]['query'], 'Treat')
                self.assertEqual(keywords[0]['dictionary_query'], 'Treat')
                self.assertEqual(keywords[0]['translated_title'], 'Behandel' if language == 'nl' else 'Treat')
                self.assertNotIn('Therefore', [item['query'] for item in keywords])
                self.assertNotIn('Like', [item['query'] for item in keywords])
        self.assertEqual(detail_keywords('Treating others', '')[0]['query'], 'Treat')
        self.assertEqual(detail_keywords('Treated with care', '')[0]['query'], 'Treat')

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_title_keywords_can_find_multiword_topics_without_generic_filler(self, topic_index):
        topic_index.return_value = self.topics + [
            {'slug': 'ol-malchut-shamayim', 'title': 'Ol Malchut Shamayim', 'names': ['Ol Malchut Shamayim', 'Yoke of Heaven']},
            {'slug': 'importance', 'title': 'Importance', 'names': ['Importance']},
            {'slug': 'things', 'title': 'Things', 'names': ['Things']},
        ]
        keywords = detail_keywords(
            'Being Unequally Yoked in Matters of Godly Importance', 'God. These things matter.',
        )
        self.assertEqual([item['query'] for item in keywords], ['Yoke', 'Unequally', 'Godly', 'God'])
        self.assertEqual(keywords[0]['title'], 'Yoke')
        self.assertEqual(keywords[-1]['source'], 'primary')

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_keywords_are_bounded_and_deduplicated(self, topic_index):
        topic_index.return_value = self.topics + [{
            'slug': 'mercy-other', 'title': 'Mercy (trait)', 'names': ['Mercy'],
        }]
        keywords = detail_keywords(
            'Pray and forgive', 'Righteousness, love, mercy, hope, wisdom, and Godhead.',
        )
        self.assertEqual([item['query'] for item in keywords[:2]], ['Pray', 'Forgive'])
        self.assertEqual(len(keywords), 6)
        self.assertEqual(len({item['query'] for item in keywords}), 6)
        self.assertNotIn('God', [item['query'] for item in keywords])

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_specific_title_concepts_precede_generic_divine_aliases(self, topic_index):
        topic_index.return_value = self.topics + [{
            'slug': 'god-alias', 'title': 'God', 'names': ['Blessed'],
        }]
        keywords = detail_keywords('Blessed are they who hunger for righteousness', '')
        self.assertEqual([item['query'] for item in keywords], ['Blessed', 'Hunger', 'Righteousness'])

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_dictionary_keywords_preserve_title_words_instead_of_sefaria_topic_names(self, topic_index):
        topic_index.return_value = [
            {'slug': 'tzaddik', 'title': 'Tsaddik', 'names': ['Righteousness']},
            {'slug': 'ol-malchut-shamayim', 'title': 'Ol Malchut Shamayim', 'names': ['Yoke of Heaven']},
        ]
        keywords = detail_keywords('Hunger for righteousness and being yoked', '')
        self.assertEqual([item['query'] for item in keywords], ['Hunger', 'Righteousness', 'Yoke'])
        self.assertEqual([item['dictionary_query'] for item in keywords], ['Hunger', 'Righteousness', 'Yoke'])
        primary = detail_keywords('Blessed', 'They thirst for righteousness.')
        self.assertEqual(primary[-1]['dictionary_query'], 'Righteousness')
        self.step.title = 'Hunger for righteousness'
        self.step.save(update_fields=['title'])
        self.client.cookies['django_language'] = 'nl'
        with translation.override('nl'):
            response = self.client.get(reverse('commandments:commandment_jewish_sources', args=[self.step.pk]))
        keyword = next(item for item in response.json()['keywords'] if item['query'] == 'Righteousness')
        self.assertEqual(keyword['dictionary_query'], 'Righteousness')
        self.assertEqual(keyword['translated_dictionary_title'], 'Gerechtigheid')

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_a14_uses_canonical_title_in_both_interface_languages(self, topic_index):
        topic_index.return_value = self.topics + [
            {'slug': 'wholeness', 'title': 'Wholeness', 'names': ['Perfection']},
            {'slug': 'holiness', 'title': 'Holiness', 'names': ['Holiness']},
            {'slug': 'ki', 'title': 'Ki', 'names': ['Because']},
            {'slug': 'speeches1', 'title': 'Speeches', 'names': ['Conversation']},
        ]
        self.law.title = "Aspiring to God's Perfection & Holiness"
        self.law.save(update_fields=['title'])
        self.nt.book = 'PeterFirstBook'
        self.nt.begin_verse = 15
        self.nt.end_verse = 16
        self.nt.save()
        expected = {'Striving', 'Perfection', 'Holiness', 'Holy', 'Conduct', 'Called'}
        for language in ('nl', 'en'):
            with self.subTest(language=language), translation.override(language):
                self.client.cookies['django_language'] = language
                if language == 'nl':
                    self.assertNotEqual(LawOfMessiah.objects.get(pk=self.law.pk).title, "Aspiring to God's Perfection & Holiness")
                response = self.client.get(reverse('commandments:law_of_messiah_jewish_sources', args=[self.law.pk]))
                self.assertEqual(response.status_code, 200)
                keywords = response.json()['keywords']
                self.assertEqual({item['query'] for item in keywords}, expected)
                self.assertEqual(len(keywords), 6)
                self.assertEqual([item['query'] for item in keywords[:3]], ['Striving', 'Perfection', 'Holiness'])
                if language == 'nl':
                    self.assertEqual({item['translated_title'] for item in keywords}, {
                        'Streven', 'Perfectie', 'Heiligheid', 'Heilig', 'Levenswandel', 'Geroepen',
                    })

    @patch('walkasjesus_app.views.detail_jewish_sources_view._tagged_book')
    def test_primary_passage_reads_only_its_local_verse_range(self, tagged_book):
        tagged_book.return_value = {
            '1': {'1': [['', ['outside']]], '2': [['G1', ['repent']]], '3': [['G2', ['believe']]]},
            '2': {'1': [['G3', ['love']]], '2': [['', ['outside']]]},
        }
        reference = SimpleNamespace(
            book='Mark', begin_chapter=1, begin_verse=2, end_chapter=2, end_verse=1,
        )
        self.assertEqual(_primary_passage_text(reference), 'repent believe love')
        tagged_book.assert_called_once_with('kjv', 'Mark')

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_step_endpoint_uses_bundled_primary_text(self, topic_index):
        topic_index.return_value = self.topics
        response = self.client.get(reverse('commandments:commandment_jewish_sources', args=[self.step.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['primary_reference'], 'Mark 1:15')
        self.assertEqual([item['query'] for item in response.json()['keywords'][:2]], ['Repent', 'Believe'])
        self.assertEqual(response.json()['keywords'][0]['source'], 'both')
        self.assertFalse(response.json()['warning'])

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    @patch('walkasjesus_app.views.detail_jewish_sources_view._primary_passage_text')
    def test_law_endpoint_prefers_key_nt_and_then_key_ot(self, passage_text, topic_index):
        topic_index.return_value = self.topics
        passage_text.return_value = 'Love thy neighbour as thyself.'
        url = reverse('commandments:law_of_messiah_jewish_sources', args=[self.law.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(passage_text.call_args.args[0].pk, self.nt.pk)
        self.assertEqual(response.json()['keywords'][0]['source'], 'both')
        self.nt.delete()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(passage_text.call_args.args[0].pk, self.ot.pk)
        self.assertEqual(response.json()['primary_reference'], 'Leviticus 19:18')

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_missing_primary_passage_explicitly_uses_title_only(self, topic_index):
        topic_index.return_value = self.topics
        self.step.primarybiblereference_set.all().delete()
        response = self.client.get(reverse('commandments:commandment_jewish_sources', args=[self.step.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['warning'])
        self.assertFalse(response.json()['primary_reference'])
        self.assertTrue(all(item['source'] == 'title' for item in response.json()['keywords']))

    @patch('walkasjesus_app.views.detail_jewish_sources_view._tagged_book')
    def test_missing_local_text_is_an_explicit_error(self, tagged_book):
        for chapters in ({}, {'1': {'15': [['G1', []]]}}):
            with self.subTest(chapters=chapters):
                tagged_book.return_value = chapters
                with self.assertLogs('walkasjesus_app.views.detail_jewish_sources_view', level='WARNING'):
                    response = self.client.get(reverse('commandments:commandment_jewish_sources', args=[self.step.pk]))
                self.assertEqual(response.status_code, 503)
                self.assertIn('error', response.json())

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_keyword_endpoint_does_not_depend_on_sefaria_availability(self, topic_index):
        topic_index.side_effect = requests.RequestException('unavailable')
        url = reverse('commandments:commandment_jewish_sources', args=[self.step.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['keywords'])
        topic_index.assert_not_called()

    @patch('walkasjesus_app.lib.sefaria._topic_index', side_effect=requests.RequestException('unavailable'))
    def test_unlisted_title_and_primary_words_remain_searchable(self, topic_index):
        keywords = detail_keywords('Nurture friendships and cultivate patience',
                                   'Encourage neighbors and share kindness.')
        self.assertEqual([item['query'] for item in keywords],
                         ['Nurture', 'Friendships', 'Cultivate', 'Patience', 'Encourage', 'Neighbors'])
        self.assertTrue(all(item['query'] == item['dictionary_query'] and not item['slug'] for item in keywords))
        topic_index.assert_not_called()

    def test_title_variants_are_deduplicated_and_primary_terms_reserved(self):
        keywords = detail_keywords('Encourage and encouraging friends with kindness and patience and courage',
                                   'Show mercy and kindness to strangers.')
        self.assertEqual(sum(item['query'].lower().startswith('encourag') for item in keywords), 1)
        self.assertEqual(len(keywords), 6)
        self.assertEqual(keywords[-1]['source'], 'primary')

    def test_short_meaningful_title_word_and_empty_inputs(self):
        keywords = detail_keywords('Go and preach the gospel', 'Jesus said go and preach.')
        self.assertEqual([item['query'] for item in keywords[:3]], ['Go', 'Preach', 'Gospel'])
        self.assertEqual(keywords[0]['source'], 'both')
        self.assertEqual(detail_keywords('Therefore, be as you are', ''), [])

    def test_primary_king_james_verb_forms_are_searchable(self):
        keywords = detail_keywords('Go and preach the gospel', 'He that believeth and speaketh.')
        self.assertEqual([item['query'] for item in keywords],
                         ['Go', 'Preach', 'Gospel', 'Believe', 'Speak'])


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'sefaria-tests'}})
class SefariaWordExplanationTest(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_exact_topics_related_teshuvah_and_public_domain_dictionary(self, get_json):
        def response(path, params=None):
            if '/api/words/' in path:
                return [
                    {'headword': 'שׁוּב I', 'parent_lexicon': 'Jastrow Dictionary',
                     'parent_lexicon_details': {'version_title': 'London, Luzac, 1903'},
                     'content': {'senses': [{'definition': '<i>to return</i> (<i>to God</i>)<i>; to repent</i>. '
                                                           '<a href="/Sotah">Sotah</a>'}]},
                     'refs': ['Sotah 10b:12']},
                    {'headword': 'שׁוּב', 'parent_lexicon': 'Klein Dictionary',
                     'content': {'senses': [{'definition': 'copyrighted'}]}},
                ]
            if '/api/name/' in path:
                return {'completion_objects': [
                    {'title': 'שוב', 'key': 'returning', 'type': 'Topic'},
                    {'title': 'שובה', 'key': 'shabbat-shuvah', 'type': 'Topic'},
                ]}
            if '/api/topics/' in path:
                slug = path.rsplit('/', 1)[-1]
                return {'slug': slug, 'primaryTitle': {'en': slug}, 'numSources': 3, 'refs': [
                    {'ref': 'Example 1:1', 'order': {'curatedPrimacy': {'en': 1}},
                     'descriptions': {'en': {'title': 'Example'}}}
                ]}
            self.fail(path)

        get_json.side_effect = response
        result = jewish_word_explanation('שׁוּב', 'H7725')
        self.assertEqual(result['dictionary'][0]['meanings'], ['to return (to God); to repent'])
        self.assertEqual(len(result['dictionary']), 1)
        self.assertEqual([topic['title'] for topic in result['topics']], ['returning', 'teshuvah'])
        self.assertTrue(result['topics'][1]['related'])
        self.assertEqual(result['unavailable'], [])
        count = get_json.call_count
        self.assertEqual(jewish_word_explanation('שׁוּב', 'H7725'), result)
        self.assertEqual(get_json.call_count, count)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_lazy_curated_sources_and_verified_public_domain_version(self, get_json):
        def response(path, params=None):
            if '/api/words/' in path:
                return []
            if '/api/name/' in path:
                return {'completion_objects': [{'title': 'דפק', 'key': 'knocking', 'type': 'Topic'}]}
            if '/api/topics/' in path:
                return {'slug': 'knocking', 'primaryTitle': {'en': 'Knocking'},
                        'refs': [
                            {'ref': 'Example 1:1', 'order': {'curatedPrimacy': {'en': 1}},
                             'descriptions': {'en': {'title': 'Notable source'}}},
                            {'ref': 'Other 1:1', 'order': {'curatedPrimacy': {'en': 2}},
                             'descriptions': {'en': {'title': 'Excluded source'}}},
                            {'ref': 'Example 1:2', 'order': {},
                             'descriptions': {'en': {'title': 'Not curated'}}},
                        ]}
            if path == '/api/index/':
                return [{'contents': [
                    {'title': 'Example', 'primary_category': 'Commentary'},
                    {'title': 'Other', 'primary_category': 'Talmud'},
                ]}]
            if '/api/texts/' in path:
                if params.get('ven'):
                    return {'license': 'Public Domain', 'versionTitle': 'Old edition',
                            'text': '<b>Public explanation</b>'}
                return {'license': 'CC-BY-NC', 'versionTitle': 'Restricted edition',
                        'text': 'Restricted text',
                        'versions': [{'license': 'Public Domain', 'language': 'en',
                                      'actualLanguage': 'en', 'versionTitle': 'Old edition'}]}
            self.fail(path)

        get_json.side_effect = response
        url = reverse('commandments:bible_study_sefaria')
        params = {'lemma': 'דָּפַק', 'strong': 'H1849'}
        result = self.client.get(url, params).json()
        self.assertNotIn('sources', result['topics'][0])
        self.assertFalse(any('/api/texts/' in call.args[0] or '/api/index/' in call.args[0]
                             for call in get_json.call_args_list))
        params.update(stage='topic', topic='knocking')
        self.assertEqual(self.client.get(url, params).json()['categories'],
                         [{'name': 'Commentary', 'count': 1}, {'name': 'Talmud', 'count': 1}])
        self.assertFalse(any('/api/texts/' in call.args[0] for call in get_json.call_args_list))
        params.update(stage='category', category='Commentary')
        self.assertEqual(self.client.get(url, params).json()['sources'],
                         [{'ref': 'Example 1:1', 'title': 'Notable source'}])
        params.update(stage='source', ref='Other 1:1')
        self.assertEqual(self.client.get(url, params).status_code, 400)
        params['ref'] = 'Example 1:1'
        result = self.client.get(url, params).json()
        self.assertEqual(result['excerpt']['text'], 'Public explanation')
        self.assertEqual(result['excerpt']['version'], 'Old edition')
        self.assertNotIn('Restricted text', str(result))
        count = get_json.call_count
        self.assertEqual(self.client.get(url, params).json(), result)
        self.assertEqual(get_json.call_count, count)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_topic_without_notable_sources_is_not_returned(self, get_json):
        def response(path, params=None):
            if '/api/words/' in path:
                return []
            if '/api/name/' in path:
                return {'completion_objects': [{'title': 'דפק', 'key': 'knocking', 'type': 'Topic'}]}
            return {'slug': 'knocking', 'primaryTitle': {'en': 'Knocking'},
                    'refs': [{'ref': 'Example 1:1', 'order': {}}]}
        get_json.side_effect = response
        self.assertEqual(jewish_word_explanation('דָּפַק', 'H1849')['topics'], [])

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_source_without_public_domain_edition_is_not_shown(self, get_json):
        get_json.return_value = {
            'license': 'CC-BY-NC', 'versionTitle': 'Restricted edition', 'text': 'Restricted text',
            'versions': [{'license': 'CC-BY-NC', 'language': 'en', 'versionTitle': 'Restricted edition'}],
        }
        self.assertIsNone(_topic_excerpt([{'ref': 'Example 1:1'}]))

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_empty_reusable_edition_does_not_hide_another_available_edition(self, get_json):
        get_json.side_effect = [
            {'license': 'CC0', 'versionTitle': 'Empty', 'text': [],
             'versions': [{'license': 'CC0', 'language': 'en', 'versionTitle': 'Empty'},
                          {'license': 'Public Domain', 'language': 'en', 'versionTitle': 'Available'}]},
            {'license': 'Public Domain', 'versionTitle': 'Available', 'text': [['Available text']]},
        ]
        self.assertEqual(_topic_excerpt([{'ref': 'Example 1:1'}])['text'], 'Available text')
        self.assertEqual(get_json.call_args.args[1]['ven'], 'Available')

    @patch('walkasjesus_app.lib.sefaria.jewish_topic_sources')
    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_category_omits_empty_and_restricted_sources_and_caches_text(self, get_json, topic_sources):
        topic_sources.return_value = {'Talmud': [
            {'ref': 'Allowed 1:1', 'title': 'Available'},
            {'ref': 'Empty 1:1', 'title': 'Empty'},
            {'ref': 'Restricted 1:1', 'title': 'Restricted'},
        ]}
        def response(path, params=None):
            if 'Restricted' in path:
                return {'versions': [{'license': 'CC-BY-NC', 'language': 'en', 'versionTitle': 'Restricted'}]}
            return {'license': 'CC0', 'versionTitle': 'Community',
                    'versions': [{'license': 'CC0', 'language': 'en', 'versionTitle': 'Community'}],
                    'text': [['Available text']] if 'Allowed' in path else [[]]}
        get_json.side_effect = response
        url = reverse('commandments:bible_study_sefaria')
        params = {'stage': 'category', 'lemma': 'שוב', 'strong': 'H7725', 'topic': 'teshuvah', 'category': 'Talmud'}
        result = self.client.get(url, params).json()
        self.assertEqual(result['sources'], [{'ref': 'Allowed 1:1', 'title': 'Available'}])
        self.assertEqual(result['external_sources'], [])
        count = get_json.call_count
        self.client.get(url, params)
        self.assertEqual(get_json.call_count, count)

    @patch('walkasjesus_app.lib.sefaria._cached_excerpt', return_value=None)
    @patch('walkasjesus_app.lib.sefaria.jewish_topic_sources')
    def test_word_commentary_without_reusable_text_preserves_external_sources(self, topic_sources, excerpt):
        sources = [{'ref': 'Commentary 1:1', 'title': 'Justice and righteousness'},
                   {'ref': 'Commentary 1:2', 'title': 'The pursuit of justice'}]
        topic_sources.return_value = {'Commentary': sources}
        params = {'stage': 'category', 'lemma': 'צֶדֶק', 'strong': 'H6664',
                  'topic': 'justice', 'category': 'Commentary'}
        url = reverse('commandments:bible_study_sefaria')
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'sources': [], 'external_sources': sources})
        self.assertEqual(excerpt.call_count, 2)
        self.assertEqual(self.client.get(url, {**params, 'category': 'Other'}).status_code, 400)
        self.assertEqual(excerpt.call_count, 2)

    @patch('walkasjesus_app.lib.sefaria.jewish_topic_sources')
    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_category_network_failure_is_explicit_and_can_be_retried(self, get_json, topic_sources):
        topic_sources.return_value = {'Talmud': [{'ref': 'Example 1:1', 'title': 'Example'}]}
        get_json.side_effect = requests.Timeout('unavailable')
        params = {'stage': 'category', 'lemma': 'שוב', 'strong': 'H7725', 'topic': 'teshuvah', 'category': 'Talmud'}
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            for _ in range(2):
                self.assertEqual(self.client.get(reverse('commandments:bible_study_sefaria'), params).status_code, 503)
        self.assertEqual(get_json.call_count, 2)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_full_topic_index_finds_exact_hebrew_titles_not_fuzzy_topics(self, get_json):
        def response(path, params=None):
            if '/api/words/' in path:
                return []
            if '/api/name/' in path:
                return {'completion_objects': []}
            if path == '/api/topics':
                return [{'slug': 'knocking', 'primaryTitle': {'en': 'Knocking', 'he': 'דפק'}},
                        {'slug': 'other', 'primaryTitle': {'en': 'Other', 'he': 'דפקה'}}]
            return {'slug': 'knocking', 'primaryTitle': {'en': 'Knocking'}, 'refs': [
                {'ref': 'Example 1:1', 'order': {'curatedPrimacy': {'en': 1}},
                 'descriptions': {'en': {'title': 'Example'}}},
            ]}
        get_json.side_effect = response
        self.assertEqual([item['slug'] for item in jewish_word_explanation('דפק', 'H1849')['topics']], ['knocking'])
        self.assertTrue(any(call.args[0] == '/api/topics' and call.args[1]['limit'] == '0'
                            for call in get_json.call_args_list))

    @patch('walkasjesus_app.lib.sefaria._cached_excerpt')
    @patch('walkasjesus_app.lib.sefaria._get_json')
    @patch('walkasjesus_app.lib.sefaria.requests.post')
    def test_search_handles_current_hit_ids_topics_terms_and_pagination(self, post, get_json, excerpt):
        post.return_value = Mock()
        def search_response(url, json, timeout):
            ref = 'Example 2:2' if json.get('start') == 10 else 'Example 2:1'
            return Mock(json=Mock(return_value={'hits': {'total': {'value': 25}, 'hits': [
                {'_id': ref + ' (A version (with parentheses) [en])',
                 'highlight': {'naive_lemmatizer': ['Restricted highlight']}},
                {'_id': ref + ' (Other version [en])'},
            ]}}))
        post.side_effect = search_response
        def response(path, params=None):
            if path == '/api/index/':
                return [{'title': 'Example', 'primary_category': 'Midrash'}]
            if path == '/api/topics':
                return [{'slug': 'teshuvah', 'primaryTitle': {'en': 'Repentance (Teshuvah)', 'he': 'תשובה'}},
                        {'slug': 'laws-of-repentance', 'primaryTitle': {'en': 'Laws of Teshuvah'}}]
            if path == '/api/topics/teshuvah':
                return {'slug': 'teshuvah', 'refs': [
                    {'ref': 'Other 1:1', 'order': {'curatedPrimacy': {'en': 1}},
                     'descriptions': {'en': {'title': 'Notable source'}}},
                ]}
            if path == '/api/topics/laws-of-repentance':
                return {'slug': 'laws-of-repentance', 'refs': [
                    {'ref': 'Other 1:2', 'order': {},
                     'descriptions': {'en': {'title': 'Ordinary source'}}},
                ]}
            if path == '/api/terms/Teshuvah':
                return {'name': 'Teshuvah', 'titles': [{'text': 'תשובה'}]}
            self.fail(path)
        get_json.side_effect = response
        excerpt.return_value = {'text': 'Reusable text', 'license': 'CC0'}
        params = {'stage': 'search', 'q': 'teshuvah'}
        url = reverse('commandments:bible_study_sefaria')
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['next_offset'], 10)
        self.assertEqual(data['sources'][0]['ref'], 'Example 2:1')
        self.assertEqual(data['sources'][0]['category'], 'Midrash')
        self.assertEqual(len(data['sources']), 1)
        self.assertEqual(data['topics'][0]['slug'], 'teshuvah')
        self.assertTrue(data['topics'][0]['has_notable_sources'])
        self.assertTrue(data['topics'][0]['url'].endswith('?tab=notable-sources'))
        self.assertFalse(data['topics'][1]['has_notable_sources'])
        self.assertTrue(data['topics'][1]['url'].endswith('?tab=sources'))
        excerpt.assert_called_once_with('Example 2:1')
        self.assertEqual(data['term']['titles'], ['תשובה'])
        self.assertNotIn('Restricted highlight', str(data))
        self.client.get(url, params)
        self.assertEqual(post.call_count, 1)
        topic_requests = sum('/api/topics/' in call.args[0] for call in get_json.call_args_list)
        params['offset'] = 10
        next_page = self.client.get(url, params).json()
        self.assertEqual(next_page['sources'][0]['ref'], 'Example 2:2')
        self.assertEqual(next_page['topics'], [])
        self.assertEqual(sum('/api/topics/' in call.args[0] for call in get_json.call_args_list), topic_requests)
        self.assertEqual(post.call_args.kwargs['json']['start'], 10)
        params['offset'] = 0
        self.assertEqual(self.client.get(url, params).json()['sources'][0]['ref'], 'Example 2:1')

    @patch('walkasjesus_app.lib.sefaria._curated_topic', side_effect=requests.Timeout('unavailable'))
    @patch('walkasjesus_app.lib.sefaria._topic_index')
    @patch('walkasjesus_app.lib.sefaria._catalog_categories', return_value={})
    @patch('walkasjesus_app.lib.sefaria.requests.post')
    def test_search_topic_classification_failure_is_visible_and_retryable(
            self, post, catalog, topic_index, curated_topic):
        post.return_value.json.return_value = {'hits': {'total': 0, 'hits': []}}
        topic_index.return_value = [{'slug': 'teshuvah', 'names': ['Teshuvah']}]
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            for _ in range(2):
                self.assertEqual(self.client.get(reverse('commandments:bible_study_sefaria'), {
                    'stage': 'search', 'q': 'teshuvah',
                }).status_code, 503)
        self.assertEqual(curated_topic.call_count, 2)

    @patch('walkasjesus_app.lib.sefaria._cached_excerpt', return_value=None)
    @patch('walkasjesus_app.lib.sefaria._group_topic_sources')
    @patch('walkasjesus_app.lib.sefaria._curated_topic')
    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_search_category_without_reusable_text_preserves_external_source_links(
            self, topic_index, curated_topic, topic_sources, excerpt):
        source = {'ref': 'Example 1:1', 'title': 'Days of repentance'}
        topic_index.return_value = [{'slug': 'the-ten-days-of-repentance'}]
        curated_topic.return_value = {'sources': [source]}
        topic_sources.return_value = {'Kabbalah': [source]}
        result = self.client.get(reverse('commandments:bible_study_sefaria'), {
            'stage': 'search-category', 'topic': 'the-ten-days-of-repentance', 'category': 'Kabbalah',
        }).json()
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['external_sources'], [source])
        excerpt.assert_called_once_with('Example 1:1')

    @patch('walkasjesus_app.views.bible_study_view._translate_google_batch')
    @patch('walkasjesus_app.lib.sefaria.requests.post')
    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_related_topics_are_lazy_visible_deduplicated_and_cached(self, get_json, post, translate):
        yom_kippur = {'topic': 'yom-kippur', 'title': {'en': 'Yom Kippur', 'he': 'יום כיפור'},
                      'shouldDisplay': True}
        def response(path, params=None):
            if path == '/api/topics':
                return [{'slug': 'teshuvah', 'primaryTitle': {'en': 'Repentance'}},
                        {'slug': 'the-ten-days-of-repentance', 'primaryTitle': {'en': 'Days of Repentance'}}]
            self.assertEqual(params, {'with_links': '1', 'annotate_links': '1', 'group_related': '1'})
            slug = path.rsplit('/', 1)[-1]
            return {'slug': slug, 'links': {
                'related-to': {'shouldDisplay': True, 'links': [
                    yom_kippur, yom_kippur,
                    {'topic': slug, 'title': {'en': 'Self'}},
                    {'topic': 'hidden', 'title': {'en': 'Hidden'}, 'shouldDisplay': False},
                    {'topic': '../unsafe', 'title': {'en': 'Unsafe'}},
                    {'topic': 'missing-title', 'title': {}},
                ]},
                'is-a': {'shouldDisplay': False, 'links': [
                    {'topic': 'holidays', 'title': {'en': 'Holidays'}},
                ]},
            }}
        get_json.side_effect = response
        params = {'stage': 'search-related', 'q': 'repentance', 'query_language': 'en'}
        url = reverse('commandments:bible_study_sefaria')
        result = self.client.get(url, params).json()
        self.assertEqual(result['related_topics'], [
            {'slug': 'yom-kippur', 'title': 'Yom Kippur', 'hebrew_title': 'יום כיפור'},
        ])
        count = get_json.call_count
        self.assertEqual(self.client.get(url, params).json(), result)
        self.assertEqual(get_json.call_count, count)
        post.assert_not_called()
        translate.assert_not_called()

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_related_topic_failures_are_visible_and_can_be_retried(self, get_json):
        get_json.side_effect = [
            [{'slug': 'teshuvah', 'primaryTitle': {'en': 'Repentance'}}],
            requests.Timeout('unavailable'),
            {'slug': 'teshuvah', 'links': {}},
        ]
        params = {'stage': 'search-related', 'q': 'repentance', 'query_language': 'en'}
        url = reverse('commandments:bible_study_sefaria')
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            self.assertEqual(self.client.get(url, params).status_code, 503)
        self.assertEqual(self.client.get(url, params).json()['related_topics'], [])
        self.assertEqual(get_json.call_count, 3)
        self.assertEqual(self.client.get(url, {**params, 'q': 'x'}).status_code, 400)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_related_topics_reject_malformed_upstream_links(self, get_json):
        get_json.side_effect = [
            [{'slug': 'teshuvah', 'primaryTitle': {'en': 'Repentance'}}],
            {'slug': 'teshuvah', 'links': {'related-to': {'shouldDisplay': True, 'links': 'invalid'}}},
        ]
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            self.assertEqual(self.client.get(reverse('commandments:bible_study_sefaria'), {
                'stage': 'search-related', 'q': 'repentance', 'query_language': 'en',
            }).status_code, 503)

    @patch('walkasjesus_app.lib.sefaria.requests.post')
    def test_search_rejects_invalid_input_and_surfaces_timeout(self, post):
        url = reverse('commandments:bible_study_sefaria')
        for params in ({'q': 'x'}, {'q': 'test', 'offset': '-1'}, {'q': 'test', 'offset': '201'},
                       {'q': 'test', 'offset': 'invalid'}):
            self.assertEqual(self.client.get(url, {'stage': 'search', **params}).status_code, 400)
        post.assert_not_called()
        post.side_effect = requests.Timeout('unavailable')
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            self.assertEqual(self.client.get(url, {'stage': 'search', 'q': 'test'}).status_code, 503)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_search_topics_reuse_lazy_curated_categories_and_licensed_excerpts(self, get_json):
        def response(path, params=None):
            if path == '/api/topics':
                return [{'slug': 'the-ten-days-of-repentance',
                         'primaryTitle': {'en': 'The Ten Days of Repentance'}}]
            if path == '/api/topics/the-ten-days-of-repentance':
                return {'slug': 'the-ten-days-of-repentance', 'refs': [
                    {'ref': 'Example 1:1', 'order': {'curatedPrimacy': {'en': 1}},
                     'descriptions': {'en': {'title': 'Returning to God'}}},
                    {'ref': 'Example 1:2', 'order': {},
                     'descriptions': {'en': {'title': 'Not curated'}}},
                ]}
            if path == '/api/index/':
                return [{'title': 'Example', 'primary_category': 'Halakhah'}]
            if path == '/api/texts/Example%201%3A1':
                return {'license': 'CC0', 'versionTitle': 'Community', 'text': 'A reusable explanation',
                        'versions': [{'license': 'CC0', 'language': 'en', 'versionTitle': 'Community'}]}
            self.fail(path)
        get_json.side_effect = response
        url = reverse('commandments:bible_study_sefaria')
        params = {'topic': 'the-ten-days-of-repentance'}
        result = self.client.get(url, {**params, 'stage': 'search-topic'}).json()
        self.assertTrue(result['has_notable_sources'])
        self.assertEqual(result['categories'], [{'name': 'Halakhah', 'count': 1}])
        self.assertTrue(result['url'].endswith('?tab=notable-sources'))
        self.assertFalse(any('/api/texts/' in call.args[0] for call in get_json.call_args_list))
        result = self.client.get(url, {**params, 'stage': 'search-category', 'category': 'Halakhah'}).json()
        self.assertEqual(result['sources'], [{'ref': 'Example 1:1', 'title': 'Returning to God'}])
        result = self.client.get(url, {**params, 'stage': 'search-source',
                                      'category': 'Halakhah', 'ref': 'Example 1:1'}).json()
        self.assertEqual(result['excerpt']['text'], 'A reusable explanation')
        self.assertEqual(sum('/api/topics/the-ten-days-of-repentance' == call.args[0]
                             for call in get_json.call_args_list), 1)
        self.assertEqual(self.client.get(url, {**params, 'stage': 'search-source',
                                              'category': 'Halakhah', 'ref': 'Example 1:2'}).status_code, 400)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_search_topic_without_curated_sources_only_links_to_full_collection(self, get_json):
        get_json.side_effect = [
            [{'slug': 'laws-of-repentance'}],
            {'slug': 'laws-of-repentance', 'refs': [
                {'ref': 'Example 1:1', 'descriptions': {'en': {'title': 'Ordinary source'}}, 'order': {}},
            ]},
        ]
        result = self.client.get(reverse('commandments:bible_study_sefaria'), {
            'stage': 'search-topic', 'topic': 'laws-of-repentance',
        }).json()
        self.assertFalse(result['has_notable_sources'])
        self.assertEqual(result['categories'], [])
        self.assertTrue(result['url'].endswith('/laws-of-repentance?tab=sources'))
        self.assertEqual(get_json.call_count, 2)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_search_topic_rejects_invalid_slugs_and_reports_retryable_failure(self, get_json):
        url = reverse('commandments:bible_study_sefaria')
        self.assertEqual(self.client.get(url, {'stage': 'search-topic', 'topic': '../unsafe'}).status_code, 400)
        get_json.assert_not_called()
        get_json.side_effect = [
            [{'slug': 'teshuvah'}], requests.Timeout('unavailable'),
            {'slug': 'teshuvah', 'refs': []},
        ]
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            self.assertEqual(self.client.get(url, {'stage': 'search-topic', 'topic': 'teshuvah'}).status_code, 503)
        self.assertEqual(self.client.get(url, {'stage': 'search-topic', 'topic': 'teshuvah'}).status_code, 200)

    @patch('walkasjesus_app.views.bible_study_view.jewish_source_search')
    @patch('walkasjesus_app.views.bible_study_view._translate_google_batch')
    def test_dutch_search_translates_query_displays_both_and_caches_translation(self, translate, search):
        translate.return_value = ['repentance']
        search.return_value = {'sources': [], 'topics': [], 'next_offset': 10}
        url = reverse('commandments:bible_study_sefaria')
        params = {'stage': 'search', 'q': 'bekering', 'query_language': 'nl'}
        result = self.client.get(url, params).json()
        self.assertEqual(result['query'], 'bekering')
        self.assertEqual(result['search_query'], 'repentance')
        self.assertTrue(result['query_translated'])
        translate.assert_called_once_with(['bekering'], 'en', batch_only=True, source_language='nl')
        search.assert_called_once_with('repentance', 0)
        self.client.get(url, {**params, 'offset': 10})
        self.assertEqual(translate.call_count, 1)
        search.assert_called_with('repentance', 10)

    @patch('walkasjesus_app.views.bible_study_view.jewish_source_search')
    @patch('walkasjesus_app.views.bible_study_view._translate_google_batch')
    def test_hebrew_and_english_queries_are_not_translated(self, translate, search):
        search.return_value = {'sources': [], 'topics': []}
        for query, language in (('תשובה', 'nl'), ('repentance', 'en')):
            result = self.client.get(reverse('commandments:bible_study_sefaria'), {
                'stage': 'search', 'q': query, 'query_language': language,
            }).json()
            self.assertEqual(result['search_query'], query)
            self.assertFalse(result['query_translated'])
        translate.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.jewish_source_search')
    @patch('walkasjesus_app.views.bible_study_view._translate_google_batch')
    def test_query_translation_failure_does_not_search_untranslated_dutch(self, translate, search):
        translate.side_effect = requests.Timeout('translation unavailable')
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            response = self.client.get(reverse('commandments:bible_study_sefaria'), {
                'stage': 'search', 'q': 'bekering', 'query_language': 'nl',
            })
        self.assertEqual(response.status_code, 503)
        search.assert_not_called()

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_failures_are_reported_and_not_cached(self, get_json):
        get_json.side_effect = requests.Timeout('Sefaria unavailable')
        with self.assertLogs('walkasjesus_app.lib.sefaria', level='ERROR'):
            first = jewish_word_explanation('דָּפַק', 'H1849')
            second = jewish_word_explanation('דָּפַק', 'H1849')
        self.assertEqual(first['unavailable'], ['dictionary', 'topics'])
        self.assertEqual(second['unavailable'], first['unavailable'])
        self.assertEqual(get_json.call_count, 4)

    @patch('walkasjesus_app.lib.sefaria._get_json')
    def test_endpoint_rejects_non_hebrew_and_non_hebrew_strongs(self, get_json):
        url = reverse('commandments:bible_study_sefaria')
        for data in ({'lemma': '../unsafe', 'strong': 'H7725'}, {'lemma': 'שוב', 'strong': 'G123'}):
            self.assertEqual(self.client.get(url, data).status_code, 400)
        get_json.assert_not_called()


class BibleStudyNaslagTest(SimpleTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'articles.json.gz'
        self.path_patch = patch('walkasjesus_app.views.bible_study_view._OGW_REFERENCE_PATH', self.path)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        _study_naslag_index_for_file.cache_clear()
        self.addCleanup(_study_naslag_index_for_file.cache_clear)

    def write_articles(self, articles):
        with gzip.open(self.path, 'wt', encoding='utf-8') as handle:
            json.dump({'articles': articles}, handle)

    def test_reference_mapping_and_unsupported_references(self):
        article = {
            'id': 'urn:ogw:personen:test', 'title': 'Test', 'category': 'personen',
            'text': 'Test text', 'url': 'https://opengodsword.com/test.html',
            'human_reviewed': False,
            'references': [{'ref': value} for value in [
                'hosea 1:12', 'psalmen 34:1', 'genesis 1:2-3',
                'henoch 1:1', 'hosea 1:13',
            ]],
        }
        self.write_articles([article])
        mapping = {'Hosea': {'1:12': [(2, 1)], '1:13': None}}
        with patch('walkasjesus_app.views.bible_study_view._study_reference_metadata',
                   return_value={'dutch_to_hebrew': mapping}):
            index, entries = _study_naslag_index()
        self.assertIn(article['id'], index[('Hosea', 2, 1)])
        self.assertIn(article['id'], index[('Psalms', 34, 1)])
        self.assertIn(article['id'], index[('Genesis', 1, 2)])
        self.assertIn(article['id'], index[('Genesis', 1, 3)])
        self.assertNotIn(('Hosea', 1, 13), index)
        refs = entries[article['id']]['references']
        self.assertEqual(refs[0]['reference'], 'Hos.2:1')
        self.assertEqual(refs[1]['reference'], 'Psa.34:1')
        self.assertEqual(refs[2]['reference'], 'Gen.1:2-3')
        self.assertIsNone(refs[3]['reference'])
        self.assertIsNone(refs[4]['reference'])

    def test_view_returns_place_and_surfaces_missing_data(self):
        self.write_articles([{
            'id': 'urn:ogw:plaatsen:test', 'title': 'Testplaats', 'category': 'plaatsen',
            'text': 'Onzekere locatie', 'url': 'https://opengodsword.com/test.html',
            'human_reviewed': False, 'source': {'item_id': 'geo-test'},
            'details': {'kaartPrecisie': {'type': 'point'}, 'bron': {'url': 'https://www.openbible.info/geo/'}},
            'references': [{'ref': 'genesis 1:1'}],
        }])
        request = RequestFactory().get('/', {'book': 'Genesis', 'chapter': 1, 'start_verse': 1, 'end_verse': 2})
        with patch('walkasjesus_app.views.bible_study_view._study_reference_metadata',
                   return_value={'dutch_to_hebrew': {}}):
            response = BibleStudyNaslagView.as_view()(request)
        body = json.loads(response.content)
        self.assertEqual(body['verses']['1'], ['urn:ogw:plaatsen:test'])
        self.assertEqual(body['verses']['2'], [])
        self.assertEqual(body['articles']['urn:ogw:plaatsen:test']['place_id'], 'geo-test')
        self.path.unlink()
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            response = BibleStudyNaslagView.as_view()(request)
        self.assertEqual(response.status_code, 503)
        self.assertTrue(json.loads(response.content)['error'])

    def test_replaced_dataset_is_reloaded_without_restarting(self):
        article = {
            'id': 'urn:ogw:personen:test', 'title': 'Test', 'category': 'personen',
            'text': 'Before', 'url': 'https://opengodsword.com/test.html',
            'human_reviewed': False, 'references': [{'ref': 'genesis 1:1'}],
        }
        self.write_articles([article])
        request = RequestFactory().get('/', {'book': 'Genesis', 'chapter': 1, 'start_verse': 1, 'end_verse': 1})
        with patch('walkasjesus_app.views.bible_study_view._study_reference_metadata',
                   return_value={'dutch_to_hebrew': {}}):
            before = json.loads(BibleStudyNaslagView.as_view()(request).content)
            replacement = self.path.with_suffix('.pending')
            with gzip.open(replacement, 'wt', encoding='utf-8') as handle:
                json.dump({'articles': [{**article, 'text': 'After', 'human_reviewed': True}]}, handle)
            replacement.replace(self.path)
            after = json.loads(BibleStudyNaslagView.as_view()(request).content)
        self.assertFalse(before['articles'][article['id']]['human_reviewed'])
        self.assertTrue(after['articles'][article['id']]['human_reviewed'])
        self.assertEqual(after['articles'][article['id']]['text'], 'After')


class BundledBibleStudyNaslagTest(SimpleTestCase):
    def test_real_articles_and_place_links(self):
        index, entries = _study_naslag_index()
        adam_ids = index[('Genesis', 1, 27)]
        self.assertIn('urn:ogw:personen:adam', adam_ids)
        place_ids = index[('KingsSecondBook', 5, 12)]
        abana = entries['urn:ogw:plaatsen:geo-abana-ea17b7']
        self.assertIn(abana['id'], place_ids)
        self.assertEqual(abana['place_id'], 'geo-abana-ea17b7')
        self.assertFalse(abana['human_reviewed'])
        unknown = entries['urn:ogw:plaatsen:geo-dibon-2-3d1c99']
        self.assertNotIn('place_id', unknown)
        self.assertIn('niet vastgesteld', unknown['text'])


class BibleNumberingAdminTest(TestCase):
    @patch('walkasjesus_app.views.admin.admin_bible_view.chapters_for_book', return_value=range(1, 2))
    @patch('walkasjesus_app.views.admin.admin_bible_view.Services')
    @patch('walkasjesus_app.views.admin.admin_bible_view.BibleTranslationMetaData')
    @patch('walkasjesus_app.views.admin.admin_bible_view.BibleTranslation')
    def test_numbering_profiles_and_limitations_are_visible_only_to_staff(self, translations, metadata, services, chapters):
        bibles = [
            SimpleNamespace(id='unknown', name='Unknown translation', abbreviation='UNK', language='en'),
            SimpleNamespace(id='hsv', name='Herziene Statenvertaling', abbreviation='HSV', language='nl'),
            LocalOpenVertalingBible('openvertaling'),
            LocalOpenVertalingBible('openvertaling-parafrase'),
        ]
        translations.return_value.all.return_value = bibles
        metadata.objects.filter.return_value.exists.return_value = True
        metadata.objects.get.return_value.is_enabled = True
        services.return_value.cache.cache_items_not_persisted = 0
        services.return_value.cache.cache_path = Path('/nonexistent-bible-cache-for-test')
        request = RequestFactory().get('/admin/bibles/')
        request.session = {}
        request.user = SimpleNamespace(is_active=True, is_staff=True)
        response = AdminBibleView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Verse numbering profile and limitations')
        self.assertContains(response, 'Verse numbering for this translation has not been verified.')
        self.assertContains(response, 'not independently verified', count=3)
        self.assertContains(response, 'OpenVertaling Paraphrase')
        request.user.is_staff = False
        self.assertEqual(AdminBibleView.as_view()(request).status_code, 302)

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'limited': 5})
    def test_chapter_coverage_reads_disk_and_excludes_expired_and_partial_passages(self):
        bible = ApiBible(api_key='test', bible_id='free')
        bible.name, bible.language, bible.abbreviation = 'Test Bible', 'en', 'TEST'
        limited = ApiBible(api_key='test', bible_id='limited')
        limited.name, limited.language, limited.abbreviation = 'Limited', 'en', 'LIMIT'
        book = BibleLibBibleBooks.Titus
        def payload(content):
            return json.dumps({'data': {'content': content}})

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cache.json'
            server_cache = SimpleCache(path)
            script_cache = SimpleCache(path)
            script_cache.set_value(bible.chapter_passage_url(book, 1, 3), payload('[1] One [2] Two [3] Three'))
            script_cache.set_value(bible.chapter_passage_url(book, 2, 2), payload('[1] One'), ttl_seconds=300)
            entries = json.loads(path.read_text())
            entries[bible.chapter_passage_url(book, 3, 2)] = {
                'value': payload('[1] One [2] Two'), 'expires_at': 1,
            }
            path.write_text(json.dumps(entries))
            request = RequestFactory().get('/admin/bibles/')
            request.user = SimpleNamespace(is_active=True, is_staff=True)
            request.session = {}
            with patch('walkasjesus_app.views.admin.admin_bible_view.Services') as services, \
                    patch('walkasjesus_app.views.admin.admin_bible_view.BibleTranslation') as translations, \
                    patch('walkasjesus_app.views.admin.admin_bible_view.BibleTranslationMetaData') as metadata, \
                    patch('walkasjesus_app.views.admin.admin_bible_view._CANONICAL_CHAPTER_COUNTS', {'Titus': 3}), \
                    patch('walkasjesus_app.views.admin.admin_bible_view.chapters_for_book', return_value=range(1, 4)), \
                    patch('walkasjesus_app.views.admin.admin_bible_view.max_display_verse', return_value=2):
                services.return_value.cache = server_cache
                translations.return_value.all.return_value = [bible, limited]
                metadata.objects.filter.return_value.exists.return_value = True
                metadata.objects.get.return_value.is_enabled = True
                response = AdminBibleView.as_view()(request)
                self.assertContains(response, '1 / 3 (33.3%)')
                self.assertIsNone(limited.percentage_cached)
                script_cache.set_value(bible.chapter_passage_url(book, 2, 2), payload('[1] One [2] Two'))
                response = AdminBibleView.as_view()(request)
                self.assertContains(response, '2 / 3 (66.7%)')

    def test_chapter_coverage_accepts_larger_passages_and_requires_all_source_chapters(self):
        bible = ApiBible(api_key='test', bible_id='free')
        entry = {'value': json.dumps({'data': {'content': '[1] One [2] Two [3] Three'}})}
        passages = {'TIT': [(1, entry)]}
        with patch('walkasjesus_app.views.admin.admin_bible_view.max_display_verse', return_value=2), \
                patch('walkasjesus_app.views.admin.admin_bible_view._study_verse_references',
                      side_effect=lambda bible, book, chapter, verse, system: ([(verse, 1)], (), '')):
            view = AdminBibleView()
            self.assertEqual(view.bible_count_in_cache(bible, passages, {'Titus': [1]}), 0)
            passages['TIT'].append((2, entry))
            self.assertEqual(view.bible_count_in_cache(bible, passages, {'Titus': [1]}), 1)

    def test_chapter_coverage_shows_error_for_unreadable_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cache.json'
            path.write_text('{')
            with patch('walkasjesus_app.views.admin.admin_bible_view.Services') as services, \
                    patch('walkasjesus_app.views.admin.admin_bible_view.BibleTranslation') as translations, \
                    patch('walkasjesus_app.views.admin.admin_bible_view.chapters_for_book', return_value=range(1, 2)):
                services.return_value.cache.cache_path = path
                services.return_value.cache.cache_items_not_persisted = 0
                translations.return_value.all.return_value = []
                request = RequestFactory().get('/admin/bibles/')
                request.user = SimpleNamespace(is_active=True, is_staff=True)
                request.session = {}
                with self.assertLogs('walkasjesus_app.views.admin.admin_bible_view', level='WARNING'):
                    response = AdminBibleView.as_view()(request)
                self.assertContains(response, 'The chapter cache could not be read.')


class PsalmVersificationTest(SimpleTestCase):
    def test_indexed_english_references_match_source_rows(self):
        from walkasjesus_app.lib.strongs_service import (
            _stepbible_book_code, _stepbible_file_for_book, _step_reference_to_display,
        )
        for book, chapter, verse in [('John', 3, 1), ('Psalms', 30, 1), ('Hosea', 2, 1)]:
            with self.subTest(book=book):
                code = _stepbible_book_code(book)
                expected_reference = f'{code}.{chapter}:{verse}'
                with _stepbible_file_for_book(book).open(encoding='utf-8') as file:
                    expected = [
                        line.rstrip('\n') for line in file
                        if line.startswith(f'{code}.{chapter}.{verse}')
                        and '#' in line
                        and _step_reference_to_display(line.partition('#')[0]) == expected_reference
                    ]
                self.assertTrue(expected)
                self.assertEqual(_stepbible_rows_for_verse(book, chapter, verse), expected)

    def test_hebrew_heading_and_body_have_distinct_original_rows(self):
        title = _stepbible_rows_for_verse('Psalms', 30, 1, 'hebrew')
        body = _stepbible_rows_for_verse('Psalms', 30, 2, 'hebrew')
        self.assertEqual(len(title), 5)
        self.assertTrue(all(row.startswith('Psa.30.0(30.1)#') for row in title))
        self.assertTrue(all(row.startswith('Psa.30.1(30.2)#') for row in body))
        self.assertEqual(body, _stepbible_rows_for_verse('Psalms', 30, 1))

    def test_mapping_comes_from_stepbible_and_includes_last_verse(self):
        self.assertEqual(psalm_english_reference(30, 1), (30, 0))
        self.assertEqual(psalm_english_reference(30, 2), (30, 1))
        self.assertEqual(psalm_english_reference(30, 13), (30, 12))
        self.assertEqual(psalm_hebrew_reference(30, 12), (30, 13))
        self.assertEqual(max(v for c, v in psalm_verse_mapping() if c == 30), 13)
        self.assertEqual(psalm_english_reference(1, 1), (1, 1))

    def test_kjv_heading_does_not_fetch_the_first_body_verse(self):
        bible = Mock(name='kjv')
        bible.name = 'King James Version'
        bible.abbreviation = 'KJV'
        bible.language = 'en'
        bible.verses.return_value = 'Body verse.'
        self.assertEqual(_study_verse_text(bible, 'Psalms', 30, 1, 'hebrew'), '')
        bible.verses.assert_not_called()
        _study_verse_text(bible, 'Psalms', 30, 2, 'hebrew')
        bible.verses.assert_called_once_with(BibleLibBibleBooks.Psalms, 30, 1, 30, 1)

    def test_native_hebrew_translations_are_not_shifted(self):
        bible = Mock()
        bible.name = 'Herziene Statenvertaling'
        bible.abbreviation = 'HSV'
        bible.language = 'nl'
        bible.verses.return_value = 'Body verse.'
        _study_verse_text(bible, 'Psalms', 30, 2, 'hebrew')
        bible.verses.assert_called_once_with(BibleLibBibleBooks.Psalms, 30, 2, 30, 2)

    def test_statenvertaling_embedded_numbers_split_heading_and_body(self):
        bible = LocalStatenvertalingBible('svv-statenvertaling')
        self.assertEqual(bible.psalm_study_verse(30, 1), 'Een psalm, een lied der inwijding van Davids huis.')
        self.assertTrue(bible.psalm_study_verse(30, 2).startswith('Ik zal U verhogen'))
        self.assertTrue(bible.psalm_study_verse(30, 3).startswith('Heere, mijn God!'))
        for verse in range(1, 14):
            text = bible.psalm_study_verse(30, verse)
            self.assertTrue(text)
            self.assertNotIn('[030:', text)


class HebrewVersificationTest(SimpleTestCase):
    def test_hebrew_rows_and_cross_chapter_mappings_come_from_stepbible(self):
        rows = _stepbible_rows_for_verse('Hosea', 2, 3, 'hebrew')
        self.assertTrue(rows)
        self.assertTrue(all(row.startswith('Hos.2.1(2.3)#') for row in rows))
        self.assertEqual(hebrew_english_references('Hosea', 2, 3), ((2, 1),))
        self.assertEqual(english_hebrew_references('Hosea', 2, 1), ((2, 3),))
        self.assertEqual(hebrew_english_references('Joel', 3, 1), ((2, 28),))
        self.assertEqual(hebrew_english_references('ChroniclesFirstBook', 5, 27), ((6, 1),))
        self.assertEqual(hebrew_reference_metadata()['chapters']['Joel'], 4)
        self.assertEqual(hebrew_reference_metadata()['chapters']['Malachi'], 3)
        self.assertEqual(_study_reference_metadata()['dutch_to_hebrew']['Hosea']['1:12'], [(2, 3)])
        self.assertEqual(_study_reference_metadata()['dutch_to_hebrew']['Joel']['2:28'], [(3, 1)])

    def test_hosea_translations_use_their_own_numbers(self):
        sv = LocalStatenvertalingBible('svv-statenvertaling')
        hsv = Mock(name='HSV')
        hsv.name = 'Herziene Statenvertaling'
        hsv.abbreviation = 'HSV'
        hsv.language = 'nl'
        kjv = Mock(name='KJV')
        kjv.name = 'King James Version'
        kjv.abbreviation = 'KJV'
        kjv.language = 'en'
        naardense = Mock(name='Naardense')
        naardense.name = 'Naardense Bijbel 2024'
        naardense.language = 'nl'
        self.assertEqual(_study_verse_references(sv, 'Hosea', 2, 3, 'hebrew')[:2], (((2, 1),), ((1, 12),)))
        self.assertEqual(_study_verse_references(hsv, 'Hosea', 2, 3, 'hebrew')[:2], (((1, 12),), ((1, 12),)))
        self.assertEqual(_study_verse_references(kjv, 'Hosea', 2, 3, 'hebrew')[:2], (((2, 1),), ((2, 1),)))
        self.assertEqual(_study_verse_references(naardense, 'Hosea', 2, 3, 'hebrew')[:2], (((2, 3),), ((2, 3),)))
        self.assertTrue(_study_verse_text(sv, 'Hosea', 2, 3, 'hebrew').startswith('Zegt tot uw broederen'))

    def test_unverified_and_partial_verse_boundaries_are_not_silent(self):
        unknown = Mock()
        unknown.name = 'Unknown translation'
        unknown.abbreviation = 'UNKNOWN'
        unknown.language = 'nl'
        sources, labels, warning = _study_verse_references(unknown, 'Hosea', 2, 3, 'hebrew')
        self.assertEqual((sources, labels), ((), ()))
        self.assertIn('not verified', warning)
        sources, labels, warning = _study_verse_references(unknown, 'Genesis', 1, 1, 'hebrew')
        self.assertEqual((sources, labels), (((1, 1),), ((1, 1),)))
        self.assertIn('not been verified', warning)
        kjv = Mock()
        kjv.name = 'King James Version'
        kjv.abbreviation = 'KJV'
        kjv.language = 'en'
        sources, _, warning = _study_verse_references(kjv, 'Numbers', 25, 19, 'hebrew')
        self.assertEqual(sources, ((26, 1),))
        self.assertIn('boundaries differ', warning)

    def test_naardense_joel_uses_provider_hebrew_chapters_not_kjv_chapters(self):
        bible = Mock()
        bible.name = 'Naardense Bijbel 2024'
        bible.language = 'nl'
        bible.abbreviation = 'NAB2024'
        bible.verses.return_value = 'Provider source text.'
        for chapter, verse in ((2, 27), (3, 1), (3, 5), (4, 1), (4, 21)):
            with self.subTest(chapter=chapter, verse=verse):
                self.assertEqual(
                    _study_verse_references(bible, 'Joel', chapter, verse, 'hebrew'),
                    (((chapter, verse),), ((chapter, verse),), ''),
                )
                _study_verse_text(bible, 'Joel', chapter, verse, 'hebrew')
                bible.verses.assert_called_with(BibleLibBibleBooks.Joel, chapter, verse, chapter, verse)

    @patch('walkasjesus_app.lib.strongs_service._align_english_words')
    def test_partial_verse_alignment_does_not_guess_word_links(self, align):
        cache.clear()
        payload = english_alignment_payload(
            'Numbers', 25, 19, 'These are the words', tagged_source='kjv',
            reference_system='hebrew',
        )
        self.assertEqual(payload['aligned_count'], 0)
        self.assertEqual(payload['tokens'], [])
        align.assert_not_called()


class ChapterIndexCoverageTest(SimpleTestCase):
    def test_primary_index_covers_all_chapters(self):
        primary = _load_chapter_index()[_primary_chapter_index_bible_id()]
        for book, count in _CANONICAL_CHAPTER_COUNTS.items():
            with self.subTest(book=book):
                self.assertEqual(set(primary[book]), {str(chapter) for chapter in range(1, count + 1)})
                self.assertTrue(all(1 <= maximum <= 176 for maximum in primary[book].values()))
        self.assertEqual(primary['Psalms']['77'], 20)
        self.assertEqual(primary['Psalms']['119'], 176)
        self.assertEqual(primary['John']['10'], 42)

    def test_local_rebuild_preserves_other_translations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'index.json'
            path.write_text(json.dumps({'other': {'Titus': {'1': 16}}}), encoding='utf-8')
            with override_settings(
                BIBLE_STUDY_CHAPTER_INDEX_PATH=str(path),
                BIBLE_STUDY_CHAPTER_INDEX_PRIMARY_BIBLE_ID='de4e12af7f28f599-01',
            ):
                call_command('build_bible_study_chapter_index', local_kjv=True)
            index = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(index['other'], {'Titus': {'1': 16}})
            self.assertEqual(sum(len(chapters) for chapters in index['de4e12af7f28f599-01'].values()), 1189)

    def test_local_rebuild_rejects_missing_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            with override_settings(BASE_DIR=directory, BIBLE_STUDY_CHAPTER_INDEX_PRIMARY_BIBLE_ID='de4e12af7f28f599-01'):
                with self.assertRaisesRegex(CommandError, 'Missing tagged KJV data'):
                    call_command('build_bible_study_chapter_index', local_kjv=True)


@override_settings(DISABLED_BIBLE_TRANSLATIONS=[], DISABLE_CACHE_FOR_DEBUG=True)
class BibleStudyPassagesTest(TestCase):
    def setUp(self):
        cache.clear()
        self.bible = ApiBible(api_key='test', bible_id='bgt')
        self.bible.name = 'BGT'
        self.bible.language = 'nl'
        sections = patch(
            'walkasjesus_app.views.bible_study_view.requests.get', return_value=Mock(status_code=404))
        self.section_network = sections.start()
        self.addCleanup(sections.stop)
        cross_references = patch(
            'walkasjesus_app.views.bible_study_view._study_api_cross_references', return_value={})
        self.cross_reference_metadata = cross_references.start()
        self.addCleanup(cross_references.stop)

    @override_settings(
        BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5},
        BIBLE_STUDY_DEFAULT_BIBLE_IDS_BY_LANGUAGE={'nl': ['openvertaling']},
    )
    @patch('walkasjesus_app.views.bible_study_view._study_section_headings', return_value=([], ''))
    @patch('walkasjesus_app.views.bible_study_view._fetch_chapter_verse_texts')
    @patch('walkasjesus_app.views.bible_study_view._fetch_licensed_passage')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_default_genesis_chapter_respects_limits_and_explicit_passages(
            self, translations, licensed, chapter_texts, _sections):
        open_bible = LocalOpenVertalingBible('openvertaling')
        bibles = {'openvertaling': open_bible, 'bgt': self.bible}
        translations.return_value.all_in_supported_languages.return_value = list(bibles.values())
        translations.return_value.get.side_effect = bibles.get
        texts = {verse: 'Verse text.' for verse in range(1, 32)}
        licensed.return_value = (texts, {}, {})
        chapter_texts.return_value = texts
        url = reverse('commandments:bible_study')

        for parameters, expected in (
            ({}, ('Genesis', 1, 1, 31)),
            ({'bible_id': 'openvertaling'}, ('Genesis', 1, 1, 31)),
            ({'bible_id': 'bgt'}, ('Genesis', 1, 1, 5)),
            ({'bible_id': 'openvertaling', 'book': 'Titus', 'chapter': 1,
              'start_verse': 4, 'end_verse': 6}, ('Titus', 1, 4, 6)),
        ):
            with self.subTest(parameters=parameters):
                response = self.client.get(url, parameters)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(tuple(response.context[key] for key in (
                    'selected_book', 'selected_chapter', 'selected_start_verse', 'selected_end_verse',
                )), expected)

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5})
    @patch('walkasjesus_app.views.bible_study_view._study_section_headings', return_value=([], ''))
    @patch('walkasjesus_app.views.bible_study_view._fetch_licensed_passage')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_license_notice_only_for_requested_ranges_over_limit(self, translations, licensed, _sections):
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        translations.return_value.get.return_value = self.bible
        licensed.return_value = ({verse: 'Verse text.' for verse in range(1, 6)}, {}, {})
        url = reverse('commandments:bible_study')
        for end_verse, exceeded in ((1, False), (5, False), (6, True)):
            with self.subTest(end_verse=end_verse):
                response = self.client.get(url, {
                    'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1,
                    'start_verse': 1, 'end_verse': end_verse,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['license_limit_exceeded'], exceeded)
                self.assertEqual(response.context['selected_end_verse'], min(end_verse, 5))
                notice = response.content.decode().split('id="bs-license-limit-note"', 1)[1].split('</div>', 1)[0]
                self.assertEqual('style="display:none;"' not in notice, exceeded)
        default = self.client.get(url, {'bible_id': 'bgt'})
        self.assertFalse(default.context['license_limit_exceeded'])

    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_cross_references_are_in_page_and_ajax_and_failures_preserve_text(self, translations):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        references = {'1': [{'label': 'Job 38:4', 'reference': 'Job.38:4', 'reference_system': 'hebrew'}]}
        self.cross_reference_metadata.return_value = references
        parameters = {'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1,
                      'start_verse': 1, 'end_verse': 1, 'combine_verses': '0'}
        with patch.object(self.bible, 'verses', return_value='Verse text.'):
            response = self.client.get(reverse('commandments:bible_study'), parameters)
            self.assertEqual(json.loads(response.context['selected_bibles'][0]['cross_references_json']), references)
            response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
            self.assertEqual(response.json()['cross_references'], references)
            self.cross_reference_metadata.side_effect = requests.Timeout('Metadata timeout')
            with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
                response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
            self.assertEqual(response.json()['verses'], {'1': 'Verse text.'})
            self.assertEqual(response.json()['cross_references'], {})
            self.assertTrue(response.json()['cross_reference_warning'])

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    @override_settings(DISABLE_CACHE_FOR_DEBUG=False)
    def test_api_errors_are_not_cached_as_verse_text(self, translations, _quota):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        parameters = {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1,
            'start_verse': 1, 'end_verse': 1, 'reference_system': 'hebrew',
        }
        for endpoint in ('commandments:bible_study', 'commandments:bible_study_verses'):
            with self.subTest(endpoint=endpoint):
                cache.clear()
                with patch('walkasjesus_app.views.bible_study_view._fetch_licensed_passage',
                           return_value=({}, {}, {})), \
                        patch('walkasjesus_app.views.bible_study_view._fetch_chapter_verse_texts',
                              return_value={}), \
                        patch.object(self.bible, 'verses', side_effect=['Not found', 'Verse text.']):
                    if endpoint == 'commandments:bible_study':
                        first = self.client.get(reverse(endpoint), parameters)
                        second = self.client.get(reverse(endpoint), parameters)
                        first_text = first.context['selected_bibles'][0]['verse_texts']['1']
                        second_text = second.context['selected_bibles'][0]['verse_texts']['1']
                    else:
                        first = self.client.post(reverse(endpoint), parameters)
                        second = self.client.post(reverse(endpoint), parameters)
                        first_text = first.json()['verses']['1']
                        second_text = second.json()['verses']['1']
                self.assertEqual(first_text, '')
                self.assertEqual(second_text, 'Verse text.')

    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_psalm_77_and_other_multi_digit_chapters_have_metadata(self, translations):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        for book, chapter, maximum in [('Psalms', 77, 20), ('Psalms', 119, 176), ('John', 10, 42)]:
            with self.subTest(book=book, chapter=chapter):
                response = self.client.get(reverse('commandments:bible_study_chapter_meta'), {
                    'book': book, 'chapter': chapter, 'bible_id': self.bible.id,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['max_verse'], maximum)

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5}, DISABLE_CACHE_FOR_DEBUG=False)
    def test_titus_bgt_combined_verses_are_not_empty(self, translations, _quota):
        translations.return_value.get.return_value = self.bible
        self.bible.client.get = Mock(return_value=json.dumps({
            'data': {'content': '[1-4] Combined passage. [5] Next verse.', 'copyright': 'test'},
        }))
        response = self.client.post(reverse('commandments:bible_study_verses'), {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 5,
            'reference_system': 'hebrew',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses'], {
            '1': 'Combined passage.', '2': 'Combined passage.', '3': 'Combined passage.',
            '4': 'Combined passage.', '5': 'Next verse.',
        })
        self.assertEqual(response.json()['verse_references'], {
            '1': '1:1-4', '2': '1:1-4', '3': '1:1-4', '4': '1:1-4', '5': '1:5',
        })
        self.bible.client.get.assert_called_once()

        self.bible.client.get.reset_mock()
        response = self.client.post(reverse('commandments:bible_study_verses'), {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 5,
            'reference_system': 'hebrew',
        })
        self.assertEqual(response.json()['verse_references']['3'], '1:1-4')
        self.assertEqual(set(response.json()['verse_sources'].values()), {'cache'})
        self.bible.client.get.assert_not_called()
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        response = self.client.get(reverse('commandments:bible_study'), {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 5,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_bibles'][0]['verse_references']['4'], '1:1-4')
        self.bible.client.get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5})
    def test_bgt_range_starting_inside_merged_verses_keeps_complete_group(self, translations, _quota):
        translations.return_value.get.return_value = self.bible
        self.bible.client.get = Mock(return_value=json.dumps({
            'data': {'content': '[1–4] Combined passage. [5] Next verse.', 'copyright': 'test'},
        }))
        response = self.client.post(reverse('commandments:bible_study_verses'), {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 2, 'end_verse': 5,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses']['2'], 'Combined passage.')
        self.assertEqual(response.json()['verse_references']['2'], '1:1-4')
        self.assertNotIn('1', response.json()['verses'])
        self.assertIn('TIT.1.2-TIT.1.5?', self.bible.client.get.call_args.args[0])

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_unverified_numbering_uses_translation_fallback(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        with patch.object(self.bible, 'verses', return_value='Verse text.') as verses:
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'bgt', 'book': 'Exodus', 'chapter': 18,
                'start_verse': 11, 'end_verse': 15, 'reference_system': 'hebrew',
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['verse_warnings'], {})
            self.assertEqual(response.json()['verses']['11'], 'Verse text.')
            verses.reset_mock()
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'bgt', 'book': 'Hosea', 'chapter': 2,
                'start_verse': 3, 'end_verse': 3, 'reference_system': 'hebrew',
            })
        self.assertEqual(response.json()['verses'], {'3': ''})
        self.assertEqual(response.json()['verse_fallbacks'], {
            '3': {'text': 'Verse text.', 'reference': '2:3'},
        })
        self.assertEqual(response.json()['verse_warnings'], {})
        verses.assert_called_once_with(BibleLibBibleBooks.Hosea, 2, 3, 2, 3, include_titles=False)

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5}, DISABLE_CACHE_FOR_DEBUG=False)
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_psalm_fallback_preserves_merged_licensed_reference_and_cache(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        self.bible.client.get = Mock(return_value=json.dumps({
            'data': {'content': '[8-9] Source passage.', 'copyright': 'test'},
        }))
        parameters = {'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 51,
                      'start_verse': 9, 'end_verse': 9}
        response = self.client.post(reverse('commandments:bible_study_verses'),
                                    {**parameters, 'reference_system': 'hebrew'})
        payload = response.json()
        self.assertEqual(payload['verses'], {'9': ''})
        self.assertEqual(payload['verse_references'], {'9': '—'})
        self.assertEqual(payload['verse_fallbacks'], {'9': {'text': 'Source passage.', 'reference': '51:8-9'}})
        self.assertEqual(payload['cross_references'], {})
        self.assertIn('PSA.51.9-PSA.51.9?', self.bible.client.get.call_args.args[0])
        self.bible.client.get.reset_mock()
        page = self.client.get(reverse('commandments:bible_study'), parameters)
        self.assertEqual(json.loads(page.context['selected_bibles'][0]['verse_fallbacks_json']),
                         payload['verse_fallbacks'])
        self.assertContains(page, 'data-numbering-unverified="1"')
        self.assertContains(page, 'data-copy-text="Source passage."')
        self.assertContains(page, 'Source passage.')
        self.assertContains(page, 'class="bs-numbering-note"')
        self.bible.client.get.assert_not_called()

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5, 'nbv21': 5})
    @patch('walkasjesus_app.views.bible_study_view._study_section_headings', return_value=([], ''))
    @patch('walkasjesus_app.views.bible_study_view._study_translation_fallbacks')
    @patch('walkasjesus_app.views.bible_study_view._fetch_licensed_passage')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_fallback_note_is_in_last_card_for_each_translation(self, translations, licensed, fallbacks, _sections):
        nbv = ApiBible(api_key='test', bible_id='nbv21')
        nbv.name = 'NBV21'
        nbv.language = 'nl'
        nbv.copyright = 'Copyright NBV21'
        self.bible.copyright = ''
        bibles = {'bgt': self.bible, 'nbv21': nbv}
        translations.return_value.all_in_supported_languages.return_value = list(bibles.values())
        translations.return_value.get.side_effect = bibles.get
        licensed.return_value = ({8: 'Verse 8.', 9: 'Verse 9.'}, {'8': '51:8', '9': '51:9'}, {})
        fallbacks.return_value = ({'8': {'text': 'Fallback verse.', 'reference': '51:8'}}, '')
        page = self.client.get(reverse('commandments:bible_study'), {
            'bible_id': ['bgt', 'nbv21'], 'book': 'Psalms', 'chapter': 51,
            'start_verse': 8, 'end_verse': 9, 'combine_verses': '0',
        })
        self.assertEqual(page.status_code, 200)
        results = page.content.decode().split('<div id="bs-results-region">', 1)[1].split(
            '<div class="bible-study-sources-card">', 1)[0]
        cards = re.findall(
            r'<div class="bible-study-translation-card" data-verse="(\d+)" data-bible-id="([^"]+)">'
            r'.*?<div class="bs-translation-footer">(.*?)</div>', results, re.DOTALL)
        self.assertEqual(len(cards), 4)
        footers = {(verse, bible): footer for verse, bible, footer in cards}
        for bible in bibles:
            self.assertNotIn('bs-numbering-note', footers['8', bible])
            self.assertIn('bs-numbering-note', footers['9', bible])
            self.assertNotIn('bible-study-copyright', footers['8', bible])
        self.assertNotIn('bible-study-copyright', footers['9', 'bgt'])
        self.assertIn('Copyright NBV21', footers['9', 'nbv21'])
        self.assertEqual(results.count('data-numbering-unverified="1"'), 2)

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5})
    @patch('walkasjesus_app.views.bible_study_view._study_section_headings', return_value=([], ''))
    @patch('walkasjesus_app.views.bible_study_view._fetch_licensed_passage')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_reference_information_is_only_rendered_in_dutch(self, translations, licensed, _sections):
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        translations.return_value.get.return_value = self.bible
        licensed.return_value = ({1: 'Verse text.'}, {}, {})
        for language in ('en', 'nl'):
            with self.subTest(language=language), translation.override(language):
                page = self.client.get(reverse('commandments:bible_study'), {
                    'bible_id': 'bgt', 'book': 'Genesis', 'chapter': 1,
                    'start_verse': 1, 'end_verse': 1, 'combine_verses': '0',
                }, HTTP_ACCEPT_LANGUAGE=language)
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.wsgi_request.LANGUAGE_CODE[:2], language)
                self.assertEqual(len(page.context['verse_data']), 1)
                results = page.content.decode().split('<div id="bs-results-region">', 1)[1].split(
                    '<div class="bible-study-sources-card">', 1)[0]
                self.assertEqual('bs-naslag-toggle' in results, language == 'nl')
                self.assertEqual('bs-naslag-panel' in results, language == 'nl')

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5})
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_fallback_error_is_visible_and_not_returned_as_a_hebrew_match(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        self.bible.client.get = Mock(side_effect=RuntimeError('API unavailable'))
        parameters = {'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 51,
                      'start_verse': 9, 'end_verse': 9, 'reference_system': 'hebrew'}
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
            page = self.client.get(reverse('commandments:bible_study'), parameters)
        self.assertEqual(response.json()['verses'], {'9': ''})
        self.assertEqual(response.json()['verse_fallbacks'], {})
        self.assertTrue(response.json()['fallback_error'])
        self.assertContains(page, 'class="bs-fallback-error d-block text-danger"')

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_unmapped_search_result_can_load_translation_numbering(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        with patch.object(self.bible, 'verses', return_value='Source verse.') as verses:
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'bgt', 'book': 'Hosea', 'chapter': 2,
                'start_verse': 3, 'end_verse': 3, 'reference_system': 'translation',
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses'], {'3': 'Source verse.'})
        self.assertEqual(response.json()['verse_references'], {'3': '2:3'})
        verses.assert_called_once_with(BibleLibBibleBooks.Hosea, 2, 3, 2, 3, include_titles=False)

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_hebrew_psalm_comparison_exposes_kjv_source_numbers(self, translations, quota):
        self.bible.name = 'King James Version'
        self.bible.language = 'en'
        translations.return_value.get.return_value = self.bible
        with patch.object(self.bible, 'verses', return_value='Body verse.') as verses:
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 30,
                'start_verse': 1, 'end_verse': 2, 'reference_system': 'hebrew',
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses'], {'1': '', '2': 'Body verse.'})
        self.assertEqual(response.json()['verse_references'], {'1': '—', '2': '30:1'})
        verses.assert_called_once_with(BibleLibBibleBooks.Psalms, 30, 1, 30, 1, include_titles=False)
        quota.assert_called_once()

    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_hebrew_psalm_chapter_meta_is_independent_of_translation(self, translations):
        translations.return_value.get.return_value = self.bible
        response = self.client.get(reverse('commandments:bible_study_chapter_meta'), {
            'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 30, 'reference_system': 'hebrew',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['max_verse'], 13)

    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_hebrew_joel_chapter_meta_uses_hebrew_not_translation_numbering(self, translations):
        translations.return_value.get.return_value = self.bible
        response = self.client.get(reverse('commandments:bible_study_chapter_meta'), {
            'bible_id': 'bgt', 'book': 'Joel', 'chapter': 3, 'reference_system': 'hebrew',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['max_verse'], 5)

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_hosea_hebrew_comparison_fetches_hsv_source_reference(self, translations, _quota):
        self.bible.name = 'Herziene Statenvertaling'
        self.bible.abbreviation = 'HSV'
        translations.return_value.get.return_value = self.bible
        with patch.object(self.bible, 'verses', return_value='Zeg tegen uw broeders.') as verses:
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'bgt', 'book': 'Hosea', 'chapter': 2,
                'start_verse': 3, 'end_verse': 3, 'reference_system': 'hebrew',
            })
        self.assertEqual(response.json()['verses'], {'3': 'Zeg tegen uw broeders.'})
        self.assertEqual(response.json()['verse_references'], {'3': '1:12'})
        verses.assert_called_once_with(BibleLibBibleBooks.Hosea, 1, 12, 1, 12, include_titles=False)

    @patch('walkasjesus_app.views.bible_study_view.localized_original_text_payload')
    def test_original_endpoint_passes_hebrew_numbering(self, original):
        original.return_value = {'sentence': 'Title'}
        response = self.client.post(reverse('commandments:bible_study_original_text'), {
            'book': 'Psalms', 'chapter': 30, 'start_verse': 1,
            'end_verse': 1, 'reference_system': 'hebrew',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(original.call_args.kwargs['reference_system'], 'hebrew')

    @patch('walkasjesus_app.views.bible_study_view.localized_original_text_payload')
    @patch('walkasjesus_app.views.bible_study_view.original_text_preview_payload')
    def test_original_endpoint_returns_preview_without_waiting_for_details(self, preview, original):
        preview.return_value = {'language_code': 'hbo', 'words': [{'text': 'word'}]}
        response = self.client.post(reverse('commandments:bible_study_original_text'), {
            'book': 'Psalms', 'chapter': 30, 'start_verse': 1, 'end_verse': 2,
            'reference_system': 'hebrew', 'preview': '1',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'verses': {'1': preview.return_value, '2': preview.return_value}})
        self.assertEqual(preview.call_count, 2)
        preview.assert_any_call('Psalms', 30, 1, reference_system='hebrew')
        original.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.localized_original_text_payload')
    def test_original_endpoint_compacts_repeated_references_without_losing_groups(self, original):
        refs = [f'Gen.1:{i}' for i in range(1, 13)]
        groups = [refs[:2], refs[2:5], refs[5:9], refs[9:]]
        original.return_value = {
            'words': [{'references': refs, 'reference_groups': groups}, {'references': refs}],
            'selected_word': {'references': refs},
        }
        data = {'book': 'Genesis', 'chapter': 1, 'start_verse': 1, 'end_verse': 1}
        url = reverse('commandments:bible_study_original_text')
        legacy = self.client.post(url, data).json()
        compact = self.client.post(url, {**data, 'compact_references': '1'}).json()
        self.assertNotIn('reference_lists', legacy)
        self.assertEqual(compact['reference_lists'], [refs])
        word = compact['verses']['1']['words'][0]
        self.assertEqual(word['references'], {'$refs': 0})
        self.assertEqual(word['reference_groups'], {'$refs': 0, 'groups': [2, 3, 4, 3]})
        self.assertEqual(compact['verses']['1']['selected_word']['references'], {'$refs': 0})
        self.assertEqual(legacy['verses']['1'], original.return_value)

    @patch('walkasjesus_app.views.bible_study_view.localized_original_text_payload')
    def test_original_endpoint_supplies_dutch_numbering_metadata_on_request(self, original):
        original.return_value = {'words': []}
        url = reverse('commandments:bible_study_original_text')
        data = {'book': 'Genesis', 'chapter': 1, 'start_verse': 1, 'end_verse': 1}
        self.assertNotIn('dutch_to_hebrew', self.client.post(url, data).json())
        payload = self.client.post(url, {
            **data, 'compact_references': '1', 'include_reference_metadata': '1',
        }).json()
        self.assertEqual(payload['dutch_to_hebrew']['Hosea']['1:12'], [[2, 3]])
        self.assertEqual(payload['dutch_to_hebrew']['Joel']['2:28'], [[3, 1]])
        self.assertNotIn('Psalms', payload['dutch_to_hebrew'])

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_english_detail_link_is_converted_before_rendering(self, translations, _quota):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        with patch.object(self.bible, 'verses', return_value='Verse text.'):
            response = self.client.get(reverse('commandments:bible_study'), {
                'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 30,
                'start_verse': 1, 'end_verse': 5, 'reference_system': 'english',
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_start_verse'], 2)
        self.assertEqual(response.context['selected_end_verse'], 6)
        self.assertNotContains(response, '<small class="bs-source-reference d-block text-muted">Psalms')

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_only_differing_source_reference_is_shown_on_page(self, translations, _quota):
        self.bible.name = 'King James Version'
        self.bible.language = 'en'
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        with patch.object(self.bible, 'verses', return_value='Verse text.'):
            response = self.client.get(reverse('commandments:bible_study'), {
                'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 30,
                'start_verse': 2, 'end_verse': 2,
            })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="bs-source-reference d-block text-muted">Psalms 30:1</small>')

    @patch('walkasjesus_app.views.bible_study_view.english_alignment_payload')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_word_links_use_the_same_hebrew_reference_system(self, translations, alignment):
        self.bible.language = 'en'
        self.bible.name = 'King James Version'
        translations.return_value.get.return_value = self.bible
        alignment.return_value = {'tokens': [], 'aligned_count': 0}
        response = self.client.post(reverse('commandments:bible_study_word_alignment'), {
            'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 30,
            'verses': json.dumps({'2': 'Body verse.'}), 'reference_system': 'hebrew',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(alignment.call_args.kwargs['reference_system'], 'hebrew')

    @patch('walkasjesus_app.views.bible_study_view.english_alignment_payload')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_unverified_fallback_cannot_be_word_aligned(self, translations, alignment):
        self.bible.language = 'en'
        translations.return_value.get.return_value = self.bible
        response = self.client.post(reverse('commandments:bible_study_word_alignment'), {
            'bible_id': 'bgt', 'book': 'Psalms', 'chapter': 51,
            'verses': json.dumps({'9': 'Text in translation numbering.'}),
            'reference_system': 'hebrew',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses']['9']['aligned_count'], 0)
        self.assertTrue(response.json()['verses']['9']['warning'])
        alignment.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'bgt': 5}, DISABLE_CACHE_FOR_DEBUG=False)
    def test_combined_sections_are_scoped_cached_and_in_initial_page_payload(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        self.bible.client.get = Mock(return_value=json.dumps({
            'data': {'content': '[1-4] Combined passage. [5] Next verse.', 'copyright': 'test'},
        }))
        self.section_network.return_value = Mock(status_code=200, json=Mock(return_value={'data': [
            {'id': 'TIT.S1', 'title': 'First <heading>', 'firstVerseId': 'TIT.1.1', 'lastVerseId': 'TIT.1.4'},
            {'id': 'TIT.S2', 'title': 'Next heading', 'firstVerseId': 'TIT.1.5', 'lastVerseId': 'TIT.2.3'},
            {'id': 'TIT.S3', 'title': 'Unrelated heading', 'firstVerseId': 'TIT.1.6', 'lastVerseId': 'TIT.1.9'},
        ]}))
        parameters = {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 2, 'end_verse': 5,
            'reference_system': 'hebrew', 'combine_verses': '1',
        }
        response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
        self.assertEqual(response.status_code, 200)
        expected = [
            {'id': 'TIT.S1', 'title': 'First <heading>', 'verse': 2},
            {'id': 'TIT.S2', 'title': 'Next heading', 'verse': 5},
        ]
        self.assertEqual(response.json()['sections'], expected)
        self.assertEqual(response.json()['verses']['2'], 'Combined passage.')
        self.assertEqual(quota.call_count, 2)
        self.assertIn('include-titles=false', self.bible.client.get.call_args.args[0])
        self.section_network.assert_called_once()
        response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
        self.assertEqual(response.json()['sections'], expected)
        self.section_network.assert_called_once()
        self.assertEqual(quota.call_count, 2)
        response = self.client.get(reverse('commandments:bible_study'), parameters)
        self.assertEqual(response.context['selected_bibles'][0]['sections'], expected)
        self.assertContains(response, 'First \\u003Cheading\\u003E')
        self.assertNotContains(response, 'First <heading>')
        self.section_network.assert_called_once()
        response = self.client.post(
            reverse('commandments:bible_study_verses'), {**parameters, 'combine_verses': '0'})
        self.assertEqual(response.json()['sections'], [])
        self.section_network.assert_called_once()
        headings, warning = _study_section_headings(
            self.bible, 'Titus', 2, [1, 2], 'english', RequestFactory().get('/'), 'verses_api')
        self.assertEqual(headings, [{'id': 'TIT.S2', 'title': 'Next heading', 'verse': 1}])
        self.assertEqual(warning, '')
        self.section_network.assert_called_once()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @override_settings(DISABLE_CACHE_FOR_DEBUG=False)
    def test_sections_use_source_references_for_hebrew_cross_chapter_mapping(self, quota):
        self.bible.name = 'King James Version'
        self.section_network.return_value = Mock(status_code=200, json=Mock(return_value={'data': [
            {'id': 'JOL.S1', 'title': 'Heading', 'firstVerseId': 'JOL.2.28', 'lastVerseId': 'JOL.3.21'},
        ]}))
        headings, warning = _study_section_headings(
            self.bible, 'Joel', 3, [1, 2, 3], 'hebrew', RequestFactory().get('/'),
            'verses_api',
        )
        self.assertEqual(headings, [{'id': 'JOL.S1', 'title': 'Heading', 'verse': 1}])
        self.assertEqual(warning, '')
        self.assertIn('/books/JOL/sections', self.section_network.call_args.args[0])
        quota.assert_called_once()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_heading_checkbox_is_unchecked_when_disabled_and_gates_page_and_ajax(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        translations.return_value.all_in_supported_languages.return_value = [self.bible]
        parameters = {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 1,
            'combine_verses': '1', 'show_sections': '0',
        }
        with patch.object(self.bible, 'verses', return_value='Verse text.'), \
                patch('walkasjesus_app.views.bible_study_view._study_section_headings') as sections:
            response = self.client.get(reverse('commandments:bible_study'), parameters)
            self.assertFalse(response.context['show_sections'])
            self.assertEqual(response.context['selected_bibles'][0]['sections'], [])
            self.assertContains(response, 'id="bs-show-sections" name="show_sections" value="1">')
            response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
            self.assertEqual(response.json()['sections'], [])
            self.assertEqual(response.json()['section_warning'], '')
            response = self.client.get(
                reverse('commandments:bible_study'), {**parameters, 'combine_verses': '0', 'show_sections': '1'})
            self.assertTrue(response.context['show_sections'])
            self.assertFalse(response.context['combine_verses'])
            self.assertContains(response, 'id="bs-show-sections" name="show_sections" value="1" disabled>')
            response = self.client.post(
                reverse('commandments:bible_study_verses'), {**parameters, 'combine_verses': '0', 'show_sections': '1'})
            self.assertEqual(response.json()['sections'], [])
            sections.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @override_settings(DISABLE_CACHE_FOR_DEBUG=False)
    def test_sections_absence_is_cached_and_local_translations_do_not_fetch(self, quota):
        arguments = (self.bible, 'Titus', 1, [1, 2], 'english', RequestFactory().get('/'), 'verses_api')
        for _ in range(2):
            self.assertEqual(_study_section_headings(*arguments), ([], ''))
        self.section_network.assert_called_once()
        quota.assert_called_once()
        self.assertEqual(_study_section_headings(
            LocalStatenvertalingBible('svv-statenvertaling'), *arguments[1:]), ([], ''))
        self.section_network.assert_called_once()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    @override_settings(DISABLE_CACHE_FOR_DEBUG=False)
    def test_section_failures_preserve_verses_and_can_be_retried(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        parameters = {
            'bible_id': 'bgt', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 1,
            'combine_verses': '1',
        }
        with patch.object(self.bible, 'verses', return_value='Verse text.'), \
                self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            self.section_network.side_effect = requests.Timeout('Metadata timeout')
            response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses'], {'1': 'Verse text.'})
        self.assertTrue(response.json()['section_warning'])
        self.section_network.side_effect = None
        response = self.client.post(reverse('commandments:bible_study_verses'), parameters)
        self.assertEqual(response.json()['section_warning'], '')
        self.assertEqual(self.section_network.call_count, 2)

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    def test_invalid_section_references_are_explicitly_reported(self, quota):
        self.section_network.return_value = Mock(status_code=200, json=Mock(return_value={'data': [
            {'id': 'TIT.S1', 'title': 'Heading', 'firstVerseId': 'INVALID', 'lastVerseId': 'TIT.1.5'},
        ]}))
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            headings, warning = _study_section_headings(
                self.bible, 'Titus', 1, [1], 'english', RequestFactory().get('/'), 'verses_api')
        self.assertEqual(headings, [])
        self.assertTrue(warning)


@override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'nbv21': 5})
class BibleStudyChapterDisplayTest(TestCase):
    """Whole-chapter display for unrestricted translations and license limit enforcement."""

    def setUp(self):
        cache.clear()
        self.bible = ApiBible(api_key='test', bible_id='free')
        self.bible.name = 'Naardense Bijbel'
        self.bible.language = 'nl'
        cross_references = patch(
            'walkasjesus_app.views.bible_study_view._study_api_cross_references', return_value={})
        cross_references.start()
        self.addCleanup(cross_references.stop)

    def test_effective_max_verses_uses_strictest_license_limit(self):
        from walkasjesus_app.lib.bible_display_limits import effective_max_verses, max_verses_for_bible_id
        self.assertEqual(max_verses_for_bible_id('nbv21'), 5)
        self.assertIsNone(max_verses_for_bible_id('free'))
        self.assertEqual(effective_max_verses(['free', 'nbv21']), 5)
        self.assertEqual(effective_max_verses(['free']), 200)
        self.assertEqual(effective_max_verses([]), 200)

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_license_limited_translation_is_clamped_server_side(self, translations, quota):
        limited = ApiBible(api_key='test', bible_id='nbv21')
        limited.name = 'NBV21'
        limited.language = 'nl'
        translations.return_value.get.return_value = limited
        limited.client.get = Mock(return_value=json.dumps({
            'data': {'content': ' '.join(f'[{v}] Verse {v}.' for v in range(1, 6)), 'copyright': 'test'},
        }))
        with patch.object(limited, 'chapter_verses') as chapter_fetch:
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'nbv21', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 16,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sorted(response.json()['verses'], key=int), ['1', '2', '3', '4', '5'])
        self.assertIn('TIT.1.1-TIT.1.5?', limited.client.get.call_args.args[0])
        chapter_fetch.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_whole_chapter_uses_single_passage_request_and_seeds_cache(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        content = ' '.join(f'[{v}] Verse {v}.' for v in range(1, 17))
        self.bible.client.get = Mock(return_value=json.dumps({'data': {'content': content, 'copyright': 'test'}}))
        response = self.client.post(reverse('commandments:bible_study_verses'), {
            'bible_id': 'free', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 16,
        })
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['verses']['1'], 'Verse 1.')
        self.assertEqual(payload['verses']['16'], 'Verse 16.')
        self.assertEqual(set(payload['verse_sources'].values()), {'api'})
        self.bible.client.get.assert_called_once()
        quota.assert_called_once()

        # Second request is served entirely from the seeded per-verse cache.
        self.bible.client.get.reset_mock()
        response = self.client.post(reverse('commandments:bible_study_verses'), {
            'bible_id': 'free', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 16,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()['verse_sources'].values()), {'cache'})
        self.bible.client.get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
    def test_failed_chapter_fetch_falls_back_to_per_verse_requests(self, translations, quota):
        translations.return_value.get.return_value = self.bible
        with patch.object(self.bible, 'chapter_verses', side_effect=Exception('boom')), \
                patch.object(self.bible, 'verses', return_value='Fallback verse.') as verses:
            response = self.client.post(reverse('commandments:bible_study_verses'), {
                'bible_id': 'free', 'book': 'Titus', 'chapter': 1, 'start_verse': 1, 'end_verse': 16,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['verses']['16'], 'Fallback verse.')
        self.assertEqual(verses.call_count, 16)

    def test_prefetch_command_skips_license_limited_and_local_translations(self):
        from walkasjesus_app.management.commands.prefetch_bible_chapters import Command
        limited = ApiBible(api_key='test', bible_id='nbv21')
        limited.name = 'NBV21'
        local = SimpleNamespace(id='svv', name='SVV', is_local_source=True)
        output = StringIO()
        with patch('walkasjesus_app.management.commands.prefetch_bible_chapters.BibleTranslation') as translations:
            translations.return_value.all_in_supported_languages.return_value = [self.bible, limited, local]
            command = Command(stdout=output)
            eligible = command._target_bibles(None)
        self.assertEqual([bible.id for bible in eligible], ['free'])
        self.assertIn('Skipping NBV21 (nbv21)', output.getvalue())

    @override_settings(BIBLE_PREFETCH_BIBLE_IDS=[])
    def test_prefetch_default_and_explicit_translation_order(self):
        from walkasjesus_app.management.commands.prefetch_bible_chapters import Command

        def bible(bible_id, name, language):
            return SimpleNamespace(id=bible_id, name=name, language=language, chapter_verses=Mock())

        other = bible('other', 'Other', 'en')
        messianic = bible('wmb', 'World Messianic Bible', 'en')
        kjv = bible('de4e12af7f28f599-01', 'King James Version', 'en')
        dutch = bible('nl', 'Nederlandse Bijbel', 'nl')
        with patch('walkasjesus_app.management.commands.prefetch_bible_chapters.BibleTranslation') as translations:
            translations.return_value.all_in_supported_languages.return_value = [other, messianic, kjv, dutch]
            translations.return_value.get.side_effect = {b.id: b for b in [other, messianic, kjv, dutch]}.get
            command = Command()
            self.assertEqual([b.id for b in command._target_bibles(None)],
                             ['nl', kjv.id, 'wmb', 'other'])
            self.assertEqual([b.id for b in command._target_bibles(['wmb', 'nl'])], ['wmb', 'nl'])
            with override_settings(BIBLE_PREFETCH_BIBLE_IDS=['other', 'nl']):
                self.assertEqual([b.id for b in command._target_bibles(None)], ['other', 'nl'])

    def test_prefetch_respects_book_order_and_logs_translation(self):
        from walkasjesus_app.management.commands.prefetch_bible_chapters import Command
        self.bible.name = 'Test Translation'
        output = StringIO()
        with patch.object(Command, '_target_bibles', return_value=[self.bible]), \
                patch('walkasjesus_app.management.commands.prefetch_bible_chapters.chapters_for_book', return_value=[1]), \
                patch('walkasjesus_app.management.commands.prefetch_bible_chapters.max_display_verse', return_value=1), \
                patch('walkasjesus_app.management.commands.prefetch_bible_chapters._study_chapter_source_plan',
                      return_value=({1: [(1, 1)]}, {1: 1})), \
                patch('walkasjesus_app.management.commands.prefetch_bible_chapters.Services') as services:
            services.return_value.cache.expires_at.return_value = None
            services.return_value.cache.cache_items_not_persisted = 0
            call_command('prefetch_bible_chapters', books=['John', 'Genesis'],
                         max_requests=2, dry_run=True, stdout=output)
        log = output.getvalue()
        self.assertIn('Test Translation (free): would refresh John 1', log)
        self.assertLess(log.index('John 1'), log.index('Genesis 1'))

    def test_prefetch_second_run_skips_persisted_chapter_and_advances(self):
        from walkasjesus_app.management.commands.prefetch_bible_chapters import Command
        self.bible.name = 'Test Translation'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'api-cache.json'
            other_process = SimpleCache(path)
            output = StringIO()

            def fetch(bible, book, chapter, verses, reference_system, force_refresh):
                current_cache.set_value(bible.chapter_passage_url(BibleLibBibleBooks.Titus, chapter, 1), 'text')
                return {1: 'text'}

            with patch.object(Command, '_target_bibles', return_value=[self.bible]), \
                    patch('walkasjesus_app.management.commands.prefetch_bible_chapters.chapters_for_book',
                          return_value=[1, 2]), \
                    patch('walkasjesus_app.management.commands.prefetch_bible_chapters.max_display_verse',
                          return_value=1), \
                    patch('walkasjesus_app.management.commands.prefetch_bible_chapters._study_chapter_source_plan',
                          side_effect=lambda bible, book, chapter, verses, system: ({}, {chapter: 1})), \
                    patch('walkasjesus_app.management.commands.prefetch_bible_chapters._fetch_chapter_verse_texts',
                          side_effect=fetch), \
                    patch('walkasjesus_app.management.commands.prefetch_bible_chapters.Services') as services:
                current_cache = SimpleCache(path)
                services.return_value.cache = current_cache
                call_command('prefetch_bible_chapters', books=['Titus'], max_requests=1, sleep=0, stdout=output)
                other_process.set_value('unrelated', 'value')
                current_cache = SimpleCache(path)
                services.return_value.cache = current_cache
                call_command('prefetch_bible_chapters', books=['Titus'], max_requests=1, sleep=0, stdout=output)
            self.assertIn('skipped Titus 1 (cache still valid)', output.getvalue())
            self.assertIn('refreshed Titus 2', output.getvalue())

    def test_prefetch_rejects_unknown_book(self):
        from walkasjesus_app.management.commands.prefetch_bible_chapters import Command
        with patch.object(Command, '_target_bibles', return_value=[self.bible]):
            with self.assertRaisesRegex(CommandError, 'Unknown Bible book.*NotABook'):
                call_command('prefetch_bible_chapters', books=['NotABook'], stdout=StringIO())

    def test_chapter_verses_parses_passage_content(self):
        content = '[1] In the beginning. [2] And the earth. [3] And God said.'
        self.bible.client.get = Mock(return_value=json.dumps({'data': {'content': content, 'copyright': 'test'}}))
        mapping = self.bible.chapter_verses(BibleLibBibleBooks.Genesis, 1, 3)
        self.assertEqual(mapping, {1: 'In the beginning.', 2: 'And the earth.', 3: 'And God said.'})
