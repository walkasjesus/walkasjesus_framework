import json
import copy
import gzip
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bible_lib import BibleBooks
from bible_lib.bible_api.api_bible import ApiBible
from django.core.cache import cache
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import translation

from walkasjesus_app.models.bible_books import BibleBooks as CanonicalBibleBooks
from walkasjesus_app.models.bibles import BibleTranslation, LocalOpenVertalingBible, LocalStatenvertalingBible
from walkasjesus_app.lib.strongs_service import (
    _normalize_strongs_base_code, _openvertaling_alignment_book, _openvertaling_gloss_reference,
    _original_display_glosses, _add_openvertaling_usage, english_alignment_payload, original_text_payload,
    original_text_preview_payload,
    localized_original_text_payload, strongs_word_detail, strongs_word_summary, strongs_occurrence_word_detail,
    _stepbible_occurrence_index, _stepbible_occurrence_totals, _load_openvertaling_usage_index, ground_text_occurrences,
    _stepbible_usage_index,
    _openvertaling_mapping, _WORD_SPLIT_RE, translation_strongs_marker_tokens, _parse_hebrew_word_components,
    _reconcile_tagged_segments, _tagged_segments, _tagged_usage_index,
)
from walkasjesus_app.management.commands.build_tagged_strongs_index import Command as BuildTaggedStrongsIndex
from walkasjesus_app.management.commands.build_openvertaling_usage import accepted_links
from walkasjesus_app.views.bible_study_view import (
    _api_bible_search_payload, _study_verse_text, _study_section_headings, _study_cross_references,
    _api_cross_reference_notes, BibleStudyWordAlignmentView,
)
from walkasjesus_app.views.user_preferences import ScripturaCommentaryProxyView


class OpenVertalingTest(SimpleTestCase):
    def test_original_preview_matches_full_text_and_source(self):
        for book, chapter, verse, system in (
            ('Genesis', 1, 1, 'hebrew'),
            ('Psalms', 30, 1, 'hebrew'),
            ('Psalms', 30, 1, 'english'),
            ('John', 1, 1, 'hebrew'),
        ):
            with self.subTest(book=book, chapter=chapter, verse=verse, system=system):
                preview = original_text_preview_payload(book, chapter, verse, system)
                full = original_text_payload(book, chapter, verse, system)
                self.assertEqual(preview['language_code'], full['language_code'])
                self.assertEqual(preview['source_bible_name'], full['source_bible_name'])
                self.assertEqual(
                    [word['sentence_text'] for word in preview['words']],
                    [word['sentence_text'] for word in full['words']],
                )

    @patch('walkasjesus_app.lib.strongs_service._stepbible_rows_for_verse', return_value=[])
    @patch('walkasjesus_app.lib.strongs_service.BibleTranslation')
    def test_original_preview_respects_missing_row_fallback(self, translations, rows):
        bible = SimpleNamespace(name='Original', verses=Mock(return_value='λόγος, θεός'))
        translations.return_value.get.return_value = bible
        preview = original_text_preview_payload('John', 1, 1, 'english')
        self.assertEqual([word['text'] for word in preview['words']], ['λόγος', ',', 'θεός'])
        bible.verses.assert_called_once()
        bible.verses.reset_mock()
        preview = original_text_preview_payload('Psalms', 30, 1, 'hebrew')
        self.assertEqual(preview['words'], [])
        bible.verses.assert_not_called()

    @override_settings(CACHES={'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'step-index-cache-tests',
    }})
    def test_step_indexes_are_reused_and_invalidated_when_source_changes(self):
        self.addCleanup(_stepbible_usage_index.cache_clear)
        self.addCleanup(_stepbible_occurrence_totals.cache_clear)
        _stepbible_usage_index.cache_clear()
        _stepbible_occurrence_totals.cache_clear()
        cache.clear()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_dir = root / 'Translators Amalgamated OT+NT'
            source_dir.mkdir()
            source = source_dir / 'test.txt'
            source.write_text('Gen.1.1#1=word\tH1\n', encoding='utf-8')
            with patch('walkasjesus_app.lib.strongs_service._stepbible_root', return_value=root), \
                 patch('walkasjesus_app.lib.strongs_service._STEPBIBLE_OT_FILES', {'Genesis': 'test.txt'}), \
                 patch('walkasjesus_app.lib.strongs_service._stepbible_occurrence_index',
                       return_value={'H1': {'Gen.1.1': 2}}) as occurrences:
                first = _stepbible_usage_index('hebrew')
                self.assertEqual(first['exact']['H1'], ['Gen.1:1'])
                self.assertEqual(_stepbible_occurrence_totals('hebrew')['H1']['count'], 2)
                _stepbible_usage_index.cache_clear()
                _stepbible_occurrence_totals.cache_clear()
                with patch.object(Path, 'open', side_effect=AssertionError('source was reread')):
                    self.assertEqual(_stepbible_usage_index('hebrew'), first)
                    self.assertEqual(_stepbible_occurrence_totals('hebrew')['H1']['count'], 2)
                occurrences.assert_called_once()
                source.write_text('Gen.1.2#1=word\tH2\n', encoding='utf-8')
                _stepbible_usage_index.cache_clear()
                _stepbible_occurrence_totals.cache_clear()
                self.assertEqual(_stepbible_usage_index('hebrew')['exact']['H2'], ['Gen.1:2'])
                _stepbible_occurrence_totals('hebrew')
                self.assertEqual(occurrences.call_count, 2)

    def test_ground_count_label_translates_with_placeholders(self):
        template = Template('{% load i18n %}{% trans "in __VERSES__ verses" %}')
        with translation.override('nl'):
            self.assertEqual(template.render(Context()), 'in __VERSES__ verzen')
        with translation.override('en'):
            self.assertEqual(template.render(Context()), 'in __VERSES__ verses')

    def test_inferred_marker_explanation_is_translated(self):
        template = Template(
            '{% load i18n %}{% trans "Word link derived from another translation; not a verified source link." %}'
        )
        with translation.override('nl'):
            self.assertEqual(template.render(Context()),
                             'Woordkoppeling afgeleid van een andere vertaling; geen gecontroleerde bronkoppeling.')

    def test_usage_index_accepts_only_unambiguous_separate_reviewed_words(self):
        data = {'text': 'begin begin JAHWEH', 'links': [
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H7225'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H7225'], 'reviewstatus': 'automatisch_hoog_vertrouwen'},
            {'tekst': 'begin', 'voorkomen': 2, 'strongs': ['H7225'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 2, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'JAHWEH', 'voorkomen': 1, 'strongs': ['H3068'], 'reviewstatus': 'automatisch_hoog_vertrouwen'},
            {'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H1234'], 'reviewstatus': 'niet_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': True, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'begin', 'voorkomen': 3, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
        ]}
        self.assertEqual(accepted_links(data, 'begin begin YHWH'), [('begin', 'H7225'), ('yhwh', 'H3068')])
        self.assertEqual(accepted_links(data, 'ander begin YHWH'), [])

    def test_usage_index_includes_unambiguous_phrases_and_multiple_codes(self):
        data = {'text': 'Daar zij licht en daar zij leven', 'links': [
            {'tekst': 'Daar zij', 'voorkomen': 1, 'strongs': ['H1961'],
             'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'daar zij', 'voorkomen': 2, 'strongs': ['H1961', 'H1234'],
             'reviewstatus': 'automatisch_hoog_vertrouwen'},
            {'tekst': '', 'voorkomen': 1, 'strongs': ['H853'],
             'reviewstatus': 'handmatig_gecontroleerd'},
        ]}
        self.assertEqual(accepted_links(data, data['text']),
                         [('daar zij', 'H1961'), ('daar zij', 'H1234'), ('daar zij', 'H1961')])
        self.assertEqual(accepted_links(data, 'Daar zij licht en ander leven'), [])
        self.assertEqual(accepted_links({**data, 'text': 'Daar, zij licht'}, 'Daar, zij licht'), [])

    def test_usage_index_recovers_unique_words_but_not_ambiguous_repetitions(self):
        data = {'text': 'Het begin van de weg was goed en begin',
                'links': [{'tekst': 'begin', 'voorkomen': 1, 'strongs': ['H7225'],
                           'reviewstatus': 'handmatig_gecontroleerd'},
                          {'tekst': 'weg', 'voorkomen': 1, 'strongs': ['H1870'],
                           'reviewstatus': 'handmatig_gecontroleerd'}]}
        self.assertEqual(accepted_links(data, 'Het begin van de weg [was] goed en begin'),
                         [('begin', 'H7225'), ('weg', 'H1870')])
        self.assertEqual(accepted_links(data, 'Het begin van de weg was anders en begin'),
                         [('weg', 'H1870')])

    def test_published_concordance_includes_source_phrases_and_multiple_codes(self):
        index = _load_openvertaling_usage_index()
        self.assertTrue(any(label == 'daar zij' and 'Gen.1:3' in refs
                            for label, _, refs in index['H1961']))
        for code in ('H5921', 'H6440'):
            self.assertTrue(any(label == 'op' and 'Gen.1:2' in refs
                                for label, _, refs in index[code]))

    def test_strongs_markers_use_original_translation_links(self):
        open_bible = LocalOpenVertalingBible('openvertaling')
        text = open_bible.verses(BibleBooks.Genesis, 1, 1, 1, 1)
        parts = translation_strongs_marker_tokens('Genesis', 1, 1, text, 'H7225', 'openvertaling', (1, 1))
        self.assertEqual(''.join(part['text'] for part in parts), text)
        self.assertEqual([part['text'] for part in parts if part['marked']], ['begin'])

        sv = LocalStatenvertalingBible('svv-statenvertaling')
        text = sv.verses(BibleBooks.Genesis, 1, 1, 1, 1)
        parts = translation_strongs_marker_tokens('Genesis', 1, 1, text, 'H7225', 'svv', (1, 1))
        self.assertEqual(''.join(part['text'] for part in parts), text)
        self.assertEqual([part['text'] for part in parts if part['marked']], ['beginne'])
        self.assertEqual(translation_strongs_marker_tokens(
            'Genesis', 1, 1, text.replace('beginne', 'ander'), 'H7225', 'svv', (1, 1)), [])

    def test_svv_function_word_tags_follow_complete_reviewed_links(self):
        data = {
            'text': 'Bekeer u tot Mij maar zij keerde zich niet hij wederuitkeren zal de roof',
            'links': [
                {'tekst': 'Bekeer', 'voorkomen': 1, 'strongs': ['H7725'],
                 'reviewstatus': 'handmatig_gecontroleerd'},
                {'tekst': 'keerde', 'voorkomen': 1, 'strongs': ['H7725'],
                 'reviewstatus': 'handmatig_gecontroleerd'},
                {'tekst': 'wederuitkeren', 'voorkomen': 1, 'strongs': ['H7725'],
                 'reviewstatus': 'handmatig_gecontroleerd'},
            ],
        }
        segments = [
            ['', ['Bekeer']], ['H7725', ['u']], ['', ['tot', 'Mij', 'maar', 'zij', 'keerde']],
            ['H7725', ['zich']], ['', ['niet', 'hij', 'wederuitkeren']], ['H7725', ['zal']],
            ['', ['de', 'roof']],
        ]
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                   return_value={'1': {'1': data}}):
            corrected = _reconcile_tagged_segments('svv', 'Genesis', 1, 1, segments)

        h7725_words = [words for codes, words in corrected if 'H7725' in codes.split()]
        self.assertEqual(h7725_words, [['Bekeer'], ['keerde'], ['wederuitkeren']])

    def test_svv_function_word_tags_are_not_reconciled_without_reviewed_anchors(self):
        data = {
            'text': 'Bekeer u en keer terug',
            'links': [{'tekst': 'Bekeer', 'voorkomen': 1, 'strongs': ['H7725'],
                       'reviewstatus': 'onbekend'}],
        }
        segments = [['', ['Bekeer']], ['H7725', ['u']], ['', ['en', 'keer']], ['H7725', ['terug']]]
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                   return_value={'1': {'1': data}}):
            corrected = _reconcile_tagged_segments('svv', 'Genesis', 1, 1, segments)
        self.assertEqual(corrected, segments)

    def test_svv_separable_particle_tag_is_merged_with_same_code_verb(self):
        data = {'text': 'keer van achter hem af', 'links': []}
        segments = [['H7725', ['keer']], ['', ['van', 'achter', 'hem']], ['H7725', ['af']]]
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                   return_value={'1': {'1': data}}):
            corrected = _reconcile_tagged_segments('svv', 'Genesis', 1, 1, segments)
        h7725_words = [words for codes, words in corrected if 'H7725' in codes.split()]
        self.assertEqual(h7725_words, [['keer']])

    def test_svv_known_h7725_function_word_tags_follow_mapped_reviewed_links(self):
        samples = (
            ('ChroniclesSecondBook', 30, 6, {'bekeert', 'keren'}),
            ('Jeremiah', 3, 7, {'Bekeer', 'bekeerde'}),
            ('Joshua', 7, 26, {'keerde'}),
            ('Leviticus', 6, 4, {'wederuitkeren'}),
            ('KingsSecondBook', 17, 13, {'Bekeert'}),
            ('Ezekiel', 33, 11, {'bekere', 'Bekeert', 'bekeert'}),
            ('Isaiah', 9, 13, {'keert'}),
            ('Isaiah', 9, 17, {'keert'}),
            ('Isaiah', 9, 21, {'keert'}),
            ('Psalms', 74, 11, {'trekt'}),
            ('Psalms', 132, 10, {'Weer'}),
            ('Jeremiah', 40, 5, {'wederkeren', 'keer'}),
            ('Ruth', 4, 3, {'wedergekomen'}),
            ('SamuelFirstBook', 24, 1, {'wedergekeerd'}),
            ('Jeremiah', 43, 5, {'wedergekeerd'}),
            ('Psalms', 81, 14, {'gewend'}),
            ('ChroniclesSecondBook', 34, 16, {'weder'}),
        )
        for book, chapter, verse, expected in samples:
            with self.subTest(reference=(book, chapter, verse)):
                segments = _tagged_segments('svv', book, chapter, verse)
                labels = {
                    ' '.join(words) for codes, words in segments
                    if 'H7725' in codes.split()
                }
                self.assertEqual(labels, expected)

    def test_svv_local_usage_rebuild_applies_reviewed_word_alignment(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            source_root = root / 'svv'
            source_root.mkdir()
            with gzip.open(source_root / 'Genesis.json.gz', 'wt', encoding='utf-8') as handle:
                json.dump({
                    'book': 'Genesis',
                    'chapters': {'1': {'1': [['', ['Bekeert']], ['H7725', ['u']]]}},
                }, handle)

            data = {
                'text': 'Bekeert u',
                'links': [{'tekst': 'Bekeert', 'voorkomen': 1, 'strongs': ['H7725'],
                           'reviewstatus': 'handmatig_gecontroleerd'}],
            }
            command = BuildTaggedStrongsIndex()
            with patch('walkasjesus_app.management.commands.build_tagged_strongs_index.tagged_bible_root',
                       return_value=root), \
                 patch('walkasjesus_app.management.commands.build_tagged_strongs_index._PYSWORD_BOOK_NAMES',
                       {'Genesis': 'Genesis'}), \
                 patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                       return_value={'1': {'1': data}}):
                command._build_local_usage('svv')

            with gzip.open(source_root / '_usage.json.gz', 'rt', encoding='utf-8') as handle:
                usage = json.load(handle)
        self.assertIn(['bekeert', 1, ['Gen.1:1']], usage['H7725'])
        self.assertNotIn(['u', 1, ['Gen.1:1']], usage['H7725'])

    def test_tagged_usage_cache_reloads_when_concordance_file_changes(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            source_root = root / 'svv'
            source_root.mkdir()
            usage_path = source_root / '_usage.json.gz'

            def write_usage(label):
                with gzip.open(usage_path, 'wt', encoding='utf-8') as handle:
                    json.dump({'H7725': [[label, 1, ['Gen.1:1']]]}, handle)

            write_usage('hij')
            with patch('walkasjesus_app.lib.strongs_service.tagged_bible_root', return_value=root):
                self.assertEqual(_tagged_usage_index('svv')['H7725'][0][0], 'hij')
                write_usage('weder')
                self.assertEqual(_tagged_usage_index('svv')['H7725'][0][0], 'weder')

    def test_strongs_markers_support_phrases_multiple_codes_and_repetition(self):
        links = {'text': 'Daar zij licht en daar zij leven', 'links': [
            {'tekst': 'daar zij', 'voorkomen': occurrence, 'strongs': ['H1961', 'H1234'],
             'reviewstatus': 'handmatig_gecontroleerd'} for occurrence in (1, 2)
        ]}
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                   return_value={'1': {'1': links}}):
            parts = translation_strongs_marker_tokens('Genesis', 1, 1, links['text'], 'H1961', 'openvertaling', (1, 1))
        self.assertEqual([part['text'] for part in parts if part['marked']], ['zij', 'zij'])
        self.assertEqual(''.join(part['text'] for part in parts), links['text'])

    def test_strongs_markers_exclude_conflicting_and_unreviewed_links(self):
        data = {'text': 'Het woord en het woord.', 'links': [
            {'tekst': 'woord', 'voorkomen': 1, 'strongs': ['H1234'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'woord', 'voorkomen': 1, 'strongs': ['H5678'], 'reviewstatus': 'handmatig_gecontroleerd'},
            {'tekst': 'woord', 'voorkomen': 2, 'strongs': ['H1234'], 'reviewstatus': 'onbekend'},
        ]}
        with patch('walkasjesus_app.lib.strongs_service._openvertaling_alignment_book',
                   return_value={'1': {'1': data}}):
            self.assertEqual(translation_strongs_marker_tokens(
                'Genesis', 1, 1, data['text'], 'H1234', 'openvertaling', (1, 1)), [])

    def test_marker_endpoint_skips_unsupported_or_uncertain_translations(self):
        with patch('walkasjesus_app.views.bible_study_view.is_bible_id_visible_for_request', return_value=True):
            request = RequestFactory().post('/', {
                'book': 'Genesis', 'chapter': '1', 'bible_id': 'openvertaling',
                'reference_system': 'hebrew', 'mark_strongs': 'H7225',
                'verses': json.dumps({'1': 'In het begin schiep God de hemel en de aarde.'}),
            })
            response = BibleStudyWordAlignmentView.as_view()(request)
            tokens = json.loads(response.content)['verses']['1']['tokens']
            self.assertEqual([part['text'] for part in tokens if part['marked']], ['begin'])
            with patch('walkasjesus_app.views.bible_study_view._study_verse_references',
                       return_value=((), (), 'unverified')):
                self.assertEqual(json.loads(BibleStudyWordAlignmentView.as_view()(request).content)['verses'], {})
            with patch('walkasjesus_app.views.bible_study_view._study_verse_references',
                       return_value=(((1, 1), (1, 2)), ((1, 1), (1, 2)), '')):
                self.assertEqual(json.loads(BibleStudyWordAlignmentView.as_view()(request).content)['verses'], {})
            request = RequestFactory().post('/', {
                'book': 'Genesis', 'chapter': '1', 'bible_id': 'other',
                'reference_system': 'hebrew', 'mark_strongs': 'H7225', 'verses': '{}',
            })
            with patch('walkasjesus_app.views.bible_study_view.BibleTranslation') as registry:
                registry.return_value.get.return_value = SimpleNamespace(language='fr', name='French', abbreviation='FR')
                self.assertFalse(json.loads(BibleStudyWordAlignmentView.as_view()(request).content)['supported'])

    def test_hsv_marker_uses_existing_source_derived_word_alignment(self):
        bible = SimpleNamespace(language='nl', name='Herziene Statenvertaling', abbreviation='HSV')
        text = 'In het begin schiep God de hemel en de aarde.'
        request = RequestFactory().post('/', {
            'book': 'Genesis', 'chapter': '1', 'bible_id': 'hsv',
            'reference_system': 'hebrew', 'mark_strongs': 'H7225',
            'verses': json.dumps({'1': text}),
        })
        with patch('walkasjesus_app.views.bible_study_view.is_bible_id_visible_for_request', return_value=True), \
             patch('walkasjesus_app.views.bible_study_view.BibleTranslation') as registry:
            registry.return_value.get.return_value = bible
            result = json.loads(BibleStudyWordAlignmentView.as_view()(request).content)
        parts = result['verses']['1']['tokens']
        self.assertEqual(''.join(part['text'] for part in parts), text)
        self.assertEqual([part['text'] for part in parts if part['marked']], ['begin'])
        self.assertTrue(next(part for part in parts if part['marked'])['inferred'])

        text = 'In het  begin\nschiep God de hemel en de aarde.'
        parts = translation_strongs_marker_tokens(
            'Genesis', 1, 1, text, 'H7225', 'alignment', (1, 1),
            reference_system='hebrew', tagged_source='svv', anchor_language='nl',
        )
        self.assertEqual(''.join(part['text'] for part in parts), text)
        self.assertEqual([part['text'] for part in parts if part['marked']], ['begin'])

    def test_source_derived_marker_does_not_guess_ambiguous_repetitions(self):
        text = 'begin en begin'
        parts = translation_strongs_marker_tokens(
            'Genesis', 1, 1, text, 'H7225', 'alignment', (1, 1),
            reference_system='hebrew', tagged_source='svv', anchor_language='nl',
        )
        self.assertEqual(parts, [])

    def test_ground_text_totals_for_twenty_hebrew_and_greek_words(self):
        expected = {
            'H7225': (51, 49), 'H430': (2601, 2248), 'H3068': (6522, 5524),
            'H1': (1213, 1060), 'H1254': (55, 47), 'H1288': (330, 289),
            'H7227': (454, 436), 'H1980': (1547, 1346), 'H5315': (754, 683),
            'H7965': (237, 209), 'G26': (116, 106), 'G3056': (330, 317),
            'G2316': (1315, 1155), 'G2424': (915, 876), 'G1510': (2337, 1998),
            'G25': (143, 110), 'G746': (55, 54), 'G4102': (243, 227),
            'G5485': (155, 147), 'G4151': (379, 344),
        }
        for code, (count, verses) in expected.items():
            with self.subTest(code=code):
                language = 'hebrew' if code.startswith('H') else 'greek'
                self.assertEqual(_stepbible_occurrence_totals(language)[code],
                                 {'count': count, 'verse_count': verses})

    def test_h7225_translation_coverage_and_original_total_are_separate(self):
        candidate = strongs_word_detail('H7225', 'nl')['words'][0]['candidates'][0]
        self.assertEqual(candidate['original_occurrences'], {'count': 51, 'verse_count': 49})
        self.assertEqual(sum(item['count'] for item in candidate['openvertaling_usage']), 51)
        self.assertEqual(sum(item['count'] for item in candidate['local_usage']), 50)
        self.assertTrue(any('Psa.111:10' in item['references'] for item in candidate['openvertaling_usage']))

    def test_ground_references_follow_the_count_and_mark_repeated_verses(self):
        references = ground_text_occurrences('H7225')
        self.assertEqual(len(references), 49)
        self.assertIn({'label': 'Deu.18:4 (2x)', 'reference': 'Deu.18:4',
                       'reference_system': 'english'}, references)
        self.assertIn({'label': 'Hos.9:10', 'reference': 'Hos.9:10',
                       'reference_system': 'english'}, references)
        self.assertEqual(len(ground_text_occurrences('G26')), 106)

    def test_changed_verses_keep_unambiguous_original_word_links(self):
        bible = LocalOpenVertalingBible('openvertaling')
        index = bible._load_index(bible.filename)
        for book, chapter, verse in [('Deuteronomy', 21, 17), ('Psalms', 111, 10), ('Jeremiah', 26, 1)]:
            with self.subTest(book=book, chapter=chapter, verse=verse):
                text = index[book][chapter][verse]
                tokens = _WORD_SPLIT_RE.findall(text)
                words = original_text_payload(book, chapter, verse, 'english')['words']
                mapping = _openvertaling_mapping(book, chapter, verse, text, tokens, words)
                position = next(i for i, token in enumerate(tokens) if token.lower() == 'begin')
                self.assertGreaterEqual(mapping[position], 0)
                self.assertIn('H7225', [_normalize_strongs_base_code(c['strongs_number'])
                                       for c in words[mapping[position]]['candidates']])

    def test_ground_counts_follow_main_text_and_joined_word_tags(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'Translators Amalgamated OT+NT'
            root.mkdir()
            (root / 'hebrew.txt').write_text(
                'Gen.1.1#01=L\tword\ttrans\tgloss\t{H1187}+\n'
                'Gen.1.1#02=L\tword\ttrans\tgloss\t{H1187}\n'
                'Gen.1.1#03=Q(K)\tword\ttrans\tgloss\t{H12}\n'
                'Gen.1.1#04=X\tword\ttrans\tgloss\t{H12}\n', encoding='utf-8')
            (root / 'greek.txt').write_text(
                'Mat.1.1#01=NKO\tword\tgloss\tG12=N\tlemma\tNA28+TR\n'
                'Mat.1.1#02=K\tword\tgloss\tG12=N\tlemma\tTR\n'
                'Mat.1.2#01=N\tword\tgloss\tG12=N\tlemma\tNA28\n', encoding='utf-8')
            _stepbible_occurrence_index.cache_clear()
            _stepbible_occurrence_totals.cache_clear()
            self.addCleanup(_stepbible_occurrence_index.cache_clear)
            self.addCleanup(_stepbible_occurrence_totals.cache_clear)
            with patch('walkasjesus_app.lib.strongs_service._stepbible_root', return_value=Path(directory)), \
                 patch('walkasjesus_app.lib.strongs_service._STEPBIBLE_OT_FILES', {'Genesis': 'hebrew.txt'}), \
                 patch('walkasjesus_app.lib.strongs_service._STEPBIBLE_NT_FILES', {'Matthew': 'greek.txt'}):
                hebrew = _stepbible_occurrence_totals('hebrew')
                greek = _stepbible_occurrence_totals('greek')
            self.assertEqual(hebrew['H1187'], {'count': 1, 'verse_count': 1})
            self.assertEqual(hebrew['H12'], {'count': 1, 'verse_count': 1})
            self.assertEqual(greek['G12'], {'count': 2, 'verse_count': 2})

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

    @patch('walkasjesus_app.lib.strongs_service._openvertaling_usage_index')
    @patch('walkasjesus_app.lib.strongs_service._tagged_usage_index')
    def test_greek_equivalents_receive_their_own_dutch_usage(self, sv_usage, ov_usage):
        sv_usage.return_value = {'H1697': [['woord', 2, ['Gen.1:1']]]}
        ov_usage.return_value = ({'H1697': [['woorden', 3, ['Gen.1:2']]]}, False)
        payload = {'words': [{'clickable': True, 'candidates': [{
            'strongs_number': 'G3056',
            'lxx_hebrew_equivalents': [{'strong': 'H01697', 'confidence': 94}],
        }]}]}
        before = copy.deepcopy(payload)
        equivalent = _add_openvertaling_usage(payload)['words'][0]['candidates'][0]['lxx_hebrew_equivalents'][0]
        self.assertEqual(equivalent['local_usage'][0]['references'], ['Gen.1:1'])
        self.assertEqual(equivalent['openvertaling_usage'][0]['references'], ['Gen.1:2'])
        self.assertEqual(equivalent['confidence'], 94)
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

    def test_hollow_piel_prefix_retains_reduplicated_stem_and_subject(self):
        for language, expected_glosses in [('nl', [['Hij'], ['verfrist']]),
                                            ('en', [['He'], ['restoreth']])]:
            with self.subTest(language=language):
                word = next(word for word in localized_original_text_payload('Psalms', 23, 3, language, 'hebrew')['words']
                            if word['text'] == 'יְשׁוֹבֵ֑ב')
                components = word['word_components']
                self.assertEqual([(part['role'], part['surface']) for part in components],
                                 [('prefix', 'יְ'), ('root', 'שׁוֹבֵ֑ב')])
                self.assertEqual([[part['text'] for part in component['display_gloss_parts']]
                                  for component in components], expected_glosses)
                self.assertEqual(sum(part['gematria_value'] for part in components), word['gematria_value'])
        for surface, grammar in [('יְשׁוֹבֵב', 'HVqi3ms'),
                                 ('יְשׁוֹבֵב', 'HVpi2ms'),
                                 ('יְשׁוּבֵב', 'HVpi3ms'),
                                 ('יְכּוֹבֵב', 'HVpi3ms')]:
            with self.subTest(surface=surface, grammar=grammar):
                parts = _parse_hebrew_word_components('{H7725H=שׁוּב=restore}', surface, grammar)
                self.assertEqual([(part['role'], part['surface']) for part in parts], [('root', surface)])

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
