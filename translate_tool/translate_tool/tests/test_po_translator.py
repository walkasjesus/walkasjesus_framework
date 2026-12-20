from gettext import GNUTranslations
from io import BytesIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import polib

from translate_tool import PoTranslator


class PoTranslatorTestCase(TestCase):
    def test_preserves_fuzzy_entries_and_compiles_new_translations(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'django.po'
            catalog = polib.POFile()
            catalog.append(polib.POEntry(msgid='Existing', msgstr='Bestaand', flags=['fuzzy']))
            catalog.append(polib.POEntry(msgid='Empty fuzzy', msgstr='', flags=['fuzzy']))
            catalog.append(polib.POEntry(msgid='Reviewed', msgstr='Beoordeeld'))
            catalog.append(polib.POEntry(msgid='New %(name)s', msgstr='', flags=['python-format']))
            catalog.save(str(path))

            with patch.object(PoTranslator, '_translate_text', return_value='Nieuw %(name)s') as translate:
                PoTranslator().translate(str(path), 'en', 'nl')

            saved = polib.pofile(str(path))
            self.assertEqual(saved.find('Existing').msgstr, 'Bestaand')
            self.assertIn('fuzzy', saved.find('Existing').flags)
            self.assertEqual(saved.find('Empty fuzzy').msgstr, '')
            self.assertIn('fuzzy', saved.find('Empty fuzzy').flags)
            self.assertEqual(saved.find('Reviewed').msgstr, 'Beoordeeld')
            self.assertEqual(saved.find('New %(name)s').msgstr, 'Nieuw %(name)s')
            self.assertEqual(saved.find('New %(name)s').flags, ['python-format'])
            compiled = GNUTranslations(BytesIO(saved.to_binary()))
            self.assertEqual(compiled.gettext('New %(name)s'), 'Nieuw %(name)s')
            self.assertEqual(compiled.gettext('Existing'), 'Existing')
            translate.assert_called_once_with('New %(name)s', 'en', 'nl')

    def test_translation_failure_does_not_save_partial_catalog(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'django.po'
            catalog = polib.POFile()
            catalog.append(polib.POEntry(msgid='First', msgstr=''))
            catalog.append(polib.POEntry(msgid='Second', msgstr=''))
            catalog.save(str(path))
            original = path.read_bytes()

            with patch.object(PoTranslator, '_translate_text', side_effect=['Eerste', ValueError('failed')]):
                with self.assertRaisesRegex(ValueError, 'failed'):
                    PoTranslator().translate(str(path), 'en', 'nl')
            self.assertEqual(path.read_bytes(), original)

    def test_incomplete_plural_requires_manual_translation_before_catalog_changes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'django.po'
            catalog = polib.POFile()
            catalog.append(polib.POEntry(msgid='New', msgstr=''))
            catalog.append(polib.POEntry(
                msgid='{count} item', msgid_plural='{count} items', msgstr_plural={0: '', 1: ''},
            ))
            catalog.save(str(path))
            original = path.read_bytes()

            with patch.object(PoTranslator, '_translate_text') as translate:
                with self.assertRaisesRegex(ValueError, 'Plural entry requires manual translation'):
                    PoTranslator().translate(str(path), 'en', 'nl')
            self.assertEqual(path.read_bytes(), original)
            translate.assert_not_called()

    def test_missing_placeholder_is_rejected(self):
        translator = PoTranslator()
        for source in ('Hello %(name)s', 'Hello {name}', 'Value {amount:{width}.2f}'):
            with self.subTest(source=source), patch.object(translator, '_translate_chunk', return_value='Hallo'):
                with self.assertRaisesRegex(ValueError, 'placeholder'):
                    translator._translate_text(source, 'en', 'nl')

    def test_format_placeholders_are_masked_and_restored(self):
        translator = PoTranslator()
        source = 'Hello {name}, {amount:,.2f}, {amount:{width}.2f}, %-05d, 100%% and {{ value }}.'
        _, replacements = translator._mask_tokens(source)
        self.assertEqual(
            [original for _, original in replacements],
            ['{name}', '{amount:,.2f}', '{amount:{width}.2f}', '%-05d', '%%', '{{ value }}'],
        )
        with patch.object(translator, '_translate_chunk', side_effect=lambda text, *_: text):
            self.assertEqual(translator._translate_text(source, 'en', 'nl'), source)

    def test_translation_script_fails_before_catalog_changes_if_safety_command_is_missing(self):
        script = Path(__file__).resolve().parents[3] / 'walkasjesus_website' / 'update_translation_files.sh'
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'venv' / 'bin').mkdir(parents=True)
            (root / 'fakebin').mkdir()
            (root / 'venv' / 'bin' / 'activate').write_text('PATH="$PWD/fakebin:$PATH"\n')
            python = root / 'fakebin' / 'python3'
            python.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> calls\nexit 1\n')
            python.chmod(0o755)
            result = subprocess.run(['bash', str(script)], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Required catalog safety command is unavailable', result.stderr)
            self.assertEqual((root / 'calls').read_text().splitlines(), ['manage.py help prune_law_commentary_po_entries'])

    def test_translation_script_stops_after_a_piped_command_fails(self):
        script = Path(__file__).resolve().parents[3] / 'walkasjesus_website' / 'update_translation_files.sh'
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'venv' / 'bin').mkdir(parents=True)
            (root / 'fakebin').mkdir()
            (root / 'log').mkdir()
            (root / 'venv' / 'bin' / 'activate').write_text('PATH="$PWD/fakebin:$PATH"\n')
            python = root / 'fakebin' / 'python3'
            python.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" >> calls\n'
                'if [ "$1" = "manage.py" ] && [ "$2" = "help" ]; then exit 0; fi\nexit 7\n'
            )
            python.chmod(0o755)
            result = subprocess.run(['bash', str(script)], cwd=root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 7)
            self.assertEqual((root / 'calls').read_text().splitlines(), ['manage.py help prune_law_commentary_po_entries', '-'])
