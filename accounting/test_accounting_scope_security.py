from datetime import date
from decimal import Decimal
import uuid

from django.test import TestCase
from django.urls import reverse

from accounting.forms import DiscountRequestForm, InstallmentForm, StudentInvoiceForm, StudentPaymentForm
from accounting.models import DiscountRequest, FeeCategory, Installment, StudentInvoice, StudentPayment
from admissions.models import FeePayment
from core.models import AcademicYear
from accounting.previous_debt_services import create_previous_debt_payment
from student_support.services import support_access_scope, visible_students_for_scope
from student_support.tests import StudentSupportTestDataMixin


class AccountingScopeSecurityTests(StudentSupportTestDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.category = FeeCategory.objects.create(name="فئة نطاق المحاسبة", amount=Decimal("500.00"))
        self.own_invoice = self._invoice(self.student, self.year, "SCOPE-INV-OWN")
        self.other_branch_invoice = self._invoice(
            self.other_branch_student,
            self.year,
            "SCOPE-INV-BRANCH-OTHER",
        )
        self.other_school_invoice = self._invoice(
            self.external_student,
            self.other_year,
            "SCOPE-INV-SCHOOL-OTHER",
        )
        self.own_installment = Installment.objects.create(
            invoice=self.own_invoice,
            sequence=1,
            title="قسط الفرع الحالي",
            due_date=date(2027, 1, 1),
            amount=Decimal("100.00"),
        )
        self.other_installment = Installment.objects.create(
            invoice=self.other_branch_invoice,
            sequence=1,
            title="قسط فرع آخر",
            due_date=date(2027, 1, 1),
            amount=Decimal("100.00"),
        )
        self.own_discount = DiscountRequest.objects.create(
            invoice=self.own_invoice,
            requested_amount=Decimal("25.00"),
            reason="طلب نطاق الاختبار",
            requested_by=self.accountant,
        )
        self.other_discount = DiscountRequest.objects.create(
            invoice=self.other_branch_invoice,
            requested_amount=Decimal("25.00"),
            reason="طلب فرع آخر",
            requested_by=self.accountant,
        )

    def _invoice(self, student, academic_year, number):
        return StudentInvoice.objects.create(
            student=student,
            academic_year=academic_year,
            fee_category=self.category,
            amount=Decimal("500.00"),
            due_date=date(2027, 5, 1),
            invoice_number=number,
        )

    def test_invoice_installment_and_discount_screens_only_expose_branch_records(self):
        self.client.force_login(self.accountant)

        invoice_response = self.client.get(reverse("accounting:invoice_list"))
        self.assertEqual(invoice_response.status_code, 200)
        self.assertEqual(
            {invoice.pk for invoice in invoice_response.context["invoices"]},
            {self.own_invoice.pk},
        )

        installment_response = self.client.get(reverse("accounting:installment_list"))
        self.assertEqual(installment_response.status_code, 200)
        self.assertEqual(
            {item.pk for item in installment_response.context["items"]},
            {self.own_installment.pk},
        )

        discount_response = self.client.get(reverse("accounting:discount_list"))
        self.assertEqual(discount_response.status_code, 200)
        self.assertEqual(
            {item.pk for item in discount_response.context["items"]},
            {self.own_discount.pk},
        )

    def test_model_forms_reject_invoice_and_student_ids_outside_branch_scope(self):
        scope = support_access_scope(self.accountant)
        visible_students = visible_students_for_scope(scope)
        forms = (
            StudentInvoiceForm(scope=scope, visible_students=visible_students),
            StudentPaymentForm(scope=scope, visible_students=visible_students),
            InstallmentForm(scope=scope, visible_students=visible_students),
            DiscountRequestForm(scope=scope, visible_students=visible_students),
        )

        invoice_student_ids = set(forms[0].fields["student"].queryset.values_list("pk", flat=True))
        self.assertEqual(invoice_student_ids, {self.student.pk})
        self.assertEqual(forms[0].fields["academic_year"].queryset.filter(pk=self.year.pk).count(), 1)
        for form in forms[1:]:
            invoice_ids = set(form.fields["invoice"].queryset.values_list("pk", flat=True))
            self.assertEqual(invoice_ids, {self.own_invoice.pk})

    def test_invoice_cancel_hides_out_of_scope_ids(self):
        self.client.force_login(self.accountant)
        response = self.client.post(
            reverse("accounting:invoice_cancel", args=[self.other_branch_invoice.pk]),
            {"reason": "محاولة خارج الفرع"},
        )
        self.assertEqual(response.status_code, 404)
        self.other_branch_invoice.refresh_from_db()
        self.assertEqual(self.other_branch_invoice.status, "open")

    def test_previous_debt_payment_retry_returns_existing_receipt_after_balance_reaches_zero(self):
        old_year = AcademicYear.objects.create(
            school=self.school,
            name="2025-2026",
            start_date=date(2025, 9, 1),
            end_date=date(2026, 6, 30),
            is_current=False,
        )
        old_invoice = self._invoice(self.student, old_year, "SCOPE-INV-OLD-DEBT")
        token = uuid.uuid4()
        payment = create_previous_debt_payment(
            student=self.student,
            amount=Decimal("500.00"),
            user=self.accountant,
            payment_method="cash",
            operation_token=token,
            academic_year=self.year,
        )

        self.client.force_login(self.accountant)
        response = self.client.post(
            reverse("admissions:previous_debt_payment", args=[self.student.pk]),
            {
                "amount": "500.00",
                "payment_method": "cash",
                "operation_token": str(token),
            },
        )

        self.assertRedirects(
            response,
            reverse("admissions:fee_payment_receipt", args=[payment.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(FeePayment.objects.filter(operation_token=token).count(), 1)
        self.assertEqual(StudentPayment.objects.filter(invoice=old_invoice, status="posted").count(), 1)

    def test_schoolwide_financial_aggregate_screens_deny_branch_accountants(self):
        self.client.force_login(self.accountant)
        for route_name in (
            "accounting:dashboard",
            "accounting:previous_debt_list",
            "accounting:expense_list",
            "accounting:monthly_report",
            "accounting:financial_year_close",
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 403)
