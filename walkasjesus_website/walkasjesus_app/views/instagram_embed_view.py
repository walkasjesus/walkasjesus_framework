from django.http import JsonResponse
from django.views import View

from walkasjesus_app.lib.instagram_embed import EmbedUnavailable, instagram_embed_html, instagram_reel_url
from walkasjesus_app.models import LawOfMessiahDrawing


class InstagramEmbedView(View):
    def get(self, request, shortcode):
        canonical = instagram_reel_url(f'https://www.instagram.com/reel/{shortcode}/')
        public = canonical and any(
            instagram_reel_url(url) == canonical
            for url in LawOfMessiahDrawing.objects.filter(
                is_public=True, media_type='shorts', url__contains=shortcode,
            ).values_list('url', flat=True)
        )
        if not public:
            response = JsonResponse({'detail': 'Public Reel not found.'}, status=404)
        else:
            try:
                response = JsonResponse({'html': instagram_embed_html(canonical)})
            except EmbedUnavailable:
                response = JsonResponse({'detail': 'Instagram player is unavailable.'}, status=503)
        response['Cache-Control'] = 'no-store'
        return response
