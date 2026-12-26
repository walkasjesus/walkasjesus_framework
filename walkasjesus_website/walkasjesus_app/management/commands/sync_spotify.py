import uuid
from datetime import timedelta
from math import ceil

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import override

from walkasjesus_app.models import Commandment, LawOfMessiahDrawing, Song
from walkasjesus_app.models.law_of_messiah import _raw_model_text
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist
from walkasjesus_app.lib.spotify import (
    FRESHNESS, SpotifyClient, SpotifyError, match_podcast, match_song, playlist_content,
    playlist_is_current, source_key, spotify_profile, sync_playlist,
)
from walkasjesus_app.lib.song_services import playlist_revision, song_source, step_audio
from walkasjesus_app.lib.media_cache_version import bump_media_cache_version


class Command(BaseCommand):
    help = 'Match public songs and podcasts and update central public Spotify playlists. Makes external writes.'

    def add_arguments(self, parser):
        parser.add_argument('--step', type=int, choices=range(1, 78))
        parser.add_argument('--language', choices=tuple(settings.SPOTIFY_PROFILES))
        parser.add_argument('--create-missing', action='store_true', help='Allow creation of missing step playlists.')
        parser.add_argument('--limit', type=int, default=0,
                            help='Maximum work items across languages; one step or standalone match is one item. 0 means unlimited.')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--changed-only', action='store_true', help='Skip periodic checks of unchanged cached results.')
        mode.add_argument('--recheck', action='store_true', help='Force matching and verification of selected work items.')

    def handle(self, *args, **options):
        languages = [options['language']] if options['language'] else list(settings.SPOTIFY_PROFILES)
        if options['limit'] < 0:
            raise CommandError('--limit must be zero or positive.')
        if options['changed_only'] and options['recheck']:
            raise CommandError('--changed-only and --recheck cannot be combined.')
        blocked = SpotifyConnection.objects.filter(language__in=languages).filter(
            Q(last_error='quota_exceeded') | Q(retry_at__gt=timezone.now()),
        ).first()
        if blocked:
            raise CommandError(f'{blocked.language}: Spotify quota or Retry-After blocks this run. '
                               'Resolve quota and reconnect, or wait until Retry-After has elapsed.')
        errors = []
        remaining = options['limit']
        for index, language in enumerate(languages):
            allowance = ceil(remaining / (len(languages) - index)) if options['limit'] else 0
            if options['limit'] and not allowance:
                break
            if options['limit']:
                remaining -= allowance
            with override(language):
                try:
                    processed = self.sync_language(language, {**options, 'limit': allowance})
                    if options['limit']:
                        remaining += allowance - processed
                except (SpotifyError, CommandError) as error:
                    errors.append(f'{language}: {error}')
                    if isinstance(error, SpotifyError) and (error.retry_at or error.quota_exceeded):
                        break
        if errors:
            raise CommandError('\n'.join(errors))

    def sync_language(self, language, options):
        profile = spotify_profile()
        connections = SpotifyConnection.objects.filter(language=language)
        if connections.filter(last_error='quota_exceeded').exists():
            raise SpotifyError('Spotify quota is exhausted. Stop scheduled retries, resolve the quota and explicitly reconnect.',
                               quota_exceeded=True)
        retry = connections.filter(retry_at__gt=timezone.now()).first()
        if retry:
            raise SpotifyError('Spotify is rate limited; wait until Retry-After has elapsed.', retry_at=retry.retry_at)
        owner = uuid.uuid4()
        def guard():
            if not connections.filter(sync_owner=owner).update(
                sync_until=timezone.now() + timedelta(minutes=20),
            ):
                raise SpotifyError('Spotify synchronization lock was lost; stopped without another request.')

        client = SpotifyClient(guard)
        acquired = connections.filter(
            Q(sync_until__isnull=True) | Q(sync_until__lt=timezone.now()),
        ).update(sync_owner=owner, sync_until=timezone.now() + timedelta(minutes=20))
        if not acquired:
            raise CommandError('Authorize Spotify first, or wait for the other sync to finish.')
        processed = 0
        dirty = False
        try:
            since = timezone.now() - FRESHNESS
            prepared_matches = {}

            def match_due(match):
                return match is None or options['recheck'] or (
                    not options['changed_only'] and match.checked_at < since
                )

            def prepared_match(medium):
                nonlocal dirty
                guard()
                key = source_key(medium)
                match = prepared_matches.get(key)
                if match is None:
                    match = SpotifySongMatch.objects.filter(source_key=key).first()
                    if match_due(match):
                        matcher = match_podcast if medium['type'] == 'podcast' else match_song
                        status, track_id = matcher(client, medium)
                        match, _ = SpotifySongMatch.objects.update_or_create(
                            source_key=key, defaults={'status': status, 'track_id': track_id},
                        )
                        dirty = True
                    prepared_matches[key] = match
                self.stdout.write(f'[{language}] {medium["title"]} - {medium["author"]}: {match.status}')
                return match

            jobs = []
            seen = set()
            steps = Commandment.objects.filter(pk__range=(1, 77)).order_by('pk')
            if options['step']:
                steps = steps.filter(pk=options['step'])
                if not steps.exists():
                    raise CommandError('The selected step does not exist.')
            oldest = timezone.now() - timedelta(days=36500)
            for step in steps:
                sources = step_audio(step)
                keys = [source_key(medium) for medium in sources]
                seen.update(keys)
                matches = {match.source_key: match for match in SpotifySongMatch.objects.filter(source_key__in=keys)}
                playlist = SpotifyStepPlaylist.objects.filter(step_id=step.pk, language=language).first()
                tracks = [
                    f'spotify:{"episode" if medium["type"] == "podcast" else "track"}:{matches[key].track_id}'
                    for medium, key in zip(sources, keys) if key in matches and matches[key].status == 'matched'
                ]
                document = {'id': step.pk, 'translations': {'en': {'title': _raw_model_text(step, 'title')}}}
                revision = playlist_revision(step, sources)
                _, _, fingerprint = playlist_content(document, tracks)
                matching = any(match_due(matches.get(key)) for key in keys)
                existing = bool(playlist and playlist.playlist_id)
                syncing = existing and (options['recheck'] or not playlist_is_current(
                    playlist, fingerprint, revision, changed_only=options['changed_only'],
                ))
                creating = options['create_missing'] and not existing and bool(tracks)
                if matching or syncing or creating:
                    dates = [matches[key].checked_at if key in matches else oldest for key in keys]
                    if existing:
                        dates.append(playlist.synced_at or oldest)
                    jobs.append((min(dates, default=oldest), document, sources, revision))

            if not options['step']:
                for model in (LawOfMessiahDrawing, Song):
                    query = model.objects.filter(
                        is_public=True, language__in=[*profile['languages'], 'any', 'unknown'],
                    ).exclude(url__isnull=True).exclude(url='')
                    if model is LawOfMessiahDrawing:
                        query = query.filter(media_type__in=('song', 'podcast')).filter(
                            Q(commandment__isnull=False) | Q(law_of_messiah__isnull=False)
                            | Q(lesson__isnull=False, media_type='song'),
                        )
                    else:
                        query = query.filter(commandment__isnull=False)
                    for item in query.iterator():
                        medium = song_source(item)
                        key = source_key(medium)
                        if key in seen:
                            continue
                        seen.add(key)
                        match = SpotifySongMatch.objects.filter(source_key=key).first()
                        if match_due(match):
                            jobs.append((match.checked_at if match else oldest, None, [medium], ''))

            jobs.sort(key=lambda job: job[0])
            selected = jobs[:options['limit']] if options['limit'] else jobs
            for _, step, sources, revision in selected:
                tracks = []
                for medium in sources:
                    match = prepared_match(medium)
                    if match.status == 'matched':
                        kind = 'episode' if medium['type'] == 'podcast' else 'track'
                        tracks.append(f'spotify:{kind}:{match.track_id}')
                if step is not None:
                    existing = SpotifyStepPlaylist.objects.filter(
                        step_id=step['id'], language=language,
                    ).exclude(playlist_id='').exists()
                    if existing or (options['create_missing'] and tracks):
                        changed = sync_playlist(client, step, tracks, revision,
                                                recheck=options['recheck'], changed_only=options['changed_only'])
                        status = 'synchronized' if changed else 'unchanged'
                        self.stdout.write(self.style.SUCCESS(f'[{language}] Step {step["id"]}: playlist {status}.'))
                    elif tracks:
                        self.stdout.write(f'[{language}] Step {step["id"]}: use --create-missing to create the playlist.')
                processed += 1
            if processed:
                connections.filter(sync_owner=owner).update(last_error='', retry_at=None)
            self.stdout.write(f'[{language}] Work items processed: {processed}; deferred: {len(jobs) - processed}.')
            return processed
        except SpotifyError as error:
            failure = {'last_error': 'quota_exceeded' if error.quota_exceeded else 'sync_failed'}
            if error.retry_at:
                failure['retry_at'] = error.retry_at
            connections.filter(sync_owner=owner).update(**failure)
            raise
        finally:
            connections.filter(sync_owner=owner).update(sync_owner=None, sync_until=None)
            if processed or dirty:
                bump_media_cache_version()
