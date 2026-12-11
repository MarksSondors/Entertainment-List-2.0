"""Data for the statistics page: one tab per media type the user has data for.

Everything the page shows is computed here, so the template only lays it out:
bars carry their share of the largest value in their chart (``pct``), long
lists are cut to size, and each tab has a slice for all time and one for every
year with activity. The result is cached per user and dropped whenever a
review, watchlist entry or watched episode changes.

Ratings follow local review dates and count each title once: a title's
reviews in the period are averaged (TV season and subgroup ratings too). TV
hours follow episode watch dates, rated or not. Days with more than
``BULK_DAY`` episodes are a back catalogue logged in one go, not viewing, so
they count in the totals but stay out of the monthly chart and the streak.
"""

import logging
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import mean, median

from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db.models.functions import ExtractYear
from django.urls import reverse
from django.utils import timezone

from books.models import Book
from custom_auth.models import MediaPerson, Review, Watchlist, WatchlistEvent
from games.models import Game
from movies.models import Movie
from tvshows.models import TVShow, WatchedEpisode

logger = logging.getLogger(__name__)

STATS_CACHE_TIMEOUT = 60 * 60 * 24  # 24 hours
FEW = 5             # below this many titles a period is a plain list, not charts
BULK_DAY = 50       # more episodes than this on one day = logged in bulk
PEOPLE_MIN = 3      # titles a person needs for "Highest rated"
KEYWORD_MIN = 8     # titles a keyword needs to be listed (TMDB keywords are noisy below that)
LIST_HEAD = 8       # rows shown before "Show all"
PEOPLE_TOP = 10
MONTH_LETTERS = 'JFMAMJJASOND'
MONTH_NAMES = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')

# key, model, tab label, one title, many titles, (people heading, MediaPerson role)
MEDIA = (
    ('movies', Movie, 'Movies', 'film', 'films', (('Directors', 'Director'), ('Actors', 'Actor'))),
    ('tvshows', TVShow, 'TV', 'show', 'shows', (('Actors', 'Actor'),)),
    ('games', Game, 'Games', 'game', 'games', ()),
    ('books', Book, 'Books', 'book', 'books', (('Authors', 'Author'),)),
)
# explorer folders each media type has (explorer/tree.py)
EXPLORER_FOLDERS = {
    'movies': {'genres', 'countries', 'decades'},
    'tvshows': {'genres', 'countries', 'decades'},
    'books': {'genres', 'decades'},
    'games': {'genres', 'decades'},
}


def _stats_cache_key(user_id):
    """Cache key for a user's statistics (v3: the server-rendered page)."""
    return f'stats_v3_user_{user_id}'


def invalidate_stats_cache(user_id):
    """Delete cached statistics after reviews, watchlists or episode watches change."""
    cache.delete(_stats_cache_key(user_id))
    logger.debug(f'Invalidated stats cache for user {user_id}')


# ── small helpers ──

def _avg(values):
    return round(sum(values) / len(values), 1) if values else None


def _signed(value, digits=0):
    """+3, −0.4 (a real minus sign), ±0."""
    value = round(value, digits) if digits else round(value)
    if not value:
        return '±0'
    text = f'{abs(value):.{digits}f}'
    return ('+' if value > 0 else '−') + text


def _fmt(value):
    return '' if value is None else f'{value:.1f}'


def _with_pct(rows, key='count'):
    """Give each row its share (0-100) of the largest value, for its bar."""
    top = max((row[key] for row in rows), default=0)
    for row in rows:   # a non-zero value always shows a sliver, not a hairline
        row['pct'] = max(2.0, round(100 * row[key] / top, 1)) if top and row[key] else 0
    return rows


def _split(rows, head=LIST_HEAD):
    """First rows, then the rest for "Show all"; a single leftover row is shown, not hidden."""
    if len(rows) <= head + 1:
        return {'head': rows, 'rest': [], 'total': len(rows)}
    return {'head': rows[:head], 'rest': rows[head:], 'total': len(rows)}


def _explore(key, folder, value):
    if folder not in EXPLORER_FOLDERS[key]:
        return ''
    return f'/explorer/#/{key}/{folder}/{value}?f.reviewed_by_me=1'


def _url(obj):
    if isinstance(obj, Book):
        return reverse('books:book_page', args=[obj.pk])
    return obj.get_absolute_url()


# ── fetching (a handful of queries per media type) ──

def _fetch_reviews(user, content_type, model):
    """{object_id: [(rating, local datetime), ...]} for titles that still exist."""
    reviews = defaultdict(list)
    rows = Review.objects.filter(user=user, content_type=content_type).values_list(
        'object_id', 'rating', 'date_added',
    )
    for oid, rating, when in rows:
        reviews[oid].append((float(rating), timezone.localtime(when)))
    alive = set(model.objects.filter(id__in=list(reviews)).values_list('id', flat=True))
    return {oid: rows for oid, rows in reviews.items() if oid in alive}


def _fetch_items(model, ids):
    """Title, link, year, genres, countries, keywords, runtime and IMDb rating per title."""
    date_field = {TVShow: 'first_air_date', Book: 'published_date'}.get(model, 'release_date')
    screen = model in (Movie, TVShow)
    related = ['genres', 'countries', 'keywords'] if screen else ['genres']
    items = {}
    queryset = (
        model.objects.filter(id__in=list(ids))
        .prefetch_related(*related)
        .annotate(release_year=ExtractYear(date_field))
    )
    for obj in queryset:
        imdb = getattr(obj, 'imdb_rating', None)
        items[obj.id] = {
            'title': obj.title,
            'url': _url(obj),
            'year': obj.release_year,
            'genres': [(g.id, g.name) for g in obj.genres.all()],
            'countries': [(c.id, c.name) for c in obj.countries.all()] if screen else [],
            'keywords': sorted({k.name for k in obj.keywords.all()}) if screen else [],
            'runtime': obj.runtime if model is Movie else None,
            'imdb': float(imdb) if imdb is not None else None,
        }
    return items


def _fetch_people(model, content_type, ids, roles):
    """[(object_id, role, name, person_id), ...] for the roles the tab lists."""
    if not roles or not ids:
        return []
    rows = list(
        MediaPerson.objects.order_by().filter(
            content_type=content_type, object_id__in=list(ids), role__in=roles,
        ).values_list('object_id', 'role', 'person__name', 'person_id')
    )
    if model is Book:
        rows.extend(
            (book.pk, 'Author', author.name, author.pk)
            for book in Book.objects.filter(pk__in=list(ids)).prefetch_related('authors')
            for author in book.authors.all()
        )
    return rows


def _fetch_episode_log(user):
    """[(local date, runtime minutes, show id), ...] and the set of bulk-logged days."""
    rows = WatchedEpisode.objects.filter(user=user).values_list(
        'watched_date', 'episode__runtime', 'episode__season__show_id',
    )
    log = [
        (timezone.localtime(when).date(), runtime or 0, show)
        for when, runtime, show in rows if when
    ]
    per_day = Counter(day for day, _, _ in log)
    bulk = {day for day, n in per_day.items() if n > BULK_DAY}
    return log, bulk


def _wait_text(rated, added, days, many):
    """'12 of the 40 films you added have been rated, a median of 5 days after adding.'"""
    if not rated:
        return ''
    after = f"{days} day{'' if days == 1 else 's'} after adding"
    if rated == 1:
        head = f'1 of the {added} {many} you added has been rated'
        return head + (', the same day you added it.' if days == 0 else f', {after}.')
    head = f'{rated} of the {added} {many} you added have been rated'
    if days == 0:
        return head + ', at least half of them the same day you added them.'
    return head + f', a median of {after}.'


def _watchlist(user, content_type, reviews, many):
    """What is on the watchlist now, how old it is, and how soon added titles get rated."""
    now = timezone.now()
    added = list(
        Watchlist.objects.filter(user=user, content_type=content_type)
        .values_list('date_added', flat=True)
    )
    ages = [(now - when).days for when in added]
    buckets = (('Under a month', 0, 30), ('1-6 months', 30, 182),
               ('6-12 months', 182, 365), ('Over a year', 365, None))
    rows = [
        {'name': label, 'count': sum(1 for a in ages if a >= low and (high is None or a < high))}
        for label, low, high in buckets
    ]
    first_add = {}
    events = WatchlistEvent.objects.filter(
        user=user, content_type=content_type, action='add',
    ).order_by('date').values_list('object_id', 'date')
    for oid, when in events:
        first_add.setdefault(oid, when)
    waits = []
    for oid, when in first_add.items():
        later = [day for _, day in reviews.get(oid, ()) if day > when]
        if later:
            waits.append((min(later) - when).days)
    return {
        'now': len(added),
        'added': len(first_add),
        'rated': len(waits),
        'median_days': round(median(waits)) if waits else None,
        'wait_text': _wait_text(len(waits), len(first_add), round(median(waits)) if waits else None, many),
        'oldest': timezone.localtime(min(added)).date() if added else None,
        'ages': _with_pct([dict(r, note='', aria=f"{r['name']}: {r['count']}") for r in rows]),
    }


# ── one period (all time or one year) ──

def _months(year, days):
    """(year, month) columns: the whole span for all time, Jan-Dec (or to now) for a year."""
    today = timezone.localdate()
    if year is not None:
        last = today.month if year == today.year else 12
        return [(year, m) for m in range(1, last + 1)]
    if not days:
        return []
    first, last = min(days), max(days)
    months, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def _columns(months, values, year):
    """Columns for a monthly chart; all-time charts label January with its year."""
    cols = []
    for i, (y, m) in enumerate(months):
        if year is not None:
            label = MONTH_LETTERS[m - 1]
        elif m == 1 or (i == 0 and m <= 8):
            label = str(y)
        else:
            label = ''
        cols.append({'label': label, 'name': f'{MONTH_NAMES[m - 1]} {y}', 'value': values.get((y, m), 0)})
    _with_pct(cols, 'value')
    for col in cols:
        col['bar'] = col['pct']
        col['top'] = round(100 - col['pct'], 1)
    return cols


def _streak(days):
    """Longest run of consecutive days: {'days', 'start', 'end'}."""
    best, start, prev, run_start = None, None, None, None
    for day in sorted(days):
        if prev is None or day - prev != timedelta(days=1):
            run_start = day
        length = (day - run_start).days + 1
        if best is None or length > best['days']:
            best = {'days': length, 'start': run_start, 'end': day}
        prev = day
    return best


def _bar_row(name, count, avg, many, url=''):
    return {'name': name, 'count': count, 'avg': avg, 'note': _fmt(avg), 'url': url,
            'aria': f'{name}: {count} {many}, average {_fmt(avg)}'}


def _grouped(key, many, rated, items, field, folder):
    """Count and average per genre / country: [{'name', 'count', 'avg', 'url', 'pct'}]."""
    ratings, names = defaultdict(list), {}
    for oid, (rating, _) in rated.items():
        for gid, name in items[oid][field]:
            ratings[gid].append(rating)
            names[gid] = name
    rows = [_bar_row(names[gid], len(r), _avg(r), many, _explore(key, folder, gid))
            for gid, r in ratings.items()]
    rows.sort(key=lambda row: (-row['count'], row['name'].casefold()))
    return _with_pct(rows)


def _people(rated, people, role, many):
    per = defaultdict(lambda: {'name': '', 'ratings': []})
    seen = set()
    for oid, row_role, name, pid in people:
        if row_role != role or oid not in rated or (pid, oid) in seen:
            continue
        seen.add((pid, oid))
        per[pid]['name'] = name
        per[pid]['ratings'].append(rated[oid][0])
    rows = [
        {'name': p['name'], 'count': len(p['ratings']), 'avg': _avg(p['ratings']), 'id': pid}
        for pid, p in per.items()
    ]
    by_count = sorted(rows, key=lambda r: (-r['count'], -r['avg'], r['name'].casefold()))[:PEOPLE_TOP]
    by_rating = sorted(
        (r for r in rows if r['count'] >= PEOPLE_MIN),
        key=lambda r: (-r['avg'], -r['count'], r['name'].casefold()),
    )[:PEOPLE_TOP]
    # links only for the rows shown: reverse() per credited actor took seconds
    by_count = [_bar_row(r['name'], r['count'], r['avg'], many, reverse('person_detail', args=[r['id']]))
                for r in by_count]
    by_rating = [_bar_row(r['name'], r['count'], r['avg'], many, reverse('person_detail', args=[r['id']]))
                 for r in by_rating]
    return {'by_count': _with_pct(by_count), 'by_rating': by_rating}


def _title_row(items, oid, rating, when):
    item = items[oid]
    return {'name': item['title'], 'url': item['url'], 'date': when.date(),
            'rating': f'{rating:g}' if rating == int(rating) else f'{rating:.1f}'}


def _slice(spec, reviews, items, people, episodes, year, first_seen):
    key, model, _, one, many, people_roles = spec
    rated = {}
    for oid, rows in reviews.items():
        rows = [(r, d) for r, d in rows if year is None or d.year == year]
        if rows:
            rated[oid] = (sum(r for r, _ in rows) / len(rows), max(d for _, d in rows))
    ratings = [r for r, _ in rated.values()]
    out = {
        'year': year,
        'titles': len(rated),
        'avg': _avg(ratings),
        'hours': None,
        'runtime_missing': 0,
        'few': [],
    }

    # TV: the episode log, rated or not
    if model is TVShow:
        log, bulk, show_items = episodes
        eps = [e for e in log if year is None or e[0].year == year]
        minutes = defaultdict(int)
        count = Counter()
        for day, mins, show in eps:
            minutes[show] += mins
            count[show] += 1
        shows = [
            {'name': show_items[s]['title'], 'url': show_items[s]['url'],
             'count': round(m / 60), 'note': str(count[s]),
             'aria': f"{show_items[s]['title']}: {round(m / 60)} hours, {count[s]} episodes"}
            for s, m in minutes.items() if s in show_items and m
        ]
        shows.sort(key=lambda r: (-r['count'], r['name'].casefold()))
        bulk_days = sorted(d for d in bulk if year is None or d.year == year)
        out['hours'] = round(sum(m for _, m, _ in eps) / 60)
        out['tv'] = {
            'episodes': len(eps),
            'shows': _split(_with_pct(shows)),
            'streak': _streak({d for d, _, _ in eps if d not in bulk}),
            'bulk_days': bulk_days,
            'bulk_episodes': sum(1 for d, _, _ in eps if d in bulk),
        }
        per_month = defaultdict(int)
        for day, mins, _ in eps:
            if day not in bulk:
                per_month[(day.year, day.month)] += mins
        per_month = {k: round(v / 60) for k, v in per_month.items()}
        out['monthly'] = _columns(_months(year, [d for d, _, _ in eps if d not in bulk]), per_month, year)
        out['monthly_unit'] = 'hours'
    else:
        per_month = Counter((d.year, d.month) for _, d in rated.values())
        out['monthly'] = _columns(_months(year, [d.date() for _, d in rated.values()]), per_month, year)
        out['monthly_unit'] = many
    peak = max(out['monthly'], key=lambda c: c['value'], default=None)
    out['monthly_peak'] = peak if peak and peak['value'] else None
    if out['monthly_peak']:
        unit = 'hours' if model is TVShow else many
        out['monthly_aria'] = f"Busiest month: {peak['name']}, {peak['value']} {unit}"
    if model is Movie:
        out['hours'] = round(sum(items[o]['runtime'] or 0 for o in rated) / 60)
        out['runtime_missing'] = sum(1 for o in rated if not items[o]['runtime'])

    if len(rated) < FEW:
        out['few'] = [_title_row(items, oid, r, d) for oid, (r, d) in
                      sorted(rated.items(), key=lambda kv: kv[1][1], reverse=True)]
        return out

    # Ratings: whole-number bins 1-10 (a TV show's average goes in the bin below)
    bins = Counter(min(10, max(1, int(r))) for r in ratings)
    dist = _with_pct([{'label': str(b), 'name': f'{b}', 'value': bins.get(b, 0)} for b in range(1, 11)], 'value')
    for col in dist:   # 80% at most, so the count fits over the tallest column
        col['bar'] = round(col['pct'] * 0.8, 1)
        col['top'] = round(100 - col['bar'], 1)
        col['text_y'] = round(col['top'] - 4, 1)
    out['distribution'] = dist
    peak = max(dist, key=lambda c: c['value'])
    out['distribution_aria'] = f"Your most common rating is {peak['label']}, given to {peak['value']} {many}"

    out['genres'] = _split(_grouped(key, many, rated, items, 'genres', 'genres'))
    out['countries'] = _split(_grouped(key, many, rated, items, 'countries', 'countries'))
    decades = defaultdict(list)
    for oid, (r, _) in rated.items():
        if items[oid]['year']:
            decades[items[oid]['year'] // 10 * 10].append(r)
    out['decades'] = _with_pct([
        _bar_row(f'{d}s', len(r), _avg(r), many, _explore(key, 'decades', d))
        for d, r in sorted(decades.items())
    ])

    out['people'] = []
    for heading, role in people_roles:
        lists = _people(rated, people, role, many)
        if lists['by_count']:
            out['people'].append({'heading': heading, 'role': role.lower(), **lists})

    # You vs IMDb
    pairs = [(oid, r, items[oid]['imdb']) for oid, (r, _) in rated.items() if items[oid]['imdb'] is not None]
    if pairs:
        rows = [
            {'name': items[oid]['title'], 'url': items[oid]['url'], 'mine': f'{r:g}' if r == int(r) else f'{r:.1f}',
             'imdb': f'{i:.1f}', 'delta': round(r - i, 1), 'gap': _signed(r - i, 1)}
            for oid, r, i in pairs
        ]
        deltas = [r - i for _, r, i in pairs]
        gap = round(mean(deltas), 2)
        out['imdb'] = {
            'compared': len(pairs),
            'mean': gap,
            'mean_text': (f'{abs(gap):.2f} above' if gap > 0 else f'{abs(gap):.2f} below') if gap else 'the same as',
            'close': sum(1 for d in deltas if abs(d) < 1),
            'higher': sorted((x for x in rows if x['delta'] >= 1), key=lambda x: (-x['delta'], x['name']))[:5],
            'lower': sorted((x for x in rows if x['delta'] <= -1), key=lambda x: (x['delta'], x['name']))[:5],
        }

    keywords = defaultdict(list)
    for oid, (r, _) in rated.items():
        for name in items[oid]['keywords']:
            keywords[name].append(r)
    ranked = sorted(
        ({'name': n, 'count': len(r), 'avg': _avg(r)} for n, r in keywords.items() if len(r) >= KEYWORD_MIN),
        key=lambda x: (-x['avg'], -x['count'], x['name']),
    )
    rows = [_bar_row(k['name'], k['count'], k['avg'], many) for k in ranked]
    out['keywords'] = {'high': rows[:8], 'low': rows[::-1][:5]} if len(rows) >= 10 else {}

    if year is not None:
        order = sorted(rated.items(), key=lambda kv: (-kv[1][0], kv[1][1]))
        best = [_title_row(items, oid, r, d) for oid, (r, d) in order[:5]]
        low = [_title_row(items, oid, r, d) for oid, (r, d) in reversed(order[5:])][:3]
        new_countries = sorted(
            {name for oid in rated for cid, name in items[oid]['countries']
             if first_seen['countries'].get(cid, year) == year}
        )
        new_people = {
            pid for oid, role, _, pid in people
            if oid in rated and role == people_roles[0][1] and first_seen['people'].get(pid) == year
        } if people_roles else set()
        out['highlights'] = {
            'best': best, 'low': low,
            'new_people': len(new_people),
            'new_people_label': people_roles[0][0].lower() if people_roles else '',
            'new_countries': new_countries,
        }
    return out


def _first_seen(reviews, items, people):
    """The year each country and person first turned up in a rating."""
    first_title = {oid: min(d for _, d in rows).year for oid, rows in reviews.items()}
    countries, persons = {}, {}
    for oid, y in first_title.items():
        for cid, _ in items[oid]['countries']:
            countries[cid] = min(y, countries.get(cid, y))
    for oid, _, _, pid in people:
        if oid in first_title:
            persons[pid] = min(first_title[oid], persons.get(pid, first_title[oid]))
    return {'countries': countries, 'people': persons}


def _tab(user, spec):
    key, model, label, one, many, people_roles = spec
    content_type = ContentType.objects.get_for_model(model)
    reviews = _fetch_reviews(user, content_type, model)
    episodes = None
    log = []
    if model is TVShow:
        log, bulk = _fetch_episode_log(user)
        shows = {s for _, _, s in log} | set(reviews)
        show_items = {
            s.id: {'title': s.title, 'url': s.get_absolute_url()}
            for s in TVShow.objects.filter(id__in=list(shows)).only('id', 'title', 'tmdb_id')
        }
        episodes = (log, bulk, show_items)
    watchlist = _watchlist(user, content_type, reviews, many)
    if not reviews and not log and not watchlist['now'] and not watchlist['added']:
        return None
    items = _fetch_items(model, reviews)
    reviews = {oid: rows for oid, rows in reviews.items() if oid in items}
    people = _fetch_people(model, content_type, reviews, [role for _, role in people_roles])
    first_seen = _first_seen(reviews, items, people)
    years = sorted(
        {d.year for rows in reviews.values() for _, d in rows} | {d.year for d, _, _ in log},
        reverse=True,
    )
    slices = {'all': _slice(spec, reviews, items, people, episodes, None, first_seen)}
    for y in years:
        slices[str(y)] = _slice(spec, reviews, items, people, episodes, y, first_seen)
    for y in years:
        prev = slices.get(str(y - 1))
        cur = slices[str(y)]
        if prev:
            cur['vs'] = {
                'year': y - 1,
                'titles': _signed(cur['titles'] - prev['titles']),
                'hours': _signed(cur['hours'] - prev['hours']) if cur['hours'] is not None else '',
                'avg': _signed(cur['avg'] - prev['avg'], 1) if cur['avg'] and prev['avg'] else '',
            }
    return {
        'key': key, 'label': label, 'one': one, 'many': many,
        'years': years,
        'slices': slices,
        'watchlist': watchlist,
    }


def get_all_stats(user):
    """{'tabs': [...]} with a tab for each media type the user has data for. Cached per user."""
    cache_key = _stats_cache_key(user.id)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    result = {'tabs': [tab for tab in (_tab(user, spec) for spec in MEDIA) if tab]}
    cache.set(cache_key, result, STATS_CACHE_TIMEOUT)
    return result
