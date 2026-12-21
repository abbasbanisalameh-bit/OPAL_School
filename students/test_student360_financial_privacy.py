from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase


class Student360PrintFinancialPrivacyTests(SimpleTestCase):
    def setUp(self):
        self.student = SimpleNamespace(
            full_name="طالب الخصوصية",
            student_number="ST-PRIVACY",
            grade="الصف الأول",
            section="أ",
            national_id="NID-PRIVATE",
            guardian_name="ولي الأمر",
            phone="0790000000",
            get_status_display=lambda: "فعال",
        )
        self.context = {
            "student": self.student,
            "finance": {
                "total": Decimal("7543.21"),
                "paid": Decimal("1200.00"),
                "remaining": Decimal("6343.21"),
                "previous_remaining": Decimal("300.00"),
                "combined_remaining": Decimal("6643.21"),
            },
            "attendance_rate": 96,
            "enrollments": [],
            "marks": [],
            "allocations": [
                SimpleNamespace(
                    fee_payment=SimpleNamespace(
                        receipt_number="RCPT-PRIVATE",
                        payment_period_label="الفصل الأول",
                    ),
                    created_at=date(2026, 12, 1),
                    amount=Decimal("1200.00"),
                    remaining_after=Decimal("6343.21"),
                )
            ],
        }

    def render_print(self, can_manage_financial_support):
        return render_to_string(
            "students/student_360_print.html",
            {
                **self.context,
                "can_manage_financial_support": can_manage_financial_support,
            },
        )

    def test_print_hides_financial_totals_and_payment_allocations_without_permission(self):
        rendered = self.render_print(False)

        for protected_value in (
            "رسوم السنة الحالية",
            "مدفوع السنة الحالية",
            "آخر الدفعات",
            "RCPT-PRIVATE",
        ):
            with self.subTest(protected_value=protected_value):
                self.assertNotIn(protected_value, rendered)
        for protected_amount in (r"7543[,.]21", r"1200[,.]00", r"6343[,.]21"):
            with self.subTest(protected_amount=protected_amount):
                self.assertNotRegex(rendered, protected_amount)

        self.assertIn("96%", rendered)

    def test_print_includes_financial_details_for_authorized_users(self):
        rendered = self.render_print(True)

        self.assertIn("رسوم السنة الحالية", rendered)
        self.assertIn("مدفوع السنة الحالية", rendered)
        self.assertIn("آخر الدفعات", rendered)
        for protected_amount in (r"7543[,.]21", r"1200[,.]00", r"6343[,.]21"):
            with self.subTest(protected_amount=protected_amount):
                self.assertRegex(rendered, protected_amount)
        self.assertIn("RCPT-PRIVATE", rendered)
