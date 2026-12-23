from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.conf import settings
from django.utils.translation import override
from django.views.decorators.http import require_GET

from walkasjesus_app.lib.song_services import song_collection, step_audio
from walkasjesus_app.models import Commandment
from walkasjesus_app.lib.spotify import playlist_language


@require_GET
def public_step_songs(request, step_id):
    step = get_object_or_404(Commandment, pk=step_id, pk__range=(1, 77))
    language = request.GET.get('language', settings.LANGUAGE_CODE.split('-')[0])
    if language not in settings.SPOTIFY_PROFILES:
        return JsonResponse({'detail': 'Unsupported Spotify language.'}, status=400)
    with override(playlist_language(language)):
        response = JsonResponse(song_collection(step_audio(step), step=step))
    response['Cache-Control'] = 'public, max-age=60'
    return response
