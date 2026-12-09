import csv
import logging
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path


logger = logging.getLogger(__name__)


def _ncv_tables():
    return Path(__file__).resolve().parents[2] / 'data' / 'ncv_data' / '3.12.0-juli-2023' / 'tabellen'


@lru_cache(maxsize=2)
def _ncv_occurrences(language):
    word_file, verse_file = (
        ('HeWoorden.csv', 'bhs.csv') if language == 'H' else ('GrWoorden.csv', 'CGT.csv')
    )
    try:
        with (_ncv_tables() / word_file).open(encoding='utf-8-sig', newline='') as handle:
            words = {}
            for row in csv.DictReader(handle):
                strong = row['strong'].strip()
                if re.fullmatch(r'\d+', strong) and int(strong):
                    words[row['id']] = int(strong)
        if not words:
            raise ValueError(f'No Strong numbers in {word_file}.')

        occurrences = defaultdict(set)
        with (_ncv_tables() / verse_file).open(encoding='utf-8-sig', newline='') as handle:
            for row in csv.DictReader(handle):
                strong = words.get(row['id'])
                if strong is None:
                    continue
                vid = int(row['vid'])
                alternate = int(row['altvid']) if language == 'H' and row['altvid'].isdigit() else vid
                occurrences[strong].add((vid, alternate))
        if not occurrences:
            raise ValueError(f'No Strong occurrences in {verse_file}.')
        return {code: tuple(sorted(refs)) for code, refs in occurrences.items()}
    except (OSError, ValueError, KeyError, csv.Error):
        logger.exception('Could not load NCV Strong links from %s.', _ncv_tables())
        return {}


def ncv_strong_url(code, preferred_references=()):
    match = re.fullmatch(r'([HG])0*(\d+)', str(code or '').upper())
    if not match or not int(match[2]):
        return ''
    language = match[1]
    occurrences = _ncv_occurrences(language).get(int(match[2]), ())
    if not occurrences:
        return ''
    preferred = set(preferred_references)
    matches = {vid for vid, alternate in occurrences if alternate in preferred}
    vid = next(iter(matches)) if len(matches) == 1 else occurrences[0][0]
    return f'https://app.ncv-bijbelstudie.nl/?goto={vid}&tekst={"BHS" if language == "H" else "CGT"}'
