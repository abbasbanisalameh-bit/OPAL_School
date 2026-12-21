from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounting.models import FeeCategory, StudentInvoice, StudentPayment
from core.models import AcademicYear
from admissions.models import FeePayment, FeePaymentAllocation
from student_support.tests import StudentSupportTestDataMixin
from students.student360 import _build_finance_profile, _build_student_supporting_profile


class Student360SchoolScopeTests(StudentSupportTestDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.fee_category = FeeCategory.objects.create(name="رسوم نطاق الاختبار", amount=100)
        self.own_invoice = StudentInvoice.objects.create(
            student=self.student,
            academic_year=self.year,
            fee_category=self.fee_category,
            amount=Decimal("100.00"),
            due_date=date(2027, 1, 1),
        )
        self.other_school_invoice = StudentInvoice.objects.create(
            student=self.student,
            academic_year=self.other_year,
            fee_category=self.fee_category,
            amount=Decimal("900.00"),
            due_date=date(2027, 1, 1),
        )
        self.own_payment = StudentPayment.objects.create(
            invoice=self.own_invoice,
            amount=Decimal("20.00"),
            payment_method="cash",
        )
        self.other_school_payment = StudentPayment.objects.create(
            invoice=self.other_school_invoice,
            amount=Decimal("30.00"),
            payment_method="cash",
        )
        self.own_fee_payment = FeePayment.objects.create(
            school=self.school,
            receipt_number="SCOPE-RC-OWN",
            main_student=self.student,
            total_amount=Decimal("20.00"),
        )
        self.other_school_fee_payment = FeePayment.objects.create(
            school=self.other_school,
            receipt_number="SCOPE-RC-OTHER",
            main_student=self.student,
            total_amount=Decimal("30.00"),
        )
        self.own_allocation = FeePaymentAllocation.objects.create(
            fee_payment=self.own_fee_payment,
            student=self.student,
            invoice=self.own_invoice,
            accounting_payment=self.own_payment,
            amount=Decimal("20.00"),
        )
        self.other_school_allocation = FeePaymentAllocation.objects.create(
            fee_payment=self.other_school_fee_payment,
            student=self.student,
            invoice=self.other_school_invoice,
            accounting_payment=self.other_school_payment,
            amount=Decimal("30.00"),
        )
        self.cross_school_invoice_payment = FeePayment.objects.create(
            school=self.school,
            receipt_number="SCOPE-RC-CROSS-INVOICE",
            main_student=self.student,
            total_amount=Decimal("40.00"),
        )
        self.cross_school_invoice_allocation = FeePaymentAllocation.objects.create(
            fee_payment=self.cross_school_invoice_payment,
            student=self.student,
            invoice=self.other_school_invoice,
            amount=Decimal("40.00"),
        )

    def test_branch_accountant_can_review_full_school_history_for_visible_student(self):
        previous_year = AcademicYear.objects.create(
            school=self.school,
            name="2025-2026",
            start_date=date(2025, 9, 1),
            end_date=date(2026, 6, 30),
        )
        previous_invoice = StudentInvoice.objects.create(
            student=self.student,
            academic_year=previous_year,
            fee_category=self.fee_category,
            amount=Decimal("250.00"),
            due_date=date(2026, 5, 1),
        )
        self.client.force_login(self.accountant)

        response = self.client.get(
            reverse("students:student_360", args=[self.student.pk]),
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {invoice.pk for invoice in response.context["invoices"]},
            {self.own_invoice.pk, previous_invoice.pk},
        )
        self.assertNotIn(
            self.other_school_invoice.pk,
            {invoice.pk for invoice in response.context["invoices"]},
        )

    def test_financial_summary_and_supporting_records_are_school_scoped(self):
        profile = _build_finance_profile(
            self.student,
            academic_year=self.year,
            school=self.school,
        )
        supporting = _build_student_supporting_profile(
            self.student,
            current_enrollment=None,
            enrollments=[],
            attendance_profile={"recent": []},
            marks_profile={"marks": []},
            documents_profile={"documents": []},
            family=None,
            school=self.school,
        )

        self.assertEqual(profile["total"], Decimal("100.00"))
        self.assertEqual(profile["paid"], Decimal("20.00"))
        self.assertEqual([row.pk for row in supporting["invoices"]], [self.own_invoice.pk])
        self.assertEqual([row.pk for row in supporting["payments"]], [self.own_payment.pk])
        self.assertEqual([row.pk for row in supporting["allocations"]], [self.own_allocation.pk])
        self.assertNotIn(
            self.cross_school_invoice_allocation.pk,
            {row.pk for row in supporting["allocations"]},
        )
