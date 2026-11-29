import datetime

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.urls import reverse

from custom_auth.models import Genre, Review
from movies.models import Movie
from tvshows.models import Season, TVShow

User = get_user_model()
LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class DiscoverGenresTests(TestCase):
    """Discover's "Browse by Genre": counts per genre and the viewer's own six."""

    def setUp(self):
        self.drama, self.horror, self.talk = (Genre.objects.create(name=n) for n in ('Drama', 'Horror', 'Talk'))
        self.movies = []
        for i in range(3):
            m = Movie.objects.create(title=f'M{i}', tmdb_id=880000 + i, runtime=100, rating=7.0,
                                     release_date=datetime.date(2020, 1, 1))
            m.genres.add(self.drama)
            self.movies.append(m)
        self.movies[0].genres.add(self.horror)
        self.show = TVShow.objects.create(title='S', original_title='S', tmdb_id=880100)
        self.show.genres.add(self.horror)
        self.seasons = [Season.objects.create(show=self.show, season_number=n) for n in (1, 2)]
        self.user = User.objects.create_user(username='g', email='g@example.test', password='***')
        self.client.force_login(self.user)

    def _review(self, obj, user=None, season=None):
        if isinstance(obj, TVShow) and season is None:
            season = self.seasons[0]
        # bulk_create skips Review.save()'s watched-every-episode check; only the rows matter here
        Review.objects.bulk_create([Review(user=user or self.user, content_type=ContentType.objects.get_for_model(obj),
                                           object_id=obj.pk, season=season, rating=8.0)])

    def _get(self):
        return self.client.get(reverse('discover_genres')).json()

    def test_counts_titles_and_what_the_viewer_has_not_seen(self):
        self._review(self.movies[0])
        self._review(self.show, season=self.seasons[0])
        self._review(self.show, season=self.seasons[1])     # two season reviews: one show
        self._review(self.movies[1], user=User.objects.create_user(username='o', email='o@example.test', password='***'))
        data = self._get()
        by_name = {g['name']: g for g in data['genres']}
        self.assertEqual((by_name['Drama']['titles'], by_name['Drama']['unseen']), (3, 2))
        self.assertEqual((by_name['Horror']['titles'], by_name['Horror']['unseen']), (2, 0))
        self.assertEqual((by_name['Talk']['titles'], by_name['Talk']['unseen']), (0, 0))
        self.assertEqual([g['name'] for g in data['genres']], ['Drama', 'Horror', 'Talk'], 'biggest first')

    def test_yours_is_the_genres_the_viewer_reviews_most(self):
        self._review(self.movies[0])
        self._review(self.show)
        self.assertEqual(self._get()['yours'], [self.horror.id, self.drama.id])

    def test_no_reviews_means_no_personal_genres(self):
        data = self._get()
        self.assertEqual(data['yours'], [])
        self.assertEqual(len(data['genres']), 3)

    def test_the_list_is_the_same_on_every_load(self):
        self.assertEqual(self._get(), self._get())
