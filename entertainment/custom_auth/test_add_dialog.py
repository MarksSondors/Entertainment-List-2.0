"""The add dialog (components/add_dialog.html, static/js/el-add.js) and the two search
endpoints it reads for games and books."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings

from books.models import Book
from custom_auth.models import Genre, Watchlist
from games.models import Game


LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


def hardcover_payload(found, out_of, docs):
    return {'search': {'results': json.dumps({
        'found': found, 'out_of': out_of,
        'hits': [{'document': d} for d in docs],
    })}}


@override_settings(CACHES=LOCMEM_CACHE)
class AddDialogSearchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='adder', email='adder@example.test', password='***')
        self.client.force_login(self.user)

    def test_book_search_counts_matches_not_the_whole_index(self):
        docs = [{'id': '101', 'title': 'Dune'}, {'id': '102', 'title': 'Dune Messiah'}]
        with mock.patch('books.views.BooksService') as svc:
            svc.return_value.search_books.return_value = hardcover_payload(957, 2726395, docs)
            data = self.client.get('/books/search/', {'q': 'dune'}, secure=True).json()
        self.assertEqual(data['total'], 957)
        self.assertEqual([r['title'] for r in data['results']], ['Dune', 'Dune Messiah'])

    def test_book_search_gives_the_local_id_of_books_in_the_library(self):
        book = Book.objects.create(title='Dune', hardcover_id=101)
        Watchlist.objects.create(user=self.user, content_type=ContentType.objects.get_for_model(Book),
                                 object_id=book.id)
        docs = [{'id': '101', 'title': 'Dune'}, {'id': '102', 'title': 'Dune Messiah'}]
        with mock.patch('books.views.BooksService') as svc:
            svc.return_value.search_books.return_value = hardcover_payload(2, 100, docs)
            data = self.client.get('/books/search/', {'q': 'dune'}, secure=True).json()
        first, second = data['results']
        self.assertEqual((first['in_database'], first['in_watchlist'], first['local_id']), (True, True, book.id))
        self.assertEqual((second['in_database'], second['in_watchlist'], second['local_id']), (False, False, None))

    def test_book_search_passes_on_the_description_and_moods(self):
        docs = [{'id': '101', 'title': 'Dune Messiah', 'description': 'Paul is Emperor.',
                 'moods': ['dark', 'reflective', 'tense', 'sad', 'hopeful', 'funny']}]
        with mock.patch('books.views.BooksService') as svc:
            svc.return_value.search_books.return_value = hardcover_payload(1, 100, docs)
            hit = self.client.get('/books/search/', {'q': 'dune'}, secure=True).json()['results'][0]
        self.assertEqual(hit['description'], 'Paul is Emperor.')
        self.assertEqual(hit['moods'], ['dark', 'reflective', 'tense', 'sad', 'hopeful'])

    def test_movie_and_tv_search_name_their_genres(self):
        Genre.objects.create(name='Drama', tmdb_id=18)
        Genre.objects.create(name='Sci-Fi & Fantasy', tmdb_id=10765)
        found = {'page': 1, 'total_pages': 1, 'total_results': 1,
                 'results': [{'id': 1, 'popularity': 1.0, 'genre_ids': [18, 10765, 99999]}]}
        with mock.patch('movies.views.MoviesService') as svc:
            svc.return_value.search_movies.return_value = json.loads(json.dumps(found))
            movie = self.client.get('/movies/search/', {'query': 'x'}, secure=True).json()['results'][0]
        with mock.patch('tvshows.views.TVShowsService') as svc:
            svc.return_value.search_shows.return_value = json.loads(json.dumps(found))
            show = self.client.get('/tvshows/search/', {'query': 'x'}, secure=True).json()['results'][0]
        self.assertEqual(movie['genre_names'], ['Drama', 'Sci-Fi & Fantasy'])  # unknown ids are left out
        self.assertEqual(show['genre_names'], ['Drama', 'Sci-Fi & Fantasy'])

    def test_game_search_gives_the_local_id_of_games_in_the_library(self):
        game = Game.objects.create(title='Hades', rawg_id=274755)
        rawg = {'count': 2, 'next': None, 'previous': None,
                'results': [{'id': 274755, 'name': 'Hades'}, {'id': 194817, 'name': 'Hades (2016)'}]}
        with mock.patch('games.views.GamesService') as svc:
            svc.return_value.search_games.return_value = rawg
            data = self.client.get('/games/search/', {'query': 'hades'}, secure=True).json()
        first, second = data['results']
        self.assertEqual((first['in_database'], first['local_id']), (True, game.id))
        self.assertEqual((second['in_database'], second['local_id']), (False, None))

    def test_game_covers_are_static_pictures(self):
        # an animated SteamGridDB grid's thumbnail is a .webm, which a poster <img> cannot show
        with mock.patch('games.views.SteamGridDBService') as svc:
            svc.return_value.api_key = 'k'
            svc.return_value.get_all_covers.return_value = [{'url': 'https://cdn2.steamgriddb.com/grid/a.png'}]
            data = self.client.get('/games/covers/', {'name': 'Hades'}, secure=True).json()
        svc.return_value.get_all_covers.assert_called_once_with('Hades', limit=20, types='static')
        self.assertEqual(len(data['results']), 1)

    def test_steamgriddb_passes_the_picture_type_on(self):
        from api.services.steamgriddb import SteamGridDBService
        s = SteamGridDBService()
        with mock.patch.object(s, 'search_games', return_value=[{'id': 7}]), \
                mock.patch.object(s, '_get', return_value={'data': []}) as get:
            s.get_all_covers('Hades', types='static')
        self.assertEqual(get.call_args.kwargs['params']['types'], 'static')


@override_settings(CACHES=LOCMEM_CACHE)
class AddDialogTemplateTests(TestCase):
    def test_dialog_renders_with_every_endpoint(self):
        from django.template.loader import render_to_string
        from django.test import RequestFactory
        request = RequestFactory().get('/discover/')
        request.user = get_user_model().objects.create_user(
            username='viewer', email='viewer@example.test', password='***')
        html = render_to_string('components/add_dialog.html', request=request)
        for attr in ('movie-search', 'movie-images', 'movie-create', 'tv-search', 'tv-images',
                     'tv-create', 'tv-task', 'game-search', 'game-poster', 'game-covers',
                     'game-backdrops', 'game-screenshots', 'game-create', 'book-search', 'book-add'):
            self.assertIn(f'data-url-{attr}="/', html)
        self.assertIn('data-url-book-add="/books/add/0/"', html)
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertIn('js/el-add', html)
        # one button bar: Back and Add, no Next
        self.assertIn('id="elAddBack"', html)
        self.assertIn('id="elAddGo"', html)
        self.assertNotIn('elAddNext', html)
