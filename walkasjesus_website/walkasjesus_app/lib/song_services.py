import hashlib
import json
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone

from walkasjesus_app.lib.spotify import FRESHNESS, SPOTIFY_ID, source_key, spotify_track_id
from walkasjesus_app.models.law_of_messiah import _raw_model_text
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist
from walkasjesus_app.templatetags.media_extras import is_youtube_url_filter, youtube_captions_url


def song_source(item):
    def field(name):
        return str((item.get(name) if isinstance(item, dict) else getattr(item, name, '')) or '').strip()
    url = field('url')
    return {'url': url, 'title': field('title') or urlsplit(url).netloc, 'author': field('author')}


def step_songs(step):
    from walkasjesus_app.views.detail_view import _filter_grouped_media_by_audience, _group_shared_media_by_type

    languages = {'any', 'unknown', *(code for code, _name in settings.LANGUAGES)}
    resources = step.shared_media_resources.filter(is_public=True, media_type='song').order_by('id')
    grouped = _filter_grouped_media_by_audience(_group_shared_media_by_type(resources), {'any', 'adults'}, languages)
    return [song_source(item) for item in grouped['song'] if item.url]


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
            'spotify_url': f'https://open.spotify.com/track/{match.track_id}'
            if status == 'matched' and SPOTIFY_ID.fullmatch(match.track_id) else None,
        })
    playlist_url = None
    if step is not None:
        playlist = SpotifyStepPlaylist.objects.filter(step_id=step.pk).first()
        if (playlist and SPOTIFY_ID.fullmatch(playlist.playlist_id) and playlist.synced_at
                and playlist.synced_at >= since and playlist.catalog_revision == playlist_revision(step, step_songs(step))
                and any(item['status'] == 'matched' for item in result)):
            playlist_url = f'https://open.spotify.com/playlist/{playlist.playlist_id}'
    connection = SpotifyConnection.objects.filter(pk=1).values('last_error').first()
    return {'songs': result, 'playlist_url': playlist_url, 'pending': any(item['status'] == 'pending' for item in result),
            'sync_error': bool(connection and connection['last_error'])}


def song_section(items, step=None):
    items = list(items)
    if not items:
        return {'items': [], 'version': ''}
    collection = song_collection([song_source(item) for item in items], step=step)
    cards = []
    for item, source in zip(items, collection['songs']):
        original = spotify_track_id(source['url'])
        spotify_url = source['spotify_url']
        if original and source['status'] != 'unavailable':
            spotify_url = f'https://open.spotify.com/track/{original}'
        cards.append({
            'item': item,
            'url': source['url'] if urlsplit(source['url']).scheme in ('http', 'https') else '',
            'youtube': youtube_captions_url(source['url']) if is_youtube_url_filter(source['url']) else None,
            'spotify': spotify_url,
            'spotify_embed': spotify_url.replace('/track/', '/embed/track/') if spotify_url else None,
        })
    return {**collection, 'items': cards,
            'has_both': any(card['youtube'] for card in cards) and any(card['spotify'] for card in cards),
            'version': hashlib.sha256(json.dumps(collection, sort_keys=True).encode()).hexdigest()}
