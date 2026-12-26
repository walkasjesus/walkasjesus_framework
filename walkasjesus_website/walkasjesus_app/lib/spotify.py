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
from django.utils.translation import get_language, gettext as _
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist


logger = logging.getLogger(__name__)
SPOTIFY_ID = re.compile(r'^[A-Za-z0-9]{22}$')
FRESHNESS = timedelta(days=30)
MATCH_POLICY_VERSION = 3
SCOPES = 'playlist-modify-public playlist-read-private'


class SpotifyError(Exception):
    def __init__(self, message, *, retry_at=None, quota_exceeded=False):
        super().__init__(message)
        self.retry_at = retry_at
        self.quota_exceeded = quota_exceeded


def playlist_language(language=None):
    language = (language or get_language() or settings.LANGUAGE_CODE).lower()
    if language not in settings.SPOTIFY_PROFILES:
        language = language.split('-')[0]
    if language == 'legacy' or language not in settings.SPOTIFY_PROFILES:
        raise SpotifyError(_('Unsupported Spotify language.'))
    return language


def spotify_profile(language=None):
    language = playlist_language(language)
    profile = settings.SPOTIFY_PROFILES[language]
    if (not isinstance(profile, dict) or not isinstance(profile.get('name'), str) or not profile['name'].strip()
            or not isinstance(profile.get('languages'), (tuple, list)) or not profile['languages']
            or not all(isinstance(code, str) and code for code in profile['languages'])):
        raise SpotifyError(_('Configure valid SPOTIFY_PROFILES in website settings.py.'))
    return {
        **profile,
        'client_id': profile.get('client_id', settings.SPOTIFY_CLIENT_ID if language == 'en' else ''),
        'market': profile.get('market', settings.SPOTIFY_MARKET),
        'redirect_uri': profile.get('redirect_uri', settings.SPOTIFY_REDIRECT_URI),
    }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def token_cipher():
    try:
        return Fernet(settings.SPOTIFY_TOKEN_KEY)
    except (ValueError, TypeError) as error:
        raise SpotifyError(_('Configure a separate SPOTIFY_TOKEN_KEY in website settings.py.')) from error


def http_json(url, *, method='GET', data=None, token=None, form=False, language=None):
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
            SpotifyConnection.objects.filter(language=playlist_language(language)).update(
                retry_at=retry_at, last_error='quota_exceeded' if quota else 'rate_limited',
            )
            raise SpotifyError(
                _('Spotify quota exceeded. Stop scheduled retries and review the quota in the dashboard.')
                if quota else _('Spotify rate limited this request. Respect Retry-After before running again.'),
                retry_at=retry_at, quota_exceeded=quota,
            ) from None
        reason = 'unclassified'
        explanation = _('Spotify returned HTTP %(code)s; check app access and central account authorization.') % {'code': error.code}
        if error.code == 403:
            try:
                raw = error.read(65536)
            except OSError:
                logger.warning('Spotify forbidden-response details could not be read.')
                raw = b''
            try:
                details = json.loads(raw)
            except ValueError:
                message = raw.decode('utf-8', errors='replace')
            else:
                detail = details.get('error') if isinstance(details, dict) else None
                message = (detail.get('message') if isinstance(detail, dict)
                           else details.get('error_description') if isinstance(details, dict) else None)
            message = message.strip().casefold() if isinstance(message, str) else ''
            if 'the user may not be registered' in message or 'user not registered' in message:
                reason = 'user_not_allowed'
                explanation = _('Spotify returned HTTP 403: this Spotify account is not allowed for this developer app. Check User Management in that app and the exact Spotify-account email.')
            elif message in ('premium required', 'premium account required', 'user needs to have spotify premium'):
                reason = 'premium_required'
                explanation = _('Spotify returned HTTP 403: Premium is required for this request. Check the app owner and account requirements in the Spotify dashboard.')
            elif message == 'insufficient client scope':
                reason = 'insufficient_scope'
                explanation = _('Spotify returned HTTP 403: the authorization lacks required permissions. Authorize the selected app again with the requested scopes.')
        logger.warning(
            'Spotify request failed with HTTP %s (%s %s, language=%s, reason=%s).',
            error.code, method, urlsplit(url).path, language or get_language(), reason,
        )
        raise SpotifyError(explanation) from None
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
    def __init__(self, guard=None, *, language=None):
        self.language = playlist_language(language)
        self.profile = spotify_profile(self.language)
        if not isinstance(self.profile['client_id'], str) or not self.profile['client_id'].strip():
            raise SpotifyError(_('Configure the Spotify client ID for %(language)s in website settings.py.') % {'language': self.language})
        market = self.profile['market']
        if not isinstance(market, str) or not re.fullmatch('[A-Z]{2}', market):
            raise SpotifyError(_('Configure valid SPOTIFY_PROFILES in website settings.py.'))
        self.cipher = token_cipher()
        self.guard = guard

    def request(self, path, *, method='GET', data=None):
        if self.guard:
            self.guard()
        with transaction.atomic():
            connection = SpotifyConnection.objects.select_for_update().filter(language=self.language).first()
            if connection is None:
                raise SpotifyError(_('Authorize the central Spotify account at /admin_portal/spotify/connect/ first.'))
            if connection.client_id != self.profile['client_id']:
                raise SpotifyError(_('Spotify app settings changed. Authorize this language again.'))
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
                        'client_id': self.profile['client_id'],
                    }, language=self.language), tokens['refresh_token'])
                    connection.encrypted_tokens = self.cipher.encrypt(json.dumps(tokens).encode()).decode()
                    connection.save(update_fields=['encrypted_tokens'])
                access_token = tokens['access_token']
                if not isinstance(access_token, str) or not access_token:
                    raise ValueError
            except (InvalidToken, ValueError, KeyError, TypeError):
                raise SpotifyError(_('Stored Spotify authorization is unreadable; check SPOTIFY_TOKEN_KEY or reconnect.')) from None
        return http_json(f'https://api.spotify.com/v1/{path}', method=method, data=data, token=access_token,
                         language=self.language)


def spotify_connect(request):
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    language = request.GET.get('language')
    if language and language not in settings.SPOTIFY_PROFILES:
        return HttpResponse(_('Unsupported Spotify language.'), status=400)
    client = SpotifyClient(language=language)
    profile = client.profile
    redirect = urlsplit(profile['redirect_uri'])
    if (redirect.scheme != 'https' and not (
        redirect.scheme == 'http' and redirect.hostname in ('127.0.0.1', '::1')
    )) or redirect.username or redirect.password or redirect.query or redirect.fragment:
        raise SpotifyError(_('Use a registered HTTPS or explicit loopback SPOTIFY_REDIRECT_URI.'))
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    request.session['spotify_authorization'] = {
        'state': state, 'verifier': verifier, 'created': time.time(),
        'language': client.language, 'client_id': profile['client_id'], 'redirect_uri': profile['redirect_uri'],
    }
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return HttpResponseRedirect('https://accounts.spotify.com/authorize?' + urlencode({
        'client_id': profile['client_id'], 'response_type': 'code',
        'redirect_uri': profile['redirect_uri'], 'scope': SCOPES,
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
    client = SpotifyClient(language=pending.get('language'))
    if (pending.get('client_id') != client.profile['client_id']
            or pending.get('redirect_uri') != client.profile['redirect_uri']):
        return HttpResponse(_('Spotify app settings changed. Authorize this language again.'), status=400)
    tokens = checked_tokens(http_json('https://accounts.spotify.com/api/token', method='POST', form=True, data={
        'grant_type': 'authorization_code', 'code': request.GET['code'],
        'redirect_uri': client.profile['redirect_uri'], 'client_id': client.profile['client_id'],
        'code_verifier': pending['verifier'],
    }, language=client.language))
    owner = http_json('https://api.spotify.com/v1/me', token=tokens['access_token'], language=client.language).get('id')
    if not isinstance(owner, str) or not owner or len(owner) > 128:
        raise SpotifyError(_('Spotify did not identify the central account.'))
    with transaction.atomic():
        existing = SpotifyConnection.objects.select_for_update().filter(language=client.language).first()
        if existing and existing.sync_until and existing.sync_until > timezone.now():
            raise SpotifyError(_('Wait for the current Spotify synchronization to finish before reconnecting.'))
        owned_languages = [client.language, 'legacy'] if client.language == 'en' else [client.language]
        if (existing and existing.owner_id != owner
                and SpotifyStepPlaylist.objects.filter(language__in=owned_languages).exclude(playlist_id='').exists()):
            raise SpotifyError(_('Existing step playlists belong to another account. Reconnect their original owner.'))
        SpotifyConnection.objects.update_or_create(language=client.language, defaults={
            'owner_id': owner, 'encrypted_tokens': token_cipher().encrypt(json.dumps(tokens).encode()).decode(),
            'last_error': '', 'retry_at': None, 'client_id': client.profile['client_id'],
        })
    return HttpResponse(_('Spotify connected. Run sync_spotify --language %(language)s.') % {'language': client.language})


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
    profile = spotify_profile()
    identity = [
        MATCH_POLICY_VERSION, medium['url'], medium['title'], medium.get('author', ''),
        profile['market'], playlist_language(), profile['client_id'],
    ]
    if medium.get('type') == 'podcast':
        identity.append('podcast')
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def spotify_track_id(value, kind='track'):
    try:
        url = urlsplit(value)
        parts = url.path.strip('/').split('/')
        if parts and re.fullmatch(r'intl-[a-z]{2}', parts[0]):
            parts.pop(0)
        if (url.scheme == 'https' and url.hostname == 'open.spotify.com' and not url.port
                and not url.username and not url.password and len(parts) == 2 and parts[0] == kind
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
        raise SpotifyError(_('Spotify did not report playback availability.'))
    return spotify_profile()['market'] in markets


def match_song(client, medium):
    direct = spotify_track_id(medium['url'])
    if direct:
        track = client.request(f'tracks/{direct}?' + urlencode({'market': spotify_profile()['market']}))
        if track.get('id') != direct:
            raise SpotifyError(_('Spotify returned mismatched track metadata.'))
        return ('matched', direct) if available(track) else ('unavailable', '')
    author = medium.get('author', '').strip()
    if not normalized(author):
        return 'missing_artist', ''
    author_names = {normalized(name) for name in re.split(r'&|,|;|\band\b', author, flags=re.IGNORECASE)}
    title = normalized(medium['title'])
    allow_live = not re.search(
        r'\([^)]*\)|\[[^\]]*\]|\s[-\u2013\u2014]\s|'
        r'\b(?:live|remix|mix|cover|version|edit|acoustic|instrumental|studio|remaster(?:ed)?)(?:\s+\d{4})?$',
        medium['title'], flags=re.IGNORECASE,
    )
    query = f'track:"{medium["title"].replace(chr(34), " ")}" artist:"{author.replace(chr(34), " ")}"'
    document = client.request('search?' + urlencode({
        'q': query, 'type': 'track', 'market': spotify_profile()['market'], 'limit': 10,
    }))
    tracks = document.get('tracks')
    if not isinstance(tracks, dict) or not isinstance(tracks.get('items'), list) or 'next' not in tracks:
        raise SpotifyError(_('Spotify returned invalid search results.'))
    matches, live_matches = {}, {}
    for track in tracks['items']:
        if (not isinstance(track, dict) or not isinstance(track.get('name'), str)
                or not isinstance(track.get('artists'), list) or not track['artists']
                or not all(isinstance(artist, dict) and isinstance(artist.get('name'), str) for artist in track['artists'])
                or not isinstance(track.get('id'), str) or not SPOTIFY_ID.fullmatch(track['id'])):
            raise SpotifyError(_('Spotify returned invalid track metadata.'))
        artists = {normalized(artist['name']) for artist in track['artists']}
        if normalized(author) not in artists and (not all(author_names) or not author_names <= artists):
            continue
        if normalized(track['name']) == title:
            matches[track['id']] = track
        elif allow_live:
            base_title = re.sub(
                r'\s*(?:[-\u2013\u2014]\s*live|\(live\)|\[live\])\s*$',
                '', track['name'], flags=re.IGNORECASE,
            )
            if base_title != track['name'] and normalized(base_title) == title:
                live_matches[track['id']] = track
    for track_id, track in matches.items():
        if available(track):
            return 'matched', track_id
    if tracks['next']:
        return 'ambiguous', ''
    for track_id, track in live_matches.items():
        if available(track):
            return 'matched', track_id
    return ('unavailable' if matches or live_matches else 'no_match'), ''


def match_podcast(client, medium):
    direct = spotify_track_id(medium['url'], 'episode')
    market = urlencode({'market': spotify_profile()['market']})
    if direct:
        episode = client.request(f'episodes/{direct}?{market}')
        if episode.get('id') != direct:
            raise SpotifyError(_('Spotify returned invalid episode metadata.'))
        return ('matched', direct) if available(episode) else ('unavailable', '')
    author = normalized(medium.get('author', ''))
    if not author:
        return 'missing_artist', ''
    document = client.request('search?' + urlencode({
        'q': medium['title'], 'type': 'episode', 'market': spotify_profile()['market'], 'limit': 10,
    }))
    episodes = document.get('episodes')
    if not isinstance(episodes, dict) or not isinstance(episodes.get('items'), list) or 'next' not in episodes:
        raise SpotifyError(_('Spotify returned invalid search results.'))
    title = normalized(medium['title'])
    found = False
    for candidate in episodes['items']:
        if (not isinstance(candidate, dict) or not isinstance(candidate.get('name'), str)
                or not isinstance(candidate.get('id'), str) or not SPOTIFY_ID.fullmatch(candidate['id'])):
            raise SpotifyError(_('Spotify returned invalid episode metadata.'))
        name = normalized(candidate['name'])
        # Some episode titles append the exact series credit and episode number.
        credited_title = bool(re.fullmatch(rf'{re.escape(title)} {re.escape(author)}(?: \d+)?', name))
        if name != title and not credited_title:
            continue
        episode = client.request(f'episodes/{candidate["id"]}?{market}')
        show = episode.get('show')
        if (episode.get('id') != candidate['id'] or episode.get('name') != candidate['name']
                or not isinstance(show, dict)
                or not all(isinstance(show.get(field), str) for field in ('name', 'publisher'))):
            raise SpotifyError(_('Spotify returned invalid episode metadata.'))
        if not credited_title and author not in {normalized(show['name']), normalized(show['publisher'])}:
            continue
        found = True
        if available(episode):
            return 'matched', episode['id']
    if episodes['next']:
        return 'ambiguous', ''
    return ('unavailable' if found else 'no_match'), ''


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


def playlist_content(step, item_uris):
    language = playlist_language()
    profile = spotify_profile(language)
    marker = f'[walkasjesus-step-{step["id"]}-{language}]'
    metadata = {
        'name': (_('%(brand)s - Step %(step)s: %(title)s') % {
            'brand': profile['name'], 'step': step['id'], 'title': _(step['translations']['en']['title']),
        })[:100],
        'description': _('Songs and podcasts for step %(step)s. Media languages: %(languages)s. %(marker)s') % {
            'step': step['id'], 'languages': ', '.join(profile['languages']), 'marker': marker,
        },
        'public': True,
    }
    wanted = list(dict.fromkeys(item_uris))
    fingerprint = hashlib.sha256(json.dumps([metadata, wanted], sort_keys=True).encode()).hexdigest()
    return metadata, wanted, fingerprint


def playlist_is_current(playlist, fingerprint, revision, *, changed_only=False):
    return bool(
        playlist and SPOTIFY_ID.fullmatch(playlist.playlist_id) and not playlist.creation_pending and playlist.synced_at
        and playlist.catalog_revision == revision and playlist.content_hash == fingerprint
        and (changed_only or playlist.synced_at >= timezone.now() - FRESHNESS)
    )


def sync_playlist(client, step, item_uris, revision, *, recheck=False, changed_only=False):
    if not all(isinstance(uri, str) and re.fullmatch(r'spotify:(?:track|episode):[A-Za-z0-9]{22}', uri)
               for uri in item_uris):
        raise SpotifyError(_('Invalid Spotify playlist item.'))
    language = playlist_language()
    playlist, _created = SpotifyStepPlaylist.objects.get_or_create(step_id=step['id'], language=language)
    if playlist.playlist_id and not SPOTIFY_ID.fullmatch(playlist.playlist_id):
        raise SpotifyError(_('The stored playlist ID is invalid; stopped without contacting it.'))
    marker = f'[walkasjesus-step-{step["id"]}-{language}]'
    metadata, wanted, fingerprint = playlist_content(step, item_uris)
    if not recheck and playlist_is_current(playlist, fingerprint, revision, changed_only=changed_only):
        return False
    if not playlist.playlist_id:
        owner_id = SpotifyConnection.objects.get(language=language).owner_id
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
                **metadata, 'collaborative': False,
            })
            playlist.playlist_id = created.get('id')
        if not isinstance(playlist.playlist_id, str) or not SPOTIFY_ID.fullmatch(playlist.playlist_id):
            raise SpotifyError(_('Spotify returned an invalid playlist ID.'))
        playlist.creation_pending = False
        playlist.save(update_fields=['playlist_id', 'creation_pending'])
    existing = client.request(f'playlists/{playlist.playlist_id}')
    if (not isinstance(existing.get('owner'), dict)
            or existing['owner'].get('id') != SpotifyConnection.objects.get(language=language).owner_id):
        raise SpotifyError(_('The central account no longer owns this playlist.'))
    if not isinstance(existing.get('description'), str) or marker not in existing['description']:
        raise SpotifyError(_('The playlist language marker does not match. Stopped without changing it.'))
    if any(existing.get(key) != value for key, value in metadata.items()):
        client.request(f'playlists/{playlist.playlist_id}', method='PUT', data=metadata)
    current = []
    for item in paged(client, f'playlists/{playlist.playlist_id}/items?additional_types=track,episode'):
        track = item.get('item') or item.get('track')
        if not isinstance(track, dict) or not isinstance(track.get('uri'), str):
            raise SpotifyError(_('A playlist item could not be identified; stopped without adding possible duplicates.'))
        current.append(track['uri'])
    if current != wanted:
        client.request(f'playlists/{playlist.playlist_id}/items', method='PUT', data={'uris': wanted[:100]})
        for offset in range(100, len(wanted), 100):
            client.request(f'playlists/{playlist.playlist_id}/items', method='POST', data={'uris': wanted[offset:offset + 100]})
    playlist.synced_at, playlist.catalog_revision, playlist.content_hash = timezone.now(), revision, fingerprint
    playlist.save(update_fields=['synced_at', 'catalog_revision', 'content_hash'])
    return True


