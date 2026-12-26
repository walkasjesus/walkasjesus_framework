from django.db import models


class SpotifyConnection(models.Model):
    language = models.CharField(max_length=16, unique=True, default='en')
    client_id = models.CharField(max_length=128, blank=True)
    encrypted_tokens = models.TextField()
    owner_id = models.CharField(max_length=128)
    retry_at = models.DateTimeField(null=True, blank=True)
    sync_owner = models.UUIDField(null=True, blank=True)
    sync_until = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=32, blank=True)


class SpotifySongMatch(models.Model):
    source_key = models.CharField(max_length=64, primary_key=True)
    status = models.CharField(max_length=16)
    track_id = models.CharField(max_length=22, blank=True)
    checked_at = models.DateTimeField(auto_now=True)


class SpotifyStepPlaylist(models.Model):
    step_id = models.PositiveSmallIntegerField()
    language = models.CharField(max_length=16, default='en')
    playlist_id = models.CharField(max_length=22, blank=True)
    creation_pending = models.BooleanField(default=False)
    synced_at = models.DateTimeField(null=True, blank=True)
    catalog_revision = models.CharField(max_length=128, blank=True)
    content_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('step_id', 'language'), name='spotify_step_language_unique'),
        ]
