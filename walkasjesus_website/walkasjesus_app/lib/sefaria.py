import hashlib
import logging
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from urllib.parse import quote

import requests
from django.core.cache import cache
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)
_BASE_URL = 'https://www.sefaria.org'
_HEBREW_WORD = re.compile(r'^[\u0591-\u05c7\u05d0-\u05ea]{1,40}$')
_SLUG = re.compile(r'^[\w()\u0591-\u05c7-]{1,180}$', re.UNICODE)
_REUSABLE_LICENSES = ('Public Domain', 'CC0')


class SefariaResponseError(requests.RequestException):
    pass


def _consonants(value):
    return ''.join(char for char in unicodedata.normalize('NFD', value) if '\u05d0' <= char <= '\u05ea')


class _ItalicText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.link_depth = 0
        self.current = ''
        self.parts = []

    def _finish(self):
        text = ' '.join(self.current.split()).strip(' ;,.')
        if len(text) > 2 and text not in self.parts:
            self.parts.append(text[:120])
        self.current = ''

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self._finish()
            self.link_depth += 1
        if tag in ('i', 'em'):
            self.depth += 1

    def handle_endtag(self, tag):
        if tag in ('i', 'em') and self.depth:
            self.depth -= 1
        if tag == 'a' and self.link_depth:
            self.link_depth -= 1

    def handle_data(self, data):
        if self.link_depth:
            return
        if self.depth or (self.current and re.fullmatch(r'[\s;:,.()—–-]*', data)):
            self.current += data
        else:
            self._finish()

    def close(self):
        super().close()
        self._finish()


def _get_json(path, params=None):
    response = requests.get(_BASE_URL + path, params=params, timeout=6)
    response.raise_for_status()
    return response.json()


def _topic_index():
    key = 'bible_study:sefaria:topic-index:v1'
    cached = cache.get(key)
    if cached is not None:
        return cached
    topics = _get_json('/api/topics', {'limit': '0', 'minify': '1'})
    if not isinstance(topics, list):
        raise SefariaResponseError('Invalid Sefaria topic index')
    result = []
    for topic in topics:
        if not isinstance(topic, dict) or not _SLUG.fullmatch(str(topic.get('slug') or '')):
            raise SefariaResponseError('Invalid Sefaria topic index entry')
        title = topic.get('primaryTitle') or {}
        names = [str(title.get('en') or ''), str(title.get('he') or '')]
        names.extend(str(item.get('text') or '') for item in topic.get('titles', [])
                     if isinstance(item, dict))
        result.append({'slug': topic['slug'], 'title': names[0],
                       'hebrew_title': names[1], 'names': names})
    cache.set(key, result, 60 * 60 * 24)
    return result


def detail_jewish_keywords(title, passage):
    """Match Sefaria's own English topic aliases, favouring the detail title."""
    key = 'bible_study:sefaria:detail-keywords:v8:' + hashlib.sha256(
        (title + '\n' + passage).encode('utf-8')
    ).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    stopwords = set(
        'a an and are as at be been being but by do for from had has have he her him his '
        'i if in into is it its me my no not of on or our said saith saying shall she '
        'should so that the their them then there these they this those thou thy to '
        'unto us was we were what when which who will with ye you your '
        'all also any each every many more much one other others some such '
        'thing things matter matters importance because hath am manner written'.split()
    )
    forms = {
        'belief': 'believe', 'believing': 'believe', 'believed': 'believe',
        'forgave': 'forgive', 'forgiven': 'forgive', 'forgiving': 'forgive', 'forgiveness': 'forgive',
        'obedience': 'obey', 'prayer': 'pray', 'praying': 'pray', 'prayed': 'pray',
        'repentance': 'repent', 'repenting': 'repent', 'repented': 'repent', 'righteousness': 'righteous',
        'godly': 'god', 'yoked': 'yoke', 'yoking': 'yoke',
        'judgment': 'judge', 'judgement': 'judge', 'judging': 'judge', 'judged': 'judge',
        'honour': 'honor', 'neighbour': 'neighbor',
    }

    def tokens(text):
        words = []
        for word in re.findall(r'[a-z]+', text.casefold()):
            if word in stopwords:
                continue
            if word.endswith('s') and len(word) > 4 and not word.endswith(('ss', 'ness', 'us', 'is')):
                word = word[:-1]
            if word.endswith('eth') and len(word) > 5:
                word = word[:-3]
            word = forms.get(word, word)
            words.append(word)
        return words

    title_words = ' ' + ' '.join(tokens(title)) + ' '
    # These KJV idioms describe timing/proximity, not the topics Time or Hands.
    passage = re.sub(r'\b(?:from that time|at hand)\b', ' ', passage, flags=re.IGNORECASE)
    # KJV "conversation" means conduct, not a speech or a discussion.
    passage = re.sub(r'\bconversation\b', 'conduct', passage, flags=re.IGNORECASE)
    passage_words = ' ' + ' '.join(
        word for word in tokens(passage) if word not in {'jesus', 'christ', 'messiah'}
    ) + ' '
    candidates = []
    for topic in _topic_index():
        title_match = passage_match = 0
        title_position = len(title_words)
        title_phrase = passage_phrase = ''
        partial_query = ''
        for name in topic['names']:
            # Skip non-Latin aliases instead of matching their Latin fragments.
            if not re.fullmatch(r"[A-Za-z\s'’(),#-]+", name):
                continue
            parts = tokens(name)
            if not parts or any(len(part) < 3 for part in parts):
                continue
            phrase = ' ' + ' '.join(parts) + ' '
            if phrase in title_words:
                position = title_words.index(phrase)
                if len(parts) > title_match or partial_query:
                    title_match, title_position = len(parts), position
                    title_phrase = phrase
                    partial_query = ''
                elif len(parts) == title_match:
                    if position < title_position:
                        title_position, title_phrase = position, phrase
            elif not title_match and len(parts) > 1 and parts[0] not in {
                'jewish', 'jews', 'rabbi', 'rabbis', 'law', 'laws', 'book', 'books', 'ten', 'day', 'days',
            }:
                head = ' ' + parts[0] + ' '
                if head in title_words:
                    title_match, title_position, title_phrase = 1, title_words.index(head), head
                    partial_query = parts[0].capitalize()
            if phrase in passage_words:
                if len(parts) > passage_match:
                    passage_match, passage_phrase = len(parts), phrase
        if title_match or passage_match:
            query = partial_query or re.sub(r'\s*\([^)]*\)', '', topic['title']).strip()
            if not 2 <= len(query) <= 120:
                continue
            candidates.append((
                (0 if query.casefold() in {'god', 'lord'}
                 or (title_phrase or passage_phrase).strip() in {'god', 'lord'}
                 else 2 if title_match else 1,
                 title_match, -title_position, 0, passage_match, -len(query)),
                {
                    'title': partial_query or topic['title'], 'query': query, 'slug': topic['slug'],
                    'source': 'both' if title_match and passage_match else 'title' if title_match else 'primary',
                },
                title_phrase or passage_phrase,
            ))
    concepts = {
        'aspire': 'Striving', 'aspiring': 'Striving', 'aspiration': 'Striving', 'striving': 'Striving',
        'perfect': 'Perfection', 'perfection': 'Perfection',
        'holiness': 'Holiness', 'holy': 'Holy',
        'conduct': 'Conduct', 'called': 'Called', 'calling': 'Called',
        'sanctify': 'Sanctification', 'sanctification': 'Sanctification',
    }
    for word, query in concepts.items():
        phrase = ' ' + word + ' '
        in_title, in_passage = phrase in title_words, phrase in passage_words
        if in_title or in_passage:
            candidates.append((
                (2 if in_title else 1, int(in_title),
                 -title_words.index(phrase) if in_title else -len(title_words),
                 1, int(in_passage), -len(query)),
                {
                    'title': query, 'query': query, 'slug': '',
                    'source': 'both' if in_title and in_passage else 'title' if in_title else 'primary',
                },
                phrase,
            ))
    candidates.sort(key=lambda item: item[0], reverse=True)
    result = []
    queries = set()
    phrases = set()
    for _, candidate, phrase in candidates:
        if candidate['query'].casefold() not in queries and phrase not in phrases:
            queries.add(candidate['query'].casefold())
            phrases.add(phrase)
            candidate['dictionary_query'] = candidate['query']
            if candidate['slug'] and candidate['query'].casefold() != phrase.strip():
                source = passage if candidate['source'] == 'primary' else title
                pairs = [(token, word) for word in re.findall(r'[a-z]+', source.casefold())
                         for token in tokens(word)]
                parts = phrase.split()
                for index in range(len(pairs) - len(parts) + 1):
                    match = pairs[index:index + len(parts)]
                    if [item[0] for item in match] == parts:
                        original_phrase = ' '.join(item[1] for item in match).capitalize()
                        if 2 <= len(original_phrase) <= 120:
                            candidate['dictionary_query'] = original_phrase
                        break
            result.append(candidate)
        if len(result) == 6:
            break
    cache.set(key, result, 86400)
    return result


def _dictionary(lemma):
    entries = _get_json('/api/words/' + quote(lemma, safe=''), {'never_split': '1'})
    if not isinstance(entries, list):
        raise ValueError('Invalid Sefaria dictionary response')
    result = []
    for entry in entries:
        if (not isinstance(entry, dict) or entry.get('parent_lexicon') != 'Jastrow Dictionary'
                or (entry.get('parent_lexicon_details') or {}).get('version_title') != 'London, Luzac, 1903'):
            continue
        headword = str(entry.get('headword') or '')
        if _consonants(headword) != _consonants(lemma):
            continue
        parser = _ItalicText()
        for sense in (entry.get('content') or {}).get('senses', []):
            if isinstance(sense, dict):
                parser.feed(str(sense.get('definition') or ''))
                parser.close()
        if not parser.parts:
            continue
        refs = entry.get('refs') or []
        result.append({
            'headword': headword,
            'meanings': parser.parts[:5],
            'references': [ref for ref in refs if isinstance(ref, str)][:3],
            'url': _BASE_URL + '/Jastrow,_' + quote(headword.replace(' ', '_'), safe=''),
        })
        if len(result) == 2:
            break
    return result


def _topic_excerpt(refs):
    for item in refs[:3]:
        if not isinstance(item, dict) or item.get('is_sheet'):
            continue
        ref = item.get('ref')
        if not isinstance(ref, str) or not ref or len(ref) > 160:
            continue
        path = '/api/texts/' + quote(ref, safe='')
        text = _get_json(path, {'context': '0', 'stripItags': '1'})
        if not isinstance(text, dict):
            raise SefariaResponseError('Invalid Sefaria source response')
        versions = text.get('versions') or []
        for version in versions:
            if (not isinstance(version, dict) or version.get('license') not in _REUSABLE_LICENSES
                    or version.get('language') != 'en' or version.get('actualLanguage', 'en') != 'en'
                    or not version.get('versionTitle')):
                continue
            title = version['versionTitle']
            if text.get('license') != version['license'] or text.get('versionTitle') != title:
                text = _get_json(path, {'context': '0', 'stripItags': '1', 'ven': title})
            if not isinstance(text, dict) or text.get('license') != version['license'] or text.get('versionTitle') != title:
                raise SefariaResponseError('Sefaria source version does not match its license')
            def flatten(value):
                if isinstance(value, str):
                    return value
                if isinstance(value, list):
                    return ' '.join(flatten(part) for part in value)
                raise SefariaResponseError('Invalid Sefaria source text')
            content = ' '.join(unescape(strip_tags(flatten(text.get('text')))).split())
            if content:
                excerpt = content if len(content) <= 600 else content[:600].rsplit(' ', 1)[0] + '…'
                return {'ref': ref, 'version': title, 'text': excerpt, 'license': version['license'],
                        'url': _BASE_URL + '/' + quote(ref.replace(' ', '_'), safe='') +
                               '?ven=' + quote(title, safe='')}
    return None


def _curated_topic(slug):
    key = 'bible_study:sefaria:curated-topic:v1:' + hashlib.sha256(slug.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    topic = _get_json('/api/topics/' + quote(slug, safe=''), {'with_refs': '1'})
    if not isinstance(topic, dict) or topic.get('slug') != slug:
        raise SefariaResponseError('Invalid Sefaria topic response')
    refs = topic.get('refs')
    if not isinstance(refs, list):
        raise SefariaResponseError('Invalid Sefaria topic references')
    curated = []
    for item in refs:
        if not isinstance(item, dict) or item.get('is_sheet'):
            continue
        ref = item.get('ref')
        description = (item.get('descriptions') or {}).get('en') or {}
        if (isinstance(ref, str) and 0 < len(ref) <= 160
                and ((item.get('order') or {}).get('curatedPrimacy') or {}).get('en')
                and isinstance(description.get('title'), str)
                and description['title'].strip()):
            curated.append({'ref': ref, 'title': description['title'].strip()})
    title = topic.get('primaryTitle') or {}
    result = {'slug': slug, 'title': str(title.get('en') or slug),
              'hebrew_title': str(title.get('he') or ''),
              'source_count': topic.get('numSources') or 0,
              'url': _BASE_URL + '/topics/' + quote(slug, safe=''), 'sources': curated}
    cache.set(key, result, 60 * 60 * 24)
    return result


def _topics(lemma, strong):
    name = _consonants(lemma)
    matches = _get_json('/api/name/' + quote(name, safe=''), {'type': 'Topic', 'limit': 10})
    if not isinstance(matches, dict) or not isinstance(matches.get('completion_objects'), list):
        raise ValueError('Invalid Sefaria topic search response')
    slugs = []
    for item in matches['completion_objects']:
        if (isinstance(item, dict) and item.get('type') == 'Topic'
                and _consonants(str(item.get('title') or '')) == name):
            slug = str(item.get('key') or '')
            if _SLUG.fullmatch(slug) and slug not in slugs:
                slugs.append(slug)
    if not slugs:
        for topic in _topic_index():
            if any(_consonants(title) == name for title in topic['names'] if title):
                slugs.append(topic['slug'])
    if strong == 'H7725' and name == 'שוב' and 'teshuvah' not in slugs:
        slugs.append('teshuvah')
    topics = []
    for slug in slugs[:2]:
        topic = _curated_topic(slug)
        if not topic['sources']:
            continue
        topics.append({**topic, 'related': slug == 'teshuvah' and name == 'שוב'})
    return topics


def jewish_word_explanation(lemma, strong):
    lemma = unicodedata.normalize('NFC', lemma.strip())
    strong = strong.strip().upper()
    if not _HEBREW_WORD.fullmatch(lemma) or not _consonants(lemma) or not re.fullmatch(r'H\d{1,5}', strong):
        raise ValueError('Invalid Hebrew word or Strong number')
    strong = f'H{int(strong[1:])}'
    key = 'bible_study:sefaria:v5:' + hashlib.sha256(f'{lemma}:{strong}'.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    result = {'dictionary': [], 'topics': [], 'unavailable': []}
    for name, loader in (
        ('dictionary', lambda: _dictionary(lemma)),
        ('topics', lambda: _topics(lemma, strong)),
    ):
        try:
            result[name] = loader()
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            logger.exception('Sefaria %s lookup failed for %s', name, strong)
            result['unavailable'].append(name)
    if not result['unavailable']:
        cache.set(key, result, 60 * 60 * 24)
    return result


def _catalog_categories():
    key = 'bible_study:sefaria:catalog:v1'
    cached = cache.get(key)
    if cached is not None:
        return cached
    catalog = _get_json('/api/index/')
    if not isinstance(catalog, list):
        raise SefariaResponseError('Invalid Sefaria catalog')
    titles = {}

    def collect(items):
        for item in items:
            if not isinstance(item, dict):
                raise SefariaResponseError('Invalid Sefaria catalog entry')
            title = item.get('title')
            category = item.get('primary_category')
            if isinstance(title, str) and isinstance(category, str):
                titles[title] = category
            children = item.get('contents', [])
            if not isinstance(children, list):
                raise SefariaResponseError('Invalid Sefaria catalog contents')
            collect(children)

    collect(catalog)
    if not titles:
        raise SefariaResponseError('Empty Sefaria catalog')
    cache.set(key, titles, 60 * 60 * 24)
    return titles


def jewish_topic_sources(lemma, strong, slug):
    if not _SLUG.fullmatch(slug):
        raise ValueError('Invalid Sefaria topic')
    result = jewish_word_explanation(lemma, strong)
    if 'topics' in result['unavailable']:
        raise requests.RequestException('Sefaria topics unavailable')
    topic = next((item for item in result['topics'] if item['slug'] == slug), None)
    if not topic:
        raise ValueError('Topic does not match word')
    return _group_topic_sources(topic)


def _group_topic_sources(topic):
    slug = topic['slug']
    key = 'bible_study:sefaria:topic:v2:' + hashlib.sha256(slug.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    titles = _catalog_categories()
    grouped = {}
    for source in topic['sources']:
        # A book title can itself contain numbers; match complete catalog titles.
        matches = [title for title in titles if source['ref'] == title
                   or source['ref'].startswith((title + ' ', title + ','))]
        if not matches:
            resolved = _get_json('/api/name/' + quote(source['ref'], safe=''))
            if not isinstance(resolved, dict):
                raise SefariaResponseError('Invalid Sefaria reference response')
            book = resolved.get('index')
            if isinstance(book, str) and book in titles:
                matches = [book]
        if matches:
            category = titles[max(matches, key=len)]
            grouped.setdefault(category, []).append(source)
        else:
            raise SefariaResponseError('Sefaria source is missing from the catalog: ' + source['ref'])
    cache.set(key, grouped, 60 * 60 * 24)
    return grouped


def _cached_excerpt(ref):
    key = 'bible_study:sefaria:excerpt:v3:' + hashlib.sha256(ref.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached['excerpt']
    excerpt = _topic_excerpt([{'ref': ref}])
    cache.set(key, {'excerpt': excerpt}, 60 * 60 * 24)
    return excerpt


def jewish_category_sources(lemma, strong, slug, category):
    groups = jewish_topic_sources(lemma, strong, slug)
    return _category_sources(groups, category)


def _category_sources(groups, category):
    if category not in groups:
        raise ValueError('Invalid Sefaria category')
    sources = groups[category]
    with ThreadPoolExecutor(max_workers=4) as executor:
        excerpts = list(executor.map(_cached_excerpt, (item['ref'] for item in sources)))
    available = [source for source, excerpt in zip(sources, excerpts) if excerpt]
    return {'sources': available, 'external_sources': sources if not available else []}


def jewish_topic_excerpt(lemma, strong, slug, category, ref):
    groups = jewish_topic_sources(lemma, strong, slug)
    return _topic_reference_excerpt(groups, category, ref)


def _topic_reference_excerpt(groups, category, ref):
    if category not in groups:
        raise ValueError('Invalid Sefaria category')
    if not any(item['ref'] == ref for item in groups[category]):
        raise ValueError('Source does not match topic')
    return {'excerpt': _cached_excerpt(ref)}


def jewish_search_topic(slug, stage, category='', ref=''):
    if (stage not in ('topic', 'category', 'source') or not _SLUG.fullmatch(slug)
            or not any(topic['slug'] == slug for topic in _topic_index())):
        raise ValueError('Invalid Sefaria search topic')
    topic = _curated_topic(slug)
    notable = bool(topic['sources'])
    groups = _group_topic_sources(topic) if notable else {}
    if stage == 'topic':
        return {'has_notable_sources': notable,
                'url': topic['url'] + ('?tab=notable-sources' if notable else '?tab=sources'),
                'categories': [{'name': name, 'count': len(items)} for name, items in groups.items() if items]}
    if stage == 'category':
        return _category_sources(groups, category)
    return _topic_reference_excerpt(groups, category, ref)


def _search_topics(query):
    matches = []
    for topic in _topic_index():
        if any(query.casefold() in title.casefold() for title in topic['names'] if title):
            matches.append({key: value for key, value in topic.items() if key != 'names'})
        if len(matches) == 10:
            break
    return matches


def _related_topics(slug):
    key = 'bible_study:sefaria:related-topic:v1:' + hashlib.sha256(slug.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    topic = _get_json('/api/topics/' + quote(slug, safe=''), {
        'with_links': '1', 'annotate_links': '1', 'group_related': '1',
    })
    if not isinstance(topic, dict) or topic.get('slug') != slug or not isinstance(topic.get('links'), dict):
        raise SefariaResponseError('Invalid Sefaria related-topic response')
    group = topic['links'].get('related-to', {})
    if not isinstance(group, dict) or not isinstance(group.get('links', []), list):
        raise SefariaResponseError('Invalid Sefaria related-topic links')
    related = []
    seen = {slug}
    for item in group.get('links', []) if group.get('shouldDisplay') else []:
        if not isinstance(item, dict) or item.get('shouldDisplay') is False:
            continue
        target = item.get('topic')
        title = item.get('title') or {}
        if not isinstance(title, dict):
            raise SefariaResponseError('Invalid Sefaria related-topic title')
        name = title.get('en') or title.get('he')
        if (not isinstance(target, str) or not _SLUG.fullmatch(target) or target in seen
                or not isinstance(name, str) or not 2 <= len(name.strip()) <= 120):
            continue
        seen.add(target)
        related.append({'slug': target, 'title': name.strip(),
                        'hebrew_title': str(title.get('he') or '')})
    cache.set(key, related, 60 * 60 * 24)
    return related


def jewish_related_topics(query):
    query = query.strip()
    if not 2 <= len(query) <= 120:
        raise ValueError('Invalid Sefaria search')
    topics = _search_topics(query)
    with ThreadPoolExecutor(max_workers=4) as executor:
        groups = list(executor.map(_related_topics, (topic['slug'] for topic in topics)))
    related = {}
    for group in groups:
        for topic in group:
            related.setdefault(topic['slug'], topic)
    return list(related.values())


def jewish_source_search(query, offset=0):
    query = query.strip()
    if not 2 <= len(query) <= 120 or not 0 <= offset <= 200:
        raise ValueError('Invalid Sefaria search')
    key = 'bible_study:sefaria:search:v4:' + hashlib.sha256(f'{query}:{offset}'.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    response = requests.post(_BASE_URL + '/api/search-wrapper', json={
        'query': query, 'type': 'text', 'field': 'naive_lemmatizer',
        'size': 10, 'start': offset, 'slop': 10, 'sort_method': 'score',
        'sort_fields': ['pagesheetrank'],
    }, timeout=10)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get('timed_out'):
        raise SefariaResponseError('Sefaria search timed out or returned invalid data')
    hits = data.get('hits') or {}
    if not isinstance(hits.get('hits'), list):
        raise SefariaResponseError('Invalid Sefaria search results')
    total = hits.get('total')
    if isinstance(total, dict):
        total = total.get('value')
    if not isinstance(total, int):
        raise SefariaResponseError('Invalid Sefaria search total')
    sources = []
    seen = set()
    titles = _catalog_categories()
    for hit in hits['hits']:
        if not isinstance(hit, dict):
            raise SefariaResponseError('Invalid Sefaria search hit')
        metadata = hit.get('_source') or {}
        ref = metadata.get('ref')
        if not ref:
            identity = re.fullmatch(r'(.{1,160}?) \((.+) \[(en|he)\]\)', str(hit.get('_id') or ''))
            if not identity:
                raise SefariaResponseError('Invalid Sefaria search hit identifier')
            ref = identity[1]
        if not isinstance(ref, str) or not 0 < len(ref) <= 160:
            raise SefariaResponseError('Invalid Sefaria search reference')
        if ref in seen:
            continue
        seen.add(ref)
        matches = [title for title in titles if ref == title or ref.startswith((title + ' ', title + ','))]
        category = titles[max(matches, key=len)] if matches else 'Other'
        # Search highlights may use a restricted edition; only expose references here.
        sources.append({'ref': ref, 'category': category,
                        'url': _BASE_URL + '/' + quote(ref.replace(' ', '_'), safe='')})
    with ThreadPoolExecutor(max_workers=4) as executor:
        excerpts = list(executor.map(_cached_excerpt, (item['ref'] for item in sources)))
    for source, excerpt in zip(sources, excerpts):
        source['excerpt'] = excerpt
    topics = []
    term = None
    if offset == 0:
        topics = _search_topics(query)
        with ThreadPoolExecutor(max_workers=4) as executor:
            curated = list(executor.map(_curated_topic, (topic['slug'] for topic in topics)))
        topics = [{**topic, 'has_notable_sources': bool(detail['sources']),
                   'url': detail['url'] + ('?tab=notable-sources' if detail['sources'] else '?tab=sources')}
                  for topic, detail in zip(topics, curated)]
        term_name = query[0].upper() + query[1:]
        term_data = _get_json('/api/terms/' + quote(term_name, safe=''))
        if not isinstance(term_data, dict):
            raise SefariaResponseError('Invalid Sefaria term response')
        if not term_data.get('error'):
            term = {'name': str(term_data.get('name') or query),
                    'titles': [str(item['text']) for item in term_data.get('titles', [])
                               if isinstance(item, dict) and isinstance(item.get('text'), str)],
                    'ref': str(term_data.get('ref') or '')}
    result = {'sources': sources, 'topics': topics, 'term': term, 'total': total,
              'next_offset': offset + 10 if offset + 10 < total and offset < 200 else None}
    cache.set(key, result, 60 * 15)
    return result
