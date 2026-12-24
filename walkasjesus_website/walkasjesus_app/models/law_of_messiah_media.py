from django.conf.global_settings import LANGUAGES
from django.core.validators import RegexValidator
from django.db import models
from django.utils.crypto import get_random_string
from url_or_relative_url_field.fields import URLOrRelativeURLField

from django.utils.translation import gettext_lazy
from walkasjesus_app.lib.media_cache_version import bump_media_cache_version
from walkasjesus_app.lib.youtube_embed_validation import normalize_youtube_embed_url
from walkasjesus_app.media_image_utils import resolved_media_url, thumbnail_url_or_placeholder
from .law_of_messiah import LawOfMessiah


class LawOfMessiahMedia(models.Model):
    """Abstract base class for Law of Messiah media models."""
    MEDIA_TYPE_DRAWING = 'drawing'
    MEDIA_TYPE_SONG = 'song'
    MEDIA_TYPE_SUPERBOOK = 'superbook'
    MEDIA_TYPE_HENKIESHOW = 'henkieshow'
    MEDIA_TYPE_MOVIE = 'movie'
    MEDIA_TYPE_SHORTMOVIE = 'shortmovie'
    MEDIA_TYPE_SHORTS = 'shorts'
    MEDIA_TYPE_WAJVIDEO = 'wajvideo'
    MEDIA_TYPE_SERMON = 'sermon'
    MEDIA_TYPE_PODCAST = 'podcast'
    MEDIA_TYPE_PICTURE = 'picture'
    MEDIA_TYPE_TESTIMONY = 'testimony'
    MEDIA_TYPE_BLOG = 'blog'
    MEDIA_TYPE_BOOK = 'book'
    MEDIA_TYPE_CHOICES = [
        (MEDIA_TYPE_DRAWING, 'Drawing'),
        (MEDIA_TYPE_SONG, 'Song'),
        (MEDIA_TYPE_SUPERBOOK, 'Superbook'),
        (MEDIA_TYPE_HENKIESHOW, 'Henkieshow'),
        (MEDIA_TYPE_MOVIE, 'Movie'),
        (MEDIA_TYPE_SHORTMOVIE, 'ShortMovie'),
        (MEDIA_TYPE_SHORTS, 'Shorts'),
        (MEDIA_TYPE_WAJVIDEO, 'WaJVideo'),
        (MEDIA_TYPE_SERMON, 'Sermon'),
        (MEDIA_TYPE_PODCAST, 'Podcast'),
        (MEDIA_TYPE_PICTURE, 'Picture'),
        (MEDIA_TYPE_TESTIMONY, 'Testimony'),
        (MEDIA_TYPE_BLOG, 'Blog'),
        (MEDIA_TYPE_BOOK, 'Book'),
    ]

    law_of_messiah = models.ForeignKey(
        LawOfMessiah,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        default=None,
        related_name='media'
    )
    commandment = models.ForeignKey(
        'Commandment',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        default=None,
        related_name='shared_media_resources',
    )
    lesson = models.ForeignKey(
        'Lesson',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        default=None,
        related_name='shared_media_resources',
    )
    title = models.CharField(max_length=128, default='', null=True, blank=True)
    description = models.TextField(default='', null=True, blank=True)
    media_type = models.CharField(max_length=32, choices=MEDIA_TYPE_CHOICES, default=MEDIA_TYPE_DRAWING)
    target_audience = models.CharField(
        max_length=32,
        choices=[('any', 'any'), ('adults', 'adults'), ('kids', 'kids')],
        default='any'
    )
    author = models.CharField(max_length=64, default='')
    img_url = URLOrRelativeURLField(default='', null=True, blank=True)
    url = models.URLField(max_length=300, null=True, blank=True)
    language_choices = [
        ('any', gettext_lazy('Language independent')),
        ('unknown', gettext_lazy('Language unknown'))
    ]
    language_choices += LANGUAGES
    language = models.CharField(max_length=8, choices=language_choices, default='en')
    is_public = models.BooleanField(default=False)

    class Meta:
        abstract = True
        unique_together = [
            'law_of_messiah',
            'commandment',
            'lesson',
            'media_type',
            'title',
            'url',
            'img_url',
            'author',
            'language',
            'target_audience',
        ]

    def __str__(self):
        return f'Media: {self.title} {self.author} {self.target_audience} {self.language} {self.img_url} {self.url}'


def new_media_id():
    return get_random_string(10, allowed_chars='abcdefghijklmnopqrstuvwxyz0123456789')


class LawOfMessiahDrawing(LawOfMessiahMedia):
    """Drawing media for Law of Messiah items."""

    public_id = models.CharField(
        max_length=10, default=new_media_id, unique=True, editable=False,
        validators=[RegexValidator(r'^[a-z0-9]{10}$')],
    )

    def save(self, *args, **kwargs):
        if self.url:
            self.url = normalize_youtube_embed_url(self.url)
        result = super().save(*args, **kwargs)
        bump_media_cache_version()
        return result

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        bump_media_cache_version()
        return result

    def thumbnail_url(self):
        return thumbnail_url_or_placeholder(self.img_url)

    def resolved_img_url(self):
        return resolved_media_url(self.img_url) or self.img_url


class MediaResource(LawOfMessiahDrawing):
    class Meta:
        proxy = True
        verbose_name = 'Media Resource'
        verbose_name_plural = 'Media Resources'
