import logging
import re
from collections import Counter

import requests
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views import View

from walkasjesus_app.lib.sefaria import SefariaResponseError
from walkasjesus_app.lib.strongs_service import _ENGLISH_FUNCTION_WORDS, _english_stem, _tagged_book
from walkasjesus_app.models import Commandment, LawOfMessiah, LawOfMessiahBibleReference
from walkasjesus_app.models.law_of_messiah import _raw_model_text

logger = logging.getLogger(__name__)

_KEYWORD_STOPWORDS = _ENGLISH_FUNCTION_WORDS | set(
    'after again against also although another around before because between but can could each even ever had has hath have '
    'if let like may might must nor now only other others ourselves said saith same saying '
    'should some such than thee theirs themselves therefore these thing things thyself '
    'through under until what whatever whatsoever when where whether while whose whom whosoever why would yourselves yourself '
    'matter matters importance manner written get getting doing being done mayest shalt '
    'hast dost doth art thou wilt whatsoever wherein wherefore verily behold began begin say says saying'.split()
)
_KEYWORD_FORMS = {
    'aspire': 'striving', 'aspiring': 'striving', 'aspiration': 'striving',
    'perfect': 'perfection', 'holiness': 'holiness',
    'conversation': 'conduct', 'called': 'called', 'calling': 'called',
    'treating': 'treat', 'treated': 'treat',
    'neighbour': 'neighbor', 'honour': 'honor', 'yoked': 'yoke', 'yoking': 'yoke',
}


def detail_keywords(title, passage):
    """Suggest searchable English words from the title and local primary passage."""
    title = re.sub(r'\bwould\s+like\b', ' ', title, flags=re.IGNORECASE)
    passage = re.sub(r'\b(?:from that time|at hand)\b', ' ', passage, flags=re.IGNORECASE)

    def extract(text, primary=False):
        words = []
        text = re.sub(r"(?<=[A-Za-z])['\u2019]s\b", '', text)
        for word in re.findall(r'[a-z]+', text.casefold()):
            if primary and len(word) > 5 and word.endswith('eth'):
                word = word[:-3]
                if word.endswith('v'):
                    word += 'e'
            if (len(word) < 2 or len(word) > 120 or word in _KEYWORD_STOPWORDS
                    or (primary and word in {'jesus', 'christ', 'messiah'})):
                continue
            query = _KEYWORD_FORMS.get(word, word)
            stem = _english_stem(query)
            if len(stem) > 3 and stem.endswith('e'):
                stem = stem[:-1]
            words.append((query, stem))
        return words

    title_words = extract(title)
    passage_words = extract(passage, primary=True)
    title_stems = {stem for _, stem in title_words}
    passage_counts = Counter(stem for _, stem in passage_words)
    passage_stems = set(passage_counts)
    result = []
    seen = set()

    def add(query, stem, source):
        if stem in seen:
            return
        seen.add(stem)
        label = query.capitalize()
        result.append({'title': label, 'query': label, 'slug': '', 'source': source,
                       'dictionary_query': label})

    def priority(item):
        query = item[0]
        return (query in {'god', 'lord'}, query.endswith('ly') and query not in {'holy', 'family'})

    specific_title = [item for item in title_words if item[0] not in {'god', 'lord'}]
    generic_title = [item for item in title_words if item[0] in {'god', 'lord'}]
    for query, stem in sorted(specific_title, key=priority):
        if len(result) == 5 and passage_stems - title_stems:
            break
        if len(result) == 6:
            break
        add(query, stem, 'both' if stem in passage_stems else 'title')

    for query, stem in sorted(passage_words, key=lambda item: (
            priority(item), -passage_counts[item[1]])):
        if len(result) == 6:
            break
        add(query, stem, 'both' if stem in title_stems else 'primary')
    for query, stem in generic_title:
        if len(result) == 6:
            break
        add(query, stem, 'both' if stem in passage_stems else 'title')
    return result


def _primary_passage_text(reference):
    chapters = _tagged_book('kjv', reference.book)
    first_chapter = reference.begin_chapter
    last_chapter = reference.end_chapter or first_chapter
    if not chapters or first_chapter < 1 or last_chapter < first_chapter:
        raise SefariaResponseError('Local KJV primary passage is unavailable')
    words = []
    for chapter in range(first_chapter, last_chapter + 1):
        verses = chapters.get(str(chapter))
        if not verses:
            raise SefariaResponseError('Local KJV primary chapter is unavailable')
        first_verse = (reference.begin_verse or 1) if chapter == first_chapter else 1
        last_verse = (
            reference.end_verse or reference.begin_verse or max(map(int, verses))
            if chapter == last_chapter else max(map(int, verses))
        )
        if last_verse < first_verse:
            raise SefariaResponseError('Invalid primary passage range')
        for verse in range(first_verse, last_verse + 1):
            segments = verses.get(str(verse))
            if not segments:
                raise SefariaResponseError('Local KJV primary verse is unavailable')
            verse_words = []
            for segment in segments:
                if (
                    not isinstance(segment, list) or len(segment) != 2
                    or not isinstance(segment[1], list)
                    or not all(isinstance(word, str) for word in segment[1])
                ):
                    raise SefariaResponseError('Invalid local KJV primary verse')
                verse_words.extend(segment[1])
            if not any(word.strip() for word in verse_words):
                raise SefariaResponseError('Local KJV primary verse has no English text')
            words.extend(verse_words)
    return ' '.join(words)


class DetailJewishSourcesView(View):
    def get(self, request, commandment_id=None, law_id=None):
        if commandment_id is not None:
            detail = get_object_or_404(Commandment, pk=commandment_id)
            reference = detail.primarybiblereference_set.order_by('pk').first()
        else:
            detail = get_object_or_404(LawOfMessiah, pk=law_id)
            reference = detail.bible_reference_rows.filter(
                reference_type=LawOfMessiahBibleReference.TYPE_KEY_NT
            ).first()
            if reference is None:
                reference = detail.bible_reference_rows.filter(
                    reference_type=LawOfMessiahBibleReference.TYPE_KEY_OT
                ).first()
        try:
            passage = _primary_passage_text(reference) if reference else ''
            keywords = detail_keywords(_raw_model_text(detail, 'title'), passage)
        except (requests.RequestException, ValueError, TypeError) as error:
            logger.warning('Could not load Jewish source keywords for %s: %s', detail.pk, error)
            return JsonResponse({
                'error': _('Could not load Jewish source suggestions. Please try again.'),
            }, status=503)
        return JsonResponse({
            'keywords': [
                dict(keyword, translated_title=_(keyword['title']),
                     translated_dictionary_title=_(keyword['dictionary_query'])) for keyword in keywords
            ],
            'primary_reference': str(reference.display_reference()) if reference else '',
            'warning': '' if reference else _(
                'No primary Bible passage is available; suggestions use the title only.'
            ),
        })
