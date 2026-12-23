import json
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from walkasjesus_app.models import Commandment, MediaResource
from walkasjesus_app.models.media_review import MediaReviewRequest, MobileMediaRemovalRequest, MobileMediaSubmission
from walkasjesus_app.lib.shorts_urls import is_short_video_url


MEDIA_TYPES = ('song', 'movie', 'shortmovie', 'shorts', 'wajvideo', 'sermon', 'podcast', 'testimony', 'blog', 'book')


class SubmissionForm(forms.Form):
    step_id = forms.IntegerField(min_value=1, max_value=77)
    title = forms.CharField(max_length=128, strip=True)
    author = forms.CharField(max_length=64, strip=True, required=False)
    url = forms.URLField(max_length=300)
    media_type = forms.ChoiceField(choices=[(value, value) for value in MEDIA_TYPES])
    language = forms.CharField(max_length=8)

    def clean_url(self):
        value = self.cleaned_data['url']
        parsed = urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            raise forms.ValidationError('Invalid URL.')
        return value

    def clean_language(self):
        value = self.cleaned_data['language']
        if value not in {'any', *(code for code, _ in settings.LANGUAGES)}:
            raise forms.ValidationError('Unsupported language.')
        return value

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('media_type') == 'shorts' and not is_short_video_url(cleaned.get('url')):
            self.add_error('url', 'Invalid short-video link.')
        return cleaned


def result(submission):
    review = submission.review
    response = JsonResponse({
        'status': review.status, 'rejection_reason': review.rejection_reason,
        'removal_requested': submission.removal_requests.filter(resolved_at__isnull=True).exists(),
        'is_public': review.resource.is_public,
        'applicant_feedback': review.applicant_feedback,
        'published_step_id': review.resource.commandment_id if review.status == review.STATUS_APPROVED else None,
    })
    response['Cache-Control'] = 'private, no-store'
    return response


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def mobile_media_review(request, submission_id):
    key = settings.MOBILE_REVIEW_SERVICE_KEY
    if not key:
        return JsonResponse({'detail': 'Service not configured.'}, status=503)
    supplied = request.headers.get('Authorization', '')
    if not constant_time_compare(supplied, f'Bearer {key}'):
        return JsonResponse({'detail': 'Unauthorized.'}, status=401)
    if not settings.DEBUG and not request.is_secure():
        return JsonResponse({'detail': 'HTTPS is required.'}, status=403)
    existing = MobileMediaSubmission.objects.select_related('review').filter(submission_id=submission_id).first()
    if request.method == 'GET':
        return result(existing) if existing else JsonResponse({'detail': 'Not found.'}, status=404)
    if len(request.body) > 4096:
        return JsonResponse({'detail': 'Submission too large.'}, status=413)
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    required = {'step_id', 'title', 'url', 'media_type', 'language'}
    if not isinstance(data, dict) or not required <= set(data) or set(data) - required - {'author'}:
        return JsonResponse({'detail': 'Invalid submission fields.'}, status=400)
    if type(data['step_id']) is not int or any(
        not isinstance(data[name], str) for name in data if name != 'step_id'
    ):
        return JsonResponse({'detail': 'Invalid submission types.'}, status=400)
    if existing and data == existing.payload:
        return result(existing)
    form = SubmissionForm(data)
    if not form.is_valid():
        return JsonResponse({'detail': 'Invalid submission.'}, status=400)
    payload = form.cleaned_data
    if not payload['author']:
        payload.pop('author')
    if existing:
        return result(existing) if existing.payload == payload else JsonResponse({'detail': 'Submission conflict.'}, status=409)
    step = Commandment.objects.filter(pk=payload['step_id']).first()
    if not step:
        return JsonResponse({'detail': 'Step not found.'}, status=400)
    try:
        with transaction.atomic():
            resource = MediaResource.objects.create(
                commandment=step, title=payload['title'], url=payload['url'], media_type=payload['media_type'],
                language=payload['language'], author=payload.get('author', ''), is_public=False,
            )
            review = MediaReviewRequest.objects.create(resource=resource)
            submission = MobileMediaSubmission.objects.create(submission_id=submission_id, review=review, payload=payload)
    except IntegrityError:
        existing = MobileMediaSubmission.objects.select_related('review').filter(submission_id=submission_id).first()
        if existing is None:
            raise
        return result(existing) if existing.payload == payload else JsonResponse({'detail': 'Submission conflict.'}, status=409)
    return result(submission)


@csrf_exempt
@require_http_methods(['POST'])
@transaction.atomic
def mobile_media_removal(request, submission_id):
    key = settings.MOBILE_REVIEW_SERVICE_KEY
    if not key:
        return JsonResponse({'detail': 'Service not configured.'}, status=503)
    if not constant_time_compare(request.headers.get('Authorization', ''), f'Bearer {key}'):
        return JsonResponse({'detail': 'Unauthorized.'}, status=401)
    if not settings.DEBUG and not request.is_secure():
        return JsonResponse({'detail': 'HTTPS is required.'}, status=403)
    submission = MobileMediaSubmission.objects.select_for_update().select_related('review__resource').filter(
        submission_id=submission_id,
    ).first()
    if not submission:
        return JsonResponse({'detail': 'Not found.'}, status=404)
    if submission.review.status != 'approved' or not submission.review.resource.is_public:
        return JsonResponse({'detail': 'The resource is not public.'}, status=409)
    MobileMediaRemovalRequest.objects.get_or_create(submission=submission, resolved_at__isnull=True)
    return result(submission)
