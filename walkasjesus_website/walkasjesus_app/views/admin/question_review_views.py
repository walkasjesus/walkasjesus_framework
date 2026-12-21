from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views import View

from walkasjesus_app.models import MobileQuestionSubmission, Question
from walkasjesus_app.views.admin.media_review_views import user_can_review_media_resources


@method_decorator(staff_member_required, name='dispatch')
class QuestionReviewDashboardView(View):
    def dispatch(self, request, *args, **kwargs):
        if not user_can_review_media_resources(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return render(request, 'admin/question_review_dashboard.html', {
            **admin.site.each_context(request),
            'pending': MobileQuestionSubmission.objects.filter(status='pending').select_related('commandment'),
            'reviewed': MobileQuestionSubmission.objects.exclude(status='pending').order_by('-reviewed_at')[:100],
            'languages': settings.LANGUAGES,
        })

    def post(self, request):
        action = request.POST.get('action')
        reason = request.POST.get('reason', '').strip()
        submission_id = request.POST.get('submission_id', '')
        translations = {
            code: request.POST.get(f'translation_{code}', '').strip()
            for code, _ in settings.LANGUAGES
        }
        if not submission_id.isascii() or not submission_id.isdecimal():
            messages.error(request, _('The review request was not found or was already handled.'))
        elif action not in {'approve', 'reject'}:
            messages.error(request, _('Unknown action.'))
        elif action == 'reject' and (not reason or len(reason) > 256):
            messages.error(request, _('Provide a rejection reason of at most 256 characters.'))
        elif action == 'approve' and ('en' not in translations or
                                      any(not value or len(value) > 256 for value in translations.values())):
            messages.error(request, _('Provide a question of at most 256 characters for every enabled language.'))
        else:
            try:
                with transaction.atomic():
                    submission = MobileQuestionSubmission.objects.select_for_update().filter(
                        pk=submission_id, status='pending',
                    ).first()
                    if not submission:
                        messages.error(request, _('The review request was not found or was already handled.'))
                    else:
                        if action == 'approve':
                            question = Question.objects.create(
                                commandment=submission.commandment, text=translations['en'],
                                reviewed_translations=translations,
                            )
                            submission.question = question
                            submission.status = 'approved'
                        else:
                            submission.status = 'rejected'
                            submission.reason = reason
                        submission.reviewed_at = timezone.now()
                        submission.reviewed_by = request.user
                        submission.save()
                        messages.success(request, _('The question review was saved.'))
            except IntegrityError:
                messages.error(request, _('This English question already exists for the step.'))
        return redirect('admin:question_review_dashboard')
