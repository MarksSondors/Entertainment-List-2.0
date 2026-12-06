"""The watchlist page (watchlist_page.html, static/js/el-watchlist.js) and its data
(custom_auth/services/watchlist_page.py)."""
import datetime
import json
import re

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from books.models import Book
from custom_auth.models import Genre, Review, Watchlist
from custom_auth.services.watchlist_page import build_watchlist
from games.models import Game
from movies.models import Movie
from tvshows.models import Episode, Season, TVShow, WatchedEpisode

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
PAST = datetime.date(2020, 1, 1)


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class WatchlistPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='wl', email='wl@example.test', password='***')
        self.other = User.objects.create_user(username='wl2', email='wl2@example.test', password='***')
        self.client.force_login(self.user)
        self.n = 0

    def add(self, obj, user=None):
        return Watchlist.objects.create(user=user or self.user, content_type=ContentType.objects.get_for_model(obj),
                                        object_id=obj.id)

    def movie(self, **kw):
        self.n += 1
        defaults = dict(title=f'Movie {self.n}', original_title=f'Movie {self.n}', tmdb_id=500000 + self.n,
                        description='d', rating=7.0, status='Released', runtime=100, release_date=PAST,
                        poster='https://image.tmdb.org/t/p/original/poster.jpg')
        defaults.update(kw)
        return Movie.objects.create(**defaults)

    def show(self, aired=3, **kw):
        self.n += 1
        s = TVShow.objects.create(title=kw.pop('title', f'Show {self.n}'), original_title='x',
                                  tmdb_id=600000 + self.n, **kw)
        season = Season.objects.create(show=s, season_number=1)
        eps = [Episode.objects.create(season=season, title=f'E{i}', episode_number=i, air_date=PAST, runtime=30)
               for i in range(1, aired + 1)]
        return s, eps

    def data(self):
        html = self.client.get(reverse('watchlist_page')).content.decode()
        m = re.search(r'<script id="wlData" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m, 'the page carries its data as a json_script')
        return html, json.loads(m.group(1))

    def test_page_is_one_window_with_its_data_and_no_page_css(self):
        self.add(self.movie(title='Heat'))
        html, data = self.data()
        self.assertIn('class="el-page-watchlist"', html)
        self.assertIn('js/el-watchlist', html)
        content = html.split('<div id="main-container"')[1].split('<!-- Bottom Navigation -->')[0]
        self.assertNotRegex(content, r'<style[\s>]')
        self.assertEqual([m['title'] for m in data['movies']], ['Heat'])
        self.assertTrue(set(data) >= {'tv', 'movies', 'books', 'games', 'genres', 'countries', 'today'})

    def test_tv_is_split_by_progress_with_the_next_episode(self):
        new, _ = self.show(title='New')
        half, half_eps = self.show(title='Half')
        done, done_eps = self.show(title='Done')
        for s in (new, half, done):
            self.add(s)
        WatchedEpisode.objects.create(user=self.user, episode=half_eps[0])
        for ep in done_eps:
            WatchedEpisode.objects.create(user=self.user, episode=ep)
        WatchedEpisode.objects.create(user=self.other, episode=half_eps[1])   # someone else's progress
        tv = {x['title']: x for x in build_watchlist(self.user)['tv']}
        self.assertEqual({t: x['group'] for t, x in tv.items()}, {'New': 'new', 'Half': 'watching', 'Done': 'finished'})
        self.assertEqual((tv['Half']['seen'], tv['Half']['episodes'], tv['Half']['left']), (1, 3, 2))
        self.assertEqual((tv['Half']['next']['season'], tv['Half']['next']['episode']), (1, 2))
        self.assertEqual(tv['Half']['minutes'], 60)      # what is left
        self.assertEqual(tv['New']['minutes'], 90)       # the whole show

    def test_rows_name_their_numbers_and_use_small_posters(self):
        g = Genre.objects.create(name='Crime', tmdb_id=80)
        m = self.movie(title='Heat', imdb_rating=8.3, runtime=170)
        m.genres.add(g)
        self.add(m)
        book = Book.objects.create(title='Dune', hardcover_id=101, rating=4.27, pages=600,
                                   image_url='https://assets.hardcover.app/x.jpg')
        self.add(book)
        game = Game.objects.create(title='Hades', rawg_id=1, rating=4.4, metacritic=93)
        self.add(game)
        d = build_watchlist(self.user)
        movie = d['movies'][0]
        self.assertEqual((movie['imdb'], movie['tmdb'], movie['minutes']), (8.3, 7.0, 170))
        self.assertEqual(movie['url'], reverse('movie_page', args=[m.tmdb_id]))
        self.assertIn('/t/p/w154/', movie['pic'])
        self.assertEqual(d['genres']['movies'], {g.id: 'Crime'})
        self.assertEqual((d['books'][0]['hardcover'], d['books'][0]['pages']), (4.3, 600))
        self.assertEqual((d['games'][0]['metacritic'], d['games'][0]['rawg']), (93, 4.4))
        self.assertEqual(d['games'][0]['url'], reverse('game_detail', args=[game.id]))

    def test_users_score_movies_top_level_shows_from_their_seasons(self):
        third = get_user_model().objects.create_user(username='wl3', email='wl3@example.test', password='***')
        m = self.movie(title='Rated')
        self.add(m)
        mct = ContentType.objects.get_for_model(Movie)
        # other people's: a review of your own takes the title off your watchlist
        Review.objects.create(user=self.other, content_type=mct, object_id=m.id, rating=8)
        Review.objects.create(user=third, content_type=mct, object_id=m.id, rating=6)
        s, eps = self.show(title='Show')
        self.add(s)
        season = Season.objects.get(show=s)
        for u in (self.other, third):                # a season is rated once it has been watched
            for ep in eps:
                WatchedEpisode.objects.create(user=u, episode=ep)
        tct = ContentType.objects.get_for_model(TVShow)
        Review.objects.create(user=self.other, content_type=tct, object_id=s.id, rating=9, season=season)
        Review.objects.create(user=third, content_type=tct, object_id=s.id, rating=6, season=season)
        d = build_watchlist(self.user)
        self.assertEqual(d['movies'][0]['community'], [7.0, 2])
        self.assertEqual(d['tv'][0]['community'], [7.5, 2])

    def test_only_the_users_own_items(self):
        self.add(self.movie(title='Mine'))
        self.add(self.movie(title='Theirs'), user=self.other)
        self.assertEqual([m['title'] for m in build_watchlist(self.user)['movies']], ['Mine'])

    def test_queries_do_not_grow_with_the_list(self):
        def count():
            with CaptureQueriesContext(connection) as q:
                build_watchlist(self.user)
            return len(q)
        s, eps = self.show()
        self.add(s)
        WatchedEpisode.objects.create(user=self.user, episode=eps[0])
        self.add(self.movie())
        small = count()
        for _ in range(6):
            self.add(self.movie())
            s, eps = self.show()
            self.add(s)
            WatchedEpisode.objects.create(user=self.user, episode=eps[0])
        self.assertEqual(count(), small)

    def test_newest_added_first(self):
        a = self.add(self.movie(title='Old'))
        Watchlist.objects.filter(id=a.id).update(date_added=timezone.now() - datetime.timedelta(days=3))
        self.add(self.movie(title='New'))
        self.assertEqual([m['title'] for m in build_watchlist(self.user)['movies']], ['New', 'Old'])

    def test_remove_endpoint_still_takes_the_row_id(self):
        row = self.add(self.movie())
        r = self.client.post('/api/watchlist/remove/', json.dumps({'item_id': row.id}), content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Watchlist.objects.filter(id=row.id).exists())
