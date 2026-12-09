import csv
import html
import logging
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

from django.utils.html import strip_tags

from walkasjesus_app.lib.ncv_links import _ncv_tables


logger = logging.getLogger(__name__)

_DESCRIPTIONS = {
    'vv': {
        'W': 'werkwoord', 'WA': 'Aramees werkwoord', 'N': 'zelfstandig naamwoord',
        'A': 'bijvoeglijk naamwoord', 'BIJW': 'bijwoord', 'VOEG': 'voegwoord',
        'PREP': 'voorzetsel', 'PRT': 'partikel', 'S': 'voornaamwoord als suffix',
        'P': 'persoonlijk voornaamwoord', 'T': 'lidwoord', 'E': 'eigennaam',
        'D': 'aanwijzend voornaamwoord', 'V': 'vragend voornaamwoord',
        'R': 'betrekkelijk voornaamwoord', 'TUS': 'tussenwerpsel',
    },
    'tijd': {'G': 'geen tijd aangegeven', 'V': 'verleden tijd', 'H': 'tegenwoordige tijd', 'T': 'toekomende tijd'},
    'toestand': {'G': 'handeling zonder nadere informatie', 'O': 'onvoltooide handeling', 'V': 'voltooide handeling', 'H': 'handeling als geheel'},
    'stam': {'G': 'grondstam', 'V': 'verdubbelingsstam, vaak factitief of declaratief', 'C': 'causatieve stam'},
    'vorm': {'A': 'actief: het onderwerp voert de handeling uit', 'P': 'passief', 'R': 'reflexief', 'O': 'passief of reflexief', 'V': 'passief en reflexief', 'M': 'mediaal'},
    'modus': {'A': 'aantonende wijs', 'V': 'aanvoegende wijs', 'W': 'optatief', 'G': 'gebiedende wijs', 'O': 'onbepaalde wijs', 'D': 'deelwoord'},
    'persoon': {'1': '1e persoon', '2': '2e persoon', '3': '3e persoon'},
    'geslacht': {'M': 'mannelijk', 'V': 'vrouwelijk', 'O': 'onzijdig'},
    'getal': {'E': 'enkelvoud', 'M': 'meervoud', 'T': 'tweevoud'},
    'naamval': {'N': 'nominatief', 'G': 'genitief', 'D': 'datief', 'A': 'accusatief', 'V': 'vocatief'},
    'status': {'A': 'status absolutus', 'C': 'status constructus', 'E': 'status emphaticus'},
}

_HEBREW_STEMS = {
    'Qa': 'Qal', 'Ni': "Nif'al", 'Pi': 'Pi"el', 'Pu': 'Pu"al',
    'Hp': 'Hitpa"el', 'Hi': "Hif'il", 'Ho': "Hof'al", 'Po': "Po'el",
    'Pa': "Po'al", 'Pp': 'Pilpal', 'Pq': 'passieve Qal', 'Nt': "Nitpa'el",
    'Tp': "Hitpo'el", 'Hs': "Histaf'al", 'Ht': 'Hotpa"al', 'Ti': "Tif'il",
    'Et': "Etpa'el",
}
_ARAMAIC_STEMS = {
    'Pe': "Pe'al", 'Pi': "Pe'il", 'He': "Hitpe'el", 'Ee': "Etpe'el",
    'Ha': 'Hitpa"al', 'Ea': 'Etpa"al', 'Pa': 'Pa"el', 'Ho': "Hof'al",
    'Af': "Af'el", 'Hf': "Haf'el", 'Sf': "Shaf'el", 'Hs': "Histaf'el", 'Ti': "Tif'el",
}
_HEBREW_ASPECTS = {
    'Pf': 'perfectum', 'Ap': 'archaïsch perfectum', 'Ip': 'imperfectum',
    'Ic': 'imperfectum consecutivum', 'Ki': 'kort imperfectum',
    'Pa': 'actief participium', 'Po': 'passief of reflexief participium',
    'Pp': 'passief participium', 'Im': 'imperatief', 'Ju': 'jussief',
    'In': 'infinitivus constructus', 'Ia': 'infinitivus absolutus', 'Co': 'cohortativum',
}


def _surface(value):
    return ''.join(
        char.lower() for char in unicodedata.normalize('NFD', value or '')
        if unicodedata.category(char).startswith('L')
    )


def _row_at(handle, offset, fields):
    handle.seek(offset)
    return dict(zip(fields, next(csv.reader([handle.readline().decode('utf-8-sig')]))))


@lru_cache(maxsize=2)
def _indexes(language):
    word_name, verse_name = ('HeWoorden.csv', 'bhs.csv') if language == 'H' else ('GrWoorden.csv', 'CGT.csv')
    try:
        with (_ncv_tables() / word_name).open('rb') as handle:
            word_fields = next(csv.reader([handle.readline().decode('utf-8-sig')]))
            word_ids = {}
            while True:
                offset = handle.tell()
                line = handle.readline()
                if not line:
                    break
                word_id = next(csv.reader([line.decode('utf-8')]))[0]
                word_ids[word_id] = offset
        verses = defaultdict(list)
        with (_ncv_tables() / verse_name).open('rb') as handle:
            verse_fields = next(csv.reader([handle.readline().decode('utf-8-sig')]))
            vid_pos = verse_fields.index('vid')
            ref_pos = verse_fields.index('altvid') if language == 'H' else vid_pos
            while True:
                offset = handle.tell()
                line = handle.readline()
                if not line:
                    break
                row = next(csv.reader([line.decode('utf-8')]))
                verses[int(row[ref_pos] or row[vid_pos])].append(offset)
        if not word_ids or not verses:
            raise ValueError('NCV word or verse index is empty')
        parsing_name = 'HeParsings.csv' if language == 'H' else 'GrParsings2.csv'
        with (_ncv_tables() / parsing_name).open(encoding='utf-8-sig', newline='') as handle:
            parsings = {(row['pars'], row['parsT']): row for row in csv.DictReader(handle)}
        lemma_name = 'HebNe.csv' if language == 'H' else 'GrVertaal.csv'
        lemmas = defaultdict(list)
        with (_ncv_tables() / lemma_name).open(encoding='utf-8-sig', newline='') as handle:
            for row in csv.DictReader(handle):
                lemmas[row['id' if language == 'H' else 'griUniekeid']].append(row)
        return word_name, word_fields, word_ids, verse_name, verse_fields, dict(verses), parsings, dict(lemmas)
    except (OSError, ValueError, KeyError, IndexError, UnicodeError, csv.Error):
        logger.exception('Could not load NCV word study data from %s.', _ncv_tables())
        return None


def _analysis(row, parsing, language):
    fields = ('vv', 'stam', 'tijd', 'toestand', 'vorm', 'modus', 'persoon', 'naamval', 'geslacht', 'getal', 'status')
    details = []
    for field in fields:
        code = parsing.get(field, '')
        if code and code != 'NULL':
            description = (
                'geslacht niet onderscheiden'
                if language == 'H' and field == 'geslacht' and code == 'O'
                else _DESCRIPTIONS[field].get(code)
            )
            if description:
                details.append({'code': code, 'description': description})
    stems = _ARAMAIC_STEMS if row.get('taal') == 'A' else _HEBREW_STEMS
    stem = stems.get(parsing.get('binjan'))
    aspect = _HEBREW_ASPECTS.get(parsing.get('aspect'))
    traditional = ' '.join((stem, aspect)) if stem and aspect else ''
    return details, stem or '', aspect or '', traditional


def ncv_word_study(language, references, words):
    if len(references) != 1 or not words:
        return
    index = _indexes(language)
    if not index:
        return
    word_name, word_fields, word_ids, verse_name, verse_fields, verses, parsings, lemmas = index
    try:
        with (_ncv_tables() / verse_name).open('rb') as verse_file, (_ncv_tables() / word_name).open('rb') as word_file:
            source_rows = [_row_at(verse_file, offset, verse_fields) for offset in verses.get(references[0], ())]
            if len({row['vid'] for row in source_rows}) != 1:
                return
            source_rows.sort(key=lambda row: int(row['Woord']))
            parts = []
            for source in source_rows:
                row = _row_at(word_file, word_ids[source['id']], word_fields)
                parts.append((row, source))
    except (OSError, ValueError, KeyError, IndexError, UnicodeError, csv.Error):
        logger.exception('Could not read NCV word study for reference %s.', references[0])
        return

    source_forms = [_surface(part.get('cons' if language == 'H' else 'grieks')) for part, _ in parts]
    target_forms = [_surface(word.get('text')) for word in words]
    for word, target in zip(words, target_forms):
        if not target or target_forms.count(target) != 1:
            continue
        matches = []
        for start in range(len(parts)):
            form = ''
            for end in range(start, len(parts)):
                form += source_forms[end]
                if not target.startswith(form) or not source_forms[end]:
                    break
                if form == target:
                    matches.append(parts[start:end + 1])
                    break
        if len(matches) != 1:
            continue
        source_strongs = {
            int(part['strong']) for part, _ in matches[0]
            if re.fullmatch(r'\d+', part.get('strong', ''))
        }
        target_strongs = {
            int(match.group(1))
            for candidate in word.get('candidates', ())
            if (match := re.fullmatch(language + r'0*(\d+)(?:_[A-Za-z]+|[A-Za-z]+)?', candidate.get('strongs_number', '')))
        }
        if source_strongs and target_strongs and not source_strongs.intersection(target_strongs):
            continue
        analyses = []
        for part, source in matches[0]:
            code_field = 'CHTparsing' if language == 'H' else 'CGTparsingN'
            traditional_field = 'CHTparsingT' if language == 'H' else 'CGTparsingTN'
            code, traditional_code = part.get(code_field, ''), part.get(traditional_field, '')
            code = '' if code == 'NULL' else code
            traditional_code = '' if traditional_code == 'NULL' else traditional_code
            parsing = parsings.get((code, traditional_code), {})
            details, stem, aspect, traditional = _analysis(part, parsing, language)
            lemma_id = part.get('hebUniekeid' if language == 'H' else 'griUniekeid', '')
            meanings = []
            stem_meaning = ''
            if language == 'H':
                for lemma in lemmas.get(lemma_id, ()):
                    if lemma['trefwoord'] and lemma['trefwoord'] != 'NULL':
                        meanings.append({'label': lemma['trefwoord'], 'kind': 'trefwoord'})
                    stems = _ARAMAIC_STEMS if part.get('taal') == 'A' else _HEBREW_STEMS
                    for variant in lemma['trefwoordB'].split('_'):
                        stem_code, separator, label = variant.partition(':')
                        if separator and label:
                            meanings.append({'label': label, 'kind': stems.get(stem_code, stem_code)})
                            if stem_code == parsing.get('binjan'):
                                stem_meaning = label
            else:
                for variant in lemmas.get(lemma_id, ()):
                    label = html.unescape(strip_tags(variant['vertaling'])).strip()
                    if label:
                        meanings.append({
                            'label': label,
                            'kind': 'gekozen' if variant['id'] == source.get('vertaalwoord') else '',
                        })
            analyses.append({
                'surface': part.get('cons', '') if language == 'H' else '',
                'code': code,
                'details': details,
                'stem': stem,
                'aspect': aspect,
                'stem_meaning': stem_meaning,
                'language': part.get('taal', '') if language == 'H' else 'G',
                'traditional': traditional,
                'traditional_code': traditional_code,
                'gloss': part.get('nedIz', ''),
                'strong': part.get('strong', ''),
                'meanings': meanings,
            })
        word['ncv_analysis'] = analyses
