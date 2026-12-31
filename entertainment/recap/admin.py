from django.contrib import admin

from .models import Recap, RecapEntry
from .services import schedule_pushes


@admin.register(Recap)
class RecapAdmin(admin.ModelAdmin):
    list_display = ('name', 'year', 'opens_at', 'announce_at', 'version', 'announced_at', 'reminded_at')
    filter_horizontal = ('previewers',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        schedule_pushes(obj)


@admin.register(RecapEntry)
class RecapEntryAdmin(admin.ModelAdmin):
    list_display = ('user', 'recap', 'opened_at', 'finished_at', 'badge_seen_at')
    list_filter = ('recap',)
