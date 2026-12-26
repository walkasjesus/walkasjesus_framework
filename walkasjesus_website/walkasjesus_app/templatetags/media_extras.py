from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
import re

from django import template
from django.utils.translation import get_language
from walkasjesus_app.lib.youtube_embed_validation import is_youtube_url as _is_youtube_url
from walkasjesus_app.lib.youtube_embed_validation import normalize_youtube_embed_url
from walkasjesus_app.lib.instagram_embed import instagram_reel_url

register = template.Library()
register.filter('instagram_reel_url', instagram_reel_url)


@register.filter
def instagram_shortcode(value):
    canonical = instagram_reel_url(value)
    return urlparse(canonical).path.split('/')[2] if canonical else ''


@register.filter
def tiktok_player_url(value):
    try:
        parsed = urlparse(str(value or '').strip())
        if (parsed.scheme != 'https' or parsed.hostname not in {'tiktok.com', 'www.tiktok.com', 'm.tiktok.com'}
                or parsed.username or parsed.password or parsed.port is not None):
            return ''
        match = re.fullmatch(r'/@[A-Za-z0-9._]{1,24}/video/([0-9]{16,22})/?', parsed.path)
        return f'https://www.tiktok.com/player/v1/{match.group(1)}' if match else ''
    except ValueError:
        return ''


@register.filter(name="is_youtube_url")
def is_youtube_url_filter(url):
    return _is_youtube_url(url)


@register.filter(name="is_http_url")
def is_http_url(url):
    try:
        parsed = urlparse(str(url or '').strip())
        return parsed.scheme in ('http', 'https') and bool(parsed.hostname)
    except ValueError:
        return False


def _normalize_language_code(language_code):
    if not language_code:
        return "en"

    normalized = str(language_code).split("-")[0].split("_")[0].lower()
    return normalized if len(normalized) == 2 else "en"


@register.filter(name="youtube_captions_url")
def youtube_captions_url(url, language_code=None):
    if not url:
        return url

    url = str(url)
    if not _is_youtube_url(url):
        return url

    url = normalize_youtube_embed_url(url)
    parsed = urlparse(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    query["cc_load_policy"] = ["1"]
    active_language = language_code or get_language()
    query["cc_lang_pref"] = [_normalize_language_code(active_language)]

    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))