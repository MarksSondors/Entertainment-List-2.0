from django.shortcuts import render, get_object_or_404
from entertainment.query_params import query_int
from api.services.tvshows import TVShowsService
from django.http import JsonResponse, Http404
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.authentication import SessionAuthentication, BasicAuthentication
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiExample
from django_q.tasks import async_task
from .tasks import create_tvshow_async

import json

from .models import *
from .serializers import TVShowSerializer
from .parsers import create_tvshow
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_protect
from django.utils import timezone
from custom_auth.models import Watchlist, Genre, Review
from .tasks import create_tvshow_async

from django.db.models import Prefetch, Count, Q, OuterRef, Subquery, F
from rest_framework.decorators import api_view, permission_classes
from .services.recommendation import TVShowRecommender
from custom_auth.services.image_sizes import tmdb_size

# Create your views here.

TV_IMPORT_LOCK_TTL = 300  # seconds an in-flight import blocks re-queueing the same show
TV_IMPORT_STALL_AFTER = 120  # seconds before the importing page stops auto-refreshing


def _tv_show_detail_queryset():
    return TVShow.objects.prefetch_related(
        'genres',
        'countries',
        'keywords',
        'seasons',
        'seasons__episodes',
        'production_companies',
        Prefetch(
            'episode_groups__sub_groups',
            queryset=EpisodeSubGroup.objects.prefetch_related(
                Prefetch(
                    'episodes',
                    queryset=Episode.objects.order_by('air_date')
                )
            )
        )
    )


def _tv_show_import_response(request, show_id):
    """Queue a background import for a show we don't have yet (at most one per show)
    and render a self-refreshing "importing" page instead of blocking the request.
    """
    from django.core.cache import cache
    from django.shortcuts import redirect
    from django_q.models import Task

    lock_key = f'tvshow_import:{show_id}'
    now = timezone.now().timestamp()

    if cache.add(lock_key, {'task_id': None, 'queued_at': now}, TV_IMPORT_LOCK_TTL):
        task_id = create_tvshow_async(show_id, user_id=request.user.id, add_to_watchlist=False)
        cache.set(lock_key, {'task_id': task_id, 'queued_at': now}, TV_IMPORT_LOCK_TTL)
        return render(request, 'tv_show_importing.html', {'stalled': False})

    state = cache.get(lock_key) or {}
    task_id = state.get('task_id')
    task = Task.objects.filter(id=task_id).only('success').first() if task_id else None
    if task is not None and task.success is not None:
        cache.delete(lock_key)
        if TVShow.objects.filter(tmdb_id=show_id).exists():
            return redirect(request.path)
        # Finished without creating the show: stale/invalid TMDB id or a failed import
        return render(request, 'tmdb_404.html', status=404)

    stalled = now - state.get('queued_at', now) > TV_IMPORT_STALL_AFTER
    return render(request, 'tv_show_importing.html', {'stalled': stalled})


@login_required
def tv_show_page(request, show_id):
    try:
        tv_show_db = _tv_show_detail_queryset().get(tmdb_id=show_id)
    except TVShow.DoesNotExist:
        return _tv_show_import_response(request, show_id)
    
    # Get content type once to reuse
    tv_show_content_type = ContentType.objects.get_for_model(TVShow)
    
    # Check if show is in user's watchlist - single query
    user_watchlist = Watchlist.objects.filter(
        user=request.user,
        content_type=tv_show_content_type,
        object_id=tv_show_db.id
    ).exists()
    
    # Get all watched episodes for this user and show in one query with select_related to avoid N+1 issues
    watched_episodes_qs = WatchedEpisode.objects.filter(
        episode__season__show=tv_show_db
    ).select_related('user', 'episode__season')
    
    # Create a set of watched episode IDs for the current user - faster lookups
    user_watched_episodes = set(
        watched_episodes_qs.filter(user=request.user).values_list('episode_id', flat=True)
    )
    
    # Create episode_id -> users mapping efficiently
    episode_watched_by_users = {}
    for watched in watched_episodes_qs:
        if watched.episode_id not in episode_watched_by_users:
            episode_watched_by_users[watched.episode_id] = []
        episode_watched_by_users[watched.episode_id].append(watched.user)
    
    # Get all reviews in one query
    all_reviews = Review.objects.filter(
        content_type=tv_show_content_type,
        object_id=tv_show_db.id
    ).select_related('user', 'season', 'episode_subgroup')
    
    # Create user's season reviews mapping 
    season_reviews = {
        review.season_id: review 
        for review in all_reviews.filter(user=request.user, season__isnull=False)
    }
    
    # Create user's subgroup reviews mapping
    subgroup_reviews = {
        review.episode_subgroup_id: review 
        for review in all_reviews.filter(user=request.user, episode_subgroup__isnull=False)
    }
    
    # Pre-calculate all watched counts for all subgroups in a single query
    subgroup_watched_counts = {
        sg.id: sg.watched_count 
        for sg in EpisodeSubGroup.objects.filter(
            parent_group__show=tv_show_db
        ).annotate(
            watched_count=Count('episodes', filter=Q(episodes__id__in=user_watched_episodes))
        )
    }
    
    # Process seasons with pre-calculated data
    for season in tv_show_db.seasons.all():
        total_episodes = season.episodes.count()
        # Mark episodes as watched using our pre-collected set (fast lookups)
        for episode in season.episodes.all():
            episode.is_watched = episode.id in user_watched_episodes
            episode.watched_users = episode_watched_by_users.get(episode.id, [])
        
        # Calculate progress with a single count
        watched_count = sum(1 for episode in season.episodes.all() if episode.id in user_watched_episodes)
        season.watched_episodes_count = watched_count
        season.progress = (watched_count / total_episodes * 100) if total_episodes > 0 else 0
        
        # Add user's review data
        if season.id in season_reviews:
            review = season_reviews[season.id]
            season.user_rating = review.rating
            season.user_review = review.review_text
            season.user_review_id = review.id
    
    # Process subgroups with pre-calculated data
    subgroups_data = {}
    
    # Pre-collect all episodes in subgroups to avoid N+1 queries
    subgroup_episodes = {}
    for group in tv_show_db.episode_groups.all():
        for subgroup in group.sub_groups.all():
            subgroup_episodes[subgroup.id] = list(subgroup.episodes.all())
    
    # Now build subgroups data
    for group in tv_show_db.episode_groups.all():
        for subgroup in group.sub_groups.all():
            episodes = subgroup_episodes[subgroup.id]
            total_episodes = len(episodes)
            
            # Get first episode still image if available
            first_episode_still = None
            if episodes and episodes[0].still:
                first_episode_still = episodes[0].still
            
            if total_episodes > 0:
                watched_count = subgroup_watched_counts.get(subgroup.id, 0)
                
                subgroup.watched_episodes_count = watched_count
                subgroup.progress = (watched_count / total_episodes) * 100
                
                user_rating = None
                review_id = None
                if subgroup.id in subgroup_reviews:
                    user_rating = subgroup_reviews[subgroup.id].rating
                    review_id = subgroup_reviews[subgroup.id].id
                
                subgroups_data[subgroup.id] = {
                    'watched_count': watched_count,
                    'total': total_episodes,
                    'progress': (watched_count / total_episodes) * 100,
                    'completed': watched_count == total_episodes,
                    'user_rating': user_rating,
                    'review_id': review_id,
                    'progress_display': f"{watched_count}/{total_episodes}",
                    'still_image': first_episode_still
                }
            else:
                subgroup.watched_episodes_count = 0
                subgroup.progress = 0
                subgroups_data[subgroup.id] = {
                    'watched_count': 0,
                    'total': 0,
                    'progress': 0,
                    'completed': False,
                    'user_rating': None,
                    'review_id': None,
                    'progress_display': "0/0",
                    'still_image': first_episode_still
                }

    # Get episodes excluding specials (season 0) - ADD select_related here
    regular_episodes = Episode.objects.filter(
        season__show=tv_show_db,
        season__season_number__gt=0
    ).select_related('season').order_by('season__season_number', 'episode_number')
    
    # Group episodes by season for better organization
    episodes_by_season = {}
    total_regular_episodes = 0
    
    for episode in regular_episodes:
        season_num = episode.season.season_number
        if season_num not in episodes_by_season:
            episodes_by_season[season_num] = []
        episodes_by_season[season_num].append({
            'id': episode.id,
            'season_num': season_num,
            'episode_num': episode.episode_number,
            'title': episode.title,
            'is_watched': episode.id in user_watched_episodes,
        })
        total_regular_episodes += 1
    
    # Get all users who watched at least one episode of this show
    users_with_progress = CustomUser.objects.filter(
        watched_episodes__episode__season__show=tv_show_db,
        watched_episodes__episode__season__season_number__gt=0
    ).distinct()
    
    # Replace the users_progress loop with this approach:
    # Get all watched episodes for all relevant users in one query
    all_watched = WatchedEpisode.objects.filter(
        user__in=users_with_progress,
        episode__season__show=tv_show_db,
        episode__season__season_number__gt=0
    ).select_related('user').values('user_id', 'episode_id')

    # Create a dictionary mapping users to their watched episodes
    user_watched_map = {}
    for entry in all_watched:
        user_id = entry['user_id']
        episode_id = entry['episode_id']
        if user_id not in user_watched_map:
            user_watched_map[user_id] = set()
        user_watched_map[user_id].add(episode_id)

    # Now process each user using the pre-collected data
    users_progress = []
    for user in users_with_progress:
        watched_episodes_ids = user_watched_map.get(user.id, set())
        # Continue with your existing processing...
        # Get the user's season and subgroup reviews in a single query with all needed relationships
        user_reviews = Review.objects.filter(
            user=user,
            content_type=tv_show_content_type,
            object_id=tv_show_db.id
        ).select_related('season', 'episode_subgroup', 'episode_subgroup__parent_group')
        
        # Get all season reviews
        season_reviews = []
        for review in user_reviews.filter(season__isnull=False):
            season_reviews.append({
                'season_number': review.season.season_number,
                'rating': review.rating,
                'id': review.season_id,
                'review_text': review.review_text,
                'created_at': review.date_added,
            })
        
        # Sort season reviews by season_number
        season_reviews.sort(key=lambda x: x['season_number'])
        
        # Convert season reviews to an easy-to-access dictionary format
        season_ratings = {}
        for review in season_reviews:
            season_ratings[review['season_number']] = review['rating']
        
        # Get all subgroup reviews efficiently using a single query
        subgroup_reviews_data = user_reviews.filter(episode_subgroup__isnull=False).values(
            'id',
            'rating',
            'review_text',
            'date_added',
            'episode_subgroup_id',
            'episode_subgroup__name',
            'episode_subgroup__order',
            'episode_subgroup__parent_group__order'
        )

        subgroup_orders = {}
        subgroup_reviews = []

        for data in subgroup_reviews_data:
            subgroup_id = data['episode_subgroup_id']
            subgroup_orders[subgroup_id] = (
                data['episode_subgroup__parent_group__order'], 
                data['episode_subgroup__order']
            )
            
            subgroup_reviews.append({
                'name': data['episode_subgroup__name'],
                'rating': data['rating'],
                'review_text': data['review_text'],
                'created_at': data['date_added'],
                'id': subgroup_id,
            })

        # Sort by the predefined order in the database
        subgroup_reviews.sort(key=lambda x: subgroup_orders.get(x['id'], (999, 999)))

        # Calculate user's average rating from season and subgroup reviews
        all_ratings = [review['rating'] for review in season_reviews] + [review['rating'] for review in subgroup_reviews]
        average_rating = sum(all_ratings) / len(all_ratings) if all_ratings else None

        # Find all episodes that are part of reviewed subgroups
        reviewed_episodes = set()
        
        # Get all subgroup IDs from the reviews
        reviewed_subgroup_ids = [review['id'] for review in subgroup_reviews]
        
        # Get all episodes belonging to reviewed subgroups in a single efficient query
        if reviewed_subgroup_ids:
            # This single query replaces multiple individual queries
            episode_subgroup_mapping = {}
            episode_subgroup_entries = EpisodeSubGroup.objects.filter(
                id__in=reviewed_subgroup_ids
            ).prefetch_related('episodes').values_list('id', 'episodes__id')
            
            # Organize the episodes by subgroup id
            for subgroup_id, episode_id in episode_subgroup_entries:
                if episode_id is not None:  # Ensure episode_id is not None
                    if subgroup_id not in episode_subgroup_mapping:
                        episode_subgroup_mapping[subgroup_id] = []
                    episode_subgroup_mapping[subgroup_id].append(episode_id)
                    reviewed_episodes.add(episode_id)
                    
            # Create a mapping between episodes and their subgroup reviews
            episode_review_map = {}
            for review in subgroup_reviews:
                subgroup_id = review['id']
                if subgroup_id in episode_subgroup_mapping:
                    for episode_id in episode_subgroup_mapping[subgroup_id]:
                        episode_review_map[episode_id] = {
                            'rating': review['rating'],
                            'name': review['name']
                        }
        else:
            # No subgroup reviews, so empty mappings
            episode_review_map = {}

        user_progress = {
            'username': user.username,
            'is_current_user': user.id == request.user.id,
            'watched_count': len(watched_episodes_ids),
            'total_episodes': total_regular_episodes,
            'progress_percentage': (len(watched_episodes_ids) / total_regular_episodes * 100) if total_regular_episodes > 0 else 0,
            'watched_episodes': watched_episodes_ids,
            'season_reviews': season_reviews,
            'season_ratings': season_ratings,
            'subgroup_reviews': subgroup_reviews,
            'reviewed_episodes': reviewed_episodes,
            'episode_review_map': episode_review_map,
            'average_rating': average_rating  # Add average rating for this user
        }
        users_progress.append(user_progress)
    
    # Calculate combined average rating from all users
    all_user_ratings = [up['average_rating'] for up in users_progress if up['average_rating'] is not None]
    combined_average_rating = sum(all_user_ratings) / len(all_user_ratings) if all_user_ratings else None

    # Get the most recent review for each season in one query
    user_reviews = Review.objects.filter(
    season=OuterRef('pk'),
    user=request.user
    )
    
    # Annotate seasons with the user's review data
    seasons = tv_show_db.seasons.all().annotate(
        review_id=Subquery(user_reviews.values('id')[:1]),
        review_rating=Subquery(user_reviews.values('rating')[:1]),
        review_text=Subquery(user_reviews.values('review_text')[:1]),
        reviewer_id=Subquery(user_reviews.values('user_id')[:1])
    )

    # Get all users who have this TV show in their watchlist
    watchlist_users = CustomUser.objects.filter(
        watchlist_items__content_type=tv_show_content_type,
        watchlist_items__object_id=tv_show_db.id
    ).distinct()

    # Add to context (replace tv_show.seasons with this)
    context = {
        'tv_show': tv_show_db,
        'user_watchlist': user_watchlist,
        'subgroups_data': subgroups_data,
        'episodes_by_season': episodes_by_season,
        'total_regular_episodes': total_regular_episodes,
        'users_progress': users_progress,
        'combined_average_rating': combined_average_rating,  # Add combined average to context
        'seasons_with_reviews': seasons,
        'watchlist_users': watchlist_users,
    }
    
    return render(request, 'tv_show_page.html', context)


@login_required
def subgroup_episodes(request, subgroup_id):
    """Get all episodes for a specific subgroup."""
    subgroup = get_object_or_404(EpisodeSubGroup, id=subgroup_id)
    
    episodes = list(subgroup.episodes.select_related('season').order_by('air_date'))
    episode_ids = [episode.id for episode in episodes]

    # One query for everyone who watched any of these episodes, grouped in Python
    watched_by = {}
    for episode_id, user_id, username in WatchedEpisode.objects.filter(
        episode_id__in=episode_ids
    ).values_list('episode_id', 'user_id', 'user__username'):
        watched_by.setdefault(episode_id, []).append((user_id, username))

    episodes_data = []
    for episode in episodes:
        watchers = watched_by.get(episode.id, [])
        episodes_data.append({
            'id': episode.id,
            'title': episode.title,
            'season_number': episode.season.season_number,
            'episode_number': episode.episode_number,
            'still': tmdb_size(episode.still, 'still'),
            'overview': episode.overview,
            'rating': episode.rating,  # TMDB vote_average
            'imdb_rating': episode.imdb_rating,
            'runtime': episode.runtime,
            'air_date': episode.air_date,
            'air_time': episode.air_time,
            'is_watched': any(user_id == request.user.id for user_id, _ in watchers),
            'watched_by': [username for _, username in watchers],
        })
    
    return JsonResponse({
        'episodes': episodes_data,
        'subgroup_name': subgroup.name
    })


@login_required
@csrf_protect
def subgroup_review(request, subgroup_id):
    """
    Endpoint to create or update a review for a TV show episode subgroup.
    """
    # Get the subgroup or return 404
    subgroup = get_object_or_404(EpisodeSubGroup, id=subgroup_id)
    
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Only POST method is allowed'}, status=405)
    
    try:
        # Parse JSON data from request body
        data = json.loads(request.body)
        rating = data.get('rating')
        watch_date = data.get('watch_date')
        review_text = data.get('review_text')
        
        # Validate required fields
        if not rating or not watch_date:
            return JsonResponse({'success': False, 'error': 'Rating and watch date are required'}, status=400)
        
        # Convert rating to float
        try:
            rating = float(rating)
            if not (1 <= rating <= 10):
                return JsonResponse({'success': False, 'error': 'Rating must be between 1 and 10'}, status=400)
        except ValueError:
            return JsonResponse({'success': False, 'error': 'Invalid rating value'}, status=400)
        
        # Check if user has completed watching all episodes in the subgroup
        if not subgroup.user_has_completed(request.user):
            return JsonResponse({
                'success': False, 
                'error': 'You must watch all episodes in this group before reviewing'
            }, status=400)
        
        # Get the TV show related to this subgroup through the parent group
        tv_show = subgroup.parent_group.show
        
        # Get TV show content type
        tv_show_content_type = ContentType.objects.get_for_model(TVShow)
        
        # Check if review exists already and update, or create new
        review, created = Review.objects.update_or_create(
            user=request.user,
            content_type=tv_show_content_type,
            object_id=tv_show.id,
            episode_subgroup=subgroup,
            defaults={
                'rating': rating,
                'review_text': review_text
            }
        )
        
        return JsonResponse({
            'success': True,
            'message': 'Review added successfully',
            'review_id': review.id
        })
        
    except AttributeError as e:
        # Handle the case where the model relationships aren't what we expected
        return JsonResponse({'success': False, 'error': str(e)}, status=500)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON data'}, status=400)
    except Exception as e:
        # Log the exception if needed
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


@login_required
@csrf_protect
def season_review(request, season_id):
    """
    Endpoint to create or update a review for a TV show season.
    """
    # Get the season or return 404
    season = get_object_or_404(Season, id=season_id)
    
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Only POST method is allowed'}, status=405)
    
    try:
        # Parse JSON data from request body
        data = json.loads(request.body)
        rating = data.get('rating')
        watch_date = data.get('watch_date')
        review_text = data.get('review_text')
        
        # Validate required fields
        if not rating or not watch_date:
            return JsonResponse({'success': False, 'error': 'Rating and watch date are required'}, status=400)
        
        # Convert rating to float
        try:
            rating = float(rating)
            if not (1 <= rating <= 10):
                return JsonResponse({'success': False, 'error': 'Rating must be between 1 and 10'}, status=400)
        except ValueError:
            return JsonResponse({'success': False, 'error': 'Invalid rating value'}, status=400)
        
        # Check if user has completed watching all episodes in the season
        if not season.user_has_completed(request.user):
            return JsonResponse({
                'success': False, 
                'error': 'You must watch all episodes in this season before reviewing'
            }, status=400)
        
        # Get the TV show related to this season
        tv_show = season.show
        
        # Get TV show content type
        tv_show_content_type = ContentType.objects.get_for_model(TVShow)
        
        # Check if review exists already and update, or create new
        review, created = Review.objects.update_or_create(
            user=request.user,
            content_type=tv_show_content_type,
            object_id=tv_show.id,
            season=season,
            defaults={
                'rating': rating,
                'review_text': review_text
            }
        )
        
        return JsonResponse({
            'success': True,
            'message': 'Review added successfully',
            'review_id': review.id
        })
        
    except AttributeError as e:
        # Handle the case where the model relationships aren't what we expected
        return JsonResponse({'success': False, 'error': str(e)}, status=500)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON data'}, status=400)
    except Exception as e:
        # Log the exception if needed
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


class TMDBTVSearchView(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Search TV Shows",
        description="Search for TV shows using the TMDB API by providing a query string and optional filters.",
        parameters=[
            OpenApiParameter(name="query", description="Search term for TV shows", required=True, type=str),
            OpenApiParameter(name="page", description="Page number for pagination (default is 1)", required=False, type=int),
            OpenApiParameter(name="include_adult", description="Include adult content in results (default is False)", required=False, type=bool),
            OpenApiParameter(name="language", description="Language of the results (e.g., 'en-US')", required=False, type=str),
            OpenApiParameter(name="first_air_date_year", description="Filter results by first air date year", required=False, type=int),
            OpenApiParameter(name="region", description="Filter results by region (e.g., 'US')", required=False, type=str),
        ]
    )
    def get(self, request):
        query = request.GET.get('query')
        page = request.GET.get('page', 1)
        include_adult = request.GET.get('include_adult', False)
        language = request.GET.get('language')
        first_air_date_year = request.GET.get('first_air_date_year')
        region = request.GET.get('region')

        if not query:
            return Response({"error": "Query parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        params = {
            'query': query,
            'include_adult': include_adult,
            'language': language,
            'page': page,
            'first_air_date_year': first_air_date_year,
            'region': region
        }

        shows = TVShowsService().search_shows(**params)
        sorted_shows = sorted(shows['results'], key=lambda x: x['popularity'], reverse=True)
        
        # Add a field to show if TV show is already in database
        existing_show_ids = TVShow.objects.filter(
            tmdb_id__in=[show['id'] for show in sorted_shows]
        ).values_list('tmdb_id', flat=True)
        
        # Get the user's watchlist TV show IDs
        user_watchlist = Watchlist.objects.filter(
            user=request.user,
            content_type=ContentType.objects.get_for_model(TVShow)
        ).values_list('object_id', flat=True)
        
        user_watchlist_tmdb_ids = TVShow.objects.filter(
            id__in=user_watchlist
        ).values_list('tmdb_id', flat=True)
        
        # TMDB sends genre ids; the add dialog shows names (Genre holds TMDB's movie and TV lists)
        genre_names = dict(Genre.objects.filter(tmdb_id__isnull=False).values_list('tmdb_id', 'name'))

        for show in sorted_shows:
            show['in_database'] = show['id'] in existing_show_ids
            show['in_watchlist'] = show['id'] in user_watchlist_tmdb_ids
            show['genre_names'] = [genre_names[g] for g in show.get('genre_ids') or [] if g in genre_names]
            
        shows['results'] = sorted_shows
        return Response(shows, status=status.HTTP_200_OK)

class TVShowViewSet(viewsets.ViewSet):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]
    queryset = TVShow.objects.all()
    serializer_class = TVShowSerializer

    @extend_schema(
        summary="Get TV Shows",
        description="Get a list of TV shows.",
        responses={200: TVShowSerializer(many=True)}
    )
    def list(self, request):
        queryset = TVShow.objects.all()
        serializer = TVShowSerializer(queryset, many=True)
        return Response(serializer.data)
    
    @extend_schema(
        summary="Create TV Show",
        description="Create a new TV show in the background.",
        request=TVShowSerializer,
        responses={
            201: TVShowSerializer,
            202: OpenApiExample("Task Queued", value={"message": "TV show creation has been queued", "task_id": "task-uuid-example"})
        },
    )
    def create(self, request):
        show_id = request.data.get('id')
        if not show_id:
            return Response({"error": "TV Show ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        add_to_watchlist = request.data.get('add_to_watchlist', False)

        if TVShow.objects.filter(tmdb_id=show_id).exists():
            if add_to_watchlist:
                # Add to watchlist if it already exists
                content_type = ContentType.objects.get_for_model(TVShow)
                watchlist_item, created = Watchlist.objects.get_or_create(
                    user=request.user,
                    content_type=content_type,
                    object_id=TVShow.objects.filter(tmdb_id=show_id).first().id,
                )
                if created:
                    return Response({"message": "TV Show added to watchlist"}, status=status.HTTP_201_CREATED)
                else:
                    return Response({"message": "TV Show already in watchlist"}, status=status.HTTP_200_OK)
            return Response({"error": "TV Show already exists"}, status=status.HTTP_400_BAD_REQUEST)
        
        show_poster = request.data.get('poster')
        show_backdrop = request.data.get('backdrop')

        is_anime = request.data.get('is_anime', False)
        # Add the URL base if poster or backdrop is provided
        if show_poster:
            show_poster = f"https://image.tmdb.org/t/p/original{show_poster}"
        if show_backdrop:
            show_backdrop = f"https://image.tmdb.org/t/p/original{show_backdrop}"

        # Queue the TV show creation as a background task using your existing function
        task_id = create_tvshow_async(
            tvshow_id=show_id, 
            tvshow_poster=show_poster, 
            tvshow_backdrop=show_backdrop, 
            is_anime=is_anime, 
            add_to_watchlist=add_to_watchlist, 
            user_id=request.user.id
        )
        
        # Return a response immediately with the task ID
        return Response({
            "message": "TV show creation has been queued",
            "task_id": str(task_id)
        }, status=status.HTTP_202_ACCEPTED)
    
    @extend_schema(
        summary="Get TV Show",
        description="Get a TV show by ID.",
        responses={200: TVShowSerializer}
    )
    def retrieve(self, request, pk=None):
        queryset = TVShow.objects.all()
        tv_show = get_object_or_404(queryset, pk=pk)
        serializer = TVShowSerializer(tv_show)
        return Response(serializer.data)
    
    @extend_schema(
        summary="Update TV Show",
        description="Update a TV show by ID.",
        request=TVShowSerializer,
        responses={200: TVShowSerializer}
    )
    def update(self, request, pk=None):
        tv_show = TVShow.objects.get(pk=pk)
        serializer = TVShowSerializer(tv_show, data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PopularTVShowsView(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Get Popular TV Shows",
        description="Retrieve the top 5 popular TV shows with poster URLs.",
        responses={200: OpenApiExample("Popular TV Shows", value=[
            {"name": "Show 1", "poster_path": "https://image.tmdb.org/t/p/w500/path_to_poster1"},
            {"name": "Show 2", "poster_path": "https://image.tmdb.org/t/p/w500/path_to_poster2"},
        ])}
    )
    def get(self, request):
        from django.core.cache import cache

        from custom_auth.services.popular_present import with_library

        cache_key = 'tmdb_popular_tvshows_v2'
        popular_shows = cache.get(cache_key)
        if popular_shows is None:
            popular_shows = TVShowsService().get_popular_shows()
            popular_shows = sorted(popular_shows['results'], key=lambda x: x['popularity'], reverse=True)[:10]
            for show in popular_shows:
                show['poster_path'] = tmdb_size(f"https://image.tmdb.org/t/p/original{show['poster_path']}", 'poster') if show.get('poster_path') else None
            cache.set(cache_key, popular_shows, 1800)
        # the shared list plus this viewer's library state (IMDb rating, seen / watchlist)
        return Response(with_library(TVShow, popular_shows, request.user), status=status.HTTP_200_OK)
    
class TVShowImagesView(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Get TV Show Pictures",
        description="Provides the TV show posters and backdrops in the create TV show page.",
        parameters=[
            OpenApiParameter(name="show_id", description="ID of the TV show to retrieve pictures for", required=True, type=int),
        ]
    )
    def get(self, request):
        show_id = request.GET.get('show_id')
        if not show_id:
            return Response({"error": "TV Show ID is required"}, status=status.HTTP_400_BAD_REQUEST)

        show = TVShowsService().get_show_images(show_id)
        if not show:
            return Response({"error": "TV Show not found"}, status=status.HTTP_404_NOT_FOUND)

        return Response(json.dumps(show), status=status.HTTP_200_OK)

class WatchlistTVShow(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Add TV Show to Watchlist",
        description="Add a TV show to the user's watchlist.",
        request=TVShowSerializer,
        responses={201: OpenApiExample("Watchlist TV Show", value={"message": "TV Show added to watchlist"})}
    )
    def post(self, request):
        show_id = request.data.get('id')
        if not show_id:
            return Response({"error": "TV Show ID is required"}, status=status.HTTP_400_BAD_REQUEST)

        content_type = ContentType.objects.get_for_model(TVShow)
        watchlist_item, created = Watchlist.objects.get_or_create(
            user=request.user,
            content_type=content_type,
            object_id=show_id,
        )
        if created:
            return Response({"message": "TV Show added to watchlist"}, status=status.HTTP_201_CREATED)
        else:
            return Response({"message": "TV Show already in watchlist"}, status=status.HTTP_200_OK)

    def delete(self, request):
        show_id = request.data.get('id')
        if not show_id:
            return Response({"error": "TV Show ID is required"}, status=status.HTTP_400_BAD_REQUEST)

        content_type = ContentType.objects.get_for_model(TVShow)
        try:
            watchlist_item = Watchlist.objects.get(
                user=request.user,
                content_type=content_type,
                object_id=show_id,
            )
            watchlist_item.delete()
            return Response({"message": "TV Show removed from watchlist"}, status=status.HTTP_204_NO_CONTENT)
        except Watchlist.DoesNotExist:
            return Response({"error": "TV Show not in watchlist"}, status=status.HTTP_404_NOT_FOUND)

# Add this new view to check task status

class TaskStatusView(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Check Task Status",
        description="Check the status of a background TV show creation task.",
        parameters=[
            OpenApiParameter(name="task_id", description="ID of the task to check", required=True, type=str),
        ],
        responses={
            200: OpenApiExample("Task Status", value={
                "complete": True,
                "success": True,
                "tv_show": {"id": 1, "title": "Show Name", "...": "other fields"}
            })
        }
    )
    def get(self, request):
        task_id = request.GET.get('task_id')
        if not task_id:
            return Response({"error": "Task ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        from django_q.models import Task
        try:
            task = Task.objects.get(id=task_id)
            
            response_data = {
                "complete": task.success is not None,
                "success": task.success if task.success is not None else None,
            }
            
            # If task is complete and successful, try to get the TV show
            if task.success and task.result:
                try:
                    # The result should be a TVShow object
                    tv_show = task.result
                    response_data["tv_show"] = TVShowSerializer(tv_show).data
                except Exception as e:
                    response_data["result"] = str(task.result)
                    response_data["error"] = str(e)
            elif not task.success and task.result:
                # If task failed, include error information
                response_data["error"] = str(task.result)
                
            return Response(response_data)
            
        except Task.DoesNotExist:
            # Django Q only stores a Task row once it finishes; until then it's still queued/running
            return Response({"complete": False, "success": None})

class EpisodeWatchedView(APIView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]
    
    def post(self, request, episode_id):
        episode = get_object_or_404(Episode.objects.select_related('season__show'), id=episode_id)
        show = episode.season.show
        watched = request.data.get('watched', True)
        season_number = request.data.get('season_number')
        episode_number = request.data.get('episode_number')
        mark_previous = request.data.get('mark_previous', False)
        
        marked_episodes = []
        
        # Handle marking as watched
        if watched:
            # Mark the selected episode as watched
            WatchedEpisode.objects.get_or_create(
                user=request.user,
                episode=episode
            )
            
            # If mark_previous is True and not a special (season 0), mark all previous episodes as watched
            if mark_previous and season_number != 0:
                previous_ids = list(Episode.objects.filter(
                    season=episode.season,
                    episode_number__lt=episode_number
                ).order_by('episode_number').values_list('id', flat=True))
                already_watched = set(WatchedEpisode.objects.filter(
                    user=request.user,
                    episode_id__in=previous_ids
                ).values_list('episode_id', flat=True))
                marked_episodes = [ep_id for ep_id in previous_ids if ep_id not in already_watched]
                WatchedEpisode.objects.bulk_create(
                    [WatchedEpisode(user=request.user, episode_id=ep_id) for ep_id in marked_episodes],
                    ignore_conflicts=True,
                )
                if marked_episodes:
                    from custom_auth.services.statistics import invalidate_stats_cache
                    invalidate_stats_cache(request.user.pk)
        else:
            # Remove the episode from watched episodes
            WatchedEpisode.objects.filter(
                user=request.user,
                episode=episode
            ).delete()
        
        # Per-season totals and watched counts in two grouped queries
        totals_by_season = dict(
            Episode.objects.filter(season__show=show)
            .values('season_id').annotate(n=Count('id')).values_list('season_id', 'n')
        )
        watched_by_season = dict(
            WatchedEpisode.objects.filter(user=request.user, episode__season__show=show)
            .values('episode__season_id').annotate(n=Count('id')).values_list('episode__season_id', 'n')
        )
        
        season_progress = {}
        for season_id in show.seasons.values_list('id', flat=True):
            total_episodes = totals_by_season.get(season_id, 0)
            watched_episodes = watched_by_season.get(season_id, 0)
            season_progress[season_id] = {
                'total': total_episodes,
                'watched': watched_episodes,
                'percentage': (watched_episodes / total_episodes) * 100 if total_episodes > 0 else 0
            }
        
        # Calculate subgroup progress for any subgroups this episode belongs to.
        # Filter by id (not by `episodes=`) so the counts span every episode in the subgroup.
        subgroup_progress = {}
        subgroups = EpisodeSubGroup.objects.filter(
            id__in=episode.sub_groups.values('id')
        ).annotate(
            total=Count('episodes', distinct=True),
            watched=Count(
                'episodes__watched_by',
                filter=Q(episodes__watched_by__user=request.user),
                distinct=True,
            ),
        )
        for subgroup in subgroups:
            if subgroup.total > 0:
                subgroup_progress[subgroup.id] = {
                    'total': subgroup.total,
                    'watched': subgroup.watched,
                    'percentage': (subgroup.watched / subgroup.total) * 100
                }
        
        # Calculate overall show progress
        total_episodes = sum(totals_by_season.values())
        watched_episodes = sum(watched_by_season.values())
        
        show_percentage = 0
        if total_episodes > 0:
            show_percentage = (watched_episodes / total_episodes) * 100
            
        show_progress = {
            'total': total_episodes,
            'watched': watched_episodes,
            'percentage': show_percentage
        }
        
        return Response({
            'success': True,
            'season_progress': season_progress,
            'show_progress': show_progress,
            'marked_episodes': marked_episodes,
            'subgroup_progress': subgroup_progress
        })

class TVShowReviewView(APIView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def _rating(self, value):
        try:
            rating = float(value)
        except (TypeError, ValueError):
            raise ValueError("Rating must be a number between 1 and 10")

        if not 1 <= rating <= 10:
            raise ValueError("Rating must be a number between 1 and 10")
        return rating

    def _date_added(self, value, existing=None):
        if not value:
            return existing.date_added if existing else timezone.now()

        try:
            review_date = timezone.datetime.strptime(value, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            raise ValueError("Invalid date format")

        today = timezone.localdate()
        if review_date > today:
            raise ValueError("Date cannot be in the future")
        if review_date == today:
            return existing.date_added if existing and timezone.localdate(existing.date_added) == today else timezone.now()
        return timezone.make_aware(timezone.datetime.combine(review_date, timezone.datetime.min.time()))

    def _target(self, tv_show_id, season_id, episode_subgroup_id, user):
        if not tv_show_id:
            raise ValueError("TV Show ID is required")
        if bool(season_id) == bool(episode_subgroup_id):
            raise ValueError("Provide exactly one of season_id or episode_subgroup_id")

        tv_show = get_object_or_404(TVShow, id=tv_show_id)
        if season_id:
            season = get_object_or_404(Season, id=season_id, show=tv_show)
            if not season.user_has_completed(user):
                raise ValueError(f"You must watch all episodes in {season} before reviewing")
            return tv_show, season, None

        subgroup = get_object_or_404(
            EpisodeSubGroup,
            id=episode_subgroup_id,
            parent_group__show=tv_show,
        )
        if not subgroup.user_has_completed(user):
            raise ValueError(f"You must watch all episodes in {subgroup} before reviewing")
        return tv_show, None, subgroup

    def _serialize(self, review):
        return {
            'id': review.id,
            'user': review.user.username,
            'rating': review.rating,
            'review_text': review.review_text,
            'date_added': review.date_added,
            'tv_show_id': review.object_id,
            'season_id': review.season_id,
            'episode_subgroup_id': review.episode_subgroup_id,
            'season': review.season.title if review.season else None,
            'episode_subgroup': review.episode_subgroup.name if review.episode_subgroup else None,
        }

    def post(self, request):
        try:
            rating = self._rating(request.data.get('rating'))
            tv_show, season, subgroup = self._target(
                request.data.get('tv_show_id'),
                request.data.get('season_id'),
                request.data.get('episode_subgroup_id'),
                request.user,
            )
            content_type = ContentType.objects.get_for_model(TVShow)
            review = Review.objects.filter(
                user=request.user,
                content_type=content_type,
                object_id=tv_show.id,
                season=season,
                episode_subgroup=subgroup,
            ).first()

            created = review is None
            if created:
                review = Review(
                    user=request.user,
                    content_type=content_type,
                    object_id=tv_show.id,
                    season=season,
                    episode_subgroup=subgroup,
                )

            review.rating = rating
            review.review_text = request.data.get('review_text', '')
            review.save()
            review.date_added = self._date_added(request.data.get('date_added'), review if not created else None)
            review.save()
            payload = self._serialize(review)
            payload['message'] = 'Review created successfully' if created else 'Review updated successfully'
            payload['review_id'] = review.id
            return Response(payload, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
        except ValueError as error:
            return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    def put(self, request):
        review_id = request.data.get('review_id')
        if not review_id:
            return Response({"error": "Review ID is required"}, status=status.HTTP_400_BAD_REQUEST)

        content_type = ContentType.objects.get_for_model(TVShow)
        review = get_object_or_404(Review, id=review_id, user=request.user, content_type=content_type)
        try:
            if review.season and not review.season.user_has_completed(request.user):
                raise ValueError(f"You must watch all episodes in {review.season} before reviewing")
            if review.episode_subgroup and not review.episode_subgroup.user_has_completed(request.user):
                raise ValueError(f"You must watch all episodes in {review.episode_subgroup} before reviewing")

            review.rating = self._rating(request.data.get('rating'))
            review.review_text = request.data.get('review_text', '')
            review.date_added = self._date_added(request.data.get('date_added'), review)
            review.save()
            payload = self._serialize(review)
            payload['message'] = 'Review updated successfully'
            payload['review_id'] = review.id
            return Response(payload)
        except ValueError as error:
            return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request):
        review_id = request.data.get('review_id')
        if not review_id:
            return Response({"error": "Review ID is required"}, status=status.HTTP_400_BAD_REQUEST)

        content_type = ContentType.objects.get_for_model(TVShow)
        review = get_object_or_404(Review, id=review_id, user=request.user, content_type=content_type)
        review.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get(self, request):
        tv_show_id = request.query_params.get('tv_show_id')
        season_id = request.query_params.get('season_id')
        episode_subgroup_id = request.query_params.get('episode_subgroup_id')

        if not tv_show_id:
            return Response({"error": "TV Show ID is required"}, status=status.HTTP_400_BAD_REQUEST)

        tv_show = get_object_or_404(TVShow, id=tv_show_id)
        content_type = ContentType.objects.get_for_model(TVShow)
        reviews = Review.objects.filter(
            content_type=content_type,
            object_id=tv_show.id,
        ).select_related('user', 'season', 'episode_subgroup')
        if season_id:
            reviews = reviews.filter(season_id=season_id)
        if episode_subgroup_id:
            reviews = reviews.filter(episode_subgroup_id=episode_subgroup_id)
        return Response([self._serialize(review) for review in reviews])

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def tv_show_recommendations(request):
    """Get personalized TV show recommendations for the current user"""
    from custom_auth.services.recommendation_cache import SCOPE_TVSHOWS, get_cached, set_cached
    from custom_auth.services.recommendation_present import present_tvshows

    limit = query_int(request.GET, 'limit', 10, minimum=1, maximum=50)
    cached = get_cached(SCOPE_TVSHOWS, request.user.id, limit)
    if cached is not None:
        return Response(present_tvshows(cached))

    recommender = TVShowRecommender()
    recommendations = recommender.get_recommendations_for_user(request.user.id, limit)
    
    # Format the response data
    data = []
    for show, score in recommendations:
        data.append({
            'id': show.id,
            'tmdb_id': show.tmdb_id,
            'title': show.title,
            'poster': tmdb_size(show.poster, 'poster'),
            'first_air_date': show.first_air_date,
            'rating': show.rating,
            'score': score
        })
    
    return Response(present_tvshows(set_cached(SCOPE_TVSHOWS, request.user.id, limit, data)))
