from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "dashboard" / "templates" / "dashboard" / "home.html"
CSS = ROOT / "static" / "css" / "opal_theme_system.css"


class Update1317R69ExecutiveDensityContractTests(SimpleTestCase):
    def test_zero_previous_debt_uses_a_clear_green_state(self):
        source = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn(
            'class="alert-item {% if previous_debt_total %}alert-red{% else %}alert-green{% endif %}"',
            source,
        )
        self.assertIn("bi-exclamation-triangle-fill", source)
        self.assertIn("bi-check-circle-fill", source)
        self.assertIn("لا توجد متبقيات رسوم سابقة مسجلة على الطلبة", source)

    def test_empty_teacher_evaluations_show_an_explicit_state_instead_of_a_blank_panel(self):
        source = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('class="opal-dashboard-feature feature-teachers"', source)
        self.assertIn("opal-dashboard-empty", source)
        self.assertIn("لا توجد تقييمات معتمدة لهذا الشهر.", source)
        self.assertIn("—", source)
        self.assertNotIn("teacher_evaluation_chart", source)

    def test_adaptive_empty_state_and_clear_finance_styles_exist(self):
        source = CSS.read_text(encoding="utf-8")
        self.assertIn(".opal-dashboard-empty", source)
        self.assertIn(".alert-green", source)
        self.assertIn(".alert-red", source)
        self.assertIn("@media (max-width: 575px)", source)
