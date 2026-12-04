"""Budgeted acquisition using provider references, independent of study mappings."""
import json
import logging
import re
import time
from collections import defaultdict

import requests
from bible_lib.simple_cache import SimpleCache

from walkasjesus_app.lib.bible_display_limits import max_verses_for_bible_id
from walkasjesus_app.lib.bible_numbering_checks import (
    _BOOK_CODES, _MARKER, _expiry_status, _parse_range, _risk_cases, scan_numbering_cache,
)


class RequestBudgetReached(Exception):
    pass


class NumberingSourceError(Exception):
    def __init__(self, message, stop_acquisition=False):
        super().__init__(message)
        self.stop_acquisition = stop_acquisition


class NumberingSourceFetcher:
    def __init__(self, cache_path, api_key, max_requests=100, sleep_seconds=0.5, ttl_seconds=25 * 86400,
                 evidence_by_bible=None):
        self.cache = SimpleCache(cache_path, ttl_seconds=ttl_seconds)
        self.api_key = api_key
        self.max_requests = max_requests
        self.sleep_seconds = sleep_seconds
        self.requests_made = 0
        self.session = requests.Session()
        self.evidence_by_bible = evidence_by_bible if evidence_by_bible is not None else {}

    def close(self):
        self.session.close()

    def get_data(self, relative_url, expected_type):
        url = 'https://api.scripture.api.bible/v1/' + relative_url
        parts = relative_url.split('/', 2)
        bible_id = parts[1] if len(parts) == 3 and parts[0] == 'bibles' else ''
        catalogue_key = parts[2] if bible_id and expected_type is list else None
        evidence = self.evidence_by_bible.setdefault(bible_id, {})
        catalogues = evidence.setdefault('catalogues', {})
        if catalogue_key in catalogues:
            data = [{'id': item} for item in catalogues[catalogue_key]]
            self._catalogue_ids(catalogue_key, data)
            return data
        cached = self.cache._cache.get(url)
        if (_expiry_status(cached, time.time(), self.cache.ttl_seconds) == 'fresh' and
                cached['expires_at'] - self.cache.ttl_seconds >= evidence.get('ignore_cache_before', 0)):
            try:
                data = json.loads(cached['value'])['data']
                if isinstance(data, expected_type):
                    if catalogue_key:
                        catalogues[catalogue_key] = sorted(self._catalogue_ids(catalogue_key, data))
                    elif '/passages/' in relative_url:
                        self._validate_passage(relative_url, data)
                    return data
            except (KeyError, TypeError, ValueError, NumberingSourceError) as error:
                logging.getLogger(__name__).warning('Replacing invalid cached source response for %s: %s', relative_url, error)
            else:
                logging.getLogger(__name__).warning('Replacing cached source response of wrong type for %s.', relative_url)
        if self.requests_made >= self.max_requests:
            raise RequestBudgetReached()
        if not self.api_key:
            raise NumberingSourceError('BIBLE_API_KEY is required to fetch missing source data.')
        if self.requests_made and self.sleep_seconds:
            time.sleep(self.sleep_seconds)
        self.requests_made += 1
        try:
            response = self.session.get(
                url, headers={'api-key': self.api_key}, timeout=20, allow_redirects=False)
        except requests.RequestException as error:
            raise NumberingSourceError(f'API.Bible transport failure ({type(error).__name__}).') from error
        if response.status_code != 200:
            raise NumberingSourceError(
                f'API.Bible HTTP {response.status_code} for {relative_url}.',
                stop_acquisition=response.status_code in {401, 403, 429})
        try:
            payload = response.json()
            data = payload['data']
        except (KeyError, TypeError, ValueError) as error:
            raise NumberingSourceError(f'Invalid API.Bible response for {relative_url}.') from error
        if not isinstance(data, expected_type):
            raise NumberingSourceError(f'Unexpected API.Bible data type for {relative_url}.')
        if catalogue_key:
            catalogues[catalogue_key] = sorted(self._catalogue_ids(catalogue_key, data))
        elif '/passages/' in relative_url:
            self._validate_passage(relative_url, data)
        # Reload before storing, so other completed cache writes are not replaced
        # by the snapshot loaded at the start of a potentially long run.
        self.cache.load_state()
        self.cache.set_value(url, response.text)
        return data

    def acquire(self, bible_ids, books, all_chapters=False):
        initial = scan_numbering_cache(
            self.cache.cache_path, set(bible_ids), max_ttl_seconds=self.cache.ttl_seconds,
            include_source_references=True, books=books, evidence_by_bible=self.evidence_by_bible)
        available = {
            result['bible_id']: {tuple(ref) for ref in result['source_references']}
            for result in initial['bibles']
        }
        result = {'requests': 0, 'budget_exhausted': False, 'errors': [], 'skipped': []}
        risks = {book: cases for book in books if (cases := _risk_cases(book))}
        if not risks and not all_chapters:
            return result
        try:
            for bible_id in bible_ids:
                if max_verses_for_bible_id(bible_id) is not None:
                    result['skipped'].append(
                        f'{bible_id}: licence-limited translations are not automatically prefetched.')
                    continue
                try:
                    catalogue = self.get_data(f'bibles/{bible_id}/books', list)
                    book_ids = self._ids(catalogue)
                    for book in books:
                        cases = risks.get(book, [])
                        if not cases and not all_chapters:
                            continue
                        code = _BOOK_CODES[book]
                        if code not in book_ids:
                            continue
                        required = defaultdict(set)
                        for _label, candidates in cases:
                            for _code, chapter, verse in candidates:
                                if verse:
                                    required[chapter].add(verse)
                        try:
                            chapters = self.get_data(f'bibles/{bible_id}/books/{code}/chapters', list)
                        except NumberingSourceError as error:
                            if error.stop_acquisition:
                                raise
                            result['errors'].append(f'{bible_id}: {error}')
                            continue
                        chapter_ids = self._ids(chapters)
                        chapters_to_check = set(required)
                        if all_chapters:
                            for chapter_id in chapter_ids:
                                prefix = f'{code}.'
                                if chapter_id == prefix + 'intro':
                                    continue
                                if not chapter_id.startswith(prefix) or not chapter_id[len(prefix):].isdigit():
                                    raise NumberingSourceError(f'Invalid provider chapter ID: {chapter_id}.')
                                chapters_to_check.add(int(chapter_id[len(prefix):]))
                        for chapter in sorted(chapters_to_check):
                            candidate_verses = required[chapter]
                            chapter_id = f'{code}.{chapter}'
                            if chapter_id not in chapter_ids:
                                continue
                            try:
                                self._acquire_chapter(bible_id, code, chapter, candidate_verses, available)
                            except NumberingSourceError as error:
                                if error.stop_acquisition:
                                    raise
                                result['errors'].append(f'{bible_id}: {error}')
                except NumberingSourceError as error:
                    result['errors'].append(f'{bible_id}: {error}')
                    if error.stop_acquisition:
                        break
        except RequestBudgetReached:
            result['budget_exhausted'] = True
        result['requests'] = self.requests_made
        return result

    def _acquire_chapter(self, bible_id, code, chapter, candidate_verses, available):
        verses = self.get_data(f'bibles/{bible_id}/chapters/{code}.{chapter}/verses', list)
        source_verses = set()
        for verse_id in self._ids(verses):
            first, last = _parse_range(verse_id)
            source_verses.update(range(first[2], last[2] + 1))
        missing = sorted(
            verse for verse in candidate_verses & source_verses
            if (code, chapter, verse) not in available.get(bible_id, set()))
        for start, end in self._ranges(missing):
            reference = f'{code}.{chapter}.{start}-{code}.{chapter}.{end}'
            self.get_data(f'bibles/{bible_id}/passages/{reference}?content-type=text', dict)

    @staticmethod
    def _validate_passage(relative_url, data):
        content = data.get('content')
        if not isinstance(content, str) or not _MARKER.search(content):
            raise NumberingSourceError(f'No text verse markers for {relative_url}.')

    def _catalogue_ids(self, key, data):
        ids = self._ids(data)
        chapter_list = re.fullmatch(r'books/([A-Z0-9]+)/chapters', key)
        verse_list = re.fullmatch(r'chapters/([A-Z0-9]+)\.(\d+)/verses', key)
        for item in ids:
            if key == 'books':
                valid = re.fullmatch(r'[A-Z0-9]+', item) is not None
            elif chapter_list:
                match = re.fullmatch(re.escape(chapter_list[1]) + r'\.(\d+|intro)', item)
                valid = bool(match and (match[1] == 'intro' or 1 <= int(match[1]) <= 200))
            elif verse_list:
                try:
                    first, last = _parse_range(item)
                    valid = first[:2] == (verse_list[1], int(verse_list[2])) and last[:2] == first[:2]
                except ValueError:
                    valid = False
            else:
                valid = False
            if not valid:
                raise NumberingSourceError(f'Invalid provider catalogue ID {item!r} for {key}.')
        return ids

    @staticmethod
    def _ids(data):
        if not data or any(not isinstance(item, dict) or not isinstance(item.get('id'), str) for item in data):
            raise NumberingSourceError('Empty or invalid provider catalogue.')
        return {item['id'] for item in data}

    @staticmethod
    def _ranges(verses):
        if not verses:
            return
        start = previous = verses[0]
        for verse in verses[1:]:
            if verse != previous + 1 or verse - start >= 200:
                yield start, previous
                start = verse
            previous = verse
        yield start, previous
