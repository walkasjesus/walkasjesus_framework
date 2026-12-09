import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

from bible_lib import BibleBooks
from django.core.management.base import BaseCommand

from walkasjesus_app.lib.strongs_service import (
    _openvertaling_alignment_book, _openvertaling_link_positions,
)
from walkasjesus_app.models.bibles import LocalOpenVertalingBible, local_bible_root


def accepted_links(data, local_text):
    local_tokens, links = _openvertaling_link_positions(data, local_text)
    return [
        (' '.join(local_tokens[index] for index in positions).lower(), code)
        for positions, codes in links for code in sorted(codes)
    ]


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
