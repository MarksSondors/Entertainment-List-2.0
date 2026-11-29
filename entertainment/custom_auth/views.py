from django.shortcuts import render, redirect, get_object_or_404
from entertainment.query_params import query_int
from django.contrib.auth import authenticate, login, logout  # Import the logout function
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import JsonResponse, StreamingHttpResponse
from django.db.models import Q, Avg
from django.contrib.contenttypes.models import ContentType

from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
import subprocess
# Create your views here.
# import services

from .models import *
from movies.models import Movie
from tvshows.models import TVShow
from games.models import Game
from books.models import Book
from datetime import date # Import date
import random

from django.views.decorators.http import require_POST, require_http_methods

# Add these imports if they're not already at the top  
from django.db import models
from django.db.models import Count, Avg, Sum, F, Q, Case, When, IntegerField
from django.db.models.functions import ExtractMonth, ExtractYear
from collections import defaultdict
import json
import logging
from datetime import timedelta, datetime
from django.contrib.contenttypes.models import ContentType
from movies.models import Movie, Genre
from tvshows.models import TVShow
from custom_auth.models import Review, Person
import re

from django.contrib.postgres.search import SearchVector, SearchQuery, SearchRank, TrigramSimilarity
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from .services.cross_media_recommendation import CrossMediaRecommender
from .services.recommendation_cache import SCOPE_COMBINED, get_cached, set_cached
from .services import genre_images
from custom_auth.services.image_sizes import tmdb_size

logger = logging.getLogger(__name__)


def get_low_res_poster_url(poster_url):
    """
    Convert TMDB poster URL to lower resolution.
    Replaces w500 or original with w185 for better performance.
    """
    if not poster_url:
        return poster_url
    
    # TMDB image URLs typically look like: https://image.tmdb.org/t/p/w500/poster.jpg
    # We want to replace w500 or original with w185
    if 'image.tmdb.org' in poster_url:
        # Replace common high-res sizes with w185
        poster_url = poster_url.replace('/w500/', '/w185/')
        poster_url = poster_url.replace('/original/', '/w185/')
        poster_url = poster_url.replace('/w780/', '/w185/')
    
    return poster_url


# new and polished code
@login_required
def discover_page(request):
    """
    search_bar
    movie_of_the_week
    popular_movies
    popular_tv_shows
    """
    from movies.views import get_current_community_pick_data
    from movies.services import group_pick
    from notifications.models import PushSubscription
    
    # Get the current community movie pick data
    community_pick_data = get_current_community_pick_data()
    
    # Check if user has enabled push notifications
    has_push_subscription = False
    if request.user.is_authenticated:
        has_push_subscription = PushSubscription.objects.filter(
            user=request.user,
            is_active=True
        ).exists()
    
    context = {
        'community_pick': community_pick_data,
        'has_push_subscription': has_push_subscription,
        # Only people who have rated something can move a group pick.
        'group_members': group_pick.eligible_members(),
    }
    
    return render(request, 'discover_page.html', context)

DISCOVER_SEARCH_TYPES = ('movies', 'tvshows', 'games', 'books', 'people', 'users')


@login_required
def search_bar_discover(request):
    """Discover search. `type` is one of DISCOVER_SEARCH_TYPES, or `all`: every type in one
    response, as `groups` {type: results} plus `counts` {type: n}."""
    search_query = request.GET.get('search', '').strip()
    search_type = request.GET.get('type', 'movies')  # Default to movies if not specified
    if not search_query:
        return JsonResponse({'error': 'Search query cannot be empty'}, status=400)

    if search_type == 'all':
        groups = {t: _discover_search_results(request, search_query, t) for t in DISCOVER_SEARCH_TYPES}
        counts = {t: len(r) for t, r in groups.items()}
        return JsonResponse({
            'success': True,
            'search_type': 'all',
            'query': search_query,
            'groups': groups,
            'counts': counts,
            'count': sum(counts.values()),
        })

    results = _discover_search_results(request, search_query, search_type)
    if results is None:
        return JsonResponse({'error': 'Invalid search type'}, status=400)
    return JsonResponse({
        'success': True,
        'results': results,
        'search_type': search_type,
        'query': search_query,
        'count': len(results)
    })


def _discover_search_results(request, search_query, search_type):
    """Up to 10 results of one type for the Discover search, or None for an unknown type."""
    if search_type == 'movies':
        search_query_obj = SearchQuery(search_query, config='english')
        
        # Primary search using full-text search
        movies = Movie.objects.annotate(
            search=SearchVector('title', 'original_title', config='english'),
            rank=SearchRank(SearchVector('title', 'original_title', config='english'), search_query_obj)
        ).filter(search=search_query_obj).order_by('-rank')[:10]
        
        # If no results, try fuzzy matching with trigrams
        if not movies:
            movies = Movie.objects.annotate(
                similarity=TrigramSimilarity('title', search_query) + TrigramSimilarity('original_title', search_query)
            ).filter(similarity__gt=0.5).order_by('-similarity')[:10]
        
        # If still no results, try partial case-insensitive matching
        if not movies:
            movies = Movie.objects.filter(
                Q(title__icontains=search_query) | Q(original_title__icontains=search_query)
            )[:10]
        
        # Get content type for movies
        movie_content_type = ContentType.objects.get_for_model(Movie)
        movie_ids = [movie.id for movie in movies]
        
        # Get user's watchlist items
        user_watchlist = set(
            Watchlist.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movie_ids
            ).values_list('object_id', flat=True)
        )
        
        # Get user's reviews
        user_reviews = {
            review.object_id: review.rating
            for review in Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movie_ids
            )
        }
        
        # Get average ratings
        avg_ratings = {}
        rating_counts = {}
        for item in Review.objects.filter(
            content_type=movie_content_type,
            object_id__in=movie_ids
        ).values('object_id').annotate(
            avg_rating=Avg('rating'),
            count=Count('id')
        ):
            avg_ratings[item['object_id']] = round(item['avg_rating'], 1)
            rating_counts[item['object_id']] = item['count']
        
        # Get watchlist usernames
        watchlist_users = {}
        for item in Watchlist.objects.filter(
            content_type=movie_content_type,
            object_id__in=movie_ids
        ).select_related('user').values('object_id', 'user__username'):
            if item['object_id'] not in watchlist_users:
                watchlist_users[item['object_id']] = []
            watchlist_users[item['object_id']].append(item['user__username'])
        
        results = []
        for movie in movies:
            result = {
                'id': movie.id,
                'title': movie.title,
                'poster': tmdb_size(movie.poster, 'poster'),
                'tmdb_id': movie.tmdb_id,
                'year': movie.release_date.year if movie.release_date else None,
                'url': f'/movies/{movie.tmdb_id}/',
                'in_watchlist': movie.id in user_watchlist,
                'user_rating': user_reviews.get(movie.id),
                'avg_rating': avg_ratings.get(movie.id),
                'rating_count': rating_counts.get(movie.id, 0),
                'watchlist_users': watchlist_users.get(movie.id, [])
            }
            results.append(result)
            
    elif search_type == 'tvshows':
        search_query_obj = SearchQuery(search_query, config='english')
        
        # Primary search using full-text search
        tv_shows = TVShow.objects.annotate(
            search=SearchVector('title', 'original_title', config='english'),
            rank=SearchRank(SearchVector('title', 'original_title', config='english'), search_query_obj)
        ).filter(search=search_query_obj).order_by('-rank')[:10]
        
        # If no results, try fuzzy matching with trigrams
        if not tv_shows:
            tv_shows = TVShow.objects.annotate(
                similarity=TrigramSimilarity('title', search_query) + TrigramSimilarity('original_title', search_query)
            ).filter(similarity__gt=0.5).order_by('-similarity')[:10]
        
        # If still no results, try partial case-insensitive matching
        if not tv_shows:
            tv_shows = TVShow.objects.filter(
                Q(title__icontains=search_query) | Q(original_title__icontains=search_query)
            )[:10]
        
        # Get content type for TV shows
        tv_content_type = ContentType.objects.get_for_model(TVShow)
        tv_ids = [tv.id for tv in tv_shows]
        
        # Get user's watchlist items
        user_watchlist = set(
            Watchlist.objects.filter(
                user=request.user,
                content_type=tv_content_type,
                object_id__in=tv_ids
            ).values_list('object_id', flat=True)
        )
        
        # Get user's reviews
        user_reviews = {
            review.object_id: review.rating
            for review in Review.objects.filter(
                user=request.user,
                content_type=tv_content_type,
                object_id__in=tv_ids
            )
        }
        
        # Get average ratings
        avg_ratings = {}
        rating_counts = {}
        for item in Review.objects.filter(
            content_type=tv_content_type,
            object_id__in=tv_ids
        ).values('object_id').annotate(
            avg_rating=Avg('rating'),
            count=Count('id')
        ):
            avg_ratings[item['object_id']] = round(item['avg_rating'], 1)
            rating_counts[item['object_id']] = item['count']
        
        # Get watchlist usernames
        watchlist_users = {}
        for item in Watchlist.objects.filter(
            content_type=tv_content_type,
            object_id__in=tv_ids
        ).select_related('user').values('object_id', 'user__username'):
            if item['object_id'] not in watchlist_users:
                watchlist_users[item['object_id']] = []
            watchlist_users[item['object_id']].append(item['user__username'])
        
        results = []
        for tv in tv_shows:
            result = {
                'id': tv.id, 
                'title': tv.title, 
                'poster': tmdb_size(tv.poster, 'poster'), 
                'tmdb_id': tv.tmdb_id, 
                'year': tv.first_air_date.year if tv.first_air_date else None,
                'url': f'/tvshows/{tv.tmdb_id}/',
                'in_watchlist': tv.id in user_watchlist,
                'user_rating': user_reviews.get(tv.id),
                'avg_rating': avg_ratings.get(tv.id),
                'rating_count': rating_counts.get(tv.id, 0),
                'watchlist_users': watchlist_users.get(tv.id, [])
            }
            # Add end year if the show has ended
            if tv.last_air_date and tv.status in ['Ended', 'Canceled']:
                result['end_year'] = tv.last_air_date.year
            results.append(result)
            
    elif search_type == 'people':
        search_query_obj = SearchQuery(search_query, config='english')
        
        # Primary search using full-text search (uses custom_auth_person_name_fts_gin)
        people = list(
            Person.objects.alias(
                search=SearchVector('name', config='english'),
                rank=SearchRank(SearchVector('name', config='english'), search_query_obj),
            ).filter(search=search_query_obj).order_by('-rank', 'pk')[:10]
        )
        
        # If no results, try fuzzy matching with trigrams (`%` operator uses person_name_trgm_idx)
        if not people:
            people = list(
                Person.objects.filter(name__trigram_similar=search_query).annotate(
                    similarity=TrigramSimilarity('name', search_query)
                ).filter(similarity__gt=0.3).order_by('-similarity', 'pk')[:10]
            )
        
        # If still no results, try partial case-insensitive matching
        if not people:
            people = list(Person.objects.filter(name__icontains=search_query).order_by('pk')[:10])
        
        # Batch-fetch credits and review aggregates for all matched people (2 queries, no N+1)
        person_ids = [person.id for person in people]
        person_media: dict[int, set[tuple[int, int]]] = defaultdict(set)
        all_media_by_ct: dict[int, set[int]] = defaultdict(set)
        if person_ids:
            for mp in MediaPerson.objects.filter(person_id__in=person_ids).values(
                'person_id', 'content_type_id', 'object_id'
            ):
                pair = (mp['content_type_id'], mp['object_id'])
                person_media[mp['person_id']].add(pair)
                all_media_by_ct[mp['content_type_id']].add(mp['object_id'])

        media_review_stats: dict[tuple[int, int], tuple[float, int]] = {}
        if all_media_by_ct:
            review_filter = Q()
            for ct_id, obj_ids in all_media_by_ct.items():
                review_filter |= Q(content_type_id=ct_id, object_id__in=obj_ids)
            for row in (
                Review.objects.filter(review_filter)
                .values('content_type_id', 'object_id')
                .annotate(total_rating=Sum('rating'), count=Count('id'))
            ):
                if row['count'] and row['total_rating'] is not None:
                    media_review_stats[(row['content_type_id'], row['object_id'])] = (
                        float(row['total_rating']),
                        int(row['count']),
                    )

        results = []
        for person in people:
            total_rating = 0.0
            rating_count = 0
            for pair in person_media.get(person.id, ()):
                stats = media_review_stats.get(pair)
                if stats:
                    total_rating += stats[0]
                    rating_count += stats[1]
            avg_rating = round(total_rating / rating_count, 1) if rating_count else None
            results.append({
                'id': person.id,
                'name': person.name,
                'profile_picture': tmdb_size(person.profile_picture, 'profile'),
                'url': f'/people/{person.id}/',
                'avg_rating': avg_rating,
                'rating_count': rating_count
            })
    elif search_type == 'users':
        search_query_obj = SearchQuery(search_query, config='english')
        
        # Primary search using full-text search
        users = CustomUser.objects.annotate(
            search=SearchVector('username', config='english'),
            rank=SearchRank(SearchVector('username', config='english'), search_query_obj)
        ).filter(search=search_query_obj).order_by('-rank')[:10]
        
        # If no results, try fuzzy matching with trigrams
        if not users:
            users = CustomUser.objects.annotate(
                similarity=TrigramSimilarity('username', search_query)
            ).filter(similarity__gt=0.3).order_by('-similarity')[:10]
        
        # If still no results, try partial case-insensitive matching
        if not users:
            users = CustomUser.objects.filter(username__icontains=search_query)[:10]
        
        results = [{'id': user.id, 'username': user.username, 'url': f'/profile/{user.username}/'} for user in users]
    elif search_type == 'games':
        search_query_obj = SearchQuery(search_query, config='english')
        
        # Primary search using full-text search
        games = Game.objects.annotate(
            search=SearchVector('title', config='english'),
            rank=SearchRank(SearchVector('title', config='english'), search_query_obj)
        ).filter(search=search_query_obj).order_by('-rank')[:10]
        
        # If no results, try fuzzy matching with trigrams
        if not games:
            games = Game.objects.annotate(
                similarity=TrigramSimilarity('title', search_query)
            ).filter(similarity__gt=0.3).order_by('-similarity')[:10]
        
        # If still no results, try partial case-insensitive matching
        if not games:
            games = Game.objects.filter(title__icontains=search_query)[:10]
        
        # Get content type for games
        game_content_type = ContentType.objects.get_for_model(Game)
        game_ids = [game.id for game in games]
        
        # Get user's watchlist items
        user_watchlist = set(
            Watchlist.objects.filter(
                user=request.user,
                content_type=game_content_type,
                object_id__in=game_ids
            ).values_list('object_id', flat=True)
        )
        
        # Get user's reviews
        user_reviews = {
            review.object_id: review.rating
            for review in Review.objects.filter(
                user=request.user,
                content_type=game_content_type,
                object_id__in=game_ids
            )
        }
        
        # Get average ratings
        avg_ratings = {}
        rating_counts = {}
        for item in Review.objects.filter(
            content_type=game_content_type,
            object_id__in=game_ids
        ).values('object_id').annotate(
            avg_rating=Avg('rating'),
            count=Count('id')
        ):
            avg_ratings[item['object_id']] = round(item['avg_rating'], 1)
            rating_counts[item['object_id']] = item['count']
        
        # Get watchlist usernames
        watchlist_users = {}
        for item in Watchlist.objects.filter(
            content_type=game_content_type,
            object_id__in=game_ids
        ).select_related('user').values('object_id', 'user__username'):
            if item['object_id'] not in watchlist_users:
                watchlist_users[item['object_id']] = []
            watchlist_users[item['object_id']].append(item['user__username'])
        
        results = []
        for game in games:
            result = {
                'id': game.id,
                'title': game.title,
                'poster': game.poster,
                'rawg_id': game.rawg_id,
                'year': game.release_date.year if game.release_date else None,
                'url': f'/games/{game.id}/',
                'in_watchlist': game.id in user_watchlist,
                'user_rating': user_reviews.get(game.id),
                'avg_rating': avg_ratings.get(game.id),
                'rating_count': rating_counts.get(game.id, 0),
                'metacritic': game.metacritic,
                'watchlist_users': watchlist_users.get(game.id, [])
            }
            results.append(result)
    elif search_type == 'books':
        books = Book.objects.annotate(
            similarity=TrigramSimilarity('title', search_query)
        ).filter(
            Q(similarity__gt=0.3) | Q(title__icontains=search_query) | Q(authors__name__icontains=search_query)
        ).distinct().order_by('-similarity')[:10]

        book_content_type = ContentType.objects.get_for_model(Book)
        book_ids = [book.id for book in books]

        user_watchlist = set(
            Watchlist.objects.filter(
                user=request.user,
                content_type=book_content_type,
                object_id__in=book_ids
            ).values_list('object_id', flat=True)
        )

        avg_ratings = {
            item['object_id']: round(item['avg_rating'], 1)
            for item in Review.objects.filter(
                content_type=book_content_type,
                object_id__in=book_ids
            ).values('object_id').annotate(avg_rating=Avg('rating'))
        }

        results = []
        for book in books:
            results.append({
                'id': book.id,
                'title': book.title,
                'poster': book.image_url,
                'year': book.published_date.year if book.published_date else None,
                'url': f'/books/{book.id}/',
                'in_watchlist': book.id in user_watchlist,
                'avg_rating': avg_ratings.get(book.id),
                'authors': book.author_names,
            })
    else:
        return None

    return results

@login_required
def discover_genres(request):
    """
    Genres for Discover's "Browse by Genre": every genre, biggest first, each with
    the number of movies + TV shows on the site and how many of those the viewer
    has not reviewed yet. `yours` lists the six genres the viewer reviews most
    (empty for someone with no reviews; the page then shows the six biggest).
    """
    genres = list(
        Genre.objects.annotate(
            movie_count=Count('movie', distinct=True),
            tv_count=Count('tvshow', distinct=True),
        )
    )

    seen = {}
    for model in (Movie, TVShow):
        reviewed = Review.objects.filter(
            user=request.user, content_type=ContentType.objects.get_for_model(model)
        ).values('object_id')
        per_genre = (
            model.objects.filter(id__in=reviewed, genres__isnull=False)
            .values_list('genres')
            .annotate(n=Count('id', distinct=True))
        )
        for genre_id, n in per_genre:
            seen[genre_id] = seen.get(genre_id, 0) + n

    # Card-sized WebP thumbnails instead of the multi-MiB originals; None when
    # the source file is missing so the card falls back to its plain style.
    genres_data = []
    for genre in genres:
        titles = genre.movie_count + genre.tv_count
        genres_data.append({
            'id': genre.id,
            'name': genre.name,
            'background_image': genre_images.thumbnail_url(genre),
            'titles': titles,
            'unseen': max(titles - seen.get(genre.id, 0), 0),
        })
    genres_data.sort(key=lambda g: (-g['titles'], g['name']))

    yours = sorted(
        (g for g in genres_data if seen.get(g['id'])),
        key=lambda g: (-seen[g['id']], -g['titles'], g['name']),
    )[:6]

    return JsonResponse({'genres': genres_data, 'yours': [g['id'] for g in yours]})

@login_required
def browse_by_genre(request):
    genres = Genre.objects.all().order_by('name')
    return render(request, 'browse_by_genre.html', {
        'genres': genres,
    })

@login_required
def browse_by_country(request):
    """
    View for displaying all available countries for browsing
    """
    countries = Country.objects.all().order_by('name')
    return render(request, 'browse_by_country.html', {
        'countries': countries,
    })


# old and vibe coded code

def _safe_next_url(request, url):
    """Return `url` if it points back at this site, else None (blocks open redirects)."""
    if url and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return url
    return None

def login_page(request):
    next_url = _safe_next_url(request, request.GET.get('next'))
    if request.user.is_authenticated:
        return redirect(next_url or 'discover_page')
    return render(request, 'login_page.html', {'next': next_url or ''})

def login_request(request):
    if request.method == 'POST':
        username = request.POST.get('username', '')
        password = request.POST.get('password', '')
        next_url = _safe_next_url(request, request.POST.get('next'))
        user = authenticate(request, username=username, password=password)
        if user is not None:
            # "Remember me": checked → persistent session (SESSION_COOKIE_AGE);
            # unchecked → session ends when the browser closes.
            remember = request.POST.get('remember') == 'on'
            if not remember:
                request.session.set_expiry(0)
            login(request, user)
            return redirect(next_url or 'discover_page')
        # Re-render with an inline error (alert + window shake) instead of a silent redirect.
        return render(request, 'login_page.html', {
            'login_error': True,
            'username': username,
            'next': next_url or '',
        }, status=401)
    return redirect('login_page')

def logout_request(request):
    if request.user.is_authenticated:
        logout(request)  # Use the logout function
    return redirect('login_page')


@login_required
def genre_detail(request, genre_id):
    genre = get_object_or_404(Genre, pk=genre_id)
    anime_filter = request.GET.get('anime_filter', 'all')
    view_type = request.GET.get('view_type', 'grid')
    sort_by = request.GET.get('sort_by', 'title')
    sort_order = request.GET.get('sort_order', 'asc')
    watched_status = request.GET.get('watched_status', 'all')
    
    # Get content types for Movie and TVShow models
    movie_content_type = ContentType.objects.get_for_model(Movie)
    tv_show_content_type = ContentType.objects.get_for_model(TVShow)
      # Filter movies and TV shows based on anime_filter
    if (anime_filter == 'anime_only'):
        movies = Movie.objects.filter(genres=genre, is_anime=True)
        tv_shows = TVShow.objects.filter(genres=genre, is_anime=True)
    elif (anime_filter == 'no_anime'):
        movies = Movie.objects.filter(genres=genre, is_anime=False)
        tv_shows = TVShow.objects.filter(genres=genre, is_anime=False)
    else:  # 'all' is the default
        movies = Movie.objects.filter(genres=genre)
        tv_shows = TVShow.objects.filter(genres=genre)
    
    # Apply sorting to movies and TV shows
    # Define sort fields based on sort_by parameter
    if sort_by == 'release_date':
        movie_sort_field = 'release_date'
        tv_sort_field = 'first_air_date'
    elif sort_by == 'rating':
        # For rating, we'll sort by the tmdb rating first, then handle user rating later
        movie_sort_field = 'rating'
        tv_sort_field = 'rating'
    elif sort_by == 'user_rating':
        # We'll handle user rating sorting after getting the reviews
        movie_sort_field = 'title'  # Default fallback for initial query
        tv_sort_field = 'title'
    else:  # 'title' is the default
        movie_sort_field = 'title'
        tv_sort_field = 'title'
    
    # Apply sort direction
    if sort_order == 'desc':
        movie_sort_field = f'-{movie_sort_field}'
        tv_sort_field = f'-{tv_sort_field}'
    
    # Sort the querysets (except for user_rating which we'll handle later)
    if sort_by != 'user_rating':
        movies = movies.order_by(movie_sort_field)
        tv_shows = tv_shows.order_by(tv_sort_field)
    else:
        # For user rating, we'll sort after getting the reviews
        movies = movies.order_by('title')  # Default order first
        tv_shows = tv_shows.order_by('title')
    
    # Get user's reviews for movies in this genre
    user_movie_reviews = {
        review.object_id: review.rating 
        for review in Review.objects.filter(
            user=request.user,
            content_type=movie_content_type,
            object_id__in=movies.values_list('id', flat=True)
        )
    }
    
    
    # Get average movie ratings across the platform
    avg_movie_ratings = {}
    movie_rating_counts = {}
    for item in Review.objects.filter(
        content_type=movie_content_type,
        object_id__in=movies.values_list('id', flat=True)
    ).values('object_id').annotate(
        avg_rating=models.Avg('rating'),
        count=models.Count('id')
    ):
        avg_movie_ratings[item['object_id']] = round(item['avg_rating'], 1)
        movie_rating_counts[item['object_id']] = item['count']
      # Annotate movies with user ratings and average ratings
    for movie in movies:
        movie.user_rating = user_movie_reviews.get(movie.id)
        if movie.id in avg_movie_ratings:
            movie.avg_rating = avg_movie_ratings[movie.id]
            movie.rating_count = movie_rating_counts[movie.id]
      # Handle user rating sorting if selected
    if sort_by == 'user_rating':
        # Convert querysets to lists for custom sorting
        movies_list = list(movies)
        tv_shows_list = list(tv_shows)
        
        # Sort movies by user rating (None values go to the end)
        movies_list.sort(
            key=lambda x: (x.user_rating is None, x.user_rating or 0),
            reverse=(sort_order == 'desc')
        )
        
        # Get user's reviews for TV shows as well
        user_tv_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=tv_show_content_type,
                object_id__in=tv_shows.values_list('id', flat=True)
            )
        }
        
        # Annotate TV shows with user ratings
        for tv_show in tv_shows_list:
            tv_show.user_rating = user_tv_reviews.get(tv_show.id)
        
        # Sort TV shows by user rating (None values go to the end)
        tv_shows_list.sort(
            key=lambda x: (x.user_rating is None, x.user_rating or 0),
            reverse=(sort_order == 'desc')
        )
        
        # Replace the querysets with sorted lists
        movies = movies_list
        tv_shows = tv_shows_list
    
    # Apply watched status filter
    if watched_status != 'all':
        if watched_status == 'watched':
            # For movies: filter to only movies the user has reviewed
            user_reviewed_movies = set(Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movies.values_list('id', flat=True) if hasattr(movies, 'values_list') else [m.id for m in movies]
            ).values_list('object_id', flat=True))
            
            if hasattr(movies, 'filter'):  # QuerySet
                movies = movies.filter(id__in=user_reviewed_movies)
            else:  # List (from user_rating sorting)
                movies = [m for m in movies if m.id in user_reviewed_movies]
            
            # For TV shows: filter to only shows where user has watched at least one episode
            from tvshows.models import WatchedEpisode
            user_watched_shows = set(WatchedEpisode.objects.filter(
                user=request.user,
                episode__season__show_id__in=tv_shows.values_list('id', flat=True) if hasattr(tv_shows, 'values_list') else [s.id for s in tv_shows]
            ).values_list('episode__season__show_id', flat=True))
            
            if hasattr(tv_shows, 'filter'):  # QuerySet
                tv_shows = tv_shows.filter(id__in=user_watched_shows)
            else:  # List (from user_rating sorting)
                tv_shows = [s for s in tv_shows if s.id in user_watched_shows]
                
        elif watched_status == 'not_watched':
            # For movies: filter to only movies the user has NOT reviewed
            user_reviewed_movies = set(Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movies.values_list('id', flat=True) if hasattr(movies, 'values_list') else [m.id for m in movies]
            ).values_list('object_id', flat=True))
            
            if hasattr(movies, 'exclude'):  # QuerySet
                movies = movies.exclude(id__in=user_reviewed_movies)
            else:  # List (from user_rating sorting)
                movies = [m for m in movies if m.id not in user_reviewed_movies]
            
            # For TV shows: filter to only shows where user has NOT watched any episodes
            from tvshows.models import WatchedEpisode
            user_watched_shows = set(WatchedEpisode.objects.filter(
                user=request.user,
                episode__season__show_id__in=tv_shows.values_list('id', flat=True) if hasattr(tv_shows, 'values_list') else [s.id for s in tv_shows]
            ).values_list('episode__season__show_id', flat=True))
            
            if hasattr(tv_shows, 'exclude'):  # QuerySet
                tv_shows = tv_shows.exclude(id__in=user_watched_shows)
            else:  # List (from user_rating sorting)
                tv_shows = [s for s in tv_shows if s.id not in user_watched_shows]
    return render(request, 'genre_detail.html', {
        'genre': genre,
        'movies': movies,
        'tv_shows': tv_shows,
        'anime_filter': anime_filter,
        'view_type': view_type,
        'sort_by': sort_by,
        'sort_order': sort_order,
        'watched_status': watched_status,
    })

@login_required
def profile_page(request, username=None):
    """
    View for displaying a user's profile page.
    If username is provided, show that user's profile.
    Otherwise, show the logged-in user's profile.
    """
    if username:
        user = get_object_or_404(
            CustomUser.objects.only('id', 'username', 'profile_picture', 'last_active', 'bio'),
            username=username
        )
    else:
        user = request.user
    
    # Get all users for the sidebar (only fetch needed fields)
    all_users = CustomUser.objects.only('id', 'username', 'profile_picture').order_by('username')[:50]
    
    # Cache ContentType lookups to avoid repeated queries
    movie_content_type = ContentType.objects.get_for_model(Movie)
    tv_show_content_type = ContentType.objects.get_for_model(TVShow)
    game_content_type = ContentType.objects.get_for_model(Game)
    book_content_type = ContentType.objects.get_for_model(Book)
    
    # Get user's favorite movies - fetch only top 20 reviews
    movie_reviews = Review.objects.filter(
        user=user,
        content_type=movie_content_type
    ).only('object_id', 'rating').order_by('-rating')[:20]
    
    # Create a list of movies with their review scores
    favorite_movies = []
    movie_ids = [review.object_id for review in movie_reviews]
    # Fetch only necessary fields for movies
    movies_dict = {movie.id: movie for movie in Movie.objects.filter(
        id__in=movie_ids
    ).only('id', 'title', 'poster', 'tmdb_id', 'release_date')}
    
    for review in movie_reviews:
        movie = movies_dict.get(review.object_id)
        if movie:
            movie.user_rating = review.rating
            movie.poster = get_low_res_poster_url(movie.poster)
            favorite_movies.append(movie)

    # Get user's favorite books - fetch only top 20 reviews
    book_reviews = Review.objects.filter(
        user=user,
        content_type=book_content_type
    ).only('object_id', 'rating').order_by('-rating')[:20]

    favorite_books = []
    book_ids = [review.object_id for review in book_reviews]
    books_dict = {book.id: book for book in Book.objects.filter(
        id__in=book_ids
    ).only('id', 'title', 'image_url')}

    for review in book_reviews:
        book = books_dict.get(review.object_id)
        if book:
            book.user_rating = review.rating
            favorite_books.append(book)
            
    # Get user's favorite games - fetch only top 20 reviews
    game_reviews = Review.objects.filter(
        user=user,
        content_type=game_content_type
    ).only('object_id', 'rating').order_by('-rating')[:20]
    
    # Create a list of games with their review scores
    favorite_games = []
    game_ids = [review.object_id for review in game_reviews]
    # Fetch only necessary fields for games
    games_dict = {game.id: game for game in Game.objects.filter(
        id__in=game_ids
    ).only('id', 'title', 'poster', 'rawg_id', 'release_date')}
    
    for review in game_reviews:
        game = games_dict.get(review.object_id)
        if game:
            game.user_rating = review.rating
            game.poster = get_low_res_poster_url(game.poster)
            favorite_games.append(game)
    
    # Get user's favorite TV shows: a user can review a show, its seasons and its
    # episode groups, so average per show in SQL and keep only the top 20.
    tv_show_stats = list(
        Review.objects.filter(
            user=user,
            content_type=tv_show_content_type,
            object_id__in=TVShow.objects.values('id'),
        )
        .values('object_id')
        .annotate(avg_rating=Avg('rating'), review_count=Count('id'))
        .order_by('-avg_rating', '-review_count', 'object_id')[:20]
    )
    
    tv_shows_dict = {tv.id: tv for tv in TVShow.objects.filter(
        id__in=[row['object_id'] for row in tv_show_stats]
    ).only('id', 'title', 'poster', 'tmdb_id', 'first_air_date')}
    
    favorite_shows = []
    for row in tv_show_stats:
        show = tv_shows_dict.get(row['object_id'])
        if not show:
            continue
        show.user_rating = round(row['avg_rating'], 1)
        show.review_count = row['review_count']
        show.poster = get_low_res_poster_url(show.poster)  # Use lower resolution poster
        favorite_shows.append(show)
    
    # Get user's watchlist with prefetched content_type
    watchlist_items = list(user.get_watchlist().select_related('content_type')[:20])
    
    # Prepare watchlist items for template display
    watchlist_for_template = []
    if watchlist_items:
        # Group watchlist items by content type for bulk fetching
        items_by_ct = {}
        for item in watchlist_items:
            ct_id = item.content_type_id
            if ct_id not in items_by_ct:
                items_by_ct[ct_id] = []
            items_by_ct[ct_id].append(item)
        
        # Bulk fetch media objects
        media_cache = {}
        for ct_id, items in items_by_ct.items():
            if ct_id == movie_content_type.id:
                movie_ids = [item.object_id for item in items]
                movies = Movie.objects.filter(id__in=movie_ids).only(
                    'id', 'title', 'poster', 'tmdb_id'
                )
                for movie in movies:
                    media_cache[(ct_id, movie.id)] = movie
            elif ct_id == tv_show_content_type.id:
                tv_ids = [item.object_id for item in items]
                tvshows = TVShow.objects.filter(id__in=tv_ids).only(
                    'id', 'title', 'poster', 'tmdb_id'
                )
                for tv in tvshows:
                    media_cache[(ct_id, tv.id)] = tv
            elif ct_id == game_content_type.id:
                game_ids = [item.object_id for item in items]
                games = Game.objects.filter(id__in=game_ids).only(
                    'id', 'title', 'poster', 'rawg_id'
                )
                for game in games:
                    media_cache[(ct_id, game.id)] = game
            elif ct_id == book_content_type.id:
                book_ids = [item.object_id for item in items]
                books = Book.objects.filter(id__in=book_ids).only(
                    'id', 'title', 'image_url'
                )
                for book in books:
                    media_cache[(ct_id, book.id)] = book
        
        # Add reviews data to items (optimized version)
        add_review_data_to_items(watchlist_items, user)
        
        # Process items for template using cached media objects
        for item in watchlist_items:
            media = media_cache.get((item.content_type_id, item.object_id))
            if media:
                item_data = {
                    'id': item.id,
                    'title': media.title,
                    'media_type': item.content_type.model,
                    'avg_rating': getattr(item, 'avg_rating', None),
                    'rating_count': getattr(item, 'rating_count', None),
                    'object_id': media.id
                }
                
                if item.content_type_id == movie_content_type.id:
                    item_data['poster_url'] = get_low_res_poster_url(media.poster)
                    item_data['tmdb_id'] = media.tmdb_id
                elif item.content_type_id == tv_show_content_type.id:
                    item_data['poster_url'] = get_low_res_poster_url(media.poster)
                    item_data['tmdb_id'] = media.tmdb_id
                elif item.content_type_id == game_content_type.id:
                    item_data['poster_url'] = get_low_res_poster_url(media.poster)
                    item_data['rawg_id'] = media.rawg_id
                    item_data['game_id'] = media.id
                elif item.content_type_id == book_content_type.id:
                    item_data['poster_url'] = media.image_url
                    item_data['book_id'] = media.id
                    
                watchlist_for_template.append(item_data)
    
    # Quick profile stats
    all_reviews_qs = Review.objects.filter(user=user)
    total_reviews = all_reviews_qs.count()
    avg_rating_val = all_reviews_qs.aggregate(avg=Avg('rating'))['avg']
    avg_rating = round(float(avg_rating_val), 1) if avg_rating_val else None

    # Top media type by review count
    top_media_row = (
        all_reviews_qs
        .values('content_type')
        .annotate(cnt=Count('id'))
        .order_by('-cnt')
        .first()
    )
    top_media = None
    if top_media_row:
        ct = ContentType.objects.get(pk=top_media_row['content_type'])
        top_media = {'movie': 'Movies', 'tvshow': 'TV Shows', 'game': 'Games', 'book': 'Books'}.get(ct.model, ct.model.title())

    profile_stats = {
        'total': total_reviews,
        'avg': avg_rating,
        'top_media': top_media,
    }

    context = {
        'user': user,
        'favorite_movies': favorite_movies,
        'favorite_shows': favorite_shows,
        'favorite_games': favorite_games,
        'favorite_books': favorite_books,
        'watchlist_items': watchlist_for_template,
        'all_users': all_users,
        'current_user': request.user,
        'profile_stats': profile_stats,
    }
    
    return render(request, 'profile_page.html', context)

@login_required
def watchlist_page(request):
    """Display the user's watchlist with categorized sections."""
    
    user = request.user
    # Get content types
    movie_ct = ContentType.objects.get_for_model(Movie)
    tv_ct = ContentType.objects.get_for_model(TVShow)
    game_ct = ContentType.objects.get_for_model(Game)
    book_ct = ContentType.objects.get_for_model(Book)
    
    # Get all watchlist items for the user (for initial page load)
    watchlist_items = user.get_watchlist()
    
    if not watchlist_items:
        # Handle empty watchlist case - return empty lists for all sections
        context = {
            'continue_watching': [],
            'havent_started': [],
            'finished_shows': [],
            'movies': [],
            'games': [],
            'books': [],
            'genres': [],
            'countries': [],
            'watchlist_empty': True,
        }
        return render(request, 'watchlist_page.html', context)

    # Group items by content type for efficient media fetching
    items_by_content_type = {}
    for item in watchlist_items:
        if item.content_type_id not in items_by_content_type:
            items_by_content_type[item.content_type_id] = []
        items_by_content_type[item.content_type_id].append(item)
    
    # Prefetch all media objects in batches by content type
    media_objects = {}
    all_media_by_type = {}  # Store media objects grouped by type
    
    for ct_id, items in items_by_content_type.items():
        # Get the model class for this content type
        content_type = ContentType.objects.get_for_id(ct_id)
        model_class = content_type.model_class()
        
        # Fetch all media objects of this type in one query
        object_ids = [item.object_id for item in items]
        objects = model_class.objects.filter(id__in=object_ids)
        if ct_id == book_ct.id:
            objects = objects.prefetch_related('authors')
        
        # Store all media objects by type for later use
        all_media_by_type[ct_id] = objects
        
        # Create a lookup dictionary
        for obj in objects:
            media_objects[(ct_id, obj.id)] = obj
    
    # Attach prefetched media objects to items
    for item in watchlist_items:
        # Get the prefetched object or None if not found
        media_obj = media_objects.get((item.content_type_id, item.object_id))
        if media_obj:
            # Set the prefetched object directly
            item._prefetched_media_object = media_obj
            # Replace the descriptor with a simple property
            item.__dict__['media'] = media_obj
        else:
            # Mark missing media items to avoid queries
            item.__dict__['media'] = None
    
    # Create a function to safely get media without triggering database queries
    def get_safe_media(item):
        """Get media object without triggering a database query."""
        return item.__dict__.get('media')
    
    # Categorize items
    continue_watching = []
    havent_started = []
    finished_shows = []
    movies = []
    games = []
    books = []
    
    # First, separate TV shows and movies
    tv_shows_items = []
    
    for item in watchlist_items:
        media = get_safe_media(item)
        if item.content_type_id == movie_ct.id:
            movies.append(item)
        elif item.content_type_id == tv_ct.id and media:
            tv_shows_items.append(item)
        elif item.content_type_id == game_ct.id:
            games.append(item)
        elif item.content_type_id == book_ct.id:
            books.append(item)
    
    # If there are TV shows, batch-fetch their watch progress
    if tv_shows_items:
        # Get all TV show IDs
        tv_show_ids = [item.object_id for item in tv_shows_items]
        
        # Get all episodes for these shows
        from tvshows.models import Episode
        total_episodes = Episode.objects.filter(
            season__show_id__in=tv_show_ids,
            season__season_number__gt=0,
            air_date__isnull=False,
            air_date__lte=timezone.now()
        ).values('season__show_id').annotate(
            count=models.Count('id')
        )
        
        # Get all watched episodes for these shows by this user
        from tvshows.models import WatchedEpisode
        watched_episodes = WatchedEpisode.objects.filter(
            user=user,
            episode__season__show_id__in=tv_show_ids,
            episode__season__season_number__gt=0 
        ).values('episode__season__show_id').annotate(
            count=models.Count('id')
        )
        
        # Create mappings for fast lookup
        total_episodes_map = {item['season__show_id']: item['count'] for item in total_episodes}
        watched_episodes_map = {item['episode__season__show_id']: item['count'] for item in watched_episodes}
        
        # Now categorize TV shows with the pre-fetched data
        for item in tv_shows_items:
            show_id = item.object_id
            total = total_episodes_map.get(show_id, 0)
            watched = watched_episodes_map.get(show_id, 0)
            
            # Calculate progress percentage
            progress = (watched / total * 100) if total > 0 else 0
            
            # Categorize based on progress
            if progress >= 100:
                # Completed shows
                finished_shows.append(item)
            elif progress > 0:
                # In-progress shows
                continue_watching.append((item, progress))
            else:
                # Not started shows
                havent_started.append(item)
    
    # Add reviews data to items
    add_review_data_to_items(watchlist_items, user)
    
    # Get all genres for filter
    genre_ids = set()
    country_ids = set()
    
    # Get genres and countries from movies more efficiently
    movie_objects = all_media_by_type.get(movie_ct.id, [])
    if movie_objects:
        # Get all genre IDs in a single query
        movie_ids = [movie.id for movie in movie_objects]
        movie_genres = Movie.objects.filter(id__in=movie_ids).values('genres').distinct()
        genre_ids.update(genre.get('genres') for genre in movie_genres if genre.get('genres'))
        
        # Get all country IDs in a single query
        movie_countries = Movie.objects.filter(id__in=movie_ids).values('countries').distinct()
        country_ids.update(country.get('countries') for country in movie_countries if country.get('countries'))
    
    # Similarly for TV shows
    tv_objects = all_media_by_type.get(tv_ct.id, [])
    if tv_objects:
        tv_ids = [tv.id for tv in tv_objects]
        tv_genres = TVShow.objects.filter(id__in=tv_ids).values('genres').distinct()
        genre_ids.update(genre.get('genres') for genre in tv_genres if genre.get('genres'))
        
        tv_countries = TVShow.objects.filter(id__in=tv_ids).values('countries').distinct()
        country_ids.update(country.get('countries') for country in tv_countries if country.get('countries'))
    
    genres = Genre.objects.filter(id__in=genre_ids).distinct().order_by('name')
    countries = Country.objects.filter(id__in=country_ids).distinct().order_by('name')
    
    # Prepare flattened data for templates to avoid GenericForeignKey lookups
    movies_for_template = []
    for item in movies:
        media = get_safe_media(item)
        if not media:
            continue
            
        movies_for_template.append({
            'id': item.id,
            'date_added': item.date_added,
            'content_type_model': item.content_type.model,
            'media_id': media.id,
            'media_title': media.title,
            'media_poster': tmdb_size(media.poster, 'poster'),
            'media_tmdb_id': media.tmdb_id,
            'media_release_date': getattr(media, 'release_date', None),
            'avg_rating': getattr(item, 'avg_rating', None),
            'rating_count': getattr(item, 'rating_count', None),
        })
    
    # Do the same for continue_watching
    continue_watching_for_template = []
    for item, progress in continue_watching:
        media = get_safe_media(item)
        if not media:
            continue
            
        continue_watching_for_template.append({
            'id': item.id,
            'progress': progress,
            'date_added': item.date_added,
            'content_type_model': item.content_type.model,
            'media_id': media.id,
            'media_title': media.title,
            'media_poster': tmdb_size(media.poster, 'poster'),
            'media_tmdb_id': media.tmdb_id,
            'media_first_air_date': getattr(media, 'first_air_date', None),
            'avg_rating': getattr(item, 'avg_rating', None),
            'rating_count': getattr(item, 'rating_count', None),
        })
    
    # Similarly for havent_started
    havent_started_for_template = []
    for item in havent_started:
        media = get_safe_media(item)
        if not media:
            continue
            
        havent_started_for_template.append({
            'id': item.id,
            'date_added': item.date_added,
            'content_type_model': item.content_type.model,
            'media_id': media.id,
            'media_title': media.title,
            'media_poster': tmdb_size(media.poster, 'poster'),
            'media_tmdb_id': media.tmdb_id,
            'media_release_date': getattr(media, 'release_date', None),
            'avg_rating': getattr(item, 'avg_rating', None),
            'rating_count': getattr(item, 'rating_count', None),
        })
    
    # Flatten finished shows data
    finished_shows_for_template = []
    for item in finished_shows:
        media = get_safe_media(item)
        if not media:
            continue
            
        finished_shows_for_template.append({
            'id': item.id,
            'date_added': item.date_added,
            'content_type_model': item.content_type.model,
            'media_id': media.id,
            'media_title': media.title,
            'media_poster': tmdb_size(media.poster, 'poster'),
            'media_tmdb_id': media.tmdb_id,
            'media_first_air_date': getattr(media, 'first_air_date', None),
            'avg_rating': getattr(item, 'avg_rating', None),
            'rating_count': getattr(item, 'rating_count', None),
        })
        
    # Flatten games data
    games_for_template = []
    for item in games:
        media = get_safe_media(item)
        if not media:
            continue
            
        games_for_template.append({
            'id': item.id,
            'date_added': item.date_added,
            'content_type_model': item.content_type.model,
            'media_id': media.id,
            'media_title': media.title,
            'media_poster': tmdb_size(media.poster, 'poster'),
            'media_rawg_id': media.rawg_id,
            'media_release_date': getattr(media, 'release_date', None),
            'avg_rating': getattr(item, 'avg_rating', None),
            'rating_count': getattr(item, 'rating_count', None),
        })

    books_for_template = []
    for item in books:
        media = get_safe_media(item)
        if not media:
            continue

        books_for_template.append({
            'id': item.id,
            'date_added': item.date_added,
            'content_type_model': item.content_type.model,
            'media_id': media.id,
            'media_title': media.title,
            'media_cover': media.image_url,
            'media_authors': media.author_names,
            'media_published_date': media.published_date,
            'avg_rating': getattr(item, 'avg_rating', None),
            'rating_count': getattr(item, 'rating_count', None),
        })
    
    # Update your context dictionary to include finished_shows
    context = {
        'continue_watching': continue_watching_for_template,
        'havent_started': havent_started_for_template,
        'finished_shows': finished_shows_for_template,  # Add this line
        'movies': movies_for_template,
        'games': games_for_template,
        'books': books_for_template,
        'genres': genres,
        'countries': countries,
    }
    
    return render(request, 'watchlist_page.html', context)

def add_review_data_to_items(items, current_user):
    """Helper function to add review data to watchlist items."""
    if not items:
        return

    # Group items by content type and object ID
    grouped_items = {}
    for item in items:
        key = (item.content_type_id, item.object_id)
        grouped_items.setdefault(key, []).append(item)

    # Group object IDs by content type so we can use object_id__in instead of
    # building a giant chain of `Q | Q | Q ...` (which kills the PG planner).
    from collections import defaultdict
    ct_to_obj_ids = defaultdict(list)
    for ct_id, obj_id in grouped_items.keys():
        ct_to_obj_ids[ct_id].append(obj_id)

    from tvshows.models import TVShow
    tv_show_content_type_id = ContentType.objects.get_for_model(TVShow).id
    tv_show_ids = ct_to_obj_ids.get(tv_show_content_type_id, [])

    from django.db.models import Q
    review_query = Q()
    for ct_id, obj_ids in ct_to_obj_ids.items():
        review_query |= Q(content_type_id=ct_id, object_id__in=obj_ids)

    # Single query: top-level reviews for everything
    all_reviews = list(Review.objects.filter(review_query).exclude(
        Q(season__isnull=False) | Q(episode_subgroup__isnull=False)
    ).values('content_type_id', 'object_id', 'rating', 'user__username'))

    # For TV shows, also fetch season and episode subgroup reviews
    if tv_show_ids:
        tv_show_season_reviews = list(Review.objects.filter(
            content_type_id=tv_show_content_type_id,
            object_id__in=tv_show_ids
        ).exclude(
            season=None,
            episode_subgroup=None
        ).values('content_type_id', 'object_id', 'rating', 'user__username'))
        all_reviews = all_reviews + tv_show_season_reviews
    
    # Group reviews by content type and object ID for fast lookup
    grouped_reviews = {}
    for review in all_reviews:
        key = (review['content_type_id'], review['object_id'])
        if key not in grouped_reviews:
            grouped_reviews[key] = []
        grouped_reviews[key].append(review)
    
    # Process each item group
    for (ct_id, obj_id), item_group in grouped_items.items():
        # Get reviews for this specific media item from our cache
        other_reviews = grouped_reviews.get((ct_id, obj_id), [])
        
        # Create review data
        review_data = [
            {'username': review['user__username'], 'rating': review['rating']}
            for review in other_reviews
        ]
        
        # Calculate statistics
        avg_rating = None
        rating_count = len(other_reviews)
        if other_reviews:
            avg_rating = round(sum(review['rating'] for review in other_reviews) / rating_count, 1)
        
        
        # Apply to all related items
        for item in item_group:
            item.other_reviews = review_data
            item.avg_rating = avg_rating
            item.rating_count = rating_count


def _continue_watching_up_next(user, show_ids):
    """Next episode, episodes left and minutes left for each in-progress show, in 2 queries.

    Aired regular episodes only (no season 0). The next episode is the first unwatched one
    after the furthest watched episode; if everything after it is watched (a later season
    watched first), it is the first unwatched episode overall.
    """
    from tvshows.models import Episode, WatchedEpisode

    if not show_ids:
        return {}
    episodes = Episode.objects.filter(
        season__show_id__in=show_ids,
        season__season_number__gt=0,
        air_date__isnull=False,
        air_date__lte=timezone.now(),
    ).order_by('season__show_id', 'season__season_number', 'episode_number').values(
        'id', 'title', 'runtime', 'episode_number', 'season__season_number', 'season__show_id'
    )
    watched = set(WatchedEpisode.objects.filter(
        user=user, episode__season__show_id__in=show_ids,
    ).values_list('episode_id', flat=True))

    by_show = {}
    for ep in episodes:
        by_show.setdefault(ep['season__show_id'], []).append(ep)

    result = {}
    for show_id, eps in by_show.items():
        unwatched = [e for e in eps if e['id'] not in watched]
        if not unwatched:
            continue
        seen_idx = [i for i, e in enumerate(eps) if e['id'] in watched]
        after = [e for e in eps[seen_idx[-1] + 1:] if e['id'] not in watched] if seen_idx else []
        nxt = (after or unwatched)[0]
        result[show_id] = {
            'next': {
                'id': nxt['id'],
                'season': nxt['season__season_number'],
                'episode': nxt['episode_number'],
                'title': nxt['title'],
                'runtime': nxt['runtime'],
            },
            'left': len(unwatched),
            'minutes': sum(e['runtime'] or 0 for e in unwatched),
        }
    return result


def _api_watchlist_continue_only(user, tv_ct):
    """Fast path for the discover page: returns only in-progress TV shows.

    Skips movies entirely, only fetches TV shows that have at least one watched
    episode but aren't 100% complete. Avoids the expensive Movie IN-list and the
    cross-content-type review query.
    """
    from tvshows.models import Episode, WatchedEpisode

    tv_watchlist = list(
        Watchlist.objects.filter(user=user, content_type=tv_ct)
        .values('id', 'object_id', 'date_added')
    )
    if not tv_watchlist:
        return JsonResponse({
            'continue_watching': [],
            'havent_started': [],
            'finished_shows': [],
            'movies': [],
        })

    tv_show_ids = [w['object_id'] for w in tv_watchlist]

    total_episodes_map = {
        row['season__show_id']: row['count']
        for row in Episode.objects.filter(
            season__show_id__in=tv_show_ids,
            season__season_number__gt=0,
            air_date__isnull=False,
            air_date__lte=timezone.now(),
        ).values('season__show_id').annotate(count=models.Count('id'))
    }
    watched_rows = {
        row['episode__season__show_id']: row
        for row in WatchedEpisode.objects.filter(
            user=user,
            episode__season__show_id__in=tv_show_ids,
            episode__season__season_number__gt=0,
        ).values('episode__season__show_id').annotate(
            count=models.Count('id'), last_watched=models.Max('watched_date')
        )
    }
    watched_episodes_map = {show_id: row['count'] for show_id, row in watched_rows.items()}

    in_progress_show_ids = []
    progress_map = {}
    for show_id in tv_show_ids:
        watched = watched_episodes_map.get(show_id, 0)
        if watched <= 0:
            continue
        total = total_episodes_map.get(show_id, 0)
        if total <= 0 or watched >= total:
            continue
        in_progress_show_ids.append(show_id)
        progress_map[show_id] = (watched / total) * 100

    if not in_progress_show_ids:
        return JsonResponse({
            'continue_watching': [],
            'havent_started': [],
            'finished_shows': [],
            'movies': [],
        })

    tvshows_by_id = {
        t.id: t for t in TVShow.objects.filter(id__in=in_progress_show_ids).only(
            'id', 'title', 'poster', 'tmdb_id', 'first_air_date'
        )
    }

    review_rows = Review.objects.filter(
        content_type=tv_ct,
        object_id__in=in_progress_show_ids,
        season__isnull=True,
        episode_subgroup__isnull=True,
    ).values('object_id', 'rating')

    rating_agg = {}
    for r in review_rows:
        bucket = rating_agg.setdefault(r['object_id'], [0, 0.0])
        bucket[0] += 1
        bucket[1] += r['rating']

    up_next = _continue_watching_up_next(user, in_progress_show_ids)

    tv_model_label = tv_ct.model
    continue_watching = []
    for entry in tv_watchlist:
        show_id = entry['object_id']
        if show_id not in progress_map:
            continue
        show = tvshows_by_id.get(show_id)
        if not show:
            continue
        count, total_rating = rating_agg.get(show_id, (0, 0.0))
        avg_rating = round(total_rating / count, 1) if count else None
        last_watched = watched_rows[show_id]['last_watched']
        nxt = up_next.get(show_id, {})
        continue_watching.append({
            'item': {
                'id': entry['id'],
                'content_type_model': tv_model_label,
                'media_id': show.id,
                'media_title': show.title,
                'media_poster': tmdb_size(show.poster, 'poster'),
                'media_tmdb_id': show.tmdb_id,
                'date_added': entry['date_added'].isoformat(),
                'media_first_air_date': show.first_air_date.isoformat() if show.first_air_date else None,
                'avg_rating': avg_rating,
                'rating_count': count,
            },
            'progress': progress_map[show_id],
            'last_watched': last_watched.isoformat() if last_watched else None,
            'next_episode': nxt.get('next'),
            'episodes_left': nxt.get('left', 0),
            'minutes_left': nxt.get('minutes', 0),
        })

    # most recently watched first, as in the Stremio catalog
    continue_watching.sort(key=lambda x: x['last_watched'] or '', reverse=True)

    return JsonResponse({
        'continue_watching': continue_watching,
        'havent_started': [],
        'finished_shows': [],
        'movies': [],
    })


@login_required
def api_watchlist(request):
    """API endpoint for filtering watchlist items - optimized for performance."""
    
    user = request.user
    search_query = request.GET.get('search', '')
    genre_id = request.GET.get('genre', '')
    country_id = request.GET.get('country', '')
    sort_by = request.GET.get('sort_by', 'date_added')
    # discover page only consumes `continue_watching` — skip movies entirely in that mode
    continue_only = request.GET.get('continue_watching') in ('1', 'true', 'True')

    tv_ct = ContentType.objects.get_for_model(TVShow)

    if continue_only:
        return _api_watchlist_continue_only(user, tv_ct)

    # Get user's watchlist items
    watchlist_items = user.get_watchlist()
    
    if not watchlist_items:
        return JsonResponse({
            'continue_watching': [],
            'havent_started': [],
            'finished_shows': [],
            'movies': [],
        })
    
    # Get content types
    movie_ct = ContentType.objects.get_for_model(Movie)
    
    # Group items by content type for bulk fetching
    items_by_content_type = {}
    for item in watchlist_items:
        if item.content_type_id not in items_by_content_type:
            items_by_content_type[item.content_type_id] = []
        items_by_content_type[item.content_type_id].append(item)
    
    # Bulk fetch all media objects
    media_objects = {}
    
    # Fetch movies
    if movie_ct.id in items_by_content_type:
        movie_items = items_by_content_type[movie_ct.id]
        movie_ids = [item.object_id for item in movie_items]
        movies_by_id = {
            m.id: m for m in Movie.objects.filter(id__in=movie_ids).only(
                'id', 'title', 'original_title', 'poster', 'tmdb_id', 'release_date'
            )
        }
        for item in movie_items:
            media_objects[(item.content_type_id, item.object_id)] = movies_by_id.get(item.object_id)

    # Fetch TV shows
    if tv_ct.id in items_by_content_type:
        tv_items = items_by_content_type[tv_ct.id]
        tv_ids = [item.object_id for item in tv_items]
        tvshows_by_id = {
            t.id: t for t in TVShow.objects.filter(id__in=tv_ids).only(
                'id', 'title', 'original_title', 'poster', 'tmdb_id', 'first_air_date'
            )
        }
        for item in tv_items:
            media_objects[(item.content_type_id, item.object_id)] = tvshows_by_id.get(item.object_id)
    
    # Apply search filter if provided
    if search_query:
        from django.contrib.postgres.search import SearchVector, SearchQuery, SearchRank
        
        # Get media objects for search
        movie_items = items_by_content_type.get(movie_ct.id, [])
        tv_items = items_by_content_type.get(tv_ct.id, [])
        
        movie_ids = [item.object_id for item in movie_items]
        tv_ids = [item.object_id for item in tv_items]
        
        search_query_obj = SearchQuery(search_query, config='english')
        
        # Search movies with PostgreSQL full-text search
        movie_matches = set()
        if movie_ids:
            movie_matches = set(Movie.objects.filter(id__in=movie_ids).annotate(
                search=SearchVector('title', 'original_title', config='english'),
                rank=SearchRank(SearchVector('title', 'original_title', config='english'), search_query_obj)
            ).filter(search=search_query_obj).values_list('id', flat=True))
            
            # Fallback search if no results
            if not movie_matches:
                movie_matches = set(Movie.objects.filter(
                    id__in=movie_ids
                ).filter(
                    Q(title__icontains=search_query) | 
                    Q(original_title__icontains=search_query)
                ).values_list('id', flat=True))
        
        # Search TV shows with PostgreSQL full-text search
        tv_matches = set()
        if tv_ids:
            tv_matches = set(TVShow.objects.filter(id__in=tv_ids).annotate(
                search=SearchVector('title', 'original_title', config='english'),
                rank=SearchRank(SearchVector('title', 'original_title', config='english'), search_query_obj)
            ).filter(search=search_query_obj).values_list('id', flat=True))
            
            # Fallback search if no results
            if not tv_matches:
                tv_matches = set(TVShow.objects.filter(
                    id__in=tv_ids
                ).filter(
                    Q(title__icontains=search_query) | 
                    Q(original_title__icontains=search_query)
                ).values_list('id', flat=True))
        
        # Filter watchlist items based on search matches
        filtered_items = []
        for item in watchlist_items:
            if item.content_type_id == movie_ct.id and item.object_id in movie_matches:
                filtered_items.append(item)
            elif item.content_type_id == tv_ct.id and item.object_id in tv_matches:
                filtered_items.append(item)
            elif item.content_type_id not in (movie_ct.id, tv_ct.id):
                # Keep other content types
                filtered_items.append(item)
        
        watchlist_items = filtered_items
    
    # Apply genre filter if provided
    if genre_id:
        filtered_items = []
        for item in watchlist_items:
            media = media_objects.get((item.content_type_id, item.object_id))
            if media and hasattr(media, 'genres') and media.genres.filter(id=genre_id).exists():
                filtered_items.append(item)
        watchlist_items = filtered_items
    
    # Apply country filter if provided
    if country_id:
        filtered_items = []
        for item in watchlist_items:
            media = media_objects.get((item.content_type_id, item.object_id))
            if media and hasattr(media, 'countries') and media.countries.filter(id=country_id).exists():
                filtered_items.append(item)
        watchlist_items = filtered_items

    # Add review data to items
    add_review_data_to_items(watchlist_items, user)
    
    # Apply sorting before categorizing
    if sort_by:
        if sort_by == 'date_added':
            watchlist_items = sorted(watchlist_items, key=lambda x: x.date_added, reverse=True)
        elif sort_by == '-date_added':
            watchlist_items = sorted(watchlist_items, key=lambda x: x.date_added)
        elif sort_by == 'title':
            def get_title(item):
                media = media_objects.get((item.content_type_id, item.object_id))
                return media.title.lower() if media else ''
            watchlist_items = sorted(watchlist_items, key=get_title)
        elif sort_by == '-title':
            def get_title(item):
                media = media_objects.get((item.content_type_id, item.object_id))
                return media.title.lower() if media else ''
            watchlist_items = sorted(watchlist_items, key=get_title, reverse=True)
        elif sort_by == 'release_date':
            def get_release_date(item):
                media = media_objects.get((item.content_type_id, item.object_id))
                if not media:
                    return datetime.min
                if hasattr(media, 'release_date') and media.release_date:
                    return media.release_date
                elif hasattr(media, 'first_air_date') and media.first_air_date:
                    return media.first_air_date
                return datetime.min
            watchlist_items = sorted(watchlist_items, key=get_release_date)
        elif sort_by == '-release_date':
            def get_release_date(item):
                media = media_objects.get((item.content_type_id, item.object_id))
                if not media:
                    return datetime.min
                if hasattr(media, 'release_date') and media.release_date:
                    return media.release_date
                elif hasattr(media, 'first_air_date') and media.first_air_date:
                    return media.first_air_date
                return datetime.min
            watchlist_items = sorted(watchlist_items, key=get_release_date, reverse=True)
    
    # Categorize items with bulk-fetched media data
    continue_watching = []
    havent_started = []
    finished_shows = []
    movies = []
    
    # Separate TV shows and movies
    tv_shows_items = []
    
    for item in watchlist_items:
        media = media_objects.get((item.content_type_id, item.object_id))
        if not media:
            continue  # Skip items with missing media
            
        if item.content_type_id == movie_ct.id:
            serialized = serialize_watchlist_item(item, media)
            if serialized:
                movies.append(serialized)
        elif item.content_type_id == tv_ct.id:
            tv_shows_items.append(item)
    
    # If there are TV shows, batch-fetch their watch progress
    if tv_shows_items:
        # Get all TV show IDs
        tv_show_ids = [item.object_id for item in tv_shows_items]
        
        # Get all episodes for these shows that have aired
        from tvshows.models import Episode
        total_episodes = Episode.objects.filter(
            season__show_id__in=tv_show_ids,
            season__season_number__gt=0,
            air_date__isnull=False,
            air_date__lte=timezone.now()
        ).values('season__show_id').annotate(
            count=models.Count('id')
        )
        
        # Get all watched episodes for these shows by this user
        from tvshows.models import WatchedEpisode
        watched_episodes = WatchedEpisode.objects.filter(
            user=user,
            episode__season__show_id__in=tv_show_ids,
            episode__season__season_number__gt=0
        ).values('episode__season__show_id').annotate(
            count=models.Count('id')
        )
        
        # Create mappings for fast lookup
        total_episodes_map = {item['season__show_id']: item['count'] for item in total_episodes}
        watched_episodes_map = {item['episode__season__show_id']: item['count'] for item in watched_episodes}
        
        # Now categorize TV shows with the pre-fetched data
        for item in tv_shows_items:
            media = media_objects.get((item.content_type_id, item.object_id))
            if not media:
                continue
                
            show_id = item.object_id
            total = total_episodes_map.get(show_id, 0)
            watched = watched_episodes_map.get(show_id, 0)
            
            # Calculate progress percentage
            progress = (watched / total * 100) if total > 0 else 0
            
            # Serialize with bulk-fetched media
            serialized = serialize_watchlist_item(item, media)
            if not serialized:
                continue
            
            # Categorize based on progress
            if progress >= 100:
                finished_shows.append(serialized)
            elif progress > 0:
                continue_watching.append({'item': serialized, 'progress': progress})
            else:
                havent_started.append(serialized)
    
    return JsonResponse({
        'continue_watching': continue_watching,
        'havent_started': havent_started,
        'finished_shows': finished_shows,
        'movies': movies,
    })

def serialize_watchlist_item(item, media_obj=None):
    """Helper function to serialize a watchlist item for JSON response."""
    # Use prefetched media object if provided, otherwise fall back to GenericForeignKey
    media = media_obj if media_obj else item.media
    
    if not media:
        return None  # Skip items with no media
    
    result = {
        'id': item.id,
        'content_type_model': item.content_type.model,  # Flattened
        'media_id': media.id,                          # Flattened
        'media_title': media.title,                    # Flattened
        'media_poster': tmdb_size(media.poster, 'poster'),                  # Flattened
        'media_tmdb_id': media.tmdb_id,               # Flattened
        'date_added': item.date_added.isoformat(),
    }
    
    # Add release date if available
    if hasattr(media, 'release_date') and media.release_date:
        result['media_release_date'] = media.release_date.isoformat()  # Flattened
    elif hasattr(media, 'first_air_date') and media.first_air_date:
        result['media_first_air_date'] = media.first_air_date.isoformat()  # Flattened
    
    # Add rating if available
    if hasattr(item, 'avg_rating'):
        result['avg_rating'] = item.avg_rating
        result['rating_count'] = item.rating_count
    
    return result

@require_POST
@login_required
def remove_from_watchlist(request):
    """API endpoint to remove an item from watchlist."""
    try:
        data = json.loads(request.body)
        item_id = data.get('item_id')
        
        if not item_id:
            return JsonResponse({
                'success': False,
                'error': 'Item ID is required'
            }, status=400)
        
        # Find and delete the watchlist item
        try:
            watchlist_item = Watchlist.objects.get(id=item_id, user=request.user)
            watchlist_item.delete()
            return JsonResponse({
                'success': True,
                'message': 'Item removed from watchlist'
            })
            
        except Watchlist.DoesNotExist:
            return JsonResponse({
                'success': False,
                'error': 'Item not found in your watchlist'
            }, status=404)
            
    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'error': 'Invalid JSON in request body'
        }, status=400)

@login_required
def people_detail(request, person_id):
    """
    View for displaying details about a single person and their filmography
    """
    # Get the person object or return 404
    person = get_object_or_404(Person, id=person_id)
    
    # Only consider movie/TV credits — books are handled separately and any other
    # content type (or stale row pointing at a deleted record) should be skipped.
    movie_ct_id = ContentType.objects.get_for_model(Movie).id
    tv_ct_id = ContentType.objects.get_for_model(TVShow).id

    person_credits_qs = MediaPerson.objects.filter(
        person=person,
        content_type_id__in=[movie_ct_id, tv_ct_id],
    ).select_related('content_type')
    
    # Group credits by media and collect media identifiers
    grouped_credits = {}
    media_identifiers = set()

    # Bulk-fetch all related Movie/TVShow rows in two queries instead of one per credit
    movie_object_ids = {c.object_id for c in person_credits_qs if c.content_type_id == movie_ct_id}
    tv_object_ids = {c.object_id for c in person_credits_qs if c.content_type_id == tv_ct_id}
    movies_by_id = {m.id: m for m in Movie.objects.filter(id__in=movie_object_ids)} if movie_object_ids else {}
    tvshows_by_id = {t.id: t for t in TVShow.objects.filter(id__in=tv_object_ids)} if tv_object_ids else {}

    for credit in person_credits_qs:
        if credit.content_type_id == movie_ct_id:
            media = movies_by_id.get(credit.object_id)
        else:
            media = tvshows_by_id.get(credit.object_id)

        if media is None:
            # Stale MediaPerson row pointing at a deleted Movie/TVShow
            continue

        key = (credit.content_type_id, credit.object_id)
        media_identifiers.add(key)

        if key not in grouped_credits:
            grouped_credits[key] = {
                'media': media,
                'roles': set(),
                'characters': set(),
            }

        grouped_credits[key]['roles'].add(credit.role)
        if credit.character_name:
            grouped_credits[key]['characters'].add(credit.character_name)
            
    # Calculate average rating for the person's works (all users)
    average_rating = None
    user_average_rating = None
    if media_identifiers:
        # Build Q objects for filtering reviews
        q_objects = Q()
        for ct_id, obj_id in media_identifiers:
            q_objects |= Q(content_type_id=ct_id, object_id=obj_id)
            
        # Calculate average rating across all users
        rating_data = Review.objects.filter(q_objects).aggregate(Avg('rating'))
        if rating_data['rating__avg'] is not None:
            average_rating = round(rating_data['rating__avg'], 1)

        # Calculate average rating for the current user's reviews
        user_average_rating = None
        user_rating_data = Review.objects.filter(q_objects, user=request.user).aggregate(Avg('rating'))
        if user_rating_data['rating__avg'] is not None:
            user_average_rating = round(user_rating_data['rating__avg'], 1)

    # Convert grouped credits to a list for sorting and template iteration
    combined_credits_list = list(grouped_credits.values())
    
    # Add rating data for each media item
    if combined_credits_list:
        movie_content_type = ContentType.objects.get_for_model(Movie)
        tv_show_content_type = ContentType.objects.get_for_model(TVShow)
        
        # Get user reviews for all media items
        user_reviews = {}
        for review in Review.objects.filter(q_objects, user=request.user):
            key = (review.content_type_id, review.object_id)
            user_reviews[key] = review.rating
            
        # Get average ratings for all media items
        avg_ratings = {}
        rating_counts = {}
        for item in Review.objects.filter(q_objects).values(
            'content_type_id', 'object_id'
        ).annotate(
            avg_rating=models.Avg('rating'),
            count=models.Count('id')
        ):
            key = (item['content_type_id'], item['object_id'])
            avg_ratings[key] = round(item['avg_rating'], 1)
            rating_counts[key] = item['count']
            
        # Add rating data to each credit
        for credit in combined_credits_list:
            media = credit['media']
            if hasattr(media, 'release_date'):  # Movie
                content_type_id = movie_content_type.id
            else:  # TV Show
                content_type_id = tv_show_content_type.id
                
            key = (content_type_id, media.id)
            
            # Add user rating
            credit['user_rating'] = user_reviews.get(key)
            
            # Add average rating
            if key in avg_ratings:
                credit['avg_rating'] = avg_ratings[key]
                credit['rating_count'] = rating_counts[key]
    
    # Sort combined credits by release date (newest first)
    combined_credits_list = sorted(
        combined_credits_list,
        key=lambda x: (
            getattr(x['media'], 'release_date', None) or 
            getattr(x['media'], 'first_air_date', None) or 
            date.min # Fallback for items without a date
        ),
        reverse=True
    )
    
    # Select a random backdrop from the person's filmography
    random_backdrop = None
    backdrop_candidates = []
    
    for credit in combined_credits_list:
        media = credit['media']
        # Check if media has a valid backdrop property
        backdrop = getattr(media, 'backdrop', None)
        if backdrop:
            backdrop_candidates.append(backdrop)
    
    # Choose a random backdrop if available
    if backdrop_candidates:
        random_backdrop = random.choice(backdrop_candidates)

    # Tag existing movie/TV credits with media type
    for credit in combined_credits_list:
        media = credit['media']
        if 'media_type' not in credit:
            credit['media_type'] = 'movie' if hasattr(media, 'release_date') else 'tvshow'

    # Fetch books authored by this person and add to combined credits
    person_books = list(Book.objects.filter(authors=person).order_by('-published_date'))
    if person_books:
        book_ct = ContentType.objects.get_for_model(Book)
        book_ids = [b.id for b in person_books]

        book_user_reviews = {
            r.object_id: r.rating
            for r in Review.objects.filter(
                content_type=book_ct, object_id__in=book_ids, user=request.user
            )
        }

        book_avg_data = {}
        for item in Review.objects.filter(
            content_type=book_ct, object_id__in=book_ids
        ).values('object_id').annotate(avg_r=Avg('rating'), cnt=Count('id')):
            book_avg_data[item['object_id']] = (round(item['avg_r'], 1), item['cnt'])

        for book in person_books:
            book._user_rating = book_user_reviews.get(book.id)
            if book.id in book_avg_data:
                book._avg_rating, book._rating_count = book_avg_data[book.id]
            else:
                book._avg_rating = None
                book._rating_count = 0

    context = {
        'person': person,
        'combined_credits': combined_credits_list,
        'person_books': person_books,
        'average_rating': average_rating,
        'user_average_rating': user_average_rating,
        'random_backdrop': random_backdrop,
    }

    return render(request, 'people_page.html', context)

@login_required
def get_person_tmdb_filmography(request, person_id):
    """
    API endpoint to fetch a person's filmography from TMDB
    Returns both movie and TV show credits
    """
    person = get_object_or_404(Person, pk=person_id)
    
    if not person.tmdb_id:
        return JsonResponse({'error': 'This person does not have a TMDB ID'}, status=400)
    
    try:
        from api.services.movies import MoviesService
        from api.services.tvshows import TVShowsService
        
        movies_service = MoviesService()
        tvshows_service = TVShowsService()
        
        # Fetch movie and TV credits from TMDB
        movie_credits_data = movies_service.get_person_movie_credits(person.tmdb_id)
        tv_credits_data = tvshows_service.get_person_tv_credits(person.tmdb_id)
        
        # Resolve 'in_database' with two set lookups instead of one query per credit
        movie_ids = {
            credit.get('id')
            for key in ('cast', 'crew')
            for credit in (movie_credits_data or {}).get(key, [])
            if credit.get('id')
        }
        tv_ids = {
            credit.get('id')
            for key in ('cast', 'crew')
            for credit in (tv_credits_data or {}).get(key, [])
            if credit.get('id')
        }
        movies_in_db = set(Movie.objects.filter(tmdb_id__in=movie_ids).values_list('tmdb_id', flat=True))
        tv_in_db = set(TVShow.objects.filter(tmdb_id__in=tv_ids).values_list('tmdb_id', flat=True))

        # Process movie credits
        movies = []
        if movie_credits_data and 'cast' in movie_credits_data:
            for movie in movie_credits_data['cast']:
                movies.append({
                    'id': movie.get('id'),
                    'title': movie.get('title', 'Unknown'),
                    'original_title': movie.get('original_title', ''),
                    'release_date': movie.get('release_date', ''),
                    'character': movie.get('character', ''),
                    'poster_path': f"https://image.tmdb.org/t/p/w500{movie['poster_path']}" if movie.get('poster_path') else None,
                    'vote_average': movie.get('vote_average', 0),
                    'role_type': 'Acting',
                    'in_database': movie.get('id') in movies_in_db
                })
        
        if movie_credits_data and 'crew' in movie_credits_data:
            for movie in movie_credits_data['crew']:
                movies.append({
                    'id': movie.get('id'),
                    'title': movie.get('title', 'Unknown'),
                    'original_title': movie.get('original_title', ''),
                    'release_date': movie.get('release_date', ''),
                    'job': movie.get('job', ''),
                    'department': movie.get('department', ''),
                    'poster_path': f"https://image.tmdb.org/t/p/w500{movie['poster_path']}" if movie.get('poster_path') else None,
                    'vote_average': movie.get('vote_average', 0),
                    'role_type': 'Crew',
                    'in_database': movie.get('id') in movies_in_db
                })
        
        # Process TV credits
        tv_shows = []
        if tv_credits_data and 'cast' in tv_credits_data:
            for show in tv_credits_data['cast']:
                tv_shows.append({
                    'id': show.get('id'),
                    'title': show.get('name', 'Unknown'),
                    'original_title': show.get('original_name', ''),
                    'first_air_date': show.get('first_air_date', ''),
                    'character': show.get('character', ''),
                    'episode_count': show.get('episode_count', 0),
                    'poster_path': f"https://image.tmdb.org/t/p/w500{show['poster_path']}" if show.get('poster_path') else None,
                    'vote_average': show.get('vote_average', 0),
                    'role_type': 'Acting',
                    'in_database': show.get('id') in tv_in_db
                })
        
        if tv_credits_data and 'crew' in tv_credits_data:
            for show in tv_credits_data['crew']:
                tv_shows.append({
                    'id': show.get('id'),
                    'title': show.get('name', 'Unknown'),
                    'original_title': show.get('original_name', ''),
                    'first_air_date': show.get('first_air_date', ''),
                    'job': show.get('job', ''),
                    'department': show.get('department', ''),
                    'episode_count': show.get('episode_count', 0),
                    'poster_path': f"https://image.tmdb.org/t/p/w500{show['poster_path']}" if show.get('poster_path') else None,
                    'vote_average': show.get('vote_average', 0),
                    'role_type': 'Crew',
                    'in_database': show.get('id') in tv_in_db
                })
        
        # Sort by date (most recent first)
        movies.sort(key=lambda x: x.get('release_date', ''), reverse=True)
        tv_shows.sort(key=lambda x: x.get('first_air_date', ''), reverse=True)
        
        return JsonResponse({
            'movies': movies,
            'tv_shows': tv_shows
        })
        
    except Exception as e:
        logger.error(f"Error fetching TMDB filmography for person {person_id}: {str(e)}")
        return JsonResponse({'error': f'Failed to fetch filmography: {str(e)}'}, status=500)

@login_required
def country_detail(request, country_id):
    """
    View for displaying all movies and TV shows from a specific country
    with filtering, sorting, and watched status options
    """
    country = get_object_or_404(Country, pk=country_id)
    anime_filter = request.GET.get('anime_filter', 'all')
    view_type = request.GET.get('view_type', 'grid')
    sort_by = request.GET.get('sort_by', 'title')
    sort_order = request.GET.get('sort_order', 'asc')
    watched_status = request.GET.get('watched_status', 'all')
    
    # Get content types for Movie and TVShow models
    movie_content_type = ContentType.objects.get_for_model(Movie)
    tv_show_content_type = ContentType.objects.get_for_model(TVShow)
    
    # Filter movies and TV shows based on anime_filter
    if (anime_filter == 'anime_only'):
        movies = Movie.objects.filter(countries=country, is_anime=True)
        tv_shows = TVShow.objects.filter(countries=country, is_anime=True)
    elif (anime_filter == 'no_anime'):
        movies = Movie.objects.filter(countries=country, is_anime=False)
        tv_shows = TVShow.objects.filter(countries=country, is_anime=False)
    else:  # 'all' is the default
        movies = Movie.objects.filter(countries=country)
        tv_shows = TVShow.objects.filter(countries=country)
    
    # Apply sorting to movies and TV shows
    # Define sort fields based on sort_by parameter
    if sort_by == 'release_date':
        movie_sort_field = 'release_date'
        tv_sort_field = 'first_air_date'
    elif sort_by == 'rating':
        # For rating, we'll sort by the tmdb rating first, then handle user rating later
        movie_sort_field = 'rating'
        tv_sort_field = 'rating'
    elif sort_by == 'user_rating':
        # We'll handle user rating sorting after getting the reviews
        movie_sort_field = 'title'  # Default fallback for initial query
        tv_sort_field = 'title'
    else:  # 'title' is the default
        movie_sort_field = 'title'
        tv_sort_field = 'title'
    
    # Apply sort direction
    if sort_order == 'desc':
        movie_sort_field = f'-{movie_sort_field}'
        tv_sort_field = f'-{tv_sort_field}'
    
    # Sort the querysets (except for user_rating which we'll handle later)
    if sort_by != 'user_rating':
        movies = movies.order_by(movie_sort_field)
        tv_shows = tv_shows.order_by(tv_sort_field)
    else:
        # For user rating, we'll sort after getting the reviews
        movies = movies.order_by('title')  # Default order first
        tv_shows = tv_shows.order_by('title')
      # Handle user rating sorting if selected (before filtering to preserve QuerySet)
    if sort_by == 'user_rating':
        # Get user's reviews first
        user_movie_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movies.values_list('id', flat=True)
            )
        }
        
        user_tv_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=tv_show_content_type,
                object_id__in=tv_shows.values_list('id', flat=True)
            )
        }
        
        # Convert querysets to lists for custom sorting
        movies_list = list(movies)
        tv_shows_list = list(tv_shows)
        
        # Annotate with user ratings first
        for movie in movies_list:
            movie.user_rating = user_movie_reviews.get(movie.id)
        for tv_show in tv_shows_list:
            tv_show.user_rating = user_tv_reviews.get(tv_show.id)
        
        # Sort by user rating (None values go to the end)
        movies_list.sort(
            key=lambda x: (x.user_rating is None, x.user_rating or 0),
            reverse=(sort_order == 'desc')
        )
        tv_shows_list.sort(
            key=lambda x: (x.user_rating is None, x.user_rating or 0),
            reverse=(sort_order == 'desc')
        )
        
        # Replace the querysets with sorted lists
        movies = movies_list
        tv_shows = tv_shows_list
      # Handle user rating sorting if selected (before filtering to preserve QuerySet)
    if sort_by == 'user_rating':
        # Get user's reviews first
        user_movie_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movies.values_list('id', flat=True)
            )
        }
        
        user_tv_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=tv_show_content_type,
                object_id__in=tv_shows.values_list('id', flat=True)
            )
        }
        
        # Convert querysets to lists for custom sorting
        movies_list = list(movies)
        tv_shows_list = list(tv_shows)
        
        # Annotate with user ratings first
        for movie in movies_list:
            movie.user_rating = user_movie_reviews.get(movie.id)
        for tv_show in tv_shows_list:
            tv_show.user_rating = user_tv_reviews.get(tv_show.id)
        
        # Sort by user rating (None values go to the end)
        movies_list.sort(
            key=lambda x: (x.user_rating is None, x.user_rating or 0),
            reverse=(sort_order == 'desc')
        )
        tv_shows_list.sort(
            key=lambda x: (x.user_rating is None, x.user_rating or 0),
            reverse=(sort_order == 'desc')
        )
        
        # Replace the querysets with sorted lists
        movies = movies_list
        tv_shows = tv_shows_list
    
    # Apply watched status filter
    if watched_status != 'all':
        if watched_status == 'watched':
            # For movies: filter to only movies the user has reviewed
            user_reviewed_movies = set(Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movies.values_list('id', flat=True) if hasattr(movies, 'values_list') else [m.id for m in movies]
            ).values_list('object_id', flat=True))
            
            if hasattr(movies, 'filter'):  # QuerySet
                movies = movies.filter(id__in=user_reviewed_movies)
            else:  # List (from user_rating sorting)
                movies = [m for m in movies if m.id in user_reviewed_movies]
            
            # For TV shows: filter to only shows where user has watched at least one episode
            from tvshows.models import WatchedEpisode
            user_watched_shows = set(WatchedEpisode.objects.filter(
                user=request.user,
                episode__season__show_id__in=tv_shows.values_list('id', flat=True) if hasattr(tv_shows, 'values_list') else [s.id for s in tv_shows]
            ).values_list('episode__season__show_id', flat=True))
            
            if hasattr(tv_shows, 'filter'):  # QuerySet
                tv_shows = tv_shows.filter(id__in=user_watched_shows)
            else:  # List (from user_rating sorting)
                tv_shows = [s for s in tv_shows if s.id in user_watched_shows]
                
        elif watched_status == 'not_watched':
            # For movies: filter to only movies the user has NOT reviewed
            user_reviewed_movies = set(Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movies.values_list('id', flat=True) if hasattr(movies, 'values_list') else [m.id for m in movies]
            ).values_list('object_id', flat=True))
            
            if hasattr(movies, 'exclude'):  # QuerySet
                movies = movies.exclude(id__in=user_reviewed_movies)
            else:  # List (from user_rating sorting)
                movies = [m for m in movies if m.id not in user_reviewed_movies]
            
            # For TV shows: filter to only shows where user has NOT watched any episodes
            from tvshows.models import WatchedEpisode
            user_watched_shows = set(WatchedEpisode.objects.filter(
                user=request.user,
                episode__season__show_id__in=tv_shows.values_list('id', flat=True) if hasattr(tv_shows, 'values_list') else [s.id for s in tv_shows]
            ).values_list('episode__season__show_id', flat=True))
            
            if hasattr(tv_shows, 'exclude'):  # QuerySet
                tv_shows = tv_shows.exclude(id__in=user_watched_shows)
            else:  # List (from user_rating sorting)
                tv_shows = [s for s in tv_shows if s.id not in user_watched_shows]
    
    # Get user's reviews and average ratings AFTER filtering (to handle both QuerySets and lists)
    # Extract IDs from either QuerySet or list
    if hasattr(movies, 'values_list'):  # QuerySet
        movie_ids = list(movies.values_list('id', flat=True))
    else:  # List
        movie_ids = [m.id for m in movies]
        
    if hasattr(tv_shows, 'values_list'):  # QuerySet
        tv_show_ids = list(tv_shows.values_list('id', flat=True))
    else:  # List
        tv_show_ids = [s.id for s in tv_shows]
    
    # Get user's reviews for movies in this country
    user_movie_reviews = {}
    if movie_ids:
        user_movie_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=movie_content_type,
                object_id__in=movie_ids
            )
        }
    
    # Get average movie ratings across the platform
    avg_movie_ratings = {}
    movie_rating_counts = {}
    if movie_ids:
        for item in Review.objects.filter(
            content_type=movie_content_type,
            object_id__in=movie_ids
        ).values('object_id').annotate(
            avg_rating=models.Avg('rating'),
            count=models.Count('id')
        ):
            avg_movie_ratings[item['object_id']] = round(item['avg_rating'], 1)
            movie_rating_counts[item['object_id']] = item['count']
    
    # Get user's reviews for TV shows in this country
    user_tv_reviews = {}
    if tv_show_ids:
        user_tv_reviews = {
            review.object_id: review.rating 
            for review in Review.objects.filter(
                user=request.user,
                content_type=tv_show_content_type,
                object_id__in=tv_show_ids
            )
        }
    
    # Get average TV show ratings across the platform
    avg_tv_ratings = {}
    tv_rating_counts = {}
    if tv_show_ids:
        for item in Review.objects.filter(
            content_type=tv_show_content_type,
            object_id__in=tv_show_ids
        ).values('object_id').annotate(
            avg_rating=models.Avg('rating'),
            count=models.Count('id')
        ):
            avg_tv_ratings[item['object_id']] = round(item['avg_rating'], 1)
            tv_rating_counts[item['object_id']] = item['count']
    
    # Annotate movies with user ratings and average ratings
    for movie in movies:
        # Don't override if already set from user_rating sorting
        if not hasattr(movie, 'user_rating'):
            movie.user_rating = user_movie_reviews.get(movie.id)
        if movie.id in avg_movie_ratings:
            movie.avg_rating = avg_movie_ratings[movie.id]
            movie.rating_count = movie_rating_counts[movie.id]
    
    # Annotate TV shows with user ratings and average ratings
    for tv_show in tv_shows:
        # Don't override if already set from user_rating sorting
        if not hasattr(tv_show, 'user_rating'):
            tv_show.user_rating = user_tv_reviews.get(tv_show.id)
        if tv_show.id in avg_tv_ratings:
            tv_show.avg_rating = avg_tv_ratings[tv_show.id]
            tv_show.rating_count = tv_rating_counts[tv_show.id]
    
    return render(request, 'country_detail.html', {
        'country': country,
        'movies': movies,
        'tv_shows': tv_shows,
        'anime_filter': anime_filter,
        'view_type': view_type,
        'sort_by': sort_by,
        'sort_order': sort_order,
        'watched_status': watched_status,
    })

@login_required
def recent_reviews(request):
    """
    Returns recent reviews across all content types as JSON
    """
    # Fetch 10 most recent reviews; prefetch the generic `media` relation so each
    # review doesn't trigger its own lookup (one query per content type instead).
    reviews = (
        Review.objects
        .select_related('user', 'content_type', 'season', 'episode_subgroup')
        .prefetch_related('media')
        .order_by('-date_added')[:10]
    )
    
    # Format data for frontend
    review_data = []
    for review in reviews:
        # Get the content object that was reviewed
        content_object = review.media
        
        # Determine content type and title
        if isinstance(content_object, Movie):
            content_type = "Movie"
            title = content_object.title
        elif isinstance(content_object, TVShow):
            content_type = "TV Show"
            title = content_object.title
            if review.season:
                title += f" - Season {review.season.season_number}"
            elif review.episode_subgroup:
                title += f" - {review.episode_subgroup.name}"
        else:
            # Default fallback
            content_type = review.content_type.model.capitalize()
            title = getattr(content_object, 'title', 'Unknown')
        
        # Build review data object
        review_data.append({
            'username': review.user.username,
            'content': review.review_text[:100] + '...' if review.review_text and len(review.review_text) > 100 else review.review_text,
            'title': title,
            'rating': review.rating,
            'content_type': content_type,
            'created_at': review.date_added.strftime('%Y-%m-%d %H:%M')
        })
    return JsonResponse(review_data, safe=False)

_ACTIVITY_MEDIA_FILTERS = {
    'movies': 'Movie',
    'tvshows': 'TV Show',
    'books': 'Book',
    'games': 'Game',
}
_ACTIVITY_KIND_FILTERS = ('reviews', 'watched', 'watchlist')


def _parse_positive_int(value, default, maximum=None):
    """Parse a query param as a positive int, falling back to the default."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    if parsed < 1:
        return default
    if maximum is not None:
        parsed = min(parsed, maximum)
    return parsed


def _parse_activity_filters(params):
    """
    Read the `media` and `kind` filter axes. The legacy single `filter` param
    is mapped onto whichever axis it belongs to.
    """
    media = params.get('media', 'all').lower()
    kind = params.get('kind', 'all').lower()
    legacy = params.get('filter', 'all').lower()
    if legacy in _ACTIVITY_MEDIA_FILTERS and media == 'all':
        media = legacy
    elif legacy in _ACTIVITY_KIND_FILTERS and kind == 'all':
        kind = legacy
    if media not in _ACTIVITY_MEDIA_FILTERS:
        media = 'all'
    if kind not in _ACTIVITY_KIND_FILTERS:
        kind = 'all'
    return media, kind


@login_required
def recent_activity(request):
    """
    Community activity feed for the Discover page, filterable by media type
    and activity kind. Bursts of low-signal activity are collapsed into bundles.
    """
    page = _parse_positive_int(request.GET.get('page'), 1)
    limit = _parse_positive_int(request.GET.get('limit'), 15, maximum=20)
    media, kind = _parse_activity_filters(request.GET)
    offset = (page - 1) * limit

    # Fetch through the requested page plus a look-ahead page. Streams use a
    # stable baseline so bundles and totals do not shift during pagination.
    requested_window = (offset + limit + 1) * 3
    is_filtered = media != 'all' or kind != 'all'
    fetch_limit = max(requested_window, 250 if is_filtered else 100)

    try:
        # Get content types once at the beginning
        content_types = _get_content_types()

        activities_data = _fetch_activities_efficiently(
            fetch_limit, content_types, media, kind
        )

        # Process and group activities
        grouped_activities = _process_and_group_activities(activities_data, content_types)

        if media in _ACTIVITY_MEDIA_FILTERS:
            content_type = _ACTIVITY_MEDIA_FILTERS[media]
            grouped_activities = [
                activity for activity in grouped_activities
                if activity['content_type'] == content_type
            ]
        if kind == 'reviews':
            grouped_activities = [
                activity for activity in grouped_activities
                if 'rating' in activity
            ]
        elif kind == 'watched':
            grouped_activities = [
                activity for activity in grouped_activities
                if 'watched' in activity.get('action', '')
            ]
        elif kind == 'watchlist':
            grouped_activities = [
                activity for activity in grouped_activities
                if 'watchlist' in activity.get('action', '')
            ]

        grouped_activities = _merge_episode_reviews(grouped_activities)
        grouped_activities = _collapse_activity_bursts(grouped_activities)

        # Apply pagination
        total_count = len(grouped_activities)
        paginated_results = grouped_activities[offset:offset + limit]

        _annotate_activities_for_viewer(paginated_results, request.user, content_types)
        _serialize_activity_dates(paginated_results)

        # Optimize poster URLs for better performance
        _optimize_poster_urls(paginated_results)

        return JsonResponse({
            'results': paginated_results,
            'pagination': {
                'page': page,
                'limit': limit,
                'total': total_count,
                'has_more': (offset + limit) < total_count
            }
        })
        
    except Exception as e:
        logger.error(f"Error in recent_activity: {str(e)}")
        return JsonResponse({'error': 'Internal server error'}, status=500)


def _get_content_types():
    """Cache content types to avoid repeated queries."""
    from movies.models import Movie
    from tvshows.models import TVShow
    from games.models import Game
    from books.models import Book
    
    return {
        'movie': ContentType.objects.get_for_model(Movie),
        'tvshow': ContentType.objects.get_for_model(TVShow),
        'game': ContentType.objects.get_for_model(Game),
        'book': ContentType.objects.get_for_model(Book),
    }


# Fields needed by the activity processors. Keeping these tight avoids pulling
# heavy TextField columns like `description` for every row.
_REVIEW_ONLY_FIELDS = (
    'id', 'rating', 'review_text', 'date_added',
    'content_type_id', 'object_id',
    'user__username',
    'season__id', 'season__title', 'season__poster',
    'episode_subgroup__id', 'episode_subgroup__name',
    'content_type__id', 'content_type__model',
)
_WATCHLIST_ONLY_FIELDS = (
    'id', 'date_added', 'content_type_id', 'object_id',
    'user__username',
    'content_type__id', 'content_type__model',
)
_MOVIE_NEW_ONLY_FIELDS = (
    'id', 'title', 'original_title', 'poster', 'tmdb_id', 'date_added',
    'added_by__username',
)
_TVSHOW_ONLY_FIELDS = (
    'id', 'title', 'original_title', 'poster', 'tmdb_id', 'first_air_date',
)
_TVSHOW_NEW_ONLY_FIELDS = (
    'id', 'title', 'original_title', 'poster', 'tmdb_id', 'date_added',
    'added_by__username',
)
_GAME_NEW_ONLY_FIELDS = (
    'id', 'title', 'original_title', 'poster', 'rawg_id', 'date_added',
    'added_by__username',
)
_BOOK_NEW_ONLY_FIELDS = (
    'id', 'title', 'original_title', 'image_url', 'date_added',
    'added_by__username',
)
_WATCHED_EPISODE_ONLY_FIELDS = (
    'id', 'watched_date',
    'user__username',
    'episode__id', 'episode__episode_number',
    'episode__season__id', 'episode__season__poster', 'episode__season__season_number',
    'episode__season__show__id', 'episode__season__show__title',
    'episode__season__show__original_title', 'episode__season__show__poster',
    'episode__season__show__tmdb_id',
)


def _fetch_activities_efficiently(fetch_limit, content_types, media='all', kind='all'):
    """
    Fetch only the activity streams relevant to the requested media/kind filters.

    "Added to database" rows include titles imported automatically (added_by is
    empty, shown as "System"). When a person adds a title and also watchlists or
    reviews it, grouping folds the add into that entry so it isn't shown twice.
    """
    from custom_auth.models import Review, Watchlist
    from movies.models import Movie
    from tvshows.models import TVShow, WatchedEpisode
    from games.models import Game
    from books.models import Book

    reviews = Review.objects.select_related(
        'user', 'content_type', 'season', 'episode_subgroup'
    ).only(*_REVIEW_ONLY_FIELDS).order_by('-date_added')

    watchlist_items = Watchlist.objects.select_related(
        'user', 'content_type'
    ).only(*_WATCHLIST_ONLY_FIELDS).order_by('-date_added')

    watched_episodes = WatchedEpisode.objects.select_related(
        'user', 'episode__season__show'
    ).only(*_WATCHED_EPISODE_ONLY_FIELDS).order_by('-watched_date')

    new_content = {
        'movie': Movie.objects.select_related('added_by').only(*_MOVIE_NEW_ONLY_FIELDS),
        'tvshow': TVShow.objects.select_related('added_by').only(*_TVSHOW_NEW_ONLY_FIELDS),
        'game': Game.objects.select_related('added_by').only(*_GAME_NEW_ONLY_FIELDS),
        'book': Book.objects.select_related('added_by').only(*_BOOK_NEW_ONLY_FIELDS),
    }
    new_content = {key: qs.order_by('-date_added') for key, qs in new_content.items()}

    media_keys = {
        'movies': 'movie',
        'tvshows': 'tvshow',
        'games': 'game',
        'books': 'book',
    }
    if media in media_keys:
        media_key = media_keys[media]
        content_type = content_types[media_key]
        reviews = reviews.filter(content_type_id=content_type.id)
        watchlist_items = watchlist_items.filter(content_type_id=content_type.id)
        if media_key != 'tvshow':
            watched_episodes = watched_episodes.none()
        new_content = {
            key: (qs if key == media_key else qs.none()) for key, qs in new_content.items()
        }

    if kind != 'all':
        # The kind filters (reviews / watched / watchlist) never include additions
        new_content = {key: qs.none() for key, qs in new_content.items()}
    if kind == 'reviews':
        watchlist_items = watchlist_items.none()
        watched_episodes = watched_episodes.none()
    elif kind == 'watched':
        reviews = reviews.none()
        watchlist_items = watchlist_items.none()
    elif kind == 'watchlist':
        reviews = reviews.none()
        watched_episodes = watched_episodes.none()

    return {
        'reviews': reviews[:fetch_limit],
        'watchlist_items': watchlist_items[:fetch_limit],
        'movies': new_content['movie'][:fetch_limit],
        'tvshows': new_content['tvshow'][:fetch_limit],
        'games': new_content['game'][:fetch_limit],
        'books': new_content['book'][:fetch_limit],
        'watched_episodes': watched_episodes[:fetch_limit * 2]
    }


def _fetch_user_activities(fetch_limit, content_types, user):
    """
    Fetch activities for a specific user using optimized queries.
    Similar to _fetch_activities_efficiently but filtered by user.
    """
    from custom_auth.models import Review, Watchlist
    from movies.models import Movie
    from tvshows.models import TVShow, WatchedEpisode
    from games.models import Game
    from books.models import Book

    reviews = Review.objects.filter(user=user).select_related(
        'user', 'content_type', 'season', 'episode_subgroup'
    ).only(*_REVIEW_ONLY_FIELDS).order_by('-date_added')[:fetch_limit]

    watchlist_items = Watchlist.objects.filter(user=user).select_related(
        'user', 'content_type'
    ).only(*_WATCHLIST_ONLY_FIELDS).order_by('-date_added')[:fetch_limit]

    movies = Movie.objects.filter(added_by=user).select_related('added_by').only(
        *_MOVIE_NEW_ONLY_FIELDS
    ).order_by('-date_added')[:fetch_limit]

    tvshows = TVShow.objects.filter(added_by=user).select_related('added_by').only(
        *_TVSHOW_NEW_ONLY_FIELDS
    ).order_by('-date_added')[:fetch_limit]

    games = Game.objects.filter(added_by=user).select_related('added_by').only(
        *_GAME_NEW_ONLY_FIELDS
    ).order_by('-date_added')[:fetch_limit]

    books = Book.objects.filter(added_by=user).select_related('added_by').only(
        *_BOOK_NEW_ONLY_FIELDS
    ).order_by('-date_added')[:fetch_limit]

    watched_episodes = WatchedEpisode.objects.filter(user=user).select_related(
        'user', 'episode__season__show'
    ).only(*_WATCHED_EPISODE_ONLY_FIELDS).order_by('-watched_date')[:fetch_limit * 2]

    return {
        'reviews': reviews,
        'watchlist_items': watchlist_items,
        'movies': movies,
        'tvshows': tvshows,
        'games': games,
        'books': books,
        'watched_episodes': watched_episodes
    }


def user_recent_activity(request, username):
    """
    Returns recent activity for a specific user, same format as recent_activity.
    """
    target_user = get_object_or_404(CustomUser, username=username)

    page = _parse_positive_int(request.GET.get('page'), 1)
    limit = _parse_positive_int(request.GET.get('limit'), 15, maximum=50)
    offset = (page - 1) * limit
    fetch_limit = limit * 3

    try:
        content_types = _get_content_types()
        activities_data = _fetch_user_activities(fetch_limit, content_types, target_user)
        grouped_activities = _process_and_group_activities(activities_data, content_types)

        total_count = len(grouped_activities)
        paginated_results = grouped_activities[offset:offset + limit]
        _serialize_activity_dates(paginated_results)
        _optimize_poster_urls(paginated_results)

        return JsonResponse({
            'results': paginated_results,
            'pagination': {
                'page': page,
                'limit': limit,
                'total': total_count,
                'has_more': (offset + limit) < total_count
            }
        })

    except Exception as e:
        logger.error(f"Error in user_recent_activity for {username}: {str(e)}")
        return JsonResponse({'error': 'Internal server error'}, status=500)


def _get_media_objects_bulk(activities_data, content_types):
    """
    Efficiently fetch all required media objects in bulk.
    """
    from movies.models import Movie
    from tvshows.models import TVShow
    from games.models import Game
    
    # Collect all required media IDs
    movie_ids = set()
    tvshow_ids = set()
    game_ids = set()
    book_ids = set()
    
    # From reviews
    for review in activities_data['reviews']:
        if review.content_type_id == content_types['movie'].id:
            movie_ids.add(review.object_id)
        elif review.content_type_id == content_types['tvshow'].id:
            tvshow_ids.add(review.object_id)
        elif review.content_type_id == content_types['game'].id:
            game_ids.add(review.object_id)
        elif review.content_type_id == content_types['book'].id:
            book_ids.add(review.object_id)
    
    # From watchlist items
    for item in activities_data['watchlist_items']:
        if item.content_type_id == content_types['movie'].id:
            movie_ids.add(item.object_id)
        elif item.content_type_id == content_types['tvshow'].id:
            tvshow_ids.add(item.object_id)
        elif item.content_type_id == content_types['game'].id:
            game_ids.add(item.object_id)
        elif item.content_type_id == content_types['book'].id:
            book_ids.add(item.object_id)
    
    # From watched episodes
    for episode in activities_data['watched_episodes']:
        tvshow_ids.add(episode.episode.season.show.id)
    
    # Bulk fetch media objects
    movies_by_id = {}
    tvshows_by_id = {}
    games_by_id = {}
    books_by_id = {}
    
    if movie_ids:
        movies_by_id = {
            m.id: m for m in Movie.objects.filter(id__in=movie_ids).only(
                'id', 'title', 'original_title', 'poster', 'tmdb_id'
            )
        }
    
    if tvshow_ids:
        tvshows_by_id = {
            t.id: t for t in TVShow.objects.filter(id__in=tvshow_ids).only(
                'id', 'title', 'original_title', 'poster', 'tmdb_id', 'first_air_date'
            )
        }
    
    if game_ids:
        games_by_id = {
            g.id: g for g in Game.objects.filter(id__in=game_ids).only(
                'id', 'title', 'original_title', 'poster', 'rawg_id'
            )
        }
    
    if book_ids:
        from books.models import Book
        books_by_id = {
            b.id: b for b in Book.objects.filter(id__in=book_ids).only(
                'id', 'title', 'original_title', 'image_url'
            )
        }
    
    return movies_by_id, tvshows_by_id, games_by_id, books_by_id


def _process_and_group_activities(activities_data, content_types):
    """
    Process activities and group them efficiently.
    """
    # Get media objects in bulk
    movies_by_id, tvshows_by_id, games_by_id, books_by_id = _get_media_objects_bulk(activities_data, content_types)
    
    # Process each activity type
    all_activities = []
    
    # Process watched episodes (group by day/user/show first)
    episode_activities = _process_watched_episodes(
        activities_data['watched_episodes'], tvshows_by_id
    )
    all_activities.extend(episode_activities)
    
    # Process reviews
    review_activities = _process_reviews(
        activities_data['reviews'], movies_by_id, tvshows_by_id, games_by_id, content_types,
        books_by_id=books_by_id
    )
    all_activities.extend(review_activities)
    
    # Process watchlist items
    watchlist_activities = _process_watchlist_items(
        activities_data['watchlist_items'], movies_by_id, tvshows_by_id, games_by_id, content_types,
        books_by_id=books_by_id
    )
    all_activities.extend(watchlist_activities)
    
    # Process new movies
    movie_activities = _process_new_movies(activities_data['movies'])
    all_activities.extend(movie_activities)
    
    # Process new TV shows
    all_activities.extend(_process_new_tvshows(activities_data.get('tvshows', [])))
    
    # Process new games
    game_activities = _process_new_games(activities_data['games'])
    all_activities.extend(game_activities)
    
    # Process new books
    book_activities = _process_new_books(activities_data.get('books', []))
    all_activities.extend(book_activities)
    
    # Sort by date and group by timestamp/media
    all_activities.sort(key=lambda x: x['date'], reverse=True)
    
    return _group_activities_by_timestamp_and_media(all_activities)


def _process_watched_episodes(watched_episodes, tvshows_by_id):
    """Group and process watched episodes efficiently."""
    # Group episodes by day, TV show, and user
    episode_groups = defaultdict(list)
    
    for episode in watched_episodes:
        if not hasattr(episode.episode, 'season') or not hasattr(episode.episode.season, 'show'):
            continue
            
        day_key = episode.watched_date.strftime('%Y-%m-%d')
        show_id = episode.episode.season.show.id
        user_id = episode.user.id
        group_key = (day_key, show_id, user_id)
        episode_groups[group_key].append(episode)
    
    activities = []
    for (day_key, show_id, user_id), episodes in episode_groups.items():
        if not episodes:
            continue
            
        # Sort episodes by watched_date and get the most recent
        episodes.sort(key=lambda e: e.watched_date, reverse=True)
        most_recent = episodes[0]
        
        tv_show = tvshows_by_id.get(show_id)
        if not tv_show:
            continue
        
        # Create activity data
        local_timestamp = timezone.localtime(most_recent.watched_date)
        timestamp_key = local_timestamp.strftime('%Y-%m-%d %H:%M')
        episode_count = len(episodes)
        
        # Use season poster if available, fall back to show poster
        season_poster = getattr(most_recent.episode.season, 'poster', None)
        poster = season_poster or tv_show.poster
        
        activities.append({
            'type': 'watched_episodes',
            'username': most_recent.user.username,
            'title': _format_title(tv_show),
            'content_type': 'TV Show',
            'date': most_recent.watched_date,
            'timestamp': timestamp_key,
            'timestamp_key': timestamp_key,
            'media_id': tv_show.id,
            'action': f'watched {episode_count} episode{"s" if episode_count > 1 else ""}',
            'poster_path': poster,
            'tmdb_id': tv_show.tmdb_id,
            'episode_count': episode_count,
            'episode_label': _format_episode_label(episodes),
        })
    
    return activities


def _format_episode_label(watched_episodes):
    """
    Summarise watched episodes as compact ranges, e.g. "S2 E3–E5" or
    "S1 E9–E10, S2 E1–E2". Non-consecutive runs in a season are comma-joined.
    """
    by_season = defaultdict(set)
    for watched in watched_episodes:
        episode = watched.episode
        season_number = getattr(episode.season, 'season_number', None)
        episode_number = getattr(episode, 'episode_number', None)
        if season_number is None or episode_number is None:
            continue
        by_season[season_number].add(episode_number)

    segments = []
    for season_number in sorted(by_season):
        numbers = sorted(by_season[season_number])
        runs = []
        start = prev = numbers[0]
        for number in numbers[1:]:
            if number == prev + 1:
                prev = number
                continue
            runs.append((start, prev))
            start = prev = number
        runs.append((start, prev))

        run_labels = [
            f"E{a}" if a == b else f"E{a}–E{b}"
            for a, b in runs
        ]
        segments.append(f"S{season_number} " + ", ".join(run_labels))

    if len(segments) > 3:
        return ", ".join(segments[:2]) + f" +{len(segments) - 2} more"
    return ", ".join(segments)


def _process_reviews(reviews, movies_by_id, tvshows_by_id, games_by_id, content_types, books_by_id=None):
    """Process review activities efficiently."""
    if books_by_id is None:
        books_by_id = {}
    activities = []
    
    for review in reviews:
        # Get content object efficiently
        content_object = None
        if review.content_type_id == content_types['movie'].id:
            content_object = movies_by_id.get(review.object_id)
            content_type = "Movie"
        elif review.content_type_id == content_types['tvshow'].id:
            content_object = tvshows_by_id.get(review.object_id)
            content_type = "TV Show"
        elif review.content_type_id == content_types['game'].id:
            content_object = games_by_id.get(review.object_id)
            content_type = "Game"
        elif review.content_type_id == content_types['book'].id:
            content_object = books_by_id.get(review.object_id)
            content_type = "Book"
        else:
            # Fallback for other content types
            content_object = review.media
            content_type = review.content_type.model.capitalize()
        
        if not content_object:
            continue
        
        # Format title
        title = _format_title(content_object)
        if hasattr(content_object, 'first_air_date'):  # TV Show
            if review.season:
                title += f" - {review.season.title}"
            elif review.episode_subgroup:
                title += f" - {review.episode_subgroup.name}"
        
        # For TV show reviews with a specific season, use the season poster
        if hasattr(content_object, 'first_air_date') and review.season:
            poster = getattr(review.season, 'poster', None) or getattr(content_object, 'poster', None)
        elif content_type == "Book":
            poster = getattr(content_object, 'image_url', None)
        else:
            poster = getattr(content_object, 'poster', None)
        
        # Create timestamp
        local_timestamp = timezone.localtime(review.date_added)
        timestamp_key = local_timestamp.strftime('%Y-%m-%d %H:%M')
        
        activities.append({
            'type': 'review',
            'username': review.user.username,
            'content': review.review_text or '',
            'title': title,
            'rating': review.rating,
            'content_type': content_type,
            'date': review.date_added,
            'timestamp': timestamp_key,
            'timestamp_key': timestamp_key,
            'media_id': content_object.id,
            'poster_path': poster,
            'tmdb_id': getattr(content_object, 'tmdb_id', None),
            'rawg_id': getattr(content_object, 'rawg_id', None)
        })
    
    return activities


def _process_watchlist_items(watchlist_items, movies_by_id, tvshows_by_id, games_by_id, content_types, books_by_id=None):
    """Process watchlist activities efficiently."""
    if books_by_id is None:
        books_by_id = {}
    activities = []
    
    for item in watchlist_items:
        # Get content object efficiently
        content_object = None
        if item.content_type_id == content_types['movie'].id:
            content_object = movies_by_id.get(item.object_id)
            content_type = "Movie"
        elif item.content_type_id == content_types['tvshow'].id:
            content_object = tvshows_by_id.get(item.object_id)
            content_type = "TV Show"
        elif item.content_type_id == content_types['game'].id:
            content_object = games_by_id.get(item.object_id)
            content_type = "Game"
        elif item.content_type_id == content_types['book'].id:
            content_object = books_by_id.get(item.object_id)
            content_type = "Book"
        else:
            content_object = item.media
            content_type = item.content_type.model.capitalize()
        
        if not content_object:
            continue
        
        # Create timestamp
        local_timestamp = timezone.localtime(item.date_added)
        timestamp_key = local_timestamp.strftime('%Y-%m-%d %H:%M')
        
        # Books use image_url instead of poster
        if content_type == "Book":
            poster = getattr(content_object, 'image_url', None)
        else:
            poster = getattr(content_object, 'poster', None)
        
        activities.append({
            'type': 'watchlist',
            'username': item.user.username,
            'title': _format_title(content_object),
            'content_type': content_type,
            'date': item.date_added,
            'timestamp': timestamp_key,
            'timestamp_key': timestamp_key,
            'media_id': content_object.id,
            'action': 'added to watchlist',
            'poster_path': poster,
            'tmdb_id': getattr(content_object, 'tmdb_id', None),
            'rawg_id': getattr(content_object, 'rawg_id', None)
        })
    
    return activities


def _new_content_activity(media_object, content_type, poster, tmdb_id=None, rawg_id=None):
    """One "added to database" activity. Titles imported automatically have no
    added_by and are attributed to "System"."""
    local_timestamp = timezone.localtime(media_object.date_added)
    timestamp_key = local_timestamp.strftime('%Y-%m-%d %H:%M')
    added_by = media_object.added_by
    return {
        'type': 'new_content',
        'username': added_by.username if added_by else 'System',
        'is_system': added_by is None,
        'title': _format_title(media_object),
        'content_type': content_type,
        'date': media_object.date_added,
        'timestamp': timestamp_key,
        'timestamp_key': timestamp_key,
        'media_id': media_object.id,
        'action': 'added to database',
        'poster_path': poster,
        'tmdb_id': tmdb_id,
        'rawg_id': rawg_id,
    }


def _process_new_books(books):
    """Process new book activities efficiently."""
    return [_new_content_activity(book, 'Book', book.image_url) for book in books]


def _process_new_movies(movies):
    """Process new movie activities efficiently."""
    return [
        _new_content_activity(movie, 'Movie', movie.poster, tmdb_id=movie.tmdb_id)
        for movie in movies
    ]


def _process_new_tvshows(tvshows):
    """Process new TV show activities efficiently."""
    return [
        _new_content_activity(show, 'TV Show', show.poster, tmdb_id=show.tmdb_id)
        for show in tvshows
    ]


def _process_new_games(games):
    """Process new game activities efficiently."""
    return [
        _new_content_activity(game, 'Game', game.poster, rawg_id=game.rawg_id)
        for game in games
    ]


def _group_activities_by_timestamp_and_media(activities):
    """
    Group activities by timestamp and media for better presentation.
    Activities by the same user on the same media within 5 minutes are grouped together.
    """
    from datetime import timedelta
    
    # First, group activities by user and media
    user_media_groups = {}
    
    for activity in activities:
        user_media_key = (activity['username'], activity['content_type'], activity['media_id'])
        if user_media_key not in user_media_groups:
            user_media_groups[user_media_key] = []
        user_media_groups[user_media_key].append(activity)
    
    # Now group activities within each user-media group by time proximity
    grouped_activities = {}
    TIME_WINDOW = timedelta(minutes=5)  # Group activities within 5 minutes
    
    for user_activities in user_media_groups.values():
        # Sort activities by date for this user-media combination
        user_activities.sort(key=lambda x: x['date'])
        
        activity_groups = []
        current_group = []
        
        for activity in user_activities:
            if not current_group:
                # First activity in the group
                current_group.append(activity)
            else:
                # Check if this activity is within the time window of the latest activity in current group
                latest_activity = max(current_group, key=lambda x: x['date'])
                time_diff = activity['date'] - latest_activity['date']
                
                if time_diff <= TIME_WINDOW:
                    # Add to current group
                    current_group.append(activity)
                else:
                    # Start a new group
                    activity_groups.append(current_group)
                    current_group = [activity]
        
        # Don't forget the last group
        if current_group:
            activity_groups.append(current_group)
        
        # Process each group
        for group in activity_groups:
            # Use the latest activity's timestamp for the group
            latest_activity = max(group, key=lambda x: x['date'])
            
            # Create unique key for this group
            group_key = (latest_activity['timestamp_key'], latest_activity['title'], latest_activity['content_type'], latest_activity['media_id'], latest_activity['username'])
            
            grouped_activities[group_key] = {
                'title': latest_activity['title'],
                'content_type': latest_activity['content_type'],
                'timestamp': latest_activity['timestamp'],
                'username': latest_activity['username'],
                'is_system': latest_activity.get('is_system', False),
                'poster_path': latest_activity['poster_path'],
                'tmdb_id': latest_activity.get('tmdb_id'),
                'rawg_id': latest_activity.get('rawg_id'),
                'media_id': latest_activity['media_id'],
                '_date': latest_activity['date'],
                'actions': []
            }

            # Add optional fields from the latest activity (prefer review content if available)
            review_activity = next((a for a in group if a['type'] == 'review'), None)
            source_activity = review_activity or latest_activity

            for field in ['content', 'rating', 'episode_count']:
                if field in source_activity:
                    grouped_activities[group_key][field] = source_activity[field]

            episode_activity = next((a for a in group if a['type'] == 'watched_episodes'), None)
            if episode_activity:
                grouped_activities[group_key]['episode_count'] = episode_activity['episode_count']
                grouped_activities[group_key]['episode_label'] = episode_activity.get('episode_label', '')
            
            # Add all actions from the group
            action_map = {
                'review': 'reviewed',
                'watchlist': 'added to watchlist',
                'new_content': 'added to database',
                'watched_episodes': lambda a: a.get('action', 'watched episodes')
            }
            
            for activity in group:
                action_func = action_map.get(activity['type'])
                if callable(action_func):
                    action = action_func(activity)
                else:
                    action = action_func or activity.get('action', 'unknown action')
                
                if action not in grouped_activities[group_key]['actions']:
                    grouped_activities[group_key]['actions'].append(action)
    
    # Convert to list and format actions
    result_list = []
    for activity_data in grouped_activities.values():
        # Format actions into readable string
        actions = activity_data['actions']
        # Adding a title is implied when the same person also watchlisted or
        # reviewed it, so only show "added to database" on its own.
        if len(actions) > 1 and 'added to database' in actions:
            actions = [action for action in actions if action != 'added to database']
        if len(actions) == 1:
            activity_data['action'] = actions[0]
        elif len(actions) == 2:
            activity_data['action'] = f"{actions[0]} and {actions[1]}"
        else:
            activity_data['action'] = f"{', '.join(actions[:-1])}, and {actions[-1]}"
        
        # Remove actions list
        del activity_data['actions']
        result_list.append(activity_data)
    
    # Sort newest first
    result_list.sort(key=lambda x: x['_date'], reverse=True)

    return result_list


_BURST_GAP = timedelta(minutes=45)
# Season reviews carry a date-only (midnight) timestamp, so the binge they
# follow is usually a day or so later.
_EPISODE_REVIEW_WINDOW = timedelta(hours=48)
_BUNDLE_ITEM_LIMIT = 12
_BUNDLE_NOUNS = {'Movie': 'movies', 'TV Show': 'shows', 'Game': 'games', 'Book': 'books'}
_CONTENT_TYPE_KEYS = {'Movie': 'movie', 'TV Show': 'tvshow', 'Game': 'game', 'Book': 'book'}


def _activity_kind(activity):
    """Classify a grouped activity so the frontend can pick a layout."""
    if 'rating' in activity:
        return 'review'
    action = activity.get('action', '')
    if action == 'added to watchlist':
        return 'watchlist'
    if action == 'added to database':
        return 'added'
    if 'episode_count' in activity and action.startswith('watched') and ' and ' not in action:
        return 'episodes'
    return 'other'


def _merge_episode_reviews(activities):
    """
    Fold a watched-episodes entry into the same user's review of that show
    when the two fall within _EPISODE_REVIEW_WINDOW, so a binge and its season
    review read as one event. Expects and returns entries sorted newest first.
    """
    episodes_by_key = defaultdict(list)
    for activity in activities:
        if _activity_kind(activity) == 'episodes':
            episodes_by_key[(activity['username'], activity['media_id'])].append(activity)

    merged_ids = set()
    for activity in activities:
        if _activity_kind(activity) != 'review' or activity.get('content_type') != 'TV Show':
            continue
        candidates = episodes_by_key.get((activity['username'], activity['media_id']), [])
        match = next(
            (
                episode for episode in candidates
                if id(episode) not in merged_ids
                and abs(activity['_date'] - episode['_date']) <= _EPISODE_REVIEW_WINDOW
            ),
            None,
        )
        if not match:
            continue

        merged_ids.add(id(match))
        label = match.get('episode_label') or f"{match.get('episode_count', 0)} episodes"
        activity['episode_label'] = label
        activity['episode_count'] = match.get('episode_count', 0)
        activity['action'] = f"watched {label} and reviewed"
        if match['_date'] > activity['_date']:
            activity['_date'] = match['_date']
            activity['timestamp'] = match['timestamp']

    if not merged_ids:
        return activities

    remaining = [activity for activity in activities if id(activity) not in merged_ids]
    remaining.sort(key=lambda activity: activity['_date'], reverse=True)
    return remaining


def _collapse_activity_bursts(activities):
    """
    Collapse runs of low-signal activity (watchlist adds, watched episodes,
    titles added to the database) by the same user within _BURST_GAP of each
    other into a single bundle entry, placed where the newest member was.
    Reviews never collapse. Expects `activities` sorted newest first.
    """
    slots = []
    open_bundles = {}  # (username, kind) -> (slot index, oldest member date)

    for activity in activities:
        kind = _activity_kind(activity)
        activity['kind'] = kind
        if kind not in ('watchlist', 'episodes', 'added'):
            slots.append([activity])
            continue

        key = (activity['username'], kind)
        open_bundle = open_bundles.get(key)
        if open_bundle and open_bundle[1] - activity['_date'] <= _BURST_GAP:
            slots[open_bundle[0]].append(activity)
            open_bundles[key] = (open_bundle[0], activity['_date'])
        else:
            open_bundles[key] = (len(slots), activity['_date'])
            slots.append([activity])

    return [slot[0] if len(slot) == 1 else _build_activity_bundle(slot) for slot in slots]


def _build_activity_bundle(members):
    """Build one bundle entry from activities of the same user and kind."""
    head = members[0]
    kind = head['kind']

    items = []
    seen = set()
    for member in members:
        item_key = (member['content_type'], member['media_id'])
        if item_key in seen:
            continue
        seen.add(item_key)
        item = {
            field: member.get(field)
            for field in ('title', 'content_type', 'poster_path', 'media_id', 'tmdb_id', 'rawg_id')
        }
        if kind == 'episodes':
            item['episode_label'] = member.get('episode_label', '')
            item['episode_count'] = member.get('episode_count', 0)
        items.append(item)

    # The same show watched either side of midnight dedupes to one item.
    if len(items) == 1:
        return head

    count = len(items)
    media_types = {item['content_type'] for item in items}
    content_type = next(iter(media_types)) if len(media_types) == 1 else 'Mixed'

    if kind == 'watchlist':
        noun = _BUNDLE_NOUNS.get(content_type, 'titles')
        action = f"added {count} {noun} to watchlist"
    elif kind == 'added':
        noun = _BUNDLE_NOUNS.get(content_type, 'titles')
        action = f"added {count} {noun} to database"
    else:
        episode_total = sum(member.get('episode_count', 0) for member in members)
        action = f"watched {episode_total} episodes across {count} shows"

    return {
        'kind': 'bundle',
        'bundle_of': kind,
        'username': head['username'],
        'is_system': head.get('is_system', False),
        'timestamp': head['timestamp'],
        '_date': head['_date'],
        'title': items[0]['title'],
        'content_type': content_type,
        'poster_path': items[0]['poster_path'],
        'media_id': items[0]['media_id'],
        'tmdb_id': items[0]['tmdb_id'],
        'action': action,
        'count': count,
        'items': items[:_BUNDLE_ITEM_LIMIT],
    }


def _activity_detail_url(item):
    """Detail page URL for an activity or bundle item."""
    content_type = item.get('content_type')
    if content_type == 'Movie' and item.get('tmdb_id'):
        return f"/movies/{item['tmdb_id']}"
    if content_type == 'TV Show' and item.get('tmdb_id'):
        return f"/tvshows/{item['tmdb_id']}"
    if content_type == 'Game' and item.get('media_id'):
        return f"/games/{item['media_id']}/"
    if content_type == 'Book' and item.get('media_id'):
        return f"/books/{item['media_id']}/"
    return None


def _annotate_activities_for_viewer(activities, user, content_types):
    """
    Add link targets plus the viewer's own relation to each title
    (`viewer_state`: 'reviewed', 'watchlist' or None) for quick actions.
    """
    from django.urls import reverse, NoReverseMatch
    from custom_auth.models import Review, Watchlist

    targets = []
    for activity in activities:
        activity.setdefault('kind', _activity_kind(activity))
        activity['detail_url'] = _activity_detail_url(activity)
        username = activity.get('username')
        is_system = activity.get('is_system', False)
        try:
            activity['profile_url'] = (
                reverse('profile_with_username', args=[username]) if username and not is_system else None
            )
        except NoReverseMatch:
            activity['profile_url'] = None
        activity['is_own'] = bool(user.is_authenticated and not is_system and username == user.username)
        activity['viewer_state'] = None
        if activity['kind'] != 'bundle':
            targets.append(activity)
        for item in activity.get('items', []):
            item['detail_url'] = _activity_detail_url(item)
            item['viewer_state'] = None
            targets.append(item)

    if not user.is_authenticated or not targets:
        return

    type_ids = {label: content_types[key].id for label, key in _CONTENT_TYPE_KEYS.items()}
    object_ids = {
        target['media_id'] for target in targets
        if target.get('content_type') in type_ids and target.get('media_id')
    }
    if not object_ids:
        return

    watchlisted = set(
        Watchlist.objects.filter(user=user, object_id__in=object_ids)
        .values_list('content_type_id', 'object_id')
    )
    reviewed = set(
        Review.objects.filter(user=user, object_id__in=object_ids)
        .values_list('content_type_id', 'object_id')
    )

    for target in targets:
        key = (type_ids.get(target.get('content_type')), target.get('media_id'))
        if key in reviewed:
            target['viewer_state'] = 'reviewed'
        elif key in watchlisted:
            target['viewer_state'] = 'watchlist'


def _serialize_activity_dates(activities):
    """Replace the internal datetime with an offset-aware ISO timestamp."""
    for activity in activities:
        activity_date = activity.pop('_date', None)
        if activity_date is not None:
            activity['timestamp_iso'] = timezone.localtime(activity_date).isoformat()


def _format_title(media_object):
    """Format title consistently."""
    if not media_object:
        return 'Unknown'
    
    title = getattr(media_object, 'title', 'Unknown')
    original_title = getattr(media_object, 'original_title', None)
    
    if original_title and title != original_title:
        return f"{title} ({original_title})"
    return title


def _truncate_text(text, max_length):
    """Safely truncate text."""
    if not text:
        return text
    if len(text) <= max_length:
        return text
    return text[:max_length] + '...'


def _optimize_poster_urls(activities):
    """
    Optimize poster URLs to use lower quality images from TMDB for better performance.
    Modifies the activities list in-place.
    """
    for activity in activities:
        for entry in [activity, *activity.get('items', [])]:
            poster_path = entry.get('poster_path')
            if poster_path:
                entry['poster_path'] = _convert_to_low_quality_tmdb_url(poster_path)


def _convert_to_low_quality_tmdb_url(poster_path):
    """
    Convert poster URL to use lower quality TMDB image.
    TMDB image sizes: w92, w154, w185, w342, w500, w780, original
    We'll use w185 for good balance between quality and file size.
    
    Expected input format: https://image.tmdb.org/t/p/original/dfUCs5HNtGu4fofh83uiE2Qcy3v.jpg
    Output format: https://image.tmdb.org/t/p/w185/dfUCs5HNtGu4fofh83uiE2Qcy3v.jpg
    """
    if not poster_path or not isinstance(poster_path, str):
        return poster_path
    
    # Handle TMDB URLs (which is your standard format)
    if 'image.tmdb.org/t/p/' in poster_path:
        # Simply replace /original/ with /w342/ for maximum efficiency
        if '/original/' in poster_path:
            return poster_path.replace('/original/', '/w342/')

        # Handle other sizes (w500, w780, etc.) and replace with w342
        import re
        pattern = r'/t/p/(w\d+)/'
        if re.search(pattern, poster_path):
            return re.sub(pattern, '/t/p/w185/', poster_path)
        
        # If no size is specified after /t/p/, add w185
        if '/t/p//' in poster_path:
            return poster_path.replace('/t/p//', '/t/p/w185/')
    
    # Return original if we can't process it (fallback)
    return poster_path

@login_required
def browse_by_people(request):
    """
    People Explorer page shell. Results, tab counts and paging are fetched from
    ``api_people_by_category``; filters are mirrored in the query string.
    """
    tabs = [
        ('directors', 'Directors', 'images/win98/camera_vid.png'),
        ('actors', 'Actors', 'images/win98/user_card.png'),
        ('writers', 'Writers', 'images/win98/notepad_file.png'),
        ('composers', 'Composers', 'images/win98/paint_file.png'),
        ('tv_creators', 'TV Creators', 'images/win98/network_television.png'),
        ('authors', 'Authors', 'images/win98/document.png'),
        ('musicians', 'Musicians', 'images/win98/cd_audio.png'),
        ('all', 'Everyone', 'images/win98/users.png'),
    ]
    categories = [{'key': key, 'label': label, 'icon': icon} for key, label, icon in tabs]
    return render(request, 'browse_by_people.html', {'categories': categories})


@login_required
def api_people_by_category(request):
    """
    JSON feed for the People Explorer.

    Query params: ``category`` (all, directors, actors, writers, composers,
    tv_creators, authors, musicians), ``scope`` (all | mine | watchlist),
    ``search``, ``sort``, ``min_works``, ``page``, ``per_page``.
    See ``custom_auth.services.people_explorer`` for the aggregation rules.
    """
    from .services.people_explorer import build_listing

    data = build_listing(
        request.user,
        category=request.GET.get('category'),
        scope=request.GET.get('scope'),
        search=request.GET.get('search', '').strip()[:100],
        sort=request.GET.get('sort'),
        min_works=query_int(request.GET, 'min_works', 1, minimum=1, maximum=50),
        page=query_int(request.GET, 'page', 1, minimum=1),
        per_page=query_int(request.GET, 'per_page', 30, minimum=1, maximum=100),
    )
    return JsonResponse(data)


@login_required
def statistics_page(request):
    from .services.statistics import get_all_stats

    stats_data = get_all_stats(request.user)

    context = {
        'page_title': 'Statistics',
        'stats_data': stats_data,
    }
    return render(request, 'statistics_page.html', context)

@login_required
def settings_page(request):
    """
    View to display and update user settings.
    
    Handles:
    - Content display preferences (keywords, reviews, plot)
    - API key generation and management
    - Push notification preferences (types, quiet hours)
    """
    try:
        user_settings = request.user.settings
    except:
        user_settings = UserSettings.objects.create(user=request.user)
    
    # Get or create notification preferences
    from notifications.models import NotificationPreference
    notification_prefs, created = NotificationPreference.objects.get_or_create(
        user=request.user
    )
    
    if request.user.api_key is None:
        request.user.generate_api_key()  # Use the method on the user model (saves the key)
        
    if request.method == 'POST':
        # Check if admin is sending a broadcast notification
        if 'send_broadcast' in request.POST and request.user.is_staff:
            title = request.POST.get('broadcast_title', '').strip()
            message = request.POST.get('broadcast_message', '').strip()
            url = request.POST.get('broadcast_url', '').strip() or '/'
            
            if title and message:
                from notifications.utils import send_notification_to_all_users
                result = send_notification_to_all_users(
                    title=title,
                    body=message,
                    notification_type='system',
                    url=url
                )
                
                from django.contrib import messages
                success_count = result.get('success', 0)
                failed_count = result.get('failed', 0)
                queued_count = result.get('queued', 0)
                
                if success_count > 0 or queued_count > 0:
                    msg_parts = []
                    if success_count > 0:
                        msg_parts.append(f"✅ Sent to {success_count} user(s)")
                    if queued_count > 0:
                        msg_parts.append(f"⏰ Queued for {queued_count} user(s) in quiet hours")
                    if failed_count > 0:
                        msg_parts.append(f"❌ {failed_count} failed")
                    
                    messages.success(
                        request, 
                        " | ".join(msg_parts),
                        extra_tags='broadcast-success-message'
                    )
                else:
                    messages.warning(request, "⚠️ No users received the broadcast.")
                
                return redirect('settings_page')
        
        # Check if user wants to regenerate API key
        if 'regenerate_api_key' in request.POST:
            request.user.generate_api_key()  # Generate and save a new key
            from django.contrib import messages
            messages.success(request, "New API key generated successfully!")
            return redirect('settings_page')
        
        # Process content display settings
        user_settings.show_keywords = 'show_keywords' in request.POST
        user_settings.show_review_text = 'show_review_text' in request.POST
        user_settings.show_plot = 'show_plot' in request.POST
        user_settings.save()
        
        # Process notification preferences
        notification_prefs.new_releases = 'new_releases' in request.POST
        notification_prefs.watchlist_updates = 'watchlist_updates' in request.POST
        notification_prefs.recommendations = 'recommendations' in request.POST
        notification_prefs.new_reviews = 'new_reviews' in request.POST
        notification_prefs.movie_of_week = 'movie_of_week' in request.POST
        notification_prefs.system_notifications = 'system_notifications' in request.POST
        notification_prefs.quiet_hours_enabled = 'quiet_hours_enabled' in request.POST
        
        # Handle quiet hours times
        quiet_start = request.POST.get('quiet_hours_start')
        quiet_end = request.POST.get('quiet_hours_end')
        
        if quiet_start:
            from datetime import datetime
            try:
                notification_prefs.quiet_hours_start = datetime.strptime(quiet_start, '%H:%M').time()
            except ValueError:
                notification_prefs.quiet_hours_start = None
        else:
            notification_prefs.quiet_hours_start = None
            
        if quiet_end:
            from datetime import datetime
            try:
                notification_prefs.quiet_hours_end = datetime.strptime(quiet_end, '%H:%M').time()
            except ValueError:
                notification_prefs.quiet_hours_end = None
        else:
            notification_prefs.quiet_hours_end = None
        
        notification_prefs.save()
        
        # Add a success message if django messages is configured
        from django.contrib import messages
        messages.success(request, "Settings updated successfully!")
        return redirect('settings_page')
        
    return render(request, 'settings_page.html', {
        'user_settings': user_settings,
        'notification_prefs': notification_prefs,
    })


@login_required
def stremio_addon_page(request):
    """
    View to display Stremio addon installation page.
    Shows the addon URL with the user's API key encoded.
    """
    import base64
    import json
    from stremio.views import MANIFEST_VERSION, catalog_choices
    
    # Generate API key if not exists
    if request.user.api_key is None:
        request.user.generate_api_key()
    
    # Build the install URL with encoded config (the page's catalog checkboxes rebuild it client-side)
    if request.user.api_key:
        config = {'api_key': request.user.api_key}
        encoded_config = base64.urlsafe_b64encode(
            json.dumps(config).encode()
        ).decode().rstrip('=')
        
        manifest_url = request.build_absolute_uri(f'/stremio/{encoded_config}/manifest.json')
        install_url = f"stremio://{request.get_host()}/stremio/{encoded_config}/manifest.json"
    else:
        manifest_url = install_url = None
    
    return render(request, 'stremio_addon.html', {
        'install_url': install_url,
        'manifest_url': manifest_url,
        'base_url': request.build_absolute_uri('/stremio/'),
        'catalog_choices': catalog_choices(),
        'manifest_version': MANIFEST_VERSION,
    })


@login_required
def release_calendar(request):
    """
    Display a calendar of upcoming movie and TV show releases
    """
    # Get the year and month from query params, default to current month
    today = date.today()
    year = query_int(request.GET, 'year', today.year, minimum=1900, maximum=2200)
    month = query_int(request.GET, 'month', today.month, minimum=1, maximum=12)
    
    # Create date objects for the first and last day of the month
    first_day = date(year, month, 1)
    # Get the last day of the month
    if month == 12:
        last_day = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        last_day = date(year, month + 1, 1) - timedelta(days=1)
    
    # Calculate previous and next month for navigation
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1
    
    # Get all days in the month
    import calendar as cal_module
    cal = cal_module.monthcalendar(year, month)
    
    # Get movies releasing this month
    movies = Movie.objects.filter(
        release_date__range=(first_day, last_day)
    ).order_by('release_date')
    
    # Get episodes releasing this month
    from tvshows.models import Episode
    episodes = Episode.objects.filter(
        air_date__range=(first_day, last_day)
    ).select_related('season', 'season__show').order_by('air_date')
    
    # Create calendar weeks with day numbers
    calendar_weeks = []
    for week in cal:
        calendar_weeks.append(week)
    
    # Group the releases by date
    releases_by_date = {}
    
    # Add movies to releases
    for movie in movies:
        release_date = movie.release_date
        if release_date:
            date_str = release_date.strftime('%Y-%m-%d')
            if date_str not in releases_by_date:
                releases_by_date[date_str] = {'movies': [], 'tv_shows': [], 'episodes': []}
            releases_by_date[date_str]['movies'].append({
                'title': movie.title,
                'tmdb_id': movie.tmdb_id
            })
    
    # Group episodes by show for each date
    episode_groups = {}
    for episode in episodes:
        if not episode.air_date:
            continue
            
        date_str = episode.air_date.strftime('%Y-%m-%d')
        show_id = episode.season.show.id
        
        # Create key for grouping
        key = (date_str, show_id)
        if key not in episode_groups:
            episode_groups[key] = {
                'show': episode.season.show,
                'episodes': []
            }
        
        episode_groups[key]['episodes'].append(episode)
    
    # Add grouped episodes to releases_by_date
    for (date_str, _), group in episode_groups.items():
        show = group['show']
        episodes_count = len(group['episodes'])
        
        if date_str not in releases_by_date:
            releases_by_date[date_str] = {'movies': [], 'tv_shows': [], 'episodes': []}
        
        # If multiple episodes, create a batch release entry
        if episodes_count > 1:
            releases_by_date[date_str]['episodes'].append({
                'title': f"{show.title} ({episodes_count} episodes)",
                'show_tmdb_id': show.tmdb_id,
                'count': episodes_count
            })
        else:
            # Single episode release
            episode = group['episodes'][0]
            episode_title = f"{show.title} - S{episode.season.season_number}E{episode.episode_number}"
            releases_by_date[date_str]['episodes'].append({
                'title': episode_title,
                'show_tmdb_id': show.tmdb_id,
                'count': 1
            })
    
    import json
    releases_json = json.dumps(releases_by_date)
    
    context = {
        'year': year,
        'month': month,
       
        'month_name': cal_module.month_name[month],
        'calendar_weeks': calendar_weeks,
        'prev_month': prev_month,
        'prev_year': prev_year,
        'next_month': next_month,
        'next_year': next_year,
        'releases_by_date': releases_by_date,
        'releases_json': releases_json,
        'today': today,
    }
    
    return render(request, 'release_calendar.html', context)

@login_required
def production_company_detail(request, company_id):
    """
    View for displaying details about a production company and its filmography
    """
    # Get the production company object or return 404
    company = get_object_or_404(ProductionCompany, id=company_id)
    
    # Get content types for Movie and TVShow models
    from django.contrib.contenttypes.models import ContentType
    from movies.models import Movie
    from tvshows.models import TVShow
    
    movie_content_type = ContentType.objects.get_for_model(Movie)
    tv_show_content_type = ContentType.objects.get_for_model(TVShow)
    
    # Find all movies and TV shows from this production company
    movies = Movie.objects.filter(production_companies=company)
    tv_shows = TVShow.objects.filter(production_companies=company)
    
    # Build a combined list of productions for the template
    productions = []
    
    # Add movies to the list
    for movie in movies:
        productions.append({
            'title': movie.title,
            'year': movie.release_date.year if movie.release_date else None,
            'type': 'movie',
            'type_display': 'Movie',
            'tmdb_id': movie.tmdb_id,
            'backdrop': movie.backdrop,
            'poster': movie.poster
        })
    
    # Add TV shows to the list
    for show in tv_shows:
        productions.append({
            'title': show.title,
            'year': show.first_air_date.year if show.first_air_date else None,
            'type': 'tvshow',
            'type_display': 'TV Show',
            'tmdb_id': show.tmdb_id,
            'backdrop': show.backdrop,
            'poster': show.poster
        })
    
    # Sort productions by year (most recent first)
    productions = sorted(productions, key=lambda x: x.get('year') or 0, reverse=True)
    
    # Calculate average rating for all productions
    average_rating = None
    user_average_rating = None
    
    # Collect all media identifiers
    media_identifiers = []
    for movie in movies:
        media_identifiers.append((movie_content_type.id, movie.id))
    for show in tv_shows:
        media_identifiers.append((tv_show_content_type.id, show.id))
    
    if media_identifiers:
        # Build query for reviews
        from django.db.models import Q
        q_objects = Q()
        for ct_id, obj_id in media_identifiers:
            q_objects |= Q(content_type_id=ct_id, object_id=obj_id)
        
        # Calculate average rating across all users
        from custom_auth.models import Review
        rating_data = Review.objects.filter(q_objects).aggregate(models.Avg('rating'))
        if rating_data['rating__avg'] is not None:
            average_rating = round(rating_data['rating__avg'], 1)
        
        # Calculate average rating for the current user
        user_rating_data = Review.objects.filter(q_objects, user=request.user).aggregate(models.Avg('rating'))
        if user_rating_data['rating__avg'] is not None:
            user_average_rating = round(user_rating_data['rating__avg'], 1)

    # Add rating data to productions
    for item in productions:
        if item['type'] == 'movie':
            movie = next((m for m in movies if m.tmdb_id == item['tmdb_id']), None)
            if movie:
                # Get the average rating for this movie
                from custom_auth.models import Review
                rating_data = Review.objects.filter(
                    content_type=movie_content_type, 
                    object_id=movie.id
                ).aggregate(models.Avg('rating'))
                if rating_data['rating__avg'] is not None:
                    item['rating'] = round(rating_data['rating__avg'], 1)
        elif item['type'] == 'tvshow':
            show = next((s for s in tv_shows if s.tmdb_id == item['tmdb_id']), None)
            if show:
                # Get the average rating for this show
                from custom_auth.models import Review
                rating_data = Review.objects.filter(
                    content_type=tv_show_content_type, 
                    object_id=show.id
                ).aggregate(models.Avg('rating'))
                if rating_data['rating__avg'] is not None:
                    item['rating'] = round(rating_data['rating__avg'], 1)
    
    # Choose a random backdrop for the page background
    random_backdrop = None
    backdrop_candidates = [p['backdrop'] for p in productions if p.get('backdrop')]
    if backdrop_candidates:
        import random
        random_backdrop = random.choice(backdrop_candidates)
    
    context = {
        'company': company,
        'productions': productions,
        'average_rating': average_rating,
        'user_average_rating': user_average_rating,
        'random_backdrop': random_backdrop,
    }
    
    return render(request, 'production_company_page.html', context)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def combined_recommendations(request):
    """Get combined recommendations across all media types"""
    limit = query_int(request.GET, 'limit', 20, minimum=1, maximum=100)

    # CrossMediaRecommender builds a movie recommender (a 397 MB pickle, ~7 s
    # to unpickle) plus the TV/game recommenders on every call, so the feed is
    # cached per user. The cache is busted when the user rates something.
    cached = get_cached(SCOPE_COMBINED, request.user.id, limit)
    if cached is not None:
        return Response(cached)

    recommender = CrossMediaRecommender()

    # Get discovery feed which mixes all content types
    feed_items = recommender.get_discovery_feed(
        request.user,
        total_items=limit,
        media_types=['movies', 'tvshows', 'games']
    )

    # The feed items are already normalized by the service
    return Response(set_cached(SCOPE_COMBINED, request.user.id, limit, feed_items))

from .forms import MemeForm
from django.contrib import messages

@login_required
def add_meme(request, content_type_id, object_id):
    content_type = get_object_or_404(ContentType, id=content_type_id)
    model_class = content_type.model_class()
    obj = get_object_or_404(model_class, id=object_id)
    
    if request.method == 'POST':
        form = MemeForm(request.POST)
        if form.is_valid():
            meme = form.save(commit=False)
            meme.user = request.user
            meme.content_type = content_type
            meme.object_id = object_id
            meme.save()
            messages.success(request, "Meme added successfully!")
            
            # Redirect logic
            if content_type.model == 'movie':
                return redirect('movie_page', movie_id=obj.tmdb_id)
            elif content_type.model == 'tvshow':
                return redirect('tv_show_page', tv_show_id=obj.tmdb_id)
            # Add other models as needed
            
            return redirect('/')
    else:
        form = MemeForm()

    return render(request, 'custom_auth/add_meme.html', {'form': form, 'object': obj})


@require_http_methods(["GET"])
def database_export(request):
    """Stream a pg_dump of the database. Requires superuser API key via Authorization header."""
    api_key = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
    if not api_key:
        return JsonResponse({'error': 'Missing API key'}, status=401)

    try:
        user = CustomUser.objects.get(api_key=api_key)
    except CustomUser.DoesNotExist:
        return JsonResponse({'error': 'Invalid API key'}, status=401)

    if not user.is_superuser:
        return JsonResponse({'error': 'Insufficient permissions'}, status=403)

    from django.conf import settings as django_settings
    import os

    db = django_settings.DATABASES['default']
    cmd = [
        'pg_dump',
        '-h', db['HOST'],
        '-p', str(db['PORT']),
        '-U', db['USER'],
        '-d', db['NAME'],
        '-F', 'c',
    ]
    env = {**os.environ, 'PGPASSWORD': db['PASSWORD']}

    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def stream():
        try:
            while True:
                chunk = process.stdout.read(8192)
                if not chunk:
                    break
                yield chunk
        finally:
            process.wait()

    response = StreamingHttpResponse(stream(), content_type='application/octet-stream')
    response['Content-Disposition'] = 'attachment; filename="backup.dump"'
    return response
