import json
import copy
from unittest.mock import Mock, patch

from bible_lib import BibleBooks
from bible_lib.bible_api.api_bible import ApiBible
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import translation

from walkasjesus_app.models.bible_books import BibleBooks as CanonicalBibleBooks
from walkasjesus_app.models.bibles import BibleTranslation, LocalOpenVertalingBible, LocalStatenvertalingBible
from walkasjesus_app.lib.strongs_service import (
    _normalize_strongs_base_code, _openvertaling_alignment_book, _openvertaling_gloss_reference,
    _original_display_glosses, _add_openvertaling_usage, english_alignment_payload, original_text_payload,
    localized_original_text_payload, strongs_word_detail, strongs_word_summary, strongs_occurrence_word_detail,
)
from walkasjesus_app.management.commands.build_openvertaling_usage import accepted_links
from walkasjesus_app.views.bible_study_view import (
    _api_bible_search_payload, _study_verse_text, _study_section_headings, _study_cross_references,
    _api_cross_reference_notes, BibleStudyWordAlignmentView,
)
from walkasjesus_app.views.user_preferences import ScripturaCommentaryProxyView


class OpenVertalingTest(SimpleTestCase):
    def test_usage_index_accepts_only_unambiguous_separate_reviewed_words(self):
        data = {'text': 'begin begin JAHWEH', 'links': [
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H7225'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H7225'], 'reviewstatus': 'automatisch_hoog_vertrouwen'},
            {'tekst': 'begin', 'voorkomen': 2, 'strongs': ['H7225'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 2, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'JAHWEH', 'voorkomen': 1, 'strongs': ['H3068'], 'reviewstatus': 'automatisch_hoog_vertrouwen'},
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H1234'], 'reviewstatus': 'niet_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': True, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin begin', 'voorkomen': 1, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 3, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H1234', 'H7225'], 'reviewstatus': 'handmatig_gecontroleerd'},
        ]}
        self.assertEqual(accepted_links(data, 'begin begin YHWH'), [('begin', 'H7225'), ('jahweh', 'H3068')])
        self.assertEqual(accepted_links(data, 'ander begin YHWH'), [])

    def test_usage_sources_are_separate_and_include_source_references(self):
        payload = localized_original_text_payload('Genesis', 1, 1, 'nl', 'hebrew')
        index, word = next((index, word) for index, word in enumerate(payload['words']) if any(
            candidate['strongs_number'] == 'H7225' for candidate in word['candidates']))
        candidate = next(candidate for candidate in word['candidates'] if candidate['strongs_number'] == 'H7225')
        self.assertTrue(any(item['label'] == 'eersteling' for item in candidate['local_usage']))
        firstfruits = next(item for item in candidate['openvertaling_usage'] if item['label'] == 'eerstelingen')
        self.assertIn('Lev.23:10', firstfruits['references'])
        self.assertNotIn('words', strongs_word_summary('H7225', 'nl'))
        lemma = strongs_word_detail('H7225', 'nl')
        self.assertTrue(lemma['words'][0]['candidates'][0]['openvertaling_usage'])
        root = next(item for item in lemma['words'][0]['candidates'][0]['root_words']
                    if item['strongs_number'] == 'H7218')
        self.assertTrue(root['transliteration'])
        self.assertTrue(root['pronunciation'])
        self.assertTrue(root['usage_outline'])
        self.assertTrue(root['local_usage'])
        self.assertTrue(root['openvertaling_usage'])
        occurrence = strongs_occurrence_word_detail('H7225', 'Genesis', 1, 1, index, 'nl')
        self.assertTrue(occurrence['words'][0]['candidates'][0]['openvertaling_usage'])

    def test_missing_usage_index_is_reported_without_mutating_payload(self):
        payload = {'words': [{'clickable': True, 'candidates': [{'strongs_number': 'H7225'}]}]}
        before = copy.deepcopy(payload)
        with patch('walkasjesus_app.lib.strongs_service._load_openvertaling_usage_index',
                   side_effect=OSError('missing')), self.assertLogs('walkasjesus_app.lib.strongs_service', level='ERROR'):
            result = _add_openvertaling_usage(payload)
        self.assertTrue(result['openvertaling_usage_unavailable'])
        self.assertEqual(payload, before)

    def test_contextual_glosses_and_hebrew_verb_agreement(self):
        for verse in (32, 33, 34):
            original = original_text_payload('Genesis', 29, verse)
            before = copy.deepcopy(original)
            for language in ('nl', 'en'):
                with self.subTest(verse=verse, language=language):
                    payload = _original_display_glosses(original, 'Genesis', 29, verse, language, 'english')
                    word = next(word for word in payload['words'] if any(
                        candidate['strongs_number'] == 'H2029' for candidate in word['candidates']))
                    parts = word['display_gloss_parts']
                    self.assertIn(('zwanger' if language == 'nl' else 'conceived', 'root'),
                                  [(part['text'], part['role']) for part in parts])
                    self.assertEqual(word['display_gloss_source'], 'OpenVertaling' if language == 'nl' else 'KJV')
                    called = next(word for word in payload['words'] if any(
                        candidate['strongs_number'] == 'H7121' for candidate in word['candidates']))
                    self.assertIn(('noemde' if language == 'nl' else 'called', 'root'),
                                  [(part['text'], part['role']) for part in called['display_gloss_parts']])
                    if verse == 32 and language == 'nl':
                        self.assertEqual(called['grammar'], 'Hc/Vqw3fs')
                        self.assertEqual(called['display_gloss_parts'], [
                            {'text': 'en', 'role': 'grammatical', 'inferred': True},
                            {'text': 'zij', 'role': 'grammatical', 'adjacent': True},
                            {'text': 'noemde', 'role': 'root'},
                        ])
                    if verse == 34 and language == 'nl':
                        self.assertEqual(called['grammar'], 'HVqp3ms')
                        self.assertEqual(called['display_gloss_parts'], [
                            {'text': 'noemde', 'role': 'root'}, {'text': 'zij', 'role': 'grammatical', 'adjacent': True},
                        ])
                        self.assertEqual(called['display_gloss_note'], 'masculine_singular_female_translation')
                    if verse == 34 and language == 'en':
                        again = next(item for item in payload['words'] if any(
                            candidate['strongs_number'] == 'H5750' for candidate in item['candidates']))
                        self.assertEqual(again['display_gloss_parts'], [{'text': 'again', 'role': 'root', 'realigned': True}])
            self.assertEqual(original, before)

    def test_contextual_gloss_references_use_dutch_numbering(self):
        self.assertEqual(_openvertaling_gloss_reference('Psalms', 34, 1, 'hebrew'), (34, 1))
        self.assertEqual(_openvertaling_gloss_reference('Hosea', 2, 3, 'hebrew'), (1, 12))
        self.assertIsNone(_openvertaling_gloss_reference('Hosea', 1, 12, 'english'))
        for book, chapter, verse, expected in [('Psalms', 34, 1, 'David'), ('Hosea', 2, 3, 'broers')]:
            with self.subTest(book=book):
                original = original_text_payload(book, chapter, verse, 'hebrew')
                payload = _original_display_glosses(original, book, chapter, verse, 'nl', 'hebrew')
                self.assertTrue(any(expected in [part['text'] for part in word.get('display_gloss_parts', [])]
                                    for word in payload['words']))

    def test_contextual_gloss_ignores_ambiguous_links_and_separated_pronouns(self):
        word = {
            'clickable': True, 'grammar': 'HVqp3ms', 'candidates': [{'strongs_number': 'H7121'}],
            'word_components': [{'role': 'root'}],
        }
        links = [{'tekst': 'noemde', 'voorkomen': 1, 'strongs': ['H7121'],
                  'reviewstatus': 'handmatig_gecontroleerd'}]
        data = {'1': {'1': {'text': 'noemde. zij', 'links': links}}}
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_gloss_reference', return_value=(1, 1)), \
             patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book', return_value=data):
            result = _original_display_glosses({'language_code': 'hbo', 'words': [word]},
                                               'Genesis', 1, 1, 'nl', 'english')
            self.assertEqual(result['words'][0]['display_gloss_parts'], [{'text': 'noemde', 'role': 'root'}])
            repeated = _original_display_glosses({'language_code': 'hbo', 'words': [word, copy.deepcopy(word)]},
                                                 'Genesis', 1, 1, 'nl', 'english')
            self.assertTrue(all('display_gloss_parts' not in item for item in repeated['words']))

    def test_inferred_subject_follows_a_linked_conjunction(self):
        word = {
            'clickable': True, 'grammar': 'Hc/Vqw3fs', 'context_gloss': 'and she called',
            'word_components': [
                {'strongs_number': 'H9001'}, {'analysis_origin': 'inferred', 'gloss': 'Verb person prefix'},
                {'role': 'root'},
            ],
        }
        with patch('walkasjesus_app.lib.strongs_service._tagged_run_assignments',
                   return_value=[(0, ['and', 'called'])]):
            result = _original_display_glosses({'language_code': 'hbo', 'words': [word]},
                                               'Genesis', 1, 1, 'en', 'english')
        self.assertEqual([part['text'] for part in result['words'][0]['display_gloss_parts']],
                         ['and', 'she', 'called'])

    def test_component_glosses_share_occurrence_translation(self):
        for verse, code, expected in [
            (33, 'H0559', [('H9001', ['en']), ('', ['zij']), ('H0559', ['zei'])]),
            (32, 'H7121', [('H9001', ['en']), ('', ['zij']), ('H7121H', ['noemde'])]),
            (32, 'H8034', [('H8034', ['naam']), ('H9023', ['zijn'])]),
            (34, 'H7121', [('H7121H', ['noemde']), ('H9014', [])]),
        ]:
            with self.subTest(verse=verse, code=code):
                original = original_text_payload('Genesis', 29, verse)
                before = copy.deepcopy(original)
                payload = _original_display_glosses(original, 'Genesis', 29, verse, 'nl', 'english')
                word = next(word for word in payload['words'] if any(
                    candidate['strongs_number'] == code for candidate in word['candidates']))
                self.assertEqual([
                    (part['strongs_number'], [gloss['text'] for gloss in part['display_gloss_parts']])
                    for part in word['word_components']
                ], expected)
                if verse == 34:
                    self.assertEqual([part['text'] for part in word['display_gloss_parts']], ['noemde', 'zij'])
                    self.assertEqual(word['display_gloss_note'], 'masculine_singular_female_translation')
                self.assertEqual(original, before)

    def test_contextual_gloss_colors_grammar_and_lexical_words(self):
        cases = [
            (29, 32, 'H8034', 'nl', [('zijn', 'grammatical'), ('naam', 'root')]),
            (29, 32, 'H0559', 'nl', [('zij', 'grammatical'), ('zei', 'root')]),
            (29, 32, 'H8034', 'en', [('his', 'grammatical'), ('name', 'root')]),
            (29, 32, 'H3068', 'en', [('the', 'grammatical'), ('Lord', 'root')]),
            (29, 32, 'H6040', 'en', [('upon', 'grammatical'), ('my', 'grammatical'), ('affliction', 'root')]),
            (1, 1, 'H7225', 'nl', [('In', 'grammatical'), ('het', 'grammatical'), ('begin', 'root')]),
            (1, 26, 'H6754', 'nl', [('Ons', 'grammatical'), ('beeld', 'root')]),
            (3, 6, 'H6529', 'nl', [('van', 'grammatical'), ('zijn', 'grammatical'), ('vrucht', 'root')]),
            (3, 6, 'H0376', 'en', [('unto', 'grammatical'), ('her', 'grammatical'), ('husband', 'root')]),
        ]
        for chapter, verse, code, language, expected in cases:
            with self.subTest(chapter=chapter, verse=verse, code=code, language=language):
                original = original_text_payload('Genesis', chapter, verse)
                payload = _original_display_glosses(original, 'Genesis', chapter, verse, language, 'english')
                word = next(word for word in payload['words'] if any(
                    candidate['strongs_number'] == code for candidate in word['candidates']))
                self.assertEqual([(part['text'], part['role']) for part in word['display_gloss_parts']], expected)
        original = original_text_payload('Genesis', 29, 32)
        english = _original_display_glosses(original, 'Genesis', 29, 32, 'en', 'english')
        self.assertTrue(any([(part['text'], part['role']) for part in word.get('display_gloss_parts', [])]
                            == [('therefore', 'grammatical')]
                            for word in english['words']))

    def test_possessive_inference_requires_evidence_and_respects_translation(self):
        word = {
            'clickable': True, 'candidates': [{'strongs_number': 'H8034'}],
            'word_components': [
                {'role': 'root', 'strongs_number': 'H8034'},
                {'role': 'suffix', 'morphology_code': 'Ps3m', 'gloss': 'his'},
            ],
        }
        links = [{'tekst': 'naam', 'voorkomen': 1, 'strongs': ['H8034'],
                  'reviewstatus': 'handmatig_gecontroleerd'}]
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_gloss_reference', return_value=(1, 1)), \
             patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book') as data, \
             patch('walkasjesus_app.lib.strongs_service._tagged_run_assignments') as kjv:
            data.return_value = {'1': {'1': {'text': 'naam', 'links': links}}}
            kjv.return_value = [(0, ['his', 'name'])]
            result = _original_display_glosses({'language_code': 'hbo', 'words': [word]},
                                               'Genesis', 1, 1, 'nl', 'english')
            self.assertEqual(result['words'][0]['display_gloss_parts'], [
                {'text': 'zijn', 'role': 'grammatical', 'inferred': True}, {'text': 'naam', 'role': 'root'},
            ])
            kjv.return_value = []
            without_evidence = _original_display_glosses({'language_code': 'hbo', 'words': [word]},
                                                         'Genesis', 1, 1, 'nl', 'english')
            self.assertEqual(without_evidence['words'][0]['display_gloss_parts'], [{'text': 'naam', 'role': 'root'}])
            data.return_value = {'1': {'1': {'text': 'haar naam', 'links': links}}}
            kjv.return_value = [(0, ['his', 'name'])]
            conflict = _original_display_glosses({'language_code': 'hbo', 'words': [word]},
                                                 'Genesis', 1, 1, 'nl', 'english')
            self.assertEqual(conflict['words'][0]['display_gloss_parts'], [{'text': 'naam', 'role': 'root'}])
            data.return_value = {'1': {'1': {'text': 'zijn naam', 'links': links + [
                {'tekst': 'zijn', 'voorkomen': 1, 'strongs': ['H8034'],
                 'reviewstatus': 'handmatig_gecontroleerd'},
            ]}}}
            linked = _original_display_glosses({'language_code': 'hbo', 'words': [word]},
                                               'Genesis', 1, 1, 'nl', 'english')
            self.assertEqual(linked['words'][0]['display_gloss_parts'], [
                {'text': 'zijn', 'role': 'grammatical'}, {'text': 'naam', 'role': 'root'},
            ])

    def test_import_contains_all_canonical_books_and_chapters(self):
        source = LocalOpenVertalingBible('openvertaling')
        books = source._load_payload(source.filename)['boeken']
        self.assertEqual(len(books), 66)
        for book in books:
            with self.subTest(book=book['slug']):
                name = source.BOOK_SLUGS[book['slug']]
                chapters = _openvertaling_alignment_book(name)
                self.assertEqual(set(chapters), {str(item['hoofdstuk']) for item in book['hoofdstukken']})
                self.assertTrue(all(verses for verses in chapters.values()))

    def test_imported_links_extend_psalm_and_shifted_hosea_without_network(self):
        bible = LocalOpenVertalingBible('openvertaling')
        for book, chapter, verse, source_reference, expected in [
            ('Psalms', 34, 1, (34, 1), ('David', 'H1732')),
            ('Hosea', 2, 3, (1, 12), ('broers', 'H251')),
        ]:
            with self.subTest(book=book), patch('requests.get', side_effect=AssertionError('No network')):
                text = _study_verse_text(bible, book, chapter, verse, 'hebrew')
                old = english_alignment_payload(book, chapter, verse, text, 'svv', False, 'hebrew')
                result = english_alignment_payload(
                    book, chapter, verse, text, 'svv', False, 'hebrew', source_reference,
                )
                self.assertGreater(result['aligned_count'], old['aligned_count'])
                token = next(token for token in result['tokens'] if token['text'] == expected[0])
                self.assertGreaterEqual(token['word_index'], 0)
                original = original_text_payload(book, chapter, verse, 'hebrew')['words'][token['word_index']]
                self.assertIn(expected[1], [_normalize_strongs_base_code(c['strongs_number'])
                                           for c in original['candidates']])
                self.assertEqual(''.join(token['text'] for token in result['tokens']), text)

    def test_upstream_divine_name_variant_preserves_local_text_and_links(self):
        bible = LocalOpenVertalingBible('openvertaling')
        text = _study_verse_text(bible, 'Psalms', 34, 2, 'hebrew')
        self.assertIn('YHWH', text)
        old = english_alignment_payload('Psalms', 34, 2, text, 'svv', False, 'hebrew')
        result = english_alignment_payload('Psalms', 34, 2, text, 'svv', False, 'hebrew', (34, 2))
        token = next(token for token in result['tokens'] if token['text'] == 'YHWH')
        self.assertGreaterEqual(token['word_index'], 0)
        self.assertGreater(result['aligned_count'], old['aligned_count'])
        self.assertEqual(''.join(token['text'] for token in result['tokens']), text)

    def test_alignment_rejects_mismatched_text_and_ambiguous_targets(self):
        cache.clear()
        original = {'words': [
            {'clickable': True, 'candidates': [{'strongs_number': 'H1'}]},
            {'clickable': True, 'candidates': [{'strongs_number': 'H2'}]},
            {'clickable': True, 'candidates': [{'strongs_number': 'H3'}]},
            {'clickable': True, 'candidates': [{'strongs_number': 'H3'}]},
        ]}
        links = [
            {'tekst': 'licht', 'voorkomen': 1, 'strongs': ['H1'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'licht', 'voorkomen': 1, 'strongs': ['H2'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'licht', 'voorkomen': 2, 'strongs': ['H3'], 'reviewstatus': 'handmatig_gecontroleerd'},
        ]
        with patch('walkasjesus_app.lib.strongs_service.original_text_payload', return_value=original), \
             patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                   return_value={'1': {'1': {'text': 'licht en licht', 'links': links}}}):
            payload = english_alignment_payload(
                'Genesis', 1, 1, 'licht en licht', allow_scoring=False, openvertaling_reference=(1, 1),
            )
            self.assertEqual(payload['aligned_count'], 0)
            mismatch = english_alignment_payload(
                'Genesis', 1, 1, 'ander licht en licht', allow_scoring=False, openvertaling_reference=(1, 1),
            )
            self.assertEqual(mismatch['aligned_count'], 0)

    def test_existing_alignment_wins_when_upstream_differs(self):
        cache.clear()
        original = {'words': [
            {'clickable': True, 'candidates': [{'strongs_number': 'H1'}]},
            {'clickable': True, 'candidates': [{'strongs_number': 'H2'}]},
        ]}
        with patch('walkasjesus_app.lib.strongs_service.original_text_payload', return_value=original), \
             patch('walkasjesus_app.lib.strongs_service._tagged_mapping', return_value=[0, -1]), \
             patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book', return_value={
                 '1': {'1': {'text': 'woord ander', 'links': [
                     {'tekst': 'woord', 'voorkomen': 1, 'strongs': ['H2'], 'reviewstatus': 'handmatig_gecontroleerd'},
                     {'tekst': 'ander', 'voorkomen': 1, 'strongs': ['H2'], 'reviewstatus': 'handmatig_gecontroleerd'},
                 ]}},
             }):
            result = english_alignment_payload(
                'Genesis', 1, 1, 'woord ander', 'svv', False, 'hebrew', (1, 1),
            )
        self.assertEqual([token['word_index'] for token in result['tokens'] if token['text'].strip()], [0, 1])

    def test_alignment_endpoint_uses_openvertaling_only_and_dutch_source_numbering(self):
        with patch('walkasjesus_app.views.bible_study_view.is_bible_id_visible_for_request', return_value=True), \
             patch('walkasjesus_app.views.bible_study_view.english_alignment_payload',
                   return_value={'tokens': [], 'aligned_count': 0}) as align:
            for bible_id in ('openvertaling', 'openvertaling-parafrase', 'svv-statenvertaling'):
                request = RequestFactory().post('/', {
                    'book': 'Hosea', 'chapter': '2', 'bible_id': bible_id,
                    'reference_system': 'hebrew', 'verses': json.dumps({'3': 'tekst'}),
                })
                response = BibleStudyWordAlignmentView.as_view()(request)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(align.call_args.kwargs['openvertaling_reference'],
                                 (1, 12) if bible_id == 'openvertaling' else None)
                self.assertEqual(align.call_args.kwargs['anchor_language'], 'nl')

    def test_headings_and_cross_references_use_local_metadata(self):
        for bible_id, title in [('openvertaling', 'De schepping van hemel en aarde'),
                                ('openvertaling-parafrase', 'Het begin')]:
            bible = BibleTranslation().get(bible_id)
            headings, warning = _study_section_headings(bible, 'Genesis', 1, [1, 2], 'english', None, None)
            self.assertEqual(headings[0]['title'], title)
            self.assertEqual(headings[0]['verse'], 1)
            self.assertEqual(warning, '')
            subset, _ = _study_section_headings(bible, 'Genesis', 1, [2], 'english', None, None)
            self.assertEqual(subset[0]['title'], title)
            self.assertEqual(subset[0]['verse'], 2)
            refs, warning = _study_cross_references(bible, 'Genesis', 1, [1], 'english')
            self.assertEqual(warning, '')
            self.assertIn({'label': 'Job 38:4', 'reference': 'Job.38:4',
                           'reference_system': 'hebrew'}, refs['1'])
            self.assertTrue(_study_section_headings(bible, 'Psalms', 3, [1], 'hebrew', None, None)[0])
            psalm_refs, warning = _study_cross_references(bible, 'Psalms', 3, [1], 'hebrew')
            self.assertEqual(warning, '')
            self.assertEqual(len(psalm_refs['1']), 4)
            self.assertTrue(all(item['reference'] is None for item in psalm_refs['1']))
        refs, _ = _study_cross_references(
            BibleTranslation().get('openvertaling'), 'Daniel', 7, [25], 'english',
        )
        self.assertIn({'label': '1 Makkabeeën 1:46', 'reference': None,
                       'reference_system': 'hebrew'}, refs['25'])

    def test_psalm_34_and_dutch_chapter_numbers_are_readable_in_both_editions(self):
        for bible_id in LocalOpenVertalingBible.EDITIONS:
            bible = BibleTranslation().get(bible_id)
            for verse in range(1, 24):
                with self.subTest(bible_id=bible_id, verse=verse):
                    text = _study_verse_text(bible, 'Psalms', 34, verse, 'hebrew')
                    self.assertTrue(text)
                    self.assertEqual(text, bible.verses(BibleBooks.Psalms, 34, verse, 34, verse))
            for book, chapter, verse, source_chapter, source_verse in [
                ('Hosea', 2, 3, 1, 12), ('Joel', 3, 1, 2, 28), ('Malachi', 3, 19, 4, 1),
            ]:
                text = _study_verse_text(bible, book, chapter, verse, 'hebrew')
                self.assertTrue(text)
                self.assertEqual(text, bible.verses(
                    BibleBooks[book], source_chapter, source_verse, source_chapter, source_verse))

    def test_statenvertaling_shares_only_the_linked_openvertaling_metadata(self):
        bible = BibleTranslation().get('openvertaling')
        sv = LocalStatenvertalingBible('svv-statenvertaling')
        with patch('requests.get', side_effect=AssertionError('No API calls')):
            expected, _ = _study_cross_references(bible, 'Psalms', 34, range(1, 24), 'hebrew')
            actual, warning = _study_cross_references(sv, 'Psalms', 34, range(1, 24), 'hebrew')
            self.assertTrue(actual)
            self.assertEqual((actual, warning), (expected, ''))
            self.assertEqual(actual['1'][0]['reference'], '1Sa.21:14')
            self.assertEqual(_study_verse_text(sv, 'Psalms', 34, 1, 'hebrew'),
                             sv.psalm_study_verse(34, 1))
            other = Mock()
            other.name = 'Other local translation'
            other.abbreviation = 'OTHER'
            self.assertEqual(_study_cross_references(other, 'Genesis', 1, [1], 'english'), ({}, ''))

    def test_statenvertaling_storage_verses_use_dutch_metadata_labels(self):
        def metadata(book, chapter):
            return [{'vers': 12 if chapter == 1 else 1, 'verwijzingen': [
                {'boek': 'genesis', 'hoofdstuk': 1, 'vers': chapter, 'tekst': f'Genesis 1:{chapter}'},
            ]}]
        sv = LocalStatenvertalingBible('svv-statenvertaling')
        with patch.object(LocalOpenVertalingBible, 'chapter_metadata', side_effect=metadata):
            for verse, system in [(3, 'hebrew'), (1, 'english')]:
                refs, warning = _study_cross_references(sv, 'Hosea', 2, [verse], system)
                self.assertEqual(warning, '')
                self.assertEqual(refs[str(verse)][0]['reference'], 'Gen.1:1')

    def test_local_reference_ranges_and_dutch_target_numbering(self):
        bible = BibleTranslation().get('openvertaling')
        with patch.object(LocalOpenVertalingBible, 'chapter_metadata', return_value=[
            {'vers': 1, 'verwijzingen': [
                {'boek': 'psalmen', 'hoofdstuk': 34, 'vers': 13, 'tot': 17, 'tekst': 'Psalmen 34:13-17'},
                {'boek': 'hosea', 'hoofdstuk': 1, 'vers': 12, 'tekst': 'Hosea 1:12'},
            ]},
        ]):
            refs, warning = _study_cross_references(bible, 'Genesis', 1, [1], 'hebrew')
        self.assertEqual(warning, '')
        self.assertEqual([item['reference'] for item in refs['1']], ['Psa.34:13-17', 'Hos.2:3'])
        self.assertTrue(all(item['reference_system'] == 'hebrew' for item in refs['1']))

    def test_missing_shared_metadata_warns_without_changing_statenvertaling_text(self):
        sv = LocalStatenvertalingBible('svv-statenvertaling')
        with patch.object(LocalOpenVertalingBible, 'chapter_metadata', side_effect=OSError('Missing source')):
            with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
                refs, warning = _study_cross_references(sv, 'Genesis', 1, [1], 'hebrew')
            self.assertEqual(refs, {})
            self.assertTrue(warning)
            self.assertTrue(_study_verse_text(sv, 'Genesis', 1, 1, 'hebrew'))

    def test_commentary_is_dutch_only_and_contains_notes_not_paraphrase(self):
        request = RequestFactory().get('/', {'source': 'openvertaling-notes', 'book': 'Genesis', 'chapter': '1'})
        with patch('requests.get', side_effect=AssertionError('No network')):
            with translation.override('nl'):
                response = ScripturaCommentaryProxyView.as_view()(request)
                self.assertEqual(response.status_code, 200)
                self.assertIn('Van de tijd van de schepping', json.loads(response.content)['1'])
            with translation.override('en'):
                self.assertEqual(ScripturaCommentaryProxyView.as_view()(request).status_code, 404)

    def test_numbered_commentary_books_and_invalid_chapters(self):
        with translation.override('nl'):
            for book in ('1 Kings', '1 John'):
                request = RequestFactory().get('/', {
                    'source': 'openvertaling-notes', 'book': book, 'chapter': '1',
                })
                response = ScripturaCommentaryProxyView.as_view()(request)
                self.assertEqual(response.status_code, 200, book)
                self.assertTrue(json.loads(response.content))
            for chapter in ('bad', '0', '999'):
                request = RequestFactory().get('/', {
                    'source': 'openvertaling-notes', 'book': 'Genesis', 'chapter': chapter,
                })
                self.assertIn(ScripturaCommentaryProxyView.as_view()(request).status_code, (400, 404))

    def test_commentary_escapes_source_text_and_reports_load_errors(self):
        request = RequestFactory().get('/', {
            'source': 'openvertaling-notes', 'book': 'Genesis', 'chapter': '1',
        })
        with translation.override('nl'):
            with patch.object(LocalOpenVertalingBible, 'chapter_metadata', return_value=[
                {'vers': 1, 'kanttekeningen': [{'markering': '<1>', 'tekst': '<script>bad()</script>'}]},
            ]):
                payload = json.loads(ScripturaCommentaryProxyView.as_view()(request).content)
                self.assertIn('&lt;script&gt;', payload['1'])
                self.assertNotIn('<script>', payload['1'])
            with patch.object(LocalOpenVertalingBible, 'chapter_metadata', side_effect=OSError('Missing source')):
                with self.assertLogs('walkasjesus_app.views.user_preferences', level='ERROR'):
                    response = ScripturaCommentaryProxyView.as_view()(request)
                self.assertEqual(response.status_code, 503)
                self.assertIn('error', json.loads(response.content))

    def test_both_editions_are_registered_and_read_locally(self):
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No API calls')):
            for bible_id in LocalOpenVertalingBible.EDITIONS:
                with self.subTest(bible_id=bible_id):
                    bible = BibleTranslation().get(bible_id)
                    self.assertIsInstance(bible, LocalOpenVertalingBible)
                    self.assertEqual(bible.language, 'nl')
                    self.assertIn('CC0 1.0 (publiek domein)', bible.copyright)
                    text = bible.verses(BibleBooks.Genesis, 1, 1, 1, 1)
                    self.assertIn('God', text)
                    self.assertNotIn('{', text)
                    self.assertEqual(_study_verse_text(bible, 'Genesis', 1, 1, 'english'), text)
            self.assertNotEqual(
                BibleTranslation().get('openvertaling').verses(BibleBooks.Genesis, 1, 1, 1, 1),
                BibleTranslation().get('openvertaling-parafrase').verses(BibleBooks.Genesis, 1, 1, 1, 1),
            )

    def test_ranges_and_all_books_are_available(self):
        for bible_id in LocalOpenVertalingBible.EDITIONS:
            with self.subTest(bible_id=bible_id):
                bible = BibleTranslation().get(bible_id)
                rows = list(bible.iter_verses())
                self.assertEqual({row[0] for row in rows}, {book.name for book in CanonicalBibleBooks})
                self.assertGreater(len(rows), 31000)
                self.assertTrue(bible.verses(BibleBooks.Revelation, 22, 21, 22, 21))
                text = bible.verses(BibleBooks.Genesis, 1, 31, 2, 1)
                self.assertTrue(text.startswith('1:31 '))
                self.assertIn('\n2:1 ', text)
                self.assertEqual(bible.verses(BibleBooks.Genesis, 1, 999, 1, 999), '')

    @override_settings(DISABLE_CACHE_FOR_DEBUG=True)
    def test_search_uses_each_local_edition_without_network(self):
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No API calls')):
            for bible_id in LocalOpenVertalingBible.EDITIONS:
                bible = BibleTranslation().get(bible_id)
                payload = _api_bible_search_payload(
                    bible_id, 'God', 5, search_range='GEN.1', bible=bible,
                )['data']
                self.assertGreater(payload['total'], 0)
                self.assertLessEqual(len(payload['verses']), 5)
                self.assertTrue(all(item['id'].startswith('GEN.1.') for item in payload['verses']))


@override_settings(DISABLE_CACHE_FOR_DEBUG=False)
class ApiCrossReferenceTest(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.bible = ApiBible(api_key='test', bible_id='test-cross-references')
        self.bible.name = 'Herziene Statenvertaling'
        self.bible.client.cache = Mock()
        self.bible.client.cache.get_value.return_value = None
        self.bible.client.cache.expires_at.return_value = None
        self.network = patch('walkasjesus_app.views.bible_study_view.requests.get')
        self.get = self.network.start()
        self.addCleanup(self.network.stop)

    def note(self, target='JOB.38.4', origin='GEN.1.1', style='x'):
        return {'name': 'note', 'attrs': {'style': style, 'verseId': origin}, 'items': [
            {'name': 'ref', 'attrs': {'id': target}, 'items': [{'type': 'text', 'text': 'Job 38:4'}]},
        ]}

    def response(self, content):
        self.get.return_value = Mock(status_code=200, text=json.dumps({'data': {'content': content}}))

    def test_requested_passage_is_bounded_and_empty_notes_are_cached(self):
        self.response([])
        request = RequestFactory().get('/')
        with patch.dict('os.environ', {'BIBLE_API_OFFLINE': '0'}), \
                patch('walkasjesus_app.views.bible_study_view.consume_bible_api_quota') as quota:
            for _ in range(2):
                self.assertEqual(_study_cross_references(
                    self.bible, 'Genesis', 1, [1, 2], 'hebrew', request, 'verses_api'), ({}, ''))
            quota.assert_called_once_with(request, self.bible, 'verses_api')
        self.get.assert_called_once()
        self.assertIn('/passages/GEN.1.1-GEN.1.2?', self.get.call_args.args[0])
        self.assertIn('content-type=json&include-notes=true', self.get.call_args.args[0])
        self.assertIn('include-titles=true', self.get.call_args.args[0])
        self.assertNotIn('/chapters/', self.get.call_args.args[0])
        self.bible.client.cache.set_value.assert_called_once()

    def test_structured_references_including_footnotes_follow_edition_numbering(self):
        content = [self.note(), self.note('PSA.3.1'), self.note('ISA.8.12', style='f')]
        notes = _api_cross_reference_notes(self.bible, content)[('GEN', 1, 1)]
        self.assertEqual(len(notes), 3)
        self.assertEqual(notes[2]['reference'], 'Isa.8:12')
        self.assertEqual(notes[1]['reference'], 'Psa.3:1')
        self.bible.name = 'King James Version'
        notes = _api_cross_reference_notes(self.bible, content)[('GEN', 1, 1)]
        self.assertEqual(notes[1]['reference'], 'Psa.3:2')
        self.assertEqual(notes[1]['reference_system'], 'hebrew')
        range_note = self.note('JOB.38.4-JOB.38.7')
        self.assertEqual(_api_cross_reference_notes(self.bible, [range_note])[('GEN', 1, 1)][0]['reference'],
                         'Job.38:4-7')

    def test_naardense_citations_use_paragraph_verse_context(self):
        self.bible.name = 'Naardense Bijbel 2024'
        content = [
            {'name': 'para', 'attrs': {'style': 'q', 'vid': '1PE 3:12'}, 'items': [
                {'name': 'char', 'attrs': {'style': 'rq'}, 'items': [
                    {'name': 'ref', 'attrs': {'id': 'PSA.34.13-PSA.34.17'},
                     'items': [{'text': 'Ps. 34,13-17'}]},
                ]},
            ]},
            {'name': 'para', 'attrs': {'style': 'q', 'vid': '1PE 3:14'}, 'items': [
                {'name': 'char', 'attrs': {'style': 'rq'}, 'items': [
                    {'name': 'ref', 'attrs': {'id': 'ISA.8.12'}, 'items': [{'text': 'Jes. 8,12'}]},
                ]},
            ]},
        ]
        self.response(content)
        with patch.dict('os.environ', {'BIBLE_API_OFFLINE': '0'}):
            references, warning = _study_cross_references(
                self.bible, 'PeterFirstBook', 3, [12, 13, 14], 'hebrew')
        self.assertEqual(warning, '')
        self.assertEqual(set(references), {'12', '14'})
        self.assertEqual(references['12'][0]['reference'], 'Psa.34:13-17')
        self.assertEqual(references['14'][0]['reference'], 'Isa.8:12')

    def test_inline_references_keep_sibling_verse_context_and_ignore_plain_footnotes(self):
        content = [{'name': 'para', 'items': [
            {'name': 'verse', 'attrs': {'sid': 'GEN 1:1'}, 'items': []},
            {'name': 'ref', 'attrs': {'id': 'JOB.38.4'}, 'items': [{'text': 'Job 38:4'}]},
            {'name': 'verse', 'attrs': {'sid': 'GEN 1:2'}, 'items': []},
            {'name': 'char', 'items': [
                {'name': 'ref', 'attrs': {'id': 'ISA.8.12'}, 'items': [{'text': 'Isaiah 8:12'}]},
            ]},
            {'name': 'note', 'attrs': {'style': 'f', 'verseId': 'GEN.1.2'},
             'items': [{'text': 'An ordinary explanatory footnote.'}]},
            self.note('PSA.3.1', 'GEN.1.1', style='f'),
            {'name': 'ref', 'attrs': {'id': 'PSA.23.1'}, 'items': [{'text': 'Psalm 23:1'}]},
        ]}]
        notes = _api_cross_reference_notes(self.bible, content)
        self.assertEqual(set(notes), {('GEN', 1, 1), ('GEN', 1, 2)})
        self.assertEqual(notes[('GEN', 1, 1)][0]['reference'], 'Job.38:4')
        self.assertEqual(notes[('GEN', 1, 2)][0]['reference'], 'Isa.8:12')
        self.assertEqual(len(notes[('GEN', 1, 1)]), 2)
        self.assertEqual(len(notes[('GEN', 1, 2)]), 2)
        self.assertEqual(notes[('GEN', 1, 2)][1]['reference'], 'Psa.23:1')
        with self.assertRaisesRegex(ValueError, 'Missing cross-reference origin'):
            _api_cross_reference_notes(self.bible, [
                {'name': 'ref', 'attrs': {'id': 'JOB.38.4'}, 'items': [{'text': 'Job 38:4'}]},
            ])

    def test_book_labels_follow_ui_language_without_another_api_call(self):
        raw = json.dumps({'data': {'content': [self.note('PSA.33.6')]}})
        self.bible.client.cache.get_value.return_value = raw
        with translation.override('en'):
            references, _ = _study_cross_references(self.bible, 'Genesis', 1, [1], 'hebrew')
            self.assertEqual(references['1'][0]['label'], 'Psalms 33:6')
        with translation.override('nl'):
            references, _ = _study_cross_references(self.bible, 'Genesis', 1, [1], 'hebrew')
            self.assertEqual(references['1'][0]['label'], 'Psalmen 33:6')
        self.get.assert_not_called()

    def test_unverified_or_unstructured_targets_remain_visible_without_guessing(self):
        self.bible.name = 'Unknown translation'
        notes = _api_cross_reference_notes(self.bible, [self.note('PSA.3.1')])[('GEN', 1, 1)]
        self.assertIsNone(notes[0]['reference'])
        note = {'name': 'note', 'attrs': {'style': 'x', 'verseId': 'GEN.1.1'}, 'items': [
            {'name': 'char', 'attrs': {'style': 'xt'}, 'items': [{'text': 'Unstructured reference'}]},
        ]}
        notes = _api_cross_reference_notes(self.bible, [note])[('GEN', 1, 1)]
        self.assertEqual(notes[0]['label'], 'Unstructured reference')
        self.assertIsNone(notes[0]['reference'])

    def test_split_single_chapter_reference_uses_the_visible_book_not_the_invalid_id(self):
        def note(prefix, target, text):
            return {'name': 'note', 'attrs': {'style': 'x', 'verseId': '1JN.2.7'}, 'items': [
                {'name': 'char', 'attrs': {'style': 'xt'}, 'items': [
                    {'type': 'text', 'text': prefix},
                    {'name': 'ref', 'attrs': {'id': target}, 'items': [{'text': text}]},
                ]},
            ]}
        with translation.override('nl'):
            notes = _api_cross_reference_notes(self.bible, [
                note('2 Joh. vs. ', '1JN.5', '5'),
                note('2 Joh. vs. ', '1JN.6', '5'),
                note('Onbekend ', 'BAD.5', '5'),
                note('3 Joh. vs. ', '1JN.8', '8'),
                note('2 Joh. vs. ', '1JN.14', '14'),
            ])[('1JN', 2, 7)]
        self.assertEqual(notes[0], {'label': '2 Johannes 1:5', 'reference': '2Jn.1:5',
                                    'reference_system': 'hebrew'})
        self.assertEqual(notes[1]['label'], '2 Joh. vs. 5')
        self.assertIsNone(notes[1]['reference'])
        self.assertEqual(notes[2]['label'], 'Onbekend 5')
        self.assertIsNone(notes[2]['reference'])
        self.assertEqual(notes[3]['reference'], '3Jn.1:8')
        self.assertEqual(notes[4]['label'], '2 Joh. vs. 14')
        self.assertIsNone(notes[4]['reference'])

    def test_metadata_errors_are_visible_not_cached_and_retryable(self):
        self.response('Invalid JSON content format')
        with patch.dict('os.environ', {'BIBLE_API_OFFLINE': '0'}):
            with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
                references, warning = _study_cross_references(self.bible, 'Genesis', 1, [1], 'hebrew')
            self.assertEqual(references, {})
            self.assertTrue(warning)
            self.bible.client.cache.set_value.assert_not_called()
            self.response([self.note()])
            references, warning = _study_cross_references(self.bible, 'Genesis', 1, [1], 'hebrew')
        self.assertEqual(warning, '')
        self.assertEqual(references['1'][0]['reference'], 'Job.38:4')
        self.assertEqual(self.get.call_count, 2)

    @override_settings(BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID={'test-cross-references': 5})
    def test_license_limit_and_offline_mode_prevent_network_requests(self):
        with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
            references, warning = _study_cross_references(self.bible, 'Genesis', 1, range(1, 7), 'hebrew')
        self.assertTrue(warning)
        with patch.dict('os.environ', {'BIBLE_API_OFFLINE': '1'}):
            with self.assertLogs('walkasjesus_app.views.bible_study_view', level='ERROR'):
                references, warning = _study_cross_references(self.bible, 'Genesis', 1, [1], 'hebrew')
        self.assertTrue(warning)
        self.get.assert_not_called()
