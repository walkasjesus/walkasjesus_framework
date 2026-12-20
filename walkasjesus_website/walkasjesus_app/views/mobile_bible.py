import json
from functools import lru_cache

from django.utils.html import strip_tags

from walkasjesus_app.models.bible_books import BibleBooks
from walkasjesus_app.models.bibles import LocalOpenVertalingBible, local_bible_root


EDITIONS = ('openvertaling', 'openvertaling-parafrase', 'statenvertaling', 'asv')
BOOKS = tuple(book.name for book in BibleBooks)
BOOK_NUMBERS = {book: index for index, book in enumerate(BOOKS, 1)}


@lru_cache(maxsize=2)
def _json_index(filename, modified, size):
    with (local_bible_root() / filename).open(encoding='utf-8') as source:
        payload = json.load(source)
    if not isinstance(payload, dict) or not isinstance(payload.get('verses'), list):
        raise ValueError(f'Invalid Bible dataset: {filename}')
    index = {name: {} for name in BOOKS}
    for item in payload['verses']:
        if not isinstance(item, dict):
            raise ValueError(f'Invalid Bible verse: {filename}')
        book, chapter, verse, text = (item.get(key) for key in ('book', 'chapter', 'verse', 'text'))
        if (type(book) is not int or not 1 <= book <= len(BOOKS)
                or type(chapter) is not int or chapter < 1
                or type(verse) is not int or verse < 1
                or not isinstance(text, str)):
            raise ValueError(f'Invalid Bible verse: {filename}')
        verses = index[BOOKS[book - 1]]
        if (chapter, verse) in verses:
            raise ValueError(f'Duplicate Bible verse: {filename}')
        text = strip_tags(text).replace('{{', '').replace('}}', '').strip()
        verses[(chapter, verse)] = text
    if any(not verses for verses in index.values()):
        raise ValueError(f'Incomplete Bible dataset: {filename}')
    return index


def _load_index(filename):
    stat = (local_bible_root() / filename).stat()
    return _json_index(filename, stat.st_mtime_ns, stat.st_size)


def _format_verses(verses):
    return '\n'.join(f'{chapter}:{verse} {text}' for chapter, verse, text in verses)


def passage_texts(reference, indexes):
    book = reference.book
    start = (reference.begin_chapter, reference.begin_verse)
    end = (reference.end_chapter or start[0], reference.end_verse or start[1])
    result = dict.fromkeys(EDITIONS)
    if book not in BOOKS or min(*start, *end) < 1 or end < start:
        return result
    for edition, books in indexes.items():
        verses = books[book]
        if start not in verses or end not in verses:
            continue
        positions = sorted(position for position in verses if start <= position <= end)
        consecutive = all(
            (chapter == previous_chapter and verse == previous_verse + 1)
            or (chapter == previous_chapter + 1 and verse == 1)
            for (previous_chapter, previous_verse), (chapter, verse) in zip(positions, positions[1:])
        )
        if positions and consecutive and all(verses[position] for position in positions):
            result[edition] = _format_verses((c, v, verses[(c, v)]) for c, v in positions)
    return result


def catalog_bibles():
    indexes = {
        'asv': _load_index('asv/asv.json'),
        'statenvertaling': _load_index('statenvertaling/stv.json'),
    }
    for edition in LocalOpenVertalingBible.EDITIONS:
        bible = LocalOpenVertalingBible(edition)
        books = bible._load_index(bible.filename)
        indexes[edition] = {
            book: {(chapter, verse): text for chapter, verses in chapters.items() for verse, text in verses.items()}
            for book, chapters in books.items()
        }
    return indexes
