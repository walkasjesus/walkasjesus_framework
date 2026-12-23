import hashlib
import json
import logging
from urllib.parse import urljoin, urlsplit

from django.conf import settings
from django.db.models import Prefetch
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext
from django.utils.translation.trans_real import translation as get_catalog
from django.views.decorators.http import require_GET

from walkasjesus_app.models import Commandment, LawOfMessiahDrawing
from walkasjesus_app.media_image_utils import media_file_exists
from walkasjesus_app.models.law_of_messiah import _raw_model_text
from walkasjesus_app.views.detail_view import (
    _enforce_kids_only_media_types, _filter_grouped_media_by_audience, _group_shared_media_by_type,
)
from walkasjesus_app.views.mobile_bible import BOOK_NUMBERS, catalog_bibles, passage_texts


logger = logging.getLogger(__name__)


REFERENCE_RELATIONS = (
    ('primary', 'primarybiblereference_set'),
    ('direct', 'directbiblereference_set'),
    ('indirect', 'indirectbiblereference_set'),
    ('duplicate', 'duplicatebiblereference_set'),
    ('example', 'examplebiblereference_set'),
    ('study', 'studybiblereference_set'),
    ('otlaw', 'otlawbiblereference_set'),
    ('wisdom', 'wisdombiblereference_set'),
)


def _translated(source, language):
    with translation.override(language):
        text = gettext(source)
    fallback = language != 'en' and not bool(get_catalog(language)._catalog.get(source))
    return {'text': text, 'fallback': fallback}


def _reference_display(reference, language):
    with translation.override('en'):
        source_book = str(reference.get_book_display())
    with translation.override(language):
        text = reference.display_reference()
    return {'text': text, 'fallback': _translated(source_book, language)['fallback']}


def _media_url(value, base_url):
    if not value:
        return None
    url = urljoin(base_url, value.strip())
    parsed = urlsplit(url)
    return url if parsed.scheme in ('http', 'https') and parsed.netloc else None


def _permitted_drawing(item, languages):
    return (
        item.is_public and item.commandment_id is not None
        and item.media_type == LawOfMessiahDrawing.MEDIA_TYPE_DRAWING
        and (item.author or '').strip().casefold() == 'jenske visser'
        and (item.target_audience or 'any') in {'any', 'adults'}
        and (item.language or 'any').strip().lower() in {'any', 'unknown', *languages}
        and bool(item.img_url) and media_file_exists(item.img_url)
    )


@require_GET
def mobile_drawing(request, drawing_id):
    item = get_object_or_404(LawOfMessiahDrawing, pk=drawing_id)
    if not _permitted_drawing(item, {code for code, _name in settings.LANGUAGES}):
        raise Http404
    response = redirect(item.thumbnail_url())
    response['Cache-Control'] = 'no-store'
    return response


@require_GET
def mobile_catalog(request):
    languages = [code for code, _name in settings.LANGUAGES]
    media_queryset = LawOfMessiahDrawing.objects.filter(is_public=True).order_by('media_type', 'id')
    steps = list(
        Commandment.objects.order_by('id').prefetch_related(
            'question_set', *(relation for _kind, relation in REFERENCE_RELATIONS),
            Prefetch('shared_media_resources', queryset=media_queryset),
        )
    )
    if {step.pk for step in steps} != set(range(1, 78)):
        return JsonResponse({'detail': 'The website must contain exactly steps 1–77.'}, status=503)
    try:
        indexes = catalog_bibles()
    except (OSError, ValueError, KeyError, TypeError):
        logger.exception('Could not load mobile Bible data')
        return JsonResponse({'detail': 'Local Bible data is unavailable.'}, status=503)
    passages = {}

    def texts(reference):
        key = (reference.book, reference.begin_chapter, reference.begin_verse,
               reference.end_chapter, reference.end_verse)
        if key not in passages:
            passages[key] = passage_texts(reference, indexes)
        return passages[key]

    base_url = request.build_absolute_uri('/')
    document = {'schema_version': 1, 'steps': []}
    for step in steps:
        title = _raw_model_text(step, 'title')
        if not title.strip():
            return JsonResponse({'detail': f'Step {step.pk} has no title.'}, status=503)
        translations = {}
        urls = {}
        for language in languages:
            translated = _translated(title, language)
            translations[language] = {'title': translated['text'], 'fallback': translated['fallback']}
            with translation.override(language):
                urls[language] = request.build_absolute_uri(
                    reverse('commandments:detail', args=[step.pk]),
                )
        references = [
            {
                'kind': kind,
                'display': {language: _reference_display(reference, language) for language in languages},
                'source': {
                    'book': reference.book,
                    'book_number': BOOK_NUMBERS.get(reference.book),
                    'start_chapter': reference.begin_chapter,
                    'start_verse': reference.begin_verse,
                    'end_chapter': reference.end_chapter or reference.begin_chapter,
                    'end_verse': reference.end_verse or reference.begin_verse,
                },
                'passages': texts(reference),
            }
            for kind, relation in REFERENCE_RELATIONS
            for reference in getattr(step, relation).all()
        ]
        questions = [
            {
                language: (
                    {'text': question.current_reviewed_translations[language], 'fallback': False}
                    if question.current_reviewed_translations.get(language) else _translated(text, language)
                )
                for language in languages
            }
            for question in step.question_set.all()
            if (text := _raw_model_text(question, 'text')).strip()
        ]
        grouped = _group_shared_media_by_type(step.shared_media_resources.all())
        grouped = _filter_grouped_media_by_audience(grouped, {'any', 'adults'}, {'any', 'unknown', *languages})
        _enforce_kids_only_media_types(grouped, False)
        drawing = None
        for item in grouped.get('drawing', []):
            if _permitted_drawing(item, set(languages)):
                drawing = {
                    'url': request.build_absolute_uri(reverse('mobile-drawing', args=[item.pk])),
                    'author': item.author.strip(),
                }
                break
        media = []
        for media_type, items in grouped.items():
            if media_type in {'drawing', 'picture'}:
                continue
            for item in items:
                url = _media_url(item.url, base_url)
                if url:
                    media.append({
                        'id': str(item.public_id),
                        'title': (item.title or '').strip() or urlsplit(url).netloc,
                        'author': (item.author or '').strip(),
                        'type': media_type,
                        'language': (item.language or 'any').strip().lower() or 'any',
                        'url': url,
                    })
        document['steps'].append({
            'id': step.pk, 'translations': translations, 'references': references,
            'questions': questions, 'media': media, 'urls': urls, 'drawing': drawing,
        })
    payload = json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    document['revision'] = hashlib.sha256(payload).hexdigest()
    return JsonResponse(document, json_dumps_params={'ensure_ascii': False})
