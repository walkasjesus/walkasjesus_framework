import gzip
import logging
import json
import re
from functools import lru_cache
from pathlib import Path

from bible_lib import BibleFactory, Bible, BibleBooks as BibleLibBibleBooks
from django.conf import settings
from django.db import models
from django.utils import translation

from walkasjesus_app.lib.access_policy import cjb_bible_id
from walkasjesus_app.models.bible_books import BibleBooks


def local_bible_root():
    return Path(__file__).resolve().parents[2] / 'data' / 'local_bibles'


class LocalStatenvertalingBible(Bible):
    """Dutch Statenvertaling served from the bundled public-domain CrossWire text."""

    DATA_KEY = 'statenvertaling'
    is_local_source = True

    def __init__(self, bible_id):
        super().__init__(bible_id=bible_id)
        self.name = 'Statenvertaling'
        self.language = 'nl'
        self.abbreviation = 'SV'
        self.copyright = (
            'Statenvertaling (publiek domein). Tekst en Strong-nummers via CrossWire Bible Society.'
        )

    @staticmethod
    @lru_cache(maxsize=8)
    def _chapters(book_name):
        path = local_bible_root() / LocalStatenvertalingBible.DATA_KEY / f'{book_name}.json.gz'
        if not path.exists():
            return {}
        try:
            with gzip.open(path, 'rt', encoding='utf-8') as handle:
                payload = json.load(handle)
        except (OSError, ValueError, TypeError):
            logging.getLogger().warning('Could not load Statenvertaling data from %s.', path.name)
            return {}
        chapters = payload.get('chapters') if isinstance(payload, dict) else None
        return chapters if isinstance(chapters, dict) else {}

    def verses(self, book: BibleLibBibleBooks, start_chapter: int, start_verse: int, end_chapter: int, end_verse: int) -> str:
        chapters = self._chapters(getattr(book, 'name', str(book)))
        if not chapters:
            return ''

        snippets = []
        for chapter in range(int(start_chapter), int(end_chapter) + 1):
            chapter_verses = chapters.get(str(chapter)) or {}
            if not chapter_verses:
                continue

            verse_numbers = sorted(int(number) for number in chapter_verses)
            first_verse = int(start_verse) if chapter == int(start_chapter) else verse_numbers[0]
            last_verse = int(end_verse) if chapter == int(end_chapter) else verse_numbers[-1]

            for verse_nr in range(first_verse, last_verse + 1):
                text = chapter_verses.get(str(verse_nr))
                if text:
                    snippets.append((chapter, verse_nr, text))

        if not snippets:
            return ''
        if len(snippets) == 1:
            return snippets[0][2]
        return '\n'.join(f'{chapter}:{verse} {text}' for chapter, verse, text in snippets)

    def iter_verses(self):
        for book in BibleBooks:
            chapters = self._chapters(book.name)
            if not chapters:
                raise ValueError(f'Statenvertaling data is unavailable for {book.name}.')
            for chapter in sorted(chapters, key=int):
                for verse, text in sorted(chapters[chapter].items(), key=lambda item: int(item[0])):
                    if text:
                        yield book.name, int(chapter), int(verse), text

    def psalm_study_verse(self, chapter, verse):
        """Read the Dutch numbering embedded inside CrossWire's KJV-numbered slots."""
        chapter_verses = self._chapters('Psalms').get(str(chapter)) or {}
        numbered = {}
        for storage_verse, text in sorted(chapter_verses.items(), key=lambda item: int(item[0])):
            markers = list(re.finditer(r'\[(\d{3}):(\d+)\]', text))
            if not markers:
                continue
            prefix = text[:markers[0].start()].strip()
            if int(storage_verse) == 1 and prefix:
                numbered[1] = prefix
            for index, marker in enumerate(markers):
                if int(marker[1]) != int(chapter):
                    continue
                end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
                numbered[int(marker[2])] = text[marker.end():end].strip()
        if numbered:
            return numbered.get(int(verse), '')
        return self.verses(BibleLibBibleBooks.Psalms, chapter, verse, chapter, verse)


class LocalCompleteJewishBible(Bible):
    """Local Complete Jewish Bible data source backed by the bundled CJB JSON."""

    _index = None
    is_local_source = True

    def __init__(self, bible_id):
        super().__init__(bible_id=bible_id)
        self.name = str(getattr(settings, 'CJB_BIBLE_NAME', 'Complete Jewish Bible')).strip()
        self.language = 'en'
        self.copyright = str(getattr(settings, 'COMPLETE_JEWISH_BIBLE_FOOTER_TEXT', '')).strip()
        self.abbreviation = 'CJB'

    @staticmethod
    def _normalize_book_key(value):
        return ''.join(ch for ch in str(value or '').lower() if ch.isalnum())

    @classmethod
    def _load_index(cls):
        if cls._index is not None:
            return cls._index

        cls._index = {}
        source_filename = str(getattr(settings, 'CJB_BIBLE_SOURCE_FILE', 'cjb_ot.json') or '').strip() or 'cjb_ot.json'
        source_filenames = list(getattr(settings, 'CJB_BIBLE_SOURCE_FILES', []) or [])
        if not source_filenames:
            source_filenames = [source_filename]
        elif source_filename not in source_filenames:
            source_filenames.insert(0, source_filename)

        source_dir = Path(__file__).resolve().parents[3] / 'bible_lib' / 'sources'

        for filename in source_filenames:
            data_path = source_dir / str(filename or '').strip()

            if not data_path.exists():
                continue

            try:
                with data_path.open('r', encoding='utf-8') as handle:
                    payload = json.load(handle)
            except Exception:
                logging.getLogger().warning('Could not load local CJB source data from %s.', data_path.name)
                continue

            for book in payload.get('books', []):
                aliases = {
                    book.get('bible_book'),
                    book.get('bible_book_enum_name'),
                    book.get('bible_book_abbreviation'),
                    book.get('book_slug'),
                    book.get('book_title_source'),
                }
                chapter_index = {}

                for chapter in book.get('chapters', []):
                    try:
                        chapter_number = int(chapter.get('chapter_number'))
                    except Exception:
                        continue

                    verse_index = {}
                    for verse in chapter.get('verses', []):
                        try:
                            verse_number = int(verse.get('verse'))
                        except Exception:
                            continue

                        text = str(verse.get('text', '')).strip()
                        if text:
                            verse_index[verse_number] = text

                    if verse_index:
                        chapter_index[chapter_number] = verse_index

                if not chapter_index:
                    continue

                for alias in aliases:
                    normalized_alias = cls._normalize_book_key(alias)
                    if normalized_alias:
                        cls._index[normalized_alias] = chapter_index

        return cls._index

    def verses(self, book: BibleLibBibleBooks, start_chapter: int, start_verse: int, end_chapter: int, end_verse: int) -> str:
        index = self._load_index()
        book_key = self._normalize_book_key(getattr(book, 'name', str(book)))
        chapter_index = index.get(book_key, {})

        if not chapter_index:
            return ''

        snippets = []
        for chapter in range(int(start_chapter), int(end_chapter) + 1):
            chapter_verses = chapter_index.get(chapter, {})
            if not chapter_verses:
                continue

            first_verse = int(start_verse) if chapter == int(start_chapter) else min(chapter_verses.keys())
            last_verse = int(end_verse) if chapter == int(end_chapter) else max(chapter_verses.keys())

            for verse_nr in range(first_verse, last_verse + 1):
                text = chapter_verses.get(verse_nr)
                if text:
                    snippets.append((chapter, verse_nr, text))

        if not snippets:
            return ''

        if len(snippets) == 1:
            return snippets[0][2]

        return '\n'.join(f'{chapter}:{verse} {text}' for chapter, verse, text in snippets)

    def iter_verses(self):
        index = self._load_index()
        if not index:
            raise ValueError('Local Complete Jewish Bible data is unavailable.')
        for book in BibleBooks:
            chapters = index.get(self._normalize_book_key(book.name), {})
            for chapter in sorted(chapters):
                for verse, text in sorted(chapters[chapter].items()):
                    yield book.name, chapter, verse, text


class LocalOpenVertalingBible(Bible):
    """OpenVertaling text or paraphrase from the publisher's Dutch JSON export."""

    is_local_source = True
    EDITIONS = {
        'openvertaling': ('OpenVertaling', 'OV', 'open-vertaling-bijbel.json'),
        'openvertaling-parafrase': (
            'OpenVertaling Paraphrase', 'OVP', 'openvertaling-parafrase-bijbel.json',
        ),
    }
    BOOK_SLUGS = dict(zip(
        (
            'genesis exodus leviticus numeri deuteronomium jozua richteren ruth '
            '1samuel 2samuel 1koningen 2koningen 1kronieken 2kronieken ezra nehemia '
            'esther job psalmen spreuken prediker hooglied jesaja jeremia klaagliederen '
            'ezechiel daniel hosea joel amos obadja jona micha nahum habakuk zefanja '
            'haggai zacharia maleachi mattheus markus lukas johannes handelingen '
            'romeinen 1korinthiers 2korinthiers galaten efeziers filippenzen kolossenzen '
            '1tessalonicensen 2tessalonicensen 1timotheus 2timotheus titus filemon '
            'hebreeen jakobus 1petrus 2petrus 1johannes 2johannes 3johannes judas openbaring'
        ).split(),
        (book.name for book in BibleBooks),
        strict=True,
    ))

    def __init__(self, bible_id):
        super().__init__(bible_id=bible_id)
        self.name, self.abbreviation, self.filename = self.EDITIONS[bible_id]
        self.language = 'nl'
        self.copyright = 'CC0 1.0 (publiek domein) — https://openvertaling.nl'

    @staticmethod
    @lru_cache(maxsize=2)
    def _load_payload(filename):
        path = local_bible_root() / 'openvertaling' / filename
        try:
            with path.open(encoding='utf-8') as handle:
                return json.load(handle)
        except (OSError, ValueError):
            logging.getLogger(__name__).exception('Could not load OpenVertaling data from %s.', path)
            raise

    @staticmethod
    @lru_cache(maxsize=2)
    def _load_index(filename):
        path = local_bible_root() / 'openvertaling' / filename
        try:
            payload = LocalOpenVertalingBible._load_payload(filename)
            index = {}
            for book in payload['boeken']:
                name = LocalOpenVertalingBible.BOOK_SLUGS[book['slug']]
                if name in index:
                    raise ValueError(f'Duplicate OpenVertaling book: {name}')
                chapters = {}
                for chapter in book['hoofdstukken']:
                    chapter_number = int(chapter['hoofdstuk'])
                    if chapter_number < 1 or chapter_number in chapters:
                        raise ValueError(f'Invalid OpenVertaling chapter: {name} {chapter_number}')
                    verses = {}
                    for verse in chapter['verzen']:
                        number = int(verse['vers'])
                        text = verse['tekst']
                        if number < 1 or number in verses or not isinstance(text, str) or not text.strip():
                            raise ValueError(f'Invalid OpenVertaling verse: {name} {chapter_number}:{number}')
                        # Note and cross-reference markers have no destination in the plain-text view.
                        verses[number] = re.sub(r'\{[0-9A-Za-z]+\}', '', text).strip()
                    chapters[chapter_number] = verses
                index[name] = chapters
            if set(index) != set(LocalOpenVertalingBible.BOOK_SLUGS.values()):
                raise ValueError('OpenVertaling export must contain all 66 canonical books.')
            return index
        except (OSError, ValueError, KeyError, TypeError):
            logging.getLogger(__name__).exception('Could not load OpenVertaling data from %s.', path)
            raise

    def verses(self, book, start_chapter, start_verse, end_chapter, end_verse):
        chapters = self._load_index(self.filename).get(getattr(book, 'name', str(book)), {})
        snippets = []
        for chapter in range(int(start_chapter), int(end_chapter) + 1):
            verses = chapters.get(chapter, {})
            if not verses:
                continue
            first = int(start_verse) if chapter == int(start_chapter) else min(verses)
            last = int(end_verse) if chapter == int(end_chapter) else max(verses)
            for number in range(first, last + 1):
                if number in verses:
                    snippets.append((chapter, number, verses[number]))
        if len(snippets) == 1:
            return snippets[0][2]
        return '\n'.join(f'{chapter}:{verse} {text}' for chapter, verse, text in snippets)

    def iter_verses(self):
        index = self._load_index(self.filename)
        for book in BibleBooks:
            for chapter, verses in sorted(index[book.name].items()):
                for verse, text in sorted(verses.items()):
                    yield book.name, chapter, verse, text

    def chapter_metadata(self, book_name, chapter):
        self._load_index(self.filename)
        for book in self._load_payload(self.filename)['boeken']:
            if self.BOOK_SLUGS[book['slug']] == book_name:
                return next(
                    (item['verzen'] for item in book['hoofdstukken'] if item['hoofdstuk'] == int(chapter)),
                    [],
                )
        return []


class BibleTranslation:
    """" Get a specific (set of) bible translation(s). """
    _bible_factory = BibleFactory(settings.BIBLE_API_KEY)

    @staticmethod
    def _build_all_bibles():
        bibles = BibleTranslation._bible_factory.all()
        local_cjb_id = cjb_bible_id()
        if local_cjb_id and local_cjb_id not in bibles:
            bibles[local_cjb_id] = LocalCompleteJewishBible(local_cjb_id)
        statenvertaling_id = str(getattr(settings, 'STATENVERTALING_BIBLE_ID', 'svv-statenvertaling')).strip()
        if statenvertaling_id and statenvertaling_id not in bibles:
            bibles[statenvertaling_id] = LocalStatenvertalingBible(statenvertaling_id)
        for bible_id in LocalOpenVertalingBible.EDITIONS:
            if bible_id not in bibles:
                bibles[bible_id] = LocalOpenVertalingBible(bible_id)
        overrides = getattr(settings, 'BIBLE_ABBREVIATION_OVERRIDES', {})
        for bible_id, abbreviation in overrides.items():
            if bible_id in bibles:
                bibles[bible_id].abbreviation = str(abbreviation)
        return bibles

    _all_bibles = {}

    def all(self) -> list[Bible]:
        """" Get all bible translations (including languages not supported this website). """
        return list(BibleTranslation._all_bibles.values())

    @staticmethod
    def _disabled_bible_ids():
        disabled_ids = {
            str(item).strip()
            for item in getattr(settings, 'DISABLED_BIBLE_TRANSLATIONS', [])
            if str(item).strip()
        }
        disabled_ids.update(
            str(meta_data.bible_id).strip()
            for meta_data in BibleTranslationMetaData.objects.filter(is_enabled=False)
            if str(meta_data.bible_id).strip()
        )
        return {bible_id for bible_id in disabled_ids if bible_id}

    def all_enabled(self) -> list[Bible]:
        """ This will list all bibles that are not explicitly disabled,
        so if information is missing it will assume them to be enabled. """
        disabled_ids = self._disabled_bible_ids()
        enabled = [b for b in self.all() if str(getattr(b, 'id', '')).strip() not in disabled_ids]
        for bible_id in getattr(settings, 'FORCE_ENABLED_BIBLE_TRANSLATIONS', []):
            normalized_id = str(bible_id or '').strip()
            if not normalized_id or not self.contains(normalized_id):
                continue
            bible = self.get(normalized_id)
            if bible not in enabled:
                enabled.append(bible)
        return enabled

    def all_disabled(self) -> list[Bible]:
        """ This will return all bibles that are explicitly disabled. """
        disabled_ids = self._disabled_bible_ids()
        return [b for b in self.all() if str(getattr(b, 'id', '')).strip() in disabled_ids]

    def all_in_user_language(self) -> list[Bible]:
        """" Get all bibles in the user main language. """
        current_user_language = translation.get_language()
        return [b for b in self.all_enabled() if b.language == current_user_language]

    def all_in_supported_languages(self):
        """" Get all bibles in translations supported by this website. """
        languages = [code for code, name in settings.LANGUAGES]
        return [b for b in self.all_enabled() if str(getattr(b, 'language', '') or '').strip() in languages]

    def count(self):
        return len(self.all_enabled())

    def get(self, bible_id: str):
        """" Get a specific bible translation given its unique id. """
        if bible_id not in BibleTranslation._all_bibles:
            logging.getLogger().warning(f'Failed to retrieve bible with id {bible_id}.')
            return Bible("no bible found")
        else:
            return BibleTranslation._all_bibles[bible_id]

    def contains(self, bible_id: str):
        return bible_id in BibleTranslation._all_bibles


class BibleTranslationMetaData(models.Model):
    """ While the BibleTranslation itself is dynamically retrieved from the library,
    we want some extra information stored in the database, like if we want to enable it or not. """
    bible_id = models.CharField(max_length=32, unique=True, null=False, default='')
    is_enabled = models.BooleanField(default=True)

    class Meta:
        permissions = [
            ('view_restricted_cjb_translation', 'Can view the restricted Complete Jewish Bible translation'),
        ]


BibleTranslation._all_bibles = BibleTranslation._build_all_bibles()
