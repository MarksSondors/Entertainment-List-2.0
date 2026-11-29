"""Tests for the Discover page's Quickest Watch / Random Movie quick picks."""

import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.urls import reverse

from custom_auth.models import Review, Watchlist
from movies.models import Movie
from movies.services import quick_picks

User = get_user_model()

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
PREDICTIONS = 'movies.services.predicted_ratings.get_for_user'
ONE_PREDICTION = 'movies.services.predicted_ratings.get_for_movie'


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class QuickPickTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='picker', email='picker@example.com', password='pw')
        self.other = User.objects.create_user(username='other', email='other@example.com', password='pw')
        self.client.force_login(self.user)
        self.ct = ContentType.objects.get_for_model(Movie)
        self._tmdb = 800000

    def movie(self, title, runtime=100, status='Released', poster=None, imdb=None):
        self._tmdb += 1
        return Movie.objects.create(
            title=title, original_title=title, tmdb_id=self._tmdb, description=f'{title} plot',
            rating=7.25, status=status, runtime=runtime, release_date=datetime.date(2001, 5, 4),
            poster=poster, imdb_rating=imdb,
        )

    def watchlist(self, movie, user=None):
        Watchlist.objects.create(user=user or self.user, content_type=self.ct, object_id=movie.id)

    def review(self, movie, user=None):
        Review.objects.create(user=user or self.user, content_type=self.ct, object_id=movie.id, rating=7)

    # Quickest Watch -------------------------------------------------------

    def test_quickest_fits_the_time_and_skips_seen_unreleased_and_unlisted(self):
        long_one = self.movie('Long', runtime=180)
        short_one = self.movie('Short', runtime=85)
        seen = self.movie('Seen Short', runtime=70)
        unreleased = self.movie('Upcoming', runtime=60, status='In Production')
        broken = self.movie('No Runtime', runtime=0)
        self.movie('Not On List', runtime=50)
        for m in (long_one, short_one, seen, unreleased, broken):
            self.watchlist(m)
        self.review(seen)

        pick = quick_picks.pick_quickest_movie(self.user)          # 90 min by default
        self.assertEqual((pick.movie, pick.source, pick.pool_size), (short_one, 'watchlist', 1))
        self.assertIn('fit in 90 min', pick.reason)

        any_length = quick_picks.pick_quickest_movie(self.user, minutes=0)
        self.assertEqual(any_length.pool_size, 2)

    def test_quickest_ranks_by_for_you_then_shorter(self):
        meh = self.movie('Meh', runtime=70)
        great = self.movie('Great', runtime=88)
        tie_long = self.movie('Tie long', runtime=89)
        tie_short = self.movie('Tie short', runtime=80)
        for m in (meh, great, tie_long, tie_short):
            self.watchlist(m)
        scores = {meh.tmdb_id: 5.0, great.tmdb_id: 9.6, tie_long.tmdb_id: 8.0, tie_short.tmdb_id: 8.0}

        with mock.patch(PREDICTIONS, return_value=scores):
            order = []
            for _ in range(4):
                pick = quick_picks.pick_quickest_movie(self.user, exclude_ids=[m.id for m in order])
                order.append(pick.movie)
            self.assertEqual(order, [great, tie_short, tie_long, meh])
            self.assertEqual(pick.ranked_by, 'for_you')
            self.assertEqual(pick.position, 4)
            wrapped = quick_picks.pick_quickest_movie(self.user, exclude_ids=[m.id for m in order])
        self.assertEqual((wrapped.movie, wrapped.wrapped), (great, True))

    def test_quickest_without_predictions_ranks_by_imdb(self):
        low = self.movie('Low', runtime=70, imdb=6.1)
        high = self.movie('High', runtime=85, imdb=8.4)
        none = self.movie('Unrated', runtime=60)
        for m in (low, high, none):
            self.watchlist(m)

        pick = quick_picks.pick_quickest_movie(self.user)

        self.assertEqual((pick.movie, pick.ranked_by), (high, 'imdb'))
        self.assertTrue(pick.reason.startswith('Highest rated'))

    def test_quickest_falls_back_to_catalog_when_watchlist_has_nothing_that_fits(self):
        self.watchlist(self.movie('Epic', runtime=200))
        self.movie('Long', runtime=150)
        short = self.movie('Short', runtime=80)
        self.review(self.movie('Seen', runtime=60))

        pick = quick_picks.pick_quickest_movie(self.user)

        self.assertEqual((pick.movie, pick.source), (short, 'catalog'))
        self.assertTrue(pick.reason.startswith('Nothing on your watchlist fits'))

    # Random Movie ---------------------------------------------------------

    def test_random_anything_prefers_movies_nobody_reviewed(self):
        fresh = self.movie('Fresh')
        reviewed = self.movie('Reviewed by other')
        self.review(reviewed, user=self.other)
        self.movie('Upcoming', status='Post Production')

        for _ in range(5):
            pick = quick_picks.pick_random_movie(self.user, source='any')
            self.assertEqual((pick.movie, pick.source), (fresh, 'unwatched'))

    def test_random_anything_never_serves_unreleased_or_own_reviewed(self):
        mine = self.movie('Mine')
        self.review(mine)
        self.movie('Upcoming', status='In Production')
        once = self.movie('Once')
        twice = self.movie('Twice')
        self.review(once, user=self.other)
        self.review(twice, user=self.other)
        extra = User.objects.create_user(username='extra', email='extra@example.com', password='pw')
        self.review(twice, user=extra)

        pick = quick_picks.pick_random_movie(self.user, source='any')

        self.assertEqual((pick.movie, pick.source), (once, 'least_watched'))

    def test_random_from_watchlist_only(self):
        listed = self.movie('Listed')
        self.watchlist(listed)
        self.movie('Elsewhere')
        seen = self.movie('Seen listed')
        self.watchlist(seen)
        self.review(seen)

        for _ in range(5):
            pick = quick_picks.pick_random_movie(self.user, source='watchlist')
            self.assertEqual((pick.movie, pick.source, pick.pool_size), (listed, 'watchlist', 1))

    def test_random_for_you_uses_predictions_then_imdb(self):
        liked = self.movie('Liked', imdb=6.0)
        self.movie('Not liked', imdb=9.0)
        with mock.patch(PREDICTIONS, return_value={liked.tmdb_id: 8.1, liked.tmdb_id + 1: 5.0}):
            for _ in range(5):
                pick = quick_picks.pick_random_movie(self.user, source='foryou')
                self.assertEqual((pick.movie.title, pick.source), ('Liked', 'foryou'))

        pick = quick_picks.pick_random_movie(self.user, source='foryou')   # no predictions
        self.assertEqual((pick.movie.title, pick.source), ('Not liked', 'imdb'))

    def test_random_excludes_shown_until_exhausted(self):
        a, b = self.movie('A'), self.movie('B')
        self.assertEqual(quick_picks.pick_random_movie(self.user, exclude_ids=[a.id], source='any').movie, b)
        wrapped = quick_picks.pick_random_movie(self.user, exclude_ids=[a.id, b.id], source='any')
        self.assertTrue(wrapped.wrapped)
        self.assertIn(wrapped.movie, (a, b))

    def test_parsers_ignore_junk(self):
        self.assertEqual(quick_picks.parse_exclude_ids('1, x,2,,-3,4'), [1, 2, 4])
        self.assertEqual(len(quick_picks.parse_exclude_ids(','.join(['7'] * 500))), quick_picks.MAX_EXCLUDED_IDS)
        self.assertEqual([quick_picks.parse_time(v) for v in ('120', '0', '45', 'x', None)], [120, 0, 90, 90, 90])
        self.assertEqual([quick_picks.parse_source(v) for v in ('any', 'watchlist', 'nope', None)],
                         ['any', 'watchlist', 'foryou', 'foryou'])

    # Endpoints ------------------------------------------------------------

    def test_quick_pick_endpoint_payload(self):
        m = self.movie('Tiny', runtime=75, poster='https://image.tmdb.org/t/p/original/abc.jpg', imdb=7.9)
        self.watchlist(m)

        with mock.patch(ONE_PREDICTION, return_value=8.8):
            response = self.client.get(reverse('movie_quick_pick'), {'mode': 'quickest', 'time': '120'})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual((data['source'], data['option'], data['position'], data['pool_size']), ('watchlist', 120, 1, 1))
        movie = data['movie']
        self.assertEqual(movie['id'], m.id)
        self.assertEqual(movie['runtime_display'], '1h 15m')
        self.assertEqual(movie['poster'], 'https://image.tmdb.org/t/p/w342/abc.jpg')
        self.assertEqual(movie['url'], f'/movies/{m.tmdb_id}/')
        self.assertEqual((movie['imdb_rating'], movie['rating'], movie['for_you']), (7.9, 7.2, 8.8))
        self.assertTrue(movie['on_watchlist'])
        self.assertEqual(movie['year'], 2001)

    def test_quick_pick_endpoint_validation_and_empty(self):
        self.assertEqual(self.client.get(reverse('movie_quick_pick'), {'mode': 'nope'}).status_code, 400)
        data = self.client.get(reverse('movie_quick_pick'), {'mode': 'random', 'from': 'watchlist'}).json()
        self.assertIsNone(data['movie'])
        self.assertEqual(data['reason'], 'Your watchlist has no unwatched movies.')
        self.movie('Epic', runtime=200)
        data = self.client.get(reverse('movie_quick_pick'), {'mode': 'quickest', 'time': '90'}).json()
        self.assertIsNone(data['movie'])
        self.assertIn('Try a longer time', data['reason'])

    def test_quick_pick_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse('movie_quick_pick'), {'mode': 'random'})
        self.assertEqual(response.status_code, 302)

    def test_redirect_fallbacks_widen_when_the_default_is_empty(self):
        long_one = self.movie('Long', runtime=140)
        self.watchlist(long_one)
        response = self.client.get(reverse('shortest_watchlist_movie'))
        self.assertRedirects(response, reverse('movie_page', args=[long_one.tmdb_id]), fetch_redirect_response=False)

        response = self.client.get(reverse('random_unwatched_movie'))    # no For-you pool: Anything
        self.assertRedirects(response, reverse('movie_page', args=[long_one.tmdb_id]), fetch_redirect_response=False)

    def test_redirect_fallbacks_with_empty_library(self):
        self.assertRedirects(self.client.get(reverse('shortest_watchlist_movie')),
                             reverse('watchlist_page'), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('random_unwatched_movie')),
                             reverse('discover_page'), fetch_redirect_response=False)
