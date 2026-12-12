import logging

import requests
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views import View

from walkasjesus_app.lib.sefaria import SefariaResponseError, detail_jewish_keywords
from walkasjesus_app.lib.strongs_service import _tagged_book
from walkasjesus_app.models import Commandment, LawOfMessiah, LawOfMessiahBibleReference
from walkasjesus_app.models.law_of_messiah import _raw_model_text

logger = logging.getLogger(__name__)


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
            keywords = detail_jewish_keywords(_raw_model_text(detail, 'title'), passage)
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
