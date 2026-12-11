"""Tests for the statistics page: what each tab counts, periods, and the rendered page."""
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from books.models import Book
from custom_auth.models import (
    Country, CustomUser, Genre, Keyword, MediaPerson, Person, Review, Watchlist, WatchlistEvent,
)
from custom_auth.services import statistics as stats
from movies.models import Movie
from tvshows.models import Episode, Season, TVShow, WatchedEpisode


LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


def utc(year, month=6, day=10, hour=12):
    return datetime(year, month, day, hour, tzinfo=dt_timezone.utc)


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class StatisticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = CustomUser.objects.create_user(username='stats', email='stats@example.com')
        self.movie = self.make_movie(1)

    def make_movie(self, n, **fields):
        fields.setdefault('runtime', 120)
        fields.setdefault('rating', 7)
        return Movie.objects.create(title=f'Film {n}', original_title=f'Film {n}', tmdb_id=9000 + n, **fields)

    def review(self, obj, rating=8, when=None, **extra):
        review = Review.objects.create(
            user=self.user, content_type=ContentType.objects.get_for_model(obj),
            object_id=obj.pk, rating=rating, **extra,
        )
        Review.objects.filter(pk=review.pk).update(date_added=when or utc(2025))
        return review

    def credit(self, obj, person, role):
        MediaPerson.objects.create(
            content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk, person=person, role=role,
        )

    def tab(self, key):
        return next(t for t in stats.get_all_stats(self.user)['tabs'] if t['key'] == key)

    def watch(self, show, when, count=1, runtime=60):
        season, _ = Season.objects.get_or_create(show=show, season_number=1)
        start = Episode.objects.filter(season=season).count()
        for n in range(start + 1, start + count + 1):
            episode = Episode.objects.create(season=season, title=f'E{n}', episode_number=n, runtime=runtime)
            watched = WatchedEpisode.objects.create(user=self.user, episode=episode)
            WatchedEpisode.objects.filter(pk=watched.pk).update(watched_date=when)

    # ── tabs and counting ──

    def test_tabs_only_for_media_with_data_and_no_music(self):
        self.review(self.movie)
        self.assertEqual([t['key'] for t in stats.get_all_stats(self.user)['tabs']], ['movies'])
        self.assertNotIn('music', [spec[0] for spec in stats.MEDIA])

    def test_book_authors_are_listed(self):
        author = Person.objects.create(name='Author')
        for n in range(stats.FEW):
            book = Book.objects.create(title=f'Book {n}', original_title=f'Book {n}', hardcover_id=91000 + n)
            book.authors.add(author)
            self.review(book, 9)
        people = self.tab('books')['slices']['all']['people']
        self.assertEqual(people[0]['heading'], 'Authors')
        self.assertEqual(people[0]['by_count'][0]['count'], stats.FEW)
        self.assertEqual(people[0]['by_count'][0]['url'], reverse('person_detail', args=[author.pk]))

    def test_few_titles_are_a_list_not_charts(self):
        self.review(self.movie, 7)
        period = self.tab('movies')['slices']['all']
        self.assertEqual([t['name'] for t in period['few']], ['Film 1'])
        self.assertNotIn('distribution', period)
        self.assertNotIn('genres', period)

    def test_people_use_ids_and_distinct_titles(self):
        first = Person.objects.create(name='Same Name')
        second = Person.objects.create(name='Same Name')
        self.credit(self.movie, first, 'Actor')
        self.credit(self.movie, first, 'Actor')
        self.credit(self.movie, second, 'Actor')
        self.review(self.movie)
        for n in range(2, stats.FEW + 1):
            self.review(self.make_movie(n))
        [actors] = self.tab('movies')['slices']['all']['people']   # no directors credited, so no list
        self.assertEqual(actors['heading'], 'Actors')
        self.assertEqual(sorted(r['url'] for r in actors['by_count']),
                         sorted(reverse('person_detail', args=[p.pk]) for p in (first, second)))
        self.assertEqual([r['count'] for r in actors['by_count']], [1, 1])

    def test_highest_rated_people_need_three_titles(self):
        two, three = Person.objects.create(name='Two'), Person.objects.create(name='Three')
        movies = [self.movie] + [self.make_movie(n) for n in range(2, 6)]
        for movie in movies[:2]:
            self.credit(movie, two, 'Director')
            self.review(movie, 10)
        for movie in movies[2:]:
            self.credit(movie, three, 'Director')
            self.review(movie, 7)
        directors = self.tab('movies')['slices']['all']['people'][0]
        self.assertEqual([r['name'] for r in directors['by_count']], ['Three', 'Two'])
        self.assertEqual([r['name'] for r in directors['by_rating']], ['Three'])

    def test_genres_merge_count_and_average_and_link_to_explorer(self):
        drama, music = Genre.objects.create(name='Drama'), Genre.objects.create(name='Music')
        movies = [self.movie] + [self.make_movie(n) for n in range(2, 6)]
        for i, movie in enumerate(movies):
            movie.genres.add(drama)
            self.review(movie, 6 + i)
        movies[0].genres.add(music)
        genres = self.tab('movies')['slices']['all']['genres']['head']
        self.assertEqual([(g['name'], g['count'], g['avg']) for g in genres], [('Drama', 5, 8.0), ('Music', 1, 6.0)])
        self.assertEqual(genres[0]['url'], f'/explorer/#/movies/genres/{drama.pk}?f.reviewed_by_me=1')
        self.assertEqual(genres[0]['pct'], 100)

    def test_you_vs_imdb(self):
        ratings = [(10, 7.0), (5, 8.0), (7, 7.2), (8, 8.0), (6, None)]
        for n, (mine, imdb) in enumerate(ratings, start=2):
            self.review(self.make_movie(n, imdb_rating=imdb), mine)
        imdb = self.tab('movies')['slices']['all']['imdb']
        self.assertEqual(imdb['compared'], 4)
        self.assertEqual(imdb['close'], 2)
        self.assertEqual([(r['name'], r['gap']) for r in imdb['higher']], [('Film 2', '+3.0')])
        self.assertEqual([(r['name'], r['gap']) for r in imdb['lower']], [('Film 3', '\u22123.0')])

    def test_keywords_need_enough_titles(self):
        shared = Keyword.objects.create(name='shared')
        for n in range(2, 2 + stats.KEYWORD_MIN):
            movie = self.make_movie(n)
            movie.keywords.add(shared)
            for k in range(10):
                movie.keywords.add(Keyword.objects.get_or_create(name=f'kw{k}')[0])
            self.review(movie, 8)
        keywords = self.tab('movies')['slices']['all']['keywords']
        self.assertEqual(len(keywords['high']), 8)
        self.assertTrue(all(k['count'] == stats.KEYWORD_MIN for k in keywords['high']))

    # ── TV ──

    def test_tv_show_ratings_are_averaged_per_show(self):
        show = TVShow.objects.create(title='Show', original_title='Show', tmdb_id=98001)
        first, second = (Season.objects.create(show=show, season_number=n) for n in (1, 2))
        for season in (first, second):   # a season can be rated once its episodes are watched
            episode = Episode.objects.create(season=season, title='E1', episode_number=1, runtime=60)
            WatchedEpisode.objects.create(user=self.user, episode=episode)
        self.review(show, 10, season=first)
        self.review(show, 6, season=second)
        period = self.tab('tvshows')['slices']['all']
        self.assertEqual((period['titles'], period['avg']), (1, 8.0))

    def test_unrated_tv_watches_count_by_watch_date(self):
        show = TVShow.objects.create(title='Show', original_title='Show', tmdb_id=98001)
        self.watch(show, utc(2024), runtime=120)
        self.watch(show, utc(2025), runtime=60)
        tab = self.tab('tvshows')
        self.assertEqual(tab['years'], [2025, 2024])
        self.assertEqual(tab['slices']['all']['titles'], 0)
        self.assertEqual(tab['slices']['all']['hours'], 3)
        self.assertEqual(tab['slices']['2024']['hours'], 2)
        self.assertEqual(tab['slices']['2025']['hours'], 1)
        self.assertEqual(tab['slices']['2025']['vs']['hours'], '\u22121')

    def test_bulk_logged_days_stay_out_of_the_chart_and_streak(self):
        show = TVShow.objects.create(title='Show', original_title='Show', tmdb_id=98001)
        self.watch(show, utc(2025, 1, 5), count=stats.BULK_DAY + 1, runtime=60)
        for day in (10, 11, 12):
            self.watch(show, utc(2025, 2, day), runtime=60)
        period = self.tab('tvshows')['slices']['2025']
        self.assertEqual(period['tv']['episodes'], stats.BULK_DAY + 4)
        self.assertEqual(period['tv']['bulk_episodes'], stats.BULK_DAY + 1)
        self.assertEqual(period['hours'], stats.BULK_DAY + 4)
        months = {c['name']: c['value'] for c in period['monthly']}
        self.assertEqual((months['Jan 2025'], months['Feb 2025']), (0, 3))
        self.assertEqual(period['tv']['streak']['days'], 3)
        self.assertEqual(period['tv']['shows']['head'][0]['count'], stats.BULK_DAY + 4)

    # ── periods ──

    def test_year_slice_highlights_and_previous_year(self):
        korea = Country.objects.create(name='South Korea', iso_3166_1='KR')
        self.review(self.movie, 6, utc(2024))
        movies = [self.make_movie(n) for n in range(2, 8)]
        for i, movie in enumerate(movies):
            self.review(movie, 4 + i, utc(2025, 3, 1 + i))
        movies[-1].countries.add(korea)
        tab = self.tab('movies')
        period = tab['slices']['2025']
        self.assertEqual(period['titles'], 6)
        self.assertEqual(period['vs'], {'year': 2024, 'titles': '+5', 'hours': '+10', 'avg': '+0.5'})
        self.assertEqual(period['highlights']['best'][0]['name'], 'Film 7')
        self.assertEqual(period['highlights']['low'][0]['name'], 'Film 2')
        self.assertEqual(period['highlights']['new_countries'], ['South Korea'])
        self.assertEqual([c['label'] for c in period['monthly'][:3]], ['J', 'F', 'M'])

    def test_reviews_use_the_current_timezone_at_year_boundaries(self):
        self.review(self.movie, when=datetime(2024, 12, 31, 23, 30, tzinfo=dt_timezone.utc))
        with timezone.override('Europe/Riga'):
            rows = stats._fetch_reviews(self.user, ContentType.objects.get_for_model(Movie), Movie)
        self.assertEqual(rows[self.movie.pk][0][1].year, 2025)

    # ── watchlist ──

    def test_watchlist_wait_and_ages(self):
        ct = ContentType.objects.get_for_model(Movie)
        event = WatchlistEvent.objects.create(user=self.user, content_type=ct, object_id=self.movie.pk, action='add')
        WatchlistEvent.objects.filter(pk=event.pk).update(date=utc(2025, 6, 1))
        self.review(self.movie, when=utc(2025, 6, 5))
        waiting = self.make_movie(2)
        entry = Watchlist.objects.create(user=self.user, content_type=ct, object_id=waiting.pk)
        Watchlist.objects.filter(pk=entry.pk).update(date_added=timezone.now() - timedelta(days=400))
        watchlist = self.tab('movies')['watchlist']
        self.assertEqual((watchlist['now'], watchlist['rated'], watchlist['median_days']), (1, 1, 4))
        # adding to the watchlist logs an 'add' event too, so two films were added
        self.assertEqual(watchlist['wait_text'], '1 of the 2 films you added has been rated, 4 days after adding.')
        self.assertEqual({r['name']: r['count'] for r in watchlist['ages']}['Over a year'], 1)

    def test_watchlist_only_user_still_gets_the_tab(self):
        ct = ContentType.objects.get_for_model(Movie)
        Watchlist.objects.create(user=self.user, content_type=ct, object_id=self.movie.pk)
        tab = self.tab('movies')
        self.assertEqual((tab['slices']['all']['titles'], tab['watchlist']['now']), (0, 1))

    # ── cache ──

    def test_review_updates_invalidate_cache(self):
        review = self.review(self.movie)
        self.assertEqual(self.tab('movies')['slices']['all']['avg'], 8)
        review.rating = 5
        review.save()
        self.assertEqual(self.tab('movies')['slices']['all']['avg'], 5)

    def test_watch_history_signals_invalidate_cache(self):
        from django.db.models.signals import post_delete, post_save

        for signal in (post_save, post_delete):
            cache.set(stats._stats_cache_key(self.user.pk), {'stale': True})
            signal.send(sender=WatchedEpisode, instance=WatchedEpisode(user=self.user), created=True)
            self.assertIsNone(cache.get(stats._stats_cache_key(self.user.pk)))

    def test_deleted_media_reviews_do_not_inflate_totals(self):
        self.review(self.movie)
        self.review(self.make_movie(2))
        self.movie.delete()
        self.assertEqual(self.tab('movies')['slices']['all']['titles'], 1)

    # ── the page ──

    def get(self, query=''):
        self.client.force_login(self.user)
        response = self.client.get(reverse('statistics_page') + query, secure=True)
        self.assertEqual(response.status_code, 200)
        return response

    def test_page_is_server_rendered_without_page_css_or_chart_library(self):
        person = Person.objects.create(name='</script><script>alert(1)</script>')
        for n in range(2, stats.FEW + 2):
            movie = self.make_movie(n)
            self.credit(movie, person, 'Director')
            self.review(movie)
        html = self.get().content.decode()
        self.assertIn('aria-current="page">Movies</a>', html)
        self.assertNotIn('?media=music', html)
        self.assertNotIn('<script><script>alert(1)', html)
        self.assertIn('&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;', html)
        content = html.split('id="stTitle"', 1)[1].split('js/el-tabs', 1)[0]   # the page, not base.html
        for absent in ('<style', 'style="', 'apexcharts', 'statistics-data'):
            self.assertNotIn(absent, content)
        self.assertIn('class="el-st-bar"', content)
        self.assertNotRegex(content, r'(width|height|y)="\d+,\d')   # SVG sizes unlocalized

    def test_page_falls_back_for_unknown_media_and_year(self):
        self.review(self.movie)
        response = self.get('?media=music&year=1999')
        self.assertEqual((response.context['tab']['key'], response.context['year']), ('movies', ''))
        response = self.get('?media=movies&year=2025')
        self.assertEqual(response.context['year'], '2025')
        self.assertContains(response, 'href="?media=movies&amp;year=2025" aria-current="page"')

    def test_page_with_no_data(self):
        self.assertContains(self.get(), 'Nothing to count yet.')
