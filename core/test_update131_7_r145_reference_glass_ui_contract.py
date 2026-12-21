import re
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parents[1]


class R145ReferenceGlassUIContractTests(SimpleTestCase):
    def source(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_advances_from_r144(self):
        assert_forward_compatible_release_identity(self, self.source, min_revision=145)

    def test_reference_glass_overrides_legacy_profile_surfaces(self):
        css = self.source("static/css/opal_theme_system.css")
        compact = re.sub(r"\s+", "", css)
        self.assertIn('html[data-opal-theme="dark"] .opal-main :where(', css)
        self.assertIn('.opal-entity-360 > .opal-card:first-child', css)
        self.assertIn('.opal-teacher-360 > .d-flex:first-child', css)
        self.assertIn("backdrop-filter:blur(24px)saturate(145%)", compact)

    def test_mobile_teacher_profile_stacks_columns(self):
        css = re.sub(r"\s+", "", self.source("static/css/opal_theme_system.css"))
        self.assertIn(".opal-teacher-360>.d-flex:first-child{display:grid!important;grid-template-columns:1fr;", css)
        self.assertIn(".opal-teacher-360 .col-md-4,.opal-teacher-360 .col-md-8", self.source("static/css/opal_theme_system.css"))
        self.assertIn("width:100%;max-width:100%", css)

    def test_student_list_has_no_duplicate_free_text_search(self):
        template = self.source("templates/students/student_list.html")
        self.assertNotIn('name="q"', template)
        self.assertIn('data-live-filter="change"', template)
        view = self.source("students/views.py")
        self.assertNotIn('request.GET.get("q"', view)

    def test_instant_table_search_remains(self):
        js = self.source("static/js/opal_erp.js")
        self.assertIn('بحث فوري داخل الجدول', js)
        self.assertIn('table.opal-table', js)

    def test_only_one_css_authority_remains(self):
        css_files = sorted(
            p.relative_to(ROOT).as_posix()
            for p in ROOT.rglob("*.css")
            if not ({".git", ".venv"} & set(p.relative_to(ROOT).parts))
        )
        self.assertEqual(css_files, ["static/css/opal_theme_system.css"])
