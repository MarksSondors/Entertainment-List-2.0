"""IMDb rating: daily sync from IMDb's dataset; TMDB + IMDb badges on movie/TV pages; count filters."""

import datetime
import gzip
import io
from decimal import Decimal
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from custom_auth.models import Person
from custom_auth.services.imdb_ratings import sync_imdb_ratings
from custom_auth.templatetags.rating_extras import compact_count, thousands
from movies.models import Movie
from tvshows.models import TVShow

User = get_user_model()
LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
HEADER = 'tconst\taverageRating\tnumVotes\n'


def ratings_file(rows, header=HEADER):
    """A gzipped TSV in IMDb's title.ratings format, as a file object."""
    body = header + ''.join(f'{tconst}\t{rating}\t{votes}\n' for tconst, rating, votes in rows)
    return io.BytesIO(gzip.compress(body.encode()))


def make_movie(tmdb_id, imdb_id, **kwargs):
    return Movie.objects.create(title=f'M{tmdb_id}', original_title=f'M{tmdb_id}', tmdb_id=tmdb_id,
                                imdb_id=imdb_id, runtime=100, rating=7.0, **kwargs)


class CountFilterTests(SimpleTestCase):
    def test_compact_count(self):
        cases = {812: '812', 1000: '1K', 1234: '1.2K', 9960: '10K', 45321: '45K', 999_999: '1M',
                 1_000_000: '1M', 2_134_567: '2.1M', 12_600_000: '13M', None: '', 'x': ''}
        for value, expected in cases.items():
            self.assertEqual(compact_count(value), expected, value)

    def test_thousands(self):
        self.assertEqual(thousands(2134567), '2,134,567')
        self.assertEqual(thousands(None), '')


@override_settings(CACHES=LOCMEM_CACHE)
class SyncImdbRatingsTests(TestCase):
    def setUp(self):
        self.movie = make_movie(1, 'tt0000001')
        self.kept = make_movie(2, 'tt0000002', imdb_rating=Decimal('6.0'), imdb_votes=10)
        self.no_id = make_movie(3, None)
        self.show = TVShow.objects.create(title='S', original_title='S', tmdb_id=10, imdb_id='tt0000010')
        self.rows = [('tt0000001', '8.4', 2134567), ('tt0000010', '7.9', 45321), ('tt9999999', '5.0', 7)]

    def test_stores_rating_and_votes_for_matching_titles_only(self):
        before = Movie.objects.get(pk=self.movie.pk).date_updated
        result = sync_imdb_ratings(ratings_file(self.rows), min_rows=1)

        self.movie.refresh_from_db()
        self.show.refresh_from_db()
        self.assertEqual((self.movie.imdb_rating, self.movie.imdb_votes), (Decimal('8.4'), 2134567))
        self.assertEqual((self.show.imdb_rating, self.show.imdb_votes), (Decimal('7.9'), 45321))
        self.assertIsNotNone(self.movie.imdb_rating_updated)
        # bulk_update leaves date_updated alone, so the TMDB refresh rotation is unaffected
        self.assertEqual(self.movie.date_updated, before)
        self.assertEqual((result['updated_movie'], result['updated_tvshow']), (1, 1))

    def test_title_missing_from_file_keeps_its_rating(self):
        sync_imdb_ratings(ratings_file(self.rows), min_rows=1)
        self.kept.refresh_from_db()
        self.assertEqual((self.kept.imdb_rating, self.kept.imdb_votes), (Decimal('6.0'), 10))

    def test_unchanged_values_are_not_rewritten(self):
        sync_imdb_ratings(ratings_file(self.rows), min_rows=1)
        stamp = Movie.objects.get(pk=self.movie.pk).imdb_rating_updated
        result = sync_imdb_ratings(ratings_file(self.rows), min_rows=1)
        self.assertNotIn('updated_movie', result)
        self.assertEqual(Movie.objects.get(pk=self.movie.pk).imdb_rating_updated, stamp)

    def test_short_truncated_or_wrong_files_write_nothing(self):
        full = ratings_file(self.rows).getvalue()
        bad_files = {
            'too few rows for the real floor': (ratings_file(self.rows), {}),
            'truncated gzip': (io.BytesIO(full[:len(full) // 2]), {'min_rows': 1}),
            'wrong header': (ratings_file(self.rows, header='id\tscore\tvotes\n'), {'min_rows': 1}),
            'not gzip': (io.BytesIO(b'<html>blocked</html>'), {'min_rows': 1}),
        }
        for label, (fileobj, kwargs) in bad_files.items():
            result = sync_imdb_ratings(fileobj, **kwargs)
            self.assertIn('error', result, label)
        self.assertFalse(Movie.objects.filter(imdb_rating__isnull=False).exclude(pk=self.kept.pk).exists())
        self.assertFalse(TVShow.objects.filter(imdb_rating__isnull=False).exists())

    def test_rows_with_bad_values_are_skipped(self):
        rows = [('tt0000001', 'N/A', 5), ('tt0000010', '11.0', 5)]
        sync_imdb_ratings(ratings_file(rows), min_rows=1)
        self.assertIsNone(Movie.objects.get(pk=self.movie.pk).imdb_rating)
        self.assertIsNone(TVShow.objects.get(pk=self.show.pk).imdb_rating)

    @mock.patch('custom_auth.services.imdb_ratings.requests.get')
    def test_downloads_imdb_dataset(self, get):
        response = get.return_value
        response.raw = ratings_file(self.rows)
        sync_imdb_ratings(min_rows=1)
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ['https://datasets.imdbws.com/title.ratings.tsv.gz'])
        self.assertEqual(Movie.objects.get(pk=self.movie.pk).imdb_rating, Decimal('8.4'))
        response.close.assert_called_once()

    @mock.patch('custom_auth.services.imdb_ratings.requests.get', side_effect=requests.ConnectionError('down'))
    def test_download_failure_writes_nothing(self, _get):
        self.assertIn('error', sync_imdb_ratings(min_rows=1))
        self.assertEqual(Movie.objects.get(pk=self.kept.pk).imdb_rating, Decimal('6.0'))

    def test_daily_schedule_is_registered(self):
        from django_q.models import Schedule
        from custom_auth.apps import _setup_custom_auth_schedules

        _setup_custom_auth_schedules(sender=None)
        schedule = Schedule.objects.get(func='custom_auth.tasks.sync_imdb_ratings')
        self.assertEqual(schedule.schedule_type, Schedule.DAILY)


def make_show(tmdb_id, imdb_id, seasons, **kwargs):
    """A TVShow with ``seasons`` = {season_number: episode_count}; returns (show, {(s, e): Episode})."""
    from tvshows.models import Episode, Season
    show = TVShow.objects.create(title=f'S{tmdb_id}', original_title=f'S{tmdb_id}', tmdb_id=tmdb_id,
                                 imdb_id=imdb_id, **kwargs)
    episodes = {}
    for number, count in seasons.items():
        season = Season.objects.create(show=show, season_number=number, title=f'Season {number}')
        for e in range(1, count + 1):
            episodes[(number, e)] = Episode.objects.create(season=season, episode_number=e, title=f'Ep {e}')
    return show, episodes


class FakeTMDB:
    """Stands in for TVShowsService. ``ids`` = {(season, episode): imdb_id}, as TMDB lists them."""

    def __init__(self, ids, errors=None):
        self.ids, self.errors, self.calls = ids, errors or {}, []

    def get_show_details(self, show_id, append_to_response=None):
        paths = append_to_response.split(',')
        self.calls.append((show_id, len(paths)))
        if show_id in self.errors:
            raise self.errors[show_id]
        data = {'id': show_id}
        for path in paths:
            _, season, _, episode, _ = path.split('/')
            if (int(season), int(episode)) in self.ids:
                data[path] = {'imdb_id': self.ids[(int(season), int(episode))]}
        return data


@override_settings(CACHES=LOCMEM_CACHE)
class SyncEpisodeTests(TestCase):
    """The nightly task: episode ids from TMDB, then their ratings from IMDb's file."""

    def setUp(self):
        self.show, self.eps = make_show(50, 'tt0000050', {0: 1, 1: 2, 2: 1})
        self.ids = {(0, 1): 'tt5000', (1, 1): 'tt5001', (1, 2): 'tt5002', (2, 1): 'tt5003'}
        self.ratings = [('tt0000050', '8.0', 900), ('tt5000', '6.1', 9), ('tt5001', '7.6', 120),
                        ('tt5002', '9.1', 98765)]

    def sync(self, ids=None, ratings=None, errors=None):
        from custom_auth import tasks
        self.tmdb = FakeTMDB(self.ids if ids is None else ids, errors)
        body = ratings_file(self.ratings if ratings is None else ratings)
        with mock.patch('tvshows.services.imdb_episodes.TVShowsService', return_value=self.tmdb), \
                mock.patch('custom_auth.services.imdb_ratings.sync_imdb_ratings',
                           lambda: sync_imdb_ratings(body, min_rows=1)):
            return tasks.sync_imdb_ratings()

    def stored(self, key):
        episode = type(self.eps[key]).objects.get(pk=self.eps[key].pk)
        return episode.imdb_id, episode.imdb_rating, episode.imdb_votes

    def test_id_from_tmdb_then_rating_for_that_id(self):
        result = self.sync()
        self.assertEqual(self.stored((1, 1)), ('tt5001', Decimal('7.6'), 120))
        self.assertEqual(self.stored((1, 2)), ('tt5002', Decimal('9.1'), 98765))
        self.assertEqual(self.stored((0, 1)), ('tt5000', Decimal('6.1'), 9))  # specials too
        self.assertEqual(self.stored((2, 1)), ('tt5003', None, None))  # not rated on IMDb yet
        self.assertEqual(TVShow.objects.get(pk=self.show.pk).imdb_rating, Decimal('8.0'))
        self.assertEqual((result['episode_ids']['ids_written'], result['updated_episode']), (4, 3))

    def test_wrong_stored_id_is_replaced_with_its_rating(self):
        self.sync(ids={**self.ids, (1, 1): 'tt5002', (1, 2): 'tt5009'})
        self.assertEqual(self.stored((1, 1)), ('tt5002', Decimal('9.1'), 98765))
        self.sync()
        self.assertEqual(self.stored((1, 1)), ('tt5001', Decimal('7.6'), 120))
        # the new id has no rating: the old episode's must not stay behind
        self.sync(ids={**self.ids, (1, 1): 'tt5008'})
        self.assertEqual(self.stored((1, 1)), ('tt5008', None, None))

    def test_blank_or_missing_answer_keeps_the_stored_id(self):
        self.sync()
        for ids in ({key: None for key in self.ids}, {key: '' for key in self.ids}, {}):
            with self.subTest(ids=ids):
                self.sync(ids=ids)
                self.assertEqual(self.stored((1, 1)), ('tt5001', Decimal('7.6'), 120))

    def test_stored_id_that_tmdb_gives_to_another_episode_is_cleared(self):
        self.sync()
        self.sync(ids={**self.ids, (1, 1): None, (1, 2): 'tt5001'})
        self.assertEqual(self.stored((1, 1)), (None, None, None))
        self.assertEqual(self.stored((1, 2)), ('tt5001', Decimal('7.6'), 120))

    def test_nothing_is_rewritten_when_nothing_changed(self):
        self.sync()
        result = self.sync()
        self.assertEqual((result['episode_ids']['ids_written'], result['episode_ids']['ids_cleared']), (0, 0))
        self.assertNotIn('updated_episode', result)

    def test_rating_missing_from_the_file_is_kept(self):
        self.sync()
        self.sync(ratings=[r for r in self.ratings if r[0] != 'tt5001'])
        self.assertEqual(self.stored((1, 1)), ('tt5001', Decimal('7.6'), 120))

    def test_asks_tmdb_in_batches_of_twenty(self):
        make_show(51, None, {1: 41})
        self.sync()
        self.assertEqual([n for show_id, n in self.tmdb.calls if show_id == 51], [20, 20, 1])

    def test_show_removed_from_tmdb_does_not_stop_the_others(self):
        _, other = make_show(52, None, {1: 1})
        result = self.sync(errors={50: requests.HTTPError('404')})
        self.assertEqual(result['episode_ids']['shows_failed'], 1)
        self.assertEqual(self.stored((1, 1))[0], None)
        self.assertEqual(type(other[(1, 1)]).objects.get(pk=other[(1, 1)].pk).imdb_id, 'tt5001')
        self.assertEqual(TVShow.objects.get(pk=self.show.pk).imdb_rating, Decimal('8.0'))

    def test_tmdb_down_stops_asking_but_ratings_still_sync(self):
        make_show(53, None, {1: 1})
        result = self.sync(errors={50: requests.ConnectionError('down'), 53: requests.ConnectionError('down')})
        self.assertIn('error', result['episode_ids'])
        self.assertEqual(len(self.tmdb.calls), 1)
        self.assertEqual(TVShow.objects.get(pk=self.show.pk).imdb_rating, Decimal('8.0'))


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class EpisodeRatingTests(TestCase):
    """Each episode in the season list shows IMDb's rating, or TMDB's when IMDb has none."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='eps', email='eps@example.com', password='pw')
        self.client.force_login(self.user)

    def page(self, show):
        return self.client.get(reverse('tv_show_page', args=[show.tmdb_id])).content.decode()

    def rate(self, episodes, values):
        for key, value in values.items():
            type(episodes[key]).objects.filter(pk=episodes[key].pk).update(
                imdb_id=f'tt9{key[0]}{key[1]:03d}', imdb_rating=Decimal(value), imdb_votes=1234)

    def episode_html(self, html, episode):
        """The markup of one episode row: from its id to the next row (or 3000 characters)."""
        start = html.index(f'id="episode-{episode.id}"')
        end = html.find('class="episode-item"', start)
        return html[start:end if end != -1 else start + 3000]

    def test_imdb_first_then_tmdb_then_nothing(self):
        show, eps = make_show(60, 'tt0000060', {1: 3})
        self.rate(eps, {(1, 1): '9.2'})
        type(eps[(1, 1)]).objects.filter(pk=eps[(1, 1)].pk).update(rating=6.0)  # IMDb wins
        type(eps[(1, 2)]).objects.filter(pk=eps[(1, 2)].pk).update(rating=7.24)
        html = self.page(show)
        first, second, third = (self.episode_html(html, eps[(1, n)]) for n in (1, 2, 3))
        self.assertIn('IMDb 9.2', first)
        self.assertIn('title="1,234 votes on IMDb"', first)
        self.assertNotIn('TMDB', first)
        self.assertIn('TMDB 7.2', second)  # TMDB's score, labelled, when IMDb has none
        self.assertNotIn('IMDb', second)
        self.assertNotIn('IMDb', third)  # neither: no rating rather than a blank
        self.assertNotIn('TMDB', third)
        self.assertNotIn('N/A', third)

    def test_no_separate_ratings_window(self):
        show, eps = make_show(61, 'tt0000061', {1: 2})
        self.rate(eps, {(1, 1): '8.0', (1, 2): '7.0'})
        html = self.page(show)
        self.assertNotIn('Episode Ratings on IMDb', html)
        self.assertNotIn('el-heat', html)

    def test_episode_group_list_gets_both_ratings(self):
        from tvshows.models import EpisodeGroup, EpisodeSubGroup
        show, eps = make_show(62, 'tt0000062', {1: 2})
        self.rate(eps, {(1, 1): '8.8'})
        group = EpisodeGroup.objects.create(show=show, name='Arcs')
        sub = EpisodeSubGroup.objects.create(parent_group=group, name='Arc 1', order=1)
        sub.episodes.set(eps.values())
        data = self.client.get(reverse('subgroup_episodes', args=[sub.id])).json()['episodes']
        by_number = {e['episode_number']: e for e in data}
        self.assertEqual(str(by_number[1]['imdb_rating']), '8.8')
        self.assertIsNone(by_number[2]['imdb_rating'])
        # the template labels the source and has no 'N/A' fallback
        html = self.page(show)
        self.assertNotIn("|| 'N/A'", html)
        self.assertIn('IMDb ${episode.imdb_rating}', html)

    def test_ratings_add_no_query_per_episode(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        small, small_eps = make_show(63, 'tt0000063', {1: 2, 2: 2, 3: 2})
        big, big_eps = make_show(64, 'tt0000064', {1: 12, 2: 12, 3: 12})
        self.rate(small_eps, {k: '8.0' for k in small_eps})
        self.rate(big_eps, {k: '8.0' for k in big_eps})
        self.page(small)  # warm the session/last-active writes

        def count(show):
            with CaptureQueriesContext(connection) as ctx:
                self.page(show)
            return len(ctx)
        self.assertEqual(count(small), count(big))


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class RatingBadgeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='badge', email='badge@example.com', password='pw')
        self.client.force_login(self.user)

    def movie_page(self, movie):
        return self.client.get(reverse('movie_page', args=[movie.tmdb_id])).content.decode()

    def test_movie_page_has_tmdb_and_imdb_badges(self):
        movie = make_movie(20, 'tt0111161', imdb_rating=Decimal('9.3'), imdb_votes=3012345,
                           release_date=datetime.date(1994, 9, 23), status='Released')
        Movie.objects.filter(pk=movie.pk).update(rating=8.734)
        html = self.movie_page(movie)
        self.assertIn('css/components/site-rating', html)
        self.assertIn('<a class="site-rating site-rating-tmdb" href="https://www.themoviedb.org/movie/20/" '
                      'target="_blank" rel="noopener noreferrer"', html)
        self.assertIn('<a class="site-rating site-rating-imdb" href="https://www.imdb.com/title/tt0111161/" '
                      'target="_blank" rel="noopener noreferrer"', html)
        self.assertIn('images/tmdb_logo', html)
        self.assertIn('images/imdb_logo', html)
        self.assertIn('<strong>8.7</strong>/10', html)
        self.assertIn('<strong>9.3</strong>/10', html)
        self.assertIn('3M votes', html)
        self.assertIn('TMDB rating 8.7 out of 10, opens TMDB', html)
        self.assertIn('IMDb rating 9.3 out of 10 from 3,012,345 votes, opens IMDb', html)
        self.assertIn('TMDB: 8.7 • IMDb: 9.3', html)  # status bar
        self.assertNotIn('TMDB Rating:', html)

    def test_unrated_titles_still_link_out(self):
        movie = make_movie(21, 'tt0000021', release_date=datetime.date(2030, 1, 1))
        Movie.objects.filter(pk=movie.pk).update(rating=0)
        html = self.movie_page(movie)
        self.assertIn('href="https://www.themoviedb.org/movie/21/"', html)
        self.assertIn('href="https://www.imdb.com/title/tt0000021/"', html)
        self.assertIn('View on TMDB', html)
        self.assertIn('View on IMDb', html)
        self.assertNotIn('IMDb: ', html)

    def test_no_imdb_badge_without_imdb_id(self):
        html = self.movie_page(make_movie(22, None, release_date=datetime.date(2001, 1, 1)))
        self.assertIn('site-rating-tmdb', html)
        self.assertNotIn('site-rating-imdb', html)

    def test_tv_show_page_has_both_badges(self):
        show = TVShow.objects.create(title='Show', original_title='Show', tmdb_id=30, imdb_id='tt0903747',
                                     imdb_rating=Decimal('9.5'), imdb_votes=2_400_000, rating=8.959,
                                     status='Ended')
        html = self.client.get(reverse('tv_show_page', args=[show.tmdb_id])).content.decode()
        self.assertIn('href="https://www.themoviedb.org/tv/30/"', html)
        self.assertIn('href="https://www.imdb.com/title/tt0903747/"', html)
        self.assertIn('<strong>9.0</strong>/10', html)
        self.assertIn('<strong>9.5</strong>/10', html)
        self.assertIn('2.4M votes', html)
        self.assertIn('TMDB: 9.0 • IMDb: 9.5', html)
        # user_progress_section.html turns every .rating-badge on this page into a review-modal
        # trigger (preventDefault), so the outbound links must never carry that class
        self.assertIn("querySelectorAll('.rating-badge')", html)
        self.assertNotRegex(html, r'<a class="[^"]*\brating-badge\b')

    def test_people_page_uses_local_imdb_logo(self):
        person = Person.objects.create(name='Someone', tmdb_id=40, imdb_id='nm0000151')
        html = self.client.get(reverse('person_detail', args=[person.id])).content.decode()
        self.assertIn('href="https://www.imdb.com/name/nm0000151/"', html)
        self.assertIn('images/imdb_logo', html)
        self.assertNotIn('IMDB_Logo_2016.svg', html)
