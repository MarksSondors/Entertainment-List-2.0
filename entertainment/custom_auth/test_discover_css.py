"""Discover's CSS lives in static/css/el/components.css: the page has no <style> of its own, and
Quick Pick / Watch Together use the shared dialog (.el-dlg-*) with the pick parts (.el-pick-*)."""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
COMPONENTS = Path(settings.BASE_DIR) / 'static' / 'css' / 'el' / 'components.css'


@override_settings(CACHES=LOCMEM_CACHE)
class DiscoverCssTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='looker', email='looker@example.test', password='***')
        self.client.force_login(self.user)
        self.html = self.client.get('/discover/', secure=True).content.decode()

    def test_the_page_has_no_style_blocks_of_its_own(self):
        # Discover's content block (base.html and the bottom bar have their own, site-wide)
        start = self.html.index('id="main-container"')
        page = self.html[start:self.html.index('<!-- Bottom Navigation -->', start)]
        self.assertFalse('<style' in page, 'a <style> block in the Discover page')
        source = (Path(settings.BASE_DIR) / 'custom_auth' / 'templates' / 'discover_page.html').read_text()
        self.assertFalse('<style' in source, 'a <style> block in discover_page.html')

    def test_discover_body_class_scopes_its_window_rules(self):
        self.assertRegex(self.html, r'<body class="el-page-discover"')
        self.assertIn(':where(.el-page-discover) .window-body', COMPONENTS.read_text())

    def test_pick_dialogs_use_the_shared_dialog(self):
        for dialog in ('quickPickDialog', 'wtDialog'):
            self.assertRegex(self.html, r'class="el-dlg-backdrop[^"]*" id="%s"' % dialog)
        self.assertEqual(self.html.count('class="window el-dlg"'), 2)
        self.assertEqual(self.html.count('class="el-dlg-foot el-pick-foot"'), 2)
        self.assertEqual(re.findall(r'class="[^"]*\b(?:qp|wt)-', self.html), [])
        css = COMPONENTS.read_text()
        for rule in ('.el-pick-card {', '.el-pick-seg-btn {', '.el-pick-who {', '.el-dlg-btn[aria-disabled="true"]'):
            self.assertIn(rule, css)

    def test_notification_box_has_no_inline_styles(self):
        start = self.html.index('class="window el-notify"')
        box = self.html[start:self.html.index('</button>', start)]
        self.assertNotIn('style=', box)
