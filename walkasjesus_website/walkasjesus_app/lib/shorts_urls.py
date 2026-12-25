import re
from urllib.parse import urlsplit

from django.utils.translation import gettext_lazy as _

SHORTS_URL_ERROR = _('Enter a valid YouTube Shorts, Instagram Reel, TikTok video or Facebook Reel link.')


def is_short_video_url(value, *, allow_youtube_embed=False):
    try:
        url = urlsplit(value)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.port is not None:
            return False
        host = url.hostname.lower()
        path = url.path
        if host in {'youtube.com', 'www.youtube.com', 'm.youtube.com'}:
            kinds = 'shorts|embed' if allow_youtube_embed else 'shorts'
            return bool(re.fullmatch(rf'/(?:{kinds})/[A-Za-z0-9_-]{{11}}/?', path))
        if host in {'instagram.com', 'www.instagram.com', 'm.instagram.com'}:
            return bool(re.fullmatch(r'/reels?/[A-Za-z0-9_-]{1,32}/?', path))
        if host in {'tiktok.com', 'www.tiktok.com', 'm.tiktok.com'}:
            return bool(re.fullmatch(r'/@[A-Za-z0-9._]{1,24}/video/[0-9]{16,22}/?', path))
        if host in {'vm.tiktok.com', 'vt.tiktok.com'}:
            return bool(re.fullmatch(r'/[A-Za-z0-9]{5,32}/?', path))
        if host in {'facebook.com', 'www.facebook.com', 'm.facebook.com'}:
            return bool(re.fullmatch(r'/(?:reel/[0-9]{1,32}|share/r/[A-Za-z0-9]{1,32})/?', path))
    except (TypeError, ValueError):
        return False
    return False
