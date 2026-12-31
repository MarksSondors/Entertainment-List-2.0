import json
import mimetypes
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils._os import safe_join
from django.utils.cache import patch_cache_control
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from . import services
from .models import Recap, RecapEntry

BOOT = '/*BOOT*/'
GROUP = 'deck-group.json'


def _visible(user, year):
    """The recap, or a 404 that looks the same whether it is closed or does not exist."""
    recap = get_object_or_404(Recap, year=year)
    if not services.can_see(recap, user):
        raise Http404
    return recap


def _path(recap, name, version=None):
    try:
        path = Path(safe_join(settings.RECAP_ROOT, str(recap.year), version or recap.version, name))
    except (SuspiciousFileOperation, ValueError):
        raise Http404
    if not path.is_file():
        raise Http404
    return path


def _decks(recap, user):
    """[(name on the log-on screen, file)]: your own and the group's. Nobody gets another person's, previewers included."""
    entries = recap.entries.exclude(deck='').select_related('user').filter(user=user)
    return [(e.user.username, e.deck) for e in entries] + [('Everyone', GROUP)]


@login_required
@ensure_csrf_cookie
@require_GET
def recap_page(request, year):
    recap = _visible(request.user, year)
    decks = _decks(recap, request.user)
    about = recap.texts.get('decks', {})
    boot = {
        'me': request.user.username,
        'decks': {name: {'url': services.file_url(recap, f), 'about': about.get(name, '')} for name, f in decks},
        'files': services.file_url(recap, 'x')[:-1],
        'home': reverse('discover_page'),
        'event': reverse('recap_event', args=[recap.year]),
        'watchlist': reverse('recap_watchlist', args=[recap.year]),
        'csrf': get_token(request),
        **services.watch_state(recap, request.user),
    }
    page = _path(recap, 'deck.html').read_text(encoding='utf-8')
    # "<" is escaped so no name can end the script block
    page = page.replace(BOOT, 'const SITE=' + json.dumps(boot).replace('<', '\\u003c') + ';', 1)
    response = HttpResponse(page)
    patch_cache_control(response, private=True, no_cache=True)
    return response


@login_required
@require_GET
def recap_file(request, year, version, name):
    recap = get_object_or_404(Recap, year=year)
    if not (name == 'wrap.js' and services.is_teased(recap)):
        recap = _visible(request.user, year)
    if name in ('deck.html', 'manifest.json'):
        raise Http404
    if name.startswith('deck-') and name not in {f for _, f in _decks(recap, request.user)}:
        raise Http404
    path = _path(recap, name, version)
    size = path.stat().st_size
    kind = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    # iPhones only play a video that can be asked for in pieces
    asked = re.fullmatch(r'bytes=(\d*)-(\d*)', request.headers.get('Range', ''))
    if asked and any(asked.groups()):
        first, last = asked.groups()
        start = int(first) if first else max(0, size - int(last))
        end = min(int(last), size - 1) if first and last else size - 1
        if start > end:
            return HttpResponse(status=416, headers={'Content-Range': f'bytes */{size}'})
        with path.open('rb') as f:
            f.seek(start)
            response = HttpResponse(f.read(end - start + 1), status=206, content_type=kind)
        response['Content-Range'] = f'bytes {start}-{end}/{size}'
    else:
        response = FileResponse(path.open('rb'), content_type=kind)
    response['Accept-Ranges'] = 'bytes'
    # the version is in the address, so a file never changes
    patch_cache_control(response, private=True, max_age=31536000, immutable=True)
    return response


@login_required
@require_GET
def recap_card(request, year, username):
    """The trading card behind a badge."""
    recap = _visible(request.user, year)
    entry = get_object_or_404(RecapEntry.objects.exclude(card=None), recap=recap, user__username=username)
    return JsonResponse({'card': entry.card, 'files': services.file_url(recap, 'x')[:-1]})


def _body(request):
    try:
        data = json.loads(request.body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@login_required
@require_POST
def recap_event(request, year):
    recap = _visible(request.user, year)
    field = {'opened': 'opened_at', 'finished': 'finished_at', 'badge': 'badge_seen_at'}.get(_body(request).get('event'))
    if not field:
        return JsonResponse({'error': 'Unknown event'}, status=400)
    entry = services.entry_for(recap, request.user)
    if not entry.since_opening(field):
        setattr(entry, field, timezone.now())
        entry.save(update_fields=[field])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def recap_watchlist(request, year):
    recap = _visible(request.user, year)
    data = _body(request)
    if not services.set_watchlist(recap, request.user, str(data.get('id', '')), bool(data.get('on'))):
        return JsonResponse({'error': 'Not a title from this recap'}, status=400)
    return JsonResponse({'ok': True})
