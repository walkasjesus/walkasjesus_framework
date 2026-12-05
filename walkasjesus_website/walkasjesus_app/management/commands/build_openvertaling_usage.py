import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from bible_lib import BibleBooks
from django.core.management.base import BaseCommand

from walkasjesus_app.lib.strongs_service import _WORD_SPLIT_RE, _normalize_strongs_base_code, _openvertaling_alignment_book
from walkasjesus_app.models.bibles import LocalOpenVertalingBible, local_bible_root


def accepted_links(data, local_text):
    source_text = re.sub(r'\s+', ' ', data['text']).strip()
    local_text = re.sub(r'\s+', ' ', local_text).strip()
    if source_text != local_text and re.sub(r'\bJAHWEH\b', 'YHWH', source_text) != local_text:
        return []
    tokens = _WORD_SPLIT_RE.findall(source_text)
    positions = defaultdict(list)
    for index, token in enumerate(tokens):
        positions[token.casefold()].append(index)
    candidates = defaultdict(set)
    for link in data['links']:
        if link.get('reviewstatus') not in {'handmatig_gecontroleerd', 'automatisch_hoog_vertrouwen'}:
            continue
        text, occurrence, codes = link.get('tekst'), link.get('voorkomen'), link.get('strongs')
        if (not isinstance(text, str) or not _WORD_SPLIT_RE.fullmatch(text) or
                not isinstance(occurrence, int) or isinstance(occurrence, bool) or occurrence < 1 or
                not isinstance(codes, list) or len(codes) != 1 or not isinstance(codes[0], str)):
            continue
        code = _normalize_strongs_base_code(codes[0])
        matches = positions[text.casefold()]
        if not re.fullmatch(r'[HG]\d+', code) or occurrence > len(matches):
            continue
        candidates[matches[occurrence - 1]].add(code)
    return [(tokens[index].lower(), next(iter(codes))) for index, codes in candidates.items() if len(codes) == 1]


class Command(BaseCommand):
    help = 'Build a text-free concordance from the bundled OpenVertaling word links.'

    def handle(self, *args, **options):
        usage = defaultdict(Counter)
        references = defaultdict(lambda: defaultdict(list))
        bible = LocalOpenVertalingBible('openvertaling')
        local_index = bible._load_index(bible.filename)
        for book_name in LocalOpenVertalingBible.BOOK_SLUGS.values():
            book = BibleBooks[book_name]
            code = BibleBooks.abbreviation(book)
            code = code[:2] + code[2:].lower() if code[:1].isdigit() else code[:1] + code[1:].lower()
            for chapter, verses in _openvertaling_alignment_book(book.name).items():
                for verse, data in verses.items():
                    local_text = local_index[book.name].get(int(chapter), {}).get(int(verse), '')
                    for label, strong in accepted_links(data, local_text):
                        usage[strong][label] += 1
                        reference = f'{code}.{chapter}:{verse}'
                        if reference not in references[strong][label]:
                            references[strong][label].append(reference)
        result = {
            code: [[label, count, references[code][label]] for label, count in counter.most_common()]
            for code, counter in sorted(usage.items())
        }
        path = Path(local_bible_root()) / 'openvertaling' / 'woordkoppelingen' / '_usage.json.gz'
        encoded = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        with path.open('wb') as handle:
            with gzip.GzipFile(filename='', mode='wb', fileobj=handle, mtime=0) as compressed:
                compressed.write(encoded)
        self.stdout.write(f'Wrote {len(result)} Strong numbers to {path}.')
