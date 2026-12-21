import re
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parents[1]


class R146CssAuthorityContractTests(SimpleTestCase):
    def source(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_advances_from_r145(self):
        assert_forward_compatible_release_identity(self, self.source, min_revision=146)

    def test_one_css_authority_and_no_parallel_opal_stylesheet(self):
        css_files = sorted(
            p.relative_to(ROOT).as_posix()
            for p in ROOT.rglob("*.css")
            if not ({".git", ".venv"} & set(p.relative_to(ROOT).parts))
        )
        self.assertEqual(css_files, ["static/css/opal_theme_system.css"])
        css = self.source("static/css/opal_theme_system.css")
        self.assertIn("R162 local CSS foundations", css)
        self.assertIn("BEGIN OPAL theme system — the only application stylesheet", css)

    def test_reference_palette_is_canonical_for_each_theme(self):
        css = self.source("static/css/opal_theme_system.css")
        for selector in (":root", 'html[data-opal-theme="green"]', 'html[data-opal-theme="light"]'):
            matches = list(re.finditer(re.escape(selector) + r"\s*\{(?P<body>.*?)\n\}", css, re.S))
            theme_body = next((match.group("body") for match in matches if "--opal-glass-bg:" in match.group("body")), "")
            self.assertTrue(theme_body, selector)
            for token in ("--opal-glass-bg:", "--opal-glass-bg-strong:", "--opal-glass-accent:"):
                self.assertIn(token, theme_body, f"{selector} missing {token}")
        for selector in (".opal-topbar-shell", ".opal-global-search-box", ".opal-bottom-nav"):
            self.assertIn(selector, css)

    def test_tables_have_one_continuous_contract_and_wide_matrices_remain_scrollable(self):
        css = re.sub(r"\s+", "", self.source("static/css/opal_theme_system.css"))
        self.assertIn(".opal-universal-table-scroll", css)
        self.assertIn(".opal-mobile-scroll-table>table", css)
        self.assertIn("overflow-x:auto!important", css)
        self.assertIn("min-width:max-content!important", css)
        self.assertIn("border-spacing:0!important", css)

    def test_instant_table_search_remains_and_student_free_text_search_stays_removed(self):
        js = self.source("static/js/opal_erp.js")
        template = self.source("templates/students/student_list.html")
        self.assertIn("بحث فوري داخل الجدول", js)
        self.assertIn("table.opal-table", js)
        self.assertNotIn('name="q"', template)
        self.assertNotIn('request.GET.get("q"', self.source("students/views.py"))

    def test_mobile_teacher_profile_stacks(self):
        css = self.source("static/css/opal_theme_system.css")
        compact = re.sub(r"\s+", "", css)
        self.assertIn(".opal-teacher-360>.d-flex:first-child", compact)
        self.assertIn(".opal-teacher-360 .col-md-4,.opal-teacher-360 .col-md-8", css)
        self.assertIn("width:100%;max-width:100%", compact)
