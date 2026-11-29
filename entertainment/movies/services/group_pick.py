"""'What should we watch tonight?' — pick a movie a whole group is likely to agree on.

The recommendations the site already serves are per-user. This is the other
question: several people are in the room, each with their own taste, and one
title has to satisfy all of them.

Every member gets a 0-10 score for every candidate:

* their predicted "For you" rating from :mod:`movies.services.predicted_ratings`
  (the recommender sweep caches one per user per movie), or, when there is none
  yet (a new member, a movie added since the last sweep),
* an estimate from their own genre taste: their average rating plus how much
  better or worse they rate the film's genres than that average. Review counts
  are shrunk toward the average (:data:`PRIOR_N`) so three ratings do not
  outvote three hundred. Affinities use movie *and* TV reviews, because both
  share :class:`custom_auth.models.Genre`. Estimates are flagged so the dialog
  can say so.

A candidate's group score is mostly its **least keen** member's score, so a
title one person is cold on cannot win on everyone else's enthusiasm. A title
on someone's watchlist gets a small nudge, and the IMDb rating breaks ties.

Candidates are released films that **nobody in the group has reviewed**.
"""

from dataclasses import dataclass

from django.contrib.contenttypes.models import ContentType

from custom_auth.models import Genre, Review, Watchlist
from movies.models import Movie
from movies.services import predicted_ratings
from tvshows.models import TVShow

# How many reviews of a genre it takes before the genre average is trusted as
# much as the member's overall average.
PRIOR_N = 3.0
# The least keen member's share of the group score; the rest is the mean.
WEAKEST_WEIGHT = 0.6
# Per member who already has the film on their watchlist (0-10 scale): a nudge.
WATCHLIST_BONUS = 0.15
# Score for someone with no predictions and no reviews: the film's own rating.
NEUTRAL_SCORE = 6.5

MAX_MEMBERS = 8
MAX_LIMIT = 8
DEFAULT_LIMIT = 5
POSTER_SIZE = 'w342'


@dataclass
class GroupPick:
    movie: dict
    score: float
    match: int
    lowest: float
    reason: str
    people: list            # [{'username', 'score', 'estimated'}] in member order
    watchlisted_by: list
    weakest: dict | None


def parse_member_ids(raw):
    """Parse a comma-separated user id list from the query string, ignoring junk."""
    ids = []
    for part in (raw or '').split(','):
        part = part.strip()
        if part.isdigit() and int(part) not in ids:
            ids.append(int(part))
        if len(ids) >= MAX_MEMBERS:
            break
    return ids


def eligible_members():
    """Users who have rated at least one movie or TV show, so there is a taste to match."""
    from django.contrib.auth import get_user_model

    movie_ct = ContentType.objects.get_for_model(Movie)
    show_ct = ContentType.objects.get_for_model(TVShow)
    rated_ids = (
        Review.objects.filter(content_type__in=[movie_ct, show_ct])
        .order_by()
        .values_list('user_id', flat=True)
        .distinct()
    )
    return list(
        get_user_model().objects.filter(id__in=list(rated_ids)).order_by('username')
    )


def _genre_affinities(user_ids):
    """Return ``{user_id: {genre_id: affinity}}`` and ``{user_id: mean_rating}``.

    Affinity is a member's shrinkage-adjusted genre average minus their overall
    average, so it is comparable between generous and harsh raters.
    """
    movie_ct = ContentType.objects.get_for_model(Movie)
    show_ct = ContentType.objects.get_for_model(TVShow)

    # Sub-reviews (season / episode subgroup) duplicate the show-level rating.
    reviews = list(
        Review.objects.filter(
            user_id__in=user_ids,
            content_type__in=[movie_ct, show_ct],
            season__isnull=True,
            episode_subgroup__isnull=True,
        ).values_list('user_id', 'content_type_id', 'object_id', 'rating')
    )
    if not reviews:
        return {}, {}

    genre_map = _media_genres(
        {oid for _u, ct, oid, _r in reviews if ct == movie_ct.id},
        {oid for _u, ct, oid, _r in reviews if ct == show_ct.id},
    )

    per_user = {}
    for user_id, ct_id, object_id, rating in reviews:
        for genre_id in genre_map.get((ct_id, object_id), ()):
            per_user.setdefault(user_id, {}).setdefault(genre_id, []).append(rating)

    means, affinities = {}, {}
    for user_id in user_ids:
        rated = [r for u, _ct, _oid, r in reviews if u == user_id]
        if not rated:
            continue
        mean = sum(rated) / len(rated)
        means[user_id] = mean
        affinities[user_id] = {
            genre_id: (sum(rs) + mean * PRIOR_N) / (len(rs) + PRIOR_N) - mean
            for genre_id, rs in per_user.get(user_id, {}).items()
        }
    return affinities, means


def _media_genres(movie_ids, show_ids):
    """``{(content_type_id, object_id): [genre_id, ...]}`` for movies and shows."""
    movie_ct_id = ContentType.objects.get_for_model(Movie).id
    show_ct_id = ContentType.objects.get_for_model(TVShow).id
    mapping = {}
    if movie_ids:
        for object_id, genre_id in Movie.genres.through.objects.filter(
            movie_id__in=movie_ids
        ).values_list('movie_id', 'genre_id'):
            mapping.setdefault((movie_ct_id, object_id), []).append(genre_id)
    if show_ids:
        for object_id, genre_id in TVShow.genres.through.objects.filter(
            tvshow_id__in=show_ids
        ).values_list('tvshow_id', 'genre_id'):
            mapping.setdefault((show_ct_id, object_id), []).append(genre_id)
    return mapping


def _taste_estimate(affinities, means, user_id, genre_ids, candidate):
    """0-10 guess from genre taste, for a member without a prediction for this film."""
    mean = means.get(user_id)
    if mean is None:
        own = candidate['imdb_rating'] if candidate['imdb_rating'] is not None else candidate['rating']
        return float(own) if own else NEUTRAL_SCORE
    affinity = affinities.get(user_id) or {}
    values = [affinity[g] for g in genre_ids if g in affinity]
    shift = sum(values) / len(values) if values else 0.0
    return max(0.5, min(10.0, mean + shift))


def _sized_poster(url):
    if url and 'image.tmdb.org/t/p/' in url:
        return url.replace('/t/p/original/', f'/t/p/{POSTER_SIZE}/')
    return url or ''


def _runtime_display(runtime):
    hours, minutes = divmod(runtime or 0, 60)
    if not runtime:
        return ''
    return f'{hours}h {minutes}m' if hours else f'{minutes}m'


def _join_names(names):
    if not names:
        return ''
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f'{names[0]} and {names[1]}'
    return ', '.join(names[:-1]) + f' and {names[-1]}'


def _reason(people, watchlisted_by, viewer_name):
    """One line on why this film surfaced, e.g. "Least keen: ann at 7.9 · on bob's watchlist"."""
    if len(people) == 1:
        name = people[0]['username']
        mine = name == viewer_name
        line = "Your best match you haven't seen" if mine else f"{name}'s best match they haven't seen"
        if watchlisted_by:
            line += ' · on your watchlist' if mine else ' · on their watchlist'
        return line
    low = min(people, key=lambda p: p['score'])
    line = f"Least keen: {low['username']} at {low['score']:.1f}"
    if watchlisted_by:
        line += (f" · on {watchlisted_by[0]}'s watchlist" if len(watchlisted_by) == 1
                 else f" · on {len(watchlisted_by)} watchlists")
    return line


def empty_reason(meta):
    """Why an empty result happened, phrased for the dialog."""
    names = _join_names(meta.get('members') or [])
    if not names:
        return 'Pick at least one person.'
    verb = 'has' if len(meta['members']) == 1 else 'have'
    return f'Nothing left that {names} {verb} not already rated.'


def pick_for_group(member_ids, exclude_ids=(), limit=DEFAULT_LIMIT, viewer=None):
    """Rank films nobody in the group has reviewed.

    Returns ``(picks, meta)``: a list of :class:`GroupPick`, and the pool size,
    the members actually scored and how they were scored (``ranked_by``).
    """
    member_ids = [uid for uid in member_ids if uid][:MAX_MEMBERS]
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    if not member_ids:
        return [], {'pool_size': 0, 'members': [], 'ranked_by': ''}

    from django.contrib.auth import get_user_model

    users = {u.id: u for u in get_user_model().objects.filter(id__in=member_ids)}
    member_ids = [uid for uid in member_ids if uid in users]
    usernames = {uid: users[uid].username for uid in member_ids}
    meta = {'pool_size': 0, 'members': [usernames[uid] for uid in member_ids], 'ranked_by': ''}
    if not member_ids:
        return [], meta

    movie_ct = ContentType.objects.get_for_model(Movie)
    seen_ids = (
        Review.objects.filter(content_type=movie_ct, user_id__in=member_ids)
        .order_by().values_list('object_id', flat=True)
    )
    candidates = list(
        Movie.objects.filter(status='Released', runtime__gt=0)
        .exclude(id__in=list(seen_ids))
        .values('id', 'tmdb_id', 'title', 'release_date', 'runtime', 'rating', 'imdb_rating',
                'poster', 'collection_id', 'description')
    )
    meta['pool_size'] = len(candidates)
    exclude = set(exclude_ids or ())
    if exclude:
        candidates = [c for c in candidates if c['id'] not in exclude]
    if not candidates:
        return [], meta

    predictions = {uid: predicted_ratings.get_for_user(uid) for uid in member_ids}
    meta['ranked_by'] = 'for_you' if all(predictions.values()) else (
        'mixed' if any(predictions.values()) else 'taste')
    genre_map = _media_genres({c['id'] for c in candidates}, set())
    affinities, means = _genre_affinities(member_ids)

    watchlist = {}
    for movie_id, user_id in Watchlist.objects.filter(
        content_type=movie_ct, user_id__in=member_ids,
        object_id__in=[c['id'] for c in candidates],
    ).values_list('object_id', 'user_id'):
        watchlist.setdefault(movie_id, []).append(user_id)

    scored = []
    for candidate in candidates:
        genre_ids = genre_map.get((movie_ct.id, candidate['id']), [])
        tmdb_id = int(candidate['tmdb_id']) if candidate['tmdb_id'] else None
        people = []
        for uid in member_ids:
            value = predictions[uid].get(tmdb_id) if tmdb_id is not None else None
            estimated = value is None
            if estimated:
                value = _taste_estimate(affinities, means, uid, genre_ids, candidate)
            people.append({'username': usernames[uid], 'score': round(float(value), 1), 'estimated': estimated})
        values = [p['score'] for p in people]
        lowest = min(values)
        score = WEAKEST_WEIGHT * lowest + (1 - WEAKEST_WEIGHT) * sum(values) / len(values)
        score += WATCHLIST_BONUS * len(watchlist.get(candidate['id'], []))
        imdb = float(candidate['imdb_rating']) if candidate['imdb_rating'] is not None else 0.0
        scored.append((score, imdb, candidate, genre_ids, people, lowest))

    # Highest group score, then IMDb, then title.
    scored.sort(key=lambda row: (-row[0], -row[1], row[2]['title'], row[2]['id']))

    genre_names = dict(Genre.objects.values_list('id', 'name'))
    viewer_name = getattr(viewer, 'username', None)
    picks, used_collections = [], set()
    for score, _imdb, candidate, genre_ids, people, lowest in scored:
        collection_id = candidate['collection_id']
        # One film per collection: three sequels are not a shortlist.
        if collection_id and collection_id in used_collections:
            continue
        watchlisted_by = [usernames[uid] for uid in watchlist.get(candidate['id'], [])]
        weakest = min(people, key=lambda p: p['score'])
        picks.append(GroupPick(
            movie={
                'id': candidate['id'],
                'tmdb_id': candidate['tmdb_id'],
                'title': candidate['title'],
                'year': candidate['release_date'].year if candidate['release_date'] else None,
                'runtime': candidate['runtime'],
                'runtime_display': _runtime_display(candidate['runtime']),
                'rating': round(candidate['rating'], 1) if candidate['rating'] else None,
                'imdb_rating': float(candidate['imdb_rating']) if candidate['imdb_rating'] is not None else None,
                'poster': _sized_poster(candidate['poster']),
                'url': f"/movies/{candidate['tmdb_id']}/",
                'genres': sorted(genre_names[g] for g in genre_ids if g in genre_names)[:3],
                'description': candidate['description'] or '',
            },
            score=round(score, 3),
            match=max(1, min(99, round(score * 10))),
            lowest=lowest,
            reason=_reason(people, watchlisted_by, viewer_name),
            people=people,
            watchlisted_by=watchlisted_by,
            weakest={'username': weakest['username'], 'score': weakest['score']} if len(people) > 1 else None,
        ))
        if collection_id:
            used_collections.add(collection_id)
        if len(picks) >= limit:
            break
    return picks, meta


def serialize(picks, meta, viewer_watchlist=()):
    """JSON payload; ``viewer_watchlist`` is the set of these movie ids on the viewer's watchlist."""
    on_list = set(viewer_watchlist)
    return {
        'members': meta['members'],
        'pool_size': meta['pool_size'],
        'ranked_by': meta.get('ranked_by', ''),
        'picks': [
            {
                **p.movie,
                'score': p.score,
                'match': p.match,
                'lowest': p.lowest,
                'reason': p.reason,
                'people': p.people,
                'watchlisted_by': p.watchlisted_by,
                'weakest': p.weakest,
                'on_watchlist': p.movie['id'] in on_list,
            }
            for p in picks
        ],
    }
