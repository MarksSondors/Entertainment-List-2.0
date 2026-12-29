"""IMDb ids of episodes, taken from TMDB's ``external_ids``.

TMDB is the only source. Our episodes use TMDB's numbering, so its answer for S1E30 is about our
S1E30 even when IMDb splits that show into seasons differently or lists it as separate shows.
"""
from __future__ import annotations

import logging
from collections import defaultdict

import requests

from api.services.tvshows import TVShowsService

logger = logging.getLogger(__name__)

# TMDB answers at most this many appended sub-requests per call.
BATCH = 20


def _tmdb_ids(service, show_tmdb_id: int, episodes: list) -> dict:
    """``{Episode: imdb_id, or '' when TMDB lists none}``, for the episodes TMDB answered about."""
    answers = {}
    for start in range(0, len(episodes), BATCH):
        paths = {f'season/{e.season.season_number}/episode/{e.episode_number}/external_ids': e
                 for e in episodes[start:start + BATCH]}
        data = service.get_show_details(show_tmdb_id, append_to_response=','.join(paths)) or {}
        for path, episode in paths.items():
            if path in data:
                answers[episode] = (data[path].get('imdb_id') or '').strip()
    return answers


def refresh_episode_imdb_ids() -> dict:
    """Store TMDB's IMDb id on every episode, specials included.

    A blank answer keeps the stored id, unless TMDB gives that id to another episode of the show.
    An episode whose id changes loses its rating, which belonged to the old id; the ratings sync
    that runs next fills in the right one.
    """
    from tvshows.models import Episode

    by_show = defaultdict(list)
    for episode in (Episode.objects.select_related('season__show')
                    .order_by('season__show_id', 'season__season_number', 'episode_number')
                    .only('id', 'episode_number', 'imdb_id', 'season__season_number', 'season__show__tmdb_id')):
        by_show[episode.season.show.tmdb_id].append(episode)

    service = TVShowsService()
    result = {'shows': len(by_show), 'ids_written': 0, 'ids_cleared': 0, 'shows_failed': 0}
    for show_tmdb_id, episodes in by_show.items():
        try:
            answers = _tmdb_ids(service, show_tmdb_id, episodes)
        except (requests.ConnectionError, requests.Timeout) as exc:
            # The service has already retried. With TMDB down, every other show would wait as long.
            logger.warning('Episode IMDb ids: stopped, TMDB is unreachable: %s', exc)
            result['error'] = str(exc)
            break
        except requests.RequestException as exc:  # e.g. a 404 for a show TMDB removed
            logger.warning('Episode IMDb ids: skipped TMDB show %s: %s', show_tmdb_id, exc)
            result['shows_failed'] += 1
            continue

        listed = {imdb_id for imdb_id in answers.values() if imdb_id}
        changed = []
        for episode, imdb_id in answers.items():
            if imdb_id and imdb_id != episode.imdb_id:
                episode.imdb_id = imdb_id
                result['ids_written'] += 1
            elif not imdb_id and episode.imdb_id in listed:
                episode.imdb_id = None
                result['ids_cleared'] += 1
            else:
                continue
            episode.imdb_rating = episode.imdb_votes = episode.imdb_rating_updated = None
            changed.append(episode)
        if changed:
            Episode.objects.bulk_update(
                changed, ['imdb_id', 'imdb_rating', 'imdb_votes', 'imdb_rating_updated'], batch_size=500)
    logger.info('Episode IMDb ids: %s', result)
    return result
