"""Settings page: one el-set window with no page CSS, and the form still saves what it shows."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from custom_auth.models import UserSettings
from notifications.models import NotificationPreference

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM_CACHE, SECURE_SSL_REDIRECT=False)
class SettingsPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='set1', password='pw-set1-xyz')
        self.client.force_login(self.user)

    def page(self):
        r = self.client.get(reverse('settings_page'))
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def content(self, html):
        return html.split('<div id="main-container"')[1].split('<!-- Bottom Navigation -->')[0]

    def test_one_window_with_no_page_css_or_inline_style(self):
        html = self.page()
        self.assertIn('class="el-page-settings"', html)
        self.assertIn('js/el-settings', html)
        content = self.content(html)
        self.assertNotRegex(content, r'<style[\s>]')
        self.assertNotIn('style="', content)
        self.assertEqual(content.count('class="window el-set"'), 1)
        self.assertIn('id="notifications"', content)   # /settings/#notifications is linked from Discover

    def test_admin_groups_only_for_staff(self):
        content = self.content(self.page())
        self.assertNotIn('broadcast-form', content)
        self.assertNotIn(reverse('train_model'), content)
        self.user.is_staff = True
        self.user.save()
        content = self.content(self.page())
        self.assertIn('id="broadcast-form"', content)
        self.assertIn('form="train-form"', content)   # Optimize sits outside the form it belongs to

    def test_every_box_round_trips(self):
        boxes = ['show_keywords', 'show_review_text', 'show_plot', 'new_releases', 'watchlist_updates',
                 'recommendations', 'new_reviews', 'movie_of_week', 'system_notifications', 'quiet_hours_enabled']
        content = self.content(self.page())
        for name in boxes:
            self.assertIn(f'name="{name}"', content)
        data = {name: 'on' for name in boxes[::2]}
        data.update(quiet_hours_start='22:00', quiet_hours_end='08:00')
        r = self.client.post(reverse('settings_page'), data)
        self.assertRedirects(r, reverse('settings_page'), fetch_redirect_response=False)
        s = UserSettings.objects.get(user=self.user)
        p = NotificationPreference.objects.get(user=self.user)
        got = {name: getattr(s if name.startswith('show_') else p, name) for name in boxes}
        self.assertEqual(got, {name: name in data for name in boxes})
        self.assertEqual(p.quiet_hours_start.strftime('%H:%M'), '22:00')
        content = self.content(self.page())
        self.assertIn('Settings updated', content)
        self.assertIn('class="el-alert el-set-alert" role="status"', content)
        self.assertIn('id="show_keywords" name="show_keywords" checked', content)
        self.assertNotIn('id="show_review_text" name="show_review_text" checked', content)

    def test_broadcast_without_a_message_leaves_settings_alone(self):
        """It used to fall through to the settings save and switch every box off."""
        self.user.is_staff = True
        self.user.save()
        self.client.post(reverse('settings_page'), {'show_plot': 'on', 'show_keywords': 'on',
                                                     'quiet_hours_start': '22:00', 'quiet_hours_end': '08:00'})
        with mock.patch('notifications.utils.send_notification_to_all_users') as send:
            r = self.client.post(reverse('settings_page'), {'send_broadcast': 'true', 'broadcast_title': 'Hi'})
        self.assertRedirects(r, reverse('settings_page'), fetch_redirect_response=False)
        send.assert_not_called()
        s = UserSettings.objects.get(user=self.user)
        self.assertTrue(s.show_plot and s.show_keywords)
        self.assertIn('needs a title and a message', self.content(self.page()))

    def test_broadcast_result_is_marked_for_the_script(self):
        self.user.is_staff = True
        self.user.save()
        with mock.patch('notifications.utils.send_notification_to_all_users',
                        return_value={'success': 0, 'failed': 1, 'queued': 2}):
            self.client.post(reverse('settings_page'), {'send_broadcast': 'true', 'broadcast_title': 'Hi',
                                                         'broadcast_message': 'There'})
        content = self.content(self.page())
        self.assertIn('class="el-alert-text broadcast-success-message">Queued for 2 in quiet hours · 1 failed<', content)

    def test_cleared_quiet_hours_keep_the_old_times(self):
        """An empty or broken time used to be saved as NULL into a NOT NULL column: a 500."""
        self.client.post(reverse('settings_page'), {'quiet_hours_start': '23:00', 'quiet_hours_end': '07:30'})
        r = self.client.post(reverse('settings_page'), {'quiet_hours_start': '', 'quiet_hours_end': '7pm'})
        self.assertRedirects(r, reverse('settings_page'), fetch_redirect_response=False)
        p = NotificationPreference.objects.get(user=self.user)
        self.assertEqual((p.quiet_hours_start.strftime('%H:%M'), p.quiet_hours_end.strftime('%H:%M')), ('23:00', '07:30'))
