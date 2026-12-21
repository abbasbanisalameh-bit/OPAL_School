from pathlib import Path
import json
import unittest

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parent.parent


class Update1317R114UnifiedDashboardContractTests(unittest.TestCase):
    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_is_coherent(self):
        assert_forward_compatible_release_identity(self, self.read, min_revision=114)
        manifest = json.loads(self.read("OPAL_UPDATE_MANIFEST.json"))
        self.assertIn(manifest.get("code_only"), (True, False))

    def test_sidebar_is_not_rendered_and_quick_access_is_in_the_bottom_navigation(self):
        base = self.read("templates/base/base.html")
        topbar = self.read("templates/includes/topbar.html")
        bottom_nav = self.read("templates/includes/bottom_nav.html")
        self.assertNotIn('{% include "includes/sidebar.html" %}', base)
        self.assertNotIn("opal-sidebar-toggle", topbar)
        self.assertIn('id="opal-bottom-menu"', bottom_nav)
        self.assertIn('data-bs-target="#opal-quick-access-modal"', bottom_nav)
        self.assertIn('{% include "includes/bottom_nav.html" %}', base)
        self.assertIn('{% include "includes/quick_access_modal.html" %}', base)
        self.assertIn("{% url 'dashboard:home' %}", bottom_nav)

    def test_dashboard_uses_quick_access_and_keeps_evaluation_system(self):
        dashboard = self.read("dashboard/templates/dashboard/home.html")
        self.assertIn("opal-dashboard-quick-grid", dashboard)
        self.assertIn("كل بوابات النظام في مكان واحد", dashboard)
        self.assertNotIn("teacher_evaluation_chart", dashboard)

    def test_single_css_authority(self):
        base = self.read("templates/base/base.html")
        self.assertEqual(base.count("css/opal_theme_system.css"), 1)


if __name__ == "__main__":
    unittest.main()
