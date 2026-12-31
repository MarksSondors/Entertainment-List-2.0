"""The yearly recap ("Kebab 2026").

The recap itself is a package of files, built outside this repo and kept out of it: it is full of
people's ratings and reviews. The package lives in settings.RECAP_ROOT/<year>/<version>/ and is
switched on with `manage.py recap_install`. These tables say when it opens, who has a deck and who
has watched it. Everything a recap shows is saved by value in its package, so a later change to a
rating or a poster never rewrites an old year.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone


class Recap(models.Model):
    year = models.PositiveSmallIntegerField(unique=True)
    name = models.CharField(max_length=60)
    version = models.CharField(max_length=40, help_text='Folder of the installed package')
    opens_at = models.DateTimeField()
    teaser_at = models.DateTimeField(null=True, blank=True, help_text='Discover announces the opening from here on; empty: no announcement')
    row_until = models.DateTimeField(help_text='People who watched it keep a row on Discover until then')
    window_until = models.DateTimeField(help_text='People who did not keep the window until then')
    announce_at = models.DateTimeField(null=True, blank=True, help_text='When the notification goes out; empty: at the opening')
    remind_at = models.DateTimeField(null=True, blank=True)
    texts = models.JSONField(default=dict, blank=True)
    watchable = models.JSONField(default=dict, blank=True, help_text='Title key in the deck -> name; what its + buttons may add')
    previewers = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='+', help_text='Can see it before it opens')
    announced_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-year']

    def __str__(self):
        return self.name

    @property
    def is_open(self):
        return timezone.now() >= self.opens_at


class RecapEntry(models.Model):
    """One person's part in one year. People who logged nothing that year have no deck, card or badge."""
    recap = models.ForeignKey(Recap, on_delete=models.CASCADE, related_name='entries')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='recap_entries')
    deck = models.CharField(max_length=80, blank=True, help_text='File in the package')
    badge = models.CharField(max_length=80, blank=True)
    card = models.JSONField(null=True, blank=True)
    push = models.CharField(max_length=200, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    badge_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['recap', 'user'], name='one_recap_entry_per_person')]

    def __str__(self):
        return f'{self.recap} / {self.user}'

    def since_opening(self, field):
        """The timestamp, unless it is from a preview: once the recap is open those no longer count."""
        at = getattr(self, field)
        return None if at and self.recap.is_open and at < self.recap.opens_at else at
