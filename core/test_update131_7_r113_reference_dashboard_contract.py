from pathlib import Path
import re
import unittest

from core.release_contract_assertions import assert_forward_compatible_release_identity


ROOT = Path(__file__).resolve().parent.parent


class Update1317R113DashboardContractTests(unittest.TestCase):
    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_is_current_and_coherent(self):
        assert_forward_compatible_release_identity(self, self.read, min_revision=114)

    def test_dashboard_matches_reference_structure(self):
        source = self.read("dashboard/templates/dashboard/home.html")
        for marker in (
            "opal-reference-dashboard",
            "opal-dashboard-hero",
            "opal-dashboard-kpi-grid",
            "opal-dashboard-quick-grid",
            "opal-dashboard-feature-grid",
            "opal-dashboard-students-section",
        ):
            self.assertIn(marker, source)
        self.assertEqual(source.count("opal-dashboard-kpi "), 4)

    def test_settings_does_not_duplicate_daily_grade_section_management(self):
        source = self.read("templates/core/system_settings.html")
        section = source.split('id="grades-sections-setup"', 1)[1].split('</section>', 1)[0]
        self.assertNotIn("academics:academic_structure", section)
        self.assertIn("تُدار من بوابة الصفوف والشعب", section)

    def test_mobile_readability_contract(self):
        css = self.read("static/css/opal_theme_system.css")
        compact = re.sub(r"\s+", "", css)
        self.assertIn(".opal-dashboard-kpi-grid", css)
        self.assertIn(".opal-dashboard-kpi{", compact)
        self.assertIn("grid-template-columns:repeat(4,minmax(0,1fr))", compact)
        self.assertIn("min-height:98px!important", compact)
        self.assertIn("border:1pxsolid", compact)

    def test_full_code_download_action_exists(self):
        view = self.read("core/system_update_views.py")
        template = self.read("templates/core/system_updates.html")
        self.assertIn('action == "download_current_snapshot"', view)
        self.assertIn('action" value="download_current_snapshot"', template)
        self.assertIn("تحميل النظام بالكامل (الكود)", template)


if __name__ == "__main__":
    unittest.main()
