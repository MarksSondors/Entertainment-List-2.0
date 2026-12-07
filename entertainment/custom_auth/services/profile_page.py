"""Data for the profile page (custom_auth/templates/profile_page.html).

Everything the page shows, in plain dicts: who the person is, what they have rated (count, average,
hours watched), their top-rated titles per type, their latest episode, the newest things on their
watchlist, their recent activity and the other people on the site. A fixed number of queries
whatever the size of the account.
"""
from __future__ import annotations

from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.urls import reverse
from django.utils import timezone

from books.models import Book
from custom_auth.models import CustomUser, Review, Watchlist
from custom_auth.services.image_sizes import tmdb_size
from games.models import Game
from movies.models import Movie
from tvshows.models import TVShow, WatchedEpisode

POSTER = 'w185'   # shelf posters are drawn 84-104px wide
THUMB = 'w154'    # list rows
TOP = 20          # titles per shelf
ACTIVITY = 12     # activity rows per page; "Show more" asks /activity/recent/<username>/ for the same size
KINDS = ('movies', 'tv', 'games', 'books')
LABEL = {'movies': 'Movies', 'tv': 'TV', 'games': 'Games', 'books': 'Books'}
SINGULAR = {'movies': 'Movie', 'tv': 'TV', 'games': 'Game', 'books': 'Book'}
FEED_KIND = {'Movie': 'movies', 'TV Show': 'tv', 'Game': 'games', 'Book': 'books'}

_FIELDS = {
    'movies': (Movie, ('id', 'title', 'poster', 'tmdb_id')),
    'tv': (TVShow, ('id', 'title', 'poster', 'tmdb_id')),
    'games': (Game, ('id', 'title', 'poster')),
    'books': (Book, ('id', 'title', 'image_url')),
}


def _url(kind, row):
    if kind == 'movies':
        return reverse('movie_page', args=[row['tmdb_id']])
    if kind == 'tv':
        return reverse('tv_show_page', args=[row['tmdb_id']])
    if kind == 'games':
        return reverse('game_detail', args=[row['id']])
    return reverse('books:book_page', args=[row['id']])


def _pic(kind, row, size):
    if kind == 'books':
        return row.get('image_url') or None
    return tmdb_size(row.get('poster'), size) or None


def _titles(kind, ids):
    model, fields = _FIELDS[kind]
    return {r['id']: r for r in model.objects.filter(id__in=ids).values(*fields)}


def tone(score):
    return 'good' if score >= 7 else 'mid' if score >= 5 else 'bad'


def score_text(score):
    return f'{round(float(score), 1):g}'


def ago(when, now):
    if not when:
        return None
    s = (now - when).total_seconds()
    for size, name in ((86400 * 365, 'year'), (86400 * 30, 'month'), (86400 * 7, 'week'), (86400, 'day'),
                       (3600, 'hour'), (60, 'minute')):
        if s >= size:
            n = int(s // size)
            return f'{n} {name}{"" if n == 1 else "s"} ago'
    return 'just now'


def _top(user, kind, ct):
    """The person's highest-rated titles of one type, best first, newest first among equals."""
    reviews = Review.objects.filter(user=user, content_type=ct)
    if kind == 'tv':
        # shows are rated per season or episode group: one number per show, the average of those
        rows = list(reviews.values('object_id')
                    .annotate(score=models.Avg('rating'), last=models.Max('date_added'))
                    .order_by('-score', '-last')[:TOP])
    else:
        rows = list(reviews.filter(season__isnull=True, episode_subgroup__isnull=True)
                    .values('object_id', 'date_added').annotate(score=models.F('rating'))
                    .order_by('-rating', '-date_added')[:TOP])
    titles = _titles(kind, [r['object_id'] for r in rows])
    out = []
    for r in rows:
        t = titles.get(r['object_id'])
        if t:
            out.append({'title': t['title'], 'url': _url(kind, t), 'pic': _pic(kind, t, POSTER),
                        'score': score_text(r['score']), 'tone': tone(float(r['score']))})
    return out


def feed_row(a, now):
    """One activity item from views._process_and_group_activities, as the profile shows it.

    el-profile.js does the same for the rows "Show more" fetches; keep the two in step.
    """
    kind = FEED_KIND.get(a.get('content_type'))
    tmdb, media = a.get('tmdb_id'), a.get('media_id')
    url = (f'/movies/{tmdb}/' if kind == 'movies' and tmdb else
           f'/tvshows/{tmdb}/' if kind == 'tv' and tmdb else
           f'/games/{media}/' if kind == 'games' and media else
           f'/books/{media}/' if kind == 'books' and media else None)
    title = a.get('title') or ''
    action = (a.get('action') or '').replace('to database', 'to the site')
    if a.get('kind') == 'bundle':
        # several titles in one burst: name them all, link none
        title = ', '.join(i.get('title') or '' for i in a.get('items') or [])
        what, url = action[:1].upper() + action[1:], None
    elif 'rating' in a:
        what = f"Watched {a['episode_label']}, rated" if a.get('episode_label') else 'Rated'
    elif 'episode_count' in a:
        what = f"Watched {a['episode_label']}" if a.get('episode_label') else 'Watched'
    else:
        what = action[:1].upper() + action[1:]
    when = a.get('_date')
    row = {'key': f'{kind}:{media}', 'title': title, 'url': url, 'label': SINGULAR.get(kind, ''), 'what': what,
           'pic': tmdb_size(a.get('poster_path'), THUMB) if a.get('poster_path') else None,
           'ago': ago(when, now), 'iso': when.isoformat() if when else '',
           'when': timezone.localtime(when).strftime('%-d %b %Y, %H:%M') if when else '',
           'quote': (a.get('content') or '').strip(), 'added': a.get('action') == 'added to database'}
    if a.get('rating') is not None:
        row['score'], row['tone'] = score_text(a['rating']), tone(float(a['rating']))
    return row


def _activity(user, now):
    """Page 1 of /activity/recent/<username>/?without=watchlist&limit=12, built by the same code.

    Watchlist additions are left out because the Watchlist shelf above already shows them. A title
    "added to the site" right after a row for the same title is dropped: the row above says more.
    """
    from custom_auth import views as v
    cts = v._get_content_types()
    data = v._fetch_user_activities(ACTIVITY * 3, cts, user)
    data['watchlist_items'] = []
    items = v._process_and_group_activities(data, cts)
    more = len(items) > ACTIVITY
    rows, last = [], None
    for a in items[:ACTIVITY]:
        r = feed_row(a, now)
        if not (r['added'] and r['key'] == last):
            rows.append(r)
        last = r['key']
    return rows, more


def _latest_episode(user, now):
    w = (WatchedEpisode.objects.filter(user=user).select_related('episode__season__show')
         .only('watched_date', 'episode__episode_number', 'episode__title', 'episode__season__season_number',
               'episode__season__show__title', 'episode__season__show__tmdb_id', 'episode__season__show__poster')
         .order_by('-watched_date').first())
    if not w:
        return None
    ep, show = w.episode, w.episode.season.show
    return {'title': show.title, 'url': reverse('tv_show_page', args=[show.tmdb_id]),
            'pic': tmdb_size(show.poster, THUMB) or None, 'ago': ago(w.watched_date, now),
            'episode': f'S{ep.season.season_number} E{ep.episode_number}', 'episode_title': ep.title or ''}


def _people(viewer, user, now):
    rated = dict(Review.objects.values('user_id').annotate(n=models.Count('id')).values_list('user_id', 'n'))
    people = []
    for p in (CustomUser.objects.only('id', 'username', 'profile_picture', 'last_active')
              .order_by(models.F('last_active').desc(nulls_last=True), 'username')[:50]):
        online = bool(p.last_active and (now - p.last_active).total_seconds() < 300)
        people.append({'name': p.username, 'url': reverse('profile_with_username', args=[p.username]),
                       'pic': p.get_profile_picture() if p.profile_picture else None, 'online': online,
                       'seen': 'Online' if online else f'Seen {ago(p.last_active, now)}' if p.last_active
                       else 'Not seen yet',
                       'ratings': rated.get(p.id, 0), 'me': p.id == viewer.id, 'this': p.id == user.id})
    return people   # online first, then most recently seen, never seen last


def build_profile(user, viewer):
    now = timezone.now()
    cts = {k: ContentType.objects.get_for_model(m) for k, (m, _) in _FIELDS.items()}
    kind_of = {ct.id: k for k, ct in cts.items()}
    reviews = Review.objects.filter(user=user)

    ratings = list(reviews.values_list('content_type_id', 'object_id', 'rating', 'date_added'))
    total = len(ratings)
    titles_rated = {k: 0 for k in KINDS}
    for ct, _ in {(ct, o) for ct, o, _, _ in ratings}:
        if ct in kind_of:
            titles_rated[kind_of[ct]] += 1

    tv_minutes = WatchedEpisode.objects.filter(user=user).aggregate(m=models.Sum('episode__runtime'))['m'] or 0
    movie_ids = reviews.filter(content_type=cts['movies'], season__isnull=True).values('object_id')
    movie_minutes = Movie.objects.filter(id__in=movie_ids).aggregate(m=models.Sum('runtime'))['m'] or 0

    top = [{'kind': k, 'label': LABEL[k], 'titles': titles_rated[k], 'items': items}
           for k in KINDS for items in [_top(user, k, cts[k])] if items]

    wl = Watchlist.objects.filter(user=user)
    wl_rows = list(wl.order_by('-date_added').values('content_type_id', 'object_id')[:TOP])
    wl_titles = {}
    for k in KINDS:
        ids = [r['object_id'] for r in wl_rows if r['content_type_id'] == cts[k].id]
        if ids:
            wl_titles.update({(k, i): t for i, t in _titles(k, ids).items()})
    watchlist = []
    for r in wl_rows:
        k = kind_of.get(r['content_type_id'])
        t = wl_titles.get((k, r['object_id']))
        if t:
            watchlist.append({'title': t['title'], 'url': _url(k, t), 'pic': _pic(k, t, POSTER)})

    activity, activity_more = _activity(user, now)
    people = _people(viewer, user, now)
    return {
        'name': user.username,
        'me': user.id == viewer.id,
        'pic': user.get_profile_picture() if user.profile_picture else None,
        'pic_full': user.profile_picture.url if user.profile_picture else None,
        'bio': (user.bio or '').strip(),
        'online': user.is_online(),
        'status': user.get_online_status(),
        'first': min((d for _, _, _, d in ratings), default=None),
        'total': total,
        'avg': score_text(sum(r for _, _, r, _ in ratings) / total) if total else None,
        'tv_hours': f'{tv_minutes // 60:,}',
        'movie_hours': f'{movie_minutes // 60:,}',
        'hours': f'{(tv_minutes + movie_minutes) // 60:,}',
        'has_hours': (tv_minutes + movie_minutes) >= 60,
        'latest_episode': _latest_episode(user, now),
        'top': top,
        'watchlist': watchlist,
        'watchlist_count': wl.count(),
        'activity': activity,
        'activity_more': activity_more,
        'activity_page': ACTIVITY,
        'people': people,
    }
