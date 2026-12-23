import uuid
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from walkasjesus_app.models import Commandment, LawOfMessiahDrawing, Song
from walkasjesus_app.models.law_of_messiah import _raw_model_text
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch
from walkasjesus_app.lib.spotify import FRESHNESS, SpotifyClient, SpotifyError, match_song, source_key, sync_playlist
from walkasjesus_app.lib.song_services import playlist_revision, song_source, step_songs
from walkasjesus_app.lib.media_cache_version import bump_media_cache_version


class Command(BaseCommand):
    help = 'Match public catalog songs and create/update the central public Spotify playlists. Makes external writes.'

    def add_arguments(self, parser):
        parser.add_argument('--step', type=int, choices=range(1, 78))

    def handle(self, *args, **options):
        if len(settings.SPOTIFY_MARKET) != 2 or not settings.SPOTIFY_MARKET.isalpha() or not settings.SPOTIFY_MARKET.isupper():
            raise CommandError('Configure SPOTIFY_MARKET as the central account country code, for example NL.')
        if SpotifyConnection.objects.filter(pk=1, last_error='quota_exceeded').exists():
            raise CommandError('Spotify quota is exhausted. Stop scheduled retries, resolve the quota and explicitly reconnect.')
        owner = uuid.uuid4()
        acquired = SpotifyConnection.objects.filter(pk=1).filter(
            Q(sync_until__isnull=True) | Q(sync_until__lt=timezone.now()),
        ).update(sync_owner=owner, sync_until=timezone.now() + timedelta(minutes=20))
        if not acquired:
            raise CommandError('Authorize Spotify first, or wait for the other sync to finish.')

        def guard():
            if not SpotifyConnection.objects.filter(pk=1, sync_owner=owner).update(
                sync_until=timezone.now() + timedelta(minutes=20),
            ):
                raise SpotifyError('Spotify synchronization lock was lost; stopped without another request.')

        try:
            client = SpotifyClient(guard)
            def prepared_match(medium):
                guard()
                key = source_key(medium)
                match = SpotifySongMatch.objects.filter(source_key=key).first()
                if match is None or match.checked_at < timezone.now() - FRESHNESS:
                    status, track_id = match_song(client, medium)
                    match, _ = SpotifySongMatch.objects.update_or_create(
                        source_key=key, defaults={'status': status, 'track_id': track_id},
                    )
                self.stdout.write(f'{medium["title"]} - {medium["author"]}: {match.status}')
                return match

            if not options['step']:
                for model in (LawOfMessiahDrawing, Song):
                    query = model.objects.filter(is_public=True).exclude(url__isnull=True).exclude(url='')
                    if model is LawOfMessiahDrawing:
                        query = query.filter(media_type='song').filter(
                            Q(commandment__isnull=False) | Q(law_of_messiah__isnull=False) | Q(lesson__isnull=False),
                        )
                    else:
                        query = query.filter(commandment__isnull=False)
                    for item in query.iterator():
                        prepared_match(song_source(item))

            steps = Commandment.objects.filter(pk__range=(1, 77)).order_by('pk')
            if options['step']:
                steps = steps.filter(pk=options['step'])
                if not steps.exists():
                    raise CommandError('The selected step does not exist.')
            for step in steps:
                sources = step_songs(step)
                tracks = []
                for medium in sources:
                    match = prepared_match(medium)
                    if match.status == 'matched':
                        tracks.append(match.track_id)
                if tracks:
                    sync_playlist(client, {
                        'id': step.pk, 'translations': {'en': {'title': _raw_model_text(step, 'title')}},
                    }, tracks, playlist_revision(step, sources))
                    self.stdout.write(self.style.SUCCESS(f'Step {step.pk}: playlist synchronized.'))
            SpotifyConnection.objects.filter(pk=1, sync_owner=owner).update(last_error='')
        except SpotifyError as error:
            failure = {'last_error': 'quota_exceeded' if error.quota_exceeded else 'sync_failed'}
            if error.retry_at:
                failure['retry_at'] = error.retry_at
            SpotifyConnection.objects.filter(pk=1, sync_owner=owner).update(**failure)
            raise CommandError(str(error)) from None
        finally:
            SpotifyConnection.objects.filter(pk=1, sync_owner=owner).update(sync_owner=None, sync_until=None)
            bump_media_cache_version()
