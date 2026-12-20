import copy
import gzip
import hashlib
import html
import json
import logging
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import requests
from bible_lib import BibleBooks as BibleLibBibleBooks
from django.core.cache import cache

from walkasjesus_app.lib.ncv_links import ncv_strong_url
from walkasjesus_app.models import BibleTranslation
from walkasjesus_app.models.bible_books import BibleBooks
from walkasjesus_app.models.bibles import LocalOpenVertalingBible


ORIGINAL_GREEK_BIBLE_ID = '7644de2e4c5188e5-01'
ORIGINAL_HEBREW_BIBLE_ID = '2c500771ea16da93-01'
ORIGINAL_TEXT_CACHE_TIMEOUT = 60 * 60 * 24 * 30

_OT_BOOKS = {
    'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy', 'Joshua', 'Judges', 'Ruth',
    'SamuelFirstBook', 'SamuelSecondBook', 'KingsFirstBook', 'KingsSecondBook',
    'ChroniclesFirstBook', 'ChroniclesSecondBook', 'Ezra', 'Nehemiah', 'Esther', 'Job',
    'Psalms', 'Proverbs', 'Ecclesiastes', 'SongOfSolomon', 'Isaiah', 'Jeremiah',
    'Lamentations', 'Ezekiel', 'Daniel', 'Hosea', 'Joel', 'Amos', 'Obadiah', 'Jonah',
    'Micah', 'Nahum', 'Habakkuk', 'Zephaniah', 'Haggai', 'Zechariah', 'Malachi',
}

_WORD_RE = re.compile(r"[\u0370-\u03FF\u1F00-\u1FFF\u0590-\u05FF\uFB1D-\uFB4F']+|[^\s]", re.UNICODE)
_STEP_CODE_RE = re.compile(r'[GH]\d+(?:_[A-Za-z]+|[A-Za-z]+)?')

_STEPBIBLE_OT_FILES = {
    'Genesis': 'TAHOT Gen-Deu - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Exodus': 'TAHOT Gen-Deu - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Leviticus': 'TAHOT Gen-Deu - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Numbers': 'TAHOT Gen-Deu - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Deuteronomy': 'TAHOT Gen-Deu - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Joshua': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Judges': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Ruth': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'SamuelFirstBook': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'SamuelSecondBook': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'KingsFirstBook': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'KingsSecondBook': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'ChroniclesFirstBook': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'ChroniclesSecondBook': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Ezra': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Nehemiah': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Esther': 'TAHOT Jos-Est - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Job': 'TAHOT Job-Sng - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Psalms': 'TAHOT Job-Sng - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Proverbs': 'TAHOT Job-Sng - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Ecclesiastes': 'TAHOT Job-Sng - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'SongOfSolomon': 'TAHOT Job-Sng - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Isaiah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Jeremiah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Lamentations': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Ezekiel': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Daniel': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Hosea': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Joel': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Amos': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Obadiah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Jonah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Micah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Nahum': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Habakkuk': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Zephaniah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Haggai': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Zechariah': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
    'Malachi': 'TAHOT Isa-Mal - Translators Amalgamated Hebrew OT - STEPBible.org CC BY.txt',
}

_STEPBIBLE_NT_FILES = {
    'Matthew': 'TAGNT Mat-Jhn - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Mark': 'TAGNT Mat-Jhn - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Luke': 'TAGNT Mat-Jhn - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'John': 'TAGNT Mat-Jhn - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Acts': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Romans': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'CorinthiansFirstBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'CorinthiansSecondBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Galatians': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Ephesians': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Philippians': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Colossians': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'ThessaloniansFirstBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'ThessaloniansSecondBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'TimothyFirstBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'TimothySecondBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Titus': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Philemon': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Hebrews': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'James': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'PeterFirstBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'PeterSecondBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'JohnFirstBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'JohnSecondBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'JohnThirdBook': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Jude': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
    'Revelation': 'TAGNT Act-Rev - Translators Amalgamated Greek NT - STEPBible.org CC-BY.txt',
}


def is_ot_book(book_name):
    return str(book_name or '') in _OT_BOOKS


def original_language_code(book_name):
    return 'hebrew' if is_ot_book(book_name) else 'greek'


def original_bible_id(book_name):
    return ORIGINAL_HEBREW_BIBLE_ID if is_ot_book(book_name) else ORIGINAL_GREEK_BIBLE_ID


def _stepbible_root():
    return Path(__file__).resolve().parents[2] / 'data' / 'stepbible'


def _open_scriptures_root():
    return Path(__file__).resolve().parents[2] / 'data' / 'strongs'


def _lxx_index_path():
    return Path(__file__).resolve().parents[2] / 'data' / 'lxx_greek_to_hebrew.json'


def _load_js_dictionary(path, variable_name):
    raw_text = path.read_text(encoding='utf-8')
    prefix = f'var {variable_name} = '
    start = raw_text.find(prefix)
    if start == -1:
        raise ValueError(f'Could not find {variable_name} in {path}')
    object_start = raw_text.find('{', start + len(prefix))
    if object_start == -1:
        raise ValueError(f'Could not find object start for {variable_name} in {path}')

    depth = 0
    in_string = False
    escaped = False
    object_end = -1
    for index in range(object_start, len(raw_text)):
        ch = raw_text[index]
        if in_string:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
            continue
        if ch == '{':
            depth += 1
            continue
        if ch == '}':
            depth -= 1
            if depth == 0:
                object_end = index
                break

    if object_end == -1:
        raise ValueError(f'Could not find object end for {variable_name} in {path}')

    return json.loads(raw_text[object_start:object_end + 1])


@lru_cache(maxsize=1)
def _lxx_greek_to_hebrew_index():
    path = _lxx_index_path()
    if not path.exists():
        return {}
    try:
        with path.open('r', encoding='utf-8') as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _strip_marks(value):
    normalized = unicodedata.normalize('NFD', str(value or ''))
    return ''.join(ch for ch in normalized if unicodedata.category(ch) != 'Mn')


def _strip_html(value):
    normalized = html.unescape(str(value or ''))
    normalized = re.sub(r'<[^>]+>', ' ', normalized)
    normalized = normalized.replace('&nbsp;', ' ')
    return re.sub(r'\s+', ' ', normalized).strip()


def _expand_reference_blob(reference):
    raw = re.sub(r'\s+', ' ', str(reference or '').strip())
    if not raw:
        return []

    if re.match(r'^[1-3]?[A-Za-z]{1,4}\s+\d+$', raw):
        book_code, verse = raw.split()
        return [f'{book_code}.1:{verse}']

    parts = []
    active_book = ''
    active_chapter = ''
    for token in re.split(r'[;,]\s*|\s+', raw):
        token = token.strip()
        if not token:
            continue

        full_match = re.match(r'^([1-3]?[A-Za-z]{1,4})\.(\d+):(\d+(?:-\d+)?)$', token)
        if full_match:
            active_book = full_match.group(1)
            active_chapter = full_match.group(2)
            parts.append(f'{active_book}.{active_chapter}:{full_match.group(3)}')
            continue

        chapter_match = re.match(r'^(\d+):(\d+(?:-\d+)?)$', token)
        if chapter_match and active_book:
            active_chapter = chapter_match.group(1)
            parts.append(f'{active_book}.{active_chapter}:{chapter_match.group(2)}')
            continue

        verse_match = re.match(r'^(\d+(?:-\d+)?)$', token)
        if verse_match and active_book and active_chapter:
            parts.append(f'{active_book}.{active_chapter}:{verse_match.group(1)}')

    return _dedupe_preserve_order(parts)


def _normalize_lookup_word(value, language):
    value = str(value or '').strip()
    if not value:
        return ''

    allowed = []
    for ch in value:
        category = unicodedata.category(ch)
        if category.startswith('L') or category.startswith('M') or ch in {"'", '׳', '״'}:
            allowed.append(ch)
    compact = ''.join(allowed)
    if language == 'greek':
        compact = _strip_marks(compact).lower()
    else:
        compact = _strip_marks(compact)
        compact = compact.replace('׳', '').replace('״', '')
    return compact


def _glosses_from_text(raw):
    raw = str(raw or '').strip()
    if not raw:
        return []
    parts = [part.strip(' .;') for part in raw.split(',') if part.strip(' .;')]
    return parts[:12]


def _meaning_list(*values):
    ordered = []
    seen = set()
    for raw in values:
        text = str(raw or '').strip()
        if not text:
            continue
        normalized = text.replace(';', ',').replace('/', ',')
        for part in normalized.split(','):
            item = part.strip(' .;')
            if not item:
                continue
            if item.startswith('X '):
                item = item[2:].strip()
            item = item.replace('(', '').replace(')', '')
            item = re.sub(r'\s+', ' ', item).strip(' .;')
            if not item:
                continue
            lower_item = item.lower()
            if lower_item in seen:
                continue
            seen.add(lower_item)
            ordered.append(item)
    return ordered[:20]


def _parse_structured_definitions(full_entry_html):
    """Parse TBESG __N. numbered sense markers into a structured list of definitions.

    Each entry in the TBESG full_entry looks like:
      __1. <b>to watch over, guard, keep, preserve</b>: <ref='Mat.27.36'>Mat.27:36</ref>, ...
      __2. <b>to watch, give heed to, observe</b>: ...
    Returns a list of dicts with 'number', 'heading', 'summary', and 'references'.
    """
    raw = str(full_entry_html or '')
    if not raw:
        return []

    results = []
    # Split on numbered sense markers __1., __2., etc.
    parts = re.split(r'(?=__\d+\.)', raw)
    for part in parts:
        m = re.match(r'__(\d+)\.\s*(.*)', part, re.DOTALL)
        if not m:
            continue
        number = int(m.group(1))
        content = m.group(2).strip()

        # Extract the bold heading (primary sense definition)
        bold_match = re.search(r'<b>(.*?)</b>', content)
        heading = _strip_html(bold_match.group(1)) if bold_match else ''

        # Remove bold tag and synonym block <re>...</re> to get usage examples
        body = re.sub(r'<b>.*?</b>', '', content, count=1)
        body = re.sub(r'<re>.*?</re>', '', body, flags=re.DOTALL)

        # Extract scripture references: <ref='Mat.27.36'>Mat.27:36</ref>
        refs = []
        for ref_text in re.findall(r"<ref='[^']*'>([^<]+)</ref>", body):
            refs.extend(_expand_reference_blob(ref_text))
        refs = _dedupe_preserve_order(refs)

        # Clean body to plain text, strip leading colon/semicolon
        summary = _strip_html(body).strip()
        summary = re.sub(r'^\s*[;:]\s*', '', summary)
        summary = re.sub(r'\s+', ' ', summary).strip()

        if heading:
            results.append({
                'number': number,
                'heading': heading,
                'summary': summary,
                'references': refs[:20],
            })
    return results


def _clean_outline_label(value):
    text = _strip_html(value)
    text = re.sub(r'\s+', ' ', text).strip(' .;:')
    return text


def _grammar_label(value):
    grammar = str(value or '').strip()
    if not grammar:
        return ''

    if grammar.startswith('H:A'):
        return 'adjective'
    if grammar.startswith('H:V'):
        return 'verb'
    if grammar.startswith('H:N-M'):
        return 'masculine noun'
    if grammar.startswith('H:N-F'):
        return 'feminine noun'
    if grammar.startswith('H:N'):
        return 'noun'
    if grammar.startswith('G:V'):
        return 'verb'
    if grammar.startswith('G:N'):
        return 'noun'
    if grammar.startswith('G:A'):
        return 'adjective'
    return ''


def _outline_signature(nodes):
    return tuple(
        (
            str(node.get('label') or '').lower(),
            _outline_signature(node.get('children') or []),
        )
        for node in nodes or []
    )


def _strip_outline_grammar_labels(nodes):
    stripped = []
    for node in nodes or []:
        cleaned = dict(node)
        cleaned.pop('grammar_label', None)
        cleaned['children'] = _strip_outline_grammar_labels(cleaned.get('children') or [])
        stripped.append(cleaned)
    return stripped


def _parse_hebrew_outline_nodes(full_entry_html):
    raw = str(full_entry_html or '')
    if not raw:
        return []

    segments = re.split(r'<br\s*/?>', raw, flags=re.IGNORECASE)
    has_numbered_outline = any(re.match(r'\s*\d+[a-z]?\d*\)', _strip_html(segment)) for segment in segments)
    if not has_numbered_outline:
        label = _clean_outline_label(raw)
        if not label or label.lower().startswith('aramaic equivalent'):
            return []
        return [{
            'label': label,
            'children': [],
            'count': 0,
            'references': [],
            'reference_groups': [],
        }]

    roots = []
    stack = []
    for segment in segments:
        text = _clean_outline_label(segment)
        if not text or text.lower().startswith('aramaic equivalent'):
            continue
        match = re.match(r'^(\d+)([a-z]?)(\d*)\)\s*(.+)$', text, flags=re.IGNORECASE)
        if not match:
            continue

        letter = match.group(2)
        sub_number = match.group(3)
        if letter and sub_number:
            depth = 3
        elif letter:
            depth = 2
        else:
            depth = 1

        label = match.group(4).strip(' .;:')
        if not label:
            continue
        node = {
            'label': label,
            'children': [],
            'count': 0,
            'references': [],
            'reference_groups': [],
        }

        while len(stack) >= depth:
            stack.pop()
        if stack:
            stack[-1]['children'].append(node)
        else:
            roots.append(node)
        stack.append(node)

    return roots


def _greek_outline_label(marker_body, marker_depth):
    body = re.sub(r'<re>.*?</re>', '', str(marker_body or ''), flags=re.DOTALL)
    body = re.split(r'<br\s*/?>', body, maxsplit=1, flags=re.IGNORECASE)[0]
    body = re.split(r'<ref=', body, maxsplit=1)[0]

    bold_match = re.match(r'\s*<b>(.*?)</b>\s*:?', body, flags=re.DOTALL)
    if bold_match:
        return _clean_outline_label(bold_match.group(1))

    plain = _clean_outline_label(body)
    if marker_depth == 1:
        plain = re.split(r'\s*[;:]\s*', plain, maxsplit=1)[0]
    else:
        plain = re.split(r'\s*:\s*', plain, maxsplit=1)[0]
    return plain.strip(' .;:')


def _parse_greek_bold_outline_nodes(full_entry_html):
    raw = str(full_entry_html or '')
    if not raw:
        return []

    labels = []
    for bold_text in re.findall(r'<b>(.*?)</b>', raw, flags=re.DOTALL):
        label = _clean_outline_label(bold_text)
        if not label or re.search(r'[\u0370-\u03FF\u1F00-\u1FFF]', label):
            continue
        if label.lower() in {item.lower() for item in labels}:
            continue
        labels.append(label)

    if not labels:
        return []

    first_label = labels[0]
    children = [
        {
            'label': label,
            'children': [],
            'count': 0,
            'references': [],
            'reference_groups': [],
        }
        for label in labels[1:]
    ]
    return [{
        'label': first_label,
        'children': children,
        'count': 0,
        'references': [],
        'reference_groups': [],
    }]


def _parse_greek_outline_nodes(full_entry_html):
    raw = str(full_entry_html or '')
    if not raw:
        return []

    roots = []
    stack = []
    parts = re.split(r'(?=__\d+\.|__\([a-z]\))', raw, flags=re.IGNORECASE)
    for part in parts:
        top_match = re.match(r'__(\d+)\.\s*(.*)', part, flags=re.DOTALL)
        sub_match = re.match(r'__\(([a-z])\)\s*(.*)', part, flags=re.DOTALL | re.IGNORECASE)
        if top_match:
            depth = 1
            body = top_match.group(2)
        elif sub_match:
            depth = 2
            body = sub_match.group(2)
        else:
            continue

        label = _greek_outline_label(body, depth)
        if not label:
            continue
        refs = []
        for ref_text in re.findall(r"<ref='[^']*'>([^<]+)</ref>", body):
            refs.extend(_expand_reference_blob(ref_text))
        refs = _dedupe_preserve_order(refs)
        node = {
            'label': label,
            'children': [],
            'count': len(refs),
            'references': refs,
            'reference_groups': _chunked(refs, 3),
        }

        while len(stack) >= depth:
            stack.pop()
        if stack:
            stack[-1]['children'].append(node)
        else:
            roots.append(node)
        stack.append(node)

    return roots or _parse_greek_bold_outline_nodes(full_entry_html)


def _lexicon_outline_nodes(strongs_number, language, lexicon_entry):
    if language == 'greek':
        return _parse_greek_outline_nodes((lexicon_entry or {}).get('full_entry') or '')

    base_match = re.search(r'H\d+', str(strongs_number or ''))
    base_code = base_match.group(0) if base_match else _normalize_step_code(strongs_number)
    variant_codes = _variant_step_codes(base_code, 'hebrew') or [base_code]
    outline = []
    seen = set()
    for variant_code in variant_codes:
        entry = _lookup_step_lexicon_entry(variant_code, 'hebrew') or {}
        relation = str(entry.get('relation') or '').lower()
        if 'name of' in relation or 'part of' in relation:
            continue
        nodes = _parse_hebrew_outline_nodes(entry.get('full_entry') or '')
        if not nodes:
            continue
        signature = _outline_signature(nodes)
        if signature in seen:
            continue
        seen.add(signature)
        grammar_label = _grammar_label(entry.get('grammar') or '')
        if grammar_label:
            nodes = [dict(node) for node in nodes]
            nodes[0]['grammar_label'] = grammar_label
        outline.extend(nodes)

    if len(outline) <= 1:
        return _strip_outline_grammar_labels(outline)
    return outline


def _extract_refs_from_html(raw_html):
    text = _strip_html(raw_html)
    refs = []
    seen = set()
    for match in re.findall(r'\b(?:[1-3]?[A-Z][a-z]{1,3})\.\d+:\d+(?:[-,]\d+)?\b', text):
        if match in seen:
            continue
        seen.add(match)
        refs.append(match)
    return refs[:40]


def _dedupe_preserve_order(values):
    ordered = []
    seen = set()
    for value in values or []:
        normalized = str(value or '').strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(normalized)
    return ordered


def _chunked(values, size):
    items = list(values or [])
    if size <= 0:
        return [items] if items else []
    return [items[index:index + size] for index in range(0, len(items), size)]


def _normalize_step_code(raw_code):
    code = str(raw_code or '').strip().strip('{}[](),.;:')
    if not code:
        return ''
    return code.replace('=', '').strip()


def _normalize_strongs_base_code(raw_code):
    code = _normalize_step_code(raw_code).upper()
    match = re.match(r'^([GH])0*(\d+)', code)
    if not match:
        return code
    return f'{match.group(1)}{int(match.group(2))}'


def _extract_step_codes(value):
    ordered = []
    seen = set()
    for match in _STEP_CODE_RE.findall(str(value or '')):
        normalized = _normalize_step_code(match)
        if normalized and normalized not in seen:
            seen.add(normalized)
            ordered.append(normalized)
    return ordered


def _stepbible_book_code(book_name):
    code = BibleLibBibleBooks.abbreviation(BibleLibBibleBooks[book_name])
    if code[:1].isdigit():
        return code[:2] + code[2:].lower()
    return code[:1] + code[1:].lower()


def _stepbible_file_for_book(book_name):
    filename = _STEPBIBLE_OT_FILES.get(book_name) if is_ot_book(book_name) else _STEPBIBLE_NT_FILES.get(book_name)
    if not filename:
        raise KeyError(f'No STEPBible file mapped for {book_name}')
    return _stepbible_root() / 'Translators Amalgamated OT+NT' / filename


def _step_reference_to_display(reference_prefix):
    match = re.match(r'^([^.]+)\.(\d+)\.(\d+)(?:\(\d+\.\d+\))?$', str(reference_prefix or '').strip())
    if not match:
        return str(reference_prefix or '').strip()
    return f'{match.group(1)}.{match.group(2)}:{match.group(3)}'


def _parse_token_with_transliteration(value):
    raw = str(value or '').strip()
    match = re.match(r'^(.*?)\s*\((.*?)\)\s*$', raw)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return raw, ''


def _stepbible_index_cache_key(language, index_name):
    file_map = _STEPBIBLE_OT_FILES if language == 'hebrew' else _STEPBIBLE_NT_FILES
    directory = _stepbible_root() / 'Translators Amalgamated OT+NT'
    files = []
    for filename in dict.fromkeys(file_map.values()):
        path = directory / filename
        stat = path.stat()
        files.append((str(path), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))
    digest = hashlib.sha256(repr(files).encode('utf-8')).hexdigest()
    return f'bible_study:stepbible-{index_name}:v1:{language}:{digest}'


@lru_cache(maxsize=2)
def _stepbible_usage_index(language):
    cache_key = _stepbible_index_cache_key(language, 'usage')
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    file_map = _STEPBIBLE_OT_FILES if language == 'hebrew' else _STEPBIBLE_NT_FILES
    exact_usage = {}
    base_usage = {}
    seen_paths = set()

    for filename in file_map.values():
        if filename in seen_paths:
            continue
        seen_paths.add(filename)
        path = _stepbible_root() / 'Translators Amalgamated OT+NT' / filename
        with path.open('r', encoding='utf-8') as handle:
            for raw_line in handle:
                line = raw_line.rstrip('\n')
                if not line or line.startswith('#'):
                    continue
                ref_token = line.split('\t', 1)[0]
                if '#' not in ref_token:
                    continue
                reference = _step_reference_to_display(ref_token.split('#', 1)[0])
                if not reference:
                    continue
                for code in _dedupe_preserve_order(_extract_step_codes(line)):
                    exact_usage.setdefault(code, []).append(reference)
                    base_code = re.sub(r'([A-Za-z]+)$', '', code) or code
                    base_usage.setdefault(base_code, []).append(reference)
                    normalized_base_code = _normalize_strongs_base_code(base_code)
                    if normalized_base_code and normalized_base_code != base_code:
                        base_usage.setdefault(normalized_base_code, []).append(reference)

    result = {
        'exact': {code: _dedupe_preserve_order(refs) for code, refs in exact_usage.items()},
        'base': {code: _dedupe_preserve_order(refs) for code, refs in base_usage.items()},
    }
    cache.set(cache_key, result, ORIGINAL_TEXT_CACHE_TIMEOUT)
    return result


@lru_cache(maxsize=2)
def _stepbible_occurrence_index(language):
    file_map = _STEPBIBLE_OT_FILES if language == 'hebrew' else _STEPBIBLE_NT_FILES
    occurrences = defaultdict(Counter)
    for filename in dict.fromkeys(file_map.values()):
        path = _stepbible_root() / 'Translators Amalgamated OT+NT' / filename
        previous_reference = ''
        continued = set()
        with path.open('r', encoding='utf-8') as handle:
            for line in handle:
                columns = line.rstrip('\n').split('\t')
                match = re.match(r'^([^.]+\.\d+\.\d+)(?:\([^)]*\))?(?:\[[^]]*\])?(?:\{[^}]*\})?#\d+=([^\t]+)', columns[0])
                if not match:
                    continue
                reference, text_type = match.groups()
                if language == 'hebrew':
                    if len(columns) < 5 or text_type.startswith('X'):
                        continue
                    tags = columns[4]
                else:
                    if len(columns) < 6 or not re.search(r'\bNA28\b', columns[5]):
                        continue
                    tags = columns[3].partition('=')[0]
                codes = {_normalize_strongs_base_code(code) for code in _extract_step_codes(tags)}
                if reference != previous_reference:
                    continued = set()
                for code in codes - continued:
                    occurrences[code][reference] += 1
                continued = {
                    _normalize_strongs_base_code(code)
                    for code in re.findall(r'([HG]\d+[A-Za-z]*)\}?\+', tags)
                }
                previous_reference = reference
    return occurrences


@lru_cache(maxsize=2)
def _stepbible_occurrence_totals(language):
    cache_key = _stepbible_index_cache_key(language, 'totals')
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    result = {
        code: {'count': sum(verses.values()), 'verse_count': len(verses)}
        for code, verses in _stepbible_occurrence_index(language).items()
    }
    cache.set(cache_key, result, ORIGINAL_TEXT_CACHE_TIMEOUT)
    return result


def ground_text_occurrences(code):
    code = _normalize_strongs_base_code(code)
    if not re.fullmatch(r'[HG]\d+', code):
        raise ValueError("Invalid Strong's number.")
    language = 'hebrew' if code.startswith('H') else 'greek'
    verses = _stepbible_occurrence_index(language).get(code, {})
    return [
        {
            'label': _step_reference_to_display(reference) + (f' ({count}x)' if count > 1 else ''),
            'reference': _step_reference_to_display(reference),
            'reference_system': 'english',
        }
        for reference, count in verses.items()
    ]


def _clean_hebrew_surface(value):
    cleaned = str(value or '').replace('/', '').replace('\\', '').strip()
    return re.sub(r'\s+', ' ', cleaned)


def _clean_translation_label(value):
    normalized = str(value or '').replace('/', ' ').strip()
    normalized = normalized.split('»', 1)[0]
    normalized = normalized.split('|', 1)[0]
    normalized = normalized.split('@', 1)[0]
    normalized = normalized.replace('<', '[').replace('>', ']')
    return re.sub(r'\s+', ' ', normalized)


_HEBREW_LETTER_INFO = {
    'א': ('Aleph', 'silent / glottal', 1, 'ox'),
    'ב': ('Bet', 'b / v', 2, 'house'),
    'ג': ('Gimel', 'g', 3, 'camel'),
    'ד': ('Dalet', 'd', 4, 'door'),
    'ה': ('He', 'h', 5, 'window / breath'),
    'ו': ('Vav', 'v / w', 6, 'hook'),
    'ז': ('Zayin', 'z', 7, 'weapon'),
    'ח': ('Chet', 'ch', 8, 'fence'),
    'ט': ('Tet', 't', 9, 'traditional image varies'),
    'י': ('Yod', 'y', 10, 'hand'),
    'כ': ('Kaf', 'k / ch', 20, 'palm'),
    'ך': ('Final Kaf', 'ch', 20, 'palm'),
    'ל': ('Lamed', 'l', 30, 'goad'),
    'מ': ('Mem', 'm', 40, 'water'),
    'ם': ('Final Mem', 'm', 40, 'water'),
    'נ': ('Nun', 'n', 50, 'fish'),
    'ן': ('Final Nun', 'n', 50, 'fish'),
    'ס': ('Samekh', 's', 60, 'support'),
    'ע': ('Ayin', 'silent / glottal', 70, 'eye'),
    'פ': ('Pe', 'p / f', 80, 'mouth'),
    'ף': ('Final Pe', 'f', 80, 'mouth'),
    'צ': ('Tsadi', 'ts', 90, 'traditional image varies'),
    'ץ': ('Final Tsadi', 'ts', 90, 'traditional image varies'),
    'ק': ('Qof', 'q / k', 100, 'traditional image varies'),
    'ר': ('Resh', 'r', 200, 'head'),
    'ש': ('Shin / Sin', 'sh / s', 300, 'tooth'),
    'ת': ('Tav', 't', 400, 'mark'),
}

_HEBREW_LETTER_RE = re.compile(r'[\u05D0-\u05EA]')
_HEBREW_COMPONENT_RE = re.compile(
    r'(?P<strong>[GH]\d+[A-Za-z]?)(?:=(?P<value>[^=/{}/\\]+))?(?:=(?P<gloss>[^/{}/\\]+))?'
)
_HEBREW_TAGGED_PUNCTUATION = {
    'H9014': '־', 'H9015': '׀', 'H9016': '׃', 'H9019': '׆',
}
_HEBREW_SERVICE_MEANINGS = {
    'H9001': {'en': 'and, but, in order that, so that, because', 'nl': 'en, maar, opdat, zodat, doordat'},
    'H9002': {'en': 'and, but, in order that, so that, because', 'nl': 'en, maar, opdat, zodat, doordat'},
    'H9003': {'en': 'in, on, at, with, by, against, during', 'nl': 'in, op, bij, met, door, tegen, tijdens'},
    'H9004': {'en': 'like, as, according to', 'nl': 'zoals, als, volgens'},
    'H9005': {'en': 'to, for, toward', 'nl': 'aan, voor, naar, tot'},
    'H9006': {'en': 'from, out of, more than', 'nl': 'van, uit, meer dan'},
    'H9007': {'en': 'who, which, that', 'nl': 'die, dat, welke'},
    'H9008': {'en': 'question marker', 'nl': 'vraagpartikel'},
    'H9009': {'en': 'the', 'nl': 'de, het'},
    'H9011': {'en': 'toward, to', 'nl': 'naar, richting'},
    'H9012': {'en': 'emphasis or volition', 'nl': 'nadruk of wens'},
    'H9013': {'en': 'emphasis', 'nl': 'nadruk'},
}
_HEBREW_WAW_SUFFIX_MEANINGS = {
    'Ps3m': {'en': 'his, its', 'nl': 'zijn, ervan'},
    'Os3m': {'en': 'him, it', 'nl': 'hem, het'},
    'Ss3m': {'en': 'he, it', 'nl': 'hij, het'},
}
_HEBREW_TRADITIONAL_IMAGES_NL = {
    'ox': 'os', 'house': 'huis', 'camel': 'kameel', 'door': 'deur',
    'window / breath': 'raam / adem', 'hook': 'haak', 'weapon': 'wapen',
    'fence': 'omheining', 'traditional image varies': 'traditioneel verschillend',
    'hand': 'hand', 'palm': 'handpalm', 'goad': 'ossenprikkel', 'water': 'water',
    'fish': 'vis', 'support': 'steun', 'eye': 'oog', 'mouth': 'mond',
    'tooth': 'tand', 'head': 'hoofd', 'mark': 'teken',
}
_HEBREW_LETTER_NAMES_NL = {
    'Aleph': 'Alef', 'Final Kaf': 'Eind-Kaf', 'Final Mem': 'Eind-Mem',
    'Final Nun': 'Eind-Noen', 'Final Pe': 'Eind-Pe', 'Final Tsadi': 'Eind-Tsadi',
    'Samekh': 'Samech', 'Qof': 'Kof', 'Resh': 'Resj', 'Shin': 'Sjin', 'Sin': 'Sin',
}


def _hebrew_letter_data(text):
    letters = []
    text = str(text or '')
    for character in text:
        if character in _HEBREW_LETTER_INFO:
            name, sound, value, image = _HEBREW_LETTER_INFO[character]
            letters.append({
                'glyph': character,
                'name': name,
                'sound': sound,
                'value': value,
                'traditional_image': image,
            })
        elif unicodedata.category(character).startswith('M') and letters:
            letters[-1]['glyph'] += character
    vowels = {
        '\u05b0': 'ə / ∅', '\u05b1': 'ĕ', '\u05b2': 'ă', '\u05b3': 'ŏ',
        '\u05b4': 'i', '\u05b5': 'ē', '\u05b6': 'e', '\u05b7': 'a',
        '\u05b8': 'ā', '\u05b9': 'ō', '\u05ba': 'ō', '\u05bb': 'u', '\u05c7': 'o',
    }
    for letter in letters:
        glyph = letter['glyph']
        if glyph[0] == 'ש':
            if '\u05c2' in glyph:
                letter['name'], letter['sound'] = 'Sin', 's'
            elif '\u05c1' in glyph:
                letter['name'], letter['sound'] = 'Shin', 'sh'
        if '\u05bc' in glyph:
            hard_sounds = {'ב': 'b', 'כ': 'k', 'ך': 'k', 'פ': 'p', 'ף': 'p'}
            letter['sound'] = hard_sounds.get(glyph[0], letter['sound'])
        vowel = next((vowels[mark] for mark in glyph if mark in vowels), '')
        if glyph[0] == 'ו' and (vowel == 'ō' or ('\u05bc' in glyph and not vowel)):
            letter['sound'] = vowel or 'ū'
        else:
            letter['sound'] += vowel
    return letters


def _hebrew_consonants(letters):
    final_forms = str.maketrans('ךםןףץ', 'כמנפצ')
    return ''.join(letter['glyph'][0] for letter in letters).translate(final_forms)


def _hebrew_lemma_stems(lemma):
    letters = _hebrew_letter_data(lemma)
    variants = {_hebrew_consonants(letters)}
    for index, letter in enumerate(letters[1:-1], 1):
        if letter['glyph'][0] == 'ו' and any(mark in letter['glyph'] for mark in ('\u05b9', '\u05bc')):
            variants.add(_hebrew_consonants(letters[:index] + letters[index + 1:]))
    if _hebrew_consonants(letters).endswith('ה'):
        variants.update(stem[:-1] for stem in list(variants))
    return {stem for stem in variants if len(stem) >= 2}


def _hebrew_surface_stems(letters):
    consonants = _hebrew_consonants(letters)
    variants = {consonants}
    for index, letter in enumerate(letters[1:-1], 1):
        if (
            letter['glyph'][0] == 'י'
            and '\u05b4' in letters[index - 1]['glyph']
            and not any(
                mark in letter['glyph']
                for mark in '\u05b0\u05b1\u05b2\u05b3\u05b4\u05b5\u05b6\u05b7\u05b8\u05b9\u05ba\u05bb\u05bc\u05c7'
            )
        ):
            variants.add(consonants[:index] + consonants[index + 1:])
    return variants


def _hebrew_lemma_missing_letters(component):
    lemma_letters = _hebrew_letter_data(component.get('lemma'))
    lemma = _hebrew_consonants(lemma_letters)
    surface = _hebrew_consonants(component.get('letters') or [])
    if len(lemma) < 3 or len(surface) != len(lemma) - 1:
        return []
    possible_indices = [
        index for index in range(len(lemma))
        if lemma[:index] + lemma[index + 1:] == surface
    ]
    if len(possible_indices) != 1:
        return []
    return [
        {'glyph': letter['glyph'][0], 'missing': index == possible_indices[0]}
        for index, letter in enumerate(lemma_letters)
    ]


def _hebrew_missing_lemma_letter(component, prefix):
    code = str(prefix.get('morphology_code') or '')
    if (
        prefix.get('role') != 'prefix'
        or prefix.get('analysis_origin') != 'inferred'
        or not re.fullmatch(r'H?V[a-zN][wiju][123][mfc][sp]', code)
    ):
        return []
    comparison = _hebrew_lemma_missing_letters(component)
    if not comparison:
        return []
    missing_index = next(index for index, letter in enumerate(comparison) if letter['missing'])
    lemma_letters = _hebrew_letter_data(component.get('lemma'))
    surface_letters = component.get('letters') or []
    if (
        code.lstrip('H').startswith('Vq') and missing_index == 0
        and comparison[missing_index]['glyph'] == 'נ'
        and '\u05bc' not in surface_letters[0]['glyph']
    ):
        return []
    if (
        missing_index == 1 and comparison[missing_index]['glyph'] == 'ו'
        and not any(mark in lemma_letters[1]['glyph'] for mark in ('\u05b9', '\u05bc'))
    ):
        return []
    return comparison


def _hebrew_missing_noun_lemma_letter(component, ending):
    if (
        ending.get('role') != 'suffix'
        or ending.get('analysis_origin') != 'inferred'
        or ending.get('gloss') not in {'Plural ending', 'Dual ending', 'Feminine construct ending'}
        or not re.fullmatch(r'H?Nc[fmb][spd][ac]', str(ending.get('morphology_code') or ''))
    ):
        return []
    lemma_letters = _hebrew_letter_data(component.get('lemma'))
    lemma = _hebrew_consonants(lemma_letters)
    if (
        len(lemma) < 3 or not lemma.endswith('ה')
        or _hebrew_consonants(component.get('letters') or []) != lemma[:-1]
    ):
        return []
    return [
        {'glyph': letter['glyph'][0], 'missing': index == len(lemma_letters) - 1}
        for index, letter in enumerate(lemma_letters)
    ]


def _parse_hebrew_word_components(raw_components, raw_surface='', raw_grammar=''):
    components = []
    component_grammars = {}
    for match in _HEBREW_COMPONENT_RE.finditer(str(raw_components or '')):
        strongs_number = _normalize_step_code(match.group('strong'))
        value = str(match.group('value') or '').strip()
        gloss = str(match.group('gloss') or '').strip(' :;')
        value_is_hebrew = bool(_HEBREW_LETTER_RE.search(value))
        punctuation = value if value == _HEBREW_TAGGED_PUNCTUATION.get(strongs_number) and value in str(raw_surface or '') else ''
        component = {
            'strongs_number': strongs_number,
            'analysis_origin': 'stepbible',
            'surface': value if value_is_hebrew else '',
            'morphology_code': '' if value_is_hebrew or punctuation else value,
            'gloss': _clean_translation_label(gloss).strip(' :;\t'),
        }
        if punctuation:
            component['display_surface'] = punctuation
        component['morphology_description'] = _hebrew_morphology_description(component['morphology_code'])

        numeric_match = re.match(r'^H(\d+)', strongs_number)
        numeric_code = int(numeric_match.group(1)) if numeric_match else 0
        if 9001 <= numeric_code <= 9010:
            component['role'] = 'prefix'
        elif 9011 <= numeric_code <= 9013:
            component['role'] = 'suffix'
        elif 9014 <= numeric_code <= 9019:
            component['role'] = 'grammatical'
        elif 9020 <= numeric_code <= 9049:
            component['role'] = 'suffix'
        elif strongs_number in {'H0853', 'H0854'}:
            component['role'] = 'grammatical'
        elif component['surface']:
            component['role'] = 'root'
        else:
            component['role'] = 'grammatical'
        component['letters'] = _hebrew_letter_data(component['surface'])
        component['gematria_value'] = sum(letter['value'] for letter in component['letters'])
        components.append(component)

    surface_parts = [
        _clean_hebrew_surface(part)
        for part in re.split(r'[/\\]', str(raw_surface or ''))
        if _HEBREW_LETTER_RE.search(part)
    ]
    surface_components = [
        component for component in components
        if component['surface'] or re.fullmatch(r'[A-Za-z][A-Za-z0-9]*', component['morphology_code'])
    ]
    if len(surface_parts) == len(surface_components):
        for component, surface in zip(surface_components, surface_parts):
            component['lemma'] = component['surface']
            component['surface'] = surface
            component['letters'] = _hebrew_letter_data(surface)
            component['gematria_value'] = sum(letter['value'] for letter in component['letters'])

        grammar_parts = str(raw_grammar or '').split('/')
        if len(grammar_parts) == len(surface_components):
            for component, grammar in zip(surface_components, grammar_parts):
                component_grammars[id(component)] = grammar
                if component['role'] == 'root' and re.fullmatch(r'H?(?:Rd?|T[nrc])', grammar):
                    component['role'] = 'grammatical'

    for component in components:
        if component['strongs_number'] in {'H9017', 'H9018'}:
            for letter in component['letters']:
                letter['is_section_marker'] = True
            component['gematria_value'] = 0

    def split_component(component, count, role, code, gloss, description, *, at_end=False):
        letters = component['letters']
        part_letters = letters[-count:] if at_end else letters[:count]
        remaining = letters[:-count] if at_end else letters[count:]
        part = {
            'strongs_number': '',
            'analysis_origin': 'inferred',
            'role': role,
            'surface': ''.join(letter['glyph'] for letter in part_letters),
            'letters': part_letters,
            'gematria_value': sum(letter['value'] for letter in part_letters),
            'morphology_code': code,
            'gloss': gloss,
            'morphology_description': description,
        }
        position = components.index(component)
        components.insert(position + int(at_end), part)
        component['letters'] = remaining
        component['surface'] = ''.join(letter['glyph'] for letter in remaining)
        component['gematria_value'] = sum(letter['value'] for letter in remaining)

    verb_code = next((
        code for code in str(raw_grammar or '').split('/')
        if re.match(r'^H?Vt', code)
    ), '')
    if verb_code:
        for component in list(components):
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            consonants = ''.join(letter['glyph'][0] for letter in component['letters'])
            lemma_consonants = ''.join(letter['glyph'][0] for letter in _hebrew_letter_data(component['lemma']))
            prefix_consonants = consonants[:2]
            matches = consonants[2:] == lemma_consonants or (
                verb_code.lstrip('H') == 'Vtw3fs'
                and _normalize_strongs_base_code(component['strongs_number']) == 'H3320'
                and lemma_consonants == 'יצב' and consonants == 'תתצב'
            )
            if prefix_consonants not in {'הת', 'מת', 'ית', 'תת', 'את', 'נת'} or not matches:
                continue
            prefix_letters = component['letters'][:2]
            prefix = {
                'strongs_number': '',
                'analysis_origin': 'inferred',
                'role': 'prefix',
                'surface': ''.join(letter['glyph'] for letter in prefix_letters),
                'letters': prefix_letters,
                'gematria_value': sum(letter['value'] for letter in prefix_letters),
                'morphology_code': verb_code,
                'gloss': 'Hitpael stem prefix',
                'morphology_description': (
                    'Hitpael (Hithpael) verb-stem formation, not a separate word or a fixed translation. '
                    'This stem often expresses reflexive or repeated action; its meaning depends on the verb and context.'
                ),
            }
            components.insert(components.index(component), prefix)
            component['letters'] = component['letters'][2:]
            component['surface'] = ''.join(letter['glyph'] for letter in component['letters'])
            component['gematria_value'] = sum(letter['value'] for letter in component['letters'])

    person_prefix_code = None
    for code in str(raw_grammar or '').split('/'):
        person_prefix_code = re.match(r'^H?V[a-zN][wiju]([123])([mfc])([sp])$', code)
        if person_prefix_code:
            break
    if person_prefix_code:
        person, gender, number = person_prefix_code.groups()
        possible_prefixes = {
            '1': {'s': {'א'}, 'p': {'נ'}}[number],
            '2': {'ת'},
            '3': {'m': {'י'}, 'f': {'ת'}, 'c': {'י', 'ת'}}[gender],
        }[person]
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            consonants = _hebrew_consonants(component['letters'])
            stems = _hebrew_lemma_stems(component['lemma'])
            if not consonants or consonants[0] not in possible_prefixes:
                continue
            suffix_count = 0
            if number == 'p' and gender == 'f' and person in {'2', '3'}:
                if consonants.endswith('נה'):
                    suffix_count = 2
                elif consonants.endswith('נ') and '\u05b8' in component['letters'][-1]['glyph']:
                    suffix_count = 1
            elif number == 's' and gender == 'f' and person == '2':
                if consonants.endswith('י'):
                    suffix_count = 1
            elif number == 'p' and gender in {'m', 'c'} and person in {'2', '3'}:
                if consonants.endswith('ו') and '\u05bc' in component['letters'][-1]['glyph']:
                    suffix_count = 1
            stem = consonants[1:-suffix_count] if suffix_count else consonants[1:]
            lemma = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
            stem_letters = component['letters'][1:-suffix_count] if suffix_count else component['letters'][1:]
            matches = bool(_hebrew_surface_stems(stem_letters) & stems) or (
                lemma.endswith('ה')
                and stem.endswith('י') and stem[:-1] in stems
            )
            if person_prefix_code.group(0).lstrip('H').startswith('Vq') and stem_letters:
                matches = matches or (
                    (lemma.startswith('נ') or lemma == 'לקח')
                    and stem == lemma[1:] and '\u05bc' in stem_letters[0]['glyph']
                ) or (
                    lemma == 'הלכ' and stem == 'לכ'
                ) or (
                    len(lemma) == 3 and lemma.startswith('י')
                    and stem == lemma[1:] and '\u05b5' in component['letters'][0]['glyph']
                ) or (
                    lemma.endswith('ננ') and stem == lemma[:-1]
                    and '\u05bc' in stem_letters[-1]['glyph']
                )
            if person_prefix_code.group(0).lstrip('H').startswith('Vh') and stem_letters:
                matches = matches or (
                    lemma.startswith('י') and stem == lemma[1:]
                    and '\u05b9' in component['letters'][0]['glyph']
                    and '\u05b4' in stem_letters[0]['glyph']
                )
            if person_prefix_code.group(0).lstrip('H').startswith('Vp') and len(stem_letters) == 4:
                matches = matches or (
                    len(lemma) == 3 and lemma[1] == 'ו' and stem == lemma + lemma[-1]
                    and '\u05b9' in stem_letters[1]['glyph']
                )
            if person_prefix_code.group(0).lstrip('H').startswith('VN') and stem_letters:
                matches = matches or (
                    len(lemma) == 3 and lemma[-1] == lemma[-2]
                    and stem == lemma[:-1]
                    and stem_letters[0]['glyph'][0] in 'אהחע'
                    and '\u05b8' in stem_letters[0]['glyph']
                )
            if not matches:
                continue
            split_component(
                component, 1, 'prefix', person_prefix_code.group(0),
                'Verb person prefix', 'Verb conjugation prefix.',
            )
            if suffix_count:
                split_component(
                    component, suffix_count, 'suffix', person_prefix_code.group(0),
                    'Verb conjugation ending', 'Verb conjugation ending.',
                    at_end=True,
                )
            break

    imperative_code = next((
        re.fullmatch(r'H?Vqv2([mf])([sp])', code)
        for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Vqv2([mf])([sp])', code)
    ), None)
    if imperative_code:
        gender, number = imperative_code.groups()
        ending = {('m', 'p'): 'ו', ('f', 's'): 'י', ('f', 'p'): 'נה'}.get((gender, number), '')
        for component in components:
            if not ending or component['role'] != 'root' or not component.get('lemma'):
                continue
            letters = component['letters']
            consonants = _hebrew_consonants(letters)
            if not consonants.endswith(ending) or len(letters) <= len(ending):
                continue
            if ending == 'ו' and '\u05bc' not in letters[-1]['glyph']:
                continue
            if ending == 'י' and '\u05b4' not in letters[-2]['glyph']:
                continue
            stems_match = bool(
                _hebrew_surface_stems(letters[:-len(ending)]) & _hebrew_lemma_stems(component['lemma'])
            )
            if (
                ending == 'י' and _normalize_strongs_base_code(component['strongs_number']) == 'H5375'
                and _hebrew_consonants(_hebrew_letter_data(component['lemma'])) == 'נשא'
                and consonants[:-1] == 'שא'
            ):
                stems_match = True
            if not stems_match:
                continue
            split_component(
                component, len(ending), 'suffix', imperative_code.group(0),
                'Verb conjugation ending', 'Verb conjugation ending.', at_end=True,
            )
            break

    hiphil_participle = next((
        re.fullmatch(r'H?Vhrm([sp])([ac])', code)
        for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Vhrm([sp])([ac])', code)
    ), None)
    if hiphil_participle:
        number, state = hiphil_participle.groups()
        ending = ('ימ' if state == 'a' else 'י') if number == 'p' else ''
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            letters = component['letters']
            if len(letters) < 3 or letters[0]['glyph'][0] != 'מ':
                continue
            consonants = _hebrew_consonants(letters)
            if ending and not consonants.endswith(ending):
                continue
            stem_letters = letters[1:-len(ending)] if ending else letters[1:]
            if not stem_letters:
                continue
            stems = _hebrew_lemma_stems(component['lemma'])
            surface_stems = _hebrew_surface_stems(stem_letters)
            matches = bool(surface_stems & stems)
            if stem_letters[0]['glyph'][0] == 'ו' and '\u05b9' in stem_letters[0]['glyph']:
                matches = matches or any('י' + stem[1:] in stems for stem in surface_stems)
            if matches:
                split_component(
                    component, 1, 'prefix', hiphil_participle.group(0),
                    'Hiphil participle prefix', 'Hiphil participle formation.',
                )
                if ending:
                    split_component(
                        component, len(ending), 'suffix', hiphil_participle.group(0),
                        'Participle ending', 'Participle plural ending.', at_end=True,
                    )
                break

    piel_participle = next((
        code for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Vprms[ac]', code)
    ), '')
    if piel_participle:
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            letters = component['letters']
            if (
                len(letters) > 1 and letters[0]['glyph'][0] == 'מ'
                and _hebrew_surface_stems(letters[1:]) & _hebrew_lemma_stems(component['lemma'])
            ):
                split_component(
                    component, 1, 'prefix', piel_participle,
                    'Piel participle prefix', 'Piel participle formation.',
                )
                break

    qal_participle = next((
        re.fullmatch(r'H?Vqrmp([ac])', code)
        for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Vqrmp([ac])', code)
    ), None)
    if qal_participle:
        ending = 'ימ' if qal_participle.group(1) == 'a' else 'י'
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            letters = component['letters']
            if len(letters) <= len(ending) or not _hebrew_consonants(letters).endswith(ending):
                continue
            if not (_hebrew_surface_stems(letters[:-len(ending)]) & _hebrew_lemma_stems(component['lemma'])):
                continue
            split_component(
                component, len(ending), 'suffix', qal_participle.group(0),
                'Participle ending', 'Participle plural ending.', at_end=True,
            )
            break

    perfect_code = next((
        re.fullmatch(r'H?V([qhpN])[pq]([123])([mfc])([sp])', code)
        for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?V([qhpN])[pq]([123])([mfc])([sp])', code)
    ), None)
    if perfect_code:
        stem_type, person, gender, number = perfect_code.groups()
        endings = {
            ('1', 'c', 's'): 'תי', ('1', 'c', 'p'): 'נו',
            ('2', 'm', 's'): 'ת', ('2', 'f', 's'): 'ת',
            ('2', 'm', 'p'): 'תמ', ('2', 'f', 'p'): 'תנ',
            ('3', 'c', 'p'): 'ו', ('3', 'm', 'p'): 'ו', ('3', 'f', 'p'): 'ו',
            ('3', 'f', 's'): 'ה',
        }
        ending = endings.get((person, gender, number), '')
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            if stem_type == 'N':
                letters = component['letters']
                consonants = _hebrew_consonants(letters)
                lemma = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
                niphal_ending = (
                    'תה' if ending == 'ה' and lemma.endswith(('ה', 'א'))
                    and consonants.endswith('תה') else ending
                )
                if ending == 'ה' and lemma.endswith('ה') and niphal_ending != 'תה':
                    continue
                if (
                    not consonants.startswith('נ')
                    or (not ending and (person, gender, number) != ('3', 'm', 's'))
                    or (niphal_ending and not consonants.endswith(niphal_ending))
                ):
                    continue
                stem_letters = letters[1:-len(niphal_ending)] if niphal_ending else letters[1:]
                if not stem_letters:
                    continue
                stems = _hebrew_surface_stems(stem_letters)
                expected_stems = _hebrew_lemma_stems(component['lemma'])
                if lemma.endswith('ה'):
                    expected_stems.add(lemma[:-1] + 'י')
                assimilated_nun = lemma.startswith('נ') and (
                    '\u05bc' in stem_letters[0]['glyph']
                    or (
                        stem_letters[0]['glyph'][0] in 'אהחע'
                        and any(mark in letters[0]['glyph'] for mark in '\u05b4\u05b6\u05b7')
                    )
                )
                if assimilated_nun:
                    expected_stems.add(lemma[1:])
                    if lemma.endswith('ה'):
                        expected_stems.update((lemma[1:-1], lemma[1:-1] + 'י'))
                if (
                    len(lemma) == 3 and lemma[-1] == lemma[-2]
                    and ('\u05b8' in letters[0]['glyph'] or '\u05bc' in stem_letters[-1]['glyph'])
                ):
                    expected_stems.add(lemma[:-1])
                if lemma.startswith('י') and (
                    '\u05b9' in letters[0]['glyph'] or '\u05bc' in stem_letters[0]['glyph']
                ):
                    expected_stems.add(lemma[1:])
                matches = bool(stems & expected_stems)
                if lemma.startswith('י') and stem_letters[0]['glyph'][0] == 'ו':
                    matches = matches or (
                        '\u05b9' in stem_letters[0]['glyph']
                        and any('י' + stem[1:] in expected_stems for stem in stems)
                    )
                if not matches:
                    continue
                split_component(
                    component, 1, 'prefix', perfect_code.group(0),
                    'Niphal stem prefix', 'Niphal verb-stem formation.',
                )
                if niphal_ending:
                    split_component(
                        component, len(niphal_ending), 'suffix', perfect_code.group(0),
                        'Verb conjugation ending', 'Verb conjugation ending.', at_end=True,
                    )
                break
            if not ending:
                letters = component['letters']
                if (
                    (stem_type, person, gender, number) == ('h', '3', 'm', 's')
                    and len(letters) > 1 and letters[0]['glyph'][0] == 'ה'
                    and _hebrew_surface_stems(letters[1:]) & _hebrew_lemma_stems(component['lemma'])
                ):
                    split_component(
                        component, 1, 'prefix', perfect_code.group(0),
                        'Hiphil stem prefix', 'Hiphil verb-stem formation.',
                    )
                    break
                continue
            consonants = _hebrew_consonants(component['letters'])
            if not consonants.endswith(ending):
                continue
            lemma = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
            if ending == 'ה' and lemma.endswith('ה'):
                continue
            remaining = consonants[:-len(ending)]
            stems = _hebrew_lemma_stems(component['lemma'])
            stem_prefix = stem_type == 'h' and remaining.startswith('ה')
            comparison = remaining[1:] if stem_prefix else remaining
            matches = comparison in stems or (
                stem_prefix and comparison.startswith('ו')
                and 'י' + comparison[1:] in stems
            ) or (
                _hebrew_consonants(_hebrew_letter_data(component['lemma'])).endswith('ה')
                and comparison.endswith('י') and comparison[:-1] in stems
            ) or (
                stem_prefix and lemma.startswith(('נ', 'י')) and comparison == lemma[1:]
                and len(component['letters']) > 1
                and '\u05bc' in component['letters'][1]['glyph']
            )
            if not matches:
                continue
            if stem_prefix:
                split_component(
                    component, 1, 'prefix', perfect_code.group(0),
                    'Hiphil stem prefix', 'Hiphil verb-stem formation.',
                )
            split_component(
                component, len(ending), 'suffix', perfect_code.group(0),
                'Verb conjugation ending', 'Verb conjugation ending.',
                at_end=True,
            )
            break

    niphal_participle = next((
        re.fullmatch(r'H?VNr([mfc])([sp])([ac])', code)
        for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?VNr([mfc])([sp])([ac])', code)
    ), None)
    if niphal_participle:
        gender, number, _ = niphal_participle.groups()
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            consonants = _hebrew_consonants(component['letters'])
            if not consonants.startswith('נ'):
                continue
            endings = ('ימ',) if gender == 'm' and number == 'p' else (
                ('ות', 'ת') if gender == 'f' and number == 'p' else ('',)
            )
            for ending in endings:
                stem = consonants[1:-len(ending)] if ending and consonants.endswith(ending) else (
                    consonants[1:] if not ending else ''
                )
                if stem not in _hebrew_lemma_stems(component['lemma']):
                    continue
                split_component(
                    component, 1, 'prefix', niphal_participle.group(0),
                    'Niphal stem prefix', 'Niphal verb-stem formation.',
                )
                if ending:
                    split_component(
                        component, len(ending), 'suffix', niphal_participle.group(0),
                        'Participle ending', 'Participle plural ending.',
                        at_end=True,
                    )
                break
            break

    niphal_infinitive = next((
        code for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?VNcc', code)
    ), '')
    if niphal_infinitive:
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            letters = component['letters']
            lemma = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
            consonants = _hebrew_consonants(letters)
            if (
                len(letters) > 2 and consonants.startswith('הו') and lemma.startswith('י')
                and 'י' + consonants[2:] == lemma and '\u05bc' in letters[1]['glyph']
            ):
                split_component(
                    component, 1, 'prefix', niphal_infinitive,
                    'Niphal infinitive prefix', 'Niphal infinitive formation.',
                )
                break

    noun_code = next((
        code for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Ncfsc', code)
    ), '')
    if noun_code:
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            consonants = _hebrew_consonants(component['letters'])
            lemma_consonants = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
            if (
                str(raw_grammar or '').split('/') == ['HNcfsc', 'Sp2fs']
                and _normalize_strongs_base_code(component['strongs_number']) == 'H269'
                and lemma_consonants == 'אחות' and consonants == 'אחיות'
                and any(part['strongs_number'] == 'H9022' for part in components)
            ):
                split_component(
                    component, 2, 'suffix', 'HNcfpc',
                    'Plural ending', 'Noun plural ending.',
                    at_end=True,
                )
                break
            if (
                lemma_consonants.endswith('ה')
                and len(lemma_consonants) > 2
                and consonants.endswith('ת')
                and consonants[:-1] in _hebrew_lemma_stems(component['lemma'])
            ):
                split_component(
                    component, 1, 'suffix', noun_code,
                    'Feminine construct ending', 'Feminine singular construct ending.',
                    at_end=True,
                )
                break
    numbered_noun_code = next((
        code for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Nc[fmb][pd][ac]', code)
    ), '')
    if numbered_noun_code:
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            consonants = _hebrew_consonants(component['letters'])
            gender = numbered_noun_code[-3]
            number = numbered_noun_code[-2]
            state = numbered_noun_code[-1]
            endings = (('י',) if state == 'c' else ('ימ',)) if number == 'd' else (
                ('ותי', 'תי', 'ות', 'ת') if gender == 'f' and state == 'c' else (
                    ('ות', 'ת') if gender == 'f' else (('י',) if state == 'c' else ('ימ',))
                )
            )
            lemma_consonants = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
            stems = _hebrew_lemma_stems(component['lemma'])
            if (
                gender == 'f' and number == 'p' and lemma_consonants == 'בת'
                and _normalize_strongs_base_code(component['strongs_number']) == 'H1323'
            ):
                stems.add('בנ')
            if (
                gender == 'f' and number == 'p' and lemma_consonants == 'אחות'
                and _normalize_strongs_base_code(component['strongs_number']) == 'H269'
            ):
                stems.update(('אח', 'אחי'))
            if (
                gender == 'f' and number == 'p' and lemma_consonants == 'חטאת'
                and _normalize_strongs_base_code(component['strongs_number']) == 'H2403'
            ):
                stems.add('חטא')
            for ending in endings:
                matches_lemma = consonants[:-len(ending)] in stems
                plural_lemma = (
                    gender == 'f' and number == 'p' and state == 'a' and ending == 'ות'
                    and consonants == lemma_consonants and len(consonants) >= 4
                    and '\u05b9' in component['letters'][-2]['glyph']
                )
                if consonants.endswith(ending) and (matches_lemma or plural_lemma):
                    split_component(
                        component, len(ending), 'suffix', numbered_noun_code,
                        'Dual ending' if number == 'd' else 'Plural ending',
                        'Noun dual ending.' if number == 'd' else 'Noun plural ending.',
                        at_end=True,
                    )
                    break
            else:
                continue
            break

    adjective_code = next((
        re.fullmatch(r'H?Aa([mf])([sp])([ac])', code)
        for code in str(raw_grammar or '').split('/')
        if re.fullmatch(r'H?Aa([mf])([sp])([ac])', code)
    ), None)
    if adjective_code:
        gender, number, state = adjective_code.groups()
        endings = {
            ('f', 's', 'a'): ('ה',), ('f', 's', 'c'): ('ת',),
            ('m', 'p', 'a'): ('ימ',), ('m', 'p', 'c'): ('י',),
            ('f', 'p', 'a'): ('ות', 'ת'), ('f', 'p', 'c'): ('ות', 'ת'),
        }.get((gender, number, state), ())
        for component in components:
            if component['role'] != 'root' or not component.get('lemma'):
                continue
            consonants = _hebrew_consonants(component['letters'])
            lemma = _hebrew_consonants(_hebrew_letter_data(component['lemma']))
            for ending in endings:
                if (
                    not lemma.endswith('ה') and consonants.endswith(ending)
                    and consonants[:-len(ending)] in _hebrew_lemma_stems(component['lemma'])
                ):
                    split_component(
                        component, len(ending), 'suffix', adjective_code.group(0),
                        'Adjective ending', 'Adjective gender or number ending.',
                        at_end=True,
                    )
                    break
            else:
                continue
            break

    grammar_parts = str(raw_grammar or '').split('/')
    if (
        any(re.fullmatch(r'H?Vq[pq]1cs', code) for code in grammar_parts)
        and any(re.fullmatch(r'H?Sp[123][mfc][sp]', code) for code in grammar_parts)
    ):
        for component in components:
            letters = component['letters']
            lemma = _hebrew_consonants(_hebrew_letter_data(component.get('lemma')))
            if (
                component['role'] == 'root' and len(letters) == 2
                and len(lemma) == 3 and lemma[1] in 'וי' and lemma[-1] == 'ת'
                and _hebrew_consonants(letters) == lemma[0] + lemma[-1]
                and '\u05bc' in letters[-1]['glyph'] and '\u05b4' in letters[-1]['glyph']
            ):
                letters[-1]['possible_overlap_role'] = 'suffix'
    for index, component in enumerate(components):
        if component['role'] == 'root' and str(raw_grammar or '').startswith('H'):
            grammar = component_grammars.get(id(component), '')
            incomplete = _hebrew_analysis_may_be_incomplete(raw_surface, raw_grammar, components)
            comparison = (
                _hebrew_missing_lemma_letter(component, components[index - 1])
                if index and not incomplete else []
            )
            ending = components[index + 1] if index + 1 < len(components) else {}
            if not comparison and re.fullmatch(r'H?V[a-zN][a-z][123][mfc][sp]', grammar):
                has_verb_ending = (
                    ending.get('role') == 'suffix'
                    and ending.get('analysis_origin') == 'inferred'
                    and ending.get('morphology_code') == grammar
                    and ending.get('gloss') == 'Verb conjugation ending'
                )
                if not incomplete and (
                    has_verb_ending or re.fullmatch(r'H?Vq(?:v2ms|[pq]3ms)', grammar)
                ):
                    comparison = _hebrew_lemma_missing_letters(component)
            if not comparison and index + 1 < len(components):
                comparison = _hebrew_missing_noun_lemma_letter(component, ending)
            if comparison:
                component['lemma_letter_comparisons'] = [{'source': 'stepbible', 'letters': comparison}]
        meanings = _HEBREW_SERVICE_MEANINGS.get(component['strongs_number'])
        if component['role'] == 'suffix' and _hebrew_consonants(component['letters']) == 'ו':
            meanings = _HEBREW_WAW_SUFFIX_MEANINGS.get(component['morphology_code'], meanings)
            if (
                component['analysis_origin'] == 'inferred'
                and component['gloss'] == 'Verb conjugation ending'
                and re.fullmatch(r'H?V[a-zN][a-z]3[mfc]p', component['morphology_code'])
            ):
                meanings = {'en': 'they (verb ending)', 'nl': 'zij (werkwoordsuitgang)'}
            elif (
                component['analysis_origin'] == 'inferred'
                and component['gloss'] == 'Verb conjugation ending'
                and re.fullmatch(r'H?V[a-zN][a-z]2[mfc]p', component['morphology_code'])
            ):
                meanings = {'en': 'you plural (verb ending)', 'nl': 'jullie (werkwoordsuitgang)'}
        if meanings:
            component['possible_meanings'] = meanings
    return components


@lru_cache(maxsize=1)
def _hebrew_morphology_catalog():
    path = _stepbible_root() / 'Morphology codes' / (
        'TEHMC - Translators Expansion of Hebrew Morphology Codes - STEPBible.org CC BY.txt'
    )
    if not path.exists():
        logging.getLogger(__name__).error('STEPBible Hebrew morphology codes not found: %s.', path)
        return {}, {}

    descriptions = {}
    attributes_by_code = {}
    current_code = ''
    awaiting_description = False
    try:
        with path.open('r', encoding='utf-8') as handle:
            for raw_line in handle:
                line = raw_line.rstrip('\n')
                stripped = line.strip()
                if stripped == '$':
                    current_code = ''
                    awaiting_description = False
                    continue

                full_match = re.match(r'^([A-Z][A-Za-z0-9]*)\s+Function=(.*)$', stripped)
                if full_match:
                    current_code = full_match.group(1)
                    attributes_by_code[current_code] = {
                        match.group(1): match.group(2).split(' (hence', 1)[0].strip()
                        for match in re.finditer(
                            r'(?:^|;)\s*(Function|Stem|Form|Person|Gender|Number|State)=([^;]+)',
                            'Function=' + full_match.group(2),
                        )
                    }
                    description = _format_hebrew_morphology_attributes(full_match.group(2))
                    if description:
                        descriptions[current_code] = description
                    awaiting_description = not bool(description)
                    continue

                tab_columns = stripped.split('\t')
                if len(tab_columns) >= 3:
                    brief_code = re.match(r'^(?:\d+:)?([A-Za-z][A-Za-z0-9]*)$', tab_columns[0].strip())
                    if brief_code:
                        descriptions.setdefault(brief_code.group(1), tab_columns[2].strip())
                        continue

                brief_match = re.match(r'^\d+:([A-Za-z][A-Za-z0-9]*)\s+\S+\s+(.+)$', stripped)
                if brief_match:
                    descriptions.setdefault(brief_match.group(1), brief_match.group(2).strip())
                    continue

                if current_code and awaiting_description and stripped and not stripped.startswith(('Example:', '"')):
                    descriptions[current_code] = stripped
                    awaiting_description = False
    except OSError:
        logging.getLogger(__name__).exception('Could not read STEPBible Hebrew morphology codes from %s.', path)
        return {}, {}
    return descriptions, attributes_by_code


def _hebrew_morphology_descriptions():
    return _hebrew_morphology_catalog()[0]


def _format_hebrew_morphology_attributes(raw_attributes):
    attributes = {}
    for field in str(raw_attributes or '').split(';'):
        key, separator, value = field.partition('=')
        if separator:
            attributes[key.strip()] = value.strip()
        elif field.strip() and 'Function' not in attributes:
            attributes['Function'] = field.strip()
    function = attributes.get('Function', '')
    form = attributes.get('Form', '')
    if not function:
        return ''

    names = {
        'Noun': 'noun', 'Verb': 'verb', 'Preposition': 'preposition',
        'Suffix': 'suffix', 'Prefix': 'prefix', 'Particle': 'particle',
        'Conjunction': 'conjunction', 'Adjective': 'adjective', 'Pronoun': 'pronoun',
        'Punctuation': 'punctuation', 'Article': 'article', 'Numeral': 'numeral',
    }
    function_name = names.get(function, function.lower())
    if function == 'Noun' and form == 'Proper':
        parts = ['proper noun']
    elif function == 'Noun' and form == 'Common':
        parts = ['common noun']
    elif form:
        form_names = {
            'Definite': 'definite', 'Personal': 'personal', 'Directional': 'directional',
            'Demonstrative': 'demonstrative', 'Interrogative': 'interrogative',
        }
        parts = [form_names.get(form, form.lower()), function_name]
    else:
        parts = [function_name]

    for key, label in (
        ('Person', {'First': 'first person', 'Second': 'second person', 'Third': 'third person'}),
        ('Gender', {'Masculine': 'masculine', 'Feminine': 'feminine', 'Common': 'common gender'}),
        ('Number', {'Singular': 'singular', 'Plural': 'plural', 'Dual': 'dual'}),
        ('State', {'Absolute': 'absolute', 'Construct': 'construct'}),
        ('Tense', {'Perfect': 'perfect', 'Imperfect': 'imperfect', 'Participle': 'participle'}),
        ('Stem', {}),
    ):
        value = attributes.get(key)
        if value:
            parts.append(label.get(value, value.lower()))
    return ', '.join(parts)


def _hebrew_morphology_description(code):
    normalized = str(code or '').strip()
    if not normalized:
        return ''
    descriptions = _hebrew_morphology_descriptions()
    return descriptions.get(normalized) or descriptions.get('H' + normalized, '')


_HEBREW_MORPHOLOGY_DUTCH = {
    'Verb': 'werkwoord', 'Noun': 'zelfstandig naamwoord', 'Adjective': 'bijvoeglijk naamwoord',
    'Suffix': 'suffix', 'Pronoun': 'voornaamwoord', 'Particle': 'partikel',
    'Preposition': 'voorzetsel', 'Conjunction': 'voegwoord', 'Adverb': 'bijwoord',
    'Imperfect': 'imperfectum (doorgaans een onvoltooide handeling)', 'Perfect': 'perfectum',
    'Consecutive Perfect': 'perfectum consecutivum',
    'Consecutive Imperfect': 'imperfectum consecutivum',
    'Conjunction+Imperfect': 'voegwoord met imperfectum',
    'Participle': 'deelwoord', 'Participle passive': 'passief deelwoord',
    'Infinitive': 'infinitief', 'Imperative': 'gebiedende wijs',
    'Common': 'algemeen', 'Proper': 'eigennaam', 'Personal': 'persoonlijk',
    'Numerical': 'telwoord', 'Numerical position': 'rangtelwoord',
    'Gentilic': 'volksaanduiding', 'Title': 'titel', 'Interrogative': 'vragend',
    'Definite': 'bepaald', 'Directional': 'richting aanduidend',
    'Paragogic Hé': 'paragogische hé', 'Paragogic Nun': 'paragogische nun',
    'Conditional': 'voorwaardelijk', 'Interjection': 'tussenwerpsel',
    'Demonstrative': 'aanwijzend', 'Negative': 'ontkennend',
    'Object indicator': 'aanduiding van het lijdend voorwerp',
    'Relative': 'betrekkelijk', 'Consecutive': 'opeenvolgend',
    'Definite article (Aramaic)': 'bepaald lidwoord (Aramees)',
    'Definite article (Hebrew)': 'bepaald lidwoord (Hebreeuws)',
    'First': '1e persoon', 'Second': '2e persoon', 'Third': '3e persoon',
    'Masculine': 'mannelijk', 'Feminine': 'vrouwelijk',
    'Either gender': 'geslacht niet onderscheiden', 'Location': 'plaatsnaam',
    'Singular': 'enkelvoud', 'Plural': 'meervoud', 'Dual': 'tweevoud',
    'Absolute': 'status absolutus', 'Construct': 'status constructus',
}
_HEBREW_MORPHOLOGY_LABELS = {
    'Function': ('Woordsoort', 'Function'), 'Stem': ('Werkwoordsvorm', 'Verb stem'),
    'Form': ('Vorm', 'Form'), 'Person': ('Persoon', 'Person'),
    'Gender': ('Geslacht', 'Gender'), 'Number': ('Getal', 'Number'),
    'State': ('Status', 'State'),
}


def _structured_hebrew_morphology(code, language):
    normalized = str(code or '').strip()
    has_language = len(normalized) > 1 and normalized[0] in {'H', 'A'} and normalized[1].isupper()
    full_code = normalized if has_language else language + normalized
    attributes = _hebrew_morphology_catalog()[1].get(full_code)
    if not attributes:
        return []

    positions = {}
    verb = re.fullmatch(
        r'([HA])?V([A-Za-z])([A-Za-z])(?:(?:([123])([mfc])([sp]))|'
        r'(?:([mfb])([spd])([acd]))|([ac]))', normalized,
    )
    if verb and attributes.get('Function') == 'Verb':
        positions = {
            'Function': 'V', 'Stem': verb[2], 'Form': verb[3],
            'Person': verb[4] or '', 'Gender': verb[5] or verb[7] or '',
            'Number': verb[6] or verb[8] or '', 'State': verb[9] or verb[10] or '',
        }
    noun = re.fullmatch(r'([HA])?N(c)([mfb])([spd])([acd])', normalized)
    if noun and attributes.get('Function') == 'Noun':
        positions = {
            'Function': 'N', 'Form': noun[2], 'Gender': noun[3],
            'Number': noun[4], 'State': noun[5],
        }
    suffix = re.fullmatch(r'([HA])?S(p)([123])([mfb])([sp])', normalized)
    if suffix and attributes.get('Function') == 'Suffix':
        positions = {
            'Function': 'S', 'Form': suffix[2], 'Person': suffix[3],
            'Gender': suffix[4], 'Number': suffix[5],
        }

    parts = []
    if has_language:
        parts.append({
            'code': normalized[0],
            'label_nl': 'Taal', 'label_en': 'Language',
            'value_nl': 'Hebreeuws' if normalized[0] == 'H' else 'Aramees',
            'value_en': 'Hebrew' if normalized[0] == 'H' else 'Aramaic',
        })
    for field, (label_nl, label_en) in _HEBREW_MORPHOLOGY_LABELS.items():
        value = attributes.get(field)
        if not value:
            continue
        parts.append({
            'code': positions.get(field, ''),
            'label_nl': label_nl, 'label_en': label_en,
            'value_nl': (
                'soortnaam' if field == 'Form' and value == 'Common' and attributes.get('Function') == 'Noun'
                else _HEBREW_MORPHOLOGY_DUTCH.get(value, value)
            ),
            'value_en': value,
            'is_hebrew_stem': field == 'Stem' and full_code.startswith('H'),
        })
    return parts


def _hebrew_morphology_details(raw_grammar, raw_surface=''):
    details = []
    language = 'H'
    for code in str(raw_grammar or '').split('/'):
        code = code.strip()
        if not code:
            continue
        if len(code) > 1 and code[0] in {'H', 'A'} and code[1].isupper():
            language = code[0]
        description = _hebrew_morphology_catalog()[0].get(language + code, '') or _hebrew_morphology_description(code)
        detail = {
            'code': code,
            'description': description,
            'parts': _structured_hebrew_morphology(code, language),
        }
        if re.match(r'^H?V', code):
            stem = re.search(r'\b(Qal|Niphal|Piel|Pual|Hiphil|Hophal|Hithpael)\b', description, re.IGNORECASE)
            if stem:
                detail['stem'] = stem.group(1).capitalize()
        details.append(detail)
    surfaces = [
        _clean_hebrew_surface(part)
        for part in re.split(r'[/\\]', str(raw_surface or ''))
        if _HEBREW_LETTER_RE.search(part)
    ]
    if len(surfaces) == len(details):
        for detail, surface in zip(details, surfaces):
            detail['surface'] = surface
    return details


@lru_cache(maxsize=2)
def _stepbible_lexicon(language):
    base = _stepbible_root() / 'Lexicons'
    path = base / (
        'TBESH - Translators Brief lexicon of Extended Strongs for Hebrew - STEPBible.org CC BY.txt'
        if language == 'hebrew'
        else 'TBESG - Translators Brief lexicon of Extended Strongs for Greek - STEPBible.org CC BY.txt'
    )
    exact = {}
    bare_to_first = {}  # maps bare numeric code (e.g. G5083) to first suffixed key found
    with path.open('r', encoding='utf-8') as handle:
        for raw_line in handle:
            line = raw_line.rstrip('\n')
            if not line or not line[:1] in {'G', 'H'}:
                continue
            columns = line.split('\t')
            if len(columns) < 8:
                continue
            variant_codes = _extract_step_codes(columns[1] if len(columns) > 1 else '')
            display_code = _normalize_step_code(
                (variant_codes[0] if variant_codes else '')
                or columns[2]
                or columns[0]
            )
            if not display_code:
                continue
            entry = {
                'strongs_number': display_code,
                'relation': str(columns[1] if len(columns) > 1 else '').strip(),
                'lemma': _clean_hebrew_surface(columns[3]) if language == 'hebrew' else str(columns[3] or '').strip(),
                'transliteration': str(columns[4] or '').strip(),
                'grammar': str(columns[5] or '').strip(),
                'short_gloss': _clean_translation_label(columns[6] or ''),
                'definition': _strip_html(columns[7] if len(columns) > 7 else ''),
                'full_entry': str(columns[7] if len(columns) > 7 else ''),
                'references': _extract_refs_from_html(columns[7] if len(columns) > 7 else ''),
            }
            exact[display_code] = entry
            # Register bare code (strip trailing letters like G, H, I) pointing to
            # the first suffixed variant so that bare-code lookups still work.
            bare = re.sub(r'[A-Za-z]+$', '', display_code)
            if bare and bare != display_code and bare not in bare_to_first:
                bare_to_first[bare] = display_code
    # Merge bare aliases into the dict so lookups hit in O(1)
    for bare, first_key in bare_to_first.items():
        if bare not in exact:
            exact[bare] = exact[first_key]
    return exact


@lru_cache(maxsize=2)
def _open_scriptures_dictionary(language):
    base = _open_scriptures_root()
    if language == 'greek':
                return _load_js_dictionary(base / 'greek' / 'strongs-greek-dictionary.js', 'strongsGreekDictionary')
    return _load_js_dictionary(base / 'hebrew' / 'strongs-hebrew-dictionary.js', 'strongsHebrewDictionary')


def _lookup_open_scriptures_entry(code, language):
    normalized = _normalize_step_code(code)
    if not normalized:
        return None

    dictionary = _open_scriptures_dictionary(language)
    candidates = [normalized, _normalize_strongs_base_code(normalized)]

    base = re.sub(r'([A-Za-z_]+)$', '', normalized)
    if base:
        candidates.extend([base, _normalize_strongs_base_code(base)])

    for candidate in _dedupe_preserve_order(candidates):
        if candidate in dictionary:
            return dictionary[candidate]
    return None


def _lookup_step_lexicon_entry(code, language):
    normalized = _normalize_step_code(code)
    if not normalized:
        return None

    lexicon = _stepbible_lexicon(language)
    if normalized in lexicon:
        return lexicon[normalized]

    if '_' in normalized:
        base = normalized.split('_', 1)[0]
        if base in lexicon:
            return lexicon[base]

    base = re.sub(r'([A-Za-z]+)$', '', normalized)
    if base in lexicon:
        return lexicon[base]

    return None


@lru_cache(maxsize=16384)
def _variant_step_codes(base_code, language):
    lexicon = _stepbible_lexicon(language)
    pattern = re.compile(r'^' + re.escape(str(base_code or '')) + r'[A-Za-z]+$')
    return sorted(
        key for key in lexicon.keys()
        if pattern.match(key)
    )


def _first_usage_reference(strongs_number, language):
    normalized = _normalize_step_code(strongs_number)
    if not normalized:
        return ''

    lookup_language = language
    if normalized.startswith('H'):
        lookup_language = 'hebrew'
    elif normalized.startswith('G'):
        lookup_language = 'greek'

    usage_index = _stepbible_usage_index(lookup_language)
    exact_references = usage_index['exact'].get(normalized) or []
    if exact_references:
        return exact_references[0]

    base_code = re.sub(r'([A-Za-z_]+)$', '', normalized) or normalized
    for candidate in _dedupe_preserve_order([base_code, _normalize_strongs_base_code(base_code)]):
        base_references = usage_index['base'].get(candidate) or []
        if base_references:
            return base_references[0]
    return ''


def _variant_label(value):
    text = str(value or '').strip()
    if not text:
        return ''
    if ':' in text:
        text = text.split(':', 1)[1].strip()
    return text.replace('_', ' ')


def _hebrew_translation_counts(strongs_number):
    match = re.search(r'[GH]\d+', str(strongs_number or ''))
    base_code = match.group(0) if match else _normalize_step_code(strongs_number)
    if not base_code:
        return []

    usage_index = _stepbible_usage_index('hebrew')
    counts = []
    for variant_code in _variant_step_codes(base_code, 'hebrew'):
        references = list(usage_index['exact'].get(variant_code) or [])
        if not references:
            continue
        entry = _lookup_step_lexicon_entry(variant_code, 'hebrew') or {}
        label = _variant_label(entry.get('short_gloss') or entry.get('definition') or variant_code)
        if not label:
            continue
        counts.append({
            'label': label,
            'count': len(references),
            'references': references,
            'reference_groups': _chunked(references, 3),
        })

    if counts:
        return counts

    base_references = list(usage_index['base'].get(base_code) or [])
    if not base_references:
        return []

    base_entry = _lookup_step_lexicon_entry(base_code, 'hebrew') or {}
    base_label = _variant_label(base_entry.get('short_gloss') or base_entry.get('definition') or base_code)

    return [{
        'label': base_label,
        'count': len(base_references),
        'references': base_references,
        'reference_groups': _chunked(base_references, 3),
    }]


def _candidate_outline_meanings(structured_definitions, possible_translations):
    headings = _dedupe_preserve_order(
        definition.get('heading')
        for definition in (structured_definitions or [])
        if definition.get('heading')
    )
    return headings or _dedupe_preserve_order(possible_translations)


def _candidate_translation_counts(structured_definitions):
    counts = []
    for definition in structured_definitions or []:
        references = _dedupe_preserve_order(definition.get('references') or [])
        if not references:
            continue
        label = str(definition.get('heading') or definition.get('summary') or '').strip()
        if not label:
            continue
        counts.append({
            'label': label,
            'count': len(references),
            'references': references,
            'reference_groups': _chunked(references, 3),
        })
    return counts


def _displayable_usage_summary(summary):
    text = re.sub(r'\s+', ' ', str(summary or '')).strip(' ,;:')
    if not text:
        return ''
    if re.search(r'[\u0370-\u03FF\u1F00-\u1FFF\u0590-\u05FF\uFB1D-\uFB4F]', text):
        return ''
    if re.search(r'\b(?:Mat|Mrk|Mar|Luk|Jhn|Joh|Act|Rom|Cor|Gal|Eph|Php|Col|Th|Tim|Tit|Phm|Heb|Jas|Jam|Pet|Pe|Jn|Jude|Ju|Rev)\.?\s*\d', text):
        return ''
    return text


def _candidate_usage_outline(candidate):
    lexicon_outline = candidate.get('lexicon_outline') or []
    if lexicon_outline:
        return lexicon_outline

    outline = []
    for definition in candidate.get('structured_definitions') or []:
        label = str(definition.get('heading') or '').strip()
        references = _dedupe_preserve_order(definition.get('references') or [])
        summary = str(definition.get('summary') or '').strip()
        if references and summary:
            reference_text = '|'.join(re.escape(reference) for reference in references)
            summary = re.sub(r'\b(?:' + reference_text + r')\b[,;:\s]*', '', summary).strip(' ,;:')
        summary = _displayable_usage_summary(summary)
        if not label and not summary and not references:
            continue
        outline.append({
            'number': definition.get('number') or len(outline) + 1,
            'label': label,
            'summary': summary,
            'count': len(references),
            'references': references,
            'reference_groups': _chunked(references, 3),
        })

    if outline:
        return outline

    translation_counts = candidate.get('translation_counts') or []
    if translation_counts:
        return [
            {
                'number': index + 1,
                'label': str(item.get('label') or '').strip(),
                'summary': '',
                'count': int(item.get('count') or 0),
                'references': list(item.get('references') or []),
                'reference_groups': list(item.get('reference_groups') or []),
            }
            for index, item in enumerate(translation_counts)
            if str(item.get('label') or '').strip() or item.get('references') or item.get('reference_groups')
        ]

    return [
        {
            'number': index + 1,
            'label': str(label or '').strip(),
            'summary': '',
            'count': 0,
            'references': [],
            'reference_groups': [],
        }
        for index, label in enumerate(candidate.get('outline_meanings') or [])
        if str(label or '').strip()
    ]


def _candidate_word_type(derivation, grammar):
    grammar_type = str(grammar or '').split(':', 1)[-1].strip()
    match = re.match(r'([A-Za-z]+)', grammar_type)
    type_codes = {
        'N': 'noun',
        'V': 'verb',
        'A': 'adjective',
        'Adv': 'adverb',
        'Prep': 'preposition',
        'Intj': 'interjection',
        'Conj': 'conjunction',
        'DemP': 'demonstrative_pronoun',
        'PerP': 'personal_pronoun',
        'Intg': 'interrogative_pronoun',
        'IndP': 'indefinite_pronoun',
        'RelP': 'relative_pronoun',
        'Part': 'particle',
        'Cond': 'conditional_particle',
        'Neg': 'negative_particle',
    }
    part_of_speech = type_codes.get(match.group(1).strip() if match else '')
    is_primitive_root = bool(re.search(r'\bprimitive root\b', str(derivation or ''), re.IGNORECASE))
    kind = 'primitive_root' if is_primitive_root else part_of_speech
    if not kind:
        return {}
    return {'kind': kind, 'part_of_speech': part_of_speech or ''}


def _candidate_core_payload(strongs_number, language, row_data, primary=False):
    lexicon_entry = _lookup_step_lexicon_entry(strongs_number, language) or {}
    os_entry = _lookup_open_scriptures_entry(strongs_number, language) or {}
    base_code = re.search(r'[GH]\d+', str(strongs_number or ''))
    normalized_code = base_code.group(0) if base_code else str(strongs_number or '')
    lemma = str((row_data.get('lemma') if primary else '') or lexicon_entry.get('lemma') or '')
    transliteration = str((row_data.get('transliteration') if primary else '') or lexicon_entry.get('transliteration') or os_entry.get('translit') or os_entry.get('xlit') or '')
    short_gloss = str((row_data.get('translation_label') if primary else '') or lexicon_entry.get('short_gloss') or '')
    definition = str(os_entry.get('strongs_def') or (row_data.get('definition') if primary else '') or lexicon_entry.get('definition') or short_gloss)
    kjv_definition = str(os_entry.get('kjv_def') or short_gloss)
    word_type = _candidate_word_type(os_entry.get('derivation'), lexicon_entry.get('grammar') or row_data.get('grammar'))
    letters = (
        _hebrew_letter_data(lemma)
        if language == 'hebrew' and word_type.get('kind') == 'primitive_root'
        else []
    )
    possible_translations = _meaning_list(short_gloss, kjv_definition, lexicon_entry.get('short_gloss') or '')
    structured_definitions = _parse_structured_definitions(lexicon_entry.get('full_entry') or '')
    lexicon_outline = _lexicon_outline_nodes(strongs_number, language, lexicon_entry)
    return {
        'strongs_number': normalized_code,
        'first_reference': _first_usage_reference(normalized_code, language),
        'language': 'Hebrew' if language == 'hebrew' else 'Greek',
        'lemma': lemma,
        'transliteration': transliteration,
        'pronunciation': str(os_entry.get('pron') or ''),
        'word_type': word_type,
        'letters': letters,
        'gematria_value': sum(
            int(letter.get('value') or 0) for letter in letters
            if not letter.get('is_section_marker')
        ),
        'definition': definition,
        'kjv_definition': kjv_definition,
        'derivation': str(os_entry.get('derivation') or ''),
        'glosses': possible_translations[:12],
        'possible_translations': possible_translations,
        'structured_definitions': structured_definitions,
        'lexicon_outline': lexicon_outline,
        'grammar': str(row_data.get('grammar') or lexicon_entry.get('grammar') or ''),
        'references': _dedupe_preserve_order(lexicon_entry.get('references') or []),
        'lexicon_summary': _strip_html(lexicon_entry.get('full_entry') or ''),
        'blueletter_url': 'https://www.blueletterbible.org/lexicon/{}/kjv/{}/0-1/'.format(
            normalized_code.lower(),
            'wlc' if language == 'hebrew' else 'tr',
        ),
        'ncv_url': ncv_strong_url(normalized_code),
    }


def _related_root_words(derivation, language, exclude_code):
    root_words = []
    seen = set()
    for code in _extract_step_codes(derivation):
        match = re.search(r'[GH]\d+', code)
        normalized_code = match.group(0) if match else _normalize_step_code(code)
        if not normalized_code or normalized_code == exclude_code or normalized_code in seen:
            continue
        seen.add(normalized_code)
        related = _candidate_core_payload(normalized_code, language, {}, primary=False)
        letters = _hebrew_letter_data(related['lemma']) if language == 'hebrew' else []
        root_words.append({
            'strongs_number': related['strongs_number'],
            'first_reference': related.get('first_reference') or _first_usage_reference(related['strongs_number'], language),
            'lemma': related['lemma'],
            'transliteration': related['transliteration'],
            'pronunciation': related['pronunciation'],
            'word_type': related['word_type'],
            'letters': letters,
            'gematria_value': sum(
                int(letter.get('value') or 0) for letter in letters
                if not letter.get('is_section_marker')
            ),
            'definition': related['definition'],
            'kjv_definition': related['kjv_definition'],
            'usage_outline': _candidate_usage_outline(related),
            'possible_meanings': _candidate_outline_meanings(
                related.get('structured_definitions') or [],
                related.get('possible_translations') or [],
            ),
            'blueletter_url': related['blueletter_url'],
            'ncv_url': related['ncv_url'],
        })
        if len(root_words) >= 4:
            break
    return root_words


def _lxx_hebrew_equivalents(strongs_number, language):
    if language != 'greek':
        return []

    normalized = _normalize_step_code(strongs_number)
    if not normalized:
        return []

    entry = _lxx_greek_to_hebrew_index().get(normalized) or {}
    candidates = entry.get('hebrewCandidates') if isinstance(entry, dict) else []
    if not isinstance(candidates, list):
        return []

    normalized_candidates = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        strongs_code = _normalize_step_code(item.get('strong'))
        if not strongs_code:
            continue
        lexicon_entry = _lookup_step_lexicon_entry(strongs_code, 'hebrew') or {}
        open_scriptures = _lookup_open_scriptures_entry(strongs_code, 'hebrew') or {}
        definition = str(
            lexicon_entry.get('definition')
            or open_scriptures.get('strongs_def')
            or ''
        ).strip()
        possible_translations = _meaning_list(
            lexicon_entry.get('short_gloss') or '',
            open_scriptures.get('kjv_def') or '',
            definition,
        )
        structured_definitions = _parse_structured_definitions(lexicon_entry.get('full_entry') or '')
        usage_outline = _lexicon_outline_nodes(strongs_code, 'hebrew', lexicon_entry)
        normalized_candidates.append({
            'strong': strongs_code,
            'first_reference': _first_usage_reference(strongs_code, 'hebrew'),
            'lemma': str(item.get('lemma') or lexicon_entry.get('lemma') or '').strip(),
            'transliteration': str(
                item.get('transliteration')
                or lexicon_entry.get('transliteration')
                or open_scriptures.get('translit')
                or open_scriptures.get('xlit')
                or ''
            ).strip(),
            'pronunciation': str(open_scriptures.get('pron') or ''),
            'word_type': _candidate_word_type(open_scriptures.get('derivation'), lexicon_entry.get('grammar')),
            'original_occurrences': _stepbible_occurrence_totals('hebrew').get(
                _normalize_strongs_base_code(strongs_code), {'count': 0, 'verse_count': 0}),
            'definition': definition,
            'possible_meanings': _candidate_outline_meanings(structured_definitions, possible_translations),
            'usage_outline': usage_outline,
            'blueletter_url': 'https://www.blueletterbible.org/lexicon/{}/kjv/wlc/0-1/'.format(
                strongs_code.lower(),
            ),
            'ncv_url': ncv_strong_url(strongs_code),
            'count': int(item.get('count') or 0),
            'percentage': float(item.get('percentage') or 0),
            'confidence': int(item.get('confidence') or 0),
        })
    return normalized_candidates


def _attach_hebrew_outline_counts(outline, translation_counts):
    if not outline or not translation_counts:
        return outline

    def find_best_node(nodes, target_label):
        target = target_label.lower().strip()
        best = None
        best_score = 0

        def walk(node):
            nonlocal best, best_score
            n_lbl = str(node.get('label') or '').lower().strip()
            score = 0
            if target == n_lbl:
                score = 10
            elif target in n_lbl or n_lbl in target:
                score = 5
            elif any(len(w) >= 3 and w in n_lbl for w in re.findall(r'[a-z]+', target)):
                score = 2
            if score > best_score:
                best_score = score
                best = node
            for child in node.get('children', []):
                walk(child)

        for root in nodes:
            walk(root)
        return best if best_score > 0 else None

    if len(outline) == len(translation_counts):
        for node, item in zip(outline, translation_counts):
            node['count'] = int(item.get('count') or 0)
            node['references'] = list(item.get('references') or [])
            node['reference_groups'] = list(item.get('reference_groups') or [])
    else:
        for item in translation_counts:
            matched_node = find_best_node(outline, str(item.get('label') or ''))
            if matched_node and not matched_node.get('count'):
                matched_node['count'] = int(item.get('count') or 0)
                matched_node['references'] = list(item.get('references') or [])
                matched_node['reference_groups'] = list(item.get('reference_groups') or [])

        def rollup(node):
            if node.get('children'):
                child_refs = []
                child_count = 0
                for child in node['children']:
                    rollup(child)
                    child_count += child.get('count', 0)
                    child_refs.extend(child.get('references', []))
                if child_count > 0:
                    node['count'] = child_count
                    node['references'] = _dedupe_preserve_order(child_refs)
                    node['reference_groups'] = _chunked(node['references'], 3)

        for root in outline:
            rollup(root)

    total_count = sum(node.get('count', 0) for node in outline)
    if total_count == 0 and outline:
        merged_refs = []
        for item in translation_counts:
            total_count += int(item.get('count') or 0)
            merged_refs.extend(item.get('references') or [])
        if total_count > 0:
            outline[0]['count'] = total_count
            outline[0]['references'] = _dedupe_preserve_order(merged_refs)
            outline[0]['reference_groups'] = _chunked(outline[0]['references'], 3)

    return outline


def _candidate_payload(strongs_number, language, row_data, primary=False):
    candidate = _candidate_core_payload(strongs_number, language, row_data, primary=primary)
    candidate['original_occurrences'] = _stepbible_occurrence_totals(language).get(
        _normalize_strongs_base_code(strongs_number), {'count': 0, 'verse_count': 0})
    candidate['source_strongs_number'] = _normalize_step_code(strongs_number)
    candidate['outline_meanings'] = _candidate_outline_meanings(
        candidate.get('structured_definitions') or [],
        candidate.get('possible_translations') or [],
    )
    candidate['reference_groups'] = _chunked(candidate.get('references') or [], 3)
    candidate['translation_counts'] = _candidate_translation_counts(candidate.get('structured_definitions') or [])
    if language == 'hebrew':
        if not candidate['translation_counts']:
            candidate['translation_counts'] = _hebrew_translation_counts(strongs_number)
            if candidate['translation_counts']:
                merged_references = []
                for item in candidate['translation_counts']:
                    merged_references.extend(item.get('references') or [])
                candidate['references'] = _dedupe_preserve_order(merged_references)
                candidate['reference_groups'] = _chunked(candidate['references'], 3)
                candidate['outline_meanings'] = [
                    item['label'] for item in candidate['translation_counts']
                    if str(item.get('label') or '').strip()
                ]
        if candidate.get('lexicon_outline') and candidate.get('translation_counts'):
            candidate['lexicon_outline'] = _attach_hebrew_outline_counts(
                candidate['lexicon_outline'], candidate['translation_counts']
            )

    candidate['usage_outline'] = _candidate_usage_outline(candidate)

    if language == 'greek' and candidate.get('usage_outline'):
        total_greek_count = sum(node.get('count', 0) for node in candidate['usage_outline'])
        if total_greek_count == 0:
            usage_index = _stepbible_usage_index('greek')
            base_code = re.sub(r'([A-Za-z_]+)$', '', candidate['source_strongs_number']) or candidate['source_strongs_number']
            greek_refs = []
            for k in [candidate['source_strongs_number'], base_code, _normalize_strongs_base_code(base_code)]:
                refs = usage_index['exact'].get(k) or usage_index['base'].get(k) or []
                if refs:
                    greek_refs = refs
                    break
            if greek_refs:
                candidate['usage_outline'][0]['count'] = len(greek_refs)
                candidate['usage_outline'][0]['references'] = greek_refs
                candidate['usage_outline'][0]['reference_groups'] = _chunked(greek_refs, 3)

    candidate['root_words'] = _related_root_words(
        candidate.get('derivation') or '',
        language,
        candidate.get('strongs_number') or '',
    )
    candidate['lxx_hebrew_equivalents'] = _lxx_hebrew_equivalents(
        candidate.get('strongs_number') or candidate.get('source_strongs_number') or '',
        language,
    )
    return candidate


def _primary_translation_label(candidates):
    if not candidates:
        return ''

    primary = candidates[0]

    kjv_definition = str(primary.get('kjv_definition') or '').strip()
    if kjv_definition:
        first = re.split(r'[;,/]', kjv_definition)[0].strip(' .')
        if first:
            return _clean_translation_label(first)

    outline = list(primary.get('usage_outline') or primary.get('lexicon_outline') or [])
    if outline and outline[0].get('label'):
        return _clean_translation_label(outline[0]['label'])

    # Prefer the first heading from the structured TBESG outline (richest source)
    structured = list(primary.get('structured_definitions') or [])
    if structured and structured[0].get('heading'):
        return _clean_translation_label(structured[0]['heading'])

    glosses = list(primary.get('glosses') or [])
    if glosses:
        return _clean_translation_label(glosses[0])

    definition = str(primary.get('definition') or '').strip()
    if definition:
        first = re.split(r'[;,/]', definition)[0].strip(' .')
        if first:
            return first

    return ''


@lru_cache(maxsize=1)
def psalm_verse_mapping():
    """Map Hebrew references to STEPBible's English/KJV references, including titles."""
    references = {}
    with _stepbible_file_for_book('Psalms').open(encoding='utf-8') as handle:
        for line in handle:
            token, separator, _ = line.partition('#')
            if not separator or not token.startswith('Psa.'):
                continue
            match = re.fullmatch(r'Psa\.(\d+)\.(\d+)(?:\((\d+)\.(\d+)\))?', token)
            if match:
                english = (int(match[1]), int(match[2]))
                hebrew = (int(match[3] or match[1]), int(match[4] or match[2]))
                references[hebrew] = english
    return references


def psalm_english_reference(chapter, verse):
    return psalm_verse_mapping().get((int(chapter), int(verse)), (int(chapter), int(verse)))


def psalm_hebrew_reference(chapter, verse):
    reference = (int(chapter), int(verse))
    return next((hebrew for hebrew, english in psalm_verse_mapping().items() if english == reference), reference)


@lru_cache(maxsize=8)
def _hebrew_verse_index(book_name):
    """Index TAHOT rows by both the Hebrew and the primary English reference."""
    book_code = _stepbible_book_code(book_name)
    pattern = re.compile(
        rf'{re.escape(book_code)}\.(\d+)\.(\d+)(?:\((\d+)\.(\d+)\))?'
    )
    rows_by_hebrew = {}
    english_by_hebrew = {}
    hebrew_by_english = {}
    with _stepbible_file_for_book(book_name).open(encoding='utf-8') as handle:
        for line in handle:
            token, separator, _ = line.partition('#')
            if not separator:
                continue
            match = pattern.fullmatch(token)
            if not match:
                continue
            english = (int(match[1]), int(match[2]))
            hebrew = (int(match[3] or match[1]), int(match[4] or match[2]))
            rows_by_hebrew.setdefault(hebrew, []).append(line.rstrip('\n'))
            english_by_hebrew.setdefault(hebrew, set()).add(english)
            hebrew_by_english.setdefault(english, set()).add(hebrew)
    return rows_by_hebrew, english_by_hebrew, hebrew_by_english


def hebrew_english_references(book_name, chapter, verse):
    if book_name not in _STEPBIBLE_OT_FILES:
        return ((int(chapter), int(verse)),)
    references = _hebrew_verse_index(book_name)[1].get((int(chapter), int(verse)), set())
    numbered = sorted(reference for reference in references if reference[1])
    return tuple(numbered or sorted(references))


def english_hebrew_references(book_name, chapter, verse):
    if book_name not in _STEPBIBLE_OT_FILES:
        return ((int(chapter), int(verse)),)
    return tuple(sorted(_hebrew_verse_index(book_name)[2].get((int(chapter), int(verse)), set())))


@lru_cache(maxsize=1)
def hebrew_reference_metadata():
    book_by_code = {_stepbible_book_code(book): book for book in _STEPBIBLE_OT_FILES}
    pattern = re.compile(r'([A-Za-z0-9]+)\.(\d+)\.(\d+)(?:\((\d+)\.(\d+)\))?')
    reverse = {}
    chapters = {}
    for path in {_stepbible_file_for_book(book) for book in _STEPBIBLE_OT_FILES}:
        with path.open(encoding='utf-8') as handle:
            for line in handle:
                token, separator, _ = line.partition('#')
                match = pattern.fullmatch(token) if separator else None
                if not match or match[1] not in book_by_code:
                    continue
                book = book_by_code[match[1]]
                english = (int(match[2]), int(match[3]))
                hebrew = (int(match[4] or match[2]), int(match[5] or match[3]))
                chapters[book] = max(chapters.get(book, 0), hebrew[0])
                reverse.setdefault((book, *english), set()).add(hebrew)
    changes = {}
    for (book, chapter, verse), references in reverse.items():
        if verse and references != {(chapter, verse)}:
            changes.setdefault(book, {})[f'{chapter}:{verse}'] = sorted(references)
    return {'chapters': chapters, 'english_to_hebrew': changes}


def _unambiguous_tagged_reference(book_name, chapter, verse):
    references = hebrew_english_references(book_name, chapter, verse)
    if len(references) != 1 or references[0][1] == 0:
        return None
    if english_hebrew_references(book_name, *references[0]) != ((int(chapter), int(verse)),):
        return None
    return references[0]


def _stepbible_rows_for_verse(book_name, chapter, verse, reference_system='english'):
    if reference_system == 'hebrew' and book_name in _STEPBIBLE_OT_FILES:
        return list(_hebrew_verse_index(book_name)[0].get((int(chapter), int(verse)), []))
    book_code = _stepbible_book_code(book_name)
    reference = f'{book_code}.{chapter}:{verse}'
    return list(_search_stepbible_book_rows(book_name).get(reference, []))


@lru_cache(maxsize=8)
def _search_stepbible_book_rows(book_name):
    """Index local tagged rows once per book while analysing a complete search."""
    book_code = _stepbible_book_code(book_name)
    rows = {}
    with _stepbible_file_for_book(book_name).open(encoding='utf-8') as handle:
        for line in handle:
            token, separator, _ = line.partition('#')
            if not separator or not token.startswith(book_code + '.'):
                continue
            reference = _step_reference_to_display(token)
            rows.setdefault(reference, []).append(line.rstrip('\n'))
    return rows


def _parse_stepbible_row(line, language):
    columns = line.split('\t')
    if language == 'greek':
        surface_text, transliteration = _parse_token_with_transliteration(columns[1] if len(columns) > 1 else '')
        dstrong_grammar = str(columns[3] if len(columns) > 3 else '')
        lemma_gloss = str(columns[4] if len(columns) > 4 else '')
        lemma, _, gloss = lemma_gloss.partition('=')
        translation_label = _clean_translation_label(columns[9] if len(columns) > 9 and columns[9] else (columns[2] if len(columns) > 2 else gloss))
        grammar = dstrong_grammar.split('=', 1)[1].strip() if '=' in dstrong_grammar else ''
        strongs_numbers = []
        seen_strongs = set()
        for source in [columns[11] if len(columns) > 11 else '', dstrong_grammar, columns[12] if len(columns) > 12 else '']:
            for code in _extract_step_codes(source):
                dedupe_key = _normalize_strongs_base_code(code)
                if dedupe_key and dedupe_key not in seen_strongs:
                    seen_strongs.add(dedupe_key)
                    strongs_numbers.append(code)
        return {
            'surface_text': surface_text,
            'sentence_text': surface_text,
            'transliteration': transliteration,
            'translation_label': translation_label,
            'context_translation': _clean_translation_label(columns[2] if len(columns) > 2 else ''),
            'lemma': str(lemma or '').strip(),
            'definition': _clean_translation_label(gloss),
            'grammar': grammar,
            'strongs_numbers': strongs_numbers,
        }

    raw_surface = str(columns[1] if len(columns) > 1 else '')
    surface_text = _clean_hebrew_surface(raw_surface)
    translation_label = _clean_translation_label(columns[3] if len(columns) > 3 else '')
    grammar = str(columns[5] if len(columns) > 5 else '').strip()
    word_components = _parse_hebrew_word_components(
        columns[11] if len(columns) > 11 else '',
        raw_surface,
        grammar,
    )
    strongs_numbers = []
    seen_strongs = set()
    for source in [columns[8] if len(columns) > 8 else '', columns[4] if len(columns) > 4 else '', columns[9] if len(columns) > 9 else '', columns[11] if len(columns) > 11 else '']:
        for code in _extract_step_codes(source):
            dedupe_key = _normalize_strongs_base_code(code)
            if dedupe_key and dedupe_key not in seen_strongs:
                seen_strongs.add(dedupe_key)
                strongs_numbers.append(code)
    return {
        'surface_text': surface_text,
        'sentence_text': surface_text,
        'transliteration': str(columns[2] if len(columns) > 2 else '').strip(),
        'translation_label': translation_label,
        'context_translation': translation_label,
        'lemma': '',
        'definition': translation_label,
        'grammar': grammar,
        'grammar_details': _hebrew_morphology_details(grammar, raw_surface),
        'word_components': word_components,
        'strongs_numbers': strongs_numbers,
    }


def original_text_preview_payload(book_name, chapter, verse, reference_system='english'):
    language = original_language_code(book_name)
    bible = BibleTranslation().get(original_bible_id(book_name))
    words = []
    for row in _stepbible_rows_for_verse(book_name, chapter, verse, reference_system):
        columns = row.split('\t', 2)
        raw_surface = columns[1] if len(columns) > 1 else ''
        surface = (_parse_token_with_transliteration(raw_surface)[0]
                   if language == 'greek' else _clean_hebrew_surface(raw_surface))
        if surface.strip():
            words.append({'text': surface, 'sentence_text': surface})

    if not words and (reference_system != 'hebrew' or language != 'hebrew'):
        text = bible.verses(BibleLibBibleBooks[book_name], chapter, verse, chapter, verse) or ''
        words = [{'text': token, 'sentence_text': token} for token in _WORD_RE.findall(text) if token.strip()]

    return {
        'language_code': 'hbo' if language == 'hebrew' else 'grc',
        'source_bible_name': getattr(bible, 'name', ''),
        'words': words,
    }


def _hebrew_analysis_may_be_incomplete(surface, grammar, components):
    letters = _hebrew_letter_data(surface)
    if not letters:
        return False
    component_letters = [letter for part in components for letter in part.get('letters', [])]
    if [letter['glyph'][0] for letter in letters] != [letter['glyph'][0] for letter in component_letters]:
        return True
    if not any(part.get('role') == 'root' for part in components):
        return False
    if not grammar:
        return True

    def inferred_part(code, role):
        return any(
            part.get('role') == role and not part.get('strongs_number')
            and part.get('morphology_code') == code
            for part in components
        )

    for code in str(grammar or '').split('/'):
        imperfect = re.fullmatch(r'H?V[a-zN][wiju]([123])([mfc])([sp])', code)
        if imperfect:
            person, gender, number = imperfect.groups()
            suffix_expected = (
                person == '2' and gender == 'f' and number == 's'
            ) or (
                person in {'2', '3'} and number == 'p'
            )
            if not inferred_part(code, 'prefix') or (
                suffix_expected and not inferred_part(code, 'suffix')
            ):
                return True
        perfect = re.fullmatch(r'H?V[a-zN][pq]([123])([mfc])([sp])', code)
        if perfect:
            person, gender, number = perfect.groups()
            suffix_expected = person in {'1', '2'} or number == 'p' or gender == 'f'
            if suffix_expected and not inferred_part(code, 'suffix'):
                return True
        if re.fullmatch(r'H?Nc[fmb][pd][ac]', code) and not inferred_part(code, 'suffix'):
            return True
    return False


def _fallback_token_payload(raw_token, language):
    lookup_key = _normalize_lookup_word(raw_token, language)

    return {
        'text': raw_token,
        'sentence_text': raw_token,
        'lookup_key': lookup_key,
        'clickable': False,
        'has_candidates': False,
        'strongs_count': 0,
        'translation_label': '',
        'detail_note': '',
        'hover_summary': '',
        'candidates': [],
        'grammar': '',
        'grammar_details': [],
        'word_components': [],
        'hebrew_letters': [],
        'gematria_value': 0,
        'tagging_source': '',
        'hebrew_analysis_may_be_incomplete': language == 'hebrew' and bool(_HEBREW_LETTER_RE.search(raw_token)),
    }


def _token_payload_from_step_row(row_data, language):
    lookup_key = _normalize_lookup_word(row_data.get('surface_text') or '', language)
    candidates = []
    for index, strongs_number in enumerate(row_data.get('strongs_numbers') or []):
        candidates.append(_candidate_payload(strongs_number, language, row_data, primary=index == 0))

    primary = candidates[0] if candidates else None
    hover_lines = []
    if primary:
        hover_lines.append(primary['strongs_number'])
        if primary['lemma']:
            hover_lines.append(primary['lemma'])
        gloss_text = ', '.join(primary['glosses'][:4]) or primary['definition']
        if gloss_text:
            hover_lines.append(gloss_text)

    # Prefer the Open Scriptures KJV definition as the word-cloud label.
    # Fall back to the richer STEP/outline data only when no local Strong's KJV definition is available.
    primary_label = _primary_translation_label(candidates) or str(row_data.get('translation_label') or '')

    hebrew_letters = _hebrew_letter_data(row_data.get('surface_text') or '') if language == 'hebrew' else []
    components = list(row_data.get('word_components') or [])
    component_letters = [
        (letter, component['strongs_number'] in {'H9017', 'H9018'})
        for component in components for letter in component.get('letters') or []
    ]
    if [letter['glyph'][0] for letter in hebrew_letters] == [
        letter['glyph'][0] for letter, _ in component_letters
    ]:
        for letter, (_, is_section_marker) in zip(hebrew_letters, component_letters):
            if is_section_marker:
                letter['is_section_marker'] = True

    return {
        'text': str(row_data.get('surface_text') or ''),
        'sentence_text': str(row_data.get('sentence_text') or row_data.get('surface_text') or ''),
        'lookup_key': lookup_key,
        'clickable': bool(lookup_key),
        'has_candidates': bool(candidates),
        'strongs_count': len(candidates),
        'translation_label': primary_label,
        # Contextual STEPBible gloss for this exact occurrence; drives English word alignment.
        'context_gloss': ' '.join(_dedupe_preserve_order([
            str(row_data.get('context_translation') or '').strip(),
            str(row_data.get('translation_label') or '').strip(),
        ])).strip(),
        'detail_note': '' if candidates else 'This word is aligned in STEPBible, but no lexicon entry was resolved from its Strong\'s tag.',
        'hover_summary': ' | '.join(hover_lines),
        'candidates': candidates,
        'grammar': str(row_data.get('grammar') or ''),
        'grammar_details': list(row_data.get('grammar_details') or []),
        'word_components': components,
        'hebrew_letters': hebrew_letters,
        'gematria_value': sum(letter['value'] for letter in hebrew_letters if not letter.get('is_section_marker')),
        'tagging_source': 'STEPBible',
        'hebrew_analysis_may_be_incomplete': language == 'hebrew' and _hebrew_analysis_may_be_incomplete(
            row_data.get('surface_text'), row_data.get('grammar'), components,
        ),
    }


def original_text_payload(book_name, chapter, verse, reference_system='english'):
    cache_key = f'bible_study:original:v63:{reference_system}:{book_name}:{chapter}:{verse}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    language = original_language_code(book_name)
    bible = BibleTranslation().get(original_bible_id(book_name))
    step_rows = [_parse_stepbible_row(row, language) for row in _stepbible_rows_for_verse(book_name, chapter, verse, reference_system)]
    words = [_token_payload_from_step_row(row, language) for row in step_rows if row and str(row.get('surface_text') or '').strip()]
    book_number = next(index for index, book in enumerate(BibleBooks, 1) if book.name == book_name)
    references = (
        english_hebrew_references(book_name, chapter, verse)
        if language == 'hebrew' and reference_system == 'english'
        else ((int(chapter), int(verse)),)
    )
    preferred = tuple(book_number * 1000000 + ref_chapter * 1000 + ref_verse for ref_chapter, ref_verse in references)
    for word in words:
        for candidate in word['candidates']:
            candidate['ncv_url'] = ncv_strong_url(candidate['strongs_number'], preferred)
    original_text = ''
    if not words:
        if reference_system != 'hebrew' or language != 'hebrew':
            original_text = bible.verses(BibleLibBibleBooks[book_name], chapter, verse, chapter, verse) or ''
        raw_tokens = _WORD_RE.findall(original_text)
        words = [_fallback_token_payload(token, language) for token in raw_tokens if str(token or '').strip()]

    sentence = ' '.join(str(word.get('sentence_text') or word.get('text') or '').strip() for word in words if str(word.get('sentence_text') or word.get('text') or '').strip()) or original_text
    first_clickable = next((word for word in words if word['clickable']), None)

    payload = {
        'book': book_name,
        'chapter': int(chapter),
        'verse': int(verse),
        'language_code': 'hbo' if language == 'hebrew' else 'grc',
        'language_label': 'Hebrew' if language == 'hebrew' else 'Greek',
        'source_bible_id': original_bible_id(book_name),
        'source_bible_name': getattr(bible, 'name', ''),
        'sentence': sentence,
        'tagging_source_name': 'STEPBible TAGNT' if language == 'greek' else 'STEPBible TAHOT',
        'tagging_source_license': 'CC BY 4.0',
        'words': words,
        'selected_word': first_clickable,
    }
    cache.set(cache_key, payload, ORIGINAL_TEXT_CACHE_TIMEOUT)
    return payload


# --- English <-> original language word alignment -------------------------------------------------

# Splits a translated verse into alternating filler / word tokens so the original spacing and
# punctuation can be re-rendered verbatim around the clickable words.
_WORD_SPLIT_RE = re.compile(r"([^\W\d_]+(?:[\u2019']?[^\W\d_]+)*)", re.UNICODE)


def _openvertaling_token_positions(source_text, local_text):
    source = _WORD_SPLIT_RE.findall(source_text)
    target = _WORD_SPLIT_RE.findall(local_text)
    def key(token):
        value = token.casefold()
        return 'yhwh' if value == 'jahweh' else value
    source_keys = [key(token) for token in source]
    target_keys = [key(token) for token in target]
    if source_keys == target_keys:
        return source, target, dict(enumerate(range(len(source))))
    source_counts, target_counts = Counter(source_keys), Counter(target_keys)
    positions = {}
    for block in SequenceMatcher(None, source_keys, target_keys, autojunk=False).get_matching_blocks():
        if block.size < 3:
            continue
        for offset in range(block.size):
            source_index, target_index = block.a + offset, block.b + offset
            token = source_keys[source_index]
            if source_counts[token] == target_counts[token] == 1:
                positions[source_index] = target_index
    return source, target, positions


def _openvertaling_link_positions(data, local_text):
    source, target, positions = _openvertaling_token_positions(data['text'], local_text)
    source_positions = {match.start(): index for index, match in enumerate(_WORD_SPLIT_RE.finditer(data['text']))}
    candidates = defaultdict(set)
    for link in data['links']:
        if link.get('reviewstatus') not in {'handmatig_gecontroleerd', 'automatisch_hoog_vertrouwen'}:
            continue
        text, occurrence, codes = link.get('tekst'), link.get('voorkomen'), link.get('strongs')
        if (not isinstance(text, str) or not isinstance(occurrence, int) or isinstance(occurrence, bool)
                or occurrence < 1 or not isinstance(codes, list) or not codes
                or not all(isinstance(code, str) for code in codes)):
            continue
        phrase = _WORD_SPLIT_RE.findall(text)
        if not phrase or ' '.join(phrase).casefold() != ' '.join(text.split()).casefold():
            continue
        normalized_codes = frozenset(_normalize_strongs_base_code(code) for code in codes)
        if not all(re.fullmatch(r'[HG]\d+', code) for code in normalized_codes):
            continue
        pattern = r'(?<!\w)' + r'\s+'.join(re.escape(token) for token in phrase) + r'(?!\w)'
        starts = [source_positions[match.start()]
                  for match in re.finditer(pattern, data['text'], flags=re.IGNORECASE)
                  if match.start() in source_positions]
        if occurrence > len(starts):
            continue
        start = starts[occurrence - 1]
        mapped = [positions.get(i) for i in range(start, start + len(phrase))]
        if any(position is None for position in mapped) or mapped != list(range(mapped[0], mapped[0] + len(mapped))):
            continue
        candidates[tuple(mapped)].add(normalized_codes)
    return target, [(positions, next(iter(code_sets))) for positions, code_sets in candidates.items() if len(code_sets) == 1]


def translation_strongs_marker_tokens(book, chapter, verse, text, code, source, source_reference,
                                      reference_system='english', tagged_source='', anchor_language=''):
    """Return exact translation text fragments with markers at available word links."""
    code = _normalize_strongs_base_code(code)
    if not re.fullmatch(r'[HG]\d+', code):
        raise ValueError("Invalid Strong's number.")
    display_words = _WORD_SPLIT_RE.findall(text)
    marked = set()
    if source == 'openvertaling':
        data = _openvertaling_alignment_book(book).get(str(source_reference[0]), {}).get(str(source_reference[1]))
        if data:
            _, links = _openvertaling_link_positions(data, text)
            marked.update(positions[-1] for positions, codes in links if code in codes)
    elif source in TAGGED_BIBLE_SOURCES:
        segments = _tagged_segments(source, book, *source_reference)
        source_words = [word for _, words in segments for word in words]
        if [word.casefold() for word in source_words] == [word.casefold() for word in display_words]:
            position = 0
            for codes, words in segments:
                position += len(words)
                if words and code in {_normalize_strongs_base_code(value) for value in codes.split()}:
                    marked.add(position - 1)
    elif source == 'alignment':
        alignment = english_alignment_payload(
            book, chapter, verse, text, tagged_source=tagged_source, allow_scoring=False,
            reference_system=reference_system, anchor_language=anchor_language,
        )
        aligned_words = [token for token in alignment['tokens'] if _WORD_SPLIT_RE.fullmatch(token['text'])]
        if [token['text'] for token in aligned_words] == display_words:
            original = original_text_payload(book, chapter, verse, reference_system)
            words = (original or {}).get('words') or []
            indexes = [token['word_index'] for token in aligned_words]
            for position, index in enumerate(indexes):
                if (0 <= index < len(words)
                        and any(_normalize_strongs_base_code(candidate.get('strongs_number')) == code
                                for candidate in words[index].get('candidates') or [])
                        and (position + 1 == len(indexes) or indexes[position + 1] != index)):
                    marked.add(position)
    if not marked:
        return []
    parts = _WORD_SPLIT_RE.split(text)
    return [{'text': part, 'marked': index % 2 == 1 and index // 2 in marked,
             **({'inferred': True} if source == 'alignment' and index % 2 == 1 and index // 2 in marked else {})}
            for index, part in enumerate(parts) if part]

# Words that occur in almost every Strong's KJV definition list; matching on them via the
# lexicon produces noise, so they may only align through the contextual STEPBible gloss.
_ENGLISH_FUNCTION_WORDS = {
    'a', 'an', 'the', 'and', 'or', 'of', 'to', 'in', 'on', 'at', 'by', 'for', 'with', 'from',
    'as', 'that', 'this', 'these', 'those', 'is', 'are', 'was', 'were', 'be', 'been', 'am',
    'it', 'its', 'he', 'she', 'they', 'them', 'him', 'her', 'his', 'their', 'thy', 'thine',
    'thou', 'thee', 'ye', 'you', 'your', 'we', 'us', 'our', 'i', 'my', 'me', 'not', 'no',
    'so', 'then', 'there', 'which', 'who', 'whom', 'shall', 'will', 'did', 'do', 'doth',
    'unto', 'up', 'out', 'into', 'upon', 'one', 'all', 'any', 'every', 'more', 'very',
}

_ENGLISH_IRREGULAR_STEMS = {
    'children': 'child', 'men': 'man', 'women': 'woman', 'people': 'people', 'feet': 'foot',
    'teeth': 'tooth', 'mice': 'mouse', 'geese': 'goose', 'oxen': 'ox', 'brethren': 'brother',
    'wives': 'wife', 'lives': 'life', 'knives': 'knife', 'leaves': 'leaf', 'thieves': 'thief',
    'calves': 'calf', 'halves': 'half', 'loaves': 'loaf', 'selves': 'self', 'staves': 'staff',
    'went': 'go', 'gone': 'go', 'came': 'come', 'said': 'say', 'saith': 'say', 'made': 'make',
    'took': 'take', 'taken': 'take', 'gave': 'give', 'given': 'give', 'saw': 'see', 'seen': 'see',
    'spake': 'speak', 'spoken': 'speak', 'begat': 'beget', 'begotten': 'beget', 'heard': 'hear',
    'knew': 'know', 'known': 'know', 'brought': 'bring', 'bare': 'bear', 'born': 'bear',
    'sons': 'son', 'sat': 'sit', 'stood': 'stand', 'found': 'find', 'built': 'build',
}

_ENGLISH_STEM_SUFFIXES = ('iest', 'ieth', 'ies', 'ied', 'est', 'eth', 'ing', 'ed', 'es', 's')


def _english_stem(word):
    value = str(word or '').lower().replace('\u2019', "'").strip("'")
    if not value:
        return ''
    if value in _ENGLISH_IRREGULAR_STEMS:
        return _ENGLISH_IRREGULAR_STEMS[value]
    if value.endswith('ees'):
        return value[:-1]
    for suffix in _ENGLISH_STEM_SUFFIXES:
        if len(value) - len(suffix) >= 3 and value.endswith(suffix):
            base = value[:-len(suffix)]
            if suffix in {'ies', 'ied', 'iest', 'ieth'}:
                base += 'y'
            return base
    return value


def _english_similar(left, right):
    if left == right:
        return True
    left_stem = _english_stem(left)
    right_stem = _english_stem(right)
    if not left_stem or not right_stem:
        return False
    if left_stem == right_stem:
        return True
    shorter, longer = (left_stem, right_stem) if len(left_stem) <= len(right_stem) else (right_stem, left_stem)
    return len(shorter) >= 4 and longer.startswith(shorter) and len(longer) - len(shorter) <= 3


def _english_words_from(raw):
    return [match.lower() for match in re.findall(r'[A-Za-z]+', str(raw or ''))]


def _alignment_spec_for_word(word):
    """Collect the English surface forms a single original-language token may appear as."""
    gloss_words = set()
    for source in (word.get('context_gloss'), word.get('translation_label')):
        gloss_words.update(_english_words_from(source))

    lexicon_words = set()
    for candidate in word.get('candidates') or []:
        lexicon_words.update(_english_words_from(candidate.get('kjv_definition')))
        for gloss in candidate.get('glosses') or []:
            lexicon_words.update(_english_words_from(gloss))
    lexicon_words -= gloss_words

    return {
        'gloss_words': gloss_words,
        'gloss_stems': {_english_stem(item) for item in gloss_words},
        'lexicon_words': {item for item in lexicon_words if item not in _ENGLISH_FUNCTION_WORDS},
        'lexicon_stems': {_english_stem(item) for item in lexicon_words if item not in _ENGLISH_FUNCTION_WORDS},
    }


def _alignment_score(english_word, spec):
    if english_word in spec['gloss_words']:
        return 6.0
    if any(_english_similar(english_word, gloss) for gloss in spec['gloss_words']):
        return 4.0
    if english_word in _ENGLISH_FUNCTION_WORDS:
        return 0.0
    if english_word in spec['lexicon_words']:
        return 3.0
    if any(_english_similar(english_word, item) for item in spec['lexicon_words']):
        return 2.0
    return 0.0


def _align_english_words(english_words, specs):
    """Monotonic (order preserving) best-score alignment of English words onto original tokens.

    KJV-style English follows the Hebrew/Greek word order closely enough that an order
    preserving alignment avoids the false matches a greedy per-word lookup would produce.
    """
    word_count = len(english_words)
    token_count = len(specs)
    if not word_count or not token_count:
        return [-1] * word_count

    scores = [[_alignment_score(word, spec) for spec in specs] for word in english_words]

    # best[i][j] = best achievable score using english words i.. and original tokens j..
    best = [[0.0] * (token_count + 1) for _ in range(word_count + 1)]
    # 0 = skip english word, 1 = map english word to token j, 2 = advance to token j + 1
    choice = [[0] * (token_count + 1) for _ in range(word_count + 1)]
    for i in range(word_count - 1, -1, -1):
        row = scores[i]
        for j in range(token_count - 1, -1, -1):
            best_value = best[i + 1][j]
            best_choice = 0
            if row[j] > 0 and row[j] + best[i + 1][j] > best_value:
                best_value = row[j] + best[i + 1][j]
                best_choice = 1
            if best[i][j + 1] > best_value:
                best_value = best[i][j + 1]
                best_choice = 2
            best[i][j] = best_value
            choice[i][j] = best_choice

    mapping = [-1] * word_count
    i = 0
    j = 0
    while i < word_count and j < token_count:
        step = choice[i][j]
        if step == 1:
            mapping[i] = j
            i += 1
        elif step == 0:
            i += 1
        else:
            j += 1

    _align_reordered_leftovers(english_words, scores, mapping)
    return mapping


def _align_reordered_leftovers(english_words, scores, mapping):
    """Rescue words the translator moved out of original order (e.g. a trailing proper name).

    Only an unambiguous exact gloss hit on a still unused token is accepted, so this cannot
    introduce the noisy matches that a fully unordered alignment would.
    """
    used_tokens = {index for index in mapping if index >= 0}
    for word_position, token_index in enumerate(mapping):
        if token_index >= 0 or english_words[word_position] in _ENGLISH_FUNCTION_WORDS:
            continue
        matches = [
            index for index, score in enumerate(scores[word_position])
            if score >= 6.0 and index not in used_tokens
        ]
        if len(matches) == 1:
            mapping[word_position] = matches[0]
            used_tokens.add(matches[0])


def english_alignment_payload(book_name, chapter, verse, verse_text, tagged_source='', allow_scoring=True,
                              reference_system='english', openvertaling_reference=None, anchor_language=''):
    """Map every word of a translated verse onto the index of the original word it renders.

    When the translation has a word-level Strong's tagging the mapping is a direct lookup;
    Other Dutch/English editions can opt into conservative same-verse source anchors.
    """
    text = re.sub(r'\s+', ' ', str(verse_text or '')).strip()
    if not text:
        return {'tokens': [], 'aligned_count': 0, 'method': ''}

    tagged_source = str(tagged_source or '').strip().lower()
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()[:24]
    source_key = ':'.join(str(value) for value in openvertaling_reference) if openvertaling_reference else ''
    cache_key = f'bible_study:alignment:v14:{reference_system}:{tagged_source}:{source_key}:{anchor_language}:{int(bool(allow_scoring))}:{book_name}:{chapter}:{verse}:{digest}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        original = original_text_payload(book_name, chapter, verse, reference_system)
    except Exception:
        original = None

    words = (original or {}).get('words') or []

    parts = _WORD_SPLIT_RE.split(text)
    word_positions = [index for index in range(1, len(parts), 2)]
    display_words = [parts[index].lower() for index in word_positions]

    mapping = None
    method = ''
    tagged_reference = (
        _unambiguous_tagged_reference(book_name, chapter, verse)
        if reference_system == 'hebrew' else (chapter, verse)
    )
    if tagged_source in TAGGED_BIBLE_SOURCES:
        mapping = _tagged_mapping(tagged_source, book_name, *tagged_reference, display_words, words) if tagged_reference else None
        if mapping is not None:
            method = 'tagged'

    if mapping is None and allow_scoring and tagged_reference:
        specs = [_alignment_spec_for_word(word or {}) for word in words]
        mapping = _align_english_words(display_words, specs)
        method = 'lexicon'

    had_tagged_links = bool(mapping and any(index >= 0 for index in mapping))
    added_openvertaling = False
    if openvertaling_reference:
        extra = _openvertaling_mapping(book_name, *openvertaling_reference, text, display_words, words)
        if extra is not None:
            if mapping is None:
                mapping = [-1] * len(display_words)
            for position, token_index in enumerate(extra):
                if mapping[position] < 0 and token_index >= 0:
                    mapping[position] = token_index
                    added_openvertaling = True
            if added_openvertaling and not method:
                method = 'tagged'

    evidence = {}
    sources = []
    if anchor_language in {'nl', 'en'}:
        sources = _translation_alignment_sources(book_name, chapter, verse, words, anchor_language, reference_system)
        mapping, method, evidence = _source_anchor_alignment(display_words, sources, anchor_language, mapping, method)

    word_index_by_part = {}
    evidence_by_part = {}
    for word_position, (position, token_index) in enumerate(zip(word_positions, mapping or [])):
        if token_index >= 0 and words[token_index].get('clickable'):
            word_index_by_part[position] = token_index
            if word_position in evidence:
                evidence_by_part[position] = evidence[word_position]

    tokens = []
    for index, part in enumerate(parts):
        if not part:
            continue
        tokens.append({
            'text': part,
            'word_index': word_index_by_part.get(index, -1),
            **evidence_by_part.get(index, {}),
        })

    if method == 'anchored':
        tagging_source = ' / '.join(sorted({source for item in evidence.values() for source in item['sources']}))
    elif added_openvertaling:
        tagging_source = ('OpenVertaling / Statenvertaling'
                          if tagged_source == 'svv' and had_tagged_links else 'OpenVertaling')
    elif method == 'tagged':
        tagging_source = TAGGED_BIBLE_SOURCES.get(tagged_source, {}).get('label') or ' / '.join(label for label, _, _ in sources)
    else:
        tagging_source = ''
    payload = {
        'tokens': tokens if word_index_by_part else [],
        'aligned_count': len(word_index_by_part),
        'method': method if word_index_by_part else '',
        'tagging_source': tagging_source,
    }
    cache.set(cache_key, payload, ORIGINAL_TEXT_CACHE_TIMEOUT)
    return payload


# --- Word-level tagged translations (direct Strong's lookup) --------------------------------------

# Public-domain SWORD modules that carry a Strong's number on (nearly) every content word.
TAGGED_BIBLE_SOURCES = {
    'kjv': {
        'label': "CrossWire KJV (1769) with Strong's Numbers",
        'module': 'KJV',
        'url': 'https://www.crosswire.org/ftpmirror/pub/sword/packages/rawzip/KJV.zip',
    },
    'svv': {
        'label': 'Statenvertaling met Strong-nummers',
        'module': 'DutSVVA',
        'url': 'https://www.crosswire.org/ftpmirror/pub/sword/packages/rawzip/DutSVVA.zip',
        # Also exported as a selectable local Bible translation.
        'local_bible': 'statenvertaling',
    },
}

# Which tagged edition supplies the word glosses when the site is shown in that language.
GLOSS_SOURCE_BY_LANGUAGE = {
    'nl': 'svv',
}

# Share of displayed words that must be recovered from the tagged text before we trust it; below
# this the shown edition differs too much (e.g. a modern revision) and the tagging is discarded.
_TAGGED_COVERAGE_THRESHOLD = 0.6


@lru_cache(maxsize=8)
def _openvertaling_alignment_book(book_name):
    slug = next(slug for slug, name in LocalOpenVertalingBible.BOOK_SLUGS.items() if name == book_name)
    path = Path(__file__).resolve().parents[2] / 'data' / 'local_bibles' / 'openvertaling' / 'woordkoppelingen' / f'{slug}.json.gz'
    with gzip.open(path, 'rt', encoding='utf-8') as handle:
        payload = json.load(handle)
    if payload['book'] != slug:
        raise ValueError(f'Unexpected OpenVertaling word alignment book: {path}')
    return payload['chapters']


def _openvertaling_mapping(book_name, chapter, verse, text, display_words, words):
    verse_data = _openvertaling_alignment_book(book_name).get(str(chapter), {}).get(str(verse))
    if not verse_data:
        return None
    source_tokens, local_tokens, positions = _openvertaling_token_positions(verse_data['text'], text)
    if not positions or [token.casefold() for token in local_tokens] != [token.casefold() for token in display_words]:
        return None
    occurrences = _original_token_indexes_by_code(words)
    candidates = {}
    for link in verse_data['links']:
        if link.get('reviewstatus') not in {'handmatig_gecontroleerd', 'automatisch_hoog_vertrouwen'}:
            continue
        anchor = link.get('tekst', '')
        occurrence = link.get('voorkomen')
        codes = link.get('strongs')
        if (not isinstance(anchor, str) or not _WORD_SPLIT_RE.fullmatch(anchor)
                or not isinstance(occurrence, int) or isinstance(occurrence, bool) or occurrence < 1
                or not isinstance(codes, list) or len(codes) != 1):
            continue
        source_positions = [index for index, word in enumerate(source_tokens) if word.casefold() == anchor.casefold()]
        targets = occurrences.get(_normalize_strongs_base_code(codes[0]), [])
        if len(source_positions) < occurrence or len(targets) != 1 or not words[targets[0]].get('clickable'):
            continue
        target_position = positions.get(source_positions[occurrence - 1])
        if target_position is not None:
            candidates.setdefault(target_position, set()).add(targets[0])
    mapping = [-1] * len(display_words)
    for position, targets in candidates.items():
        if len(targets) == 1:
            mapping[position] = next(iter(targets))
    return mapping


def tagged_bible_root():
    return Path(__file__).resolve().parents[2] / 'data' / 'tagged_bibles'


@lru_cache(maxsize=16)
def _tagged_book(source, book_name):
    path = tagged_bible_root() / source / f'{book_name}.json.gz'
    if not path.exists():
        return {}
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {}
    chapters = payload.get('chapters') if isinstance(payload, dict) else None
    return chapters if isinstance(chapters, dict) else {}


def _tagged_segments(source, book_name, chapter, verse):
    segments = (_tagged_book(source, book_name).get(str(chapter)) or {}).get(str(verse)) or []
    return _reconcile_tagged_segments(source, book_name, chapter, verse, segments)


def _original_token_indexes_by_code(words):
    """Ordered list of original-language token positions for every Strong's code in the verse."""
    occurrences = {}
    for index, word in enumerate(words or []):
        seen = set()
        for candidate in (word or {}).get('candidates') or []:
            code = _normalize_strongs_base_code(candidate.get('strongs_number'))
            if not code or code in seen:
                continue
            seen.add(code)
            occurrences.setdefault(code, []).append(index)
    return occurrences


def _loose_word_key(value):
    return _strip_marks(str(value or '').lower())


def _loose_words_match(left, right):
    """Tolerate spelling drift between a tagged edition and its modern revision."""
    if left == right:
        return True
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    return len(shorter) >= 4 and longer.startswith(shorter) and len(longer) - len(shorter) <= 3


def _transfer_alignment_by_lcs(source_words, source_mapping, target_words):
    """Carry a mapping from the tagged edition's word sequence onto the displayed word sequence."""
    source_keys = [_loose_word_key(word) for word in source_words]
    target_keys = [_loose_word_key(word) for word in target_words]
    source_count = len(source_keys)
    target_count = len(target_keys)
    lengths = [[0] * (target_count + 1) for _ in range(source_count + 1)]
    for i in range(source_count - 1, -1, -1):
        for j in range(target_count - 1, -1, -1):
            if _loose_words_match(source_keys[i], target_keys[j]):
                lengths[i][j] = lengths[i + 1][j + 1] + 1
            else:
                lengths[i][j] = max(lengths[i + 1][j], lengths[i][j + 1])

    mapping = [-1] * target_count
    matched = 0
    i = 0
    j = 0
    while i < source_count and j < target_count:
        if _loose_words_match(source_keys[i], target_keys[j]):
            mapping[j] = source_mapping[i]
            matched += 1
            i += 1
            j += 1
        elif lengths[i + 1][j] >= lengths[i][j + 1]:
            i += 1
        else:
            j += 1
    return mapping, matched


# Grammatical markers (object marker, article) that a tagged word group only points at when it
# carries no content word; otherwise the content word wins.
_LOW_PRIORITY_STRONGS = {'H853', 'H854', 'G3588'}


def _pick_tagged_token(code, occurrences, consumed, last_assigned):
    """Pick which occurrence of a repeated Strong's number this tagged word group refers to."""
    positions = occurrences.get(code)
    if not positions:
        return None
    free = [position for position in positions if position not in consumed[code]]
    if not free:
        return positions[-1]
    # Nearest still unused occurrence, preferring the forward direction on a tie.
    return min(free, key=lambda position: (abs(position - last_assigned), 0 if position >= last_assigned else 1))


def _tagged_run_assignments(source, book_name, chapter, verse, words):
    """Resolve every tagged word group of a verse to the original-language token it renders."""
    segments = _tagged_segments(source, book_name, chapter, verse)
    if not segments or not words:
        return []

    occurrences = _original_token_indexes_by_code(words)
    if not occurrences:
        return []

    consumed = {code: set() for code in occurrences}
    last_assigned = 0
    assignments = []
    for segment in segments:
        codes = str((segment or [''])[0] or '').split()
        segment_words = (segment or ['', []])[1] or []
        ordered_codes = (
            [code for code in codes if code not in _LOW_PRIORITY_STRONGS]
            + [code for code in codes if code in _LOW_PRIORITY_STRONGS]
        )

        token_index = -1
        for code in ordered_codes:
            picked = _pick_tagged_token(code, occurrences, consumed, last_assigned)
            if picked is None:
                continue
            consumed[code].add(picked)
            token_index = picked
            last_assigned = picked
            break

        assignments.append((token_index, list(segment_words)))
    return assignments


def _refine_kjv_assignments(assignments, words):
    """Split tagged groups only where adjacent Hebrew morphology or an exact gloss supports it."""
    flattened = [
        (index, token)
        for index, tokens in assignments for token in tokens
    ]
    occupied = {index for index, _ in flattened if index >= 0}
    conjunctions = {index for index, token in flattened if index >= 0 and token.casefold() == 'and'}
    proposals = []
    unlinked_conjunctions = set()
    offset = 0
    for index, tokens in assignments:
        if index < 0 or index >= len(words):
            offset += len(tokens)
            continue
        word = words[index]
        components = word.get('word_components') or []
        if not components:
            offset += len(tokens)
            continue
        context = _english_words_from(word.get('context_gloss'))
        neighbors = [neighbor for neighbor in (index - 1, index + 1) if 0 <= neighbor < len(words)]
        group = [str(token).casefold() for token in tokens]
        for neighbor in neighbors:
            candidate = words[neighbor]
            candidate_context = _english_words_from(candidate.get('context_gloss'))
            length = len(candidate_context)
            if (neighbor in occupied or not candidate.get('clickable') or not length or length >= len(group)
                    or (length == 1 and candidate_context[0] in _ENGLISH_FUNCTION_WORDS)
                    or not any(c.get('role') == 'root' for c in candidate.get('word_components') or [])):
                continue
            positions = [start for start in range(len(group) - length + 1)
                         if group[start:start + length] == candidate_context]
            if len(positions) == 1 and not any(
                context[start:start + length] == candidate_context for start in range(len(context) - length + 1)
            ):
                proposals.append((tuple(range(offset + positions[0], offset + positions[0] + length)), neighbor))
        for position, token in enumerate(group, offset):
            if token != 'and' or context[:1] == ['and'] or any(
                c.get('strongs_number') in {'H9001', 'H9002'} for c in components
            ):
                continue
            unlinked_conjunctions.add(position)
            matches = [
                neighbor for neighbor in neighbors
                if neighbor in occupied and neighbor not in conjunctions
                and words[neighbor].get('clickable')
                and _english_words_from(words[neighbor].get('context_gloss'))[:1] == ['and']
                and any(c.get('strongs_number') in {'H9001', 'H9002'}
                        for c in words[neighbor].get('word_components') or [])
            ]
            if len(matches) == 1:
                proposals.append(((position,), matches[0]))
        offset += len(tokens)

    target_counts = Counter(target for _, target in proposals)
    position_counts = Counter(position for positions, _ in proposals for position in positions)
    resolved = {
        position: target
        for positions, target in proposals
        if target_counts[target] == 1 and all(position_counts[position] == 1 for position in positions)
        for position in positions
    }
    return [
        (resolved[position] if position in resolved
         else -1 if position in unlinked_conjunctions else index, [token])
        for position, (index, token) in enumerate(flattened)
    ]


def _openvertaling_gloss_reference(book_name, chapter, verse, reference_system):
    if book_name not in _STEPBIBLE_OT_FILES:
        return (chapter, verse)
    if reference_system == 'hebrew':
        hebrew = (chapter, verse)
    else:
        references = english_hebrew_references(book_name, chapter, verse)
        if len(references) != 1 or _unambiguous_tagged_reference(book_name, *references[0]) != (chapter, verse):
            return None
        hebrew = references[0]
    from walkasjesus_app.views.bible_study_view import _study_verse_references

    bible = LocalOpenVertalingBible('openvertaling')
    sources, _, warning = _study_verse_references(bible, book_name, *hebrew, 'hebrew')
    return sources[0] if len(sources) == 1 and not warning else None


def _verb_subject(word):
    for code in str(word.get('grammar') or '').split('/'):
        match = re.fullmatch(r'H?V[a-zN][a-z]([123])([mfc])([sp])', code)
        if match:
            return match.groups()
    return None


_GLOSS_SUBJECTS = {
    'nl': {
        ('1', 'c', 's'): 'ik', ('1', 'c', 'p'): 'wij',
        ('2', 'm', 's'): 'jij', ('2', 'f', 's'): 'jij',
        ('2', 'm', 'p'): 'jullie', ('2', 'f', 'p'): 'jullie',
        ('3', 'm', 's'): 'hij', ('3', 'f', 's'): 'zij',
        ('3', 'm', 'p'): 'zij', ('3', 'f', 'p'): 'zij', ('3', 'c', 'p'): 'zij',
    },
    'en': {
        ('1', 'c', 's'): 'I', ('1', 'c', 'p'): 'we',
        ('2', 'm', 's'): 'you', ('2', 'f', 's'): 'you',
        ('2', 'm', 'p'): 'you', ('2', 'f', 'p'): 'you',
        ('3', 'm', 's'): 'he', ('3', 'f', 's'): 'she',
        ('3', 'm', 'p'): 'they', ('3', 'f', 'p'): 'they', ('3', 'c', 'p'): 'they',
    },
}
_DUTCH_POSSESSIVES = {
    'Ps1c': ('mijn',), 'Ps2m': ('jouw', 'uw', 'je'), 'Ps2f': ('jouw', 'uw', 'je'),
    'Ps3m': ('zijn',), 'Ps3f': ('haar',), 'Pp1c': ('ons', 'onze'),
    'Pp2m': ('jullie', 'uw'), 'Pp2f': ('jullie', 'uw'), 'Pp3m': ('hun',), 'Pp3f': ('hun',),
}
_DUTCH_SUBJECT_ALIASES = {'ik': {'ik'}, 'wij': {'wij', 'we'}, 'jij': {'jij', 'je', 'u'},
                          'jullie': {'jullie', 'u'}, 'hij': {'hij'}, 'zij': {'zij', 'ze'}}
_ENGLISH_PREFIX_WORDS = {
    'H9001': {'and', 'but'}, 'H9002': {'and', 'but'},
    'H9003': {'in', 'on', 'upon', 'at', 'with', 'by', 'against', 'during', 'into'},
    'H9004': {'like', 'as', 'according', 'after'}, 'H9005': {'to', 'for', 'toward', 'unto', 'into', 'after'},
    'H9006': {'from', 'out', 'of', 'than'}, 'H9007': {'who', 'which', 'that'},
    'H9009': {'the'},
}
_ENGLISH_POSSESSIVES = {
    'Ps1c': {'my', 'mine'}, 'Ps2m': {'thy', 'thine', 'your'}, 'Ps2f': {'thy', 'thine', 'your'},
    'Ps3m': {'his', 'its', 'thereof'}, 'Ps3f': {'her', 'its', 'thereof'},
    'Pp1c': {'our'}, 'Pp2m': {'your'}, 'Pp2f': {'your'}, 'Pp3m': {'their'}, 'Pp3f': {'their'},
}


def _english_gloss_roles(word, tokens):
    components = word.get('word_components') or []
    if components and not any(component.get('role') == 'root' for component in components):
        return ['grammatical'] * len(tokens)
    if not components:
        return ['unknown'] * len(tokens)
    grammatical = {'a', 'an', 'the'}
    if _verb_subject(word):
        grammatical.update({'i', 'we', 'you', 'thou', 'he', 'she', 'they',
                            'will', 'shall', 'have', 'has', 'hath', 'had', 'is', 'was', 'were'})
    lexical = set(_english_words_from(word.get('context_gloss')))
    root_words = set()
    for component in components:
        if component.get('role') == 'root':
            root_words.update(_english_words_from(component.get('gloss')))
        elif component.get('role') == 'suffix':
            grammatical.update(_english_words_from(component.get('gloss')))
            grammatical.update(_ENGLISH_POSSESSIVES.get(component.get('morphology_code'), set()))
        elif component.get('role') == 'prefix':
            grammatical.update(_ENGLISH_PREFIX_WORDS.get(component.get('strongs_number'), set()))
    lexical.update(root_words)
    if 'be' in root_words:
        grammatical.update({'let', 'there', 'it'})
        grammatical.difference_update({'be', 'am', 'is', 'are', 'was', 'were', 'been'})
        lexical.update({'be', 'am', 'is', 'are', 'was', 'were', 'been'})
    lexical_stems = {_english_stem(value) for value in lexical}
    roles = [
        'grammatical' if str(token).casefold() in grammatical else
        'root' if _english_stem(token) in lexical_stems else 'unknown'
        for token in tokens
    ]
    unknown = [index for index, role in enumerate(roles) if role == 'unknown']
    if 'root' not in roles and len(unknown) == 1:
        roles[unknown[0]] = 'root'
    return roles


def _dutch_grammatical_gloss_words(components, subject):
    words = set(_DUTCH_SUBJECT_ALIASES.get(_GLOSS_SUBJECTS['nl'].get(subject), set()))
    for component in components:
        if component.get('role') == 'suffix':
            words.update(_DUTCH_POSSESSIVES.get(component.get('morphology_code'), ()))
        elif component.get('role') == 'prefix':
            meanings = _HEBREW_SERVICE_MEANINGS.get(component.get('strongs_number'), {})
            words.update(value for value in meanings.get('nl', '').split(', ') if value and ' ' not in value)
    return words


def _attach_component_display_glosses(word, language):
    components = [dict(component) for component in word.get('word_components') or []]
    parts = word.get('display_gloss_parts') or []
    if not components or not parts:
        return
    for component in components:
        component['display_gloss_parts'] = []
    roots = [index for index, component in enumerate(components) if component.get('role') == 'root']
    subject = _verb_subject(word)
    pronoun = _GLOSS_SUBJECTS[language].get(subject, '')
    subject_forms = (_DUTCH_SUBJECT_ALIASES.get(pronoun, set()) if language == 'nl'
                     else {pronoun.casefold()} if pronoun else set())
    for part in parts:
        value = str(part.get('text') or '').casefold()
        matches = []
        if part.get('role') == 'root' and len(roots) == 1:
            matches = roots
        elif part.get('role') == 'grammatical':
            for index, component in enumerate(components):
                role = component.get('role')
                code = component.get('strongs_number')
                morphology = component.get('morphology_code')
                if role == 'prefix':
                    meanings = _HEBREW_SERVICE_MEANINGS.get(code, {}).get(language, '').split(', ')
                    if value in meanings or (language == 'en' and value in _ENGLISH_PREFIX_WORDS.get(code, set())):
                        matches.append(index)
                        continue
                if role == 'suffix':
                    possessives = (_DUTCH_POSSESSIVES.get(morphology, ()) if language == 'nl'
                                   else _ENGLISH_POSSESSIVES.get(morphology, set()))
                    if value in possessives or (language == 'en' and value in _english_words_from(component.get('gloss'))):
                        matches.append(index)
                        continue
                if (value in subject_forms and component.get('analysis_origin') == 'inferred'
                        and component.get('gloss') in {'Verb person prefix', 'Verb conjugation ending'}):
                    matches.append(index)
        if len(matches) == 1:
            components[matches[0]]['display_gloss_parts'].append(part)
    word['word_components'] = components


def _original_display_glosses(payload, book_name, chapter, verse, language, reference_system):
    """Attach occurrence-specific translation words without modifying the cached original."""
    words = payload.get('words') or []
    if not words:
        return payload
    phrases = {}
    source_name = ''
    adjacent_subjects = {}
    preceding_subjects = {}
    adjacent_possessives = {}
    adjacent_prefixes = {}
    conflicting_possessives = set()
    adjacent_alternatives = set()
    kjv_phrases = {}
    kjv_realigned = {}
    occurrences = _original_token_indexes_by_code(words)
    kjv_reference = _unambiguous_tagged_reference(book_name, chapter, verse) if reference_system == 'hebrew' else (chapter, verse)
    if kjv_reference:
        assignments = _tagged_run_assignments('kjv', book_name, *kjv_reference, words)
        tagged_indexes = [index for index, tokens in assignments for _ in tokens]
        for tagged_index, (index, parts) in zip(tagged_indexes, _refine_kjv_assignments(assignments, words)):
            if index >= 0 and parts:
                kjv_phrases.setdefault(index, []).extend(parts)
                kjv_realigned.setdefault(index, []).extend([index != tagged_index] * len(parts))
    if language == 'nl':
        reference = _openvertaling_gloss_reference(book_name, chapter, verse, reference_system)
        if reference:
            data = _openvertaling_alignment_book(book_name).get(str(reference[0]), {}).get(str(reference[1]))
            if data:
                text = data['text']
                split_text = _WORD_SPLIT_RE.split(text)
                tokens = split_text[1::2]
                mapping = _openvertaling_mapping(book_name, *reference, text, [t.lower() for t in tokens], words)
                for position, index in enumerate(mapping or []):
                    if index >= 0:
                        phrases.setdefault(index, []).append(tokens[position])
                        preceding = tokens[position - 1] if (
                            position and mapping[position - 1] < 0 and not split_text[position * 2].strip()
                        ) else ''
                        subject = _verb_subject(words[index])
                        subject_forms = _DUTCH_SUBJECT_ALIASES.get(_GLOSS_SUBJECTS['nl'].get(subject), set())
                        if subject == ('3', 'm', 's'):
                            subject_forms = subject_forms | {'zij', 'ze'}
                        if preceding and preceding.casefold() in subject_forms:
                            preceding_subjects[index] = preceding
                        possessives = {
                            value for component in words[index].get('word_components') or []
                            if component.get('role') == 'suffix'
                            for value in _DUTCH_POSSESSIVES.get(component.get('morphology_code'), ())
                        }
                        if preceding.casefold() in possessives:
                            adjacent_possessives[index] = preceding
                        elif preceding.casefold() in {value for values in _DUTCH_POSSESSIVES.values() for value in values}:
                            conflicting_possessives.add(index)
                        prefix_words = {
                            value for component in words[index].get('word_components') or []
                            if component.get('role') == 'prefix'
                            if component.get('strongs_number') not in {'H9001', 'H9002', 'H9008'}
                            for value in _HEBREW_SERVICE_MEANINGS.get(component.get('strongs_number'), {}).get('nl', '').split(', ')
                            if value and ' ' not in value
                        }
                        cursor = position - 1
                        modifiers = []
                        while cursor >= 0 and mapping[cursor] < 0 and not split_text[cursor * 2 + 2].strip():
                            value = tokens[cursor]
                            if value.casefold() in prefix_words:
                                adjacent_prefixes[index] = [value] + modifiers
                                break
                            if value.casefold() not in possessives | {'de', 'het', 'een'} or modifiers:
                                break
                            modifiers.insert(0, value)
                            cursor -= 1
                        if (position and mapping[position - 1] < 0
                                and not split_text[position * 2].strip()
                                and tokens[position - 1].casefold() in {'maar', 'opdat', 'zodat', 'doordat'}):
                            adjacent_alternatives.add(index)
                        if (position + 1 < len(tokens) and mapping[position + 1] < 0
                                and not split_text[position * 2 + 2].strip()):
                            if tokens[position + 1].casefold() in subject_forms:
                                adjacent_subjects[index] = tokens[position + 1]
                source_name = 'OpenVertaling'
    elif language == 'en':
        if kjv_reference:
            phrases = kjv_phrases
            source_name = "KJV"
    if not phrases:
        return payload

    result = dict(payload)
    result['words'] = [dict(word) for word in words]
    for index, tokens in phrases.items():
        word = result['words'][index]
        components = word.get('word_components') or []
        is_hebrew = payload.get('language_code') == 'hbo'
        subject = _verb_subject(word) if is_hebrew else None
        parts = []
        person_part = None
        if is_hebrew:
            has_conjunction = any(c.get('strongs_number') in {'H9001', 'H9002'} for c in components)
            pronouns = _GLOSS_SUBJECTS[language]
            lower_tokens = {str(token).casefold() for token in tokens}
            subject_forms = (_DUTCH_SUBJECT_ALIASES.get(pronouns.get(subject), set())
                             if language == 'nl' else {pronouns.get(subject, '').casefold()})
            has_person_marker = any(
                c.get('analysis_origin') == 'inferred'
                and c.get('gloss') in {'Verb person prefix', 'Verb conjugation ending'}
                for c in components
            )
            english_subject = _GLOSS_SUBJECTS['en'].get(subject, '').casefold()
            kjv_subject = english_subject and english_subject in {
                str(token).casefold() for token in kjv_phrases.get(index, [])
            }
            impersonal = (subject == ('3', 'm', 's')
                          and any(c.get('role') == 'root' and 'be' in _english_words_from(c.get('gloss'))
                                  for c in components)
                          and bool({'it', 'there'}.intersection(
                              _english_words_from(word.get('context_gloss')) + list(lower_tokens))))
            conjunction = 'en' if language == 'nl' else 'and'
            context_starts_with_and = bool(re.match(r'^\s*and\b', str(word.get('context_gloss') or ''), re.I))
            alternatives = {'maar', 'opdat', 'zodat', 'doordat'} if language == 'nl' else {'but', 'because', 'that', 'so'}
            if (has_conjunction and context_starts_with_and and index not in adjacent_alternatives
                    and not lower_tokens.intersection(alternatives | {conjunction})):
                parts.append({'text': conjunction, 'role': 'grammatical', 'inferred': True})
            if (subject in pronouns and (not impersonal or index in preceding_subjects)
                    and (has_person_marker or kjv_subject or index in preceding_subjects)
                    and index not in adjacent_subjects and not lower_tokens.intersection(subject_forms)):
                person_part = ({'text': preceding_subjects[index], 'role': 'grammatical', 'adjacent': True}
                               if index in preceding_subjects else
                               {'text': pronouns[subject], 'role': 'grammatical', 'inferred': True})
            if person_part and conjunction not in lower_tokens:
                parts.append(person_part)
                person_part = None
        if language == 'nl' and index in adjacent_prefixes:
            parts.extend({'text': value, 'role': 'grammatical', 'adjacent': True}
                         for value in adjacent_prefixes[index]
                         if value.casefold() != adjacent_possessives.get(index, '').casefold())
        if language == 'nl' and index in adjacent_possessives:
            parts.append({'text': adjacent_possessives[index], 'role': 'grammatical', 'adjacent': True})
        elif language == 'nl' and is_hebrew and index not in conflicting_possessives:
            english_words = {str(token).casefold() for token in kjv_phrases.get(index, [])}
            root_codes = [_normalize_strongs_base_code(component.get('strongs_number'))
                          for component in components if component.get('role') == 'root']
            unique_root = bool(root_codes) and all(occurrences.get(code) == [index] for code in root_codes)
            for component in components:
                choices = _DUTCH_POSSESSIVES.get(component.get('morphology_code'), ())
                gloss = str(component.get('gloss') or '').casefold()
                if (unique_root and component.get('role') == 'suffix' and choices and gloss in english_words
                        and not lower_tokens.intersection(choices)):
                    parts.append({'text': choices[0], 'role': 'grammatical', 'inferred': True})
                    break
        english_roles = _english_gloss_roles(word, tokens) if language == 'en' and is_hebrew else []
        dutch_grammatical = _dutch_grammatical_gloss_words(components, subject) if language == 'nl' and is_hebrew else set()
        for token_index, token in enumerate(tokens):
            role = ('root' if not is_hebrew or any(c.get('role') == 'root' for c in components)
                    else 'grammatical' if components else 'unknown')
            if language == 'en' and is_hebrew:
                role = english_roles[token_index]
            elif token.casefold() in dutch_grammatical:
                role = 'grammatical'
            part = {'text': token, 'role': role}
            if language == 'en' and kjv_realigned.get(index, [])[token_index]:
                part['realigned'] = True
            parts.append(part)
            if person_part and token.casefold() == conjunction:
                parts.append(person_part)
                person_part = None
        if language == 'nl' and subject and index in adjacent_subjects:
            pronoun = adjacent_subjects[index]
            parts.append({'text': pronoun, 'role': 'grammatical', 'adjacent': True})
            if subject == ('3', 'm', 's') and pronoun.casefold() in {'zij', 'ze'}:
                word['display_gloss_note'] = 'masculine_singular_female_translation'
        if language == 'nl' and subject == ('3', 'm', 's') and preceding_subjects.get(index, '').casefold() in {'zij', 'ze'}:
            word['display_gloss_note'] = 'masculine_singular_female_translation'
        if language == 'en' and subject == ('3', 'm', 's') and 'she' in lower_tokens:
            word['display_gloss_note'] = 'masculine_singular_female_translation'
        word['display_gloss_parts'] = parts
        word['display_gloss_source'] = source_name
        if is_hebrew:
            _attach_component_display_glosses(word, language)
    result['selected_word'] = next((word for word in result['words'] if word.get('clickable')), None)
    return result


def _tagged_mapping(source, book_name, chapter, verse, display_words, words):
    assignments = _tagged_run_assignments(source, book_name, chapter, verse, words)
    if source == 'kjv':
        assignments = _refine_kjv_assignments(assignments, words)
    return _tagged_mapping_from_assignments(assignments, display_words)


def _tagged_mapping_from_assignments(assignments, display_words):
    if not assignments or not display_words:
        return None

    source_words = []
    source_mapping = []
    for token_index, segment_words in assignments:
        for segment_word in segment_words:
            source_words.append(str(segment_word).lower())
            source_mapping.append(token_index)

    mapping, matched = _transfer_alignment_by_lcs(source_words, source_mapping, display_words)
    if matched < len(display_words) * _TAGGED_COVERAGE_THRESHOLD:
        return None
    return mapping


_DUTCH_ALIGNMENT_FUNCTION_WORDS = set(
    'de het een en of maar want dat dit die deze er daar hier dan als toen '
    'in op aan bij met naar van voor uit tot door om te ten ter den der des '
    'ik mij me mijn wij we ons onze jij je jou jouw u uw jullie gij gijlieden hij hem zich zijn zij ze haar hun hen '
    'is ben bent zijn was waren wordt worden werd werden heb hebt heeft hebben had hadden '
    'zal zult zullen zou zouden kan kunnen kon konden niet geen ook al nog wel eens'.split()
)
_DUTCH_SEPARABLE_PARTICLES = set('af aan door mee na om op terug toe uit weg weder'.split())
_DUTCH_TAG_ATTACHMENT_WORDS = _DUTCH_ALIGNMENT_FUNCTION_WORDS | _DUTCH_SEPARABLE_PARTICLES


def _reconcile_tagged_segments(source, book_name, chapter, verse, segments):
    """Reconcile low-content Dutch Strong tags with reviewed links and duplicate particles."""
    if source != 'svv' or not segments:
        return segments

    working_segments = []
    for codes, words in segments:
        words = list(words)
        if not str(codes or '').strip() and len(words) > 1:
            working_segments.extend([['', [word]] for word in words])
        else:
            working_segments.append([codes, words])

    current_by_code = defaultdict(list)
    suspicious_codes = set()
    target_words = []
    word_segment_indexes = []
    for segment_index, segment in enumerate(working_segments):
        codes = [code for code in str((segment or [''])[0] or '').split()
                 if re.fullmatch(r'[HG]\d+', code)]
        words = [str(word) for word in (segment or ['', []])[1] or []]
        if words and all(_loose_word_key(word) in _DUTCH_TAG_ATTACHMENT_WORDS for word in words):
            suspicious_codes.update(codes)
        for code in codes:
            current_by_code[code].append(segment_index)
        target_words.extend(words)
        word_segment_indexes.extend([segment_index] * len(words))

    if not suspicious_codes or not target_words:
        return segments

    def apply_corrections(corrections):
        if not corrections:
            return segments
        corrected = [[codes, list(words)] for codes, words in working_segments]
        for code, source_segment, target_segment in corrections:
            corrected[source_segment][0] = ' '.join(
                existing for existing in corrected[source_segment][0].split() if existing != code
            )
            target_codes = corrected[target_segment][0].split()
            if code not in target_codes:
                target_codes.append(code)
                corrected[target_segment][0] = ' '.join(target_codes)
        return corrected

    def local_particle_corrections():
        corrections = []
        for code in suspicious_codes:
            anchors = []
            for segment_index in current_by_code.get(code, []):
                for position, word in enumerate(target_words):
                    if (word_segment_indexes[position] == segment_index
                            and _loose_word_key(word) not in _DUTCH_TAG_ATTACHMENT_WORDS):
                        anchors.append((position, segment_index))
            for source_segment in current_by_code.get(code, []):
                words = working_segments[source_segment][1]
                if not words or not all(
                    _loose_word_key(word) in _DUTCH_SEPARABLE_PARTICLES for word in words
                ):
                    continue
                source_positions = [
                    position for position, segment_index in enumerate(word_segment_indexes)
                    if segment_index == source_segment
                ]
                distances_by_segment = {}
                for anchor, target_segment in anchors:
                    if target_segment == source_segment:
                        continue
                    distance = min(abs(anchor - position) for position in source_positions)
                    distances_by_segment[target_segment] = min(
                        distance, distances_by_segment.get(target_segment, distance),
                    )
                if not distances_by_segment:
                    continue
                nearest_distance = min(distances_by_segment.values())
                nearest = [
                    target for target, distance in distances_by_segment.items()
                    if distance == nearest_distance
                ]
                if len(nearest) == 1:
                    corrections.append((code, source_segment, nearest[0]))
        return corrections

    openvertaling_reference = _openvertaling_gloss_reference(
        book_name, chapter, verse, 'english',
    )
    verse_data = (
        _openvertaling_alignment_book(book_name)
        .get(str(openvertaling_reference[0]), {})
        .get(str(openvertaling_reference[1]))
        if openvertaling_reference else None
    )
    if not verse_data:
        return apply_corrections(local_particle_corrections())
    source_words = _WORD_SPLIT_RE.findall(verse_data.get('text') or '')
    if not source_words:
        return apply_corrections(local_particle_corrections())

    def dutch_alignment_key(word):
        key = _loose_word_key(word)
        for prefix in ('terug', 'weder'):
            if key.startswith(prefix) and len(key) >= len(prefix) + 3:
                return key[len(prefix):]
        return key

    source_keys = [dutch_alignment_key(word) for word in source_words]
    target_keys = [dutch_alignment_key(word) for word in target_words]
    source_to_target = {}
    if source_keys == target_keys:
        source_to_target = dict(enumerate(range(len(source_words))))
    else:
        target_to_source, _ = _transfer_alignment_by_lcs(
            source_keys, list(range(len(source_keys))), target_keys,
        )

        source_counts = Counter(source_keys)
        target_counts = Counter(target_keys)

        def context(keys, position):
            return tuple(keys[max(0, position - 1):min(len(keys), position + 2)])

        source_contexts = [context(source_keys, position) for position in range(len(source_keys))]
        target_contexts = [context(target_keys, position) for position in range(len(target_keys))]
        source_context_counts = Counter(source_contexts)
        target_context_counts = Counter(target_contexts)
        for target_position, source_position in enumerate(target_to_source):
            if source_position < 0:
                continue
            source_context = source_contexts[source_position]
            target_context = target_contexts[target_position]
            unique_word_match = (
                source_counts[source_keys[source_position]] == 1
                and target_counts[target_keys[target_position]] == 1
            )
            unique_context_match = (
                source_context_counts[source_context] == target_context_counts[target_context] == 1
                and len(source_context) == len(target_context)
                and all(_loose_words_match(left, right)
                        for left, right in zip(source_context, target_context))
            )
            if (unique_word_match or unique_context_match) and _loose_words_match(
                source_keys[source_position], target_keys[target_position],
            ):
                source_to_target[source_position] = target_position

        for source_position in range(1, len(source_words) - 1):
            if (source_position not in source_to_target
                    and source_position - 1 in source_to_target
                    and source_position + 1 in source_to_target):
                before = source_to_target[source_position - 1]
                after = source_to_target[source_position + 1]
                if after == before + 2:
                    source_to_target[source_position] = before + 1

    def mapped_target_position(source_position):
        mapped = source_to_target.get(source_position)
        if mapped is not None:
            return mapped
        for width in range(1, 4):
            candidates = []
            for target_position in range(1, len(target_words) - 1):
                source_left = source_keys[max(0, source_position - width):source_position]
                target_left = target_keys[max(0, target_position - width):target_position]
                source_right = source_keys[source_position + 1:source_position + width + 1]
                target_right = target_keys[target_position + 1:target_position + width + 1]
                if (not source_left or not source_right or len(source_left) != len(target_left)
                        or len(source_right) != len(target_right)):
                    continue
                if (all(_loose_words_match(left, right) for left, right in zip(source_left, target_left))
                        and all(_loose_words_match(left, right) for left, right in zip(source_right, target_right))):
                    candidates.append(target_position)
            if len(candidates) == 1:
                return candidates[0]
        return None

    expected_by_code = defaultdict(list)
    for source_positions, codes in _openvertaling_link_positions(verse_data, verse_data['text'])[1]:
        target_positions = []
        for source_position in source_positions:
            target_position = mapped_target_position(source_position)
            if target_position is None:
                target_positions = []
                break
            target_positions.append(target_position)

        if (not target_positions
                or target_positions != list(range(target_positions[0], target_positions[0] + len(target_positions)))):
            continue

        content_positions = [
            position for position in target_positions
            if _loose_word_key(target_words[position]) not in _DUTCH_TAG_ATTACHMENT_WORDS
        ]
        for code in codes & suspicious_codes:
            tagged_particle_positions = [
                position for position in target_positions
                if (_loose_word_key(target_words[position]) in _DUTCH_SEPARABLE_PARTICLES
                        and code in str(working_segments[word_segment_indexes[position]][0] or '').split())
            ]
            anchor_positions = content_positions or tagged_particle_positions
            anchor_position = anchor_positions[0] if anchor_positions else target_positions[0]
            expected_by_code[code].append((
                anchor_position, word_segment_indexes[anchor_position], bool(anchor_positions),
            ))

    tagged_content_by_code = defaultdict(list)
    for code in suspicious_codes:
        for segment_index in current_by_code.get(code, []):
            for position, word in enumerate(target_words):
                if (word_segment_indexes[position] == segment_index
                        and _loose_word_key(word) not in _DUTCH_TAG_ATTACHMENT_WORDS):
                    tagged_content_by_code[code].append((position, segment_index, True))

    corrections = []
    for code in suspicious_codes:
        expected = expected_by_code.get(code, [])
        for source_segment in current_by_code.get(code, []):
            words = working_segments[source_segment][1]
            if not words or not all(
                _loose_word_key(word) in _DUTCH_TAG_ATTACHMENT_WORDS for word in words
            ):
                continue
            source_positions = [
                position for position, segment_index in enumerate(word_segment_indexes)
                if segment_index == source_segment
            ]
            is_separable_particle = all(
                _loose_word_key(word) in _DUTCH_SEPARABLE_PARTICLES for word in words
            )
            candidates_by_anchor = {
                (anchor, target_segment, is_content): (min(
                    abs(anchor - position) for position in source_positions
                ), anchor, target_segment, is_content)
                for anchor, target_segment, is_content in (
                    expected + (tagged_content_by_code[code] if is_separable_particle else [])
                )
            }
            candidates = [
                *candidates_by_anchor.values()
            ]
            if not candidates:
                continue
            nearest_distance = min(distance for distance, _, _, _ in candidates)
            nearest = [item for item in candidates if item[0] == nearest_distance]
            if len(nearest) > 1 and all(item[3] for item in nearest):
                preceding = [item for item in nearest if item[1] < min(source_positions)]
                if len(preceding) == 1:
                    nearest = preceding
            tagged_particle_anchor = (
                len(nearest) == 1
                and nearest[0][2] in current_by_code.get(code, [])
                and all(_loose_word_key(word) in _DUTCH_SEPARABLE_PARTICLES
                        for word in working_segments[nearest[0][2]][1])
            )
            if ((is_separable_particle or tagged_particle_anchor or nearest_distance <= 3)
                    and len(nearest) == 1 and nearest[0][3]
                    and nearest[0][2] != source_segment):
                corrections.append((code, source_segment, nearest[0][2]))

    return apply_corrections(corrections)


def _translation_alignment_sources(book, chapter, verse, words, language, reference_system='english'):
    """Return local, occurrence-resolved anchors in the translation's own language."""
    sources = []
    tagged_reference = _unambiguous_tagged_reference(book, chapter, verse) if reference_system == 'hebrew' else (chapter, verse)
    if tagged_reference:
        source = 'svv' if language == 'nl' else 'kjv'
        assignments = _tagged_run_assignments(source, book, *tagged_reference, words)
        if source == 'kjv':
            assignments = _refine_kjv_assignments(assignments, words)
        source_words = [str(token) for _, tokens in assignments for token in tokens]
        source_mapping = [index for index, tokens in assignments for _ in tokens]
        if source_words:
            sources.append((TAGGED_BIBLE_SOURCES[source]['label'], source_words, source_mapping))
    if language == 'nl':
        reference = _openvertaling_gloss_reference(book, chapter, verse, reference_system)
        if reference:
            data = _openvertaling_alignment_book(book).get(str(reference[0]), {}).get(str(reference[1]))
            if data:
                text = re.sub(r'\s+', ' ', data['text']).strip()
                source_words = _WORD_SPLIT_RE.findall(text)
                mapping = _openvertaling_mapping(book, *reference, text, [word.casefold() for word in source_words], words)
                if mapping is not None:
                    sources.append(('OpenVertaling', source_words, mapping))
    return sources


def _source_anchor_alignment(display_words, sources, language, mapping=None, method=''):
    """Project only unambiguous exact words or same-token phrases, without an overall coverage cutoff."""
    if not sources:
        return mapping, method, {}
    target_keys = [_loose_word_key(word) for word in display_words]
    target_counts = Counter(target_keys)
    function_words = _DUTCH_ALIGNMENT_FUNCTION_WORDS if language == 'nl' else _ENGLISH_FUNCTION_WORDS
    proposals = {}
    exact_sources = []

    def propose(position, index, label):
        proposals.setdefault(position, {}).setdefault(index, set()).add(label)

    for label, source_words, source_mapping in sources:
        keys = [_loose_word_key(word) for word in source_words]
        if (keys == target_keys or (label == 'OpenVertaling'
                and ['yhwh' if key == 'jahweh' else key for key in keys] == target_keys)):
            exact_sources.append(source_mapping)
        occurrences = {}
        for key, index in zip(keys, source_mapping):
            occurrences.setdefault(key, set()).add(index)
        for position, key in enumerate(target_keys):
            targets = occurrences.get(key, set())
            if len(key) >= 3 and key not in function_words and target_counts[key] == 1 and len(targets) == 1:
                index = next(iter(targets))
                if index >= 0:
                    propose(position, index, label)

        # A pronoun/article may travel with its content word, never on its own.
        for start, index in enumerate(source_mapping):
            if index < 0:
                continue
            for end in range(start + 2, min(start + 6, len(keys)) + 1):
                if source_mapping[end - 1] != index:
                    break
                phrase = keys[start:end]
                if not any(len(key) >= 3 and key not in function_words for key in phrase):
                    continue
                positions = [pos for pos in range(len(target_keys) - len(phrase) + 1)
                             if target_keys[pos:pos + len(phrase)] == phrase]
                source_positions = [pos for pos in range(len(keys) - len(phrase) + 1)
                                    if keys[pos:pos + len(phrase)] == phrase]
                if len(positions) == len(source_positions) == 1:
                    for position in range(positions[0], positions[0] + len(phrase)):
                        propose(position, index, label)

    direct = bool(exact_sources)
    result = (list(mapping if mapping is not None and method == 'tagged' else exact_sources[0])
              if direct else [-1] * len(target_keys))
    evidence = {}
    for position, targets in proposals.items():
        if len(targets) != 1 or result[position] >= 0:
            continue
        index, labels = next(iter(targets.items()))
        result[position] = index
        evidence[position] = {'inferred': True, 'confidence': 'high' if len(labels) > 1 else 'medium',
                              'sources': sorted(labels)}
    return result, 'tagged' if direct else 'anchored', evidence


@lru_cache(maxsize=8)
def _cached_tagged_usage_index(source, path, modified_ns, changed_ns, size):
    """Concordance of how the tagged edition renders each Strong's number, most frequent first."""
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _tagged_usage_index(source):
    path = tagged_bible_root() / source / '_usage.json.gz'
    try:
        stat = path.stat()
    except OSError:
        return {}
    return _cached_tagged_usage_index(
        source, str(path), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size,
    )


def _local_usage_entries(usage_index, code):
    return [
        {
            'label': str(entry[0]),
            'count': int(entry[1]),
            'references': list(entry[2]) if len(entry) > 2 and isinstance(entry[2], list) else [],
        }
        for entry in (usage_index.get(_normalize_strongs_base_code(code)) or [])
        if isinstance(entry, (list, tuple)) and len(entry) >= 2
    ]


@lru_cache(maxsize=1)
def _load_openvertaling_usage_index():
    path = Path(__file__).resolve().parents[2] / 'data' / 'local_bibles' / 'openvertaling' / 'woordkoppelingen' / '_usage.json.gz'
    with gzip.open(path, 'rt', encoding='utf-8') as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or any(
        not isinstance(entries, list) or any(
            not isinstance(entry, list) or len(entry) != 3 or
            not isinstance(entry[0], str) or not isinstance(entry[1], int) or
            not isinstance(entry[2], list) or not all(isinstance(ref, str) for ref in entry[2])
            for entry in entries)
        for entries in data.values()
    ):
        raise ValueError(f'Invalid OpenVertaling usage index: {path}')
    return data


def _openvertaling_usage_index():
    try:
        return _load_openvertaling_usage_index(), False
    except (OSError, ValueError, TypeError):
        logging.getLogger(__name__).exception('Cannot load OpenVertaling word usage index.')
        return {}, True


def _add_openvertaling_usage(payload):
    index, unavailable = _openvertaling_usage_index()
    sv_index = _tagged_usage_index('svv')

    def enrich_related_word(word):
        code = word.get('strongs_number') or word.get('strong')
        return {
            **word,
            'local_usage': _local_usage_entries(sv_index, code),
            'openvertaling_usage': _local_usage_entries(index, code),
        }

    def enrich_candidate(candidate):
        result = dict(candidate)
        code = _normalize_strongs_base_code(candidate.get('strongs_number'))
        result['openvertaling_usage'] = _local_usage_entries(index, code)
        result['root_words'] = [enrich_related_word(root) for root in candidate.get('root_words') or []]
        result['lxx_hebrew_equivalents'] = [
            enrich_related_word(item) for item in candidate.get('lxx_hebrew_equivalents') or []
        ]
        return result

    result = dict(payload)
    result['openvertaling_usage_unavailable'] = unavailable
    result['words'] = []
    for word in payload.get('words') or []:
        enriched = dict(word)
        enriched['candidates'] = [enrich_candidate(candidate) for candidate in word.get('candidates') or []]
        result['words'].append(enriched)
    result['selected_word'] = next((word for word in result['words'] if word.get('clickable')), None)
    return result


def _local_source_name(language_code):
    source = GLOSS_SOURCE_BY_LANGUAGE.get(str(language_code or '').strip().lower()[:2])
    return TAGGED_BIBLE_SOURCES[source]['label'] if source else ''


def strongs_word_summary(code, language_code='en'):
    normalized = _normalize_strongs_base_code(code)
    if not re.fullmatch(r'[HG]\d+', normalized):
        raise ValueError('Invalid Strong\'s number.')
    language = 'hebrew' if normalized.startswith('H') else 'greek'
    entry = (_lookup_step_lexicon_entry(str(code).upper(), language)
             or _lookup_step_lexicon_entry(normalized, language)
             or _lookup_step_lexicon_entry(normalized[0] + normalized[1:].zfill(4), language))
    if not entry:
        raise ValueError('Strong\'s entry not found.')
    source = GLOSS_SOURCE_BY_LANGUAGE.get(str(language_code).lower()[:2])
    local_usage = _tagged_usage_index(source).get(normalized, []) if source else []
    return {
        'strongs_number': normalized,
        'source_strongs_number': entry['strongs_number'],
        'lemma': entry.get('lemma', ''),
        'transliteration': entry.get('transliteration', ''),
        'gloss': entry.get('short_gloss', ''),
        'local_gloss': str(local_usage[0][0]) if local_usage else '',
        'language': 'Hebrew' if language == 'hebrew' else 'Greek',
    }


def strongs_word_detail(code, language_code='en'):
    summary = strongs_word_summary(code, language_code)
    language = 'hebrew' if summary['language'] == 'Hebrew' else 'greek'
    code = summary['strongs_number']
    entry_code = summary['source_strongs_number']
    candidate = _candidate_payload(entry_code, language, {})
    candidate['strongs_number'] = code
    source = GLOSS_SOURCE_BY_LANGUAGE.get(str(language_code or '').strip().lower()[:2])
    if source:
        candidate['local_usage'] = _local_usage_entries(_tagged_usage_index(source), summary['strongs_number'])
    letters = _hebrew_letter_data(summary['lemma']) if language == 'hebrew' else []
    components = []
    if language == 'hebrew':
        service = 9001 <= int(code[1:]) <= 9049 or int(code[1:]) in {853, 854}
        components = [{
            'strongs_number': candidate['source_strongs_number'],
            'analysis_origin': 'lexicon',
            'surface': summary['lemma'], 'lemma': summary['lemma'],
            'role': 'grammatical' if service else 'root',
            'gloss': summary['gloss'], 'local_gloss': summary['local_gloss'], 'letters': letters,
        }]
    result = {
        'detail_kind': 'lemma',
        'language_code': 'hbo' if language == 'hebrew' else 'grc',
        'language_label': summary['language'],
        'local_source_name': _local_source_name(language_code),
        'words': [{
            'text': summary['lemma'], 'clickable': True, 'has_candidates': True,
            'candidates': [candidate], 'word_components': components,
            'hebrew_letters': letters,
            'gematria_value': sum(letter['value'] for letter in letters),
        }],
    }
    return _add_openvertaling_usage(result) if str(language_code or '').strip().lower()[:2] == 'nl' else result


def strongs_occurrence_word_detail(code, book, chapter, verse, word_index, language_code='en'):
    """Use the exact tagged token, including its inflection and component morphology."""
    summary = strongs_word_summary(code)
    language = original_language_code(book)
    lines = _search_stepbible_book_rows(book).get(f'{_stepbible_book_code(book)}.{chapter}:{verse}', [])
    rows = [_parse_stepbible_row(line, language) for line in lines]
    rows = [row for row in rows if row and str(row.get('surface_text') or '').strip()]
    if word_index < 0 or word_index >= len(rows):
        raise ValueError('Original word occurrence not found.')
    row = rows[word_index]
    if summary['strongs_number'] not in {
        _normalize_strongs_base_code(item) for item in row.get('strongs_numbers') or []
    }:
        raise ValueError('Original word occurrence does not match the Strong\'s number.')
    word = _token_payload_from_step_row(row, language)
    localized = {}
    if str(language_code or '').strip().lower()[:2] in {*GLOSS_SOURCE_BY_LANGUAGE, 'en'}:
        localized = localized_original_text_payload(book, chapter, verse, language_code)
        localized_words = localized.get('words') or []
        if word_index >= len(localized_words) or localized_words[word_index]['text'] != word['text']:
            raise ValueError('Localized original word occurrence does not match the tagged token.')
        word = localized_words[word_index]
    return {
        'detail_kind': 'occurrence',
        'book': book, 'chapter': chapter, 'verse': verse,
        'language_code': 'hbo' if language == 'hebrew' else 'grc',
        'language_label': summary['language'],
        'words': [word],
        'local_source_name': _local_source_name(language_code),
        'openvertaling_usage_unavailable': localized.get('openvertaling_usage_unavailable', False),
    }


def strongs_occurrence_references(code, versification='nrsv'):
    summary = strongs_word_summary(code)
    language = 'hebrew' if summary['language'] == 'Hebrew' else 'greek'
    usage = _stepbible_usage_index(language)
    references = (usage['exact'].get(summary['source_strongs_number'], [])
                  if re.fullmatch(r'[HGhg]\d+[A-Za-z]+', str(code))
                  else usage['base'].get(summary['strongs_number'], []))
    normalized = []
    for reference in references:
        match = re.match(r'^([^.]+)\.(\d+)[.:](\d+)', reference)
        if not match:
            raise ValueError('Invalid concordance reference.')
        chapter, start, end = int(match[2]), int(match[3]), int(match[3])
        if versification == 'kjv' and '[' in reference:
            alternate = re.search(r'\[(\d+)\.(\d+)[a-z]?(?:-(\d+)[a-z]?)?\]', reference)
            if not alternate:
                raise ValueError('Unsupported KJV concordance numbering.')
            chapter = int(alternate[1])
            start = int(alternate[2])
            end = int(alternate[3] or start)
        normalized.extend(f'{match[1]}.{chapter}:{verse}' for verse in range(start, end + 1))
    book_order = {
        _stepbible_book_code(book).lower(): index
        for index, book in enumerate([*_STEPBIBLE_OT_FILES, *_STEPBIBLE_NT_FILES])
    }
    def sort_key(reference):
        book, position = reference.split('.', 1)
        chapter, verse = position.split(':')
        return book_order[book.lower()], int(chapter), int(verse)
    return sorted({ref for ref in normalized if not ref.endswith(':0')}, key=sort_key)


def search_strongs_dictionary(query, language_code='en'):
    """Search local lexicon labels, original lemmas and tagged Dutch renderings."""
    query = str(query).strip()
    if re.fullmatch(r'[HGhg]0*\d+', query):
        try:
            return [strongs_word_summary(query.upper(), language_code)]
        except ValueError:
            return []
    terms = _WORD_SPLIT_RE.findall(_strip_marks(query).casefold())
    if not terms:
        return []
    source = GLOSS_SOURCE_BY_LANGUAGE.get(str(language_code)[:2], 'svv')
    local_usage = _tagged_usage_index(source)
    found = {}
    for language in ('hebrew', 'greek'):
        for code, entry in _stepbible_lexicon(language).items():
            normalized = _normalize_strongs_base_code(code)
            labels = ' '.join(str(item[0]) for item in local_usage.get(normalized, []))
            haystack = _strip_marks(' '.join([
                entry.get('lemma', ''), entry.get('transliteration', ''),
                entry.get('short_gloss', ''), labels,
            ])).casefold()
            words = _WORD_SPLIT_RE.findall(haystack)
            if all(any(term == word or _english_stem(term) == _english_stem(word) for word in words)
                   for term in terms):
                if normalized not in found:
                    found[normalized] = dict(strongs_word_summary(code, language_code), source_strongs_numbers=[])
                source_code = entry['strongs_number']
                if source_code not in found[normalized]['source_strongs_numbers']:
                    found[normalized]['source_strongs_numbers'].append(source_code)
    return sorted(found.values(), key=lambda item: (item['strongs_number'][0], int(item['strongs_number'][1:])))


def search_result_word_study(results, query, tagged_source='', allow_scoring=False, language_code='en'):
    """Reverse existing verse-word alignment using only local tagged/lexicon data."""
    query_terms = {word.casefold() for word in _WORD_SPLIT_RE.findall(query)}
    query_stems = {_english_stem(word) for word in query_terms} if tagged_source == 'kjv' or allow_scoring else set()
    found = {}
    unaligned = 0
    anchor_language = 'nl' if tagged_source == 'svv' else 'en' if tagged_source == 'kjv' or allow_scoring else ''
    for result in results:
        book, chapter, verse = result['book'], result['chapter'], result['verse']
        language = original_language_code(book)
        rows = []
        words = []
        positions = []
        assignments = []
        anchor_sources = {}
        for part_chapter, part_verse in result.get('verse_positions', [(chapter, verse)]):
            lines = _search_stepbible_book_rows(book).get(f'{_stepbible_book_code(book)}.{part_chapter}:{part_verse}', [])
            part_rows = [_parse_stepbible_row(line, language) for line in lines]
            part_rows = [row for row in part_rows if row and str(row.get('surface_text') or '').strip()]
            part_words = []
            for word_index, row in enumerate(part_rows):
                candidates = []
                for code in row.get('strongs_numbers') or []:
                    entry = _lookup_step_lexicon_entry(code, language) or {}
                    candidates.append({'strongs_number': code, 'glosses': [entry.get('short_gloss', '')]})
                part_words.append({
                    'candidates': candidates, 'clickable': bool(candidates),
                    'context_gloss': row.get('context_translation', ''),
                    'translation_label': row.get('translation_label', ''),
                    'word_components': row.get('word_components') or [],
                })
                positions.append((part_chapter, part_verse, word_index))
            if tagged_source:
                part_assignments = _tagged_run_assignments(tagged_source, book, part_chapter, part_verse, part_words)
                if tagged_source == 'kjv':
                    part_assignments = _refine_kjv_assignments(part_assignments, part_words)
                assignments.extend(
                    (index + len(words) if index >= 0 else -1, segment_words)
                    for index, segment_words in part_assignments
                )
            if anchor_language:
                for label, source_words, source_mapping in _translation_alignment_sources(
                        book, part_chapter, part_verse, part_words, anchor_language):
                    combined_words, combined_mapping = anchor_sources.setdefault(label, ([], []))
                    combined_words.extend(source_words)
                    combined_mapping.extend(index + len(words) if index >= 0 else -1 for index in source_mapping)
            rows.extend(part_rows)
            words.extend(part_words)
        displayed = _WORD_SPLIT_RE.findall(_strip_html(result.get('text', '')))
        mapping = _tagged_mapping_from_assignments(assignments, [word.casefold() for word in displayed]) if tagged_source else None
        method = 'tagged'
        if mapping is None and allow_scoring:
            mapping = _align_english_words([word.casefold() for word in displayed],
                                          [_alignment_spec_for_word(word) for word in words])
            method = 'lexicon'
        if anchor_sources:
            mapping, method, _ = _source_anchor_alignment(
                displayed, [(label, tokens, indexes) for label, (tokens, indexes) in anchor_sources.items()],
                anchor_language, mapping, method,
            )
        if mapping is None:
            unaligned += 1
            continue
        for text, index in zip(displayed, mapping):
            if index < 0 or (text.casefold() not in query_terms and _english_stem(text) not in query_stems):
                continue
            for candidate in words[index]['candidates']:
                code = _normalize_strongs_base_code(candidate['strongs_number'])
                if code.startswith('H') and int(code[1:]) >= 9000:
                    continue
                if code not in found:
                    found[code] = dict(strongs_word_summary(code, language_code), matched_references=[],
                                       matched_occurrences=[], alignment_method=method)
                if result['reference'] not in found[code]['matched_references']:
                    found[code]['matched_references'].append(result['reference'])
                part_chapter, part_verse, word_index = positions[index]
                occurrence = {
                    'book': book, 'chapter': part_chapter, 'verse': part_verse, 'word_index': word_index,
                    'reference': result['reference'], 'text': rows[index]['surface_text'],
                    'source_strongs_number': candidate['strongs_number'],
                }
                if occurrence not in found[code]['matched_occurrences']:
                    found[code]['matched_occurrences'].append(occurrence)
    return {'candidates': list(found.values()), 'unaligned_results': unaligned}


def _translate_original_glosses(texts, language_code):
    from walkasjesus_app.views.user_preferences import _translate_google_batch

    keys = {
        text: 'bible_study:gloss-translation:v1:' + hashlib.sha256(
            f'{language_code}:{text}'.encode('utf-8')
        ).hexdigest()
        for text in texts
    }
    cached = cache.get_many(keys.values())
    missing = [text for text in texts if keys[text] not in cached]
    if missing:
        translated = _translate_google_batch(missing, language_code, batch_only=True)
        if len(translated) != len(missing) or any(not isinstance(item, str) or not item.strip() for item in translated):
            raise ValueError('Incomplete original-text translation response')
        new_values = {keys[text]: value for text, value in zip(missing, translated)}
        cache.set_many(new_values, ORIGINAL_TEXT_CACHE_TIMEOUT)
        cached.update(new_values)
    return [cached[keys[text]] for text in texts]


def localized_original_text_payload(book_name, chapter, verse, language_code='en', reference_system='english'):
    """Original-language payload enriched with glosses from a tagged edition in the UI language."""
    source = GLOSS_SOURCE_BY_LANGUAGE.get(str(language_code or '').strip().lower()[:2])
    if not source:
        payload = original_text_payload(book_name, chapter, verse, reference_system)
        if str(language_code or '').strip().lower()[:2] == 'en':
            return _original_display_glosses(payload, book_name, chapter, verse, 'en', reference_system)
        return payload

    cache_key = f'bible_study:original-local:v62:{reference_system}:{source}:{book_name}:{chapter}:{verse}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    payload = original_text_payload(book_name, chapter, verse, reference_system)
    words = payload.get('words') or []
    phrases_by_token = {}
    phrases_by_component = {}
    tagged_reference = (
        _unambiguous_tagged_reference(book_name, chapter, verse)
        if reference_system == 'hebrew' else (chapter, verse)
    )
    if not tagged_reference:
        return _add_openvertaling_usage(_original_display_glosses(payload, book_name, chapter, verse, 'nl', reference_system))
    tagged_chapter, tagged_verse = tagged_reference
    tagged_segments = _tagged_segments(source, book_name, tagged_chapter, tagged_verse)
    assignments = _tagged_run_assignments(source, book_name, tagged_chapter, tagged_verse, words)
    for segment, (token_index, segment_words) in zip(tagged_segments, assignments):
        if token_index < 0 or not segment_words:
            continue
        phrase = ' '.join(segment_words)
        phrases_by_token.setdefault(token_index, []).append(phrase)
        for code in _extract_step_codes((segment or [''])[0]):
            base_code = _normalize_strongs_base_code(code)
            phrases_by_component.setdefault((token_index, base_code), []).append(phrase)

    usage_index = _tagged_usage_index(source)
    enriched = dict(payload)
    enriched['words'] = [
        {
            **word,
            'candidates': [dict(candidate) for candidate in word.get('candidates') or []],
            'word_components': copy.deepcopy(word.get('word_components') or []),
            'hebrew_letters': copy.deepcopy(word.get('hebrew_letters') or []),
            'grammar_details': copy.deepcopy(word.get('grammar_details') or []),
        }
        for word in payload.get('words') or []
    ]

    unresolved_words = []
    unresolved_components = []
    unresolved_morphology = []
    for index, word in enumerate(enriched.get('words') or []):
        word['local_gloss'] = ' '.join(_dedupe_preserve_order(phrases_by_token.get(index) or []))
        for candidate in word.get('candidates') or []:
            code = _normalize_strongs_base_code(candidate.get('strongs_number'))
            candidate['local_usage'] = _local_usage_entries(usage_index, code)
        # Words the tagged edition left untagged still get its most common rendering.
        if not word['local_gloss']:
            primary_usage = ((word.get('candidates') or [{}])[0] or {}).get('local_usage') or []
            word['local_gloss'] = str(primary_usage[0]['label']) if primary_usage else ''

        if not word['local_gloss'] and word.get('clickable'):
            raw_en = str(word.get('context_gloss') or word.get('translation_label') or '').strip()
            clean_en = re.sub(r'\[.*?\]|<.*?>', '', raw_en)
            clean_en = re.sub(r'\s+', ' ', clean_en).strip(' -.,;:')
            unresolved_words.append((word, clean_en or raw_en))

        for component in word.get('word_components') or []:
            component_code = _normalize_strongs_base_code(component.get('strongs_number'))
            exact_phrases = _dedupe_preserve_order(phrases_by_component.get((index, component_code)) or [])
            if exact_phrases:
                component['local_gloss'] = ' '.join(exact_phrases)
            else:
                local_renderings = usage_index.get(component_code) or []
                component['local_gloss'] = str(local_renderings[0][0]) if local_renderings else ''
            if not component['local_gloss'] and component.get('gloss'):
                raw_component_gloss = str(component.get('gloss') or '').strip()
                clean_component_gloss = re.sub(r'\[.*?\]|<.*?>', '', raw_component_gloss)
                clean_component_gloss = re.sub(r'\s+', ' ', clean_component_gloss).strip(' -.,;:')
                if source == 'svv' and component.get('morphology_code') in {'Op2m', 'Op2f', 'Pp2m', 'Pp2f'} and clean_component_gloss.lower() == 'you':
                    component['local_gloss'] = 'jullie'
                else:
                    unresolved_components.append((component, clean_component_gloss or raw_component_gloss))

            if component.get('morphology_description'):
                unresolved_morphology.append((component, str(component['morphology_description']).strip()))

        for morphology in word.get('grammar_details') or []:
            if morphology.get('description'):
                unresolved_morphology.append((morphology, str(morphology['description']).strip()))

    translation_failed = False
    if unresolved_words or unresolved_components or unresolved_morphology:
        try:
            texts_to_translate = _dedupe_preserve_order(
                text for _, text in unresolved_words + unresolved_components + unresolved_morphology if text
            )
            if texts_to_translate:
                translated = _translate_original_glosses(texts_to_translate, language_code)
                translated_by_text = dict(zip(texts_to_translate, translated))
                for word, text in unresolved_words:
                    if translated_by_text.get(text):
                        word['local_gloss'] = translated_by_text[text].strip()
                for component, text in unresolved_components:
                    if translated_by_text.get(text):
                        component['local_gloss'] = translated_by_text[text].strip()
                for morphology, text in unresolved_morphology:
                    if translated_by_text.get(text):
                        morphology['local_description'] = translated_by_text[text].strip()
        except (requests.RequestException, ValueError):
            logging.getLogger(__name__).exception('Cannot translate original-text glosses and grammar.')
            translation_failed = True

    enriched['local_language'] = str(language_code or '')[:2]
    enriched['local_source_name'] = _local_source_name(language_code)
    if str(language_code or '').strip().lower()[:2] == 'nl':
        for word in enriched.get('words') or []:
            for letter in word.get('hebrew_letters') or []:
                letter['name_local'] = _HEBREW_LETTER_NAMES_NL.get(letter.get('name'), letter.get('name', ''))
                letter['traditional_image_local'] = _HEBREW_TRADITIONAL_IMAGES_NL.get(
                    letter.get('traditional_image'), letter.get('traditional_image', '')
                )
            for component in word.get('word_components') or []:
                for letter in component.get('letters') or []:
                    letter['name_local'] = _HEBREW_LETTER_NAMES_NL.get(letter.get('name'), letter.get('name', ''))
                    letter['traditional_image_local'] = _HEBREW_TRADITIONAL_IMAGES_NL.get(
                        letter.get('traditional_image'), letter.get('traditional_image', '')
                    )
    enriched['selected_word'] = next((word for word in enriched['words'] if word['clickable']), None)
    enriched = _original_display_glosses(enriched, book_name, chapter, verse, 'nl', reference_system)
    enriched = _add_openvertaling_usage(enriched)
    if not enriched['openvertaling_usage_unavailable'] and not translation_failed:
        cache.set(cache_key, enriched, ORIGINAL_TEXT_CACHE_TIMEOUT)
    return enriched