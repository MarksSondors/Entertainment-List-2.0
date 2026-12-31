"""What the recap shows on the site's own pages, and to whom."""
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone

from .models import Recap, RecapEntry


def can_see(recap, user):
    if not user.is_authenticated:
        return False
    return recap.is_open or recap.previewers.filter(pk=user.pk).exists()


def is_teased(recap):
    """Closed, but Discover already shows it wrapped."""
    return bool(recap.teaser_at) and timezone.now() >= recap.teaser_at and not recap.is_open


def entry_for(recap, user):
    return RecapEntry.objects.get_or_create(recap=recap, user=user)[0]


def file_url(recap, name):
    return reverse('recap_file', args=[recap.year, recap.version, name])


def discover(user):
    """The window or row at the top of Discover, or None."""
    now = timezone.now()
    recap = Recap.objects.filter(window_until__gt=now).order_by('-year').first()
    if not recap or not user.is_authenticated:
        return None
    out = {'recap': recap, 'url': reverse('recap_page', args=[recap.year]), 'wrap': file_url(recap, 'wrap.js'),
           'icon': file_url(recap, 'icon.png'), 'texts': recap.texts}
    if not can_see(recap, user):
        # the wrapper is the one file that is not locked. The page reloads itself at the opening, so it is told how long that is
        left = int((recap.opens_at - now).total_seconds()) + 1
        return {**out, 'state': 'soon', 'url': '', 'icon': '', 'left': left} if is_teased(recap) else None
    entry = RecapEntry.objects.filter(recap=recap, user=user).first()
    if not entry or not entry.since_opening('finished_at'):
        return {**out, 'state': 'open'}
    if entry.badge and not entry.since_opening('badge_seen_at'):
        out['found'] = badge_data(entry)
    return {**out, 'state': 'watched'} if now < recap.row_until or 'found' in out else None


def badge_data(entry):
    r = entry.recap
    return {'year': r.year, 'name': r.name, 'owner': entry.user.username, 'image': file_url(r, entry.badge),
            'steam': file_url(r, 'steam.png'), 'card': reverse('recap_card', args=[r.year, entry.user.username])}


def badge(owner, viewer):
    """The newest yearly badge on `owner`'s profile, as `viewer` may see it."""
    for entry in RecapEntry.objects.filter(user=owner).exclude(badge='').select_related('recap', 'user').order_by('-recap__year'):
        if can_see(entry.recap, viewer):
            return badge_data(entry)
    return None


def statistics_row(user, year):
    """The way back to a year's recap from Statistics."""
    recap = Recap.objects.filter(year=year).first() if str(year).isdigit() else None
    if not recap or not can_see(recap, user):
        return None
    return {'recap': recap, 'url': reverse('recap_page', args=[recap.year]), 'icon': file_url(recap, 'icon.png'), 'texts': recap.texts}


def schedule_pushes(recap):
    """One announcement and one reminder. Called again whenever the times change."""
    from django_q.models import Schedule
    for what, at, done in (('announce', recap.announce_at or recap.opens_at, recap.announced_at), ('remind', recap.remind_at, recap.reminded_at)):
        name = f'Recap {recap.year}: {what}'
        Schedule.objects.filter(name=name).delete()
        if at and not done:
            Schedule.objects.create(name=name, func=f'recap.tasks.{what}', args=str(recap.year),
                                    schedule_type=Schedule.ONCE, next_run=at)


# ---- the + buttons on posters. A key is an id with its type in front: 12 a film, tv12 a show, g12 a game
def _target(key):
    from games.models import Game
    from movies.models import Movie
    from tvshows.models import TVShow
    for prefix, model in (('tv', TVShow), ('g', Game), ('', Movie)):
        if key.startswith(prefix):
            return (model, int(key[len(prefix):])) if key[len(prefix):].isdigit() else (None, None)


def watch_state(recap, user):
    """Which of the recap's titles this person has seen or listed, right now."""
    from custom_auth.models import Review, Watchlist
    from tvshows.models import WatchedEpisode
    by_model = {}
    for key in recap.watchable:
        model, pk = _target(key)
        if model:
            by_model.setdefault(model, {})[pk] = key
    seen, listed = set(), set()
    for model, keys in by_model.items():
        where = {'user': user, 'content_type': ContentType.objects.get_for_model(model), 'object_id__in': keys}
        seen |= {keys[i] for i in Review.objects.filter(**where).values_list('object_id', flat=True)}
        listed |= {keys[i] for i in Watchlist.objects.filter(**where).values_list('object_id', flat=True)}
        if model.__name__ == 'TVShow':
            seen |= {keys[i] for i in WatchedEpisode.objects.filter(user=user, episode__season__show_id__in=keys)
                     .values_list('episode__season__show_id', flat=True).distinct()}
    return {'seen': sorted(seen), 'list': sorted(listed)}


def set_watchlist(recap, user, key, on):
    from custom_auth.models import Watchlist
    model, pk = _target(key) if key in recap.watchable else (None, None)
    if not model or not model.objects.filter(pk=pk).exists():
        return False
    where = {'user': user, 'content_type': ContentType.objects.get_for_model(model), 'object_id': pk}
    if on:
        Watchlist.objects.get_or_create(**where)
    else:
        for item in Watchlist.objects.filter(**where):
            item.delete()
    return True
