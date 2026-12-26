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
from django.utils.translation import get_language, override
from django.template.loader import render_to_string
from walkasjesus_app.models import Commandment, LawOfMessiah, LawOfMessiahDrawing
from walkasjesus_app.models.spotify import SpotifyConnection, SpotifySongMatch, SpotifyStepPlaylist
from walkasjesus_app.lib.spotify import (
    SpotifyClient, SpotifyError, http_json, match_podcast, match_song, playlist_content, source_key, sync_playlist,
)
from walkasjesus_app.lib.song_services import playlist_revision, song_section, song_source, step_audio


TRACK = '1234567890123456789012'
PLAYLIST = '2234567890123456789012'
OTHER = '3234567890123456789012'
SONG = {'title': 'Example Song', 'author': 'Fictional Artist', 'type': 'song', 'language': 'en',
        'url': 'https://youtu.be/M7lc1UVf-VE'}
PROFILES = {
    'en': {'client_id': 'fictional-client', 'name': 'Walk as Jesus', 'languages': ('en',)},
    'nl': {'client_id': 'fictional-dutch-client', 'name': 'Wandel als Jezus', 'languages': ('nl', 'en')},
}


def track(identity=TRACK, **changes):
    return {'id': identity, 'name': SONG['title'], 'artists': [{'name': SONG['author']}],
            'is_playable': True, **changes}


@override_settings(SPOTIFY_CLIENT_ID='fictional-client', SPOTIFY_MARKET='NL',
                   SPOTIFY_PROFILES={'en': PROFILES['en']},
                   SPOTIFY_REDIRECT_URI='http://127.0.0.1:8000/admin_portal/spotify/callback/')
class SpotifyTests(TestCase):
    def setUp(self):
        self.enterContext(override('en'))
        key = Fernet.generate_key()
        self.cipher = Fernet(key)
        configuration = override_settings(SPOTIFY_TOKEN_KEY=key.decode())
        configuration.enable()
        self.addCleanup(configuration.disable)
        self.tokens = {'access_token': 'fictional-access', 'refresh_token': 'fictional-refresh', 'expires_at': time.time() + 3600}
        self.connection = SpotifyConnection.objects.create(
            pk=1, language='en', client_id='fictional-client', owner_id='fictional-owner',
            encrypted_tokens=self.cipher.encrypt(json.dumps(self.tokens).encode()).decode(),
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
            ([track(name='Example Song (Remix)')], 'no_match'),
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

    def test_matching_requires_all_named_artists_but_allows_additional_credits(self):
        client = Mock()
        for author, artists, expected in (
            ('Fictional Artist', ['Fictional Artist', 'Guest'], 'matched'),
            ('Fictional Artist & Guest', ['Fictional Artist', 'Guest', 'Collective'], 'matched'),
            ('Fictional Artist and Guest', ['Guest', 'Fictional Artist'], 'matched'),
            ('Fictional Artist, Guest', ['Fictional Artist', 'Guest'], 'matched'),
            ('Fictional Artist & Guest', ['Fictional Artist'], 'no_match'),
            ('Fictional Artist & Guest', ['Unrelated Artist', 'Guest'], 'no_match'),
            ('Fictional Artist & Guest', ['Fictional Artist Tribute', 'Guest'], 'no_match'),
            ('Fictional Band & Friends', ['Fictional Band & Friends'], 'matched'),
        ):
            with self.subTest(author=author, artists=artists):
                client.request.return_value = {'tracks': {
                    'items': [track(artists=[{'name': name} for name in artists])], 'next': None,
                }}
                self.assertEqual(
                    match_song(client, {**SONG, 'author': author}),
                    (expected, TRACK if expected == 'matched' else ''),
                )

    def test_live_fallback_preserves_exact_preference_and_other_version_qualifiers(self):
        client = Mock()
        live = track(name='Example Song - Live')
        for title, candidates, following, expected in (
            (SONG['title'], [live], None, ('matched', TRACK)),
            (SONG['title'], [track(name='Example Song (Live)')], None, ('matched', TRACK)),
            (SONG['title'], [track(name='Example Song [Live]')], None, ('matched', TRACK)),
            (SONG['title'], [live, track(OTHER)], None, ('matched', OTHER)),
            (SONG['title'], [live, track(OTHER, is_playable=False)], None, ('matched', TRACK)),
            (SONG['title'], [live], 'more-results', ('ambiguous', '')),
            (SONG['title'], [track(name='Example Song - Live', is_playable=False)], None, ('unavailable', '')),
            (SONG['title'], [track(name='Example Song - Live at Fictional Venue')], None, ('no_match', '')),
            (SONG['title'], [track(name='Example Song - Remix')], None, ('no_match', '')),
            ('Example Song (Acoustic)', [track(name='Example Song (Acoustic) - Live')], None, ('no_match', '')),
            ('Example Song Remix', [track(name='Example Song Remix - Live')], None, ('no_match', '')),
            ('Example Song (Live)', [track(name='Example Song (Live)')], None, ('matched', TRACK)),
        ):
            with self.subTest(title=title, candidates=candidates, following=following):
                client.request.return_value = {'tracks': {'items': candidates, 'next': following}}
                self.assertEqual(match_song(client, {**SONG, 'title': title}), expected)

    def test_podcast_matching_requires_full_title_and_verified_credit(self):
        source = {**SONG, 'type': 'podcast'}
        client = Mock()
        for name, show, playable, expected in (
            (SONG['title'], SONG['author'], True, 'matched'),
            (SONG['title'], 'Unrelated show', True, 'no_match'),
            (f'{SONG["title"]} {SONG["author"]} #6', 'Different umbrella show', True, 'matched'),
            (f'{SONG["title"]} Another creator #6', SONG['author'], True, 'no_match'),
            (f'{SONG["title"]} Part Two', SONG['author'], True, 'no_match'),
            (SONG['title'], SONG['author'], False, 'unavailable'),
        ):
            with self.subTest(name=name, show=show, playable=playable):
                episode = {'id': OTHER, 'name': name, 'is_playable': playable,
                           'show': {'name': show, 'publisher': 'Fictional publisher'}}
                client.request.side_effect = lambda path: (
                    {'episodes': {'items': [{'id': OTHER, 'name': name}], 'next': None}}
                    if path.startswith('search?') else episode
                )
                self.assertEqual(match_podcast(client, source), (expected, OTHER if expected == 'matched' else ''))
        client.reset_mock()
        self.assertEqual(match_podcast(client, {**source, 'author': ''}), ('missing_artist', ''))
        client.request.assert_not_called()
        client.request.side_effect = None
        client.request.return_value = {'id': OTHER, 'is_playable': False}
        self.assertEqual(match_podcast(client, {**source, 'url': f'https://open.spotify.com/episode/{OTHER}'}),
                         ('unavailable', ''))
        client.request.return_value = {'episodes': {'items': [], 'next': 'more-results'}}
        self.assertEqual(match_podcast(client, source), ('ambiguous', ''))
        client.request.return_value = {'episodes': {'items': [{'id': OTHER, 'name': source['title']}], 'next': None}}
        with self.assertRaises(SpotifyError):
            match_podcast(client, source)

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

    @patch('walkasjesus_app.lib.spotify.build_opener')
    def test_authorization_failure_logs_endpoint_and_language_without_credentials(self, opener):
        for endpoint, method in (('https://accounts.spotify.com/api/token', 'POST'),
                                 ('https://api.spotify.com/v1/me', 'GET')):
            with self.subTest(endpoint=endpoint):
                url = endpoint + '?code=fictional-private-code'
                opener.return_value.open.side_effect = HTTPError(
                    url, 403, 'Forbidden', {}, io.BytesIO(b'fictional-private-response'),
                )
                with self.assertLogs('walkasjesus_app.lib.spotify', level='WARNING') as logs:
                    with self.assertRaises(SpotifyError) as caught:
                        http_json(url, method=method, language='nl', token='fictional-private-token',
                                  data={'code': 'fictional-private-body'} if method == 'POST' else None)
                message = '\n'.join(logs.output) + str(caught.exception)
                self.assertIn(f'{method} {urlsplit(endpoint).path}, language=nl', message)
                self.assertIn('403', message)
                self.assertNotIn('fictional-private', message)

    @patch('walkasjesus_app.lib.spotify.build_opener')
    def test_forbidden_reasons_are_specific_without_exposing_raw_response_data(self, opener):
        for body, reason, advice in (
            (b'Check settings on https://developer.spotify.com/dashboard, the user may not be registered.',
             'user_not_allowed', 'User Management'),
            (json.dumps({'error': {'message': 'User not registered'}, 'token': 'fictional-private'}).encode(),
             'user_not_allowed', 'User Management'),
            (json.dumps({'error': {'message': 'Premium required'}}).encode(),
             'premium_required', 'Premium is required'),
            (json.dumps({'error': {'message': 'Insufficient client scope'}}).encode(),
             'insufficient_scope', 'required permissions'),
            (json.dumps({'error': {'message': 'Forbidden'}, 'token': 'premium required fictional-private'}).encode(),
             'unclassified', 'check app access'),
            (b'["fictional-private"]', 'unclassified', 'check app access'),
            (b'\xfffictional-private', 'unclassified', 'check app access'),
        ):
            with self.subTest(reason=reason, body=body):
                opener.return_value.open.side_effect = HTTPError(
                    'https://api.spotify.com/v1/me', 403, 'Forbidden', {}, io.BytesIO(body),
                )
                with self.assertLogs('walkasjesus_app.lib.spotify', level='WARNING') as logs:
                    with self.assertRaises(SpotifyError) as caught:
                        http_json('https://api.spotify.com/v1/me', language='nl')
                self.assertIn(f'reason={reason}', '\n'.join(logs.output))
                self.assertIn(advice, str(caught.exception))
                self.assertNotIn('fictional-private', '\n'.join(logs.output) + str(caught.exception))

    def test_language_playlist_replaces_manual_entries_is_idempotent_and_can_be_emptied(self):
        client = Mock()
        ids = []
        current = [f'spotify:track:{OTHER}']
        replacements = []
        SpotifyStepPlaylist.objects.create(step_id=1, language='legacy', playlist_id=OTHER)

        def request(path, *, method='GET', data=None):
            if path.startswith('me/playlists?'):
                return {'items': [{'id': OTHER, 'description': '[walkasjesus-step-1]',
                                   'owner': {'id': 'fictional-owner'}}], 'next': None}
            if path == 'me/playlists':
                ids.append(PLAYLIST)
                self.assertTrue(data['public'])
                self.assertIn('Step 1: Step 1', data['name'])
                return {'id': PLAYLIST}
            if '/items?' in path:
                self.assertIn('additional_types=track,episode', path)
                return {'items': [{'item': {'uri': uri}} for uri in current], 'next': None}
            if path.endswith('/items'):
                self.assertEqual(method, 'PUT')
                current[:] = data['uris']
                replacements.append(list(current))
                return {'snapshot_id': 'example'}
            return {'owner': {'id': 'fictional-owner'}, 'description': '[walkasjesus-step-1-en]'}

        client.request.side_effect = request
        uris = [f'spotify:track:{TRACK}', f'spotify:episode:{OTHER}']
        sync_playlist(client, self.document['steps'][0], [*uris, uris[0]], 'test-1')
        sync_playlist(client, self.document['steps'][0], uris, 'test-1')
        self.assertEqual(ids, [PLAYLIST])
        self.assertEqual(current, uris)
        self.assertEqual(replacements, [uris])
        self.assertFalse(any(call.kwargs.get('method') == 'DELETE' for call in client.request.call_args_list))
        self.assertEqual(SpotifyStepPlaylist.objects.get(language='en').playlist_id, PLAYLIST)
        self.assertEqual(SpotifyStepPlaylist.objects.get(language='legacy').playlist_id, OTHER)
        sync_playlist(client, self.document['steps'][0], [], 'test-2')
        self.assertEqual(current, [])
        self.assertEqual(replacements, [uris, []])

    def test_uncertain_create_is_not_blindly_retried(self):
        SpotifyStepPlaylist.objects.create(step_id=1, creation_pending=True)
        client = Mock()
        client.request.return_value = {'items': [], 'next': None}
        with self.assertRaises(SpotifyError):
            sync_playlist(client, self.document['steps'][0], [f'spotify:track:{TRACK}'], 'test-1')
        self.assertTrue(all(call.kwargs.get('method', 'GET') == 'GET' for call in client.request.call_args_list))

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    def test_created_and_updated_playlist_metadata_follow_the_profile_language(self):
        SpotifyConnection.objects.create(
            language='nl', client_id='fictional-dutch-client', owner_id='fictional-owner',
            encrypted_tokens=self.connection.encrypted_tokens,
        )
        step = {'id': 1, 'translations': {'en': {'title': 'Repent and believe the gospel'}}}
        for language, expected_name, expected_description in (
            ('en', 'Walk as Jesus - Step 1: Repent and believe the gospel',
             'Songs and podcasts for step 1. Media languages: en. [walkasjesus-step-1-en]'),
            ('nl', 'Wandel als Jezus - Stap 1: Bekeer u en geloof het evangelie',
             'Liederen en podcasts voor stap 1. Mediatalen: nl, en. [walkasjesus-step-1-nl]'),
        ):
            with self.subTest(language=language), override(language):
                client = Mock()
                writes = []
                marker = f'[walkasjesus-step-1-{language}]'

                def request(path, *, method='GET', data=None):
                    if path.startswith('me/playlists?') or '/items?' in path:
                        return {'items': [], 'next': None}
                    if method != 'GET':
                        writes.append(data)
                    if path == 'me/playlists':
                        return {'id': PLAYLIST}
                    return {'owner': {'id': 'fictional-owner'}, 'description': marker}

                client.request.side_effect = request
                sync_playlist(client, step, [], 'test-1')
                self.assertEqual(len(writes), 2)
                for payload in writes:
                    self.assertEqual(payload['name'], expected_name)
                    self.assertEqual(payload['description'], expected_description)

    def test_existing_playlist_with_another_language_marker_is_never_modified(self):
        SpotifyStepPlaylist.objects.create(step_id=1, playlist_id=PLAYLIST)
        client = Mock()
        client.request.return_value = {
            'owner': {'id': 'fictional-owner'}, 'description': '[walkasjesus-step-1-nl]',
        }
        with self.assertRaises(SpotifyError):
            sync_playlist(client, self.document['steps'][0], [f'spotify:track:{TRACK}'], 'test-1')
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
        podcast = LawOfMessiahDrawing.objects.create(
            commandment=self.step, media_type='podcast', title='Example episode', author='Fictional show',
            url='https://youtu.be/jNQXAC9IVRw', is_public=True, language='en',
        )
        SpotifySongMatch.objects.create(source_key=source_key(song_source(podcast)), status='matched', track_id=OTHER)
        SpotifyStepPlaylist.objects.create(step_id=1, playlist_id=PLAYLIST, synced_at=timezone.now(),
                                          catalog_revision=playlist_revision(self.step, step_audio(self.step)))
        LawOfMessiahDrawing.objects.create(commandment=self.step, media_type='song', title='Private song',
                                          author='Private author', url='https://example.invalid/private', is_public=False)
        LawOfMessiahDrawing.objects.create(commandment=self.step, media_type='podcast', title='Private podcast',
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
        self.assertEqual(response.json()['podcasts'][0]['spotify_url'], f'https://open.spotify.com/episode/{OTHER}')
        self.assertNotIn('fictional-access', response.content.decode())
        self.assertNotIn('Private song', response.content.decode())
        self.assertEqual(len(response.json()['songs']), 1)
        self.assertEqual(len(response.json()['podcasts']), 1)
        SpotifySongMatch.objects.update(checked_at=timezone.now() - timedelta(days=40))
        SpotifyStepPlaylist.objects.update(synced_at=timezone.now() - timedelta(days=40))
        with patch('walkasjesus_app.lib.spotify.http_json') as request:
            aged = self.client.get(url).json()
        request.assert_not_called()
        self.assertEqual(aged['songs'][0]['spotify_url'], f'https://open.spotify.com/track/{TRACK}')
        self.assertEqual(aged['playlist_url'], f'https://open.spotify.com/playlist/{PLAYLIST}')
        self.assertFalse(aged['pending'])
        self.assertEqual(self.client.get('/api/mobile/v1/steps/78/songs/').status_code, 404)

    @patch('walkasjesus_app.management.commands.sync_spotify.sync_playlist')
    @patch('walkasjesus_app.management.commands.sync_spotify.match_podcast', return_value=('matched', OTHER))
    @patch('walkasjesus_app.management.commands.sync_spotify.match_song', return_value=('matched', TRACK))
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_sync_includes_podcasts_in_the_same_step_playlist(self, factory, songs, podcasts, playlist):
        LawOfMessiahDrawing.objects.create(
            commandment=self.step, media_type='podcast', title='Example episode', author='Example show',
            url='https://youtu.be/jNQXAC9IVRw', is_public=True, language='en',
        )
        call_command('sync_spotify', step=1, create_missing=True, stdout=io.StringIO())
        songs.assert_called_once()
        podcasts.assert_called_once()
        self.assertEqual(playlist.call_args.args[2], [f'spotify:track:{TRACK}', f'spotify:episode:{OTHER}'])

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

    def test_shared_previews_offer_only_available_services_and_preserve_aged_matches(self):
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
        SpotifySongMatch.objects.filter(pk=match.pk).update(checked_at=timezone.now() - timedelta(days=40))
        expired = song_section([self.resource])
        self.assertEqual(expired['version'], paired['version'])
        self.assertEqual(expired['items'][0]['spotify'], f'https://open.spotify.com/track/{TRACK}')
        with self.assertNumQueries(2):
            song_section([self.resource] * 20)

    def test_podcast_sections_use_separate_matches_and_unique_shared_control_ids(self):
        SpotifySongMatch.objects.create(source_key=source_key(self.source), status='matched', track_id=TRACK)
        songs = song_section([self.resource])
        podcasts = song_section([self.resource], media_type='podcast')
        self.assertIsNone(podcasts['items'][0]['spotify'])
        source = song_source(self.resource, 'podcast')
        SpotifySongMatch.objects.create(source_key=source_key(source), status='matched', track_id=OTHER)
        podcasts = song_section([self.resource], media_type='podcast')
        self.assertEqual(podcasts['items'][0]['spotify_embed'], f'https://open.spotify.com/embed/episode/{OTHER}')
        song_html = render_to_string('shared/_song_previews.html', {'music': songs})
        podcast_html = render_to_string('shared/_song_previews.html', {'music': podcasts})
        self.assertIn('id="music-song-players"', song_html)
        self.assertIn('id="music-podcast-players"', podcast_html)
        self.assertIn('aria-controls="music-podcast-players"', podcast_html)
        self.assertIn('aria-labelledby="music-podcast-youtube"', podcast_html)
        self.assertEqual(podcast_html.count('data-music-provider='), 2)

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    def test_playlist_and_public_media_are_isolated_by_interface_language(self):
        LawOfMessiahDrawing.objects.create(
            commandment=self.step, media_type='podcast', title='Dutch episode', author='Dutch show',
            url='https://youtu.be/jNQXAC9IVRw', is_public=True, language='nl',
        )
        for language in ('unknown', 'any', 'fr'):
            LawOfMessiahDrawing.objects.create(
                commandment=self.step, media_type='song', title='Outside playlist', author='Artist',
                url=f'https://example.invalid/{language}', is_public=True, language=language,
            )
        keys = []
        for language, playlist_id in (('en', PLAYLIST), ('nl', OTHER)):
            with override(language):
                keys.append(source_key(self.source))
                sources = step_audio(self.step)
                self.assertEqual(len(sources), 1 if language == 'en' else 2)
                for source in sources:
                    SpotifySongMatch.objects.create(source_key=source_key(source), status='matched', track_id=TRACK)
                SpotifyStepPlaylist.objects.create(
                    step_id=1, language=language, playlist_id=playlist_id, synced_at=timezone.now(),
                    catalog_revision=playlist_revision(self.step, sources),
                )
                self.assertEqual(song_section([self.resource], self.step)['playlist_url'],
                                 f'https://open.spotify.com/playlist/{playlist_id}')
            response = self.client.get('/api/mobile/v1/steps/1/songs/', {'language': language})
            self.assertEqual(response.json()['language'], language)
            self.assertEqual(response.json()['playlist_url'], f'https://open.spotify.com/playlist/{playlist_id}')
            self.assertEqual(len(response.json()['songs']), 1)
            self.assertEqual(len(response.json()['podcasts']), 0 if language == 'en' else 1)
        self.assertNotEqual(*keys)
        self.client.cookies['django_language'] = 'nl'
        self.assertEqual(self.client.get('/api/mobile/v1/steps/1/songs/').json()['language'], 'en')
        self.assertEqual(self.client.get('/api/mobile/v1/steps/1/songs/', {'language': 'xx'}).status_code, 400)

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    @patch('walkasjesus_app.lib.spotify.http_json')
    def test_oauth_binds_the_selected_app_to_its_language_and_rejects_configuration_changes(self, request):
        admin = get_user_model().objects.create_superuser(username='locale-admin', password='fictional-password')
        self.client.force_login(admin)
        url = '/admin_portal/spotify/connect/'
        original_tokens = self.connection.encrypted_tokens
        response = self.client.get(url, {'language': 'nl'})
        self.assertEqual(parse_qs(urlsplit(response['Location']).query)['client_id'], ['fictional-dutch-client'])
        state = self.client.session['spotify_authorization']['state']
        request.side_effect = [
            {'access_token': 'fictional-dutch', 'refresh_token': 'fictional-refresh', 'expires_in': 3600},
            {'id': 'fictional-dutch-owner'},
        ]
        response = self.client.get('/admin_portal/spotify/callback/', {'state': state, 'code': 'example', 'language': 'en'})
        self.assertEqual(response.status_code, 200)
        dutch = SpotifyConnection.objects.get(language='nl')
        self.assertEqual(dutch.client_id, 'fictional-dutch-client')
        self.assertEqual(request.call_args_list[0].kwargs['data']['client_id'], 'fictional-dutch-client')
        self.connection.refresh_from_db()
        self.assertEqual(self.connection.encrypted_tokens, original_tokens)
        self.client.get(url, {'language': 'nl'})
        state = self.client.session['spotify_authorization']['state']
        request.reset_mock()
        with override_settings(SPOTIFY_PROFILES={**PROFILES, 'nl': {**PROFILES['nl'], 'client_id': 'changed'}}):
            self.assertEqual(self.client.get('/admin_portal/spotify/callback/',
                                            {'state': state, 'code': 'example'}).status_code, 400)
        request.assert_not_called()
        self.assertEqual(self.client.get(url, {'language': 'xx'}).status_code, 400)

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    @patch('walkasjesus_app.lib.spotify.build_opener')
    def test_quota_and_token_configuration_failures_do_not_cross_language_connections(self, opener):
        dutch = SpotifyConnection.objects.create(
            language='nl', client_id='fictional-dutch-client', owner_id='fictional-owner',
            encrypted_tokens=self.connection.encrypted_tokens,
        )
        opener.return_value.open.side_effect = HTTPError(
            'https://api.spotify.com/v1/search', 429, 'rate limited',
            {'Retry-After': '120'}, io.BytesIO(b'{"reason":"QUOTA_EXCEEDED"}'),
        )
        with override('nl'), self.assertRaises(SpotifyError):
            http_json('https://api.spotify.com/v1/search')
        dutch.refresh_from_db()
        self.connection.refresh_from_db()
        self.assertEqual(dutch.last_error, 'quota_exceeded')
        self.assertEqual(self.connection.last_error, '')
        with patch('walkasjesus_app.lib.spotify.http_json', return_value={}) as request:
            SpotifyClient(language='en').request('me')
            self.assertEqual(request.call_args.kwargs['token'], 'fictional-access')
            with self.assertRaises(SpotifyError):
                SpotifyClient(language='nl').request('me')
            self.assertEqual(request.call_count, 1)

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    @patch('walkasjesus_app.management.commands.sync_spotify.sync_playlist')
    @patch('walkasjesus_app.management.commands.sync_spotify.match_podcast', return_value=('matched', OTHER))
    @patch('walkasjesus_app.management.commands.sync_spotify.match_song', return_value=('matched', TRACK))
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_command_syncs_each_language_selection_and_clears_an_empty_existing_playlist(self, factory, songs, podcasts, playlist):
        dutch = SpotifyConnection.objects.create(
            language='nl', client_id='fictional-dutch-client', owner_id='fictional-owner',
            encrypted_tokens=self.connection.encrypted_tokens,
        )
        resource = LawOfMessiahDrawing.objects.create(
            commandment=self.step, media_type='podcast', title='Dutch episode', author='Dutch show',
            url='https://youtu.be/jNQXAC9IVRw', is_public=True, language='nl',
        )
        selections = []
        playlist.side_effect = lambda client, step, uris, revision, **kwargs: selections.append((get_language(), uris))
        call_command('sync_spotify', step=1, create_missing=True, stdout=io.StringIO())
        self.assertEqual(selections, [
            ('en', [f'spotify:track:{TRACK}']),
            ('nl', [f'spotify:track:{TRACK}', f'spotify:episode:{OTHER}']),
        ])
        self.assertEqual(songs.call_count, 2)
        podcasts.assert_called_once()
        self.resource.delete()
        resource.delete()
        SpotifyStepPlaylist.objects.create(step_id=1, language='en', playlist_id=PLAYLIST)
        call_command('sync_spotify', step=1, language='en', stdout=io.StringIO())
        self.assertEqual(selections[-1], ('en', []))
        dutch.last_error = 'quota_exceeded'
        dutch.save(update_fields=['last_error'])
        with self.assertRaises(CommandError):
            call_command('sync_spotify', step=1, stdout=io.StringIO())
        self.connection.refresh_from_db()
        self.assertEqual(self.connection.last_error, '')

    def test_unchanged_playlist_has_zero_calls_and_periodic_checks_do_not_write_metadata(self):
        step = self.document['steps'][0]
        uris = [f'spotify:track:{TRACK}']
        metadata, _, fingerprint = playlist_content(step, uris)
        stored = SpotifyStepPlaylist.objects.create(
            step_id=1, playlist_id=PLAYLIST, synced_at=timezone.now(), catalog_revision='test-1',
            content_hash=fingerprint,
        )
        client = Mock()
        self.assertFalse(sync_playlist(client, step, uris, 'test-1'))
        client.request.assert_not_called()
        SpotifyStepPlaylist.objects.filter(pk=stored.pk).update(synced_at=timezone.now() - timedelta(days=31))
        client.request.side_effect = [
            {**metadata, 'owner': {'id': 'fictional-owner'}},
            {'items': [{'item': {'uri': uris[0]}}], 'next': None},
        ]
        self.assertTrue(sync_playlist(client, step, uris, 'test-1'))
        self.assertEqual(client.request.call_count, 2)
        self.assertTrue(all(call.kwargs.get('method', 'GET') == 'GET' for call in client.request.call_args_list))
        client.reset_mock()
        self.assertFalse(sync_playlist(client, step, uris, 'test-1'))
        client.request.assert_not_called()

    def test_playlist_order_and_metadata_changes_are_not_skipped(self):
        step = self.document['steps'][0]
        uris = [f'spotify:track:{TRACK}', f'spotify:track:{OTHER}']
        metadata, _, fingerprint = playlist_content(step, uris)
        stored = SpotifyStepPlaylist.objects.create(
            step_id=1, playlist_id=PLAYLIST, synced_at=timezone.now(), catalog_revision='test-1',
            content_hash=fingerprint,
        )
        client = Mock()
        client.request.side_effect = [
            {**metadata, 'owner': {'id': 'fictional-owner'}},
            {'items': [{'item': {'uri': uri}} for uri in uris], 'next': None},
            {},
        ]
        self.assertTrue(sync_playlist(client, step, list(reversed(uris)), 'test-1'))
        self.assertEqual(client.request.call_count, 3)
        self.assertEqual(client.request.call_args.kwargs['data'], {'uris': list(reversed(uris))})
        stored.refresh_from_db()
        self.assertNotEqual(stored.content_hash, fingerprint)
        changed_step = {'id': 1, 'translations': {'en': {'title': 'Changed title'}}}
        client.reset_mock()
        client.request.side_effect = [
            {**metadata, 'owner': {'id': 'fictional-owner'}}, {},
            {'items': [{'item': {'uri': uri}} for uri in reversed(uris)], 'next': None},
        ]
        self.assertTrue(sync_playlist(client, changed_step, list(reversed(uris)), 'test-1'))
        self.assertEqual(client.request.call_args_list[1].kwargs['method'], 'PUT')
        self.assertIn('Changed title', client.request.call_args_list[1].kwargs['data']['name'])
        self.assertEqual(client.request.call_count, 3)

    @patch('walkasjesus_app.management.commands.sync_spotify.sync_playlist')
    @patch('walkasjesus_app.management.commands.sync_spotify.match_song', return_value=('matched', TRACK))
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_creation_requires_opt_in_and_rechecks_are_explicit(self, factory, songs, playlist):
        call_command('sync_spotify', step=1, stdout=io.StringIO())
        songs.assert_called_once()
        playlist.assert_not_called()
        call_command('sync_spotify', step=1, create_missing=True, stdout=io.StringIO())
        playlist.assert_called_once()
        self.assertEqual(songs.call_count, 1)
        call_command('sync_spotify', step=1, recheck=True, stdout=io.StringIO())
        self.assertEqual(songs.call_count, 2)
        SpotifySongMatch.objects.update(checked_at=timezone.now() - timedelta(days=31))
        call_command('sync_spotify', step=1, changed_only=True, stdout=io.StringIO())
        self.assertEqual(songs.call_count, 2)
        call_command('sync_spotify', step=1, stdout=io.StringIO())
        self.assertEqual(songs.call_count, 3)

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    @patch('walkasjesus_app.management.commands.sync_spotify.sync_playlist', return_value=True)
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_daily_limit_is_shared_and_oldest_work_gets_priority_in_both_languages(self, factory, playlist):
        SpotifyConnection.objects.create(
            language='nl', client_id=PROFILES['nl']['client_id'], owner_id='fictional-owner',
            encrypted_tokens=self.connection.encrypted_tokens,
        )
        for step_id in range(1, 8):
            step = self.step if step_id == 1 else Commandment.objects.create(pk=step_id, title=f'Step {step_id}')
            for language in PROFILES:
                with override(language):
                    SpotifySongMatch.objects.get_or_create(source_key=source_key(self.source), defaults={
                        'status': 'matched', 'track_id': TRACK,
                    })
                    SpotifyStepPlaylist.objects.create(
                        step_id=step.pk, language=language, playlist_id=PLAYLIST,
                        synced_at=timezone.now() - timedelta(days=step_id),
                    )
        calls = []
        playlist.side_effect = lambda client, step, uris, revision, **kwargs: calls.append((get_language(), step['id']))
        call_command('sync_spotify', limit=2, stdout=io.StringIO())
        self.assertEqual(calls, [('en', 7), ('nl', 7)])
        self.assertEqual(playlist.call_count, 2)
        calls.clear()
        call_command('sync_spotify', limit=10, stdout=io.StringIO())
        self.assertEqual(calls, [(language, step_id) for language in PROFILES for step_id in (7, 6, 5, 4, 3)])
        factory.return_value.request.assert_not_called()
        with self.assertRaises(CommandError):
            call_command('sync_spotify', limit=-1, stdout=io.StringIO())

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    @patch('walkasjesus_app.management.commands.sync_spotify.match_song')
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_rate_limit_stops_other_languages_and_preserves_previous_matches(self, factory, songs):
        SpotifyConnection.objects.create(
            language='nl', client_id=PROFILES['nl']['client_id'], owner_id='fictional-owner',
            encrypted_tokens=self.connection.encrypted_tokens,
        )
        match = SpotifySongMatch.objects.create(
            source_key=source_key(self.source), status='matched', track_id=TRACK,
        )
        SpotifySongMatch.objects.update(checked_at=timezone.now() - timedelta(days=31))
        retry = timezone.now() + timedelta(minutes=2)
        songs.side_effect = SpotifyError('Rate limited', retry_at=retry)
        with self.assertRaises(CommandError):
            call_command('sync_spotify', stdout=io.StringIO())
        songs.assert_called_once()
        self.assertEqual(factory.call_count, 1)
        match.refresh_from_db()
        self.assertEqual(match.track_id, TRACK)
        self.connection.refresh_from_db()
        self.assertIsNone(self.connection.sync_owner)
        self.assertEqual(self.connection.retry_at, retry)
        factory.reset_mock()
        with self.assertRaises(CommandError):
            call_command('sync_spotify', stdout=io.StringIO())
        factory.assert_not_called()
        self.connection.retry_at = None
        self.connection.last_error = ''
        self.connection.save(update_fields=['retry_at', 'last_error'])
        SpotifyConnection.objects.filter(language='nl').update(last_error='quota_exceeded')
        with self.assertRaises(CommandError):
            call_command('sync_spotify', stdout=io.StringIO())
        factory.assert_not_called()

    @override_settings(SPOTIFY_PROFILES=PROFILES)
    @patch('walkasjesus_app.management.commands.sync_spotify.Command.sync_language')
    def test_failed_language_cannot_exceed_shared_budget_and_unused_work_is_reassigned(self, synchronize):
        synchronize.side_effect = [CommandError('Failed after partial work'), 2]
        with self.assertRaises(CommandError):
            call_command('sync_spotify', limit=4, stdout=io.StringIO())
        self.assertEqual([call.args[1]['limit'] for call in synchronize.call_args_list], [2, 2])
        synchronize.reset_mock()
        synchronize.side_effect = [1, 3]
        call_command('sync_spotify', limit=4, stdout=io.StringIO())
        self.assertEqual([call.args[1]['limit'] for call in synchronize.call_args_list], [2, 3])

    @patch('walkasjesus_app.management.commands.sync_spotify.match_song')
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_unchanged_command_skips_searches_and_playlist_requests(self, factory, songs):
        SpotifySongMatch.objects.create(source_key=source_key(self.source), status='matched', track_id=TRACK)
        _, _, fingerprint = playlist_content(self.document['steps'][0], [f'spotify:track:{TRACK}'])
        SpotifyStepPlaylist.objects.create(
            step_id=1, playlist_id=PLAYLIST, synced_at=timezone.now(), content_hash=fingerprint,
            catalog_revision=playlist_revision(self.step, step_audio(self.step)),
        )
        output = io.StringIO()
        call_command('sync_spotify', limit=10, stdout=output)
        songs.assert_not_called()
        factory.return_value.request.assert_not_called()
        self.assertIn('Work items processed: 0', output.getvalue())

    @patch('walkasjesus_app.management.commands.sync_spotify.match_song', return_value=('matched', TRACK))
    @patch('walkasjesus_app.management.commands.sync_spotify.SpotifyClient')
    def test_recheck_searches_a_song_shared_by_steps_only_once(self, factory, songs):
        second = Commandment.objects.create(pk=2, title='Step 2')
        LawOfMessiahDrawing.objects.create(
            commandment=second, media_type='song', title=SONG['title'], author=SONG['author'],
            url=SONG['url'], is_public=True, language='en',
        )
        output = io.StringIO()
        call_command('sync_spotify', recheck=True, limit=2, stdout=output)
        songs.assert_called_once()
        self.assertIn('Work items processed: 2', output.getvalue())
