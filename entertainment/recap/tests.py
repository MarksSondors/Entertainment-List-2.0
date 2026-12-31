"""The yearly recap: who can open it and when, its files, the site's own pages, and the two notifications."""
import datetime
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_q.models import Schedule

from custom_auth.models import Review, Watchlist
from movies.models import Movie
from notifications.models import PushSubscription
from recap import tasks
from recap.admin import RecapAdmin
from recap.models import Recap, RecapEntry

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
HOUR = datetime.timedelta(hours=1)


class Package:
    """A small package on disk, written the way the builder writes it."""

    def write(self, version='v1', people=('ann', 'bob'), opens=None, **extra):
        opens = opens or timezone.now() + HOUR
        folder = Path(self.root) / '2026' / version
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'deck.html').write_text('<html><script>/*BOOT*/</script></html>')
        for name in ('deck-group.json', 'wrap.js', 'card.js', 'card.css', 'icon.png', 'steam.png', 'clip.mp4',
                     *(f'deck-{p}.json' for p in people), *(f'badge-{p}.png' for p in people)):
            (folder / name).write_text('0123456789')
        manifest = {
            'year': 2026, 'name': 'Kebab 2026', 'opens_at': opens.isoformat(), 'teaser_at': None,
            'row_until': (opens + 8 * 24 * HOUR).isoformat(), 'window_until': (opens + 30 * 24 * HOUR).isoformat(),
            'remind_at': (opens + 72 * HOUR).isoformat(),
            'texts': {'tag': 'Tear here.', 'tag_soon': 'Not yet.', 'ready': 'It is ready.', 'row': 'Your year', 'decks': {'ann': 'about ann'},
                      'push': {'title': 'Ready', 'body': 'The awards.'}, 'reminder': {'title': 'Cold', 'body': 'Still wrapped.'}},
            'watchable': extra.pop('watchable', {}),
            'people': {p: {'deck': f'deck-{p}.json', 'badge': f'badge-{p}.png', 'card': {'u': p}, 'push': f'For {p}.' if p == 'ann' else ''} for p in people},
            **extra}
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        return folder

    def install(self, version='v1', preview=None):
        args = [] if preview is None else ['--preview', *preview]
        call_command('recap_install', '2026', version, *args, stdout=open('/dev/null', 'w'))
        return Recap.objects.get(year=2026)


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class RecapTests(Package, TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        override = override_settings(RECAP_ROOT=Path(tmp.name))
        override.enable()
        self.addCleanup(override.disable)
        make = get_user_model().objects.create_user
        # cat is staff and logged nothing that year: no deck, and no early look for being staff
        self.ann, self.bob, self.cat = (make(username=n, email=f'{n}@example.test', password='x', is_staff=n == 'cat') for n in ('ann', 'bob', 'cat'))

    def get(self, user, name, *args):
        self.client.force_login(user)
        return self.client.get(reverse(name, args=args))

    def file(self, user, name, version='v1'):
        return self.get(user, 'recap_file', 2026, version, name).status_code

    def open_now(self, recap):
        Recap.objects.filter(pk=recap.pk).update(opens_at=timezone.now() - HOUR)
        recap.refresh_from_db()

    # ---- who and when
    def test_closed_to_everyone_but_previewers(self):
        self.write()
        self.install(preview=['ann'])
        self.assertEqual(self.get(self.ann, 'recap_page', 2026).status_code, 200)
        self.assertEqual(self.get(self.ann, 'recap_card', 2026, 'bob').status_code, 200)
        for user in (self.bob, self.cat):
            for name, args in (('recap_page', [2026]), ('recap_card', [2026, 'ann']), ('recap_file', [2026, 'v1', 'icon.png'])):
                self.assertEqual(self.get(user, name, *args).status_code, 404, (user, name))
            for name in ('recap_event', 'recap_watchlist'):
                self.assertEqual(self.client.post(reverse(name, args=[2026])).status_code, 404)

    def test_needs_a_login(self):
        self.write()
        self.open_now(self.install())
        for name, args in (('recap_page', [2026]), ('recap_file', [2026, 'v1', 'icon.png']), ('recap_card', [2026, 'ann'])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 302)

    def test_after_opening_everyone_gets_the_group_and_only_their_own_deck(self):
        self.write()
        recap = self.install(preview=['ann'])
        # an early viewer gets the same decks as after the opening
        self.assertEqual([self.file(self.ann, 'deck-ann.json'), self.file(self.ann, 'deck-group.json'), self.file(self.ann, 'deck-bob.json')], [200, 200, 404])
        self.assertNotIn('deck-bob', self.get(self.ann, 'recap_page', 2026).content.decode())
        self.open_now(recap)
        for user, own, other in ((self.ann, 'deck-ann.json', 'deck-bob.json'), (self.bob, 'deck-bob.json', 'deck-ann.json')):
            self.assertEqual([self.file(user, own), self.file(user, 'deck-group.json'), self.file(user, other)], [200, 200, 404])
        page = self.get(self.cat, 'recap_page', 2026).content.decode()
        self.assertIn('Everyone', page)
        self.assertNotIn('deck-ann', page)

    def test_files_stay_inside_the_package(self):
        self.write()
        self.open_now(self.install())
        (Path(self.root) / 'secret.txt').write_text('no')
        for name in ('manifest.json', 'deck.html', '..', 'nothing.png'):
            self.assertEqual(self.file(self.ann, name), 404, name)
        self.client.force_login(self.ann)
        for path in ('/kebab/2026/f/v1/..%2f..%2fsecret.txt', '/kebab/2026/f/v1/../../secret.txt'):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    def test_video_in_pieces(self):
        self.write()
        self.open_now(self.install())
        self.client.force_login(self.ann)
        url = reverse('recap_file', args=[2026, 'v1', 'clip.mp4'])
        for asked, body, where in (('bytes=0-1', b'01', 'bytes 0-1/10'), ('bytes=7-', b'789', 'bytes 7-9/10'),
                                   ('bytes=-2', b'89', 'bytes 8-9/10'), ('bytes=5-99', b'56789', 'bytes 5-9/10')):
            r = self.client.get(url, headers={'Range': asked})
            self.assertEqual((r.status_code, r.content, r['Content-Range']), (206, body, where))
        self.assertEqual(self.client.get(url, headers={'Range': 'bytes=50-'}).status_code, 416)
        self.assertIn('private', self.client.get(url)['Cache-Control'])

    def test_a_name_cannot_end_the_script(self):
        self.write()
        recap = self.install()
        self.open_now(recap)
        recap.texts['decks']['Everyone'] = '</script><b>'
        recap.save()
        self.assertNotIn('</script><b>', self.get(self.ann, 'recap_page', 2026).content.decode())

    # ---- what the site's pages show
    def test_discover_before_open_and_after(self):
        self.write()
        recap = self.install(preview=['ann'])
        window, row = 'class="window el-rc"', 'el-rc-row'
        self.assertIn(window, self.get(self.ann, 'discover_page').content.decode())
        self.assertNotIn('el-rc', self.get(self.bob, 'discover_page').content.decode())

        self.client.force_login(self.ann)
        self.post('recap_event', event='finished')
        self.assertIn(row, self.client.get(reverse('discover_page')).content.decode())

        self.open_now(recap)   # what a previewer watched does not count
        Review.objects.all().delete()
        RecapEntry.objects.filter(user=self.ann).update(finished_at=timezone.now() - 2 * HOUR)
        html = self.get(self.ann, 'discover_page').content.decode()
        self.assertIn(window, html)
        self.assertNotIn('recapFound', html)
        self.post('recap_event', event='finished')
        html = self.client.get(reverse('discover_page')).content.decode()
        self.assertIn(row, html)
        self.assertIn('Found New Hardware', html)
        self.post('recap_event', event='badge')
        self.assertNotIn('Found New Hardware', self.client.get(reverse('discover_page')).content.decode())

    def test_teaser_shows_the_wrapper_and_nothing_else(self):
        self.write(teaser_at=(timezone.now() - HOUR).isoformat())
        self.install()
        html = self.get(self.bob, 'discover_page').content.decode()
        self.assertIn('Not yet.', html)
        self.assertEqual(html.count('/kebab/2026/f/'), 1)
        self.assertRegex(html, r'data-recap-left="3\d\d\d"')
        self.assertNotIn('data-recap-open', html)
        self.assertNotIn('data-href="/kebab', html)
        self.assertEqual(self.file(self.bob, 'wrap.js'), 200)
        for name in ('icon.png', 'card.js', 'deck-bob.json', 'deck-group.json', 'badge-bob.png'):
            self.assertEqual(self.file(self.bob, name), 404, name)
        self.assertEqual(self.get(self.bob, 'recap_page', 2026).status_code, 404)

    def test_no_teaser_no_wrapper(self):
        self.write()
        self.install()
        self.assertEqual(self.file(self.bob, 'wrap.js'), 404)

    def test_the_notification_can_go_out_after_the_opening(self):
        later = timezone.now() + 15 * HOUR
        self.write(announce_at=later.isoformat())
        recap = self.install()
        self.assertEqual(Schedule.objects.get(name='Recap 2026: announce').next_run, later)
        self.assertLess(recap.opens_at, later)

    def test_discover_forgets_it_in_the_end(self):
        self.write()
        recap = self.install()
        self.open_now(recap)
        Recap.objects.update(window_until=timezone.now() - HOUR)
        self.assertNotIn('el-rc', self.get(self.ann, 'discover_page').content.decode())

    def test_badge_on_profiles(self):
        self.write()
        recap = self.install()
        url = reverse('recap_card', args=[2026, 'ann'])
        self.assertNotIn(url, self.get(self.bob, 'profile_with_username', 'ann').content.decode())
        self.open_now(recap)
        self.assertIn(url, self.get(self.bob, 'profile_with_username', 'ann').content.decode())
        self.assertNotIn('el-rc-badge', self.get(self.bob, 'profile_with_username', 'cat').content.decode())
        self.assertEqual(self.get(self.bob, 'recap_card', 2026, 'ann').json()['card'], {'u': 'ann'})
        self.assertEqual(self.get(self.bob, 'recap_card', 2026, 'cat').status_code, 404)

    def test_statistics_row_only_in_its_year(self):
        self.write()
        self.open_now(self.install())
        film = self.movie()
        for year in (2026, 2025):
            review = Review.objects.create(user=self.ann, content_type=ContentType.objects.get_for_model(Movie), object_id=film.id if year == 2026 else self.movie().id, rating=7)
            Review.objects.filter(pk=review.pk).update(date_added=datetime.datetime(year, 6, 1, tzinfo=datetime.timezone.utc))
        self.client.force_login(self.ann)
        for query, shown in (('?media=movies&year=2026', True), ('?media=movies&year=2025', False), ('?media=movies', False)):
            html = self.client.get(reverse('statistics_page') + query).content.decode()
            self.assertEqual('el-rc-row' in html, shown, query)

    # ---- the + buttons
    def movie(self):
        self.n = getattr(self, 'n', 0) + 1
        return Movie.objects.create(title=f'M{self.n}', original_title='x', tmdb_id=700000 + self.n, description='d', rating=7.0,
                                    status='Released', runtime=100, release_date=datetime.date(2020, 1, 1))

    def post(self, name, **body):
        return self.client.post(reverse(name, args=[2026]), json.dumps(body), content_type='application/json')

    def test_watchlist_only_for_titles_in_the_deck(self):
        inside, outside = self.movie(), self.movie()
        self.write(watchable={str(inside.id): 'M', 'tv999999': 'gone'})
        self.open_now(self.install())
        self.client.force_login(self.ann)
        mine = Watchlist.objects.filter(user=self.ann)
        self.assertEqual(self.post('recap_watchlist', id=str(inside.id), on=True).status_code, 200)
        self.assertEqual(self.post('recap_watchlist', id=str(inside.id), on=True).status_code, 200)
        self.assertEqual(list(mine.values_list('object_id', flat=True)), [inside.id])
        self.assertIn(f'"list": ["{inside.id}"]', self.client.get(reverse('recap_page', args=[2026])).content.decode())
        self.assertEqual(self.post('recap_watchlist', id=str(inside.id), on=False).status_code, 200)
        self.assertFalse(mine.exists())
        for bad in (str(outside.id), 'tv999999', 'x', ''):
            self.assertEqual(self.post('recap_watchlist', id=bad, on=True).status_code, 400, bad)
        self.assertEqual(self.client.post(reverse('recap_watchlist', args=[2026]), '[1]', content_type='application/json').status_code, 400)
        self.assertEqual(self.post('recap_event', event='nonsense').status_code, 400)

    # ---- installing
    def test_a_new_version_keeps_who_watched_and_the_early_viewers(self):
        self.write()
        recap = self.install(preview=['ann'])
        RecapEntry.objects.filter(user=self.bob).update(opened_at=timezone.now())
        self.write('v2', people=('bob',))
        recap = self.install('v2')
        self.assertEqual(recap.version, 'v2')
        self.assertEqual([u.username for u in recap.previewers.all()], ['ann'])
        self.assertIsNotNone(RecapEntry.objects.get(user=self.bob).opened_at)
        self.assertEqual(RecapEntry.objects.get(user=self.ann).badge, '')
        self.assertEqual(self.file(self.ann, 'icon.png', 'v1'), 200)   # a phone with the old page open
        self.assertEqual(Schedule.objects.filter(name__startswith='Recap 2026').count(), 2)

    def test_a_moved_opening_survives_a_new_version_and_the_push_follows(self):
        self.write()
        recap = self.install()
        later = recap.opens_at + 5 * HOUR
        recap.opens_at = later
        RecapAdmin(Recap, admin.site).save_model(None, recap, None, True)
        self.assertEqual(Schedule.objects.get(name='Recap 2026: announce').next_run, later)
        self.write('v2')
        self.assertEqual(self.install('v2').opens_at, later)
        self.assertEqual(Schedule.objects.get(name='Recap 2026: announce').next_run, later)
        call_command('recap_install', '2026', 'v2', '--times', stdout=open('/dev/null', 'w'))
        self.assertNotEqual(Recap.objects.get().opens_at, later)

    def test_an_incomplete_package_changes_nothing(self):
        self.write()
        self.install()
        (self.write('v2') / 'badge-bob.png').unlink()
        with self.assertRaises(CommandError):
            self.install('v2')
        self.write('v3', people=('nobody',))
        with self.assertRaises(CommandError):
            self.install('v3')
        self.assertEqual(Recap.objects.get().version, 'v1')

    # ---- notifications
    def subscribe(self, *users):
        for u in users:
            PushSubscription.objects.create(user=u, endpoint=f'https://push.test/{u.username}', p256dh='k', auth='a')

    def test_announced_once_and_not_before_it_opens(self):
        self.write()
        recap = self.install()
        self.subscribe(self.ann, self.cat)
        with patch('notifications.utils.send_notification_to_user', return_value={}) as send:
            tasks.announce(2026)
            self.assertEqual(send.call_count, 0)
            self.open_now(recap)
            tasks.announce(2026)
            tasks.announce(2026)
        self.assertEqual({c.args[0]: c.args[2] for c in send.call_args_list}, {self.ann.id: 'For ann.', self.cat.id: 'The awards.'})
        self.assertEqual(send.call_count, 2)

    def test_reminder_only_for_people_who_have_not_opened_it(self):
        self.write()
        recap = self.install(preview=['bob'])
        self.subscribe(self.ann, self.bob, self.cat)
        self.open_now(recap)
        RecapEntry.objects.filter(user=self.ann).update(opened_at=timezone.now())
        RecapEntry.objects.filter(user=self.bob).update(opened_at=timezone.now() - 2 * HOUR)   # only as a preview
        with patch('notifications.utils.send_notification_to_user', return_value={}) as send:
            tasks.remind(2026)
            tasks.remind(2026)
        self.assertEqual(sorted(c.args[0] for c in send.call_args_list), [self.bob.id, self.cat.id])
