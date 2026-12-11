"""The site uses its own Win98 dialog and toast (static/js/el-notify.js), never the browser's
alert()/confirm() (issue #15): those block the page, look foreign in the installed app, and some
in-app browsers drop them without asking."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
NATIVE = re.compile(r'(?<![\w.$])(?:window\.)?(?:alert|confirm)\s*\(')
SKIP_DIRS = {'staticfiles', 'node_modules', 'vendor', 'media', 'logs'}


def _sources():
    for path in ROOT.rglob('*'):
        if path.suffix not in {'.html', '.js'} or SKIP_DIRS & set(path.relative_to(ROOT).parts):
            continue
        if path.name.endswith('.min.js') or path.name == 'el-notify.js':
            continue
        yield path


class NoNativeDialogsTests(SimpleTestCase):
    def test_no_alert_or_confirm_in_templates_or_scripts(self):
        hits = []
        for path in _sources():
            for number, line in enumerate(path.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
                if NATIVE.search(line):
                    hits.append(f'{path.relative_to(ROOT)}:{number}: {line.strip()[:100]}')
        self.assertEqual(hits, [], 'use elToast/elConfirm from static/js/el-notify.js')

    def test_pattern_catches_the_usual_forms(self):
        for text in ("alert('x')", "if (confirm('x')) {", "window.confirm('x')", 'onclick="return confirm(1)"'):
            self.assertRegex(text, NATIVE)
        for text in ("elConfirm('x')", "role=\"alert\"", "elToast('x')", "$.alert(1)", "obj.confirm(1)"):
            self.assertNotRegex(text, NATIVE)

    def test_base_loads_the_replacement(self):
        base = (ROOT / 'custom_auth/templates/components/base.html').read_text(encoding='utf-8')
        self.assertIn("{% static 'js/el-notify.js' %}", base)
