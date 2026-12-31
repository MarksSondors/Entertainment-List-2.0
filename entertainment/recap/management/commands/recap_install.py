"""Switch the site to a recap package that is already in RECAP_ROOT/<year>/<version>/.

    manage.py recap_install 2026 a1b2c3d4 [--preview someone] [--times]

Safe to repeat: who has watched it, what was sent and the opening time are kept (--times takes the
times from the package again; they can also be changed in the admin). The switch is one transaction, so
the site shows the old package or the new one, never half of each.
"""
import json
import shutil
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.dateparse import parse_datetime

from recap.models import Recap, RecapEntry
from recap.services import schedule_pushes

NEEDED = ('deck.html', 'deck-group.json', 'wrap.js', 'card.js', 'card.css', 'icon.png', 'steam.png')


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('year', type=int)
        parser.add_argument('version')
        parser.add_argument('--preview', nargs='*', help='Usernames who see it before it opens (replaces the list)')
        parser.add_argument('--times', action='store_true', help='Take the times from the package, also for a recap that exists')

    def handle(self, *args, year, version, preview=None, times=False, **options):
        folder = Path(settings.RECAP_ROOT) / str(year) / version
        if not (folder / 'manifest.json').is_file():
            raise CommandError(f'No package in {folder}')
        m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        if m['year'] != year:
            raise CommandError(f"The package is for {m['year']}")
        files = {*NEEDED, *(p[k] for p in m['people'].values() for k in ('deck', 'badge'))}
        missing = sorted(f for f in files if not (folder / f).is_file())
        if missing:
            raise CommandError(f'The package is not complete: {", ".join(missing)}')
        User = get_user_model()
        users = {u.username: u for u in User.objects.filter(username__in=[*m['people'], *(preview or [])])}
        unknown = sorted({*m['people'], *(preview or [])} - set(users))
        if unknown:
            raise CommandError(f'No such user: {", ".join(unknown)}')
        when = {k: parse_datetime(m[k]) if m.get(k) else None for k in ('opens_at', 'teaser_at', 'announce_at', 'row_until', 'window_until', 'remind_at')}

        with transaction.atomic():
            what = {'name': m['name'], 'version': version, 'texts': m['texts'], 'watchable': m['watchable']}
            recap, _ = Recap.objects.update_or_create(year=year, defaults={**what, **(when if times else {})}, create_defaults={**what, **when})
            for name, p in m['people'].items():
                RecapEntry.objects.update_or_create(recap=recap, user=users[name], defaults={
                    'deck': p['deck'], 'badge': p['badge'], 'card': p['card'], 'push': p['push']})
            recap.entries.exclude(user__username__in=m['people']).update(deck='', badge='', card=None, push='')
            if preview is not None:
                recap.previewers.set([users[n] for n in preview])
            schedule_pushes(recap)

        # keep this one and the one before it, for phones that still have the old page open
        others = sorted((d for d in folder.parent.iterdir() if d.is_dir() and d.name != version), key=lambda d: d.stat().st_mtime)
        for old in others[:-1]:
            shutil.rmtree(old)
        self.stdout.write(f'{recap.name} {version}: {len(m["people"])} decks, opens {recap.opens_at.isoformat()}, '
                          f'preview: {", ".join(recap.previewers.values_list("username", flat=True)) or "nobody"}')
