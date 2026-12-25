import os
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import translation

from walkasjesus_website.middleware import GeoLocationRedirectMiddleware


@patch.dict(os.environ, {'GEO_REDIRECT_ENABLED': 'true'})
@override_settings(
    GEO_REDIRECT_ENABLED=True,
    GEO_REDIRECT_NL_DOMAIN='acc.wandelalsjezus.nl',
    GEO_REDIRECT_EN_DOMAIN='acc.walkasjesus.org',
    ALLOWED_HOSTS=['acc.wandelalsjezus.nl', 'acc.walkasjesus.org'],
)
class MobileGeoRedirectTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = GeoLocationRedirectMiddleware(lambda request: None)

    def test_mobile_api_is_not_redirected_for_either_method(self):
        with translation.override('en'):
            for method, path in (
                ('get', '/api/mobile/v1/steps/1/songs/?language=en'),
                ('post', '/api/mobile/v1/question-review/123/'),
            ):
                with self.subTest(method=method):
                    request = getattr(self.factory, method)(path, HTTP_HOST='acc.wandelalsjezus.nl', secure=True)
                    self.assertIsNone(self.middleware.process_request(request))

    def test_other_paths_still_redirect(self):
        with translation.override('en'):
            for path in ('/step/1/', '/api/mobile/v10/'):
                with self.subTest(path=path):
                    request = self.factory.get(path, HTTP_HOST='acc.wandelalsjezus.nl', secure=True)
                    response = self.middleware.process_request(request)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response.url, f'https://acc.walkasjesus.org{path}')
