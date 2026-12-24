#!/usr/bin/env python3
"""Compare the media export with the version before short IDs, ignoring IDs."""

import argparse
import csv
import io
import json
import subprocess
from collections import Counter
from pathlib import Path

BASE_BEFORE_IDS = '9139637b5bc721b21401e7ee29e8282e5419db80'


def read_rows(text):
    reader = csv.DictReader(io.StringIO(text, newline=''), delimiter=';')
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError('Missing or duplicate CSV columns.')
    columns = [column for column in reader.fieldnames if column != 'media_id']
    rows = []
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f'Invalid CSV row near line {reader.line_num}.')
        rows.append({
            column: row[column].replace('\r\n', '\n').replace('\r', '\n')
            for column in columns
        })
    return columns, rows


def compare(old_text, new_text):
    columns, old_rows = read_rows(old_text)
    new_columns, new_rows = read_rows(new_text)
    if set(columns) != set(new_columns):
        raise ValueError('The CSV columns differ beyond media_id.')
    old = Counter(tuple(row[column] for column in columns) for row in old_rows)
    new = Counter(tuple(row[column] for column in columns) for row in new_rows)
    return columns, old & new, old - new, new - old


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default=BASE_BEFORE_IDS, help='Git revision to compare with.')
    args = parser.parse_args()
    media_dir = Path(__file__).resolve().parent / 'data' / 'media'
    old = subprocess.run(
        ['git', '-C', str(media_dir), 'show', f'{args.base}:media.csv'],
        check=True, stdout=subprocess.PIPE,
    ).stdout.decode('utf-8-sig')
    new = (media_dir / 'media.csv').read_text(encoding='utf-8-sig')
    columns, unchanged, removed, added = compare(old, new)
    print(f'Baseline: {args.base} | Current: working-tree media.csv')
    print(f'Unchanged: {unchanged.total()} | Removed: {removed.total()} | Added: {added.total()}')
    print('Modified records appear as a removal and an addition; order and media_id are ignored.')
    for label, records in (('REMOVED', removed), ('ADDED', added)):
        for values, count in records.items():
            print(f'\n{label} ({count}x)')
            print(json.dumps(dict(zip(columns, values)), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
