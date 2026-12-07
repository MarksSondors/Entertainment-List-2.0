"""The profile page (profile_page.html, static/js/el-profile.js) and its data
(custom_auth/services/profile_page.py)."""
import datetime

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from custom_auth.models import Review, Watchlist
from custom_auth.services.profile_page import build_profile
from movies.models import Movie
from tvshows.models import Episode, Season, TVShow, WatchedEpisode

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
PAST = datetime.date(2020, 1, 1)


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class ProfilePageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='pf', email='pf@example.test', password='***')
        self.other = User.objects.create_user(username='pf2', email='pf2@example.test', password='***')
        self.client.force_login(self.user)
        self.n = 0

    def movie(self, **kw):
        self.n += 1
        defaults = dict(title=f'Movie {self.n}', original_title=f'Movie {self.n}', tmdb_id=500000 + self.n,
                        description='d', rating=7.0, status='Released', runtime=100, release_date=PAST,
                        poster='https://image.tmdb.org/t/p/original/poster.jpg')
        defaults.update(kw)
        return Movie.objects.create(**defaults)

    def show(self, seasons=2, **kw):
        self.n += 1
        s = TVShow.objects.create(title=kw.pop('title', f'Show {self.n}'), original_title='x',
                                  tmdb_id=600000 + self.n, **kw)
        out = []
        for number in range(1, seasons + 1):
            season = Season.objects.create(show=s, season_number=number)
            ep = Episode.objects.create(season=season, title=f'E{number}', episode_number=1, air_date=PAST, runtime=30)
            out.append((season, ep))
        return s, out

    def rate(self, obj, score, user=None, **kw):
        return Review.objects.create(user=user or self.user, content_type=ContentType.objects.get_for_model(obj),
                                     object_id=obj.id, rating=score, **kw)

    def page(self, url=None):
        r = self.client.get(url or reverse('profile_page'))
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_one_window_with_no_page_css_and_no_prototype_switch(self):
        html = self.page()
        self.assertIn('class="el-page-profile"', html)
        self.assertIn('js/el-profile', html)
        content = html.split('<div id="main-container"')[1].split('<!-- Bottom Navigation -->')[0]
        self.assertNotRegex(content, r'<style[\s>]')
        self.assertEqual(content.count('class="window el-pf"'), 1)
        self.assertNotIn('?v=', content)

    def test_own_profile_has_actions_and_someone_elses_does_not(self):
        own = self.page()
        self.assertIn(reverse('settings_page'), own)
        self.assertIn('Top rated by me', own)
        theirs = self.page(reverse('profile_with_username', args=['pf2']))
        self.assertNotIn('class="el-pf-actions"', theirs)
        self.assertIn('Top rated by pf2', theirs)
        self.assertIn('aria-current="page"', theirs)

    def test_scores_name_whose_they_are(self):
        self.rate(self.movie(title='Heat'), 9)
        html = self.page(reverse('profile_with_username', args=['pf']))
        self.assertIn('title="pf\'s rating, out of 10"', html)
        self.assertIn('title="pf\'s average score, out of 10"', html)

    def test_a_show_scores_the_average_of_its_season_reviews(self):
        show, seasons = self.show(title='Two Seasons')
        for season, ep in seasons:
            WatchedEpisode.objects.create(user=self.user, episode=ep)
        self.rate(show, 10, season=seasons[0][0])
        self.rate(show, 7, season=seasons[1][0])
        top = {t['kind']: t for t in build_profile(self.user, self.user)['top']}
        self.assertEqual([(i['title'], i['score']) for i in top['tv']['items']], [('Two Seasons', '8.5')])
        self.assertEqual(top['tv']['titles'], 1)

    def test_top_rated_sorts_by_score_and_counts_titles(self):
        for title, score in (('Low', 5), ('High', 9), ('Mid', 7)):
            self.rate(self.movie(title=title), score)
        top = {t['kind']: t for t in build_profile(self.user, self.user)['top']}
        self.assertEqual([i['title'] for i in top['movies']['items']], ['High', 'Mid', 'Low'])
        self.assertEqual(top['movies']['titles'], 3)

    def test_facts_and_empty_states(self):
        html = self.page()
        self.assertNotIn('class="status-bar el-pf-facts"', html)
        self.assertIn('Nothing rated yet.', html)
        self.assertIn('The watchlist is empty.', html)
        self.assertIn('No activity yet.', html)
        self.rate(self.movie(title='A'), 8)
        self.rate(self.movie(title='B'), 6)
        d = build_profile(self.user, self.user)
        self.assertEqual((d['total'], d['avg']), (2, '7'))

    def test_watchlist_shelf_and_count(self):
        for _ in range(3):
            m = self.movie()
            Watchlist.objects.create(user=self.user, content_type=ContentType.objects.get_for_model(m), object_id=m.id)
        d = build_profile(self.user, self.user)
        self.assertEqual(d['watchlist_count'], 3)
        self.assertEqual(len(d['watchlist']), 3)

    def test_activity_endpoint_can_leave_the_watchlist_out(self):
        m = self.movie(title='Listed')
        Watchlist.objects.create(user=self.user, content_type=ContentType.objects.get_for_model(m), object_id=m.id)
        self.rate(self.movie(title='Rated'), 8, review_text='Fine.')
        url = reverse('user_recent_activity', args=['pf'])

        def titles(rows):
            return {t.split(' (')[0] for t in rows}   # the feed adds the original title in brackets
        every = titles(a['title'] for a in self.client.get(url).json()['results'])
        lean = titles(a['title'] for a in self.client.get(url + '?without=watchlist').json()['results'])
        self.assertEqual(every, {'Listed', 'Rated'})
        self.assertEqual(lean, {'Rated'})
        self.assertEqual(titles(a['title'] for a in build_profile(self.user, self.user)['activity']), {'Rated'})

    def test_people_list_everyone_with_their_ratings(self):
        self.rate(self.movie(), 8, user=self.other)
        people = {p['name']: p for p in build_profile(self.user, self.user)['people']}
        self.assertEqual(set(people), {'pf', 'pf2'})
        self.assertEqual(people['pf2']['ratings'], 1)
        self.assertTrue(people['pf']['me'])

    def test_unknown_user_is_404_and_anonymous_is_sent_to_sign_in(self):
        self.assertEqual(self.client.get(reverse('profile_with_username', args=['nobody'])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('profile_page')).status_code, 302)

    def test_queries_do_not_grow_with_the_library(self):
        # build_profile alone: the request adds middleware writes (last_active, slow-request log)
        def count():
            with CaptureQueriesContext(connection) as q:
                build_profile(self.user, self.user)
            return len(q)
        for _ in range(3):
            self.rate(self.movie(), 7)
        count()   # warms the content-type cache
        small = count()
        for _ in range(12):
            self.rate(self.movie(), 7)
        self.assertEqual(count(), small)
