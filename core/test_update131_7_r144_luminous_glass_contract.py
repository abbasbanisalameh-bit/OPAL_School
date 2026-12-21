import re
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parents[1]


class R144LuminousGlassContractTests(SimpleTestCase):
    def source(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_advances_from_r143(self):
        assert_forward_compatible_release_identity(self, self.source, min_revision=144)

    def test_luminous_glass_tokens_and_system_surfaces_exist(self):
        css = self.source("static/css/opal_theme_system.css")
        compact = re.sub(r"\s+", "", css)
        for marker in (
            "--opal-glass-accent:",
            "--opal-glass-shadow:",
            ".opal-sidebar",
            ".opal-card,",
            ".opal-topbar-shell",
            ".opal-global-search-box",
            ".opal-bottom-nav",
            "backdrop-filter:blur(24px)saturate(145%)",
        ):
            self.assertIn(marker, compact if marker.startswith("--") or marker.startswith("backdrop") else css)

    def test_complex_tables_keep_horizontal_scroll_contract(self):
        css = re.sub(r"\s+", "", self.source("static/css/opal_theme_system.css"))
        self.assertIn(".opal-mobile-scroll-table>table", css)
        self.assertIn("min-width:max-content!important", css)
        self.assertIn("border-spacing:0", css)

    def test_print_statement_stays_explicitly_outside_global_glass_theme(self):
        css = re.sub(r"\s+", "", self.source("static/css/opal_theme_system.css"))
        self.assertIn("body.opal-standalone-opal_school_templates_parent_portal_family_statement_print_html", css)
        self.assertIn("background:#fff!important", css)
