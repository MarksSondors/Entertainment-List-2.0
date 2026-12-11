"""Which IMDb episode is which of our (TMDB-numbered) episodes.

Source: IMDb's ``title.episode.tsv.gz`` (https://datasets.imdbws.com/, no key, regenerated daily,
about 9M rows): ``tconst, parentTconst, seasonNumber, episodeNumber``. Its numbers are IMDb's, and
TMDB numbers some shows differently: anime is often one long season on one site and several
seasons on the other, and a season can differ by an extra special or a split double episode.
A wrong match puts another episode's rating on a cell, so a season is matched only when the two
sites agree closely enough:

* every season within ``SEASON_SLACK`` episodes of IMDb's count: match by (season, episode);
* seasons numbered differently but the show's totals within ``SEASON_SLACK``: match by
  position in the whole run (S1E1, S1E2, ... counted across seasons);
* otherwise: match only the seasons within ``SEASON_SLACK``; leave the rest unmatched.

Specials (season 0) and IMDb episodes without a season or episode number are never matched.
IMDb licenses the datasets for personal, non-commercial use only.
"""
from __future__ import annotations

import gzip
from collections import Counter

EPISODES_URL = 'https://datasets.imdbws.com/title.episode.tsv.gz'
HEADER = ['tconst', 'parentTconst', 'seasonNumber', 'episodeNumber']
# The real file has ~9M rows. Far fewer means a truncated or wrong file, not real data.
MIN_ROWS = 1_000_000
# How many episodes a season may differ by and still be matched by number: covers a season
# where one site already lists the next episodes and the other does not yet.
SEASON_SLACK = 2

Key = tuple[int, int]  # (season_number, episode_number)


def parse_episode_index(fileobj, show_ids: set[str]) -> tuple[dict[str, dict[Key, str]], int]:
    """Read the gzipped TSV: ``({show imdb_id: {(season, episode): episode imdb_id}}, total_rows)``.

    Only rows whose parent is in ``show_ids`` are kept, and only numbered regular episodes.
    """
    found: dict[str, dict[Key, str]] = {}
    rows = 0
    with gzip.open(fileobj, 'rt', encoding='utf-8', newline='') as text:
        header = next(text, '').rstrip('\r\n').split('\t')
        if header[:4] != HEADER:
            raise ValueError(f'unexpected header {header!r}')
        for line in text:
            rows += 1
            parts = line.rstrip('\r\n').split('\t')
            if len(parts) < 4 or parts[1] not in show_ids:
                continue
            try:
                season, episode = int(parts[2]), int(parts[3])
            except ValueError:  # '\N': no season or episode number on IMDb
                continue
            if season > 0 and episode > 0:
                found.setdefault(parts[1], {})[(season, episode)] = parts[0]
    return found, rows


def _close(a: int, b: int) -> bool:
    return abs(a - b) <= SEASON_SLACK


def match_show(ours: list[Key], imdb: dict[Key, str]) -> dict[Key, str]:
    """Map our regular episodes ``(season, episode)`` to IMDb episode ids, by the rules above."""
    ours = sorted(k for k in set(ours) if k[0] > 0)
    if not ours or not imdb:
        return {}
    our_counts = Counter(s for s, _ in ours)
    imdb_counts = Counter(s for s, _ in imdb)

    good = {s for s in our_counts if imdb_counts.get(s) and _close(our_counts[s], imdb_counts[s])}
    if len(good) == len(our_counts):
        return {k: imdb[k] for k in ours if k in imdb}

    if _close(len(ours), len(imdb)):
        theirs = sorted(imdb)
        return {k: imdb[t] for k, t in zip(ours, theirs)}

    return {k: imdb[k] for k in ours if k[0] in good and k in imdb}
