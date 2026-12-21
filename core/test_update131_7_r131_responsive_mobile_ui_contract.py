import json
import re
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parents[1]


class R131ResponsiveMobileUiContractTests(SimpleTestCase):
    def source(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity(self):
        assert_forward_compatible_release_identity(self, self.source, min_revision=131)
        manifest = json.loads(self.source("OPAL_UPDATE_MANIFEST.json"))
        self.assertIn(manifest.get("code_only"), (True, False))

    def test_bottom_nav_has_stable_actions_and_top_inside_bar(self):
        nav = self.source("templates/includes/bottom_nav.html")
        self.assertEqual(nav.count("<a ") + nav.count("<button "), 6)
        self.assertIn('id="opal-scroll-top"', nav)
        self.assertIn('data-opal-bottom-link="home"', nav)
        self.assertIn('data-opal-bottom-link="profile"', nav)
        self.assertIn('id="opal-bottom-search"', nav)
        self.assertIn('id="opal-bottom-menu"', nav)

    def test_quick_access_keeps_settings_and_profile_available(self):
        modal = self.source("templates/includes/quick_access_modal.html")
        self.assertNotIn('item.key != "system-settings"', modal)
        self.assertNotIn('item.key != "profile"', modal)

    def test_responsive_contract_and_selected_card_glow(self):
        css = self.source("static/css/opal_theme_system.css")
        compact = re.sub(r"\s+", "", css)
        self.assertIn("--opal-content-max:1320px", compact)
        self.assertIn("width:100%;", compact)
        self.assertIn(".opal-clickable-card.is-selected", css)
        self.assertIn(".opal-bottom-nav .opal-bottom-scroll-top", css)
        self.assertIn("overscroll-behavior-inline:contain", compact)

    def test_cache_version_is_advanced(self):
        base = self.source("templates/base/base.html")
        manifest = json.loads(self.source("OPAL_UPDATE_MANIFEST.json"))
        match = re.search(r"opal_theme_system\.css' %\}\?v=([^\"\s]+)", base)
        self.assertIsNotNone(match)
        self.assertIn(f"r{manifest['package_revision']}-", match.group(1))
