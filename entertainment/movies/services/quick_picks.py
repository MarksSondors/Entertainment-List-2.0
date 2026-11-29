"""Selection logic behind the Discover page's "Quickest Watch" and "Random Movie" actions.

Both pickers return a :class:`QuickPick` so the JSON endpoint (which powers the
in-page dialog) and the plain redirect views (no-JS fallback) always agree on
which movie is served.

* Quickest Watch: the time the viewer has (90 min, 2 hours or any length), then
  the movie on their watchlist that they would like most and that fits it:
  highest predicted "For you" rating first (IMDb rating when there are no
  predictions yet), shorter first on a tie. Without a watchlist movie that fits
  it falls back to the whole library. "Next" walks that order.
* Random Movie: a random released movie the viewer has not reviewed, from one
  of three pools: their watchlist, movies they would rate 7.5+ ("For you"; IMDb
  7.5+ when there are no predictions yet), or anything, preferring movies
  nobody in the community has reviewed, then the least-reviewed ones.

``exclude_ids`` are the movies already shown in this dialog session; when every
movie in the pool was shown, the pick starts over (``wrapped``).
"""

from dataclasses import dataclass, field

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, IntegerField, Min, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from custom_auth.models import Review, Watchlist
from movies.models import Movie
from movies.services import predicted_ratings

MODE_QUICKEST = 'quickest'
MODE_RANDOM = 'random'
MODES = (MODE_QUICKEST, MODE_RANDOM)

# Quickest Watch: minutes the viewer has; 0 = any length.
TIME_LIMITS = (90, 120, 0)
DEFAULT_TIME = 90
TIME_LABELS = {90: '90 min', 120: '2 hours', 0: 'any length'}

# Random Movie: where to pick from.
SOURCE_WATCHLIST = 'watchlist'
SOURCE_FOR_YOU = 'foryou'
SOURCE_ANY = 'any'
SOURCES = (SOURCE_WATCHLIST, SOURCE_FOR_YOU, SOURCE_ANY)
DEFAULT_SOURCE = SOURCE_FOR_YOU
FOR_YOU_MIN = 7.5

MAX_EXCLUDED_IDS = 50
POSTER_SIZE = 'w342'


@dataclass
class QuickPick:
    movie: Movie
    mode: str
    option: object          # minutes (quickest) or source (random)
    source: str             # 'watchlist' | 'catalog' | 'foryou' | 'imdb' | 'unwatched' | 'least_watched'
    reason: str
    position: int | None = None
    pool_size: int = 0
    wrapped: bool = False
    ranked_by: str = ''     # quickest only: 'for_you' | 'imdb'
    extra: dict = field(default_factory=dict)


def parse_exclude_ids(raw):
    """Parse a comma-separated id list from the query string, ignoring junk."""
    ids = []
    for part in (raw or '').split(','):
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
        if len(ids) >= MAX_EXCLUDED_IDS:
            break
    return ids


def parse_time(raw):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIME
    return value if value in TIME_LIMITS else DEFAULT_TIME


def parse_source(raw):
    return raw if raw in SOURCES else DEFAULT_SOURCE


def _movie_ct():
    return ContentType.objects.get_for_model(Movie)


def _user_reviewed_ids(user, ct):
    return Review.objects.filter(user=user, content_type=ct).order_by().values('object_id')


def _watchlist_ids(user, ct):
    return Watchlist.objects.filter(user=user, content_type=ct).order_by().values('object_id')


def _first_not_shown(ordered_ids, exclude_ids):
    """(index, wrapped) of the first id not shown yet; start over when all were."""
    shown = set(exclude_ids)
    for index, movie_id in enumerate(ordered_ids):
        if movie_id not in shown:
            return index, False
    return 0, bool(shown)


# ---- Quickest Watch -------------------------------------------------------

def pick_quickest_movie(user, exclude_ids=(), minutes=DEFAULT_TIME):
    ct = _movie_ct()
    candidates = (
        Movie.objects.filter(status='Released', runtime__gt=0)
        .exclude(id__in=_user_reviewed_ids(user, ct))
    )
    if minutes:
        candidates = candidates.filter(runtime__lte=minutes)
    on_watchlist = candidates.filter(id__in=_watchlist_ids(user, ct))
    if on_watchlist.exists():
        pool, source = on_watchlist, 'watchlist'
    else:
        pool, source = candidates, 'catalog'

    rows = list(pool.values_list('id', 'tmdb_id', 'imdb_rating', 'runtime', 'title'))
    if not rows:
        return None
    predictions = predicted_ratings.get_for_user(user.id)
    ranked_by = 'for_you' if any(predictions.get(int(r[1])) for r in rows if r[1]) else 'imdb'

    def rank(row):
        movie_id, tmdb_id, imdb, runtime, title = row
        if ranked_by == 'for_you':
            score = predictions.get(int(tmdb_id)) if tmdb_id else None
        else:
            score = float(imdb) if imdb is not None else None
        return (-(score if score is not None else -1.0), runtime, title, movie_id)

    rows.sort(key=rank)
    ordered_ids = [r[0] for r in rows]
    index, wrapped = _first_not_shown(ordered_ids, exclude_ids)
    movie = Movie.objects.get(id=ordered_ids[index])

    best = 'Best match' if ranked_by == 'for_you' else 'Highest rated'
    fits = f" that fit in {TIME_LABELS[minutes]}" if minutes else ''
    if source == 'watchlist':
        reason = f"{best} of the {len(rows)} on your watchlist{fits}"
    else:
        reason = f"Nothing on your watchlist fits, so: {best.lower()} of {len(rows)} unseen movies{fits}"
    return QuickPick(
        movie=movie, mode=MODE_QUICKEST, option=minutes, source=source, reason=reason,
        position=index + 1, pool_size=len(rows), wrapped=wrapped, ranked_by=ranked_by,
    )


# ---- Random Movie ---------------------------------------------------------

def _random_from(pool, exclude_ids):
    """A random movie from ``pool`` not shown yet; (movie, wrapped)."""
    exclude_ids = list(exclude_ids)
    fresh = pool.exclude(id__in=exclude_ids) if exclude_ids else pool
    wrapped = False
    if not fresh.exists():
        fresh, wrapped = pool, bool(exclude_ids)
    return fresh.order_by('?').first(), wrapped


def pick_random_movie(user, exclude_ids=(), source=DEFAULT_SOURCE):
    ct = _movie_ct()
    base = Movie.objects.filter(status='Released').exclude(id__in=_user_reviewed_ids(user, ct))

    if source == SOURCE_WATCHLIST:
        pool = base.filter(id__in=_watchlist_ids(user, ct))
        movie, wrapped = _random_from(pool, exclude_ids)
        if movie is None:
            return None
        size = pool.count()
        return QuickPick(movie=movie, mode=MODE_RANDOM, option=source, source='watchlist',
                         reason=f"Random from the {size} unwatched on your watchlist",
                         pool_size=size, wrapped=wrapped)

    if source == SOURCE_FOR_YOU:
        predictions = predicted_ratings.get_for_user(user.id)
        liked = [tmdb_id for tmdb_id, score in predictions.items() if score >= FOR_YOU_MIN]
        if liked:
            pool, picked_by = base.filter(tmdb_id__in=liked), 'foryou'
        else:
            pool, picked_by = base.filter(imdb_rating__gte=FOR_YOU_MIN), 'imdb'
        movie, wrapped = _random_from(pool, exclude_ids)
        if movie is None:
            return None
        size = pool.count()
        reason = (f"Random from {size} unseen movies you'd rate {FOR_YOU_MIN}+" if picked_by == 'foryou'
                  else f"Random from {size} unseen movies rated {FOR_YOU_MIN}+ on IMDb")
        return QuickPick(movie=movie, mode=MODE_RANDOM, option=source, source=picked_by,
                         reason=reason, pool_size=size, wrapped=wrapped)

    # Anything: the least-reviewed movies first (nobody has seen them, then 1 review, ...)
    review_count = (
        Review.objects.filter(content_type=ct, object_id=OuterRef('pk'))
        .order_by().values('object_id').annotate(n=Count('id')).values('n')
    )
    counted = base.annotate(review_count=Coalesce(Subquery(review_count, output_field=IntegerField()), Value(0)))
    exclude_ids = list(exclude_ids)
    pool = counted.exclude(id__in=exclude_ids) if exclude_ids else counted
    wrapped = False
    if not pool.exists():
        pool, wrapped = counted, bool(exclude_ids)
    if not pool.exists():
        return None
    min_reviews = pool.aggregate(m=Min('review_count'))['m'] or 0
    tier = pool.filter(review_count=min_reviews)
    movie = tier.order_by('?').first()
    size = tier.count()
    if min_reviews == 0:
        picked_by, reason = 'unwatched', f"Nobody here has reviewed it: 1 of {size} untouched movies"
    else:
        noun = 'review' if min_reviews == 1 else 'reviews'
        picked_by, reason = 'least_watched', f"One of the least-watched movies you haven't seen ({min_reviews} {noun})"
    return QuickPick(movie=movie, mode=MODE_RANDOM, option=source, source=picked_by,
                     reason=reason, pool_size=size, wrapped=wrapped)


def pick_movie(mode, user, exclude_ids=(), option=None):
    if mode == MODE_QUICKEST:
        return pick_quickest_movie(user, exclude_ids, parse_time(option))
    if mode == MODE_RANDOM:
        return pick_random_movie(user, exclude_ids, parse_source(option))
    raise ValueError(f"Unknown quick pick mode: {mode}")


def empty_reason(mode, option):
    """What the dialog says when ``pick_movie`` found nothing."""
    if mode == MODE_QUICKEST:
        minutes = parse_time(option)
        if minutes:
            return f"No unseen movie fits in {TIME_LABELS[minutes]}. Try a longer time."
        return "No unseen movies to pick from yet."
    source = parse_source(option)
    if source == SOURCE_WATCHLIST:
        return "Your watchlist has no unwatched movies."
    if source == SOURCE_FOR_YOU:
        return f"No unseen movies rated {FOR_YOU_MIN}+ right now. Try Anything."
    return "No released movies to pick from yet."


def _sized_poster(url):
    if url and 'image.tmdb.org/t/p/' in url:
        return url.replace('/t/p/original/', f'/t/p/{POSTER_SIZE}/')
    return url or ''


def serialize_pick(pick, user):
    """Payload for the Discover dialog."""
    movie = pick.movie
    ct = _movie_ct()
    hours, minutes = divmod(movie.runtime or 0, 60)
    runtime_display = (f"{hours}h {minutes}m" if hours else f"{minutes}m") if movie.runtime else ''
    for_you = predicted_ratings.get_for_movie(user.id, movie.tmdb_id) if movie.tmdb_id else None
    return {
        'mode': pick.mode,
        'option': pick.option,
        'source': pick.source,
        'reason': pick.reason,
        'position': pick.position,
        'pool_size': pick.pool_size,
        'wrapped': pick.wrapped,
        'ranked_by': pick.ranked_by,
        'movie': {
            'id': movie.id,
            'tmdb_id': movie.tmdb_id,
            'title': movie.title,
            'year': movie.release_date.year if movie.release_date else None,
            'runtime': movie.runtime,
            'runtime_display': runtime_display,
            'imdb_rating': float(movie.imdb_rating) if movie.imdb_rating is not None else None,
            'rating': round(movie.rating, 1) if movie.rating else None,
            'for_you': for_you,
            'poster': _sized_poster(movie.poster),
            'description': movie.description or '',
            'genres': list(movie.genres.order_by('name').values_list('name', flat=True)[:3]),
            'url': movie.get_absolute_url(),
            'on_watchlist': Watchlist.objects.filter(
                user=user, content_type=ct, object_id=movie.id).exists(),
        },
    }
