"""Popular lists (TMDB) joined with the site's own library, per viewer.

TMDB's popular list is the same for everyone and is cached; what the viewer
needs on top of it is personal: is the title on the site (and so has an IMDb
rating), and has this user seen it or put it on their watchlist. Two queries
for the ten ids, at response time, so the shared cache never holds one user's
state.
"""
from __future__ import annotations

from django.contrib.contenttypes.models import ContentType


def with_library(model, items, user):
    if not isinstance(items, list):
        return items
    tmdb_ids = [item.get('id') for item in items if isinstance(item, dict) and item.get('id')]
    rows = {m.tmdb_id: m for m in model.objects.filter(tmdb_id__in=tmdb_ids).only('id', 'tmdb_id', 'imdb_rating')} if tmdb_ids else {}

    seen, listed = set(), set()
    if rows and user is not None and user.is_authenticated:
        from custom_auth.models import Review, Watchlist

        ct = ContentType.objects.get_for_model(model)
        pks = [m.id for m in rows.values()]
        seen = set(Review.objects.filter(user=user, content_type=ct, object_id__in=pks).values_list('object_id', flat=True))
        listed = set(Watchlist.objects.filter(user=user, content_type=ct, object_id__in=pks).values_list('object_id', flat=True))

    out = []
    for item in items:
        if not isinstance(item, dict):
            out.append(item)
            continue
        row = dict(item)
        local = rows.get(row.get('id'))
        row['imdb_rating'] = float(local.imdb_rating) if local is not None and local.imdb_rating is not None else None
        row['viewer_state'] = (
            'seen' if local is not None and local.id in seen
            else 'watchlist' if local is not None and local.id in listed
            else None
        )
        out.append(row)
    return out
