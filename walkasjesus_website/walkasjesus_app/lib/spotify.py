import base64
import hashlib
import json
import logging
import re
import secrets
import time
import unicodedata
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.utils import timezone
from django.utils.translation import gettext as _
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist


logger = logging.getLogger(__name__)
SPOTIFY_ID = re.compile(r'^[A-Za-z0-9]{22}$')
FRESHNESS = timedelta(hours=24)
MATCH_POLICY_VERSION = 2
SCOPES = 'playlist-modify-public playlist-read-private'


class SpotifyError(Exception):
    def __init__(self, message, *, retry_at=None, quota_exceeded=False):
        super().__init__(message)
        self.retry_at = retry_at
        self.quota_exceeded = quota_exceeded


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def token_cipher():
    try:
        return Fernet(settings.SPOTIFY_TOKEN_KEY)
    except (ValueError, TypeError) as error:
        raise SpotifyError(_('Configure a separate SPOTIFY_TOKEN_KEY in website settings.py.')) from error


def http_json(url, *, method='GET', data=None, token=None, form=False):
    headers = {'Accept': 'application/json'}
    body = None
    if data is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded' if form else 'application/json'
        body = urlencode(data).encode() if form else json.dumps(data).encode()
    if token:
        headers['Authorization'] = f'Bearer {token}'
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers, method=method), timeout=15) as result:
            raw = result.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('Oversized response')
        document = json.loads(raw) if raw else {}
        if not isinstance(document, dict):
            raise ValueError('Invalid response')
        return document
    except HTTPError as error:
        if error.code == 429:
            try:
                delay = max(1, int(error.headers.get('Retry-After', '60')))
                retry_at = timezone.now() + timedelta(seconds=delay)
            except (ValueError, OverflowError):
                retry_at = timezone.now() + timedelta(days=1)
            try:
                details = json.loads(error.read(65536))
                reason = details.get('reason') or (details.get('error', {}).get('reason')
                                                  if isinstance(details.get('error'), dict) else None)
            except (ValueError, AttributeError):
                reason = None
            quota = reason == 'QUOTA_EXCEEDED'
            SpotifyConnection.objects.filter(pk=1).update(
                retry_at=retry_at, last_error='quota_exceeded' if quota else 'rate_limited',
            )
            raise SpotifyError(
                _('Spotify quota exceeded. Stop scheduled retries and review the quota in the dashboard.')
                if quota else _('Spotify rate limited this request. Respect Retry-After before running again.'),
                retry_at=retry_at, quota_exceeded=quota,
            ) from None
        logger.warning('Spotify request failed with HTTP %s.', error.code)
        raise SpotifyError(_('Spotify returned HTTP %(code)s; check app access and central account authorization.') % {'code': error.code}) from None
    except (URLError, TimeoutError, OSError, ValueError):
        logger.warning('Spotify request failed or returned invalid data.')
        raise SpotifyError(_('Spotify could not be reached or returned invalid data. No result was assumed.')) from None


def checked_tokens(document, previous=None):
    if (not isinstance(document.get('access_token'), str) or not document['access_token']
            or type(document.get('expires_in')) is not int or not 0 < document['expires_in'] <= 86400):
        raise SpotifyError(_('Spotify returned invalid authorization data.'))
    refresh = document.get('refresh_token', previous)
    if not isinstance(refresh, str) or not refresh:
        raise SpotifyError(_('Spotify did not return a refresh token; authorize the central account again.'))
    return {'access_token': document['access_token'], 'refresh_token': refresh,
            'expires_at': time.time() + document['expires_in'] - 60}


class SpotifyClient:
    def __init__(self, guard=None):
        if not settings.SPOTIFY_CLIENT_ID:
            raise SpotifyError(_('Configure SPOTIFY_CLIENT_ID in website settings.py.'))
        self.cipher = token_cipher()
        self.guard = guard

    def request(self, path, *, method='GET', data=None):
        if self.guard:
            self.guard()
        with transaction.atomic():
            connection = SpotifyConnection.objects.select_for_update().filter(pk=1).first()
            if connection is None:
                raise SpotifyError(_('Authorize the central Spotify account at /admin_portal/spotify/connect/ first.'))
            if connection.last_error == 'quota_exceeded':
                raise SpotifyError(_('Spotify quota is exhausted. Resolve it and explicitly reconnect before retrying.'),
                                   quota_exceeded=True)
            if connection.retry_at and connection.retry_at > timezone.now():
                raise SpotifyError(_('Spotify is rate limited; wait until Retry-After has elapsed.'))
            try:
                tokens = json.loads(self.cipher.decrypt(connection.encrypted_tokens.encode()))
                expires_at = tokens['expires_at']
                if not isinstance(expires_at, (int, float)):
                    raise ValueError
                if expires_at <= time.time():
                    tokens = checked_tokens(http_json('https://accounts.spotify.com/api/token', method='POST', form=True, data={
                        'grant_type': 'refresh_token', 'refresh_token': tokens['refresh_token'],
                        'client_id': settings.SPOTIFY_CLIENT_ID,
                    }), tokens['refresh_token'])
                    connection.encrypted_tokens = self.cipher.encrypt(json.dumps(tokens).encode()).decode()
                    connection.save(update_fields=['encrypted_tokens'])
                access_token = tokens['access_token']
                if not isinstance(access_token, str) or not access_token:
                    raise ValueError
            except (InvalidToken, ValueError, KeyError, TypeError):
                raise SpotifyError(_('Stored Spotify authorization is unreadable; check SPOTIFY_TOKEN_KEY or reconnect.')) from None
        return http_json(f'https://api.spotify.com/v1/{path}', method=method, data=data, token=access_token)


def spotify_connect(request):
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    SpotifyClient()
    redirect = urlsplit(settings.SPOTIFY_REDIRECT_URI)
    if (redirect.scheme != 'https' and not (
        redirect.scheme == 'http' and redirect.hostname in ('127.0.0.1', '::1')
    )) or redirect.username or redirect.password or redirect.query or redirect.fragment:
        raise SpotifyError(_('Use a registered HTTPS or explicit loopback SPOTIFY_REDIRECT_URI.'))
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    request.session['spotify_authorization'] = {'state': state, 'verifier': verifier, 'created': time.time()}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return HttpResponseRedirect('https://accounts.spotify.com/authorize?' + urlencode({
        'client_id': settings.SPOTIFY_CLIENT_ID, 'response_type': 'code',
        'redirect_uri': settings.SPOTIFY_REDIRECT_URI, 'scope': SCOPES,
        'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
        'show_dialog': 'true',
    }))


def spotify_callback(request):
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    pending = request.session.pop('spotify_authorization', None)
    if (not pending or time.time() - pending['created'] > 600
            or not secrets.compare_digest(request.GET.get('state', ''), pending['state'])):
        return HttpResponse(_('Invalid or expired Spotify authorization.'), status=400)
    if request.GET.get('error') or not request.GET.get('code'):
        return HttpResponse(_('Spotify authorization declined.'), status=400)
    tokens = checked_tokens(http_json('https://accounts.spotify.com/api/token', method='POST', form=True, data={
        'grant_type': 'authorization_code', 'code': request.GET['code'],
        'redirect_uri': settings.SPOTIFY_REDIRECT_URI, 'client_id': settings.SPOTIFY_CLIENT_ID,
        'code_verifier': pending['verifier'],
    }))
    owner = http_json('https://api.spotify.com/v1/me', token=tokens['access_token']).get('id')
    if not isinstance(owner, str) or not owner or len(owner) > 128:
        raise SpotifyError(_('Spotify did not identify the central account.'))
    with transaction.atomic():
        existing = SpotifyConnection.objects.select_for_update().filter(pk=1).first()
        if existing and existing.sync_until and existing.sync_until > timezone.now():
            raise SpotifyError(_('Wait for the current Spotify synchronization to finish before reconnecting.'))
        if existing and existing.owner_id != owner and SpotifyStepPlaylist.objects.exclude(playlist_id='').exists():
            raise SpotifyError(_('Existing step playlists belong to another account. Reconnect their original owner.'))
        SpotifyConnection.objects.update_or_create(pk=1, defaults={
            'owner_id': owner, 'encrypted_tokens': token_cipher().encrypt(json.dumps(tokens).encode()).decode(),
            'last_error': '', 'retry_at': None,
        })
    return HttpResponse(_('Spotify connected. Run sync_spotify.'))


def authorization_view(view):
    def handle(request):
        try:
            response = view(request)
        except SpotifyError as error:
            logger.warning('Spotify authorization could not be completed.')
            response = HttpResponse(str(error), status=503, content_type='text/plain')
        response['Cache-Control'] = 'no-store'
        response['Referrer-Policy'] = 'no-referrer'
        return response
    return handle


def source_key(medium):
    return hashlib.sha256(json.dumps([
        MATCH_POLICY_VERSION, medium['url'], medium['title'], medium.get('author', ''), settings.SPOTIFY_MARKET,
    ], ensure_ascii=False).encode()).hexdigest()


def spotify_track_id(value):
    try:
        url = urlsplit(value)
        parts = url.path.strip('/').split('/')
        if parts and re.fullmatch(r'intl-[a-z]{2}', parts[0]):
            parts.pop(0)
        if (url.scheme == 'https' and url.hostname == 'open.spotify.com' and not url.port
                and not url.username and not url.password and len(parts) == 2 and parts[0] == 'track'
                and SPOTIFY_ID.fullmatch(parts[1])):
            return parts[1]
    except (ValueError, TypeError):
        return None
    return None


def normalized(value):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', value).casefold()))


def available(track):
    playable, restrictions = track.get('is_playable'), track.get('restrictions')
    if (playable is not None and type(playable) is not bool) or (
        restrictions is not None and not isinstance(restrictions, dict)
    ):
        raise SpotifyError(_('Spotify returned invalid availability metadata.'))
    if playable is False or restrictions:
        return False
    if playable is True:
        return True
    markets = track.get('available_markets')
    if not isinstance(markets, list) or not all(isinstance(market, str) for market in markets):
        raise SpotifyError(_('Spotify did not report track availability.'))
    return settings.SPOTIFY_MARKET in markets


def match_song(client, medium):
    direct = spotify_track_id(medium['url'])
    if direct:
        track = client.request(f'tracks/{direct}?' + urlencode({'market': settings.SPOTIFY_MARKET}))
        if track.get('id') != direct:
            raise SpotifyError(_('Spotify returned mismatched track metadata.'))
        return ('matched', direct) if available(track) else ('unavailable', '')
    author = medium.get('author', '').strip()
    if not author:
        return 'missing_artist', ''
    # Keep version/remix/live qualifiers: a loose title match can select another recording.
    query = f'track:"{medium["title"].replace(chr(34), " ")}" artist:"{author.replace(chr(34), " ")}"'
    document = client.request('search?' + urlencode({
        'q': query, 'type': 'track', 'market': settings.SPOTIFY_MARKET, 'limit': 10,
    }))
    tracks = document.get('tracks')
    if not isinstance(tracks, dict) or not isinstance(tracks.get('items'), list) or 'next' not in tracks:
        raise SpotifyError(_('Spotify returned invalid search results.'))
    matches = {}
    for track in tracks['items']:
        if (not isinstance(track, dict) or not isinstance(track.get('name'), str)
                or not isinstance(track.get('artists'), list) or not track['artists']
                or not all(isinstance(artist, dict) and isinstance(artist.get('name'), str) for artist in track['artists'])
                or not isinstance(track.get('id'), str) or not SPOTIFY_ID.fullmatch(track['id'])):
            raise SpotifyError(_('Spotify returned invalid track metadata.'))
        if (normalized(track['name']) == normalized(medium['title'])
                and {normalized(artist['name']) for artist in track['artists']} == {normalized(author)}):
            matches[track['id']] = track
    for track_id, track in matches.items():
        if available(track):
            return 'matched', track_id
    if tracks['next']:
        return 'ambiguous', ''
    return ('unavailable' if matches else 'no_match'), ''


def paged(client, path):
    for offset in range(0, 11050, 50):
        document = client.request(path + ('&' if '?' in path else '?') + urlencode({'limit': 50, 'offset': offset}))
        if (not isinstance(document.get('items'), list) or 'next' not in document
                or not all(isinstance(item, dict) for item in document['items'])):
            raise SpotifyError(_('Spotify returned invalid playlist pagination.'))
        yield from document['items']
        if not document['next']:
            return
    raise SpotifyError(_('Spotify pagination exceeded the supported bound; no new playlist was assumed safe.'))


def sync_playlist(client, step, track_ids, revision):
    playlist, _created = SpotifyStepPlaylist.objects.get_or_create(step_id=step['id'])
    if playlist.playlist_id and not SPOTIFY_ID.fullmatch(playlist.playlist_id):
        raise SpotifyError(_('The stored playlist ID is invalid; stopped without contacting it.'))
    marker = f'[walkasjesus-step-{step["id"]}]'
    name = f'Walk as Jesus - Step {step["id"]}: {step["translations"]["en"]["title"]}'[:100]
    description = f'Songs for step {step["id"]} of Walk as Jesus. {marker}'
    if not playlist.playlist_id:
        owner_id = SpotifyConnection.objects.get(pk=1).owner_id
        candidates = []
        for item in paged(client, 'me/playlists'):
            description_value = item.get('description')
            if description_value is not None and not isinstance(description_value, str):
                raise SpotifyError(_('Spotify returned an invalid playlist description.'))
            if marker not in (description_value or ''):
                continue
            owner = item.get('owner')
            if not isinstance(owner, dict):
                raise SpotifyError(_('Cannot verify ownership while reconciling step playlists.'))
            if owner.get('id') == owner_id:
                candidates.append(item)
        if len(candidates) > 1:
            raise SpotifyError(_('Multiple managed playlists for step %(step)s; resolve these before syncing.') % {'step': step['id']})
        if candidates:
            playlist.playlist_id = candidates[0]['id']
        elif playlist.creation_pending:
            raise SpotifyError(_('Playlist creation for step %(step)s is uncertain. Check Spotify before clearing creation_pending.') % {'step': step['id']})
        else:
            playlist.creation_pending = True
            playlist.save(update_fields=['creation_pending'])
            created = client.request('me/playlists', method='POST', data={
                'name': name, 'description': description, 'public': True, 'collaborative': False,
            })
            playlist.playlist_id = created.get('id')
        if not isinstance(playlist.playlist_id, str) or not SPOTIFY_ID.fullmatch(playlist.playlist_id):
            raise SpotifyError(_('Spotify returned an invalid playlist ID.'))
        playlist.creation_pending = False
        playlist.save(update_fields=['playlist_id', 'creation_pending'])
    existing = client.request(f'playlists/{playlist.playlist_id}')
    if (not isinstance(existing.get('owner'), dict)
            or existing['owner'].get('id') != SpotifyConnection.objects.get(pk=1).owner_id):
        raise SpotifyError(_('The central account no longer owns this playlist.'))
    client.request(f'playlists/{playlist.playlist_id}', method='PUT', data={
        'name': name, 'description': description, 'public': True,
    })
    current = set()
    for item in paged(client, f'playlists/{playlist.playlist_id}/items'):
        track = item.get('item') or item.get('track')
        if not isinstance(track, dict) or not isinstance(track.get('uri'), str):
            raise SpotifyError(_('A playlist item could not be identified; stopped without adding possible duplicates.'))
        current.add(track['uri'])
    wanted = list(dict.fromkeys(f'spotify:track:{track_id}' for track_id in track_ids))
    missing = [uri for uri in wanted if uri not in current]
    for offset in range(0, len(missing), 100):
        client.request(f'playlists/{playlist.playlist_id}/items', method='POST', data={'uris': missing[offset:offset + 100]})
    playlist.synced_at, playlist.catalog_revision = timezone.now(), revision
    playlist.save(update_fields=['synced_at', 'catalog_revision'])


