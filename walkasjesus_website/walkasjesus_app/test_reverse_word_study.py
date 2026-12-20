import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from requests import RequestException

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import translation

from walkasjesus_app.lib.bible_api_rate_limit import BibleApiRateLimitExceeded
from walkasjesus_app.lib.strongs_service import (
    search_result_word_study,
    search_strongs_dictionary,
    original_text_payload,
    localized_original_text_payload,
    strongs_occurrence_references,
    strongs_word_detail,
    strongs_word_summary,
    strongs_occurrence_word_detail,
)
from walkasjesus_app.views.bible_study_view import BibleStudySearchView
from walkasjesus_app.models.bibles import LocalCompleteJewishBible, LocalStatenvertalingBible


class ReverseWordStudyTestCase(SimpleTestCase):
    @override_settings(CACHES={'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'lxx-dutch-usage-tests',
    }})
    @patch('walkasjesus_app.views.user_preferences._translate_google_batch', side_effect=lambda texts, lang, **kwargs: texts)
    @patch('walkasjesus_app.lib.strongs_service._lxx_greek_to_hebrew_index')
    def test_greek_equivalent_dutch_sources_on_verse_and_dictionary(self, lxx_index, translate):
        lxx_index.return_value = {'G3056': {'hebrewCandidates': [{
            'strong': 'H1697', 'lemma': 'דָּבָר', 'count': 3, 'percentage': 21.4, 'confidence': 23,
        }]}}
        cache.clear()
        cache.set('bible_study:original:v57:hebrew:John:1:1', {'old': True})
        cache.set('bible_study:original-local:v56:hebrew:svv:John:1:1', {'old': True})
        verse = localized_original_text_payload('John', 1, 1, 'nl', 'hebrew')
        candidate = next(candidate for word in verse['words'] for candidate in word['candidates']
                         if candidate['strongs_number'] == 'G3056')
        dictionary = strongs_word_detail('G3056', 'nl')['words'][0]['candidates'][0]
        for item in (candidate['lxx_hebrew_equivalents'][0], dictionary['lxx_hebrew_equivalents'][0]):
            self.assertEqual(item['strong'], 'H1697')
            self.assertTrue(item['local_usage'])
            self.assertTrue(item['openvertaling_usage'])
            self.assertTrue(item['usage_outline'])
            self.assertEqual(item['count'], 3)
            self.assertEqual(item['pronunciation'], "daw-baw'")
            self.assertEqual(item['word_type']['kind'], 'noun')
            self.assertEqual(item['original_occurrences'], {'count': 1441, 'verse_count': 1289})

    def test_dutch_word_labels_use_local_statenvertaling_not_english_gloss(self):
        summary = strongs_word_summary('H6086', 'nl')
        self.assertEqual(summary['local_gloss'], 'hout')
        self.assertEqual(strongs_word_summary('H6086')['local_gloss'], '')
        dictionary = search_strongs_dictionary('boom', 'nl')
        tree = next(item for item in dictionary if item['strongs_number'] == 'H6086')
        self.assertEqual(tree['local_gloss'], summary['local_gloss'])
        detail = strongs_word_detail('H6086', 'nl')
        self.assertEqual(detail['words'][0]['word_components'][0]['local_gloss'], summary['local_gloss'])

    @patch('walkasjesus_app.lib.strongs_service.localized_original_text_payload')
    def test_occurrence_details_reuse_localized_original_word(self, localized):
        original = original_text_payload('Job', 7, 15)['words'][0]
        localized.return_value = {'words': [original]}
        english = strongs_occurrence_word_detail('H0977', 'Job', 7, 15, 0)
        localized.assert_called_once_with('Job', 7, 15, 'en')
        localized.reset_mock()
        word = dict(original, local_gloss='kiest')
        localized.return_value = {'words': [word]}
        dutch = strongs_occurrence_word_detail('H0977', 'Job', 7, 15, 0, language_code='nl')
        self.assertEqual(dutch['words'][0]['local_gloss'], 'kiest')
        self.assertEqual(dutch['words'][0]['text'], english['words'][0]['text'])
        localized.assert_called_once_with('Job', 7, 15, 'nl')

    @patch('walkasjesus_app.views.user_preferences._translate_google_batch', side_effect=lambda texts, lang, **kwargs: texts)
    def test_dictionary_and_occurrence_share_dutch_concordance(self, translate):
        lemma = strongs_word_detail('H7121', 'nl')
        verse = strongs_occurrence_word_detail('H7121', 'Genesis', 29, 34, 17, language_code='nl')
        self.assertEqual(lemma['local_source_name'], 'Statenvertaling met Strong-nummers')
        self.assertEqual(lemma['local_source_name'], verse['local_source_name'])
        self.assertTrue(lemma['words'][0]['candidates'][0]['local_usage'])
        self.assertEqual(lemma['words'][0]['candidates'][0]['local_usage'],
                         verse['words'][0]['candidates'][0]['local_usage'])
        self.assertEqual(strongs_word_detail('H7121', 'en')['local_source_name'], '')

    def test_life_button_occurrence_matches_h2417_detail_not_lemma(self):
        study = self.study('Ezra', 6, 10,
                           'That they may offer sacrifices of sweet savours unto the God of heaven, '
                           'and pray for the life of the king, and of his sons.', 'life')
        candidate = next(item for item in study['candidates'] if item['strongs_number'] == 'H2417')
        occurrence = candidate['matched_occurrences'][0]
        detail = strongs_occurrence_word_detail('H2417', occurrence['book'], occurrence['chapter'],
                                               occurrence['verse'], occurrence['word_index'])
        self.assertEqual(occurrence['text'], detail['words'][0]['text'])
        self.assertNotEqual(occurrence['text'], candidate['lemma'])

    def test_tree_search_links_plural_trees_before_filtering(self):
        study = self.study('Psalms', 104, 16,
                           "The trees of the LORD are full of sap; the cedars of Lebanon, "
                           "which he hath planted;", 'tree')
        self.assertIn('H6086', [item['strongs_number'] for item in study['candidates']])

    def test_tree_dictionary_preserves_matching_lexical_senses(self):
        candidates = search_strongs_dictionary('tree')
        palm = next(item for item in candidates if item['strongs_number'] == 'H5158')
        self.assertEqual(palm['source_strongs_numbers'], ['H5158B'])
        self.assertEqual(strongs_occurrence_references('H5158B'), ['Num.24:6'])
        self.assertGreater(len(strongs_occurrence_references('H5158')), 1)

    def test_life_dictionary_variant_and_actual_verse_form(self):
        candidates = search_strongs_dictionary('life')
        candidate = next(item for item in candidates if item['strongs_number'] == 'H2416')
        self.assertEqual(candidate['source_strongs_number'], 'H2416E')
        dictionary = strongs_word_detail(candidate['source_strongs_number'])
        self.assertTrue(dictionary['words'][0]['word_components'])
        self.assertEqual(dictionary['words'][0]['word_components'][0]['analysis_origin'], 'lexicon')
        occurrence = strongs_occurrence_word_detail('H2416', 'Genesis', 1, 20, 6)
        word = occurrence['words'][0]
        self.assertEqual(word['gematria_value'], 23)
        self.assertEqual(word['grammar'], 'HAafsa')
        self.assertEqual(word['word_components'][0]['strongs_number'], 'H2416A')
        self.assertEqual(word['word_components'][0]['role'], 'root')
        self.assertTrue(word['grammar_details'])
        self.assertEqual(strongs_word_detail('H2416')['words'][0]['gematria_value'], 18)
        with self.assertRaises(ValueError):
            strongs_occurrence_word_detail('H1980', 'Genesis', 1, 20, 6)

    def study(self, book, chapter, verse, text, query, source='kjv', scoring=False):
        return search_result_word_study([{
            'book': book, 'chapter': chapter, 'verse': verse,
            'text': text, 'reference': f'{book} {chapter}:{verse}',
        }], query, source, scoring)

    def test_hebrew_word_comes_from_the_matching_verse(self):
        payload = self.study('Genesis', 1, 1,
                             'In the beginning God created the heaven and the earth.', 'God')
        self.assertEqual([item['strongs_number'] for item in payload['candidates']], ['H430'])
        self.assertEqual(payload['candidates'][0]['matched_references'], ['Genesis 1:1'])
        self.assertEqual(payload['candidates'][0]['alignment_method'], 'tagged')

    def test_service_prefix_is_not_presented_as_the_root(self):
        payload = self.study('Genesis', 1, 1,
                             'In the beginning God created the heaven and the earth.', 'beginning')
        self.assertEqual([item['strongs_number'] for item in payload['candidates']], ['H7225'])

    def test_new_testament_returns_actual_greek(self):
        payload = self.study('John', 3, 16,
                             'For God so loved the world, that he gave his only begotten Son', 'loved')
        self.assertEqual([item['strongs_number'] for item in payload['candidates']], ['G25'])
        self.assertEqual(payload['candidates'][0]['language'], 'Greek')

    def test_multiple_original_words_are_retained(self):
        payload = search_result_word_study([
            {'book': 'Genesis', 'chapter': 1, 'verse': 1, 'reference': 'Genesis 1:1',
             'text': 'In the beginning God created the heaven and the earth.'},
            {'book': 'John', 'chapter': 3, 'verse': 16, 'reference': 'John 3:16',
             'text': 'For God so loved the world, that he gave his only begotten Son'},
        ], 'God', 'kjv')
        self.assertEqual({item['strongs_number'] for item in payload['candidates']}, {'H430', 'G2316'})

    def test_english_text_matching_kjv_uses_its_direct_tags(self):
        payload = self.study('Genesis', 1, 1,
                             'In the beginning God created the heaven and the earth.', 'God', '', True)
        self.assertEqual(payload['candidates'][0]['strongs_number'], 'H430')
        self.assertEqual(payload['candidates'][0]['alignment_method'], 'tagged')

    def test_other_english_alignment_is_labeled_as_source_derived(self):
        payload = self.study('Genesis', 1, 1,
                             'God created heaven and earth at the beginning.', 'God', '', True)
        self.assertEqual(payload['candidates'][0]['strongs_number'], 'H430')
        self.assertEqual(payload['candidates'][0]['alignment_method'], 'anchored')

    def test_dutch_tagged_word_mapping(self):
        payload = self.study('Genesis', 1, 1,
                             'In den beginne schiep God den hemel en de aarde.', 'God', 'svv')
        self.assertEqual([item['strongs_number'] for item in payload['candidates']], ['H430'])

    def test_combined_verse_alignment_preserves_individual_occurrences(self):
        from bible_lib import BibleBooks
        bible = LocalStatenvertalingBible('svv-statenvertaling')
        text = bible.verses(BibleBooks.Genesis, 1, 3, 1, 4)
        payload = search_result_word_study([{
            'book': 'Genesis', 'chapter': 1, 'verse': 3,
            'verse_positions': [(1, 3), (1, 4)],
            'reference': 'Genesis 1:3-4', 'text': text,
        }], 'God', 'svv', language_code='nl')
        candidate = next(item for item in payload['candidates'] if item['strongs_number'] == 'H430')
        self.assertEqual({item['verse'] for item in candidate['matched_occurrences']}, {3, 4})
        for occurrence in candidate['matched_occurrences']:
            detail = strongs_occurrence_word_detail('H430', occurrence['book'], occurrence['chapter'],
                                                    occurrence['verse'], occurrence['word_index'])
            self.assertEqual(occurrence['text'], detail['words'][0]['text'])

    def test_unsupported_translation_is_explicitly_unaligned(self):
        payload = self.study('Genesis', 1, 1, 'Au commencement Dieu', 'Dieu', '')
        self.assertEqual(payload, {'candidates': [], 'unaligned_results': 1})

    def test_dictionary_accepts_codes_hebrew_and_dutch(self):
        self.assertEqual(search_strongs_dictionary('h0430')[0]['strongs_number'], 'H430')
        self.assertIn('H430', [item['strongs_number'] for item in search_strongs_dictionary('אלהים')])
        self.assertIn('G26', [item['strongs_number'] for item in search_strongs_dictionary('liefde', 'nl')])
        self.assertEqual(search_strongs_dictionary('H999999'), [])

    def test_detail_uses_shared_full_candidate_shape(self):
        payload = strongs_word_detail('H1980', 'nl')
        candidate = payload['words'][0]['candidates'][0]
        self.assertEqual(payload['language_code'], 'hbo')
        for key in ('lexicon_outline', 'usage_outline', 'root_words', 'local_usage', 'definition'):
            self.assertIn(key, candidate)
        self.assertTrue(strongs_word_summary('H430')['lemma'])

    def test_occurrences_and_book_scope(self):
        self.assertIn('Jhn.13:35', strongs_occurrence_references('G26'))
        self.assertIn('2Co.13:14', strongs_occurrence_references('G26', 'kjv'))
        self.assertIn('Php.1:17', strongs_occurrence_references('G26', 'kjv'))
        self.assertEqual(BibleStudySearchView.parse_step_reference('Jhn.13:35'), ('John', 13, 35))
        self.assertTrue(BibleStudySearchView.reference_in_scope('Deu.1:1', 'GEN-DEU'))
        self.assertFalse(BibleStudySearchView.reference_in_scope('Jos.1:1', 'GEN-DEU'))
        self.assertTrue(BibleStudySearchView.reference_in_scope('Tit.1:1', 'TIT'))
        self.assertTrue(BibleStudySearchView.reference_in_scope('Jhn.13:35', 'GEN.1.1-REV.22.21'))
        self.assertFalse(BibleStudySearchView.reference_in_scope('Jhn.13:35', 'JHN.13.1-JHN.13.34'))
        with self.assertRaises(ValueError):
            BibleStudySearchView.reference_in_scope('Tit.1:1', 'TIT-GEN')


class ReverseWordStudyEndpointTestCase(SimpleTestCase):
    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_text_search_can_defer_other_page_ranges(self, api_search):
        api_search.return_value = {'data': {'total': 24, 'verses': [
            {'id': 'GEN.1.11', 'reference': 'Gen.1:11', 'text': 'tree'},
            {'id': 'GEN.1.12', 'reference': 'Gen.1:12', 'text': 'tree'},
        ]}}
        response = self.get(query='tree', mode='text', limit=10, offset=10,
                            defer_page_summaries='1', sort='reverse-canonical', range='GEN')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual([result['reference'] for result in payload['results']], ['Gen.1:11', 'Gen.1:12'])
        self.assertEqual([page['range_label'] for page in payload['pages']], ['', 'Gen.1:11–Gen.1:12', ''])
        self.assertEqual((payload['page'], payload['page_count'], payload['total']), (2, 3, 24))
        api_search.assert_called_once()

        api_search.reset_mock()
        response = self.get(query='tree', mode='text', limit=10, offset=20,
                            page_summary_only='1', sort='reverse-canonical', range='GEN')
        self.assertEqual(json.loads(response.content), {'offset': 20, 'range_label': 'Gen.1:11–Gen.1:12'})
        api_search.assert_called_once()
        self.assertEqual(api_search.call_args.args[3:7], (20, 'reverse-canonical', 'AUTO', 'GEN'))

    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_text_search_default_still_includes_other_page_ranges(self, api_search):
        api_search.side_effect = [
            {'data': {'total': 21, 'verses': [{'reference': 'Gen.1:1'}]}},
            {'data': {'verses': [{'reference': 'Gen.1:11'}]}},
            {'data': {'verses': [{'reference': 'Gen.1:21'}]}},
        ]
        response = self.get(query='tree', mode='text', limit=10)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([page['range_label'] for page in json.loads(response.content)['pages']],
                         ['Gen.1:1', 'Gen.1:11', 'Gen.1:21'])
        self.assertEqual([call.args[3] for call in api_search.call_args_list], [0, 10, 20])

    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_text_page_range_reports_rate_limit(self, api_search):
        api_search.side_effect = BibleApiRateLimitExceeded('Daily limit reached', 10, 10)
        response = self.get(query='tree', mode='text', page_summary_only='1', offset=10)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(json.loads(response.content)['error'], 'Daily limit reached')

    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.strongs_occurrence_references', return_value=['Hos.2:1'])
    def test_occurrence_text_uses_hebrew_mapping_for_hsv(self, references, quota, record):
        self.bible.name = 'Herziene Statenvertaling'
        self.bible.abbreviation = 'HSV'
        self.bible.language = 'nl'
        self.bible.verses = Mock(return_value='Zeg tegen uw broeders')
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            response = self.get(query='H559', mode='strongs')
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)['results'][0]
        self.assertEqual(result['text'], 'Zeg tegen uw broeders')
        self.assertEqual(result['hebrew_reference'], 'HOS.2:3')
        self.assertEqual(result['translation_reference'], '1:12')
        self.assertEqual(self.bible.verses.call_args.args[1:], (1, 12, 1, 12))

    @patch('walkasjesus_app.views.bible_study_view.search_result_word_study')
    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_complete_word_search_analyzes_later_pages_and_caches_the_snapshot(self, api_search, study):
        verses = [{'id': f'GEN.1.{index}', 'reference': f'Genesis 1:{index}', 'text': 'tree'}
                  for index in range(1, 122)]
        api_search.side_effect = [
            {'data': {'verses': verses[:100], 'total': 121}},
            {'data': {'verses': verses[100:], 'total': 121}},
        ]
        study.return_value = {'candidates': [{
            'strongs_number': 'H6086', 'matched_references': ['Genesis 1:121'],
        }]}
        cache_data = json.dumps([self.bible.id, 'snapshot-tree', 'canonical', 'AUTO', '', 'hebrew', 'nl'])
        key = 'bible_study:complete-search:v4:' + hashlib.sha256(cache_data.encode()).hexdigest()
        cache.delete(key)
        self.addCleanup(cache.delete, key)
        with self.settings(DISABLE_CACHE_FOR_DEBUG=False):
            response = self.get(query='snapshot-tree', mode='verses', study_scope='all', limit=10)
            self.assertEqual(response.status_code, 200)
            payload = json.loads(response.content)
            self.assertEqual(len(payload['all_results']), 121)
            self.assertEqual(len(payload['results']), 10)
            self.assertEqual(len(study.call_args.args[0]), 121)
            self.assertEqual([call.args[3] for call in api_search.call_args_list], [0, 100])
            second = self.get(query='snapshot-tree', mode='verses', study_scope='all', limit=50)
            self.assertEqual(json.loads(second.content)['limit'], 50)
            self.assertEqual(api_search.call_count, 2)

    @patch('walkasjesus_app.views.bible_study_view.search_result_word_study')
    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_complete_search_rate_limit_is_not_a_partial_success(self, api_search, study):
        verses = [{'id': f'GEN.1.{index}', 'reference': f'Genesis 1:{index}', 'text': 'tree'}
                  for index in range(1, 101)]
        api_search.side_effect = [
            {'data': {'verses': verses}},
            BibleApiRateLimitExceeded('Daily limit reached', 10, 10),
        ]
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            response = self.get(query='tree', mode='verses', study_scope='all')
        self.assertEqual(response.status_code, 429)
        study.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.strongs_occurrence_references')
    @patch('walkasjesus_app.views.bible_study_view.search_strongs_dictionary')
    def test_local_dictionary_pages_do_not_fetch_occurrences_or_bible_text(self, dictionary, references, quota, record):
        dictionary.return_value = [
            {'strongs_number': 'H6086', 'lemma': 'tree'},
            {'strongs_number': 'H6196', 'lemma': 'plane tree'},
        ]
        self.bible.verses = Mock()
        with patch('walkasjesus_app.views.bible_study_view.requests.get') as api_get:
            response = self.get(query='tree', mode='lexicon', study_scope='dictionary',
                                selected_strongs='H6086,H6196', limit=1, offset=1)
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['mode'], 'lexicon')
        self.assertEqual(payload['total'], 2)
        self.assertEqual((payload['page'], payload['page_count']), (2, 2))
        self.assertEqual(payload['word_study'], {
            'dictionary': True, 'candidates': [dictionary.return_value[1]],
        })
        self.assertNotIn('results', payload)
        references.assert_not_called()
        self.bible.verses.assert_not_called()
        quota.assert_not_called()
        record.assert_not_called()
        api_get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.strongs_occurrence_references')
    @patch('walkasjesus_app.views.bible_study_view.search_strongs_dictionary')
    @patch('walkasjesus_app.views.bible_study_view._sefaria_search_query', return_value='justice')
    def test_detail_dictionary_translation_keeps_native_matches_and_merges_english_matches(self, translate, dictionary, references):
        dictionary.side_effect = [
            [{'strongs_number': 'H6664', 'source_strongs_numbers': ['H6664A']}],
            [{'strongs_number': 'H6664', 'source_strongs_numbers': ['H6664B']},
             {'strongs_number': 'G1343', 'source_strongs_numbers': ['G1343']}],
        ]
        response = self.get(query='gerechtigheid', mode='lexicon', study_scope='dictionary',
                            query_language='nl', original_language='both')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual((payload['query'], payload['search_query'], payload['query_translated']),
                         ('gerechtigheid', 'justice', True))
        self.assertEqual([item['strongs_number'] for item in payload['candidates']], ['G1343', 'H6664'])
        self.assertEqual(payload['candidates'][1]['source_strongs_numbers'], ['H6664A', 'H6664B'])
        self.assertEqual([call.args[0] for call in dictionary.call_args_list], ['gerechtigheid', 'justice'])
        translate.assert_called_once_with('gerechtigheid', 'nl')
        references.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.search_strongs_dictionary', return_value=[])
    @patch('walkasjesus_app.views.bible_study_view._sefaria_search_query')
    def test_detail_dictionary_does_not_translate_codes_original_scripts_or_unflagged_queries(self, translate, dictionary):
        for query in ['H7725', 'שוב', 'μετάνοια']:
            with self.subTest(query=query):
                response = self.get(query=query, mode='lexicon', study_scope='dictionary', query_language='nl')
                self.assertEqual(response.status_code, 200)
                self.assertFalse(json.loads(response.content)['query_translated'])
        response = self.get(query='gerechtigheid', mode='lexicon', study_scope='dictionary')
        self.assertEqual(response.status_code, 200)
        translate.assert_not_called()
        dictionary.reset_mock()
        response = self.get(query='gerechtigheid', mode='lexicon', query_language='invalid')
        self.assertEqual(response.status_code, 400)
        dictionary.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.search_strongs_dictionary')
    @patch('walkasjesus_app.views.bible_study_view._sefaria_search_query', side_effect=RequestException('Translation failed'))
    def test_detail_dictionary_translation_failure_is_explicit_without_an_untranslated_fallback(self, translate, dictionary):
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            response = self.get(query='gerechtigheid', mode='lexicon', study_scope='dictionary', query_language='nl')
        self.assertEqual(response.status_code, 502)
        dictionary.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    def test_local_dictionary_and_lemma_details_use_real_local_data_without_bible_api(self, quota, api_get):
        self.bible.verses = Mock()
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            search = self.get(query='H2416', mode='lexicon', study_scope='dictionary')
            detail = self.get(query='H2416', mode='detail')
        self.assertEqual(search.status_code, 200)
        self.assertEqual(json.loads(search.content)['word_study']['candidates'][0]['strongs_number'], 'H2416')
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(json.loads(detail.content)['detail']['words'])
        self.bible.verses.assert_not_called()
        quota.assert_not_called()
        api_get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.strongs_occurrence_references')
    @patch('walkasjesus_app.views.bible_study_view.search_strongs_dictionary')
    def test_dictionary_multiselect_deduplicates_and_labels_every_page(self, dictionary, references, quota, record):
        for index in range(1, 23):
            self.addCleanup(cache.delete, f'bible_study:v1:test-bible:Genesis:1:{index}')
        dictionary.return_value = [
            {'strongs_number': 'H6086', 'lemma': 'tree'},
            {'strongs_number': 'H6196', 'lemma': 'plane tree'},
        ]
        tree_refs = [f'Gen.1:{index}' for index in range(1, 22)]
        plane_refs = ['Gen.1:21', 'Gen.1:22']
        references.side_effect = lambda code, *args: tree_refs if code == 'H6086' else plane_refs
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            response = self.get(query='tree', mode='lexicon', study_scope='all', limit=10)
            payload = json.loads(response.content)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(payload['total'], 21)
            self.assertEqual(payload['selected_strongs'], ['H6086'])
            payload = json.loads(self.get(query='tree', mode='lexicon', study_scope='all',
                                          selected_strongs='H6086,H6196', limit=10).content)
            self.assertEqual(payload['total'], 22)
            self.assertEqual(payload['selected_strongs'], ['H6086', 'H6196'])
            self.assertEqual([item['range_label'] for item in payload['pages']],
                             ['Gen.1:1–Gen.1:10', 'Gen.1:11–Gen.1:20', 'Gen.1:21–Gen.1:22'])
            filtered = json.loads(self.get(query='tree', mode='lexicon', study_scope='all',
                                          selected_strongs='H6196', limit=10).content)
            self.assertEqual(filtered['total'], 2)
            self.assertEqual([item['reference'] for item in filtered['results']], plane_refs)
            self.assertEqual(len(filtered['word_study']['candidates']), 2)
            empty = json.loads(self.get(query='tree', mode='lexicon', study_scope='all',
                                       selected_strongs='', limit=10).content)
            self.assertEqual(empty['total'], 0)
            self.assertEqual(empty['results'], [])
            self.assertEqual(self.get(query='tree', mode='lexicon', study_scope='all',
                                      selected_strongs='H9999').status_code, 400)
            scoped = json.loads(self.get(query='tree', mode='lexicon', study_scope='all',
                                         selected_strongs='H6086,H6196', range='GEN.1.18-GEN.1.22',
                                         sort='reverse-canonical', limit=1, offset=4).content)
            self.assertEqual(scoped['total'], 5)
            self.assertEqual(scoped['page_count'], 5)
            self.assertEqual([item['reference'] for item in scoped['results']], ['Gen.1:18'])
            no_occurrences = self.get(query='tree', mode='lexicon', study_scope='all',
                                      selected_strongs='H6086', range='EXO.1.1-EXO.40.38')
            self.assertEqual(no_occurrences.status_code, 200)
            self.assertEqual(json.loads(no_occurrences.content)['total'], 0)
            self.assertEqual(json.loads(no_occurrences.content)['selected_strongs'], ['H6086'])

    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view.strongs_occurrence_references')
    @patch('walkasjesus_app.views.bible_study_view.search_strongs_dictionary')
    def test_occurrence_batches_preserve_page_and_only_fetch_each_verse_once(self, dictionary, references, quota, record):
        dictionary.return_value = [{'strongs_number': 'H6086', 'lemma': 'tree'}]
        references.return_value = [f'Gen.1:{index}' for index in range(1, 8)]
        self.bible.verses = Mock(return_value='A verse about a tree.')
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            common = {'query': 'tree', 'mode': 'lexicon', 'study_scope': 'all',
                      'selected_strongs': 'H6086', 'limit': 4, 'offset': 4,
                      'sort': 'reverse-canonical'}
            first = json.loads(self.get(**common, batch_offset=0, batch_size=1).content)
            second = json.loads(self.get(**common, batch_offset=1, batch_size=3).content)
            self.assertEqual([item['reference'] for item in first['results']], ['Gen.1:3'])
            self.assertEqual([item['reference'] for item in second['results']], ['Gen.1:2', 'Gen.1:1'])
            self.assertEqual(first['next_batch_offset'], 1)
            self.assertIsNone(second['next_batch_offset'])
            self.assertEqual(first['total'], 7)
            self.assertEqual(first['page'], 2)
            self.assertEqual(first['pages'], second['pages'])
            self.assertEqual(self.bible.verses.call_count, 3)
            self.assertEqual(self.get(**common, batch_offset=4, batch_size=1).status_code, 400)
            self.assertEqual(self.get(**common, batch_offset=0, batch_size=5).status_code, 400)

    def test_occurrence_details_preserve_verse_morphology(self):
        response = self.get(query='H2416', mode='detail', book='Genesis', chapter=1, verse=20, word_index=6)
        self.assertEqual(response.status_code, 200)
        detail = json.loads(response.content)['detail']
        self.assertEqual(detail['detail_kind'], 'occurrence')
        self.assertEqual(detail['words'][0]['gematria_value'], 23)
        self.assertEqual(self.get(query='H1980', mode='detail', book='Genesis', chapter=1, verse=20, word_index=6).status_code, 400)
        self.assertEqual(self.get(query='H2416', mode='detail', book='Genesis').status_code, 400)

    def setUp(self):
        self.factory = RequestFactory()
        self.bible = SimpleNamespace(id='test-bible', name='Test Bible', abbreviation='KJV', language='en')
        self.bible.verses = lambda *args: 'A verse about love.'
        self.visible = patch('walkasjesus_app.views.bible_study_view.is_bible_id_visible_for_request', return_value=True)
        self.translation = patch('walkasjesus_app.views.bible_study_view.BibleTranslation')
        self.visible.start()
        self.translation_mock = self.translation.start()
        self.translation_mock.return_value.get.return_value = self.bible
        self.addCleanup(self.visible.stop)
        self.addCleanup(self.translation.stop)

    def get(self, **params):
        request = self.factory.get('/bible-study/search/', {'bible_id': self.bible.id, **params})
        request.LANGUAGE_CODE = 'nl'
        return BibleStudySearchView.as_view()(request)

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    def test_statenvertaling_leef_search_uses_local_data(self, quota, api_get):
        self.bible = LocalStatenvertalingBible('svv-statenvertaling')
        self.translation_mock.return_value.get.return_value = self.bible
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            response = self.get(query='leef', study_scope='all')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['total'], 36)
        self.assertEqual({item['strongs_number'] for item in payload['word_study']['candidates']},
                         {'H2416', 'H2421', 'H2418'})
        self.assertEqual(payload['word_study']['unaligned_results'], 0)
        self.assertTrue(all('leef' in item['text'].casefold() for item in payload['all_results']))
        api_get.assert_not_called()
        quota.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    def test_local_search_options_and_pagination(self, api_get):
        for bible_class in (LocalStatenvertalingBible, LocalCompleteJewishBible):
            self.bible = bible_class('local-test')
            self.translation_mock.return_value.get.return_value = self.bible
            with self.subTest(bible=bible_class), patch.object(self.bible, 'iter_verses', return_value=iter([
                ('Genesis', 1, 1, 'God is good.'),
                ('Genesis', 1, 2, 'God is God.'),
                ('Genesis', 1, 3, 'Gods are not God.'),
                ('John', 1, 1, 'God is good.'),
            ])), self.settings(DISABLE_CACHE_FOR_DEBUG=True):
                response = self.get(query='"GOD IS"', mode='text', range='GEN', sort='reverse-canonical',
                                    limit=10, offset=1, fuzziness='0')
                payload = json.loads(response.content)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(payload['total'], 2)
                self.assertEqual([item['id'] for item in payload['results']], ['GEN.1.1'])
                self.assertIsNone(payload['word_study'])
                self.assertEqual(self.get(query='God', mode='text', fuzziness='2').status_code, 400)
                self.assertEqual(self.get(query='God', mode='text', range='XYZ').status_code, 400)
        api_get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    def test_local_search_snapshot_is_reused_for_sorted_pages(self, api_get):
        self.bible = LocalStatenvertalingBible('local-cache-test')
        self.translation_mock.return_value.get.return_value = self.bible
        digest = hashlib.sha256(json.dumps([
            self.bible.id, 'God', 'relevance', '', translation.get_language(),
        ]).encode()).hexdigest()
        key = f'bible_study:local-search:v1:{digest}'
        cache.delete(key)
        self.addCleanup(cache.delete, key)
        with patch.object(self.bible, 'iter_verses', return_value=iter([
            ('Genesis', 1, 1, 'Gods, not God.'),
            ('Genesis', 1, 2, 'God is God.'),
            ('Genesis', 1, 3, 'Gods only.'),
        ])) as verses, self.settings(DISABLE_CACHE_FOR_DEBUG=False):
            first = json.loads(self.get(query='God', mode='text', sort='relevance', limit=10).content)
            second = json.loads(self.get(query='God', mode='text', sort='relevance', limit=10, offset=1).content)
        self.assertEqual(first['total'], 2)
        self.assertEqual([item['id'] for item in first['results']], ['GEN.1.2', 'GEN.1.1'])
        self.assertEqual([item['id'] for item in second['results']], ['GEN.1.1'])
        verses.assert_called_once()
        api_get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.requests.get')
    def test_missing_local_text_returns_an_explicit_error(self, api_get):
        self.bible = LocalStatenvertalingBible('missing-local-test')
        self.translation_mock.return_value.get.return_value = self.bible
        with patch.object(self.bible, '_chapters', return_value={}), self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
                response = self.get(query='leef', study_scope='all')
        self.assertEqual(response.status_code, 502)
        self.assertIn('error', json.loads(response.content))
        api_get.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_combined_verse_search_is_analyzed_in_both_search_scopes(self, api_search):
        from bible_lib import BibleBooks
        bible = LocalStatenvertalingBible('svv-statenvertaling')
        api_search.return_value = {'data': {'total': 1, 'verses': [{
            'id': 'GEN.1.3-GEN.1.4', 'reference': 'Genesis 1:3-4',
            'text': bible.verses(BibleBooks.Genesis, 1, 3, 1, 4),
        }]}}
        self.bible.language = 'nl'
        self.bible.abbreviation = 'SV'
        for scope in ('all', ''):
            with self.subTest(scope=scope), self.settings(DISABLE_CACHE_FOR_DEBUG=True):
                response = self.get(query='God', study_scope=scope)
                self.assertEqual(response.status_code, 200)
                payload = json.loads(response.content)
                self.assertEqual(payload['results'][0]['id'], 'GEN.1.3-GEN.1.4')
                candidate = next(item for item in payload['word_study']['candidates']
                                 if item['strongs_number'] == 'H430')
                self.assertEqual({item['verse'] for item in candidate['matched_occurrences']}, {3, 4})

    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_dictionary_first_does_not_search_or_fetch_verses(self, api_search):
        with patch.object(self.bible, 'verses') as verses:
            response = self.get(query='G26', mode='lexicon', original_language='greek')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['candidates'][0]['strongs_number'], 'G26')
        self.assertNotIn('results', payload)
        api_search.assert_not_called()
        verses.assert_not_called()

    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    def test_selection_fetches_only_scoped_occurrences(self, record_usage, quota):
        key = 'bible_study:v1:test-bible:John:13:35'
        cache.delete(key)
        self.addCleanup(cache.delete, key)
        response = self.get(query='G26', mode='strongs', range='JHN', limit=10, original_language='greek')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertTrue(payload['results'])
        self.assertTrue(all(item['id'].startswith('JHN.') for item in payload['results']))
        self.assertTrue(all(item['text'] == 'A verse about love.' for item in payload['results']))
        for item in payload['results']:
            book, chapter, verse = BibleStudySearchView.parse_step_reference(item['reference'])
            self.addCleanup(cache.delete, f'bible_study:v1:test-bible:{book}:{chapter}:{verse}')
        record_usage.assert_called_once()

    def test_invalid_mode_and_code_are_rejected(self):
        self.assertEqual(self.get(query='God', mode='wrong').status_code, 400)
        self.assertEqual(self.get(query='God', mode='strongs').status_code, 400)
        self.assertEqual(self.get(query='God', mode='ground').status_code, 400)

    def test_ground_occurrences_endpoint_uses_primary_ground_text(self):
        response = self.get(query='H7225', mode='ground')
        self.assertEqual(response.status_code, 200)
        references = json.loads(response.content)['references']
        self.assertEqual(len(references), 49)
        self.assertIn({'label': 'Deu.18:4 (2x)', 'reference': 'Deu.18:4',
                       'reference_system': 'english'}, references)

    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota',
           side_effect=BibleApiRateLimitExceeded('Daily limit reached', 10, 10))
    def test_occurrence_quota_failure_is_explicit(self, quota, record_usage):
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True):
            response = self.get(query='G26', mode='strongs', limit=10, original_language='greek')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(json.loads(response.content)['error'], 'Daily limit reached')

    @patch('walkasjesus_app.views.bible_study_view._record_bible_usage_for_sources')
    @patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota')
    def test_unavailable_occurrence_is_not_returned_as_success(self, quota, record_usage):
        with self.settings(DISABLE_CACHE_FOR_DEBUG=True), patch.object(self.bible, 'verses', return_value=''):
            response = self.get(query='G26', mode='strongs', limit=10, original_language='greek')
        self.assertEqual(response.status_code, 502)
        self.assertIn('unavailable', json.loads(response.content)['error'])

    @patch('walkasjesus_app.views.bible_study_view.is_bible_id_visible_for_request', return_value=False)
    def test_dictionary_respects_translation_visibility(self, visible):
        self.assertEqual(self.get(query='G26', mode='lexicon').status_code, 403)

    def test_original_language_default_and_dictionary_filters(self):
        for language, prefixes in [(None, {'H'}), ('hebrew', {'H'}), ('greek', {'G'}), ('both', {'H', 'G'})]:
            with self.subTest(language=language):
                params = {'original_language': language} if language else {}
                response = self.get(query='love', mode='lexicon', limit=50, **params)
                self.assertEqual(response.status_code, 200)
                candidates = json.loads(response.content)['candidates']
                self.assertEqual({item['strongs_number'][0] for item in candidates}, prefixes)
        self.assertEqual(json.loads(self.get(query='G26', mode='lexicon').content)['total'], 0)
        self.assertEqual(self.get(query='G26', mode='strongs').status_code, 400)
        self.assertEqual(self.get(query='love', original_language='invalid').status_code, 400)

    @patch('walkasjesus_app.views.bible_study_view.search_result_word_study')
    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_text_only_search_skips_original_word_analysis(self, api_search, study):
        api_search.return_value = {'data': {'total': 1, 'verses': [
            {'id': 'GEN.1.1', 'reference': 'Genesis 1:1', 'text': 'God'},
        ]}}
        response = self.get(query='God', mode='text')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['results'][0]['text'], 'God')
        self.assertIsNone(payload['word_study'])
        study.assert_not_called()
        api_search.assert_called_once()

    @patch('walkasjesus_app.views.bible_study_view.search_result_word_study')
    @patch('walkasjesus_app.views.bible_study_view._api_bible_search_payload')
    def test_word_study_filters_languages_without_removing_translated_verses(self, api_search, study):
        api_search.return_value = {'data': {'total': 2, 'verses': [
            {'id': 'GEN.1.1', 'reference': 'Genesis 1:1', 'text': 'God'},
            {'id': 'JHN.3.16', 'reference': 'John 3:16', 'text': 'God'},
        ]}}
        study.return_value = {'candidates': []}
        for language, books in [(None, ['Genesis']), ('hebrew', ['Genesis']), ('greek', ['John']), ('both', ['Genesis', 'John'])]:
            with self.subTest(language=language):
                params = {'original_language': language} if language else {}
                response = self.get(query='God', **params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(json.loads(response.content)['results']), 2)
                self.assertEqual([item['book'] for item in study.call_args.args[0]], books)
