"""walkasjesus_website URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/2.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path
from django.views.generic import TemplateView

from walkasjesus_app.sitemaps import CommandmentSitemap, LessonSitemap, StaticViewSitemap
from walkasjesus_app.views.mobile_catalog import mobile_catalog, mobile_drawing
from walkasjesus_app.views.mobile_media_review import mobile_media_removal, mobile_media_review
from walkasjesus_app.views.mobile_question_review import mobile_question_review, mobile_question_submitter_erasure
from walkasjesus_app.lib.spotify import authorization_view, spotify_callback, spotify_connect
from walkasjesus_app.views.song_services import public_step_songs

sitemaps = {
    'static': StaticViewSitemap,
    'commandments': CommandmentSitemap,
    'lessons': LessonSitemap,
}

urlpatterns = [
    path('api/mobile/v1/steps/<int:step_id>/songs/', public_step_songs, name='public-step-songs'),
    path('api/mobile/v1/catalog/', mobile_catalog, name='mobile-catalog'),
    path('api/mobile/v1/drawings/<int:drawing_id>/', mobile_drawing, name='mobile-drawing'),
    path('api/mobile/v1/media-review/<uuid:submission_id>/', mobile_media_review, name='mobile-media-review'),
    path('api/mobile/v1/media-review/<uuid:submission_id>/removal/', mobile_media_removal, name='mobile-media-removal'),
    path('api/mobile/v1/question-review/<uuid:submission_id>/', mobile_question_review, name='mobile-question-review'),
    path('api/mobile/v1/question-review/<uuid:submission_id>/erase-submitter/', mobile_question_submitter_erasure, name='mobile-question-submitter-erasure'),
    path('', include('walkasjesus_app.urls', namespace='commandments')),
    path('account/', include('account_app.urls', namespace='account')),
    path('rosetta/', include('rosetta.urls')),
    path('ckeditor5/', include('django_ckeditor_5.urls')),
    path('admin_portal/spotify/connect/', admin.site.admin_view(authorization_view(spotify_connect)), name='spotify-connect'),
    path('admin_portal/spotify/callback/', admin.site.admin_view(authorization_view(spotify_callback)), name='spotify-callback'),
    path('admin_portal/', admin.site.urls),
    path('i18n/', include('django.conf.urls.i18n')),
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='django.contrib.sitemaps.views.sitemap'),
    path('robots.txt', TemplateView.as_view(template_name='robots.txt', content_type='text/plain'), name='robots_txt'),
]

admin.site.site_header = "Walk as Jesus Admin Portal"
admin.site.site_title = "Walk as Jesus"
admin.site.index_title = "Home Administration Portal"

# Not sure why but all tuts only do this in debug mode,
# Is it something special, or just because it is recommended
# to use a different server for file serving?
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG:
    import debug_toolbar
    urlpatterns += [path('__debug__/', include(debug_toolbar.urls))]
