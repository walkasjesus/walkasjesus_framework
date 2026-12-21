import csv
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import yaml
from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase


class YamlExportTests(SimpleTestCase):
    def test_commandments_preserve_long_text_questions_and_reference_list(self):
        converter = Path(settings.BASE_DIR) / 'data/biblereferences/convert_commandments_to_yaml.py'
        title = ' '.join(['lange titel'] * 20)
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'steps.csv'
            output = source.with_suffix('.yaml')
            source.write_text(
                'step;title_en;questions;quote;quote_source;bible_ref;bible_ref_positive_negative;'
                'bible_ref_ot_nr;bible_ref_ot_rambam_id;bible_ref_ot_rambam_title;bible_ref_author;bible_ref_type\n'
                f'1;{title};Why?;Quote;Author;MAT 4:17;;;;;;primary\n',
                encoding='utf-8-sig',
            )
            result = subprocess.run(
                [sys.executable, str(converter), str(source), str(output)],
                cwd=directory, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            raw = output.read_text(encoding='utf-8')
            self.assertIn(f'  title_en: {title}', raw.splitlines())
            step, = yaml.safe_load(raw)
            self.assertEqual(step['questions'], ['Why?'])
            self.assertEqual((step['quote'], step['quote_source']), ('Quote', 'Author'))
            self.assertEqual(step['bible_refs'][0]['bible_ref'], 'MAT 4:17')

    @patch('walkasjesus_app.management.commands.export_media.LawOfMessiahDrawing.objects.select_related')
    def test_media_exports_yaml_for_new_and_unchanged_csv(self, select_related):
        description = ' '.join(['lange omschrijving'] * 20)
        select_related.return_value.order_by.return_value = [SimpleNamespace(
            commandment_id=1, lesson_id=2, law_of_messiah_id='A1',
            author='Author', title='Titel', description=description,
            target_audience='any', language='nl', media_type='movie', is_public=False,
            img_url='', url='https://example.com/video',
            public_id=UUID('12345678-1234-5678-9234-567812345678'),
        )]
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'media.csv'
            output = source.with_suffix('.yaml')
            call_command('export_media', str(source), yaml_destination=output)
            first = output.read_bytes()
            output.unlink()
            call_command('export_media', str(source), yaml_destination=output)
            self.assertEqual(output.read_bytes(), first)
            with source.open(encoding='utf-8', newline='') as handle:
                self.assertEqual(yaml.safe_load(first), list(csv.DictReader(handle, delimiter=';')))
            self.assertIn(f'  media_description_en: {description}', first.decode().splitlines())
