"""The recap's two notifications. recap_install puts them in the Django Q schedule, once each."""
from django.utils import timezone

from .models import Recap, RecapEntry


def _send(recap, users, title, body_for):
    from notifications.utils import send_notification_to_user
    return {u.username: send_notification_to_user(u.id, title, body_for(u), url='/discover/', tag=f'recap-{recap.year}') for u in users}


def _people():
    from django.contrib.auth import get_user_model
    return list(get_user_model().objects.filter(is_active=True, push_subscriptions__is_active=True).distinct())


def announce(year):
    recap = Recap.objects.get(year=year)
    # the update is the lock: a task that runs twice sends once
    if not recap.is_open or not Recap.objects.filter(pk=recap.pk, announced_at=None).update(announced_at=timezone.now()):
        return 'nothing to send'
    lines = {e.user_id: e.push for e in recap.entries.exclude(push='')}
    t = recap.texts['push']
    return _send(recap, _people(), t['title'], lambda u: lines.get(u.id, t['body']))


def remind(year):
    """One reminder, only for people who have not opened it."""
    recap = Recap.objects.get(year=year)
    if not recap.is_open or not Recap.objects.filter(pk=recap.pk, reminded_at=None).update(reminded_at=timezone.now()):
        return 'nothing to send'
    opened = {e.user_id for e in RecapEntry.objects.filter(recap=recap).select_related('recap') if e.since_opening('opened_at')}
    t = recap.texts['reminder']
    return _send(recap, [u for u in _people() if u.id not in opened], t['title'], lambda u: t['body'])
