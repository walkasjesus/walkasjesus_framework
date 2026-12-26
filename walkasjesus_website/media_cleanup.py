#!/usr/bin/env python3
"""Check catalog media links without changing the catalog.

Run ./media_cleanup.sh [path/to/media.csv]. External links are contacted.
HTTP errors, access restrictions, redirects and network errors are reported
for review; no response is treated as permission to delete a record.
"""
import argparse
import csv
import ipaddress
import socket
import subprocess
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit


DEFAULT_CATALOG = Path(__file__).resolve().parent / 'data/media/media.csv'
LINK_FIELDS = ('media_url', 'media_img_url')
REDIRECTS = {301, 302, 303, 307, 308}


def public_address(host, port):
    addresses = {item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError('host resolves to a non-public address')
    return sorted(addresses)[0]


def check_link(url):
    current = url
    for _ in range(6):
        try:
            parts = urlsplit(current)
            if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
                return 'unknown', 'not a public HTTP(S) URL'
            host = parts.hostname.encode('idna').decode('ascii')
            port = parts.port or (443 if parts.scheme == 'https' else 80)
            address = public_address(host, port)
            resolved = f'[{address}]' if ':' in address else address
            result = subprocess.run(
                ['curl', '--silent', '--show-error', '--head', '--max-time', '15',
                 '--connect-timeout', '5', '--noproxy', '*',
                 '--resolve', f'{host}:{port}:{resolved}', '--output', '/dev/null',
                 '--write-out', '%{http_code}\\n%{redirect_url}', '--url', current],
                capture_output=True, text=True, timeout=20, check=False,
            )
            if result.returncode:
                return 'unknown', 'connection failed'
            status_text, _, location = result.stdout.partition('\n')
            status = int(status_text)
            if status in REDIRECTS and location:
                current = urljoin(current, location.strip())
                continue
            if 200 <= status < 300:
                return 'working', f'HTTP {status}'
            if status in (404, 410):
                return 'unavailable', f'HTTP {status}; verify manually'
            return 'unknown', f'HTTP {status}; verify manually'
        except (OSError, ValueError, UnicodeError, subprocess.TimeoutExpired):
            return 'unknown', 'invalid address, DNS or connection failure'
    return 'unknown', 'too many redirects'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog', type=Path, nargs='?', default=DEFAULT_CATALOG)
    args = parser.parse_args()
    checked = {}
    with args.catalog.open(encoding='utf-8-sig', newline='') as source:
        reader = csv.DictReader(source, delimiter=';')
        missing = set(LINK_FIELDS) - set(reader.fieldnames or ())
        if missing:
            parser.error('Missing CSV columns: ' + ', '.join(sorted(missing)))
        for row in reader:
            for field in LINK_FIELDS:
                url = (row.get(field) or '').strip()
                if not url or url.startswith('/'):
                    continue
                if url not in checked:
                    checked[url] = check_link(url)
                state, reason = checked[url]
                try:
                    parts = urlsplit(url)
                    display = urlunsplit((parts.scheme, parts.hostname or '', parts.path, '', ''))
                except ValueError:
                    display = '[invalid URL]'
                print(f'{state.upper()}: row {reader.line_num}, {field}, {display} ({reason})')
    print(f'Checked {len(checked)} unique URLs. No catalog files were modified.')


if __name__ == '__main__':
    main()
