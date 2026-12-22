import json

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from walkasjesus_app.models import Commandment, MobileQuestionSubmission, MobileQuestionSubmitterState


def result(submission):
    response = JsonResponse({'status': submission.status, 'reason': submission.reason})
    response['Cache-Control'] = 'private, no-store'
    return response


def service_error(request):
    key = settings.MOBILE_REVIEW_SERVICE_KEY
    if not key:
        return JsonResponse({'detail': 'Service not configured.'}, status=503)
    if not constant_time_compare(request.headers.get('Authorization', ''), f'Bearer {key}'):
        return JsonResponse({'detail': 'Unauthorized.'}, status=401)
    if not settings.DEBUG and not request.is_secure():
        return JsonResponse({'detail': 'HTTPS is required.'}, status=403)
    return None


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def mobile_question_review(request, submission_id):
    error = service_error(request)
    if error is not None:
        return error
    existing = MobileQuestionSubmission.objects.filter(submission_id=submission_id).first()
    if request.method == 'GET':
        return result(existing) if existing else JsonResponse({'detail': 'Not found.'}, status=404)
    if len(request.body) > 4096:
        return JsonResponse({'detail': 'Submission too large.'}, status=413)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    if not isinstance(payload, dict) or set(payload) != {'step_id', 'text', 'language', 'submitter_name'}:
        return JsonResponse({'detail': 'Invalid submission fields.'}, status=400)
    if (type(payload['step_id']) is not int or not 1 <= payload['step_id'] <= 77 or
            any(not isinstance(payload[key], str) for key in ('text', 'language', 'submitter_name')) or
            not 1 <= len(payload['text'].strip()) <= 256 or payload['text'] != payload['text'].strip() or
            not 1 <= len(payload['submitter_name'].strip()) <= 150 or
            payload['submitter_name'] != payload['submitter_name'].strip() or
            payload['language'] not in {code for code, _ in settings.LANGUAGES}):
        return JsonResponse({'detail': 'Invalid submission.'}, status=400)
    try:
        with transaction.atomic():
            MobileQuestionSubmitterState.objects.get_or_create(submission_id=submission_id)
            state = MobileQuestionSubmitterState.objects.select_for_update().get(submission_id=submission_id)
            if state.erased_at is not None:
                return JsonResponse({'detail': 'The submitter was erased.'}, status=410)
            existing = MobileQuestionSubmission.objects.select_for_update().filter(submission_id=submission_id).first()
            if existing:
                return result(existing) if existing.payload == payload else JsonResponse({'detail': 'Submission conflict.'}, status=409)
            step = Commandment.objects.filter(pk=payload['step_id']).first()
            if not step:
                return JsonResponse({'detail': 'Step not found.'}, status=400)
            submission = MobileQuestionSubmission.objects.create(
                submission_id=submission_id, commandment=step, payload=payload,
            )
    except IntegrityError:
        existing = MobileQuestionSubmission.objects.filter(submission_id=submission_id).first()
        if existing is None:
            raise
        return result(existing) if existing.payload == payload else JsonResponse({'detail': 'Submission conflict.'}, status=409)
    return result(submission)


@csrf_exempt
@require_http_methods(['POST'])
def mobile_question_submitter_erasure(request, submission_id):
    error = service_error(request)
    if error is not None:
        return error
    if len(request.body) > 32:
        return JsonResponse({'detail': 'Invalid erasure request.'}, status=400)
    try:
        if json.loads(request.body) != {}:
            return JsonResponse({'detail': 'Invalid erasure request.'}, status=400)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    with transaction.atomic():
        MobileQuestionSubmitterState.objects.get_or_create(submission_id=submission_id)
        state = MobileQuestionSubmitterState.objects.select_for_update().get(submission_id=submission_id)
        if state.erased_at is None:
            state.erased_at = timezone.now()
            state.save(update_fields=['erased_at'])
        submission = MobileQuestionSubmission.objects.select_for_update().filter(submission_id=submission_id).first()
        if submission is not None and submission.payload.get('submitter_name'):
            submission.payload = {**submission.payload, 'submitter_name': ''}
            submission.save(update_fields=['payload'])
    response = JsonResponse({'submitter_erased': True})
    response['Cache-Control'] = 'private, no-store'
    return response
