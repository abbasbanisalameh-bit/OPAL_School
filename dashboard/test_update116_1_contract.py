from pathlib import Path
import re

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]
EXECUTIVE_CSS = ROOT / "static" / "css" / "opal_theme_system.css"
BASE_TEMPLATE = ROOT / "templates" / "base" / "base.html"


class Update1161KpiThemePersistenceContractTests(SimpleTestCase):
    def test_dashboard_kpis_keep_theme_bound_accent_styles(self):
        source = EXECUTIVE_CSS.read_text(encoding="utf-8")
        self.assertIn("--opal-kpi-accent", source)
        self.assertIn("var(--opal-glass-bg-strong)", source)
        self.assertIn("color-mix(in srgb, var(--opal-kpi-accent)", source)
        for name in ("fees", "students", "attendance", "teachers"):
            with self.subTest(name=name):
                self.assertRegex(source, rf"\.opal-dashboard-kpi\.kpi-{name}\s*\{{")

    def test_each_current_executive_kpi_defines_one_accent_source(self):
        source = EXECUTIVE_CSS.read_text(encoding="utf-8")
        for name in ("fees", "students", "attendance", "teachers"):
            with self.subTest(name=name):
                blocks = re.findall(r"([^{}]+)\{([^{}]*)\}", source)
                rules = [
                    body
                    for selector, body in blocks
                    if selector.strip() == f".opal-dashboard-kpi.kpi-{name}"
                ]
                self.assertEqual(len(rules), 1)
                self.assertIn("--opal-kpi-accent:", rules[0])

    def test_cache_key_uses_the_current_shared_stylesheet(self):
        source = BASE_TEMPLATE.read_text(encoding="utf-8")
        self.assertRegex(source, r"opal_theme_system\.css' %\}\?v=[^\"\s]+")
