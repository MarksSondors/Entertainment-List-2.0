"""Data for the watchlist page (custom_auth/templates/watchlist_page.html, static/js/el-watchlist.js).

One dict per item, grouped by type, with everything the page shows, filters or sorts on, so the
page can switch tabs, search, filter by genre and sort without asking the server again. About 16
queries whatever the watchlist size: one per type, two per many-to-many field (genres, countries, authors), two for TV progress, two
for the next episode of shows in progress, two for the community's ratings.
"""
from __future__ import annotations

from collections import defaultdict

from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.urls import reverse
from django.utils import timezone

from books.models import Book
from custom_auth.models import Review, Watchlist
from custom_auth.services.image_sizes import tmdb_size
from games.models import Game
from movies.models import Movie
from tvshows.models import TVShow

TYPES = ('tv', 'movies', 'books', 'games')
THUMB = 'w154'  # rows draw posters 32-40px wide; w154 covers 3x screens


def _year(d):
    return d.year if d else None


def _iso(d):
    return d.isoformat() if d else None


def _num(value):
    return round(float(value), 1) if value is not None else None


def _community(ct_ids_to_obj_ids, tv_ct_id):
    """(content_type_id, object_id) -> [average, count] of every user's ratings on the site.

    Movies, books and games: top-level reviews. TV shows are rated per season or episode group
    (a review of the whole show is refused), so a show's number is the average of those, as the
    old watchlist page had it.
    """
    q = models.Q()
    for ct_id, ids in ct_ids_to_obj_ids.items():
        if not ids:
            continue
        if ct_id == tv_ct_id:
            q |= models.Q(content_type_id=ct_id, object_id__in=ids)
        else:
            q |= models.Q(content_type_id=ct_id, object_id__in=ids, season__isnull=True,
                          episode_subgroup__isnull=True)
    if not q:
        return {}
    rows = (Review.objects.filter(q)
            .values('content_type_id', 'object_id')
            .annotate(avg=models.Avg('rating'), n=models.Count('id')))
    return {(r['content_type_id'], r['object_id']): [round(r['avg'], 1), r['n']] for r in rows}


def _tv_progress(user, show_ids):
    """show id -> aired regular episodes, their minutes, episodes watched, last watched, next up."""
    from tvshows.models import Episode, WatchedEpisode

    now = timezone.now()
    aired = {
        r['season__show_id']: r for r in Episode.objects.filter(
            season__show_id__in=show_ids, season__season_number__gt=0,
            air_date__isnull=False, air_date__lte=now,
        ).values('season__show_id').annotate(n=models.Count('id'), minutes=models.Sum('runtime'))
    }
    watched = {
        r['episode__season__show_id']: r for r in WatchedEpisode.objects.filter(
            user=user, episode__season__show_id__in=show_ids, episode__season__season_number__gt=0,
        ).values('episode__season__show_id').annotate(n=models.Count('id'), last=models.Max('watched_date'))
    }
    out = {}
    for sid in show_ids:
        total = aired.get(sid, {}).get('n', 0)
        seen = watched.get(sid, {}).get('n', 0)
        out[sid] = {
            'total': total,
            'minutes': aired.get(sid, {}).get('minutes') or 0,
            'seen': min(seen, total) if total else seen,
            'last': watched.get(sid, {}).get('last'),
        }
    return out


def _m2m(model, field, ids):
    """{object id: [related ids]} and {related id: name} for one many-to-many field, without models."""
    through = model._meta.get_field(field).remote_field.through
    src = model._meta.get_field(field).m2m_field_name() + '_id'
    dst = model._meta.get_field(field).m2m_reverse_field_name() + '_id'
    links = defaultdict(list)
    for a, b in through.objects.filter(**{src + '__in': ids}).values_list(src, dst):
        links[a].append(b)
    related = model._meta.get_field(field).related_model
    names = dict(related.objects.filter(id__in={b for bs in links.values() for b in bs}).values_list('id', 'name'))
    return links, names


def build_watchlist(user):
    """{'tv': [...], 'movies': [...], 'books': [...], 'games': [...], 'genres': {type: {id: name}},
    'countries': {type: {id: name}}, 'today': 'YYYY-MM-DD'}. Values queries only: model instances
    for ~700 titles and their genres cost several hundred ms on their own."""
    from custom_auth.views import _continue_watching_up_next

    cts = {m: ContentType.objects.get_for_model(m) for m in (Movie, TVShow, Book, Game)}
    by_ct = defaultdict(list)
    for r in Watchlist.objects.filter(user=user).values('id', 'content_type_id', 'object_id', 'date_added'):
        by_ct[r['content_type_id']].append(r)
    ids = {m: [r['object_id'] for r in by_ct.get(cts[m].id, [])] for m in cts}

    def rows(model, *fields):
        if not ids[model]:
            return {}
        return {o['id']: o for o in model.objects.filter(id__in=ids[model]).values('id', 'title', *fields)}

    movies = rows(Movie, 'poster', 'release_date', 'runtime', 'imdb_rating', 'rating', 'tmdb_id')
    shows = rows(TVShow, 'poster', 'first_air_date', 'last_air_date', 'status', 'imdb_rating', 'rating', 'tmdb_id')
    books = rows(Book, 'image_url', 'published_date', 'pages', 'rating')
    games = rows(Game, 'poster', 'release_date', 'metacritic', 'rating')
    # one reverse() per type; the ids are swapped in below
    link = {k: reverse(name, args=[987654321]).replace('987654321', '{}') for k, name in (
        ('movies', 'movie_page'), ('tv', 'tv_show_page'), ('books', 'books:book_page'), ('games', 'game_detail'))}

    kinds = {Movie: 'movies', TVShow: 'tv', Book: 'books', Game: 'games'}
    genre_of, genres, country_of, countries = {}, {}, {}, {}
    for model, kind in kinds.items():
        genre_of[kind], genres[kind] = _m2m(model, 'genres', ids[model]) if ids[model] else ({}, {})
        if kind in ('movies', 'tv'):
            country_of[kind], countries[kind] = _m2m(model, 'countries', ids[model]) if ids[model] else ({}, {})
    authors_of, author_names = _m2m(Book, 'authors', ids[Book]) if ids[Book] else ({}, {})

    community = _community({cts[m].id: ids[m] for m in cts}, cts[TVShow].id)
    progress = _tv_progress(user, list(shows)) if shows else {}
    in_progress = [sid for sid, p in progress.items() if 0 < p['seen'] < p['total']]
    up_next = _continue_watching_up_next(user, in_progress) if in_progress else {}
    today = timezone.localdate()

    def base(row, obj, model):
        kind = kinds[model]
        item = {
            'id': row['id'],
            'title': obj['title'],
            'added': int(row['date_added'].timestamp()),
            'genres': sorted(genre_of[kind].get(obj['id'], [])),
            'community': community.get((cts[model].id, obj['id'])),
        }
        if kind in country_of:
            item['countries'] = sorted(country_of[kind].get(obj['id'], []))
        return item

    out: dict = {t: [] for t in TYPES}
    for row in by_ct.get(cts[Movie].id, []):
        m = movies.get(row['object_id'])
        if not m:
            continue
        item = base(row, m, Movie)
        item.update({
            'url': link['movies'].format(m['tmdb_id']),
            'pic': tmdb_size(m['poster'], THUMB) or None,
            'date': _iso(m['release_date']),
            'year': _year(m['release_date']),
            'upcoming': bool(m['release_date'] and m['release_date'] > today),
            'minutes': m['runtime'] or None,
            'imdb': _num(m['imdb_rating']),
            'tmdb': _num(m['rating']) if m['rating'] else None,
        })
        out['movies'].append(item)

    for row in by_ct.get(cts[TVShow].id, []):
        s = shows.get(row['object_id'])
        if not s:
            continue
        p = progress.get(s['id'], {'total': 0, 'minutes': 0, 'seen': 0, 'last': None})
        if p['total'] and p['seen'] >= p['total']:
            group = 'finished'
        elif p['seen'] > 0:
            group = 'watching'
        else:
            group = 'new'
        nxt = up_next.get(s['id'], {})
        item = base(row, s, TVShow)
        item.update({
            'url': link['tv'].format(s['tmdb_id']),
            'pic': tmdb_size(s['poster'], THUMB) or None,
            'date': _iso(s['first_air_date']),
            'year': _year(s['first_air_date']),
            'end': _year(s['last_air_date']) if s['status'] in ('Ended', 'Canceled') else None,
            'status': s['status'] or '',
            'group': group,
            'episodes': p['total'],
            'seen': p['seen'],
            # minutes: what is left to watch for a show in progress, the whole show otherwise
            'minutes': (nxt.get('minutes') if group == 'watching' else p['minutes']) or None,
            'left': nxt.get('left') if group == 'watching' else None,
            'next': nxt.get('next'),
            'last': int(p['last'].timestamp()) if p['last'] else None,
            'imdb': _num(s['imdb_rating']),
            'tmdb': _num(s['rating']) if s['rating'] else None,
        })
        out['tv'].append(item)

    for row in by_ct.get(cts[Book].id, []):
        b = books.get(row['object_id'])
        if not b:
            continue
        item = base(row, b, Book)
        item.update({
            'url': link['books'].format(b['id']),
            'pic': b['image_url'] or None,
            'date': _iso(b['published_date']),
            'year': _year(b['published_date']),
            'by': ', '.join(author_names[a] for a in authors_of.get(b['id'], []) if a in author_names),
            'pages': b['pages'] or None,
            'hardcover': round(b['rating'], 1) if b['rating'] else None,
        })
        out['books'].append(item)

    for row in by_ct.get(cts[Game].id, []):
        g = games.get(row['object_id'])
        if not g:
            continue
        item = base(row, g, Game)
        item.update({
            'url': link['games'].format(g['id']),
            'pic': tmdb_size(g['poster'], THUMB) or None,
            'date': _iso(g['release_date']),
            'year': _year(g['release_date']),
            'upcoming': bool(g['release_date'] and g['release_date'] > today),
            'metacritic': g['metacritic'],
            'rawg': round(g['rating'], 1) if g['rating'] else None,
        })
        out['games'].append(item)

    # newest first, as Watchlist's default ordering; the page re-sorts on its own
    for t in TYPES:
        out[t].sort(key=lambda x: x['added'], reverse=True)
    out['genres'] = {t: dict(sorted(genres[t].items(), key=lambda kv: kv[1])) for t in TYPES}
    out['countries'] = {t: dict(sorted(countries[t].items(), key=lambda kv: kv[1])) for t in ('movies', 'tv')}
    out['today'] = today.isoformat()
    return out
