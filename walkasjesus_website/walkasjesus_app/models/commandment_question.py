from django.db import models
from django.utils.translation import get_language

from walkasjesus_app.models import Commandment


class Question(models.Model):
    """ Abstract base class for other media models. """
    commandment = models.ForeignKey(Commandment, on_delete=models.CASCADE, null=True, blank=True, default=None)
    text = models.CharField(max_length=256, default=None, blank=True, null=True)
    reviewed_translations = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        unique_together = ['commandment', 'text']

    def __str__(self):
        return self.text

    @property
    def current_reviewed_translations(self):
        source = self.__dict__.get('text')
        return self.reviewed_translations if self.reviewed_translations.get('en') == source else {}

    @property
    def localized_text(self):
        language = (get_language() or 'en').lower()
        return self.current_reviewed_translations.get(language) or self.text
