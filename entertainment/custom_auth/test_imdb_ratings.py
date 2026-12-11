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


def episodes_file(rows, header='tconst\tparentTconst\tseasonNumber\tepisodeNumber\n'):
    """A gzipped TSV in IMDb's title.episode format: rows of (tconst, parent, season, episode)."""
    body = header + ''.join('\t'.join(str(v) for v in row) + '\n' for row in rows)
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
        files = {'https://datasets.imdbws.com/title.ratings.tsv.gz': ratings_file(self.rows),
                 'https://datasets.imdbws.com/title.episode.tsv.gz': episodes_file([])}
        responses = {url: mock.Mock(raw=body) for url, body in files.items()}
        get.side_effect = lambda url, **kwargs: responses[url]
        sync_imdb_ratings(min_rows=1, min_episode_rows=0)
        self.assertEqual({c.args[0] for c in get.call_args_list}, set(files))
        self.assertEqual(Movie.objects.get(pk=self.movie.pk).imdb_rating, Decimal('8.4'))
        for response in responses.values():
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


class EpisodeMatchTests(SimpleTestCase):
    """Our (TMDB-numbered) episodes against IMDb's numbering."""

    def imdb(self, counts):
        return {(s, e): f'tt{s:02d}{e:03d}' for s, n in counts.items() for e in range(1, n + 1)}

    def ours(self, counts):
        return [(s, e) for s, n in counts.items() for e in range(1, n + 1)]

    def test_same_numbering_matches_by_season_and_episode(self):
        from tvshows.services.imdb_episodes import match_show
        # one more episode listed on IMDb in season 2 (within the slack): still by number
        result = match_show(self.ours({1: 10, 2: 8}), self.imdb({1: 10, 2: 9}))
        self.assertEqual(len(result), 18)
        self.assertEqual(result[(2, 8)], 'tt02008')

    def test_split_seasons_match_by_position_when_totals_agree(self):
        from tvshows.services.imdb_episodes import match_show
        # TMDB: one season of 24; IMDb: two of 12 (common for anime)
        result = match_show(self.ours({1: 24}), self.imdb({1: 12, 2: 12}))
        self.assertEqual(result[(1, 12)], 'tt01012')
        self.assertEqual(result[(1, 13)], 'tt02001')
        self.assertEqual(result[(1, 24)], 'tt02012')

    def test_numbering_that_cannot_be_lined_up_matches_only_agreeing_seasons(self):
        from tvshows.services.imdb_episodes import match_show
        # season 1 agrees; season 2 is 20 here and 30 on IMDb, and the totals differ too
        result = match_show(self.ours({1: 10, 2: 20}), self.imdb({1: 10, 2: 30}))
        self.assertEqual(set(result), {(1, e) for e in range(1, 11)})

    def test_specials_and_empty_input(self):
        from tvshows.services.imdb_episodes import match_show
        self.assertEqual(match_show([(0, 1)], {(1, 1): 'tt1'}), {})
        self.assertEqual(match_show([(1, 1)], {}), {})

    def test_index_keeps_numbered_episodes_of_wanted_shows_only(self):
        from tvshows.services.imdb_episodes import parse_episode_index
        rows = [('tt1', 'tt0000010', 1, 1), ('tt2', 'tt0000010', '\\N', '\\N'), ('tt3', 'tt0000010', 0, 1),
                ('tt4', 'tt0000099', 1, 1)]
        index, total = parse_episode_index(episodes_file(rows), {'tt0000010'})
        self.assertEqual((index, total), ({'tt0000010': {(1, 1): 'tt1'}}, 4))
        with self.assertRaises(ValueError):
            parse_episode_index(episodes_file(rows, header='a\tb\tc\td\n'), {'tt0000010'})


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


@override_settings(CACHES=LOCMEM_CACHE)
class SyncEpisodeRatingsTests(TestCase):
    def setUp(self):
        self.show, self.eps = make_show(50, 'tt0000050', {1: 2, 2: 1})
        self.index = [('tt5001', 'tt0000050', 1, 1), ('tt5002', 'tt0000050', 1, 2), ('tt5003', 'tt0000050', 2, 1)]
        self.ratings = [('tt0000050', '8.0', 900), ('tt5001', '7.6', 120), ('tt5002', '9.1', 98765)]

    def sync(self, index=None, ratings=None, min_episode_rows=1):
        return sync_imdb_ratings(ratings_file(self.ratings if ratings is None else ratings), min_rows=1,
                                 episodes_fileobj=episodes_file(self.index if index is None else index),
                                 min_episode_rows=min_episode_rows)

    def episode(self, key):
        return type(self.eps[key]).objects.get(pk=self.eps[key].pk)

    def test_stores_episode_id_rating_and_votes(self):
        result = self.sync()
        first, second, third = self.episode((1, 1)), self.episode((1, 2)), self.episode((2, 1))
        self.assertEqual((first.imdb_id, first.imdb_rating, first.imdb_votes), ('tt5001', Decimal('7.6'), 120))
        self.assertEqual((second.imdb_rating, second.imdb_votes), (Decimal('9.1'), 98765))
        # matched but not rated on IMDb yet: the id is stored, no rating
        self.assertEqual((third.imdb_id, third.imdb_rating), ('tt5003', None))
        self.assertEqual(TVShow.objects.get(pk=self.show.pk).imdb_rating, Decimal('8.0'))
        self.assertEqual((result['episodes_matched'], result['updated_episode']), (3, 3))

    def test_unchanged_episodes_are_not_rewritten(self):
        self.sync()
        self.assertNotIn('updated_episode', self.sync())

    def test_rematched_episode_drops_the_old_episodes_rating(self):
        self.sync()
        # IMDb renumbered: our S1E1 is now IMDb's tt5009, which has no rating yet
        self.index[0] = ('tt5009', 'tt0000050', 1, 1)
        self.sync()
        first = self.episode((1, 1))
        self.assertEqual((first.imdb_id, first.imdb_rating, first.imdb_votes), ('tt5009', None, None))

    def test_episode_missing_from_ratings_keeps_its_rating(self):
        self.sync()
        self.sync(ratings=[r for r in self.ratings if r[0] != 'tt5001'])
        self.assertEqual(self.episode((1, 1)).imdb_rating, Decimal('7.6'))

    def test_bad_episode_file_skips_episodes_but_not_titles(self):
        for label, fileobj in {'not gzip': io.BytesIO(b'<html>blocked</html>'),
                               'wrong header': episodes_file(self.index, header='x\ty\tz\tw\n')}.items():
            result = sync_imdb_ratings(ratings_file(self.ratings), min_rows=1, episodes_fileobj=fileobj,
                                       min_episode_rows=1)
            self.assertIn('episodes_error', result, label)
        self.assertEqual(TVShow.objects.get(pk=self.show.pk).imdb_rating, Decimal('8.0'))
        self.assertIsNone(self.episode((1, 1)).imdb_rating)

    def test_short_episode_file_skips_episodes(self):
        result = self.sync(min_episode_rows=1000)
        self.assertIn('episodes_error', result)
        self.assertIsNone(self.episode((1, 1)).imdb_id)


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
