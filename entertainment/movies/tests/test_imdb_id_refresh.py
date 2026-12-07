"""Regression tests for the IMDb ID refresh in ``update_single_movie``.

Covers the bug where the refresh never wrote ``imdb_id``. A movie imported before
TMDB listed its IMDb ID kept an empty one forever, which also left it without an
IMDb rating and out of the Stremio addon.
"""
from unittest.mock import patch

from django.test import TestCase, override_settings

from movies.models import Movie
from movies.tasks import update_single_movie

# CI has no Redis and no TMDB token (see .github/workflows): never touch either.
LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


def _tmdb_payload(**overrides):
    data = {
        'status': 'Released',
        'overview': 'Overview',
        'vote_average': 7.5,
        'runtime': 120,
        'title': 'Test Movie',
        'original_title': 'Test Movie',
        'release_date': '2020-01-01',
    }
    data.update(overrides)
    return data


@override_settings(CACHES=LOCMEM_CACHE)
class UpdateSingleMovieImdbIdTests(TestCase):
    def setUp(self):
        self.movie = Movie.objects.create(
            title='Test Movie', original_title='Test Movie', description='Overview',
            tmdb_id=1466013, runtime=120, rating=7.5, status='Released', imdb_id=None,
        )

    def _run_update(self, payload):
        with patch('movies.tasks.MoviesService') as service_cls, patch('movies.tasks.async_task'):
            service_cls.return_value.get_movie_details.return_value = payload
            result = update_single_movie(self.movie.id)
        self.assertFalse(str(result).startswith('Error'), result)
        self.movie.refresh_from_db()

    def test_imdb_id_listed_after_import_is_written(self):
        """The reported case: stored nothing, TMDB now lists the IMDb ID."""
        self._run_update(_tmdb_payload(imdb_id='tt36640622'))
        self.assertEqual(self.movie.imdb_id, 'tt36640622')

    def test_changed_imdb_id_replaces_the_stored_one(self):
        self.movie.imdb_id = 'tt0000001'
        self.movie.save(update_fields=['imdb_id'])

        self._run_update(_tmdb_payload(imdb_id='tt36640622'))
        self.assertEqual(self.movie.imdb_id, 'tt36640622')

    def test_missing_or_empty_imdb_id_does_not_wipe(self):
        self.movie.imdb_id = 'tt36640622'
        self.movie.save(update_fields=['imdb_id'])

        for payload in (_tmdb_payload(imdb_id=None), _tmdb_payload(imdb_id=''), _tmdb_payload()):
            with self.subTest(imdb_id=payload.get('imdb_id', 'absent')):
                self._run_update(payload)
                self.assertEqual(self.movie.imdb_id, 'tt36640622')
