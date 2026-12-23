import hashlib
import json
from urllib.parse import urlsplit

from django.utils import timezone

from walkasjesus_app.lib.spotify import FRESHNESS, SPOTIFY_ID, playlist_language, source_key, spotify_profile, spotify_track_id
from walkasjesus_app.models.law_of_messiah import _raw_model_text
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist
from walkasjesus_app.templatetags.media_extras import is_youtube_url_filter, youtube_captions_url


def song_source(item, media_type=None):
    def field(name):
        return str((item.get(name) if isinstance(item, dict) else getattr(item, name, '')) or '').strip()
    url = field('url')
    return {'url': url, 'title': field('title') or urlsplit(url).netloc, 'author': field('author'),
            'type': media_type or field('media_type') or field('type') or 'song'}


def step_audio(step):
    from walkasjesus_app.views.detail_view import _filter_grouped_media_by_audience, _group_shared_media_by_type

    languages = set(spotify_profile()['languages'])
    resources = step.shared_media_resources.filter(is_public=True, media_type__in=('song', 'podcast')).order_by('id')
    grouped = _filter_grouped_media_by_audience(_group_shared_media_by_type(resources), {'any', 'adults'}, languages)
    return [song_source(item, media_type) for media_type in ('song', 'podcast')
            for item in grouped[media_type] if item.url]


def playlist_revision(step, sources):
    value = [_raw_model_text(step, 'title'), sorted(source_key(item) for item in sources)]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def song_collection(sources, *, step=None):
    keys = [source_key(item) for item in sources]
    matches = {item.source_key: item for item in SpotifySongMatch.objects.filter(source_key__in=keys)}
    since = timezone.now() - FRESHNESS
    result = []
    for source, key in zip(sources, keys):
        match = matches.get(key)
        fresh = bool(match and match.checked_at >= since)
        status = match.status if fresh else 'pending'
        result.append({
            **source, 'status': status,
            'spotify_url': f'https://open.spotify.com/{"episode" if source.get("type") == "podcast" else "track"}/{match.track_id}'
            if status == 'matched' and SPOTIFY_ID.fullmatch(match.track_id) else None,
        })
    playlist_url = None
    if step is not None:
        playlist = SpotifyStepPlaylist.objects.filter(step_id=step.pk, language=playlist_language()).first()
        if (playlist and SPOTIFY_ID.fullmatch(playlist.playlist_id) and playlist.synced_at
                and playlist.synced_at >= since and playlist.catalog_revision == playlist_revision(step, step_audio(step))
                and any(item['status'] == 'matched' for item in result)):
            playlist_url = f'https://open.spotify.com/playlist/{playlist.playlist_id}'
    connection = SpotifyConnection.objects.filter(language=playlist_language()).values('last_error').first()
    def public(item):
        return {key: value for key, value in item.items() if key != 'type'}
    return {'language': playlist_language(),
            'songs': [public(item) for item in result if item.get('type') != 'podcast'],
            'podcasts': [public(item) for item in result if item.get('type') == 'podcast'],
            'playlist_url': playlist_url, 'pending': any(item['status'] == 'pending' for item in result),
            'sync_error': bool(connection and connection['last_error'])}


def song_section(items, step=None, media_type='song'):
    items = list(items)
    if not items:
        return {'items': [], 'version': ''}
    collection = song_collection([song_source(item, media_type) for item in items], step=step)
    cards = []
    kind = 'episode' if media_type == 'podcast' else 'track'
    for item, source in zip(items, collection['podcasts' if media_type == 'podcast' else 'songs']):
        original = spotify_track_id(source['url'], kind)
        spotify_url = source['spotify_url']
        if original and source['status'] != 'unavailable':
            spotify_url = f'https://open.spotify.com/{kind}/{original}'
        cards.append({
            'item': item,
            'url': source['url'] if urlsplit(source['url']).scheme in ('http', 'https') else '',
            'youtube': youtube_captions_url(source['url']) if is_youtube_url_filter(source['url']) else None,
            'spotify': spotify_url,
            'spotify_embed': spotify_url.replace(f'/{kind}/', f'/embed/{kind}/') if spotify_url else None,
        })
    return {**collection, 'items': cards, 'media_type': media_type,
            'has_both': any(card['youtube'] for card in cards) and any(card['spotify'] for card in cards),
            'version': hashlib.sha256(json.dumps(collection, sort_keys=True).encode()).hexdigest()}
