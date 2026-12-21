import json
import re
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parents[1]


class R143UIConsistencyContractTests(SimpleTestCase):
    def source(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_advances_from_r142(self):
        assert_forward_compatible_release_identity(self, self.source, min_revision=143)

    def test_mobile_ordinary_tables_use_the_shared_containment_contract(self):
        css = self.source("static/css/opal_theme_system.css")
        self.assertIn(".opal-main table", css)
        self.assertIn("min-width: 100%;", css)
        self.assertIn(".opal-universal-table-scroll", css)

    def test_wide_tables_still_have_explicit_scroll_contract(self):
        css = re.sub(r"\s+", "", self.source("static/css/opal_theme_system.css"))
        self.assertIn(".opal-mobile-scroll-table>table", css)
        self.assertIn(".opal-timetable-matrix-wrap>table", css)
        self.assertIn(".opal-table-scroll>table", css)
        self.assertIn("overflow-x:auto!important", css)
        self.assertIn("min-width:max-content!important", css)

    def test_cache_busting_is_deployed_for_shared_css(self):
        base = self.source("templates/base/base.html")
        print_template = self.source("templates/parent_portal/family_statement_print.html")
        manifest = json.loads(self.source("OPAL_UPDATE_MANIFEST.json"))
        for content in (base, print_template):
            match = re.search(r"opal_theme_system\.css' %\}\?v=([^\"\s]+)", content)
            self.assertIsNotNone(match)
            self.assertIn(f"r{manifest['package_revision']}-", match.group(1))
