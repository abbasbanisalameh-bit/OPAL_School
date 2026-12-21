from pathlib import Path
import re

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[1]
CSS_PATH = ROOT / "static/css/opal_theme_system.css"


def compact(css):
    return re.sub(r"\s+", "", css)


class R126ThemeSovereigntyContractTests(SimpleTestCase):
    def test_theme_tokens_bind_card_and_background_variables(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        theme_selectors = {
            "dark": r":root\s*\{(?P<body>.*?)\n\}",
            "green": r'html\[data-opal-theme="green"\]\s*\{(?P<body>.*?)\n\}',
            "light": r'html\[data-opal-theme="light"\]\s*\{(?P<body>.*?)\n\}',
        }
        for theme, pattern in theme_selectors.items():
            matches = list(re.finditer(pattern, css, re.S))
            body = next(
                (match.group("body") for match in matches if "--opal-card:" in match.group("body")),
                "",
            )
            self.assertTrue(body, theme)
            for token in ("--opal-card", "--opal-card-2", "--opal-bg", "--opal-border"):
                self.assertIn(token, body, f"{theme} missing {token}")

    def test_current_theme_authority_covers_shared_surfaces(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        normalized = compact(css)
        self.assertIn("html[data-opal-theme] .opal-main :where(", css)
        for selector in (
            ".opal-card", ".card", ".panel", ".stat-card",
            ".opal-settings-section", ".opal-profile-preview",
            ".opal-entity-360 > .opal-card:first-child",
        ):
            self.assertIn(selector, css)
        self.assertIn("background:linear-gradient(145deg,var(--opal-card),var(--opal-card-2))!important", normalized)

    def test_theme_layer_covers_settings_profile_and_student_360_surfaces(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        for selector in (
            ".opal-settings-section",
            ".opal-settings-action",
            ".opal-inner-panel",
            ".opal-profile-preview",
            ".opal-entity-360 > .opal-card:first-child",
            ".opal-entity-360 .nav-pills",
            ".opal-compact-tabs .nav-link",
        ):
            self.assertIn(selector, css, selector)

    def test_theme_layer_keeps_print_background_white(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        normalized = compact(css)
        self.assertIn("@media print", css)
        self.assertIn("html[data-opal-theme]body{background:#fff!important;color:#000!important;}", normalized)

    def test_no_parallel_css_authority_was_added(self):
        css_files = sorted(
            p.relative_to(ROOT).as_posix()
            for p in ROOT.rglob("*.css")
            if not ({".git", ".venv"} & set(p.relative_to(ROOT).parts))
        )
        self.assertEqual(css_files, ["static/css/opal_theme_system.css"])
