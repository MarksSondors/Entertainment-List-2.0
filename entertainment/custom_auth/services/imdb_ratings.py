"""IMDb's public rating for every movie, TV show and TV episode we have an IMDb id for.

Source: IMDb's own dataset, https://datasets.imdbws.com/title.ratings.tsv.gz (no key, regenerated
daily, roughly 1.6M rows). One download covers every title, so the sync is one request a day rather
than one per title. Episodes have no IMDb id of their own here: ``title.episode.tsv.gz`` from the
same place says which IMDb episode is which season and episode of a show, and
``tvshows.services.imdb_episodes`` matches those to ours. IMDb licenses the datasets for personal,
non-commercial use only.

A failed or partial download writes nothing, and a title missing from the ratings file keeps the
rating it already has: a blank never replaces a stored number. A failure on the episode side only
skips episodes; movies and shows are still updated.
"""
from __future__ import annotations

import gzip
import logging
from decimal import Decimal, InvalidOperation

import requests
from django.utils import timezone

logger = logging.getLogger(__name__)

RATINGS_URL = 'https://datasets.imdbws.com/title.ratings.tsv.gz'
TIMEOUT = (10, 120)  # connect, read
# The real file has ~1.6M rows. Far fewer means a truncated or wrong file, not real data.
MIN_ROWS = 100_000
HEADER = ['tconst', 'averageRating', 'numVotes']
FIELDS = ['imdb_rating', 'imdb_votes', 'imdb_rating_updated']
EPISODE_FIELDS = ['imdb_id', *FIELDS]
TENTH = Decimal('0.1')


def parse_ratings(fileobj, wanted: set[str]) -> tuple[dict[str, tuple[Decimal, int]], int]:
    """Read the gzipped TSV and return ``({imdb_id: (rating, votes)}, total_rows)`` for ``wanted`` ids."""
    found: dict[str, tuple[Decimal, int]] = {}
    rows = 0
    with gzip.open(fileobj, 'rt', encoding='utf-8', newline='') as text:
        header = next(text, '').rstrip('\r\n').split('\t')
        if header[:3] != HEADER:
            raise ValueError(f'unexpected header {header!r}')
        for line in text:
            rows += 1
            imdb_id, _, rest = line.partition('\t')
            if imdb_id not in wanted:
                continue
            rating, _, votes = rest.rstrip('\r\n').partition('\t')
            try:
                value, count = Decimal(rating).quantize(TENTH), int(votes)
            except (InvalidOperation, ValueError):
                continue
            if Decimal('1') <= value <= Decimal('10') and count >= 0:
                found[imdb_id] = (value, count)
    return found, rows


def _targets():
    """``{imdb_id: [Movie/TVShow rows]}`` for every title with an IMDb id."""
    from movies.models import Movie
    from tvshows.models import TVShow

    targets: dict[str, list] = {}
    for model in (Movie, TVShow):
        rows = (model.objects.exclude(imdb_id__isnull=True).exclude(imdb_id='')
                .only('id', 'imdb_id', *FIELDS))
        for obj in rows:
            targets.setdefault(obj.imdb_id.strip(), []).append(obj)
    return targets


def _open_download(url):
    """Stream a dataset file; returns ``(response, raw gzip file object)``."""
    response = requests.get(url, stream=True, timeout=TIMEOUT)
    response.raise_for_status()
    response.raw.decode_content = False  # the body is the .gz file itself
    return response, response.raw


def _episode_targets(fileobj, min_rows: int) -> tuple[dict[str, list], list, dict]:
    """Match our episodes to IMDb episode ids.

    Returns ``(targets, unmatched, info)``: ``{episode imdb_id: [Episode rows]}``; the episodes
    that carry IMDb data but no longer match (shows IMDb lists episodes for only), whose stored
    IMDb data is cleared; and counts for the log. Raises on a failed download or parse, and the
    caller then skips episodes.
    """
    from tvshows.models import Episode, TVShow
    from tvshows.services import imdb_episodes

    shows: dict[int, str] = {
        pk: imdb_id.strip()
        for pk, imdb_id in TVShow.objects.exclude(imdb_id__isnull=True).exclude(imdb_id='')
        .values_list('id', 'imdb_id')
    }
    response = None
    try:
        if fileobj is None:
            response, fileobj = _open_download(imdb_episodes.EPISODES_URL)
        index, rows = imdb_episodes.parse_episode_index(fileobj, set(shows.values()))
    finally:
        if response is not None:
            response.close()
    if rows < min_rows:
        raise ValueError(f'episode file had {rows} rows, expected at least {min_rows}')

    by_show: dict[int, list] = {}
    episodes = (Episode.objects.filter(season__show_id__in=shows, season__season_number__gt=0)
                .select_related('season').only('id', 'episode_number', 'season__season_number',
                                               'season__show_id', *EPISODE_FIELDS))
    for episode in episodes:
        by_show.setdefault(episode.season.show_id, []).append(episode)

    targets: dict[str, list] = {}
    unmatched: list = []
    for show_id, show_episodes in by_show.items():
        listed = index.get(shows[show_id])
        if not listed:  # IMDb lists no episodes for this show: keep whatever we have
            continue
        keyed = {(e.season.season_number, e.episode_number): e for e in show_episodes}
        matched = imdb_episodes.match_show(list(keyed), listed)
        for key, episode in keyed.items():
            if key in matched:
                targets.setdefault(matched[key], []).append(episode)
            elif episode.imdb_id or episode.imdb_rating is not None:
                unmatched.append(episode)
    info = {'episode_rows': rows, 'episodes_matched': sum(len(v) for v in targets.values())}
    return targets, unmatched, info


def _episode_changes(targets: dict[str, list], unmatched: list, found: dict, now) -> list:
    """The Episode rows whose IMDb id, rating or votes change."""
    changed = []
    for imdb_id, episodes in targets.items():
        hit = found.get(imdb_id)
        for episode in episodes:
            if episode.imdb_id != imdb_id:
                # matched to a different IMDb episode: its rating or none, never the old episode's
                episode.imdb_id = imdb_id
                episode.imdb_rating, episode.imdb_votes = hit if hit else (None, None)
                episode.imdb_rating_updated = now
                changed.append(episode)
            elif hit and (episode.imdb_rating, episode.imdb_votes) != hit:
                episode.imdb_rating, episode.imdb_votes = hit
                episode.imdb_rating_updated = now
                changed.append(episode)
    for episode in unmatched:
        episode.imdb_id = episode.imdb_rating = episode.imdb_votes = None
        episode.imdb_rating_updated = now
        changed.append(episode)
    return changed


def sync_imdb_ratings(fileobj=None, min_rows: int = MIN_ROWS, episodes_fileobj=None,
                      min_episode_rows: int | None = None) -> dict:
    """Download IMDb's ratings file and store the rating and vote count on matching titles.

    ``fileobj`` (a gzipped ratings TSV) and ``episodes_fileobj`` (a gzipped title.episode TSV)
    replace the downloads, for tests; ``fileobj`` without ``episodes_fileobj`` skips episodes.
    Only rows whose values changed are written, via ``bulk_update``, which leaves ``date_updated``
    alone so the TMDB refresh rotation (oldest ``date_updated`` first) is unaffected.
    """
    from tvshows.models import Episode
    from tvshows.services.imdb_episodes import MIN_ROWS as EPISODE_MIN_ROWS

    targets = _targets()
    episode_targets, unmatched, episode_info = {}, [], {}
    if fileobj is None or episodes_fileobj is not None:
        try:
            episode_targets, unmatched, episode_info = _episode_targets(
                episodes_fileobj, EPISODE_MIN_ROWS if min_episode_rows is None else min_episode_rows)
        except Exception as exc:  # a bad episode file must not stop the movie/show ratings
            logger.warning("IMDb episode ratings skipped: %s", exc)
            episode_info = {'episodes_error': str(exc)}

    response = None
    try:
        if fileobj is None:
            response, fileobj = _open_download(RATINGS_URL)
        found, rows = parse_ratings(fileobj, set(targets) | set(episode_targets))
    except (requests.RequestException, OSError, EOFError, ValueError) as exc:
        logger.warning("IMDb ratings sync skipped, download or parse failed: %s", exc)
        return {'error': str(exc)}
    finally:
        if response is not None:
            response.close()

    if rows < min_rows:
        logger.warning("IMDb ratings sync skipped: file had %s rows, expected at least %s", rows, min_rows)
        return {'error': f'only {rows} rows', 'rows': rows}

    now = timezone.now()
    changed: dict[type, list] = {}
    for imdb_id, objs in targets.items():
        hit = found.get(imdb_id)
        if hit is None:  # not rated on IMDb (yet): keep what we have
            continue
        rating, votes = hit
        for obj in objs:
            if obj.imdb_rating != rating or obj.imdb_votes != votes:
                obj.imdb_rating, obj.imdb_votes, obj.imdb_rating_updated = rating, votes, now
                changed.setdefault(type(obj), []).append(obj)

    result = {'rows': rows, 'matched': len(found), 'titles': len(targets), **episode_info}
    for model, objs in changed.items():
        model.objects.bulk_update(objs, FIELDS, batch_size=500)
        result[f'updated_{model._meta.model_name}'] = len(objs)
    episodes_changed = _episode_changes(episode_targets, unmatched, found, now)
    if episodes_changed:
        Episode.objects.bulk_update(episodes_changed, EPISODE_FIELDS, batch_size=500)
        result['updated_episode'] = len(episodes_changed)
    logger.info("IMDb ratings sync: %s", result)
    return result


def imdb_rating_text(media) -> str | None:
    """The stored rating as Stremio's ``imdbRating`` string (``'8.4'``), or None."""
    rating = getattr(media, 'imdb_rating', None)
    return f'{rating:.1f}' if rating is not None else None
