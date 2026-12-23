import io
import json
import time
from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from django.template.loader import render_to_string
from walkasjesus_app.models import Commandment, LawOfMessiah, LawOfMessiahDrawing
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist
from walkasjesus_app.lib.spotify import SpotifyClient, SpotifyError, http_json, match_song, source_key, sync_playlist
from walkasjesus_app.lib.song_services import playlist_revision, song_section, song_source, step_songs


TRACK = '1234567890123456789012'
PLAYLIST = '2234567890123456789012'
OTHER = '3234567890123456789012'
SONG = {'title': 'Example Song', 'author': 'Fictional Artist', 'type': 'song', 'language': 'en',
        'url': 'https://youtu.be/M7lc1UVf-VE'}


def track(identity=TRACK, **changes):
    return {'id': identity, 'name': SONG['title'], 'artists': [{'name': SONG['author']}],
            'is_playable': True, **changes}


@override_settings(SPOTIFY_CLIENT_ID='fictional-client', SPOTIFY_MARKET='NL',
                   SPOTIFY_REDIRECT_URI='http://127.0.0.1:8000/admin_portal/spotify/callback/')
class SpotifyTests(TestCase):
    def setUp(self):
        key = Fernet.generate_key()
        self.cipher = Fernet(key)
        configuration = override_settings(SPOTIFY_TOKEN_KEY=key.decode())
        configuration.enable()
        self.addCleanup(configuration.disable)
        self.tokens = {'access_token': 'fictional-access', 'refresh_token': 'fictional-refresh', 'expires_at': time.time() + 3600}
        self.connection = SpotifyConnection.objects.create(
            pk=1, owner_id='fictional-owner', encrypted_tokens=self.cipher.encrypt(json.dumps(self.tokens).encode()).decode(),
        )
        self.document = {'steps': [{'id': 1, 'translations': {'en': {'title': 'Step 1'}}}]}
        self.step = Commandment.objects.create(pk=1, title='Step 1')
        self.resource = LawOfMessiahDrawing.objects.create(
            commandment=self.step, media_type='song', title=SONG['title'], author=SONG['author'],
            url=SONG['url'], is_public=True, language='en',
        )
        self.source = song_source(self.resource)

    def test_matching_requires_artist_and_exact_title(self):
        client = Mock()
        client.request.return_value = {'tracks': {'items': [track()], 'next': None}}
        self.assertEqual(match_song(client, SONG), ('matched', TRACK))
        for candidates, status in (
            ([track(name='Example Song (Live)')], 'no_match'),
            ([track(artists=[{'name': 'Different artist'}])], 'no_match'),
            ([track(is_playable=False)], 'unavailable'),
            ([], 'no_match'),
        ):
            client.request.return_value = {'tracks': {'items': candidates, 'next': None}}
            self.assertEqual(match_song(client, SONG), (status, ''))
        client.request.return_value = {'tracks': {'items': [], 'next': 'more-results'}}
        self.assertEqual(match_song(client, SONG), ('ambiguous', ''))
        client.reset_mock()
        self.assertEqual(match_song(client, {**SONG, 'author': ''}), ('missing_artist', ''))
        client.request.assert_not_called()
        client.request.return_value = {'unexpected': 'data'}
        with self.assertRaises(SpotifyError):
            match_song(client, SONG)
        client.request.return_value = {'tracks': {'items': [track(is_playable=None)], 'next': None}}
        with self.assertRaises(SpotifyError):
            match_song(client, SONG)

    def test_matching_selects_first_playable_exact_result_in_spotify_order(self):
        client = Mock()
        for candidates, following, expected in (
            ([track(), track(OTHER)], None, ('matched', TRACK)),
            ([track(), track(OTHER)], 'more-results', ('matched', TRACK)),
            ([track(is_playable=False), track(OTHER)], None, ('matched', OTHER)),
            ([track(name='Example Song (Live)'), track(OTHER)], None, ('matched', OTHER)),
            ([track(is_playable=False), track(OTHER, is_playable=False)], None, ('unavailable', '')),
            ([track(is_playable=False)], 'more-results', ('ambiguous', '')),
        ):
            with self.subTest(candidates=candidates, following=following):
                client.request.return_value = {'tracks': {'items': candidates, 'next': following}}
                self.assertEqual(match_song(client, SONG), expected)

    @patch('walkasjesus_app.lib.spotify.http_json')
    def test_refresh_rotates_tokens_and_keeps_them_encrypted(self, request):
        self.tokens['expires_at'] = 0
        self.connection.encrypted_tokens = self.cipher.encrypt(json.dumps(self.tokens).encode()).decode()
        self.connection.save()
        request.side_effect = [
            {'access_token': 'fictional-new-access', 'refresh_token': 'fictional-new-refresh', 'expires_in': 3600}, {},
        ]
        SpotifyClient().request('me/playlists')
        self.connection.refresh_from_db()
        self.assertNotIn('fictional-new-refresh', self.connection.encrypted_tokens)
        self.assertEqual(json.loads(self.cipher.decrypt(self.connection.encrypted_tokens.encode()))['refresh_token'], 'fictional-new-refresh')
        self.assertEqual(request.call_args.kwargs['token'], 'fictional-new-access')

    @patch('walkasjesus_app.lib.spotify.build_opener')
    def test_rate_limit_stops_without_retrying_or_leaking_tokens(self, opener):
        error = HTTPError('https://api.spotify.com/v1/search', 429, 'rate limited',
                          {'Retry-After': '120'}, io.BytesIO(b'{"error":{"reason":"QUOTA_EXCEEDED"}}'))
        opener.return_value.open.side_effect = error
        with self.assertRaises(SpotifyError) as caught:
            http_json('https://api.spotify.com/v1/search', token='fictional-access')
        self.assertTrue(caught.exception.quota_exceeded)
        opener.return_value.open.assert_called_once()
        self.connection.refresh_from_db()
        self.assertGreater(self.connection.retry_at, timezone.now() + timedelta(seconds=110))
        with self.assertRaises(SpotifyError):
            SpotifyClient().request('me/playlists')
        opener.return_value.open.assert_called_once()

    def test_playlist_reuses_identity_and_preserves_manual_entries_and_retries(self):
        client = Mock()
        ids = []
        added = []

        def request(path, *, method='GET', data=None):
            if path.startswith('me/playlists?'):
                return {'items': [], 'next': None}
            if path == 'me/playlists':
                ids.append(PLAYLIST)
                self.assertTrue(data['public'])
                self.assertIn('Step 1: Step 1', data['name'])
                return {'id': PLAYLIST}
            if '/items?' in path:
                return {'items': [{'item': {'uri': uri}} for uri in [f'spotify:track:{OTHER}', *added]], 'next': None}
            if path.endswith('/items'):
                added.extend(data['uris'])
                return {'snapshot_id': 'example'}
            return {'owner': {'id': 'fictional-owner'}}

        client.request.side_effect = request
        sync_playlist(client, self.document['steps'][0], [TRACK, TRACK], 'test-1')
        sync_playlist(client, self.document['steps'][0], [TRACK], 'test-1')
        self.assertEqual(ids, [PLAYLIST])
        self.assertEqual(added, [f'spotify:track:{TRACK}'])
        self.assertFalse(any(call.kwargs.get('method') == 'DELETE' for call in client.request.call_args_list))
        self.assertEqual(SpotifyStepPlaylist.objects.get().playlist_id, PLAYLIST)

    def test_uncertain_create_is_not_blindly_retried(self):
        SpotifyStepPlaylist.objects.create(step_id=1, creation_pending=True)
        client = Mock()
        client.request.return_value = {'items': [], 'next': None}
        with self.assertRaises(SpotifyError):
            sync_playlist(client, self.document['steps'][0], [TRACK], 'test-1')
        self.assertTrue(all(call.kwargs.get('method', 'GET') == 'GET' for call in client.request.call_args_list))

    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_sync_caches_matching_and_marks_failures_and_releases_lock(self, factory):
        factory.return_value.request.return_value = {'tracks': {'items': [], 'next': None}}
        call_command('sync_spotify', step=1, stdout=io.StringIO())
        call_command('sync_spotify', step=1, stdout=io.StringIO())
        self.assertEqual(factory.return_value.request.call_count, 1)
        SpotifySongMatch.objects.all().delete()
        factory.return_value.request.side_effect = SpotifyError('Temporary failure')
        with self.assertRaises(CommandError):
            call_command('sync_spotify', step=1, stdout=io.StringIO())
        self.connection.refresh_from_db()
        self.assertIsNone(self.connection.sync_owner)
        self.assertEqual(self.connection.last_error, 'sync_failed')
        self.assertFalse(SpotifySongMatch.objects.exists())
        self.connection.last_error = 'quota_exceeded'
        self.connection.save(update_fields=['last_error'])
        factory.return_value.reset_mock()
        with self.assertRaises(CommandError):
            call_command('sync_spotify', step=1, stdout=io.StringIO())
        factory.return_value.request.assert_not_called()
        self.connection.refresh_from_db()
        self.assertEqual(self.connection.last_error, 'quota_exceeded')

    def test_song_endpoint_is_read_only_scoped_to_current_sources_and_never_exposes_tokens(self):
        url = '/api/mobile/v1/steps/1/songs/'
        self.assertTrue(self.client.get(url).json()['pending'])
        match = SpotifySongMatch.objects.create(source_key=source_key(self.source), status='matched', track_id=TRACK)
        SpotifyStepPlaylist.objects.create(step_id=1, playlist_id=PLAYLIST, synced_at=timezone.now(),
                                          catalog_revision=playlist_revision(self.step, step_songs(self.step)))
        LawOfMessiahDrawing.objects.create(commandment=self.step, media_type='song', title='Private song',
                                          author='Private author', url='https://example.invalid/private', is_public=False)
        for values in ({'target_audience': 'kids'}, {'language': 'fr'}):
            LawOfMessiahDrawing.objects.create(
                commandment=self.step, media_type='song', title='Outside app audience', author='Artist',
                url='https://example.invalid/outside', is_public=True, **values,
            )
        with patch('walkasjesus_app.lib.spotify.http_json') as request:
            response = self.client.get(url)
        request.assert_not_called()
        self.assertEqual(response.json()['songs'][0]['spotify_url'], f'https://open.spotify.com/track/{TRACK}')
        self.assertEqual(response.json()['playlist_url'], f'https://open.spotify.com/playlist/{PLAYLIST}')
        self.assertNotIn('fictional-access', response.content.decode())
        self.assertNotIn('Private song', response.content.decode())
        self.assertEqual(len(response.json()['songs']), 1)
        SpotifySongMatch.objects.filter(pk=match.pk).update(checked_at=timezone.now() - timedelta(days=2))
        self.assertIsNone(self.client.get(url).json()['songs'][0]['spotify_url'])
        self.assertIsNone(self.client.get(url).json()['playlist_url'])
        self.assertEqual(self.client.get('/api/mobile/v1/steps/78/songs/').status_code, 404)

    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_full_sync_includes_law_specific_public_songs_without_private_submissions(self, factory):
        law = LawOfMessiah.objects.create(pk='MUSIC', title='Example law')
        public = LawOfMessiahDrawing.objects.create(
            law_of_messiah=law, media_type='song', title='Law-specific song', author='Fictional Artist',
            url='https://youtu.be/jNQXAC9IVRw', is_public=True,
        )
        private = LawOfMessiahDrawing.objects.create(
            law_of_messiah=law, media_type='song', title='Private song', author='Private artist',
            url='https://example.invalid/private', is_public=False,
        )
        factory.return_value.request.return_value = {'tracks': {'items': [], 'next': None}}
        call_command('sync_spotify', stdout=io.StringIO())
        self.assertTrue(SpotifySongMatch.objects.filter(pk=source_key(song_source(public))).exists())
        self.assertFalse(SpotifySongMatch.objects.filter(pk=source_key(song_source(private))).exists())
        self.assertEqual(factory.return_value.request.call_count, 2)

    @patch('walkasjesus_app.lib.spotify.http_json')
    def test_admin_pkce_authorization_checks_state_and_encrypts_tokens(self, request):
        admin = get_user_model().objects.create_superuser(username='spotify-admin', password='fictional-password')
        self.client.force_login(admin)
        response = self.client.get('/admin_portal/spotify/connect/')
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlsplit(response['Location']).query)
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertNotIn('code_verifier', query)
        self.assertEqual(self.client.get('/admin_portal/spotify/callback/', {'state': 'wrong', 'code': 'example'}).status_code, 400)
        request.assert_not_called()
        self.client.get('/admin_portal/spotify/connect/')
        state = self.client.session['spotify_authorization']['state']
        request.side_effect = [
            {'access_token': 'fictional-new', 'refresh_token': 'fictional-refresh', 'expires_in': 3600},
            {'id': 'fictional-owner'},
        ]
        response = self.client.get('/admin_portal/spotify/callback/', {'state': state, 'code': 'example'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('fictional-refresh', response.content.decode())
        self.assertEqual(self.client.get('/admin_portal/spotify/callback/', {'state': state, 'code': 'example'}).status_code, 400)

    def test_shared_previews_offer_only_available_services_and_expire_cached_markup(self):
        youtube_only = song_section([self.resource])
        html = render_to_string('shared/_song_previews.html', {'music': youtube_only})
        self.assertNotIn('role="tablist"', html)
        match = SpotifySongMatch.objects.create(source_key=source_key(self.source), status='matched', track_id=TRACK)
        paired = song_section([self.resource])
        self.assertNotEqual(paired['version'], youtube_only['version'])
        html = render_to_string('shared/_song_previews.html', {'music': paired})
        self.assertIn('role="tablist"', html)
        self.assertIn('data-music-consent hidden', html)
        self.assertIn('referrerpolicy="no-referrer"', html)
        multiple = song_section([self.resource] * 3)
        multiple['playlist_url'] = f'https://open.spotify.com/playlist/{PLAYLIST}'
        html = render_to_string('shared/_song_previews.html', {'music': multiple})
        self.assertEqual(html.count('data-music-provider='), 2)
        self.assertEqual(html.count('role="tablist"'), 1)
        self.assertEqual(html.count('data-music-card>'), 3)
        self.assertLess(html.index('class="music-playlist"'), html.index('data-music-consent'))
        self.assertLess(html.index('data-music-consent'), html.index('data-music-players'))
        SpotifySongMatch.objects.filter(pk=match.pk).update(checked_at=timezone.now() - timedelta(days=2))
        expired = song_section([self.resource])
        self.assertNotEqual(expired['version'], paired['version'])
        self.assertIsNone(expired['items'][0]['spotify'])
        with self.assertNumQueries(2):
            song_section([self.resource] * 20)
