import csv
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import media_cleanup


class MediaCleanupTests(unittest.TestCase):
    @patch('media_cleanup.public_address', return_value='8.8.8.8')
    @patch('media_cleanup.subprocess.run')
    def test_follows_public_redirect_and_classifies_results(self, run, _address):
        run.side_effect = [
            subprocess.CompletedProcess([], 0, '301\nhttps://other.example/new', ''),
            subprocess.CompletedProcess([], 0, '200\n', ''),
        ]
        self.assertEqual(media_cleanup.check_link('https://example.org/old'), ('working', 'HTTP 200'))
        self.assertEqual(run.call_count, 2)

    @patch('media_cleanup.socket.getaddrinfo')
    def test_rejects_nonpublic_addresses_before_contact(self, lookup):
        lookup.return_value = [(None, None, None, '', ('127.0.0.1', 443))]
        with patch('media_cleanup.subprocess.run') as run:
            self.assertEqual(media_cleanup.check_link('https://example.org/')[0], 'unknown')
        run.assert_not_called()

    @patch('media_cleanup.public_address', return_value='8.8.8.8')
    @patch('media_cleanup.subprocess.run')
    def test_access_denial_does_not_count_as_unavailable(self, run, _address):
        for status, expected in ((403, 'unknown'), (404, 'unavailable'), (410, 'unavailable')):
            run.return_value = subprocess.CompletedProcess([], 0, f'{status}\n', '')
            self.assertEqual(media_cleanup.check_link('https://example.org/')[0], expected)

    @patch('media_cleanup.check_link', return_value=('unknown', 'connection failed'))
    def test_checks_both_fields_without_modifying_input(self, check):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'media.csv'
            with path.open('w', newline='', encoding='utf-8') as output:
                writer = csv.DictWriter(output, fieldnames=['media_url', 'media_img_url'], delimiter=';')
                writer.writeheader()
                writer.writerow({'media_url': 'https://example.org/a?secret=value',
                                 'media_img_url': 'https://example.org/image'})
            original = path.read_bytes()
            with patch('sys.argv', ['media_cleanup.py', str(path)]), redirect_stdout(io.StringIO()) as output:
                media_cleanup.main()
            self.assertEqual(check.call_count, 2)
            self.assertEqual(path.read_bytes(), original)
            self.assertNotIn('secret', output.getvalue())


if __name__ == '__main__':
    unittest.main()
