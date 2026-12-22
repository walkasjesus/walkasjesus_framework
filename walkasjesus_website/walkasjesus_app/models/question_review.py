from django.conf import settings
from django.db import models

from walkasjesus_app.models.commandment import Commandment
from walkasjesus_app.models.commandment_question import Question


class MobileQuestionSubmitterState(models.Model):
    submission_id = models.UUIDField(primary_key=True, editable=False)
    erased_at = models.DateTimeField(null=True, editable=False)


class MobileQuestionSubmission(models.Model):
    submission_id = models.UUIDField(unique=True, editable=False)
    commandment = models.ForeignKey(Commandment, on_delete=models.PROTECT)
    payload = models.JSONField()
    status = models.CharField(max_length=16, default='pending', choices=[
        ('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected'),
    ])
    reason = models.CharField(max_length=256, blank=True)
    question = models.ForeignKey(Question, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
