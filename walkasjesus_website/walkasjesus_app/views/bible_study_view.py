import logging
import hashlib
import gzip
import json
import os
import re
import requests
import threading
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode
from collections import Counter

from bible_lib import BibleBooks as BibleLibBibleBooks
from bible_lib.bible_api.api_bible import ApiBible
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import render
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.views import View

from walkasjesus_app.lib.bible_api_rate_limit import BibleApiRateLimitExceeded, consume_bible_api_quota
from walkasjesus_app.lib.sefaria import (
    jewish_category_sources, jewish_related_topics, jewish_search_topic, jewish_source_search, jewish_topic_excerpt,
    jewish_topic_sources, jewish_word_explanation,
)
from walkasjesus_app.lib.bible_display_limits import (
    chapter_verse_cap,
    effective_max_verses,
    max_verses_for_bible_id,
)
from walkasjesus_app.lib.access_policy import (
    filter_visible_bibles_for_request,
    is_bible_id_visible_for_request,
    sort_bibles_for_language,
)
from walkasjesus_app.lib.strongs_service import (
    _stepbible_book_code,
    _WORD_SPLIT_RE,
    _search_stepbible_book_rows,
    english_alignment_payload,
    ground_text_occurrences,
    localized_original_text_payload,
    original_text_preview_payload,
    _hebrew_verse_index,
    english_hebrew_references,
    hebrew_english_references,
    hebrew_reference_metadata,
    search_result_word_study,
    search_strongs_dictionary,
    strongs_occurrence_references,
    strongs_word_detail,
    strongs_occurrence_word_detail,
    translation_strongs_marker_tokens,
    psalm_verse_mapping,
)
from walkasjesus_app.models import BibleTranslation, UserPreferences, BibleTranslationUsageDaily
from walkasjesus_app.models.bible_books import BibleBooks
from walkasjesus_app.models.bibles import LocalCompleteJewishBible, LocalOpenVertalingBible, LocalStatenvertalingBible
from walkasjesus_app.views.user_preferences import _translate_google_batch

logger = logging.getLogger(__name__)


def _sefaria_search_query(query, language):
    if language != 'nl' or re.search(r'[\u0590-\u05ff]', query):
        return query
    key = 'bible_study:sefaria:query:nl-en:v1:' + hashlib.sha256(query.encode()).hexdigest()
    cached = cache.get(key)
    if isinstance(cached, str) and cached:
        return cached
    try:
        translated = _translate_google_batch([query], 'en', batch_only=True, source_language='nl')
    except (ValueError, TypeError) as exc:
        raise requests.RequestException('Sefaria query translation failed') from exc
    if (not isinstance(translated, list) or len(translated) != 1
            or not isinstance(translated[0], str) or not 2 <= len(translated[0].strip()) <= 120):
        raise requests.RequestException('Invalid Sefaria query translation')
    search_query = translated[0].strip()
    cache.set(key, search_query, 60 * 60 * 24)
    return search_query


class BibleStudySefariaView(View):
    def get(self, request):
        try:
            lemma = request.GET.get('lemma', '')
            strong = request.GET.get('strong', '')
            stage = request.GET.get('stage', 'word')
            if stage in ('search', 'search-related'):
                query = request.GET.get('q', '').strip()
                offset = int(request.GET.get('offset', '0'))
                language = request.GET.get('query_language', getattr(request, 'LANGUAGE_CODE', 'en')[:2])
                if not 2 <= len(query) <= 120 or not 0 <= offset <= 200 or language not in ('nl', 'en', 'he'):
                    raise ValueError('Invalid Sefaria search')
                search_query = _sefaria_search_query(query, language)
                if stage == 'search-related':
                    result = {'related_topics': jewish_related_topics(search_query)}
                else:
                    result = {**jewish_source_search(search_query, offset), 'query': query,
                              'search_query': search_query, 'query_translated': search_query != query}
            elif stage == 'word':
                result = jewish_word_explanation(lemma, strong)
                result = {**result, 'topics': [
                    {key: value for key, value in topic.items() if key != 'sources'}
                    for topic in result['topics']
                ]}
            elif stage in ('search-topic', 'search-category', 'search-source'):
                result = jewish_search_topic(request.GET.get('topic', ''), stage[7:],
                                             request.GET.get('category', ''), request.GET.get('ref', ''))
            elif stage == 'topic':
                groups = jewish_topic_sources(lemma, strong, request.GET.get('topic', ''))
                result = {'categories': [{'name': name, 'count': len(items)}
                                          for name, items in groups.items() if items]}
            elif stage == 'category':
                result = jewish_category_sources(lemma, strong, request.GET.get('topic', ''),
                                                  request.GET.get('category', ''))
            elif stage == 'source':
                result = jewish_topic_excerpt(lemma, strong, request.GET.get('topic', ''),
                                               request.GET.get('category', ''), request.GET.get('ref', ''))
            else:
                raise ValueError('Invalid Sefaria stage')
        except ValueError:
            return JsonResponse({'error': _('Invalid search query.') if stage.startswith('search')
                                 else _('Invalid original-word selection.')}, status=400)
        except (requests.RequestException, TypeError, AttributeError):
            logger.exception('Sefaria source lookup failed')
            return JsonResponse({'error': _('Could not load text at the moment.')}, status=503)
        return JsonResponse(result)


def _study_numbering_profile(bible):
    name = str(getattr(bible, 'name', '') or '').lower()
    abbreviation = str(getattr(bible, 'abbreviation', '') or '').upper()
    if isinstance(bible, LocalStatenvertalingBible):
        return 'sv'
    if isinstance(bible, LocalCompleteJewishBible):
        return 'cjb'
    if isinstance(bible, LocalOpenVertalingBible):
        return 'openvertaling'
    if 'naardense' in name:
        return 'naardense'
    if abbreviation == 'HSV' or 'herziene statenvertaling' in name:
        return 'hsv'
    if abbreviation in _TAGGED_KJV_ABBREVIATIONS or 'king james' in name:
        return 'kjv'
    return 'unknown'


def _public_study_warning(warning, sources):
    if warning in {
        _('Verse numbering for this translation has not been verified.'),
        _('Verse numbering for this translation is not verified for this passage.'),
    }:
        return '' if sources else _('This passage cannot be shown reliably in this translation. Choose another translation.')
    return warning


def _study_verse_references(bible, book, chapter, verse, reference_system):
    """Return storage references, displayed references, and any mapping warning."""
    current = (int(chapter), int(verse))
    if reference_system != 'hebrew' or book not in _OT_BOOKS:
        return (current,), (current,), ''
    english = hebrew_english_references(book, *current)
    if not english:
        return (), (), _('No Hebrew verse mapping is available for this passage.')
    numbered = tuple(ref for ref in english if ref[1])
    profile = _study_numbering_profile(bible)
    if profile == 'cjb' and book == 'Hosea':
        return (current,), (current,), ''

    if profile == 'naardense' and book in {'Psalms', 'Hosea', 'Joel'}:
        return (current,), (current,), ''
    is_sv = profile == 'sv'
    is_hsv = profile in {'hsv', 'openvertaling'}
    if book == 'Psalms' and (is_sv or is_hsv):
        return (current,), (current,), ''

    is_kjv = profile == 'kjv'
    if not (is_sv or is_hsv or is_kjv):
        if numbered == (current,) and english_hebrew_references(book, *current) == (current,):
            return (current,), (current,), _('Verse numbering for this translation has not been verified.')
        return (), (), _('Verse numbering for this translation is not verified for this passage.')
    if not numbered:
        return (), (), ''

    partial = len(numbered) > 1 or any(
        english_hebrew_references(book, *ref) != (current,) for ref in numbered
    )
    warning = _('Verse boundaries differ; the translation may include text from an adjacent Hebrew verse.') if partial else ''
    if is_sv or is_hsv:
        displayed = []
        for source_chapter, source_verse in numbered:
            text = LocalStatenvertalingBible._chapters(book).get(str(source_chapter), {}).get(str(source_verse), '')
            if not text:
                return (), (), _('Verse numbering for this translation is not verified for this passage.')
            markers = list(re.finditer(r'\[(\d{2,3}):(\d+)\]', text))
            if len(markers) > 1 or (markers and text[:markers[0].start()].strip()):
                return (), (), _('Verse numbering for this translation is not verified for this passage.')
            displayed.append((int(markers[0][1]), int(markers[0][2])) if markers else (source_chapter, source_verse))
        displayed = tuple(dict.fromkeys(displayed))
        return (numbered if is_sv else displayed), displayed, warning
    return numbered, numbered, warning


def _study_verse_text(bible, book, chapter, verse, reference_system):
    if book == 'Psalms' and reference_system == 'hebrew' and isinstance(bible, LocalStatenvertalingBible):
        return bible.psalm_study_verse(chapter, verse)
    sources, _, _ = _study_verse_references(bible, book, chapter, verse, reference_system)
    texts = []
    for source_chapter, source_verse in sources:
        options = {'include_titles': False} if isinstance(bible, ApiBible) else {}
        text = bible.verses(BibleLibBibleBooks[book], source_chapter, source_verse, source_chapter, source_verse, **options)
        if isinstance(bible, ApiBible) and text in {'Not found', 'Could not read text'}:
            raise RuntimeError(f'Bible API failed to retrieve verse text: {text}')
        if isinstance(bible, LocalStatenvertalingBible):
            text = re.sub(r'\[\d{2,3}:\d+\]\s*', '', text)
        if text:
            texts.append(text)
    return '\n'.join(texts)


def _study_verse_cache_key(reference_system, bible_id, book_name, chapter, verse):
    version = 'v5' if bible_id in LocalOpenVertalingBible.EDITIONS else 'v4'
    return f'bible_study:{version}:{reference_system}:{bible_id}:{book_name}:{chapter}:{verse}'


# Below this number of uncached verses a chapter-level fetch is not worthwhile;
# the regular per-verse retrieval is used instead.
_CHAPTER_FETCH_MIN_MISSING_VERSES = 6


def _fetch_licensed_passage(bible, book_name, chapter, verse_numbers, reference_system, request, endpoint):
    """Fetch only the licensed range, retaining merged verse labels such as BGT 1–4."""
    if not isinstance(bible, ApiBible) or max_verses_for_bible_id(bible.id) is None:
        return {}, {}, {}
    verse_numbers = list(verse_numbers)
    if any(
        _study_verse_references(bible, book_name, chapter, v, reference_system)[0] != ((chapter, v),)
        for v in verse_numbers
    ):
        return {}, {}, {}
    start, end = verse_numbers[0], verse_numbers[-1]
    key = f'bible_study:licensed_passage:v2:{reference_system}:{bible.id}:{book_name}:{chapter}:{start}:{end}'
    disable_cache = getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False)
    cached = None if disable_cache else cache.get(key)
    source = 'cache' if cached is not None else 'api'
    if cached is None:
        consume_bible_api_quota(request, bible, endpoint)
        groups = bible.passage_verses(BibleLibBibleBooks[book_name], chapter, start, end)
        texts, references = {}, {}
        for group in groups:
            if group.chapter != chapter:
                continue
            label = f'{chapter}:{group.verse}'
            if group.end_verse != group.verse:
                label += f'-{group.end_verse}'
            for v in range(max(start, group.verse), min(end, group.end_verse) + 1):
                texts[v] = group.text
                references[str(v)] = label
        cached = (texts, references)
        if texts and not disable_cache:
            cache.set(key, cached, VERSE_CACHE_TIMEOUT)
    texts, references = cached
    return texts, references, {str(v): source for v in texts}


def _study_translation_fallbacks(bible, book, chapter, verse_numbers, request, endpoint):
    """Fetch same-numbered source verses separately, without treating them as Hebrew matches."""
    if not isinstance(bible, ApiBible) or not verse_numbers:
        return {}, ''
    groups = []
    for verse in verse_numbers:
        if not groups or verse != groups[-1][-1] + 1:
            groups.append([])
        groups[-1].append(verse)
    fallbacks = {}
    sources = {}
    error = ''
    for group in groups:
        try:
            if max_verses_for_bible_id(bible.id) is not None:
                texts, references, fetched_sources = _fetch_licensed_passage(
                    bible, book, chapter, group, 'translation', request, endpoint)
                sources.update(fetched_sources)
                for verse in group:
                    if texts.get(verse):
                        fallbacks[str(verse)] = {
                            'text': texts[verse],
                            'reference': references.get(str(verse), f'{chapter}:{verse}'),
                        }
            else:
                for verse in group:
                    key = _study_verse_cache_key('translation', bible.id, book, chapter, verse)
                    text = None if getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False) else cache.get(key)
                    source = 'cache' if text is not None else 'api'
                    if text is None:
                        consume_bible_api_quota(request, bible, endpoint)
                        text = _study_verse_text(bible, book, chapter, verse, 'translation')
                        if text:
                            cache.set(key, text, VERSE_CACHE_TIMEOUT)
                    if text:
                        fallbacks[str(verse)] = {'text': text, 'reference': f'{chapter}:{verse}'}
                        sources[str(verse)] = source
            if any(str(verse) not in fallbacks for verse in group):
                error = _('Text in the translation numbering could not be loaded.')
                logger.warning('Missing fallback text for bible=%s book=%s chapter=%s verses=%s',
                               bible.id, book, chapter, group)
        except BibleApiRateLimitExceeded as exc:
            error = exc.message
            break
        except Exception:
            logger.exception('Failed to load fallback text for bible=%s book=%s chapter=%s verses=%s',
                             bible.id, book, chapter, group)
            error = _('Text in the translation numbering could not be loaded.')
    _record_bible_usage_for_sources(request=request, bible=bible, verse_sources=sources, endpoint=endpoint)
    return fallbacks, error


def _study_chapter_source_plan(bible, book_name, chapter, verse_numbers, reference_system):
    """Map display verses to source references, grouped with per-source-chapter maxima."""
    plan = {}
    last_verse_by_chapter = {}
    for v in verse_numbers:
        sources, _, _ = _study_verse_references(bible, book_name, chapter, v, reference_system)
        if not sources:
            continue
        plan[int(v)] = sources
        for source_chapter, source_verse in sources:
            last_verse_by_chapter[source_chapter] = max(last_verse_by_chapter.get(source_chapter, 0), source_verse)
    return plan, last_verse_by_chapter


def _study_section_headings(bible, book_name, chapter, verse_numbers, reference_system, request, endpoint):
    if isinstance(bible, LocalOpenVertalingBible):
        plan, _source_chapters = _study_chapter_source_plan(bible, book_name, chapter, verse_numbers, reference_system)
        headings = []
        for position, sources in plan.items():
            for source_chapter, source_verse in sources:
                metadata = bible.chapter_metadata(book_name, source_chapter)
                preceding = [item for item in metadata if item['vers'] <= source_verse and item.get('kopjes')]
                if preceding:
                    item = preceding[-1]
                    for index, title in enumerate(item['kopjes']):
                        key = f'{source_chapter}:{item["vers"]}:{index}'
                        if not any(heading['id'] == key for heading in headings):
                            headings.append({'id': key, 'title': title, 'verse': position})
        return headings, ''
    if not isinstance(bible, ApiBible):
        return [], ''
    plan, _source_chapters = _study_chapter_source_plan(bible, book_name, chapter, verse_numbers, reference_system)
    if not plan:
        return [], ''
    code = bible.query_builder._get_book_id(bible.id, BibleLibBibleBooks[book_name])
    disable_cache = getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False)
    headings = []
    seen = set()
    try:
        key = f'bible_study:sections:v2:{bible.id}:{code}'
        sections = None if disable_cache else cache.get(key)
        if sections is None:
            consume_bible_api_quota(request, bible, endpoint)
            # Chapter lists omit sections beginning in the preceding chapter.
            url = bible.query_builder.build_url(f'bibles/{bible.id}/books/{code}/sections')
            response = requests.get(
                url, headers={'api-key': settings.BIBLE_API_KEY}, timeout=15, allow_redirects=False)
            if response.status_code == 404:
                logger.info('No section metadata for bible=%s book=%s', bible.id, code)
                sections = []
            else:
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError(f'Unexpected section response status: {response.status_code}')
                payload = response.json()
                sections = payload.get('data') if isinstance(payload, dict) else None
                if not isinstance(sections, list):
                    raise ValueError('Expected a list of section metadata.')
                normalized = []
                for section in sections:
                    if not isinstance(section, dict) or any(
                        not isinstance(section.get(field), str)
                        for field in ('id', 'title', 'firstVerseId', 'lastVerseId')
                    ) or not section['id']:
                        raise ValueError('Invalid section metadata.')
                    references = []
                    for field in ('firstVerseId', 'lastVerseId'):
                        match = re.fullmatch(r'([A-Z0-9]+)\.(\d+)\.(\d+)', section[field])
                        if match is None or match[1] != code or int(match[2]) < 1:
                            raise ValueError('Invalid section verse reference.')
                        references.append((int(match[2]), int(match[3])))
                    if references[0] > references[1]:
                        raise ValueError('Reversed section verse range.')
                    normalized.append({
                        'id': section['id'], 'title': section['title'].strip(),
                        'first': references[0], 'last': references[1],
                    })
                sections = normalized
            if not disable_cache:
                cache.set(key, sections, VERSE_CACHE_TIMEOUT)
        for section in sections:
            if section['id'] in seen or not section['title']:
                continue
            positions = [
                verse for verse, sources in plan.items()
                if any(tuple(section['first']) <= source <= tuple(section['last']) for source in sources)
            ]
            if positions:
                seen.add(section['id'])
                headings.append({'id': section['id'], 'title': section['title'], 'verse': min(positions)})
    except BibleApiRateLimitExceeded as error:
        return headings, error.message
    except (requests.RequestException, ValueError):
        logger.exception('Failed to load section metadata for bible=%s book=%s chapter=%s', bible.id, book_name, chapter)
        return headings, _('Section headings could not be loaded. The verse text is still available.')
    return sorted(headings, key=lambda heading: heading['verse']), ''


def _api_cross_reference_notes(bible, content):
    if not isinstance(content, list):
        raise ValueError('Expected structured API.Bible note content.')
    books = {BibleLibBibleBooks.abbreviation(BibleLibBibleBooks[book.name]): book.name
             for book in BibleBooks}
    books.update({bible.query_builder._get_book_id(bible.id, BibleLibBibleBooks[book.name]): book.name
                  for book in BibleBooks})
    verse_id = re.compile(r'([A-Z0-9]{3})[. ](\d+)[.:](\d+)(?:-\d+)?')
    reference_id = re.compile(r'([A-Z0-9]{3})\.(\d+)\.(\d+)(?:-([A-Z0-9]{3})\.(\d+)\.(\d+))?')

    def walk(items, recursive=True):
        for item in items:
            if (not isinstance(item, dict) or not isinstance(item.get('items', []), list)
                    or not isinstance(item.get('attrs', {}), dict)):
                raise ValueError('Invalid API.Bible content node.')
            yield item
            if recursive:
                yield from walk(item.get('items', []))

    def walk_with_origins(items, origin=None, reference_text=False):
        prefix = ''
        for node in walk(items, recursive=False):
            attrs = node.get('attrs') or {}
            source = attrs.get('verseId') or attrs.get('vid')
            if node.get('name') == 'verse':
                source = attrs.get('sid') or source
            node_origin = origin
            if source:
                node_origin = verse_id.fullmatch(source)
                if node_origin is None:
                    raise ValueError('Invalid cross-reference origin.')
            yield node, node_origin, prefix if reference_text and node.get('name') == 'ref' else ''
            latest_origin = yield from walk_with_origins(
                node.get('items', []), node_origin,
                node.get('name') == 'char' and attrs.get('style') in {'xt', 'rq'})
            if reference_text:
                if node.get('name') == 'ref':
                    prefix = ''
                elif node.get('type') == 'text':
                    prefix = (prefix + node.get('text', '')).split(';')[-1]
            if node.get('name') != 'note':
                origin = latest_origin
        return origin

    def hebrew_target(book, chapter, verse):
        candidates = {(chapter, verse), *english_hebrew_references(book, chapter, verse)}
        matches = [target for target in candidates
                   if _study_verse_references(bible, book, *target, 'hebrew')[0] == ((chapter, verse),)]
        return matches[0] if len(matches) == 1 else None

    notes = {}
    for node, origin, prefix in walk_with_origins(content):
        attrs = node.get('attrs') or {}
        unstructured_style = (
            node.get('name') == 'note' and attrs.get('style') in {'x', 'ex'}
            or node.get('name') == 'char' and attrs.get('style') == 'rq'
        )
        if unstructured_style and not any(item.get('name') == 'ref' for item in walk(node.get('items', []))):
            if origin is None:
                raise ValueError('Missing cross-reference origin.')
            containers = walk(node.get('items', [])) if node.get('name') == 'note' else [node]
            for item in containers:
                if (item.get('attrs') or {}).get('style') in {'xt', 'rq'}:
                    label = ''.join(child.get('text', '') for child in walk(item.get('items', []))).strip()
                    entry = {'label': label, 'reference': None, 'reference_system': 'hebrew'}
                    entries = notes.setdefault((origin[1], int(origin[2]), int(origin[3])), [])
                    if label and entry not in entries:
                        entries.append(entry)
        if node.get('name') != 'ref':
            continue
        if origin is None:
            raise ValueError('Missing cross-reference origin.')
        entries = notes.setdefault((origin[1], int(origin[2]), int(origin[3])), [])
        label = ''.join(item.get('text', '') for item in walk(node.get('items', []))).strip()
        match = reference_id.fullmatch(attrs.get('id', ''))
        target = None
        if not match and prefix:
            label = (prefix + label).strip()
            single_chapter = re.fullmatch(r'([23])\s+Joh\.?\s+vs\.?\s+(\d+)', label, re.IGNORECASE)
            short_id = re.fullmatch(r'[A-Z0-9]{3}\.(\d+)', attrs.get('id', ''))
            if single_chapter and short_id and single_chapter[2] == short_id[1]:
                book = 'JohnSecondBook' if single_chapter[1] == '2' else 'JohnThirdBook'
                verse = int(single_chapter[2])
                if 1 <= verse <= (13 if single_chapter[1] == '2' else 15):
                    target = f'{_stepbible_book_code(book)}.1:{verse}'
                    label = f'{BibleBooks[book].value} 1:{verse}'
        if match and match[1] in books:
            book = books[match[1]]
            first = (int(match[2]), int(match[3]))
            last = (int(match[5]), int(match[6])) if match[4] else first
            if all(first) and all(last) and first <= last and match[4] in {None, match[1]}:
                label = f'{BibleBooks[book].value} {first[0]}:{first[1]}'
                if last != first:
                    label += f'-{last[1]}' if last[0] == first[0] else f'-{last[0]}:{last[1]}'
                start, end = hebrew_target(book, *first), hebrew_target(book, *last)
                if start and end and start[0] == end[0]:
                    target = f'{_stepbible_book_code(book)}.{start[0]}:{start[1]}'
                    if end != start:
                        target += f'-{end[1]}'
        entry = {'label': label, 'reference': target, 'reference_system': 'hebrew'}
        if label and entry not in entries:
            entries.append(entry)
    return notes


def _study_api_cross_references(bible, book, plan, request, endpoint):
    code = bible.query_builder._get_book_id(bible.id, BibleLibBibleBooks[book])
    chapters = {}
    for sources in plan.values():
        for chapter, verse in sources:
            chapters.setdefault(chapter, set()).add(verse)
    notes = {}
    disable_cache = getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False)
    for chapter, verses in chapters.items():
        first, last = min(verses), max(verses)
        if last - first + 1 > (max_verses_for_bible_id(bible.id) or chapter_verse_cap()):
            raise ValueError('Cross-reference passage exceeds the translation verse limit.')
        url = bible.query_builder.build_url(
            f'bibles/{bible.id}/passages/{code}.{chapter}.{first}-{code}.{chapter}.{last}?'
            'content-type=json&include-notes=true&include-titles=true')
        key = ('bible_study:cross_references:v3:' + str(translation.get_language()) + ':' +
               hashlib.sha256(url.encode()).hexdigest())
        entries = None if disable_cache else cache.get(key)
        if entries is None:
            raw = None if disable_cache else bible.client.cache.get_value(url)
            fetched = raw is None
            if fetched:
                if os.environ.get('BIBLE_API_OFFLINE') == '1':
                    raise RuntimeError('Cross-reference metadata is not cached in offline mode.')
                if request is not None:
                    consume_bible_api_quota(request, bible, endpoint)
                response = requests.get(url, headers={'api-key': settings.BIBLE_API_KEY},
                                        timeout=15, allow_redirects=False)
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError(f'Unexpected cross-reference response status: {response.status_code}')
                raw = response.text
            entries = _api_cross_reference_notes(bible, json.loads(raw)['data']['content'])
            if not disable_cache:
                if fetched:
                    bible.client.cache.set_value(url, raw)
                expiry = bible.client.cache.expires_at(url)
                timeout = min(VERSE_CACHE_TIMEOUT, max(1, int(expiry - time.time()))) if expiry else VERSE_CACHE_TIMEOUT
                cache.set(key, entries, timeout)
        notes.update(entries)
    result = {}
    for position, sources in plan.items():
        entries = []
        for chapter, verse in sources:
            for entry in notes.get((code, chapter, verse), []):
                if entry not in entries:
                    entries.append(entry)
        if entries:
            result[str(position)] = entries
    return result


def _study_local_cross_references(bible, book, plan, reference_system):
    is_sv = isinstance(bible, LocalStatenvertalingBible)
    source_bible = BibleTranslation().get('openvertaling') if is_sv else bible
    result = {}
    for position, sources in plan.items():
        if is_sv and not (book == 'Psalms' and reference_system == 'hebrew'):
            labels = []
            for source_chapter, source_verse in sources:
                text = bible._chapters(book).get(str(source_chapter), {}).get(str(source_verse), '')
                markers = list(re.finditer(r'\[(\d{2,3}):(\d+)\]', text))
                if book == 'Psalms' and source_verse == 1 and markers and text[:markers[0].start()].strip():
                    labels.append((source_chapter, 1))
                labels.extend((int(marker[1]), int(marker[2])) for marker in markers)
                if not markers:
                    labels.append((source_chapter, source_verse))
            sources = tuple(dict.fromkeys(labels))
        references = []
        for source_chapter, source_verse in sources:
            item = next((item for item in source_bible.chapter_metadata(book, source_chapter)
                         if item['vers'] == source_verse), {})
            for reference in item.get('verwijzingen', []):
                target_book = source_bible.BOOK_SLUGS.get(reference['boek'])
                target = None
                if target_book and 'vers' in reference:
                    chapter = int(reference['hoofdstuk'])
                    first = int(reference['vers'])
                    last = int(reference.get('tot', first))
                    if chapter < 1 or first < 1 or last < first:
                        raise ValueError('Invalid OpenVertaling cross-reference range.')
                    mappings = _study_reference_metadata()['dutch_to_hebrew'].get(target_book, {})
                    start = mappings.get(f'{chapter}:{first}', [(chapter, first)])
                    end = mappings.get(f'{chapter}:{last}', [(chapter, last)])
                    if start and end and len(start) == len(end) == 1 and start[0][0] == end[0][0]:
                        target = f'{_stepbible_book_code(target_book)}.{start[0][0]}:{start[0][1]}'
                        if end[0] != start[0]:
                            target += f'-{end[0][1]}'
                entry = {'label': reference['tekst'], 'reference': target, 'reference_system': 'hebrew'}
                if entry not in references:
                    references.append(entry)
        if references:
            result[str(position)] = references
    return result


def _study_cross_references(bible, book, chapter, verse_numbers, reference_system, request=None, endpoint=None):
    plan, _source_chapters = _study_chapter_source_plan(bible, book, chapter, verse_numbers, reference_system)
    if isinstance(bible, ApiBible):
        try:
            return _study_api_cross_references(bible, book, plan, request, endpoint), ''
        except BibleApiRateLimitExceeded as error:
            return {}, error.message
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            logger.exception('Failed to load cross-references for bible=%s book=%s chapter=%s',
                             bible.id, book, chapter)
            return {}, _('Bible references could not be loaded. The verse text is still available.')
    if not isinstance(bible, (LocalOpenVertalingBible, LocalStatenvertalingBible)):
        return {}, ''
    try:
        return _study_local_cross_references(bible, book, plan, reference_system), ''
    except (OSError, ValueError, KeyError, TypeError):
        logger.exception('Failed to load local cross-references for bible=%s book=%s chapter=%s',
                         bible.id, book, chapter)
        return {}, _('Bible references could not be loaded. The verse text is still available.')


def _fetch_chapter_verse_texts(bible, book_name, chapter, verse_numbers, reference_system,
                               request=None, endpoint=None, force_refresh=False):
    """Fetch the uncached verses of a chapter with one api.bible call per source chapter.

    Seeds the per-verse Django cache and returns the freshly fetched texts keyed by
    display verse number. Returns an empty dict when a chapter-level fetch is not
    possible or not worthwhile; callers then fall back to per-verse retrieval.
    Never use this for translations with a per-translation license verse limit.
    """
    if not hasattr(bible, 'chapter_verses') or getattr(bible, 'is_local_source', False):
        return {}

    disable_cache = getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False)
    bible_id = str(getattr(bible, 'id', '') or '')
    missing = []
    for v in verse_numbers:
        key = _study_verse_cache_key(reference_system, bible_id, book_name, chapter, v)
        if not force_refresh and not disable_cache and cache.get(key) is not None:
            continue
        missing.append(int(v))
    if not force_refresh and len(missing) < _CHAPTER_FETCH_MIN_MISSING_VERSES:
        return {}

    plan, last_verse_by_chapter = _study_chapter_source_plan(bible, book_name, chapter, missing, reference_system)
    if not plan:
        return {}

    texts_by_source_chapter = {}
    for source_chapter, last_verse in sorted(last_verse_by_chapter.items()):
        if request is not None:
            consume_bible_api_quota(request, bible, endpoint or BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
        try:
            texts_by_source_chapter[source_chapter] = bible.chapter_verses(
                BibleLibBibleBooks[book_name], source_chapter, last_verse, force_refresh=force_refresh)
        except Exception:
            logger.warning(
                'Chapter fetch failed for bible=%s book=%s chapter=%s; falling back to per-verse retrieval.',
                bible_id, book_name, source_chapter)

    fetched = {}
    for v, sources in plan.items():
        texts = []
        complete = True
        for source_chapter, source_verse in sources:
            text = (texts_by_source_chapter.get(source_chapter) or {}).get(source_verse, '')
            if not text:
                complete = False
                break
            texts.append(text)
        if not complete:
            continue
        text = '\n'.join(texts)
        fetched[v] = text
        if not disable_cache:
            cache.set(
                _study_verse_cache_key(reference_system, bible_id, book_name, chapter, v),
                text, VERSE_CACHE_TIMEOUT)
    return fetched


@lru_cache(maxsize=1)
def _study_reference_metadata():
    metadata = hebrew_reference_metadata()
    dutch = {}
    for book in _OT_BOOKS - {'Psalms'}:
        references = {}
        english_changes = metadata['english_to_hebrew'].get(book, {})
        for chapter, verses in LocalStatenvertalingBible._chapters(book).items():
            for verse, text in verses.items():
                markers = list(re.finditer(r'\[(\d{2,3}):(\d+)\]', text))
                if len(markers) > 1 or (markers and text[:markers[0].start()].strip()):
                    for marker in markers:
                        references[f'{int(marker[1])}:{int(marker[2])}'] = None
                    continue
                label = f'{int(markers[0][1])}:{int(markers[0][2])}' if markers else f'{int(chapter)}:{int(verse)}'
                source = f'{int(chapter)}:{int(verse)}'
                targets = english_changes.get(source, [(int(chapter), int(verse))])
                if label not in references:
                    references[label] = set()
                if references[label] is not None:
                    references[label].update(tuple(target) for target in targets)
        dutch[book] = {
            label: sorted(targets) if targets is not None else None
            for label, targets in references.items()
            if targets is None or targets != {tuple(map(int, label.split(':')))}
        }
    return {**metadata, 'dutch_to_hebrew': dutch}


_OGW_REFERENCE_PATH = Path(__file__).resolve().parents[2] / 'data' / 'ogw_reference' / 'articles.json.gz'
_OGW_REFERENCE_RE = re.compile(r'^([a-z0-9]+)\s+(\d+):(\d+)(?:[-–](\d+))?$', re.IGNORECASE)


def _study_naslag_index():
    stat = _OGW_REFERENCE_PATH.stat()
    version = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
    return _study_naslag_index_for_file(_OGW_REFERENCE_PATH, version)


@lru_cache(maxsize=1)
def _study_naslag_index_for_file(path, _version):
    """Index source references only when their Dutch-to-Hebrew mapping is unambiguous."""
    with gzip.open(path, 'rt', encoding='utf-8') as handle:
        payload = json.load(handle)
    articles = payload['articles']
    if not isinstance(articles, list):
        raise ValueError('Invalid Open Gods Word article list')
    mappings = _study_reference_metadata()['dutch_to_hebrew']
    index = {}
    entries = {}
    for article in articles:
        article_id = article['id']
        if article_id in entries:
            raise ValueError(f'Duplicate Open Gods Word article: {article_id}')
        references = []
        positions = set()
        for reference in article['references']:
            label = reference['ref']
            match = _OGW_REFERENCE_RE.fullmatch(label.strip())
            book = LocalOpenVertalingBible.BOOK_SLUGS.get(match[1].lower()) if match else None
            target = None
            if book:
                chapter, first = int(match[2]), int(match[3])
                last = int(match[4] or first)
                if 1 <= chapter <= _CANONICAL_CHAPTER_COUNTS[book] and 1 <= first <= last <= 200:
                    mapped = []
                    for verse in range(first, last + 1):
                        source = (chapter, verse)
                        targets = mappings.get(book, {}).get(f'{chapter}:{verse}', [source])
                        if targets and len(targets) == 1:
                            mapped.append(tuple(targets[0]))
                            positions.add((book, *targets[0]))
                        else:
                            mapped.append(None)
                    if all(mapped) and len({item[0] for item in mapped}) == 1 and all(
                        mapped[i][1] == mapped[0][1] + i for i in range(len(mapped))
                    ):
                        target = f'{_stepbible_book_code(book)}.{mapped[0][0]}:{mapped[0][1]}'
                        if len(mapped) > 1:
                            target += f'-{mapped[-1][1]}'
            references.append({'label': label, 'reference': target, 'reference_system': 'hebrew'})
        entry = {
            'id': article_id,
            'title': article['title'],
            'category': article['category'],
            'text': article['text'],
            'url': article['url'],
            'human_reviewed': article['human_reviewed'],
            'references': references,
        }
        if article['category'] == 'plaatsen':
            if article['details']['kaartPrecisie']['type'] != 'onbekend':
                entry['place_id'] = article['source']['item_id']
            entry['place_source_url'] = article['details']['bron']['url']
        entries[article_id] = entry
        for position in positions:
            index.setdefault(position, []).append(article_id)
    return index, entries


class BibleStudyNaslagView(View):
    def get(self, request):
        book = request.GET.get('book', '')
        try:
            chapter = int(request.GET.get('chapter', ''))
            start = int(request.GET.get('start_verse', ''))
            end = int(request.GET.get('end_verse', ''))
        except ValueError:
            return HttpResponseBadRequest(_('Invalid Bible passage.'))
        if (book not in _CANONICAL_CHAPTER_COUNTS or chapter < 1
                or chapter > _CANONICAL_CHAPTER_COUNTS[book]
                or start < 1 or end < start or end > 200):
            return HttpResponseBadRequest(_('Invalid Bible passage.'))
        try:
            index, entries = _study_naslag_index()
            verses = {
                str(verse): index.get((book, chapter, verse), [])
                for verse in range(start, end + 1)
            }
            ids = {article_id for verse_ids in verses.values() for article_id in verse_ids}
            return JsonResponse({'verses': verses, 'articles': {article_id: entries[article_id] for article_id in ids}})
        except (OSError, ValueError, KeyError, TypeError):
            logger.exception('Could not load Open Gods Word reference data')
            return JsonResponse({'error': _('Reference information could not be loaded.')}, status=503)


VERSE_CACHE_TIMEOUT = int(getattr(settings, 'BIBLE_API_CACHE_TIMEOUT_SECONDS', 60 * 60 * 24 * 30 * 6))
BIBLE_SEARCH_CACHE_TIMEOUT = int(getattr(settings, 'BIBLE_STUDY_SEARCH_CACHE_TIMEOUT_SECONDS', 60 * 60 * 24 * 7))

_CHAPTER_INDEX_LOCK = threading.Lock()

_OT_BOOKS = {
    'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy', 'Joshua', 'Judges', 'Ruth',
    'SamuelFirstBook', 'SamuelSecondBook', 'KingsFirstBook', 'KingsSecondBook',
    'ChroniclesFirstBook', 'ChroniclesSecondBook', 'Ezra', 'Nehemiah', 'Esther', 'Job',
    'Psalms', 'Proverbs', 'Ecclesiastes', 'SongOfSolomon', 'Isaiah', 'Jeremiah',
    'Lamentations', 'Ezekiel', 'Daniel', 'Hosea', 'Joel', 'Amos', 'Obadiah', 'Jonah',
    'Micah', 'Nahum', 'Habakkuk', 'Zephaniah', 'Haggai', 'Zechariah', 'Malachi',
}

# Maps app BibleBooks enum names to Sefaria reference names (OT only)
_SEFARIA_BOOK_NAMES = {
    'Genesis': 'Genesis', 'Exodus': 'Exodus', 'Leviticus': 'Leviticus', 'Numbers': 'Numbers',
    'Deuteronomy': 'Deuteronomy', 'Joshua': 'Joshua', 'Judges': 'Judges', 'Ruth': 'Ruth',
    'SamuelFirstBook': 'I Samuel', 'SamuelSecondBook': 'II Samuel',
    'KingsFirstBook': 'I Kings', 'KingsSecondBook': 'II Kings',
    'ChroniclesFirstBook': 'I Chronicles', 'ChroniclesSecondBook': 'II Chronicles',
    'Ezra': 'Ezra', 'Nehemiah': 'Nehemiah', 'Esther': 'Esther', 'Job': 'Job',
    'Psalms': 'Psalms', 'Proverbs': 'Proverbs', 'Ecclesiastes': 'Ecclesiastes',
    'SongOfSolomon': 'Song of Songs', 'Isaiah': 'Isaiah', 'Jeremiah': 'Jeremiah',
    'Lamentations': 'Lamentations', 'Ezekiel': 'Ezekiel', 'Daniel': 'Daniel',
    'Hosea': 'Hosea', 'Joel': 'Joel', 'Amos': 'Amos', 'Obadiah': 'Obadiah',
    'Jonah': 'Jonah', 'Micah': 'Micah', 'Nahum': 'Nahum', 'Habakkuk': 'Habakkuk',
    'Zephaniah': 'Zephaniah', 'Haggai': 'Haggai', 'Zechariah': 'Zechariah', 'Malachi': 'Malachi',
}

# Maps app BibleBooks enum names to Scriptura/BijbelAPI book names
_SCRIPTURA_BOOK_NAMES = {
    'Genesis': 'Genesis', 'Exodus': 'Exodus', 'Leviticus': 'Leviticus', 'Numbers': 'Numbers',
    'Deuteronomy': 'Deuteronomy', 'Joshua': 'Joshua', 'Judges': 'Judges', 'Ruth': 'Ruth',
    'SamuelFirstBook': '1 Samuel', 'SamuelSecondBook': '2 Samuel',
    'KingsFirstBook': '1 Kings', 'KingsSecondBook': '2 Kings',
    'ChroniclesFirstBook': '1 Chronicles', 'ChroniclesSecondBook': '2 Chronicles',
    'Ezra': 'Ezra', 'Nehemiah': 'Nehemiah', 'Esther': 'Esther', 'Job': 'Job',
    'Psalms': 'Psalms', 'Proverbs': 'Proverbs', 'Ecclesiastes': 'Ecclesiastes',
    'SongOfSolomon': 'Song of Solomon', 'Isaiah': 'Isaiah', 'Jeremiah': 'Jeremiah',
    'Lamentations': 'Lamentations', 'Ezekiel': 'Ezekiel', 'Daniel': 'Daniel',
    'Hosea': 'Hosea', 'Joel': 'Joel', 'Amos': 'Amos', 'Obadiah': 'Obadiah',
    'Jonah': 'Jonah', 'Micah': 'Micah', 'Nahum': 'Nahum', 'Habakkuk': 'Habakkuk',
    'Zephaniah': 'Zephaniah', 'Haggai': 'Haggai', 'Zechariah': 'Zechariah', 'Malachi': 'Malachi',
    'Matthew': 'Matthew', 'Mark': 'Mark', 'Luke': 'Luke', 'John': 'John', 'Acts': 'Acts',
    'Romans': 'Romans', 'CorinthiansFirstBook': '1 Corinthians', 'CorinthiansSecondBook': '2 Corinthians',
    'Galatians': 'Galatians', 'Ephesians': 'Ephesians', 'Philippians': 'Philippians',
    'Colossians': 'Colossians', 'ThessaloniansFirstBook': '1 Thessalonians',
    'ThessaloniansSecondBook': '2 Thessalonians', 'TimothyFirstBook': '1 Timothy',
    'TimothySecondBook': '2 Timothy', 'Titus': 'Titus', 'Philemon': 'Philemon',
    'Hebrews': 'Hebrews', 'James': 'James', 'PeterFirstBook': '1 Peter', 'PeterSecondBook': '2 Peter',
    'JohnFirstBook': '1 John', 'JohnSecondBook': '2 John', 'JohnThirdBook': '3 John',
    'Jude': 'Jude', 'Revelation': 'Revelation',
}

_VALID_BOOK_NAMES = {b.name for b in BibleBooks}

# Canonical Protestant Bible chapter counts (KJV).
# Used during index build so we never probe chapter existence via the API, saving quota.
_CANONICAL_CHAPTER_COUNTS = {
    'Genesis': 50, 'Exodus': 40, 'Leviticus': 27, 'Numbers': 36, 'Deuteronomy': 34,
    'Joshua': 24, 'Judges': 21, 'Ruth': 4, 'SamuelFirstBook': 31, 'SamuelSecondBook': 24,
    'KingsFirstBook': 22, 'KingsSecondBook': 25, 'ChroniclesFirstBook': 29, 'ChroniclesSecondBook': 36,
    'Ezra': 10, 'Nehemiah': 13, 'Esther': 10, 'Job': 42, 'Psalms': 150,
    'Proverbs': 31, 'Ecclesiastes': 12, 'SongOfSolomon': 8, 'Isaiah': 66, 'Jeremiah': 52,
    'Lamentations': 5, 'Ezekiel': 48, 'Daniel': 12, 'Hosea': 14, 'Joel': 3,
    'Amos': 9, 'Obadiah': 1, 'Jonah': 4, 'Micah': 7, 'Nahum': 3,
    'Habakkuk': 3, 'Zephaniah': 3, 'Haggai': 2, 'Zechariah': 14, 'Malachi': 4,
    'Matthew': 28, 'Mark': 16, 'Luke': 24, 'John': 21, 'Acts': 28,
    'Romans': 16, 'CorinthiansFirstBook': 16, 'CorinthiansSecondBook': 13,
    'Galatians': 6, 'Ephesians': 6, 'Philippians': 4, 'Colossians': 4,
    'ThessaloniansFirstBook': 5, 'ThessaloniansSecondBook': 3,
    'TimothyFirstBook': 6, 'TimothySecondBook': 4, 'Titus': 3, 'Philemon': 1,
    'Hebrews': 13, 'James': 5, 'PeterFirstBook': 5, 'PeterSecondBook': 3,
    'JohnFirstBook': 5, 'JohnSecondBook': 1, 'JohnThirdBook': 1, 'Jude': 1, 'Revelation': 22,
}

_API_BIBLE_BOOK_ORDER = {
    code: index for index, code in enumerate((
        'GEN', 'EXO', 'LEV', 'NUM', 'DEU', 'JOS', 'JDG', 'RUT', '1SA', '2SA', '1KI', '2KI',
        '1CH', '2CH', 'EZR', 'NEH', 'EST', 'JOB', 'PSA', 'PRO', 'ECC', 'SNG', 'ISA', 'JER',
        'LAM', 'EZK', 'DAN', 'HOS', 'JOL', 'AMO', 'OBA', 'JON', 'MIC', 'NAM', 'HAB', 'ZEP',
        'HAG', 'ZEC', 'MAL', 'MAT', 'MRK', 'LUK', 'JHN', 'ACT', 'ROM', '1CO', '2CO', 'GAL',
        'EPH', 'PHP', 'COL', '1TH', '2TH', '1TI', '2TI', 'TIT', 'PHM', 'HEB', 'JAS', '1PE',
        '2PE', '1JN', '2JN', '3JN', 'JUD', 'REV',
    ))
}


# Editions covered by the word-level Strong's tagging built from the CrossWire SWORD modules.
_TAGGED_KJV_ABBREVIATIONS = {'KJV', 'KJVCPB', 'AKJV', 'AV'}


def _tagged_source_for_bible(bible):
    abbreviation = str(getattr(bible, 'abbreviation', '') or '').strip().upper()
    name = str(getattr(bible, 'name', '') or '').strip().lower()
    language = str(getattr(bible, 'language', '') or '').strip().lower()[:2]
    if abbreviation in _TAGGED_KJV_ABBREVIATIONS or 'king james' in name:
        return 'kjv'
    if language == 'nl':
        return 'svv'
    return ''


def _bible_dropdown_label(bible):
    language_code = str(getattr(bible, 'language', '') or '').strip().upper()[:2]
    bible_name = str(getattr(bible, 'name', '') or '').strip()
    return f'{language_code} - {bible_name}' if language_code else bible_name


def _safe_int(value, default, minimum=1):
    try:
        return max(minimum, int(value))
    except (ValueError, TypeError):
        return default


def _safe_search_limit(value):
    try:
        return max(1, min(50, int(value)))
    except (ValueError, TypeError):
        return 10


def _safe_search_offset(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        return 0


def _safe_search_sort(value):
    sort = str(value or '').strip()
    return sort if sort in {'relevance', 'canonical', 'reverse-canonical'} else 'canonical'


def _safe_search_fuzziness(value):
    fuzziness = str(value or '').strip().upper()
    return fuzziness if fuzziness in {'0', '1', '2', 'AUTO'} else 'AUTO'


def _safe_search_range(value):
    search_range = str(value or '').strip().upper()
    return search_range if len(search_range) <= 200 and re.match(r'^[A-Z0-9.,\-]+$', search_range) else ''


def _bible_usage_user_identity(request):
    user = getattr(request, 'user', None)
    if user is not None and getattr(user, 'is_authenticated', False):
        raw_identifier = f'auth:{getattr(user, "pk", "")}'
        return BibleTranslationUsageDaily.USER_AUTHENTICATED, hashlib.sha256(raw_identifier.encode('utf-8')).hexdigest()[:32]

    session_key = getattr(getattr(request, 'session', None), 'session_key', None)
    if not session_key and hasattr(request, 'session'):
        request.session.save()
        session_key = request.session.session_key

    remote_addr = str(request.META.get('REMOTE_ADDR', '') or '').strip()
    user_agent = str(request.META.get('HTTP_USER_AGENT', '') or '').strip()
    raw_identifier = f'anon:{session_key or "no-session"}:{remote_addr}:{user_agent}'
    return BibleTranslationUsageDaily.USER_ANONYMOUS, hashlib.sha256(raw_identifier.encode('utf-8')).hexdigest()[:32]


def _bible_usage_client_ip(request):
    value = str(request.META.get('REMOTE_ADDR', '') or '').strip()
    return value or None


def _record_bible_usage(request, bible, source, endpoint, verse_count=1, request_count=1):
    source = str(source or '').strip().lower()
    if source not in {BibleTranslationUsageDaily.SOURCE_API, BibleTranslationUsageDaily.SOURCE_CACHE}:
        return

    usage_date = timezone.now().date()
    user_kind, user_key = _bible_usage_user_identity(request)
    ip_address = _bible_usage_client_ip(request)
    bible_id = str(getattr(bible, 'id', '') or '')
    if not bible_id:
        return

    language_code = str(getattr(bible, 'language', '') or '').strip().upper()[:8]
    bible_name = str(getattr(bible, 'name', '') or '').strip()
    verse_count = max(0, int(verse_count or 0))
    request_count = max(0, int(request_count or 0))

    if verse_count == 0 and request_count == 0:
        return

    try:
        with transaction.atomic():
            row = BibleTranslationUsageDaily.objects.select_for_update().filter(
                usage_date=usage_date,
                bible_id=bible_id,
                source=source,
                endpoint=endpoint,
                user_key=user_key,
            ).first()
            if row:
                row.request_count += request_count
                row.verse_count += verse_count
                row.user_kind = user_kind
                row.bible_name = bible_name
                row.bible_language = language_code
                row.ip_address = ip_address
                row.save(update_fields=['request_count', 'verse_count', 'user_kind', 'bible_name', 'bible_language', 'ip_address', 'updated_at'])
            else:
                BibleTranslationUsageDaily.objects.create(
                    usage_date=usage_date,
                    bible_id=bible_id,
                    bible_name=bible_name,
                    bible_language=language_code,
                    source=source,
                    endpoint=endpoint,
                    user_kind=user_kind,
                    user_key=user_key,
                    ip_address=ip_address,
                    request_count=request_count,
                    verse_count=verse_count,
                )
    except Exception:
        logger.exception('Failed to record bible usage metric for bible=%s source=%s endpoint=%s', bible_id, source, endpoint)


def _record_bible_usage_for_sources(request, bible, verse_sources, endpoint):
    counts = Counter(str(source or '').strip().lower() for source in (verse_sources or {}).values())
    for source, verse_count in counts.items():
        if source in {BibleTranslationUsageDaily.SOURCE_API, BibleTranslationUsageDaily.SOURCE_CACHE}:
            _record_bible_usage(
                request=request,
                bible=bible,
                source=source,
                endpoint=endpoint,
                verse_count=verse_count,
                request_count=1,
            )


def _api_bible_search_url(bible_id, query, limit, offset=0, sort='canonical', fuzziness='AUTO', search_range=''):
    params = {
        'query': str(query or '').strip(),
        'limit': limit,
        'offset': offset,
        'sort': sort,
        'fuzziness': fuzziness,
    }
    if search_range:
        params['range'] = search_range
    return f'https://api.scripture.api.bible/v1/bibles/{bible_id}/search?{urlencode(params)}'


def _api_bible_search_payload(bible_id, query, limit, offset=0, sort='canonical', fuzziness='AUTO', search_range='', request=None, bible=None):
    if isinstance(bible, (LocalStatenvertalingBible, LocalCompleteJewishBible, LocalOpenVertalingBible)):
        return _local_bible_search_payload(bible, query, limit, offset, sort, fuzziness, search_range)
    cache_payload = json.dumps({
        'query': str(query or '').strip(),
        'limit': limit,
        'offset': offset,
        'sort': sort,
        'fuzziness': fuzziness,
        'range': search_range,
    }, sort_keys=True)
    query_hash = hashlib.sha256(cache_payload.encode('utf-8')).hexdigest()[:24]
    cache_key = f'bible_study:search:v2:{bible_id}:{query_hash}'
    cached = None if getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False) else cache.get(cache_key)
    if cached is not None:
        return cached

    url = _api_bible_search_url(bible_id, query, limit, offset, sort, fuzziness, search_range)
    if request is not None and bible is not None:
        consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_SEARCH_API)
    response = requests.get(url, headers={'api-key': settings.BIBLE_API_KEY}, timeout=15)
    response.raise_for_status()
    payload = response.json()
    cache.set(cache_key, payload, BIBLE_SEARCH_CACHE_TIMEOUT)
    return payload


def _local_bible_search_payload(bible, query, limit, offset, sort, fuzziness, search_range):
    if fuzziness not in {'AUTO', '0'}:
        raise ValueError('Fuzzy spelling search is not supported by local Bible translations.')
    terms = _WORD_SPLIT_RE.findall(query.casefold())
    if not terms:
        raise ValueError('Enter words to search for.')
    phrase = query.startswith('"') and query.endswith('"')
    digest = hashlib.sha256(json.dumps([bible.id, query, sort, search_range, translation.get_language()]).encode()).hexdigest()
    key = f'bible_study:local-search:v1:{digest}'
    results = None if getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False) else cache.get(key)
    if results is not None:
        return {'data': {'total': len(results), 'verseCount': len(results), 'verses': results[offset:offset + limit]}}
    results = []
    codes = list(_API_BIBLE_BOOK_ORDER)
    for book, chapter, verse, text in bible.iter_verses():
        reference = f'{_stepbible_book_code(book)}.{chapter}:{verse}'
        if search_range and not BibleStudySearchView.reference_in_scope(reference, search_range):
            continue
        words = _WORD_SPLIT_RE.findall(text.casefold())
        if phrase:
            matches = sum(words[index:index + len(terms)] == terms
                          for index in range(len(words) - len(terms) + 1))
        else:
            matches = sum(words.count(term) for term in terms) if all(term in words for term in terms) else 0
        if matches:
            results.append({
                'id': f'{codes[list(_CANONICAL_CHAPTER_COUNTS).index(book)]}.{chapter}.{verse}',
                'reference': f'{BibleBooks[book].value} {chapter}:{verse}', 'text': text, '_score': matches,
            })
    if sort == 'reverse-canonical':
        results.reverse()
    elif sort == 'relevance':
        results.sort(key=lambda item: -item['_score'])
    results = [
        {field: item[field] for field in ('id', 'reference', 'text')}
        for item in results
    ]
    cache.set(key, results, BIBLE_SEARCH_CACHE_TIMEOUT)
    return {'data': {'total': len(results), 'verseCount': len(results), 'verses': results[offset:offset + limit]}}


def _word_study_results(results, original_language):
    study_results = []
    for result in results:
        match = re.fullmatch(r'([A-Z0-9]+)\.(\d+)\.(\d+)(?:-([A-Z0-9]+)\.(\d+)\.(\d+))?',
                             str(result['id']).upper())
        if not match or match[1] not in _API_BIBLE_BOOK_ORDER:
            continue
        book = list(_CANONICAL_CHAPTER_COUNTS)[_API_BIBLE_BOOK_ORDER[match[1]]]
        if original_language != 'both' and (book in _OT_BOOKS) != (original_language == 'hebrew'):
            continue
        chapter, verse = int(match[2]), int(match[3])
        item = dict(result, book=book, chapter=chapter, verse=verse)
        if match[4]:
            if match[4] != match[1]:
                raise ValueError('Search result spans multiple Bible books.')
            end = (int(match[5]), int(match[6]))
            if end < (chapter, verse):
                raise ValueError('Search result has a reversed verse range.')
            positions = set()
            for reference in _search_stepbible_book_rows(book):
                position = re.match(r'^[^.]+\.(\d+):(\d+)', reference)
                if position and (chapter, verse) <= (int(position[1]), int(position[2])) <= end:
                    positions.add((int(position[1]), int(position[2])))
            if not positions:
                raise ValueError('Original text is unavailable for the search result range.')
            item['verse_positions'] = sorted(positions)
        study_results.append(item)
    return study_results


def _search_result_canonical_key(verse):
    verse_id = str(verse.get('id') or '').strip().upper() if isinstance(verse, dict) else ''
    parts = verse_id.split('.')
    if len(parts) >= 3 and parts[0] in _API_BIBLE_BOOK_ORDER:
        try:
            return (_API_BIBLE_BOOK_ORDER[parts[0]], int(parts[1]), int(parts[2]))
        except (TypeError, ValueError):
            pass
    return (len(_API_BIBLE_BOOK_ORDER) + 1, 0, 0)


def _search_result_reference_span(verses):
    references = [
        (_search_result_canonical_key(verse), str(verse.get('reference') or '').strip())
        for verse in verses or []
        if isinstance(verse, dict) and str(verse.get('reference') or '').strip()
    ]
    if not references:
        return ''
    references.sort(key=lambda item: item[0])
    return references[0][1] if len(references) == 1 else f'{references[0][1]}–{references[-1][1]}'


def _chapter_index_path():
    configured = str(getattr(settings, 'BIBLE_STUDY_CHAPTER_INDEX_PATH', '') or '').strip()
    if configured:
        return Path(configured)
    return Path(getattr(settings, 'BASE_DIR', '.')) / 'data' / 'bible_study_chapter_index.json'


def _chapter_index_autobuild_enabled():
    return bool(getattr(settings, 'BIBLE_STUDY_CHAPTER_INDEX_AUTOBUILD', False))


def _chapter_index_live_fetch_enabled():
    return bool(getattr(settings, 'BIBLE_STUDY_CHAPTER_INDEX_ALLOW_LIVE_FETCH', False))


def _primary_chapter_index_bible_id():
    configured = str(getattr(settings, 'BIBLE_STUDY_CHAPTER_INDEX_PRIMARY_BIBLE_ID', '') or '').strip()
    if configured:
        return configured
    return str(getattr(settings, 'DEFAULT_BIBLE_ANY_LANGUAGE', '') or '').strip()


def _load_chapter_index():
    path = _chapter_index_path()
    if not path.exists():
        return {}
    try:
        with path.open('r', encoding='utf-8') as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}
    except Exception:
        logger.exception('Failed to load Bible Study chapter index from %s', path)
        return {}


def _save_chapter_index(index_payload):
    path = _chapter_index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(f'{path.suffix}.tmp')
    with temp_path.open('w', encoding='utf-8') as handle:
        json.dump(index_payload, handle, indent=2, sort_keys=True)
    temp_path.replace(path)


@contextmanager
def _suppress_probe_warnings():
    # bible_lib logs out-of-range probe misses as warnings on the root logger.
    root_logger = logging.getLogger()
    previous_level = root_logger.level
    try:
        root_logger.setLevel(max(previous_level, logging.ERROR))
        yield
    finally:
        root_logger.setLevel(previous_level)


def _chapter_has_verse(bible, bible_lib_book, chapter, verse_number):
    transient_markers = (
        'connection reset',
        'connection aborted',
        'timed out',
        'temporarily unavailable',
        'service unavailable',
        'status code 502',
        'status code 503',
        'status code 504',
    )

    text = ''
    attempts = int(max(1, getattr(settings, 'BIBLE_STUDY_CHAPTER_INDEX_RETRY_ATTEMPTS', 3)))
    for attempt in range(attempts):
        try:
            with _suppress_probe_warnings():
                text = bible.verses(bible_lib_book, chapter, verse_number, chapter, verse_number)
            break
        except Exception as ex:
            message = str(ex or '').lower()
            if attempt < attempts - 1 and any(marker in message for marker in transient_markers):
                time.sleep(0.2 * (attempt + 1))
                continue
            return False
    normalized = str(text or '').strip()
    if not normalized:
        return False

    lowered = normalized.lower()
    if lowered in {'not found', 'could not read text'}:
        return False
    if 'failed to retrieve' in lowered or 'status code 404' in lowered:
        return False

    return True


def _chapter_max_verse_for_existing_chapter(bible, bible_lib_book, chapter):
    max_probe = 300
    low = 1
    high = 2

    while high <= max_probe and _chapter_has_verse(bible, bible_lib_book, chapter, high):
        low = high
        high *= 2

    high = min(high, max_probe)
    if _chapter_has_verse(bible, bible_lib_book, chapter, high):
        max_verse = high
    else:
        left = low + 1
        right = high - 1
        max_verse = low
        while left <= right:
            middle = (left + right) // 2
            if _chapter_has_verse(bible, bible_lib_book, chapter, middle):
                max_verse = middle
                left = middle + 1
            else:
                right = middle - 1

    return max_verse


def _build_chapter_index_for_bible(bible, only_books=None):
    requested_books = set(only_books or [])
    bible_index = {}
    for book_name in _VALID_BOOK_NAMES:
        if requested_books and book_name not in requested_books:
            continue
        bible_lib_book = BibleLibBibleBooks[book_name]
        chapter_map = {}
        chapter_count = _CANONICAL_CHAPTER_COUNTS.get(book_name, 0)
        for chapter in range(1, chapter_count + 1):
            max_verse = _chapter_max_verse_for_existing_chapter(bible, bible_lib_book, chapter)
            chapter_map[str(chapter)] = int(max_verse)
        if chapter_map:
            bible_index[book_name] = chapter_map
    return bible_index


def build_bible_study_chapter_index_for_bibles(bibles, only_books=None):
    with _CHAPTER_INDEX_LOCK:
        index_payload = _load_chapter_index()
        for bible in bibles:
            bible_id = str(getattr(bible, 'id', '') or '')
            if not bible_id:
                continue
            logger.info('Building Bible Study chapter index for bible %s', bible_id)
            existing = index_payload.get(bible_id)
            if not isinstance(existing, dict):
                existing = {}
            built = _build_chapter_index_for_bible(bible, only_books=only_books)
            existing.update(built)
            index_payload[bible_id] = existing
        _save_chapter_index(index_payload)


def _chapter_max_verse_for_bible(bible, book_name, chapter):
    bible_id = str(getattr(bible, 'id', '') or '')
    chapter_key = str(int(chapter))
    primary_id = _primary_chapter_index_bible_id()
    with _CHAPTER_INDEX_LOCK:
        index_payload = _load_chapter_index()
        bible_index = index_payload.get(bible_id)

        if not isinstance(bible_index, dict) and _chapter_index_autobuild_enabled():
            logger.info('Building Bible Study chapter index for bible %s', bible_id)
            bible_index = _build_chapter_index_for_bible(bible)
            index_payload[bible_id] = bible_index
            _save_chapter_index(index_payload)

        if not isinstance(bible_index, dict):
            bible_index = {}

        for candidate_id in [bible_id, primary_id]:
            if not candidate_id:
                continue
            candidate_index = index_payload.get(candidate_id)
            if not isinstance(candidate_index, dict):
                continue
            book_index = candidate_index.get(book_name)
            if not isinstance(book_index, dict):
                continue
            max_verse = book_index.get(chapter_key)
            if isinstance(max_verse, int) and 0 <= max_verse <= 176:
                return max_verse

        if not _chapter_index_live_fetch_enabled():
            return 0

        if isinstance(bible_index, dict):
            bible_lib_book = BibleLibBibleBooks[book_name]
            if not _chapter_has_verse(bible, bible_lib_book, int(chapter_key), 1):
                max_verse = 0
            else:
                max_verse = _chapter_max_verse_for_existing_chapter(bible, bible_lib_book, int(chapter_key))
            if book_name not in bible_index or not isinstance(bible_index.get(book_name), dict):
                bible_index[book_name] = {}
            bible_index[book_name][chapter_key] = int(max_verse)
            index_payload[bible_id] = bible_index
            _save_chapter_index(index_payload)
            return int(max_verse)

    return 0


def _default_bible_ids_from_settings(enabled_bibles, max_bibles):
    configured = getattr(settings, 'BIBLE_STUDY_DEFAULT_BIBLE_IDS_BY_LANGUAGE', {}) or {}
    if not isinstance(configured, dict):
        return []

    visible_by_id = {str(bible.id): bible for bible in enabled_bibles}
    selected_ids = []

    for language_code, configured_ids in configured.items():
        normalized_language = str(language_code or '').strip().upper()[:2]
        if isinstance(configured_ids, (str, int)):
            configured_list = [configured_ids]
        else:
            configured_list = list(configured_ids or [])

        for bible_id in configured_list:
            normalized_id = str(bible_id or '').strip()
            bible = visible_by_id.get(normalized_id)
            if not bible:
                continue
            bible_language = str(getattr(bible, 'language', '') or '').strip().upper()[:2]
            if normalized_language and bible_language != normalized_language:
                continue
            if normalized_id not in selected_ids:
                selected_ids.append(normalized_id)
            break

        if len(selected_ids) >= max_bibles:
            break

    return selected_ids[:max_bibles]


class BibleStudyView(View):
    def get(self, request):
        verse_nav_step = int(getattr(settings, 'BIBLE_STUDY_MAX_VERSES', 5))
        show_original_text = str(request.GET.get('show_original', '')).strip().lower() in {'1', 'true', 'yes', 'on'}
        combine_verses = request.GET.get('combine_verses', '1') != '0'
        show_sections = request.GET.get('show_sections', '1') != '0'
        max_bibles = 4

        bible_books = [(b.name, str(b.value)) for b in BibleBooks]

        all_bibles = BibleTranslation().all_in_supported_languages()
        enabled_bibles = sort_bibles_for_language(
            filter_visible_bibles_for_request(request, all_bibles),
            getattr(request, 'LANGUAGE_CODE', None) or translation.get_language(),
        )

        if not any(key in request.GET for key in ('book', 'chapter', 'start_verse', 'end_verse')):
            book, chapter, start_verse = 'Genesis', 1, 1
            end_verse = max(verse for source_chapter, verse in _hebrew_verse_index(book)[0] if source_chapter == chapter)
        else:
            book = request.GET.get('book', 'JohnFirstBook')
            if book not in _VALID_BOOK_NAMES:
                book = 'JohnFirstBook'
            chapter = _safe_int(request.GET.get('chapter'), 2)
            start_verse = _safe_int(request.GET.get('start_verse'), 3)
            end_verse = _safe_int(request.GET.get('end_verse'), 6)
        end_verse = max(start_verse, end_verse)

        bible_ids = request.GET.getlist('bible_id')
        if not bible_ids:
            bible_ids = _default_bible_ids_from_settings(enabled_bibles, max_bibles)
        if not bible_ids:
            default_bible = UserPreferences(request.session).bible
            bible_ids = [default_bible.id] if default_bible else []
        bible_ids = [str(bid).strip() for bid in bible_ids if str(bid).strip()][:max_bibles]

        visible_ids = {b.id for b in enabled_bibles}
        bible_ids = [bid for bid in bible_ids if bid in visible_ids]
        if not bible_ids and enabled_bibles:
            bible_ids = [enabled_bibles[0].id]

        # The strictest license limit across the selected translations applies,
        # since every translation column shows the same verse range.
        max_verses = effective_max_verses(bible_ids)
        has_license_limit = any(max_verses_for_bible_id(bid) for bid in bible_ids)
        license_limit_exceeded = (
            has_license_limit
            and any(key in request.GET for key in ('book', 'chapter', 'start_verse', 'end_verse'))
            and end_verse - start_verse + 1 > max_verses
        )
        end_verse = min(end_verse, start_verse + max_verses - 1)

        if book in _OT_BOOKS and request.GET.get('reference_system') == 'english':
            source_chapter = chapter
            start_refs = english_hebrew_references(book, source_chapter, start_verse)
            end_refs = english_hebrew_references(book, source_chapter, end_verse)
            if not start_refs or not end_refs:
                return HttpResponseBadRequest(_('No Hebrew verse mapping is available for this passage.'))
            if start_refs[0][0] != end_refs[-1][0]:
                return HttpResponseBadRequest(_('This reference spans multiple Hebrew chapters; open its verses separately.'))
            chapter, start_verse = start_refs[0]
            license_limit_exceeded = license_limit_exceeded or (
                has_license_limit and end_refs[-1][1] - start_verse + 1 > max_verses)
            end_verse = min(end_refs[-1][1], start_verse + max_verses - 1)

        verse_range = list(range(start_verse, end_verse + 1))
        is_ot_book = book in _OT_BOOKS
        sefaria_book = _SEFARIA_BOOK_NAMES.get(book, book)
        scriptura_book = _SCRIPTURA_BOOK_NAMES.get(book, book)

        verse_data = []
        verse_texts_by_bible = {}
        for v in verse_range:
            verse_data.append({
                'verse_num': v,
                'sefaria_ref': f'{sefaria_book} {chapter}:{v}' if is_ot_book else '',
                'scriptura_book': scriptura_book,
                'scriptura_chapter': chapter,
                'scriptura_verse': v,
                'is_ot': is_ot_book,
            })

        bt = BibleTranslation()
        selected_bibles = []
        bible_api_rate_limit_error = ''
        rate_limit_exceeded = False
        for bid in bible_ids:
            if rate_limit_exceeded:
                break
            bible_obj = bt.get(bid)
            if bible_obj:
                prewarmed = {}
                passage_references = {}
                passage_sources = {}
                try:
                    prewarmed, passage_references, passage_sources = _fetch_licensed_passage(
                        bible_obj, book, chapter, verse_range, 'hebrew', request,
                        BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE)
                except BibleApiRateLimitExceeded as ex:
                    bible_api_rate_limit_error = ex.message
                    rate_limit_exceeded = True
                    break
                except Exception:
                    logger.exception('Licensed passage fetch failed for bible=%s; falling back to per-verse retrieval.', bid)
                if max_verses_for_bible_id(bid) is None:
                    try:
                        prewarmed = _fetch_chapter_verse_texts(
                            bible_obj, book, chapter, verse_range, 'hebrew',
                            request=request, endpoint=BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE)
                    except BibleApiRateLimitExceeded as ex:
                        bible_api_rate_limit_error = ex.message
                        rate_limit_exceeded = True
                        break
                verse_texts = {}
                verse_sources = {}
                verse_references = {}
                verse_warnings = {}
                unmapped_verses = []
                for v in verse_range:
                    sources, displayed, warning = _study_verse_references(bible_obj, book, chapter, v, 'hebrew')
                    if not sources and warning == _('Verse numbering for this translation is not verified for this passage.'):
                        unmapped_verses.append(v)
                    warning = _public_study_warning(warning, sources)
                    verse_references[str(v)] = passage_references.get(
                        str(v), ', '.join(f'{c}:{n}' for c, n in displayed) if displayed else '—')
                    if warning:
                        verse_warnings[str(v)] = warning
                    if not sources:
                        verse_texts[str(v)] = ''
                        continue
                    if v in prewarmed:
                        verse_texts[str(v)] = prewarmed[v]
                        verse_sources[str(v)] = passage_sources.get(str(v), 'api')
                        continue
                    cache_key = _study_verse_cache_key('hebrew', bid, book, chapter, v)
                    cached = None if getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False) else cache.get(cache_key)
                    if cached is not None:
                        verse_texts[str(v)] = cached
                        verse_sources[str(v)] = 'cache'
                        continue
                    try:
                        for _source in sources:
                            consume_bible_api_quota(request, bible_obj, BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE)
                        text = _study_verse_text(bible_obj, book, chapter, v, 'hebrew')
                    except BibleApiRateLimitExceeded as ex:
                        bible_api_rate_limit_error = ex.message
                        rate_limit_exceeded = True
                        break
                    except Exception:
                        logger.exception('Failed to load verse text for bible=%s book=%s chapter=%s verse=%s', bid, book, chapter, v)
                        text = ''
                    verse_texts[str(v)] = text or ''
                    verse_sources[str(v)] = 'api'
                    if text:
                        cache.set(cache_key, text, VERSE_CACHE_TIMEOUT)

                fallbacks, fallback_error = _study_translation_fallbacks(
                    bible_obj, book, chapter, unmapped_verses, request,
                    BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE)
                for verse in fallbacks:
                    verse_warnings.pop(verse, None)

                _record_bible_usage_for_sources(
                    request=request,
                    bible=bible_obj,
                    verse_sources=verse_sources,
                    endpoint=BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE,
                )

                sections, section_warning = _study_section_headings(
                    bible_obj, book, chapter, [v for v in verse_range if verse_texts.get(str(v))],
                    'hebrew', request, BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE,
                ) if combine_verses and show_sections else ([], '')
                cross_references, cross_reference_warning = _study_cross_references(
                    bible_obj, book, chapter, [v for v in verse_range if verse_texts.get(str(v))],
                    'hebrew', request, BibleTranslationUsageDaily.ENDPOINT_STUDY_PAGE)
                verse_texts_by_bible[bid] = verse_texts
                selected_bibles.append({
                    'id': bid,
                    'name': bible_obj.name,
                    'language_code': str(getattr(bible_obj, 'language', '') or '').strip().upper()[:2],
                    'display_name': f"{str(getattr(bible_obj, 'language', '') or '').strip().upper()[:2]} - {bible_obj.name}" if str(getattr(bible_obj, 'language', '') or '').strip() else bible_obj.name,
                    'verse_texts': verse_texts,
                    'verse_sources': verse_sources,
                    'verse_references': verse_references,
                    'verse_warnings': verse_warnings,
                    'verse_fallbacks': fallbacks,
                    'verse_fallbacks_json': json.dumps(fallbacks),
                    'fallback_error': fallback_error,
                    'sections': sections,
                    'cross_references_json': json.dumps(cross_references),
                    'cross_reference_warning': cross_reference_warning,
                    'section_warning': section_warning,
                    'copyright': getattr(bible_obj, 'copyright', ''),
                })

        book_label = str(BibleBooks[book].value) if book in _VALID_BOOK_NAMES else book
        visible_bible_slots = max(1, min(max_bibles, len(selected_bibles) or 1))
        license_limited_names = [b['name'] for b in selected_bibles if max_verses_for_bible_id(b['id'])]

        return render(request, 'bible_study/bible_study.html', {
            'bible_books': bible_books,
            'enabled_bibles': enabled_bibles,
            'selected_book': book,
            'selected_book_label': book_label,
            'selected_chapter': chapter,
            'selected_start_verse': start_verse,
            'selected_end_verse': end_verse,
            'selected_bible_ids': bible_ids,
            'selected_bibles': selected_bibles,
            'verse_data': verse_data,
            'max_verses': max_verses,
            'verse_nav_step': verse_nav_step,
            'chapter_verse_cap': chapter_verse_cap(),
            'bible_verse_limits_json': json.dumps(getattr(settings, 'BIBLE_STUDY_MAX_VERSES_BY_BIBLE_ID', {}) or {}),
            'license_limited_names': license_limited_names,
            'license_limit_exceeded': license_limit_exceeded,
            'max_bibles': max_bibles,
            'visible_bible_slots': visible_bible_slots,
            'is_ot_book': is_ot_book,
            'show_original_text': show_original_text,
            'combine_verses': combine_verses,
            'show_sections': show_sections,
            'bible_api_rate_limit_error': bible_api_rate_limit_error,
            'hebrew_reference_metadata': _study_reference_metadata(),
            'psalm_english_references': {
                f'{english_chapter}:{english_verse}': [hebrew_chapter, hebrew_verse]
                for (hebrew_chapter, hebrew_verse), (english_chapter, english_verse) in psalm_verse_mapping().items()
                if english_verse and (hebrew_chapter, hebrew_verse) != (english_chapter, english_verse)
            },
        })


class BibleStudyVersesView(View):
    """AJAX endpoint: returns verse texts for a given bible + book/chapter/verse range."""

    def post(self, request):
        bible_id = str(request.POST.get('bible_id', '')).strip()
        book_name = str(request.POST.get('book', '')).strip()
        chapter = _safe_int(request.POST.get('chapter'), 1)
        start_verse = _safe_int(request.POST.get('start_verse'), 1)
        end_verse = _safe_int(request.POST.get('end_verse'), start_verse)
        end_verse = max(start_verse, end_verse)

        max_verses = max_verses_for_bible_id(bible_id) or chapter_verse_cap()
        end_verse = min(end_verse, start_verse + max_verses - 1)

        if book_name not in _VALID_BOOK_NAMES:
            return JsonResponse({'error': 'Invalid book'}, status=400)

        if not is_bible_id_visible_for_request(request, bible_id):
            return JsonResponse({'error': 'Bible not available'}, status=403)

        bt = BibleTranslation()
        bible = bt.get(bible_id)
        if not bible:
            return JsonResponse({'error': 'Bible not found'}, status=404)

        disable_cache = getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False)
        reference_system = 'hebrew' if request.POST.get('reference_system') == 'hebrew' else 'english'
        prewarmed = {}
        passage_references = {}
        passage_sources = {}
        try:
            prewarmed, passage_references, passage_sources = _fetch_licensed_passage(
                bible, book_name, chapter, range(start_verse, end_verse + 1), reference_system, request,
                BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
        except BibleApiRateLimitExceeded as ex:
            return JsonResponse({'error': ex.message}, status=429)
        except Exception:
            logger.exception('Licensed passage fetch failed for bible=%s; falling back to per-verse retrieval.', bible_id)
        if max_verses_for_bible_id(bible_id) is None:
            try:
                prewarmed = _fetch_chapter_verse_texts(
                    bible, book_name, chapter, range(start_verse, end_verse + 1), reference_system,
                    request=request, endpoint=BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
            except BibleApiRateLimitExceeded as ex:
                return JsonResponse({'error': ex.message}, status=429)
        verses = {}
        verse_sources = {}
        verse_references = {}
        verse_warnings = {}
        unmapped_verses = []
        for v in range(start_verse, end_verse + 1):
            sources, displayed, warning = _study_verse_references(bible, book_name, chapter, v, reference_system)
            if (reference_system == 'hebrew' and not sources
                    and warning == _('Verse numbering for this translation is not verified for this passage.')):
                unmapped_verses.append(v)
            warning = _public_study_warning(warning, sources)
            verse_references[str(v)] = passage_references.get(
                str(v), ', '.join(f'{c}:{n}' for c, n in displayed) if displayed else '—')
            if warning:
                verse_warnings[str(v)] = warning
            if not sources:
                verses[str(v)] = ''
                continue
            if v in prewarmed:
                verses[str(v)] = prewarmed[v]
                verse_sources[str(v)] = passage_sources.get(str(v), 'api')
                continue
            cache_key = _study_verse_cache_key(reference_system, bible_id, book_name, chapter, v)
            cached = None if disable_cache else cache.get(cache_key)
            if cached is not None:
                verses[str(v)] = cached
                verse_sources[str(v)] = 'cache'
                continue
            try:
                for _source in sources:
                    consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
                text = _study_verse_text(bible, book_name, chapter, v, reference_system)
            except BibleApiRateLimitExceeded as ex:
                return JsonResponse({'error': ex.message}, status=429)
            except Exception:
                logger.exception('Failed to load verse text for bible=%s book=%s chapter=%s verse=%s', bible_id, book_name, chapter, v)
                text = ''
            verses[str(v)] = text or ''
            verse_sources[str(v)] = 'api'
            if text:
                cache.set(cache_key, text, VERSE_CACHE_TIMEOUT)

        fallbacks, fallback_error = _study_translation_fallbacks(
            bible, book_name, chapter, unmapped_verses, request,
            BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
        for verse in fallbacks:
            verse_warnings.pop(verse, None)

        _record_bible_usage_for_sources(
            request=request,
            bible=bible,
            verse_sources=verse_sources,
            endpoint=BibleTranslationUsageDaily.ENDPOINT_VERSES_API,
        )

        language_code = str(getattr(bible, 'language', '') or '').strip().upper()[:2]
        display_name = f'{language_code} - {getattr(bible, "name", bible_id)}' if language_code else getattr(bible, 'name', bible_id)
        sections, section_warning = _study_section_headings(
            bible, book_name, chapter,
            [v for v in range(start_verse, end_verse + 1) if verses.get(str(v))],
            reference_system, request, BibleTranslationUsageDaily.ENDPOINT_VERSES_API,
        ) if request.POST.get('combine_verses') == '1' and request.POST.get('show_sections', '1') != '0' else ([], '')
        cross_references, cross_reference_warning = _study_cross_references(
            bible, book_name, chapter, [int(v) for v, text in verses.items() if text],
            reference_system, request, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
        return JsonResponse({
            'verses': verses,
            'verse_sources': verse_sources,
            'verse_references': verse_references,
            'verse_warnings': verse_warnings,
            'verse_fallbacks': fallbacks,
            'fallback_error': fallback_error,
            'sections': sections,
            'cross_references': cross_references,
            'cross_reference_warning': cross_reference_warning,
            'section_warning': section_warning,
            'bible_name': getattr(bible, 'name', bible_id),
            'bible_display_name': display_name,
            'copyright': getattr(bible, 'copyright', ''),
        })


class BibleStudySearchView(View):
    """AJAX endpoint: proxies API.Bible search for the first selected translation."""

    def get(self, request):
        bible_id = str(request.GET.get('bible_id', '')).strip()
        query = str(request.GET.get('query', '')).strip()
        limit = _safe_search_limit(request.GET.get('limit'))
        offset = _safe_search_offset(request.GET.get('offset'))
        sort = _safe_search_sort(request.GET.get('sort'))
        fuzziness = _safe_search_fuzziness(request.GET.get('fuzziness'))
        search_range = _safe_search_range(request.GET.get('range'))
        original_language = str(request.GET.get('original_language', 'hebrew'))
        if original_language not in {'hebrew', 'greek', 'both'}:
            return JsonResponse({'error': 'Invalid original language.'}, status=400)

        if not query:
            return JsonResponse({'error': 'Enter words to search for.'}, status=400)
        if len(query) > 120:
            return JsonResponse({'error': 'Search text is too long.'}, status=400)

        if not is_bible_id_visible_for_request(request, bible_id):
            return JsonResponse({'error': 'Bible not available'}, status=403)

        bible = BibleTranslation().get(bible_id)
        if not bible:
            return JsonResponse({'error': 'Bible not found'}, status=404)

        mode = str(request.GET.get('mode', 'verses'))
        if mode not in {'verses', 'text', 'lexicon', 'strongs', 'detail', 'ground'}:
            return JsonResponse({'error': 'Invalid search mode.'}, status=400)
        if mode not in {'verses', 'text'}:
            return self.strongs_search(request, bible, query, mode, limit, offset, sort, search_range)
        if isinstance(bible, (LocalStatenvertalingBible, LocalCompleteJewishBible, LocalOpenVertalingBible)):
            if fuzziness not in {'AUTO', '0'}:
                return JsonResponse({'error': 'Fuzzy spelling search is not supported by local Bible translations.'}, status=400)
            if search_range:
                try:
                    self.reference_in_scope('Gen.1:1', search_range)
                except ValueError as ex:
                    return JsonResponse({'error': str(ex)}, status=400)
        if mode == 'verses' and request.GET.get('study_scope') == 'all':
            return self.complete_word_search(request, bible, query, limit, sort, fuzziness, search_range, original_language)

        try:
            api_payload = _api_bible_search_payload(bible_id, query, limit, offset, sort, fuzziness, search_range, request=request, bible=bible)
        except BibleApiRateLimitExceeded as ex:
            return JsonResponse({'error': ex.message}, status=429)
        except Exception:
            logger.exception('Bible Study API.Bible search failed for bible=%s query=%s', bible_id, query)
            return JsonResponse({'error': 'Search is not available for this translation right now.'}, status=502)

        data = api_payload.get('data', {}) if isinstance(api_payload, dict) else {}
        verses = data.get('verses', []) if isinstance(data, dict) else []
        if mode == 'text' and request.GET.get('page_summary_only') == '1':
            return JsonResponse({'offset': offset, 'range_label': _search_result_reference_span(verses)})
        results = []
        for verse in verses[:limit]:
            if not isinstance(verse, dict):
                continue
            results.append({
                'id': verse.get('id', ''),
                'reference': verse.get('reference', ''),
                'text': verse.get('text', ''),
            })

        total = int(data.get('total', len(results)) or len(results)) if isinstance(data, dict) else len(results)
        verse_count = int(data.get('verseCount', total) or total) if isinstance(data, dict) else total
        page = (offset // limit) + 1
        page_count = max(1, ((total + limit - 1) // limit) if total else 1)
        page_summary_count = min(page_count, int(getattr(settings, 'BIBLE_STUDY_SEARCH_PAGE_SUMMARY_LIMIT', 12)))
        pages = []
        for page_number in range(1, page_summary_count + 1):
            page_offset = (page_number - 1) * limit
            page_verses = verses if page_offset == offset else []
            if page_offset != offset and not (
                mode == 'text' and request.GET.get('defer_page_summaries') == '1'
            ):
                try:
                    summary_payload = _api_bible_search_payload(bible_id, query, limit, page_offset, sort, fuzziness, search_range, request=request, bible=bible)
                    summary_data = summary_payload.get('data', {}) if isinstance(summary_payload, dict) else {}
                    page_verses = summary_data.get('verses', []) if isinstance(summary_data, dict) else []
                except BibleApiRateLimitExceeded:
                    page_verses = []
                    break
                except Exception:
                    page_verses = []
            pages.append({
                'page': page_number,
                'offset': page_offset,
                'range_label': _search_result_reference_span(page_verses),
                'current': page_number == page,
            })

        language_code = str(getattr(bible, 'language', '') or '').strip().upper()[:2]
        display_name = f'{language_code} - {getattr(bible, "name", bible_id)}' if language_code else getattr(bible, 'name', bible_id)
        word_study = None
        if mode == 'verses':
            try:
                word_study = search_result_word_study(
                    _word_study_results(results, original_language), query, tagged_source=_tagged_source_for_bible(bible),
                    allow_scoring=language_code == 'EN',
                    language_code=request.LANGUAGE_CODE,
                )
            except Exception:
                logger.exception('Reverse word study failed for bible=%s', bible_id)
                word_study = {'candidates': [], 'error': 'Original-word analysis is unavailable right now.'}
        return JsonResponse({
            'query': query,
            'bible_id': bible_id,
            'bible_display_name': display_name,
            'limit': limit,
            'offset': offset,
            'sort': sort,
            'fuzziness': fuzziness,
            'range': search_range,
            'total': total,
            'verse_count': verse_count,
            'page': page,
            'page_count': page_count,
            'pages': pages,
            'results': results,
            'word_study': word_study,
        })

    def complete_word_search(self, request, bible, query, limit, sort, fuzziness, search_range, original_language):
        cache_data = json.dumps([bible.id, query, sort, fuzziness, search_range, original_language, request.LANGUAGE_CODE])
        key = 'bible_study:complete-search:v5:' + hashlib.sha256(cache_data.encode()).hexdigest()
        cached = None if getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False) else cache.get(key)
        if cached is not None:
            return JsonResponse(dict(cached, limit=limit, results=cached['all_results'][:limit]))
        try:
            results = []
            seen = set()
            api_offset = 0
            previous_seen = set()
            while True:
                payload = _api_bible_search_payload(
                    bible.id, query, 100, api_offset, sort, fuzziness, search_range,
                    request=request, bible=bible,
                )
                data = payload.get('data', {})
                batch = data.get('verses', [])
                for item in batch:
                    if item.get('id') not in seen:
                        seen.add(item.get('id'))
                        results.append({field: item.get(field, '') for field in ('id', 'reference', 'text')})
                if len(batch) < 100:
                    break
                if api_offset and not any(item.get('id') not in previous_seen for item in batch):
                    raise ValueError('Bible search returned a repeated page.')
                previous_seen = set(seen)
                api_offset += len(batch)
            study = search_result_word_study(_word_study_results(results, original_language), query, tagged_source=_tagged_source_for_bible(bible),
                                             allow_scoring=str(bible.language).lower().startswith('en'),
                                             language_code=request.LANGUAGE_CODE)
            response = {
                'query': query, 'bible_id': bible.id, 'bible_display_name': _bible_dropdown_label(bible),
                'all_results': results, 'results': results[:limit], 'limit': limit,
                'word_study': study, 'total': len(results), 'verse_count': len(results),
            }
            cache.set(key, response, BIBLE_SEARCH_CACHE_TIMEOUT)
            return JsonResponse(response)
        except BibleApiRateLimitExceeded as ex:
            return JsonResponse({'error': ex.message}, status=429)
        except Exception:
            logger.exception('Complete reverse word search failed for bible=%s', bible.id)
            return JsonResponse({'error': 'Complete original-word search is unavailable right now.'}, status=502)

    def strongs_search(self, request, bible, query, mode, limit, offset, sort, search_range):
        try:
            original_language = str(request.GET.get('original_language', 'hebrew'))
            prefix = {'hebrew': 'H', 'greek': 'G', 'both': ''}[original_language]
            versification = 'kjv' if _tagged_source_for_bible(bible) else 'nrsv'
            if search_range:
                self.reference_in_scope('Gen.1:1', search_range)
            if mode == 'ground':
                if not re.fullmatch(r'[HGhg]\d+', query):
                    return JsonResponse({'error': 'Invalid Strong\'s number.'}, status=400)
                return JsonResponse({'references': ground_text_occurrences(query)})
            if mode == 'detail':
                if not re.fullmatch(r'[HGhg]\d+[A-Za-z]*', query):
                    return JsonResponse({'error': 'Invalid Strong\'s number.'}, status=400)
                occurrence_keys = ('book', 'chapter', 'verse', 'word_index')
                if any(key in request.GET for key in occurrence_keys):
                    book = request.GET.get('book')
                    if book not in _VALID_BOOK_NAMES or not all(key in request.GET for key in occurrence_keys):
                        return JsonResponse({'error': 'Invalid original word occurrence.'}, status=400)
                    chapter, verse, word_index = (int(request.GET[key]) for key in occurrence_keys[1:])
                    if chapter < 1 or verse < 1 or word_index < 0:
                        return JsonResponse({'error': 'Invalid original word occurrence.'}, status=400)
                    return JsonResponse({'detail': strongs_occurrence_word_detail(
                        query, book, chapter, verse, word_index,
                        language_code=request.LANGUAGE_CODE,
                    )})
                return JsonResponse({'detail': strongs_word_detail(query, request.LANGUAGE_CODE)})
            if mode == 'lexicon':
                query_language = request.GET.get('query_language', 'en')
                if query_language not in {'en', 'nl'}:
                    return JsonResponse({'error': 'Invalid query language.'}, status=400)
                search_query = query
                if (query_language == 'nl' and not re.fullmatch(r'[HGhg]0*\d+', query)
                        and not re.search(r'[\u0590-\u05ff\u0370-\u03ff\u1f00-\u1fff]', query)):
                    search_query = _sefaria_search_query(query, 'nl')
                candidates = search_strongs_dictionary(query, request.LANGUAGE_CODE)
                if search_query != query:
                    by_code = {item['strongs_number']: dict(item) for item in candidates}
                    for item in search_strongs_dictionary(search_query, request.LANGUAGE_CODE):
                        code = item['strongs_number']
                        if code not in by_code:
                            by_code[code] = item
                        else:
                            by_code[code]['source_strongs_numbers'] = list(dict.fromkeys(
                                by_code[code].get('source_strongs_numbers', []) + item.get('source_strongs_numbers', [])
                            ))
                    candidates = sorted(by_code.values(), key=lambda item: (
                        item['strongs_number'][0], int(item['strongs_number'][1:])
                    ))
                candidates = [item for item in candidates if item['strongs_number'].startswith(prefix)]
                if search_range and request.GET.get('study_scope') != 'all':
                    candidates = [item for item in candidates
                                  if any(self.reference_in_scope(ref, search_range)
                                         for code in item.get('source_strongs_numbers', [item['strongs_number']])
                                         for ref in strongs_occurrence_references(code, versification))]
                if request.GET.get('study_scope') != 'all':
                    return JsonResponse({
                        'mode': 'lexicon', 'query': query, 'total': len(candidates),
                        'search_query': search_query, 'query_translated': search_query != query,
                        'candidates': candidates[offset:offset + limit],
                        'word_study': {'candidates': candidates[offset:offset + limit], 'dictionary': True},
                        'page': offset // limit + 1,
                        'page_count': max(1, (len(candidates) + limit - 1) // limit),
                        'offset': offset, 'limit': limit,
                    })
                codes = [item['strongs_number'] for item in candidates]
                if 'selected_strongs' in request.GET:
                    selected = request.GET['selected_strongs'].split(',') if request.GET['selected_strongs'] else []
                    if not set(selected).issubset(codes):
                        return JsonResponse({'error': 'Invalid original-word selection.'}, status=400)
                    codes = selected
                else:
                    codes = codes[:1]
            else:
                if not re.fullmatch(r'[HGhg]\d+', query):
                    return JsonResponse({'error': 'Invalid Strong\'s number.'}, status=400)
                if not query.upper().startswith(prefix):
                    return JsonResponse({'error': 'Strong\'s number does not match the selected original language.'}, status=400)
                codes = [query.upper()]
                candidates = []
            source_codes = [
                source for item in candidates if item['strongs_number'] in codes
                for source in item.get('source_strongs_numbers', [item['strongs_number']])
            ] if mode == 'lexicon' else codes
            references = list(dict.fromkeys(ref for code in source_codes for ref in strongs_occurrence_references(code, versification)))
            references.sort(key=lambda ref: self.occurrence_sort_key(ref))
            references = [ref for ref in references
                          if not search_range or self.reference_in_scope(ref, search_range)]
            if sort == 'reverse-canonical':
                references = list(reversed(references))
            batch_offset = 0
            batch_size = limit
            batched = 'batch_offset' in request.GET or 'batch_size' in request.GET
            if batched:
                try:
                    batch_offset = int(request.GET.get('batch_offset', '0'))
                    batch_size = int(request.GET.get('batch_size', str(limit)))
                except ValueError:
                    return JsonResponse({'error': 'Invalid occurrence batch.'}, status=400)
                if batch_offset < 0 or batch_offset >= limit or batch_size < 1 or batch_size > limit:
                    return JsonResponse({'error': 'Invalid occurrence batch.'}, status=400)
            results = []
            verse_sources = {}
            try:
                for reference in references[offset + batch_offset:offset + min(limit, batch_offset + batch_size)]:
                    parsed = self.parse_step_reference(reference)
                    if not parsed:
                        raise ValueError('Invalid concordance reference.')
                    book, chapter, verse = parsed
                    hebrew_refs = english_hebrew_references(book, chapter, verse) if book in _OT_BOOKS else ()
                    if book in _OT_BOOKS and not hebrew_refs:
                        return JsonResponse({'error': _('No Hebrew verse mapping is available for this passage.')}, status=502)
                    warnings = []
                    translation_refs = []
                    if hebrew_refs:
                        for hebrew_chapter, hebrew_verse in hebrew_refs:
                            sources, displayed, warning = _study_verse_references(bible, book, hebrew_chapter, hebrew_verse, 'hebrew')
                            warning = _public_study_warning(warning, sources)
                            for displayed_ref in displayed:
                                if displayed_ref not in translation_refs:
                                    translation_refs.append(displayed_ref)
                            if warning and warning not in warnings:
                                warnings.append(warning)
                    key_version = 'v4:hebrew-occurrence' if hebrew_refs else 'v1'
                    key = f'bible_study:{key_version}:{bible.id}:{book}:{chapter}:{verse}'
                    text = None if getattr(settings, 'DISABLE_CACHE_FOR_DEBUG', False) else cache.get(key)
                    source = 'cache'
                    if text is None:
                        sources_available = True
                        if hebrew_refs:
                            texts = []
                            sources_available = False
                            for hebrew_chapter, hebrew_verse in hebrew_refs:
                                sources, _, _ = _study_verse_references(bible, book, hebrew_chapter, hebrew_verse, 'hebrew')
                                sources_available = sources_available or bool(sources)
                                for _source in sources:
                                    consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
                                passage = _study_verse_text(bible, book, hebrew_chapter, hebrew_verse, 'hebrew')
                                if passage and passage not in texts:
                                    texts.append(passage)
                            text = '\n'.join(texts)
                        else:
                            consume_bible_api_quota(request, bible, BibleTranslationUsageDaily.ENDPOINT_VERSES_API)
                            text = bible.verses(BibleLibBibleBooks[book], chapter, verse, chapter, verse)
                        source = 'api'
                        if not text and (not warnings or sources_available):
                            return JsonResponse({'error': 'An occurrence verse is unavailable in this translation.'}, status=502)
                        if text:
                            cache.set(key, text, VERSE_CACHE_TIMEOUT)
                    verse_sources[reference] = source
                    code = list(_API_BIBLE_BOOK_ORDER)[list(_CANONICAL_CHAPTER_COUNTS).index(book)]
                    results.append({
                        'id': f'{code}.{chapter}.{verse}', 'reference': reference,
                        'text': re.sub(r'<[^>]+>', '', str(text)),
                        'warning': ' '.join(warnings),
                        'hebrew_reference': ', '.join(f'{code}.{c}:{v}' for c, v in hebrew_refs),
                        'translation_reference': ', '.join(f'{c}:{v}' for c, v in translation_refs),
                    })
            finally:
                _record_bible_usage_for_sources(
                    request=request, bible=bible, verse_sources=verse_sources,
                    endpoint=BibleTranslationUsageDaily.ENDPOINT_VERSES_API,
                )
            total = len(references)
            page_count = max(1, (total + limit - 1) // limit)
            page = offset // limit + 1
            pages = [
                {'page': number, 'offset': (number - 1) * limit, 'current': number == page,
                 'range_label': self.occurrence_range_label(references[(number - 1) * limit:number * limit])}
                for number in range(1, page_count + 1)
            ]
            response = {
                'mode': 'strongs', 'query': query, 'bible_display_name': _bible_dropdown_label(bible),
                'results': results, 'total': total, 'verse_count': total, 'page': page,
                'page_count': page_count, 'pages': pages, 'limit': limit, 'offset': offset,
                'word_study': {'candidates': candidates, 'dictionary': True} if mode == 'lexicon' else None,
                'selected_strongs': codes,
            }
            if batched:
                next_offset = batch_offset + len(results)
                response['next_batch_offset'] = next_offset if (
                    len(results) and next_offset < limit and offset + next_offset < total
                ) else None
            return JsonResponse(response)
        except ValueError as ex:
            return JsonResponse({'error': str(ex)}, status=400)
        except BibleApiRateLimitExceeded as ex:
            return JsonResponse({'error': ex.message}, status=429)
        except Exception:
            logger.exception('Strong\'s search failed for mode=%s', mode)
            return JsonResponse({'error': 'Strong\'s search is unavailable right now.'}, status=502)

    @staticmethod
    def occurrence_sort_key(reference):
        book, chapter, verse = BibleStudySearchView.parse_step_reference(reference)
        return list(_CANONICAL_CHAPTER_COUNTS).index(book), chapter, verse

    @staticmethod
    def occurrence_range_label(references):
        if not references:
            return ''
        return references[0] if len(references) == 1 else f'{references[0]}–{references[-1]}'

    @staticmethod
    def parse_step_reference(reference):
        match = re.fullmatch(r'([^.]+)\.(\d+):(\d+)', reference)
        if not match:
            return None
        book = next((book for book in _CANONICAL_CHAPTER_COUNTS
                     if _stepbible_book_code(book).lower() == match[1].lower()), None)
        return (book, int(match[2]), int(match[3])) if book else None

    @classmethod
    def reference_in_scope(cls, reference, search_range):
        parsed = cls.parse_step_reference(reference)
        if not parsed:
            raise ValueError('Invalid concordance reference.')
        book, chapter, verse = parsed
        position = (list(_CANONICAL_CHAPTER_COUNTS).index(book), chapter, verse)
        matches = False
        for part in search_range.split(','):
            ends = part.split('-')
            if len(ends) > 2:
                raise ValueError('Invalid Bible book scope.')
            bounds = []
            for index, end in enumerate((ends[0], ends[-1])):
                match = re.fullmatch(r'([A-Z0-9]+)(?:\.(\d+)(?:\.(\d+))?)?', end)
                if not match or match[1] not in _API_BIBLE_BOOK_ORDER:
                    raise ValueError('Invalid Bible book scope.')
                default = 0 if index == 0 else 1000000
                bounds.append((_API_BIBLE_BOOK_ORDER[match[1]],
                               int(match[2]) if match[2] else default,
                               int(match[3]) if match[3] else default))
            if bounds[0] > bounds[1]:
                raise ValueError('Invalid Bible book scope.')
            if bounds[0] <= position <= bounds[1]:
                matches = True
        return matches


class BibleStudyChapterMetaView(View):
    """AJAX endpoint: returns the max verse number available for a chapter."""

    def get(self, request):
        book_name = str(request.GET.get('book', '')).strip()
        chapter = _safe_int(request.GET.get('chapter'), 1)
        bible_id = str(request.GET.get('bible_id', '')).strip()

        if book_name not in _VALID_BOOK_NAMES:
            return JsonResponse({'error': 'Invalid book'}, status=400)

        all_bibles = BibleTranslation().all_in_supported_languages()
        enabled_bibles = filter_visible_bibles_for_request(request, all_bibles)

        if bible_id:
            if not is_bible_id_visible_for_request(request, bible_id):
                return JsonResponse({'error': 'Bible not available'}, status=403)
            bible = BibleTranslation().get(bible_id)
        else:
            default_bible = UserPreferences(request.session).bible
            default_id = getattr(default_bible, 'id', '') if default_bible else ''
            visible_by_id = {b.id: b for b in enabled_bibles}
            bible = visible_by_id.get(default_id)
            if not bible and enabled_bibles:
                bible = enabled_bibles[0]

        if not bible:
            return JsonResponse({'error': 'Bible not found'}, status=404)

        max_verse = _chapter_max_verse_for_bible(bible, book_name, chapter)
        if book_name in _OT_BOOKS and request.GET.get('reference_system') == 'hebrew':
            max_verse = max((verse for source_chapter, verse in _hebrew_verse_index(book_name)[0] if source_chapter == chapter), default=0)
        return JsonResponse({
            'book': book_name,
            'chapter': chapter,
            'bible_id': getattr(bible, 'id', ''),
            'max_verse': max_verse,
        })


def _compact_original_references(verses):
    references = []
    references_index = {}

    def intern(items):
        key = tuple(items)
        if key not in references_index:
            references_index[key] = len(references)
            references.append(items)
        return references_index[key]

    def compact(value):
        if isinstance(value, list):
            return [compact(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if (key == 'references' and isinstance(item, list) and len(item) >= 10
                    and all(isinstance(reference, str) for reference in item)):
                result[key] = {'$refs': intern(item)}
            elif (key == 'reference_groups' and isinstance(item, list) and len(item) >= 4
                  and all(isinstance(group, list) and all(isinstance(ref, str) for ref in group)
                          for group in item)):
                result[key] = {
                    '$refs': intern([ref for group in item for ref in group]),
                    'groups': [len(group) for group in item],
                }
            else:
                result[key] = compact(item)
        return result

    return {'verses': compact(verses), 'reference_lists': references}


class BibleStudyOriginalTextView(View):
    """AJAX endpoint: returns original-language verses with candidate Strongs lookups."""

    def post(self, request):
        book_name = str(request.POST.get('book', '')).strip()
        chapter = _safe_int(request.POST.get('chapter'), 1)
        start_verse = _safe_int(request.POST.get('start_verse'), 1)
        end_verse = _safe_int(request.POST.get('end_verse'), start_verse)
        end_verse = max(start_verse, end_verse)

        # Original-language text is served from local data; allow whole chapters.
        max_verses = chapter_verse_cap()
        end_verse = min(end_verse, start_verse + max_verses - 1)

        if book_name not in _VALID_BOOK_NAMES:
            return JsonResponse({'error': 'Invalid book'}, status=400)

        preview = request.POST.get('preview') == '1'
        reference_system = 'hebrew' if request.POST.get('reference_system') == 'hebrew' else 'english'
        verses = {}
        for verse in range(start_verse, end_verse + 1):
            if preview:
                verses[str(verse)] = original_text_preview_payload(
                    book_name, chapter, verse, reference_system=reference_system,
                )
            else:
                verses[str(verse)] = localized_original_text_payload(
                    book_name, chapter, verse, getattr(request, 'LANGUAGE_CODE', 'en'),
                    reference_system=reference_system,
                )

        if preview:
            return JsonResponse({'verses': verses})
        payload = _compact_original_references(verses) if request.POST.get('compact_references') == '1' else {'verses': verses}
        if request.POST.get('include_reference_metadata') == '1':
            payload['dutch_to_hebrew'] = _study_reference_metadata()['dutch_to_hebrew']
        return JsonResponse(payload)


class BibleStudyWordAlignmentView(View):
    """AJAX endpoint: maps the words of a translated verse onto original-language word indexes."""

    MAX_VERSE_TEXT_LENGTH = 4000

    def post(self, request):
        book_name = str(request.POST.get('book', '')).strip()
        chapter = _safe_int(request.POST.get('chapter'), 1)
        bible_id = str(request.POST.get('bible_id', '')).strip()

        if book_name not in _VALID_BOOK_NAMES:
            return JsonResponse({'error': 'Invalid book'}, status=400)

        if not is_bible_id_visible_for_request(request, bible_id):
            return JsonResponse({'error': 'Bible not available'}, status=403)

        bible = BibleTranslation().get(bible_id)
        if not bible:
            return JsonResponse({'error': 'Bible not found'}, status=404)

        tagged_source = _tagged_source_for_bible(bible)
        bible_language = str(getattr(bible, 'language', '') or '').strip().lower()[:2]
        is_english = bible_language == 'en'
        marker_code = str(request.POST.get('mark_strongs', '')).strip()
        if marker_code and not re.fullmatch(r'[HGhg]\d+[A-Za-z]*', marker_code):
            return JsonResponse({'error': 'Invalid Strong\'s number.'}, status=400)
        marker_source = ''
        if marker_code:
            if isinstance(bible, LocalOpenVertalingBible) and bible.id == 'openvertaling':
                marker_source = 'openvertaling'
            elif isinstance(bible, LocalStatenvertalingBible):
                marker_source = 'svv'
            elif is_english and tagged_source == 'kjv':
                marker_source = 'kjv'
            elif bible_language in {'nl', 'en'}:
                marker_source = 'alignment'
        if (marker_code and not marker_source) or (not marker_code and not tagged_source and not is_english):
            return JsonResponse({'verses': {}, 'supported': False})

        try:
            requested_verses = json.loads(str(request.POST.get('verses', '') or '{}'))
        except ValueError:
            return JsonResponse({'error': 'Invalid verses payload'}, status=400)

        if not isinstance(requested_verses, dict):
            return JsonResponse({'error': 'Invalid verses payload'}, status=400)

        # Alignment works on locally available data; allow whole chapters.
        max_verses = chapter_verse_cap()
        alignments = {}
        for verse_key, verse_text in list(requested_verses.items())[:max_verses]:
            try:
                verse_number = int(str(verse_key).strip())
            except (TypeError, ValueError):
                continue
            if verse_number < 1:
                continue
            text = str(verse_text or '')[:self.MAX_VERSE_TEXT_LENGTH]
            try:
                reference_system = 'hebrew' if request.POST.get('reference_system') == 'hebrew' else 'english'
                if marker_code:
                    sources, _displayed, warning = _study_verse_references(
                        bible, book_name, chapter, verse_number, reference_system,
                    )
                    if len(sources) == 1 and not warning and len(str(verse_text or '')) <= self.MAX_VERSE_TEXT_LENGTH:
                        alignments[str(verse_number)] = {
                            'tokens': translation_strongs_marker_tokens(
                                book_name, chapter, verse_number, text, marker_code, marker_source, sources[0],
                                reference_system=reference_system, tagged_source=tagged_source,
                                anchor_language=bible_language,
                            ),
                        }
                    continue
                if reference_system == 'hebrew':
                    sources, _displayed, warning = _study_verse_references(
                        bible, book_name, chapter, verse_number, reference_system,
                    )
                    if not sources:
                        alignments[str(verse_number)] = {
                            'tokens': [], 'aligned_count': 0, 'method': '', 'warning': warning,
                        }
                        continue
                openvertaling_reference = None
                if (isinstance(bible, LocalOpenVertalingBible) and bible.id == 'openvertaling'
                        and (reference_system == 'hebrew' or book_name not in _OT_BOOKS)):
                    if reference_system != 'hebrew':
                        sources, _displayed, warning = _study_verse_references(
                            bible, book_name, chapter, verse_number, reference_system,
                        )
                    if len(sources) == 1 and not warning:
                        openvertaling_reference = sources[0]
                alignments[str(verse_number)] = english_alignment_payload(
                    book_name, chapter, verse_number, text,
                    tagged_source=tagged_source,
                    allow_scoring=is_english,
                    reference_system=reference_system,
                    openvertaling_reference=openvertaling_reference,
                    anchor_language='en' if is_english else 'nl',
                )
            except Exception:
                logger.exception(
                    'Bible Study word alignment failed for %s %s:%s', book_name, chapter, verse_number
                )

        return JsonResponse({'verses': alignments, 'supported': True})
