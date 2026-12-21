from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]
BASE_TEMPLATE = ROOT / "templates" / "base" / "base.html"
GLOBAL_JS = ROOT / "static" / "js" / "opal_erp.js"
GLOBAL_CSS = ROOT / "static" / "css" / "opal_theme_system.css"


class Update121MobileExperienceContractTests(SimpleTestCase):
    def test_base_cache_identity_uses_the_current_release(self):
        source = BASE_TEMPLATE.read_text(encoding="utf-8")
        self.assertRegex(source, r"opal_theme_system\.css' %\}\?v=[^\"\s]+")
        self.assertRegex(source, r"opal_erp\.js' %\}\?v=[^\"\s]+")

    def test_screen_tables_remain_semantic_and_scroll_inside_a_real_wrapper(self):
        source = GLOBAL_JS.read_text(encoding="utf-8")
        styles = GLOBAL_CSS.read_text(encoding="utf-8")
        self.assertIn("OPAL Update 121 + R152: Unified on-screen table experience", source)
        self.assertIn("function decorateTable(table)", source)
        self.assertIn('table.classList.remove("opal-mobile-card-table")', source)
        self.assertIn("markScrollableTable(table)", source)
        self.assertIn('wrapper.setAttribute("role", "region")', source)
        self.assertIn(".opal-universal-table-scroll", styles)
        self.assertIn("overflow-x: auto !important", styles)
        self.assertIn("table-layout: auto !important", styles)

    def test_complex_tables_preserve_the_table_and_get_keyboard_scrolling(self):
        source = GLOBAL_JS.read_text(encoding="utf-8")
        styles = GLOBAL_CSS.read_text(encoding="utf-8")
        self.assertIn("function markScrollableTable(table)", source)
        self.assertIn('wrapper.setAttribute("tabindex", "0")', source)
        self.assertIn('wrapper.dataset.opalTableScrollAuthority = "r152"', source)
        self.assertIn(".opal-timetable-matrix-wrap", styles)
        self.assertIn(".opal-live-events-matrix-wrap", styles)
        self.assertIn("min-width: max-content !important", styles)

    def test_visual_viewport_and_keyboard_are_handled_safely(self):
        source = GLOBAL_JS.read_text(encoding="utf-8")
        styles = GLOBAL_CSS.read_text(encoding="utf-8")
        self.assertIn("window.visualViewport", source)
        self.assertIn("--opal-visual-viewport-height", source)
        self.assertIn("opal-keyboard-open", source)
        self.assertIn("body.opal-keyboard-open .opal-mobile-action-dock", styles)

    def test_phone_layout_has_touch_targets_and_mobile_action_dock(self):
        styles = GLOBAL_CSS.read_text(encoding="utf-8")
        self.assertIn("@media (max-width: 575px)", styles)
        self.assertIn("min-height: 44px", styles)
        self.assertIn(".opal-mobile-action-dock", styles)
        self.assertIn("OPAL R152 — Final Universal Table Authority", styles)

    def test_mobile_layer_does_not_add_a_parallel_backend(self):
        source = GLOBAL_JS.read_text(encoding="utf-8")
        marker = "OPAL Update 121 + R152: Unified on-screen table experience"
        current_table_layer = source[source.index(marker):]
        self.assertNotIn("fetch(", current_table_layer)
        self.assertNotIn("XMLHttpRequest", current_table_layer)
