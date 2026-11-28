"""Finish recommendation rows on the way out of the cache.

The cached lists are written by more than one producer (the web views and the
Stremio warm task), and an entry lives for hours. Two things are added at
response time rather than baked into the cache:

* ``imdb_rating``: refreshed daily from IMDb's dataset, so a cached copy would
  go stale; one indexed query for the ten ids.
* a right-sized poster: the warm task stores TMDB ``/t/p/original/`` URLs
  (~0.7 MB each); cards show them at a few hundred pixels.
"""
from __future__ import annotations

from custom_auth.services.image_sizes import tmdb_size


def _with_imdb(model, items):
    if not isinstance(items, list):
        return items
    ids = [item.get('id') for item in items if isinstance(item, dict) and item.get('id')]
    ratings = dict(
        model.objects.filter(id__in=ids, imdb_rating__isnull=False).values_list('id', 'imdb_rating')
    ) if ids else {}
    out = []
    for item in items:
        if not isinstance(item, dict):
            out.append(item)
            continue
        row = dict(item)
        rating = ratings.get(row.get('id'))
        row['imdb_rating'] = float(rating) if rating is not None else None
        row['poster'] = tmdb_size(row.get('poster'), 'poster')
        out.append(row)
    return out


def present_movies(items):
    from movies.models import Movie
    return _with_imdb(Movie, items)


def present_tvshows(items):
    from tvshows.models import TVShow
    return _with_imdb(TVShow, items)
