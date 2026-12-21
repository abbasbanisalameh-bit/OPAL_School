import json
import re
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity


ROOT = Path(__file__).resolve().parents[1]


def source(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def compact_css(css):
    return re.sub(r"\s+", "", css)


class AestheticFinishingContractTests(SimpleTestCase):
    def test_accessible_page_landmarks_are_single_and_linked(self):
        base = source("templates/base/base.html")
        bottom_nav = source("templates/includes/bottom_nav.html")
        self.assertEqual(base.count('class="opal-skip-link"'), 1)
        self.assertIn('href="#opal-main-content"', base)
        self.assertEqual(base.count('id="opal-main-content"'), 1)
        self.assertIn('{% include "includes/bottom_nav.html" %}', base)
        self.assertEqual((base + bottom_nav).count('id="opal-scroll-top"'), 1)
        self.assertIn('aria-label="العودة إلى أعلى الصفحة"', bottom_nav)

    def test_finishing_layer_covers_theme_motion_and_contrast(self):
        styles = compact_css(source("static/css/opal_theme_system.css"))
        for token in (
            ".opal-skip-link",
            ".opal-main>.page-heading",
            ".opal-scroll-top",
            "prefers-reduced-motion:reduce",
            "prefers-contrast:more",
        ):
            self.assertIn(compact_css(token), styles)
        self.assertIn("body.opal-keyboard-open .opal-scroll-top", source("static/css/opal_theme_system.css"))

    def test_scroll_helper_is_local_progressive_enhancement_only(self):
        script = source("static/js/opal_erp.js")
        block = script.split("OPAL Update 131.7 R10: aesthetic finishing touches", 1)[1]
        self.assertIn('document.getElementById("opal-scroll-top")', block)
        self.assertIn("window.requestAnimationFrame", block)
        self.assertIn("prefers-reduced-motion: reduce", block)
        self.assertIn("window.scrollTo", block)
        self.assertNotIn("fetch(", block)
        self.assertNotIn("XMLHttpRequest", block)

    def test_historical_release_identity_and_current_cache_identity_are_forward_compatible(self):
        manifest = json.loads(source("OPAL_UPDATE_MANIFEST.json"))
        base = source("templates/base/base.html")
        assert_forward_compatible_release_identity(self, source, min_revision=10)
        self.assertIn(manifest.get("code_only"), (True, False))
        self.assertEqual(base.count("css/opal_theme_system.css"), 1)
        cache = re.search(r"opal_theme_system\.css' %\}\?v=([^\"\s]+)", base)
        self.assertIsNotNone(cache)
        self.assertIn(f"r{manifest['package_revision']}-", cache.group(1))
