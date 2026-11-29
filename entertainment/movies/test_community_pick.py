import datetime

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.utils import timezone

from movies.models import Movie, MovieOfWeekPick
from movies.views import get_current_community_pick_data

User = get_user_model()
LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class CommunityPickWindowTests(TestCase):
    """The Discover 'Community Movie of the Week' window."""

    def setUp(self):
        self.users = [User.objects.create_user(username=f'u{i}', email=f'u{i}@example.test', password='***') for i in range(4)]
        self.movie = Movie.objects.create(
            title='One Battle After Another', tmdb_id=991054, runtime=162, rating=7.4,
            release_date=datetime.date(2025, 9, 26), imdb_rating='7.6',
            poster='https://image.tmdb.org/t/p/original/abc.jpg',
        )
        today = timezone.localdate()
        self.pick = MovieOfWeekPick.objects.create(
            movie=self.movie, suggested_by=self.users[0], suggestion_reason='  Oscar session.  ',
            start_date=today - datetime.timedelta(days=4), end_date=today + datetime.timedelta(days=3), status='active',
        )
        self.pick.watched_by.set(self.users[1:2])

    def test_pick_data_has_the_facts_the_window_shows(self):
        data = get_current_community_pick_data()
        self.assertEqual(data['movie']['year'], 2025)
        self.assertEqual(data['movie']['runtime'], '2h 42m')
        self.assertEqual(str(data['movie']['imdb_rating']), '7.6')
        self.assertEqual(data['reason'], 'Oscar session.')
        self.assertEqual((data['watched_count'], data['total_users'], data['progress']), (1, 4, 25))
        self.assertEqual(data['days_left'], 3)
        self.assertIsNone(data['next_title'])

    def test_next_queued_pick_is_named(self):
        other = Movie.objects.create(title='Paprika', tmdb_id=991055, runtime=90, rating=7.7, release_date=datetime.date(2006, 1, 1))
        MovieOfWeekPick.objects.create(movie=other, suggested_by=self.users[1], suggestion_reason='x', status='queued')
        self.assertEqual(get_current_community_pick_data()['next_title'], 'Paprika')

    def test_window_renders_count_days_left_and_the_discussion_link(self):
        html = render_to_string('components/community_movie_week.html', {'community_pick': get_current_community_pick_data()})
        self.assertIn('1 of 4 watched', html)
        self.assertIn('3 days left', html)
        self.assertIn(f'/movies/community/movie/{self.pick.id}/discussion/', html)
        self.assertIn('/t/p/w342/abc.jpg', html)
        self.assertIn('next: none queued', html)
        self.assertNotIn('<style', html)

    def test_empty_window_is_one_line(self):
        html = render_to_string('components/community_movie_week.html', {'community_pick': None})
        self.assertIn('No movie this week.', html)
        self.assertIn('Suggest a movie', html)
        self.assertNotIn('status-bar', html)

    def test_discover_page_renders_with_an_active_pick(self):
        self.client.force_login(self.users[2])
        resp = self.client.get('/discover/', secure=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="communityPickSection"')
        self.assertContains(resp, '1 of 4 watched')
