import io
import json
from unittest.mock import patch
from urllib.error import HTTPError

from django.test import TestCase, override_settings
from django.core.cache import cache
from django.urls import reverse

from .lib.instagram_embed import instagram_reel_url
from .models import Commandment, LawOfMessiahDrawing


@override_settings(INSTAGRAM_GRAPH_VERSION='v27.0')
class InstagramEmbedTests(TestCase):
    def setUp(self):
        cache.clear()
        step = Commandment.objects.create(id=1211, title='Step', title_negative='Step')
        self.medium = LawOfMessiahDrawing.objects.create(
            commandment=step, media_type='shorts', title='Reel', language='en', is_public=True,
            url='https://www.instagram.com/reels/DhQNtYFN9iV?tracking=1',
        )
        self.endpoint = reverse('commandments:instagram_embed', args=['DhQNtYFN9iV'])
        self.canonical = 'https://www.instagram.com/reel/DhQNtYFN9iV/'

    @patch('walkasjesus_app.lib.instagram_embed.build_opener')
    def test_tokenless_oembed_caches_only_verified_render_html(self, opener):
        html = (f'<blockquote class="instagram-media" data-instgrm-permalink="{self.canonical}"></blockquote>'
                '<script>alert("untrusted")</script>')
        for _ in range(2):
            opener.return_value.open.return_value.__enter__.return_value = io.BytesIO(json.dumps({'html': html}).encode())
            response = self.client.get(self.endpoint)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Cache-Control'], 'no-store')
            self.assertIn('https://www.instagram.com/embed.js', response.json()['html'])
            self.assertNotIn('untrusted', response.json()['html'])
            self.assertNotIn('test-secret', response.content.decode())
        self.assertEqual(opener.return_value.open.call_count, 1)
        request = opener.return_value.open.call_args.args[0]
        self.assertNotIn('tracking', request.full_url)
        self.assertNotIn('access_token', request.full_url)

    @patch('walkasjesus_app.lib.instagram_embed.build_opener')
    def test_private_or_missing_media_never_contact_meta(self, opener):
        self.medium.is_public = False
        self.medium.save()
        self.assertEqual(self.client.get(self.endpoint).status_code, 404)
        self.assertEqual(self.client.get(reverse('commandments:instagram_embed', args=['missing'])).status_code, 404)
        opener.assert_not_called()

    @patch('walkasjesus_app.lib.instagram_embed.build_opener')
    def test_provider_error_does_not_expose_token(self, opener):
        opener.return_value.open.side_effect = HTTPError('https://provider.invalid/?access_token=test-secret', 403, '', {}, None)
        with self.assertLogs('walkasjesus_app.lib.instagram_embed', level='WARNING') as logs:
            response = self.client.get(self.endpoint)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('test-secret', ' '.join(logs.output))

    @override_settings(INSTAGRAM_GRAPH_VERSION='invalid')
    @patch('walkasjesus_app.lib.instagram_embed.build_opener')
    def test_invalid_version_is_explicit(self, opener):
        self.assertEqual(self.client.get(self.endpoint).status_code, 503)
        opener.assert_not_called()

    @patch('walkasjesus_app.lib.instagram_embed.cache.add', return_value=False)
    @patch('walkasjesus_app.lib.instagram_embed.build_opener')
    def test_budget_exhaustion_does_not_contact_meta(self, opener, _add):
        self.assertEqual(self.client.get(self.endpoint).status_code, 503)
        opener.assert_not_called()

    def test_urls_are_canonical_and_strict(self):
        self.assertEqual(instagram_reel_url(self.medium.url), self.canonical)
        for url in ('https://instagram.com.evil.example/reel/DhQNtYFN9iV/',
                    'https://user@instagram.com/reel/DhQNtYFN9iV/', 'https://instagram.com/p/abc/'):
            self.assertEqual(instagram_reel_url(url), '')

    @patch('walkasjesus_app.lib.instagram_embed.build_opener')
    def test_mismatched_or_oversized_provider_response_is_rejected(self, opener):
        for body in (json.dumps({'html': '<blockquote class="instagram-media" data-instgrm-permalink="https://www.instagram.com/reel/other/"></blockquote>'}).encode(),
                     b'x' * 131073):
            opener.return_value.open.return_value.__enter__.return_value = io.BytesIO(body)
            self.assertEqual(self.client.get(self.endpoint).status_code, 503)
