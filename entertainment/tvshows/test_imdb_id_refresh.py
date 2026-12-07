"""Regression tests for the IMDb ID refresh in ``update_single_tvshow``.

Covers the bug where the refresh copied ``tvdb_id`` from TMDB's ``external_ids``
but never ``imdb_id``. A show added before TMDB listed its IMDb ID kept an empty
one forever, which also left it without an IMDb rating and out of the Stremio addon.
"""
from unittest.mock import patch

from django.test import TestCase, override_settings

from tvshows.models import TVShow
from tvshows.tasks import update_single_tvshow

# CI has no Redis and no TMDB token (see .github/workflows): never touch either.
LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


def _tmdb_payload(external_ids):
    return {
        'status': 'Ended',
        'overview': 'Overview',
        'vote_average': 9.0,
        'name': 'Test Show',
        'original_name': 'Test Show',
        'external_ids': external_ids,
    }


@override_settings(CACHES=LOCMEM_CACHE)
class UpdateSingleTVShowImdbIdTests(TestCase):
    def setUp(self):
        self.show = TVShow.objects.create(
            title='Test Show', original_title='Test Show', description='Overview',
            tmdb_id=293607, rating=9.0, status='Ended', imdb_id=None, tvdb_id=None,
        )

    def _run_update(self, external_ids):
        with patch('tvshows.tasks.TVShowsService') as service_cls, \
                patch('tvshows.tasks.MoviesService'), patch('tvshows.tasks.async_task'):
            service_cls.return_value.get_show_details.return_value = _tmdb_payload(external_ids)
            result = update_single_tvshow(self.show.id)
        self.assertFalse(str(result).startswith('Error'), result)
        self.show.refresh_from_db()

    def test_imdb_id_listed_after_import_is_written(self):
        """The reported case: stored nothing, TMDB now lists both IDs."""
        self._run_update({'imdb_id': 'tt39201866', 'tvdb_id': 466304})
        self.assertEqual(self.show.imdb_id, 'tt39201866')
        self.assertEqual(self.show.tvdb_id, 466304)

    def test_changed_imdb_id_replaces_the_stored_one(self):
        self.show.imdb_id = 'tt0000001'
        self.show.save(update_fields=['imdb_id'])

        self._run_update({'imdb_id': 'tt39201866'})
        self.assertEqual(self.show.imdb_id, 'tt39201866')

    def test_missing_or_empty_imdb_id_does_not_wipe(self):
        self.show.imdb_id = 'tt39201866'
        self.show.save(update_fields=['imdb_id'])

        for payload in ({'imdb_id': None}, {'imdb_id': ''}, {}):
            with self.subTest(payload=payload):
                self._run_update(payload)
                self.assertEqual(self.show.imdb_id, 'tt39201866')
