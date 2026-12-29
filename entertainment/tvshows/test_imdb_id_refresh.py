"""Regression tests for the IMDb ID refresh in ``update_single_tvshow``.

Covers the bug where the refresh copied ``tvdb_id`` from TMDB's ``external_ids``
but never ``imdb_id``. A show added before TMDB listed its IMDb ID kept an empty
one forever, which also left it without an IMDb rating and out of the Stremio addon.
Also covers the two delays after that fix: a finished show waited weeks for its
refresh, and a new ID waited for the nightly sync to get its rating and episode IDs.
"""
from unittest.mock import patch

from django.test import TestCase, override_settings

from django_q.models import Schedule

from custom_auth.apps import _setup_custom_auth_schedules
from custom_auth.test_imdb_ratings import FakeTMDB, make_show, ratings_file
from tvshows.models import TVShow
from tvshows.tasks import update_ongoing_tvshows, update_single_tvshow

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


def _pending_syncs():
    return Schedule.objects.filter(name='Sync IMDb after a new ID')


@override_settings(CACHES=LOCMEM_CACHE)
class MissingIdIsRefreshedDailyTests(TestCase):
    def test_finished_show_without_an_id_is_in_the_daily_refresh(self):
        def show(n, status, imdb_id):
            return TVShow.objects.create(title=f'S{n}', original_title=f'S{n}', tmdb_id=n,
                                         status=status, imdb_id=imdb_id).id

        expected = {show(1, 'Ended', None), show(2, 'Canceled', ''), show(3, 'Returning Series', 'tt3')}
        show(4, 'Ended', 'tt4')
        with patch('tvshows.tasks.async_task') as queued:
            update_ongoing_tvshows()
        self.assertEqual({call.args[1] for call in queued.call_args_list}, expected)
        self.assertEqual(queued.call_count, len(expected))


@override_settings(CACHES=LOCMEM_CACHE)
class NewIdQueuesSyncTests(TestCase):
    def setUp(self):
        self.show, self.episodes = make_show(60, None, {1: 2}, status='Ended')

    def test_id_typed_in_later_reaches_rating_and_episodes(self):
        """The reported case: ID entered by hand, episodes still without theirs."""
        self.assertFalse(_pending_syncs().exists())
        self.show.imdb_id = 'tt0000060'
        self.show.save()

        pending = _pending_syncs().get()
        self.assertEqual((pending.schedule_type, pending.repeats), (Schedule.ONCE, -1))

        from custom_auth.services import imdb_ratings
        real_sync = imdb_ratings.sync_imdb_ratings
        module, func = pending.func.rsplit('.', 1)
        tmdb = FakeTMDB({(1, 1): 'tt6001', (1, 2): 'tt6002'})
        ratings = ratings_file([('tt0000060', '8.7', 4842), ('tt6001', '8.1', 50)])
        with patch('tvshows.services.imdb_episodes.TVShowsService', return_value=tmdb), \
                patch('custom_auth.services.imdb_ratings.sync_imdb_ratings',
                      lambda: real_sync(ratings, min_rows=1)):
            getattr(__import__(module, fromlist=[func]), func)()

        self.show.refresh_from_db()
        self.assertEqual(str(self.show.imdb_rating), '8.7')
        for key, imdb_id in (((1, 1), 'tt6001'), ((1, 2), 'tt6002')):
            self.episodes[key].refresh_from_db()
            self.assertEqual(self.episodes[key].imdb_id, imdb_id)

    def test_show_imported_with_an_id_queues_a_sync(self):
        make_show(61, 'tt0000061', {})
        self.assertEqual(_pending_syncs().count(), 1)

    def test_several_new_ids_share_one_sync(self):
        for n in (62, 63, 64):
            make_show(n, f'tt00000{n}', {})
        self.assertEqual(_pending_syncs().count(), 1)

    def test_saves_that_do_not_change_the_id_queue_nothing(self):
        self.show.imdb_id = 'tt0000060'
        self.show.save()
        _pending_syncs().delete()

        self.show.title = 'Renamed'
        self.show.save()
        self.show.save(update_fields=['date_updated'])
        self.show.imdb_id = ''
        self.show.save()
        self.assertFalse(_pending_syncs().exists())

    def test_nightly_schedule_setup_survives_a_pending_sync(self):
        """post_migrate looks the nightly row up by func on every deploy."""
        self.show.imdb_id = 'tt0000060'
        self.show.save()
        _setup_custom_auth_schedules(sender=None)
        _setup_custom_auth_schedules(sender=None)
        self.assertEqual(Schedule.objects.filter(func='custom_auth.tasks.sync_imdb_ratings').count(), 1)
        self.assertEqual(_pending_syncs().count(), 1)
