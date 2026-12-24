import csv
import os
import select
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch

import yaml
from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

from check_media_changes import compare
from walkasjesus_app.management.commands.import_commandments import Command as ImportCommandments
from walkasjesus_app.management.commands.import_lessons import Command as ImportLessons


class ScriptOutputTests(SimpleTestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        source = Path(settings.BASE_DIR)
        for name in ('EXPORT.sh', 'IMPORT.sh', 'script_output.sh'):
            shutil.copyfile(source / name, self.root / name)
        for name in ('log', 'data/biblereferences/.git', 'data/media/.git', 'venv/bin', 'bin'):
            (self.root / name).mkdir(parents=True)
        fake_bin = self.root / 'bin'
        (self.root / 'venv/bin/activate').write_text(
            f'export PATH={shlex.quote(str(fake_bin))}:"$PATH"\n', encoding='utf-8',
        )
        python = fake_bin / 'python3'
        python.write_text(
            '#!/bin/bash\n'
            'printf "%s\\n" "${2:-}" >> "$CALLS"\n'
            'if [[ -n "${FAIL_COMMAND:-}" && "$FAIL_COMMAND" == "${2:-}" ]]; then exit 23; fi\n'
            'echo "Command output"\n',
            encoding='utf-8',
        )
        python.chmod(0o755)
        git = fake_bin / 'git'
        git.write_text(
            '#!/bin/bash\n'
            'if [[ "$*" == *"rev-parse --abbrev-ref HEAD"* ]]; then echo test-branch; fi\n',
            encoding='utf-8',
        )
        git.chmod(0o755)
        self.env = {**os.environ, 'TERM': 'xterm', 'CALLS': str(self.root / 'calls')}
        self.env.pop('NO_COLOR', None)

    def run_script(self, name, *args, terminal=False, **env):
        command = ['bash', str(self.root / name), *args]
        environment = {**self.env, **env}
        if not terminal:
            return subprocess.run(command, cwd=self.root, env=environment, capture_output=True, timeout=10)
        import pty
        master, slave = pty.openpty()
        process = None
        try:
            process = subprocess.Popen(command, cwd=self.root, env=environment, stdout=slave, stderr=slave)
            output = bytearray()
            deadline = time.monotonic() + 10
            while True:
                readable, _, _ = select.select([master], [], [], 0.1)
                if readable:
                    output.extend(os.read(master, 65536))
                elif process.poll() is not None:
                    break
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(command, 10)
            return subprocess.CompletedProcess(command, process.returncode, bytes(output), b'')
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            os.close(slave)
            os.close(master)

    @skipUnless(os.name == 'posix', 'Pseudo-terminals are only available on POSIX.')
    def test_terminal_colors_and_plain_logs(self):
        for name, args in (('EXPORT.sh', ()), ('IMPORT.sh', ('-q',))):
            with self.subTest(script=name):
                result = self.run_script(name, *args, terminal=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b'\x1b[', result.stdout)
                self.assertNotIn(b'\x1b[', self.run_script(name, *args).stdout)
                self.assertNotIn(b'\x1b[', self.run_script(name, *args, terminal=True, NO_COLOR='1').stdout)
        for log in (self.root / 'log').iterdir():
            self.assertNotIn(b'\x1b[', log.read_bytes())

    def test_import_command_failure_still_stops_the_pipeline(self):
        result = self.run_script('IMPORT.sh', '-q', FAIL_COMMAND='import_lessons')
        self.assertEqual(result.returncode, 23)
        self.assertNotIn('import_media', (self.root / 'calls').read_text())


class YamlExportTests(SimpleTestCase):
    def test_media_comparison_ignores_ids_line_endings_and_order_but_not_content(self):
        old = 'title;description\r\nFirst;"Line 1\r\nLine 2"\r\nSecond;Original\r\n'
        new = 'description;media_id;title\nChanged;id2;Second\n"Line 1\nLine 2";id1;First\n'
        columns, unchanged, removed, added = compare(old, new)
        self.assertEqual((unchanged.total(), removed.total(), added.total()), (1, 1, 1))
        self.assertEqual(columns, ['title', 'description'])
        self.assertEqual(next(iter(removed)), ('Second', 'Original'))
        self.assertEqual(next(iter(added)), ('Second', 'Changed'))

    def test_media_comparison_rejects_missing_columns_or_incomplete_rows(self):
        with self.assertRaisesRegex(ValueError, 'columns differ'):
            compare('title\nExample\n', 'title;url\nExample;https://example.org\n')
        with self.assertRaisesRegex(ValueError, 'Invalid CSV row'):
            compare('title;url\nExample\n', 'title;url\nExample;\n')

    def test_import_commands_propagate_unexpected_save_errors(self):
        for command in (ImportCommandments(), ImportLessons()):
            with self.subTest(command=type(command).__module__):
                item = Mock()
                item.save.side_effect = ValueError('invalid data')
                with self.assertRaisesRegex(CommandError, 'invalid data'):
                    command._save(item)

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
        select_related.return_value.exclude.return_value.order_by.return_value = [SimpleNamespace(
            commandment_id=1, lesson_id=2, law_of_messiah_id='A1',
            author='Author', title='Titel', description=description,
            target_audience='any', language='nl', media_type='movie', is_public=False,
            img_url='', url='https://example.com/video',
            public_id='1234567890',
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
