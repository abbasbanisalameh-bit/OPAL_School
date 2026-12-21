from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, UserProfile
from accounting.models import FeeCategory, Receipt, StudentInvoice, StudentPayment
from documents.models import IssuedDocument, StudentIssuedDocument
from admissions.models import FeePayment, FeePaymentAllocation
from academics.models import Enrollment, Grade, Section
from core.models import AcademicYear, Branch, School
from students.models import Student

from .models import Family, FamilyStudent
from student_support.services import support_access_scope
from .access import family_queryset_for_scope
from .workflow import students_for_user


User = get_user_model()


class FamilyManagementScopeSecurityTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة النطاق الأسري")
        self.other_school = School.objects.create(name="مدرسة خارجية")
        self.branch = Branch.objects.create(school=self.school, name="الفرع الأول")
        self.other_branch = Branch.objects.create(school=self.school, name="الفرع الثاني")
        self.external_branch = Branch.objects.create(school=self.other_school, name="فرع خارجي")
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026-2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            midyear_break_start=date(2027, 1, 15),
            midyear_break_end=date(2027, 1, 25),
            is_current=True,
        )
        self.other_year = AcademicYear.objects.create(
            school=self.other_school,
            name="2026-2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            midyear_break_start=date(2027, 1, 15),
            midyear_break_end=date(2027, 1, 25),
            is_current=True,
        )
        self.grade = Grade.objects.create(school=self.school, name="الأول", order=1)
        self.other_grade = Grade.objects.create(school=self.other_school, name="الأول", order=1)
        self.section = Section.objects.create(
            academic_year=self.year, branch=self.branch, grade=self.grade, name="أ"
        )
        self.other_section = Section.objects.create(
            academic_year=self.year, branch=self.other_branch, grade=self.grade, name="ب"
        )
        self.external_section = Section.objects.create(
            academic_year=self.other_year,
            branch=self.external_branch,
            grade=self.other_grade,
            name="أ",
        )
        self.branch_student = self._student("FAM-1", "طالب الفرع الأول", self.section, self.year, self.grade)
        self.other_branch_student = self._student("FAM-2", "طالب الفرع الثاني", self.other_section, self.year, self.grade)
        self.external_student = self._student("FAM-3", "طالب المدرسة الخارجية", self.external_section, self.other_year, self.other_grade)
        self.cross_school_student = self._student("FAM-4", "طالب مرتبط خارج المدرسة", self.external_section, self.other_year, self.other_grade)

        self.family = Family.objects.create(
            school=self.school,
            guardian_name="ولي أمر النطاق",
            identity_number="MIXED-SCOPE-GUARDIAN-ID",
            phone="0791111222",
        )
        FamilyStudent.objects.create(family=self.family, student=self.branch_student)
        FamilyStudent.objects.create(family=self.family, student=self.other_branch_student)
        FamilyStudent.objects.create(family=self.family, student=self.cross_school_student)
        self.external_family = Family.objects.create(
            school=self.other_school,
            guardian_name="ولي أمر خارجي",
            phone="0793333444",
        )
        FamilyStudent.objects.create(family=self.external_family, student=self.external_student)

        category = FeeCategory.objects.create(name="رسوم خصوصية", amount=Decimal("9876.54"))
        StudentInvoice.objects.create(
            student=self.branch_student,
            academic_year=self.year,
            fee_category=category,
            amount=Decimal("9876.54"),
            due_date=date(2027, 1, 1),
        )

        self.secretary = self._user("family-secretary", "secretary", self.branch)
        self.accountant = self._user("family-accountant", "accountant", self.branch)
        self.owner = self._user("family-owner", "school_owner")
        self.shared_payment = FeePayment.objects.create(
            school=self.school,
            receipt_number="FEE-CROSS-BRANCH-001",
            scope="all_siblings",
            main_student=self.branch_student,
            guardian_name=self.family.guardian_name,
            phone=self.family.phone,
            total_amount=Decimal("300.00"),
            total_due_before=Decimal("900.00"),
            total_due_after=Decimal("600.00"),
            created_by=self.accountant,
        )
        FeePaymentAllocation.objects.create(
            fee_payment=self.shared_payment,
            student=self.branch_student,
            amount=Decimal("100.00"),
        )
        FeePaymentAllocation.objects.create(
            fee_payment=self.shared_payment,
            student=self.other_branch_student,
            amount=Decimal("200.00"),
        )

    def _student(self, number, name, section, year, grade):
        student = Student.objects.create(
            student_number=number,
            full_name=name,
            grade=grade.name,
            section=section.name,
        )
        Enrollment.objects.create(
            student=student,
            academic_year=year,
            grade=grade,
            section=section,
            status="active",
        )
        return student

    def _user(self, username, role_code, branch=None):
        role, _ = Role.objects.get_or_create(
            code=role_code,
            defaults={"name": role_code, "is_active": True},
        )
        user = User.objects.create_user(username=username, password="test-password-123", is_staff=True)
        UserProfile.objects.create(
            user=user,
            school=self.school,
            branch=branch,
            role=role,
        )
        return user

    def test_branch_family_list_and_detail_do_not_disclose_out_of_branch_children_or_finance(self):
        self.client.force_login(self.secretary)
        listing = self.client.get(reverse("parent_portal:family_management"), secure=True)
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "طالب الفرع الأول")
        self.assertNotContains(listing, "طالب الفرع الثاني")
        self.assertNotContains(listing, "فحص الملفات المكررة")

        detail = self.client.get(
            reverse("parent_portal:family_detail", args=[self.family.pk]),
            secure=True,
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "طالب الفرع الأول")
        self.assertNotContains(detail, "طالب الفرع الثاني")
        self.assertNotContains(detail, "9876.54")
        self.assertNotContains(detail, "كشف مطبوع")
        self.assertNotContains(detail, "سياسة الرسوم")
        self.assertFalse(detail.context["can_manage_financial_support"])
        self.assertFalse(detail.context["can_manage_family_identity"])

    def test_financial_endpoints_require_a_financial_role_and_scope_students(self):
        self.client.force_login(self.secretary)
        for route in (
            reverse("parent_portal:family_statement_print", args=[self.family.pk]),
            reverse("parent_portal:family_statement_csv", args=[self.family.pk]),
            reverse("parent_portal:family_receipt_print", args=[self.family.pk, "fee", 999]),
            reverse("documents:issue_guardian", args=[self.family.pk]),
            reverse("admissions:fee_payment_create"),
            reverse("admissions:fee_payment_search_api"),
            reverse("admissions:fee_payment_archive"),
        ):
            with self.subTest(route=route):
                response = self.client.get(route, secure=True)
                self.assertEqual(response.status_code, 403)

        self.client.force_login(self.accountant)
        statement = self.client.get(
            reverse("parent_portal:family_statement_print", args=[self.family.pk]),
            secure=True,
        )
        self.assertEqual(statement.status_code, 200)
        self.assertContains(statement, "طالب الفرع الأول")
        self.assertNotContains(statement, "طالب الفرع الثاني")
        self.assertRegex(statement.content.decode(), r"9876[.,]54")

    def test_branch_accountant_cannot_see_or_print_familywide_receipts_across_branches(self):
        invoice = StudentInvoice.objects.get(student=self.branch_student, academic_year=self.year)
        accounting_payment = StudentPayment.objects.create(
            invoice=invoice,
            amount=Decimal("100.00"),
            payment_method="cash",
            created_by=self.accountant,
        )
        accounting_receipt = Receipt.objects.create(
            payment=accounting_payment,
            receipt_number="FEE-CROSS-BRANCH-ACCOUNTING-001",
        )
        FeePaymentAllocation.objects.filter(
            fee_payment=self.shared_payment,
            student=self.branch_student,
        ).update(accounting_payment=accounting_payment)

        self.client.force_login(self.accountant)
        detail = self.client.get(
            reverse("parent_portal:family_detail", args=[self.family.pk]),
            secure=True,
        )
        statement = self.client.get(
            reverse("parent_portal:family_statement_print", args=[self.family.pk]),
            secure=True,
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(statement.status_code, 200)
        self.assertNotContains(detail, "FEE-CROSS-BRANCH-001")
        self.assertNotContains(detail, accounting_receipt.receipt_number)
        self.assertNotContains(statement, "FEE-CROSS-BRANCH-001")
        self.assertEqual(detail.context["payments"], [])
        self.assertNotIn(
            "FEE-CROSS-BRANCH-001",
            [item["receipt_number"] for item in detail.context["receipt_history"]],
        )
        self.assertNotIn(
            accounting_receipt.receipt_number,
            [item["receipt_number"] for item in detail.context["receipt_history"]],
        )

        family_receipt = self.client.get(
            reverse(
                "parent_portal:family_receipt_print",
                args=[self.family.pk, "fee", self.shared_payment.pk],
            ),
            secure=True,
        )
        fee_receipt = self.client.get(
            reverse("admissions:fee_payment_receipt", args=[self.shared_payment.pk]),
            secure=True,
        )
        accounting_family_receipt = self.client.get(
            reverse(
                "parent_portal:family_receipt_print",
                args=[self.family.pk, "accounting", accounting_receipt.pk],
            ),
            secure=True,
        )
        guardian_document = self.client.get(
            reverse("documents:issue_guardian", args=[self.family.pk]),
            secure=True,
        )
        identity_update = self.client.post(
            reverse("parent_portal:family_update", args=[self.family.pk]),
            {},
            secure=True,
        )
        account_create = self.client.post(
            reverse("parent_portal:family_account_create", args=[self.family.pk]),
            {},
            secure=True,
        )
        self.assertEqual(family_receipt.status_code, 404)
        self.assertEqual(fee_receipt.status_code, 404)
        self.assertEqual(accounting_family_receipt.status_code, 404)
        self.assertEqual(guardian_document.status_code, 403)
        self.assertEqual(identity_update.status_code, 403)
        self.assertEqual(account_create.status_code, 403)

    def test_branch_finance_routes_scope_search_preview_archive_and_mutations(self):
        self.client.force_login(self.accountant)

        search = self.client.get(
            reverse("admissions:fee_payment_search_api"),
            {"q": self.other_branch_student.student_number},
            secure=True,
        )
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json()["results"], [])

        local_search = self.client.get(
            reverse("admissions:fee_payment_search_api"),
            {"q": self.branch_student.student_number},
            secure=True,
        )
        self.assertEqual(local_search.status_code, 200)
        self.assertEqual(
            local_search.json()["results"][0]["guardian_identity"],
            "-",
        )
        self.assertNotIn("MIXED-SCOPE-GUARDIAN-ID", local_search.content.decode())

        for route in (
            reverse("admissions:fee_payment_create"),
            reverse("admissions:fee_payment_preview_api"),
            reverse("admissions:previous_debt_payment", args=[self.other_branch_student.pk]),
        ):
            with self.subTest(route=route):
                response = self.client.get(
                    route,
                    {"student": self.branch_student.pk},
                    secure=True,
                )
                self.assertEqual(response.status_code, 404)

        preview = self.client.get(
            reverse("admissions:fee_payment_preview_api"),
            {"student": self.other_branch_student.pk, "amount": "100.00"},
            secure=True,
        )
        self.assertEqual(preview.status_code, 404)

        archive = self.client.get(reverse("admissions:fee_payment_archive"), secure=True)
        self.assertEqual(archive.status_code, 200)
        self.assertNotContains(archive, "FEE-CROSS-BRANCH-001")

        deleted = self.client.post(
            reverse("admissions:fee_payment_safe_delete", args=[self.shared_payment.pk]),
            {"reason": "تجربة منع حذف إيصال خارج النطاق"},
            secure=True,
        )
        self.assertEqual(deleted.status_code, 404)
        self.shared_payment.refresh_from_db()
        self.assertFalse(self.shared_payment.is_deleted)

    def test_fee_payment_with_foreign_invoice_allocation_is_hidden_from_school_scope(self):
        category = FeeCategory.objects.create(
            name="رسوم مدرسة أخرى", amount=Decimal("400.00")
        )
        foreign_invoice = StudentInvoice.objects.create(
            student=self.branch_student,
            academic_year=self.other_year,
            fee_category=category,
            amount=Decimal("400.00"),
            due_date=date(2027, 2, 1),
        )
        cross_school_payment = FeePayment.objects.create(
            school=self.school,
            receipt_number="FEE-FOREIGN-INVOICE-001",
            main_student=self.branch_student,
            total_amount=Decimal("100.00"),
            payment_method="cash",
            created_by=self.accountant,
        )
        FeePaymentAllocation.objects.create(
            fee_payment=cross_school_payment,
            student=self.branch_student,
            invoice=foreign_invoice,
            amount=Decimal("100.00"),
        )

        self.client.force_login(self.accountant)
        archive = self.client.get(reverse("admissions:fee_payment_archive"), secure=True)
        self.assertEqual(archive.status_code, 200)
        self.assertNotContains(archive, cross_school_payment.receipt_number)

        from parent_portal.receipt_services import build_guardian_receipt_history

        history = build_guardian_receipt_history([self.branch_student], school=self.school)
        self.assertNotIn(
            cross_school_payment.receipt_number,
            {row["receipt_number"] for row in history},
        )

    def test_schoolwide_family_operations_still_respect_school_boundary(self):
        self.client.force_login(self.owner)
        detail = self.client.get(
            reverse("parent_portal:family_detail", args=[self.family.pk]),
            secure=True,
        )
        issue = self.client.get(
            reverse("documents:issue_guardian", args=[self.family.pk]),
            secure=True,
        )
        self.assertEqual(detail.status_code, 200)
        self.assertFalse(detail.context["can_manage_family_identity"])
        self.assertEqual(detail.context["payments"], [])
        self.assertEqual(issue.status_code, 403)

    def test_cross_school_family_ids_are_not_resolvable_in_another_school_scope(self):
        scope = support_access_scope(self.secretary)
        visible_families = family_queryset_for_scope(scope)
        self.assertTrue(visible_families.filter(pk=self.family.pk).exists())
        self.assertFalse(visible_families.filter(pk=self.external_family.pk).exists())

        self.client.force_login(self.secretary)
        response = self.client.get(
            reverse("parent_portal:family_detail", args=[self.external_family.pk]),
            secure=True,
        )
        self.assertEqual(response.status_code, 404)

    def test_parent_portal_rejects_cross_school_child_links(self):
        parent = User.objects.create_user("family-scope-parent", password="parent-test-password")
        self.family.user = parent
        self.family.save(update_fields=["user"])
        self.client.force_login(parent)

        self.assertEqual(
            {student.pk for student in students_for_user(parent)},
            {self.branch_student.pk, self.other_branch_student.pk},
        )
        children = self.client.get(reverse("parent_portal:children"), secure=True)
        self.assertEqual(children.status_code, 200)
        self.assertContains(children, self.branch_student.full_name)
        self.assertNotContains(children, self.cross_school_student.full_name)

        detail = self.client.get(
            reverse("parent_portal:student_detail", args=[self.cross_school_student.pk]),
            secure=True,
        )
        personal_update = self.client.get(
            reverse("parent_portal:student_personal_update", args=[self.cross_school_student.pk]),
            secure=True,
        )
        self.assertEqual(detail.status_code, 403)
        self.assertEqual(personal_update.status_code, 403)

    def test_parent_document_list_hides_documents_owned_by_another_school(self):
        parent = User.objects.create_user("parent-doc-scope", password="test-password")
        self.family.user = parent
        self.family.save(update_fields=["user"])
        local_document = IssuedDocument.objects.create(
            school=self.school,
            branch=self.branch,
            student=self.branch_student,
            document_number="DOC-PARENT-LOCAL",
            title="وثيقة المدرسة الحالية",
            content="محتوى محلي",
        )
        foreign_document = IssuedDocument.objects.create(
            school=self.other_school,
            branch=self.external_branch,
            student=self.cross_school_student,
            document_number="DOC-PARENT-FOREIGN",
            title="وثيقة مدرسة أخرى",
            content="محتوى خارجي",
        )
        StudentIssuedDocument.objects.create(
            student=self.branch_student, issued_document=local_document
        )
        StudentIssuedDocument.objects.create(
            student=self.cross_school_student, issued_document=foreign_document
        )

        self.client.force_login(parent)
        response = self.client.get(reverse("parent_portal:documents"), secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, local_document.document_number)
        self.assertNotContains(response, foreign_document.document_number)

    def test_branch_staff_cannot_merge_schoolwide_guardian_records(self):
        self.client.force_login(self.secretary)
        response = self.client.get(reverse("parent_portal:guardian_duplicates"), secure=True)
        self.assertEqual(response.status_code, 403)

    def test_financial_statements_keep_student_records_in_the_authorized_school(self):
        local_invoice = StudentInvoice.objects.get(
            student=self.branch_student,
            academic_year=self.year,
        )
        foreign_invoice = StudentInvoice.objects.create(
            student=self.branch_student,
            academic_year=self.other_year,
            fee_category=local_invoice.fee_category,
            amount=Decimal("4321.00"),
            due_date=date(2027, 1, 1),
        )
        Enrollment.objects.create(
            student=self.branch_student,
            academic_year=self.other_year,
            grade=self.other_grade,
            section=self.external_section,
            status="completed",
        )
        foreign_payment = StudentPayment.objects.create(
            invoice=foreign_invoice,
            amount=Decimal("25.00"),
            payment_method="cash",
            created_by=self.accountant,
        )
        foreign_receipt = Receipt.objects.create(
            payment=foreign_payment,
            receipt_number="FOREIGN-SCHOOL-RECEIPT-001",
        )

        self.client.force_login(self.accountant)
        financial_record = self.client.get(
            reverse("admissions:student_financial_record", args=[self.branch_student.pk]),
            secure=True,
        )
        statement = self.client.get(
            reverse("accounting:student_statement", args=[self.branch_student.pk]),
            secure=True,
        )
        family_statement = self.client.get(
            reverse("parent_portal:family_statement_print", args=[self.family.pk]),
            secure=True,
        )
        archive = self.client.get(reverse("admissions:fee_payment_archive"), secure=True)
        foreign_receipt_print = self.client.get(
            reverse("accounting:receipt_print", args=[foreign_receipt.pk]),
            secure=True,
        )
        foreign_payment_delete = self.client.post(
            reverse("accounting:payment_safe_delete", args=[foreign_payment.pk]),
            {"reason": "محاولة حذف دفعة مدرسة أخرى"},
            secure=True,
        )

        self.assertEqual(financial_record.status_code, 200)
        self.assertEqual(financial_record.context["current_year"], self.year)
        self.assertEqual(
            {invoice.pk for invoice in financial_record.context["invoices"]},
            {local_invoice.pk},
        )
        self.assertNotContains(financial_record, foreign_invoice.invoice_number)
        self.assertEqual(statement.status_code, 200)
        self.assertEqual(statement.context["academic_year"], self.year)
        self.assertEqual(
            {invoice.pk for invoice in statement.context["invoices"]},
            {local_invoice.pk},
        )
        self.assertNotContains(statement, foreign_invoice.invoice_number)
        self.assertEqual(family_statement.status_code, 200)
        self.assertNotContains(family_statement, "4321.00")
        self.assertEqual(archive.status_code, 200)
        self.assertNotContains(archive, foreign_receipt.receipt_number)
        self.assertEqual(foreign_receipt_print.status_code, 404)
        self.assertEqual(foreign_payment_delete.status_code, 404)
        foreign_payment.refresh_from_db()
        self.assertEqual(foreign_payment.status, "posted")

    def test_student_360_limits_siblings_and_financial_context_to_authorized_scope(self):
        self.client.force_login(self.secretary)
        response = self.client.get(
            reverse("students:student_360", args=[self.branch_student.pk]),
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "طالب الفرع الثاني")
        self.assertNotContains(response, "9876,54")
        self.assertNotContains(response, "9876.54")
        self.assertFalse(response.context["can_manage_financial_support"])
        self.assertEqual(response.context["siblings"], [])
        self.assertEqual(response.context["invoices"], [])
        self.assertEqual(response.context["allocations"], [])
        self.assertEqual(response.context["finance"]["status"], "restricted")
