"""
URL configuration for entertainment project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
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
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from django.views.generic.base import RedirectView
from django.contrib.staticfiles.storage import staticfiles_storage
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods


@require_http_methods(["GET"])
def chrome_devtools_manifest(request):
    """Handle Chrome DevTools PWA manifest request"""
    return JsonResponse({
        "version": "1.0",
        "app_id": "entertainment-list",
        "app_name": "Entertainment List"
    })

@require_http_methods(["GET"])
def well_known_handler(request, path):
    """Handle various .well-known requests"""
    if path == "appspecific/com.chrome.devtools.json":
        return chrome_devtools_manifest(request)
    
    # Return empty JSON for other .well-known requests to avoid 404s
    return JsonResponse({}, status=204)

@require_http_methods(["GET"])
def healthz(request):
    """Liveness/readiness probe for container healthchecks: verifies DB and cache are reachable.

    Also reports how many Django Q clusters are alive (informational only, so a dead
    worker shows up here without failing the web container's healthcheck).
    """
    from django.core.cache import cache
    from django.db import connection

    try:
        connection.ensure_connection()
        cache.get('healthz')
    except Exception:
        return JsonResponse({'status': 'unavailable'}, status=503)

    try:
        from django_q.conf import Conf
        from django_q.status import Stat
        task_clusters = sum(1 for stat in Stat.get_all() if stat.status != Conf.STOPPED)
    except Exception:
        task_clusters = None
    return JsonResponse({'status': 'ok', 'task_clusters': task_clusters})

# The site is private (friends only): nothing should be indexed, archived or used
# as AI training data. "User-agent: *" already covers everyone; the AI crawlers are
# also named because some only obey a group addressed to them. robots.txt is a
# request, not a lock: Traefik additionally sends `X-Robots-Tag: noindex` and
# rejects the AI/scraper user agents outright (traefik/dynamic_conf.yml).
ROBOTS_AI_AGENTS = [
    'GPTBot', 'ChatGPT-User', 'OAI-SearchBot', 'ClaudeBot', 'Claude-User', 'Claude-SearchBot',
    'Claude-Web', 'anthropic-ai', 'CCBot', 'Google-Extended', 'Google-CloudVertexBot',
    'Applebot-Extended', 'Bytespider', 'PerplexityBot', 'Perplexity-User', 'Amazonbot',
    'meta-externalagent', 'meta-externalfetcher', 'meta-webindexer', 'FacebookBot',
    'cohere-ai', 'cohere-training-data-crawler', 'Diffbot', 'AI2Bot', 'Ai2Bot-Dolma',
    'MistralAI-User', 'DuckAssistBot', 'YouBot', 'Timpibot', 'ImagesiftBot', 'Omgilibot',
    'PanguBot', 'Webzio-Extended', 'img2dataset', 'FirecrawlAgent',
]


@require_http_methods(["GET"])
def robots_txt(request):
    """Disallow everything for every crawler (no sitemap: the site is not meant to be found)."""
    from django.http import HttpResponse

    lines = []
    for agent in ROBOTS_AI_AGENTS + ['*']:
        lines += [f'User-agent: {agent}', 'Disallow: /', '']
    return HttpResponse('\n'.join(lines), content_type='text/plain')

urlpatterns = [
    path('healthz', healthz, name='healthz'),
    path('admin/', admin.site.urls),
    
    # Custom auth appv
    path('', include('custom_auth.urls')),
    path('movies/', include('movies.urls')),
    path('tvshows/', include('tvshows.urls')),
    path('books/', include('books.urls')),
    path('music/', include('music.urls')),
    path('games/', include('games.urls')),
    path('api/notifications/', include('notifications.urls')),
    path('stremio/', include('stremio.urls')),
    path('explorer/', include('explorer.urls')),
    path('kebab/', include('recap.urls')),
    
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),    path('api/schema/swagger-ui/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/schema/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),    path('favicon.ico', RedirectView.as_view(url=staticfiles_storage.url('favicon/favicon.ico'))),
    
    # Chrome DevTools PWA support and other .well-known requests
    path('.well-known/appspecific/com.chrome.devtools.json', chrome_devtools_manifest, name='chrome-devtools-manifest'),
    path('.well-known/<path:path>', well_known_handler, name='well-known-handler'),

    # robots.txt: disallow all crawling (no sitemap on purpose)
    path('robots.txt', robots_txt, name='robots_txt'),

]

# Project-wide 404 handler (Win98-styled). Rendered whenever a page 404s,
# including movie/TV pages whose TMDB id has gone stale.
handler404 = 'movies.views.tmdb_404'

if settings.DEBUG:
    try:
        import debug_toolbar
        urlpatterns += [
            path('__debug__/', include(debug_toolbar.urls)),
        ]
    except ImportError:
        pass
    
    try:
        urlpatterns += [
            path('silk/', include('silk.urls', namespace='silk')),
        ]
    except ImportError:
        pass
        
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
