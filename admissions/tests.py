from decimal import Decimal

from django.test import SimpleTestCase
from django.apps import apps
from django.core.exceptions import ValidationError

from admissions.financial_services import distribute_amount


from datetime import date
import uuid
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, UserProfile
from academics.models import Enrollment, Grade, Section
from core.models import AcademicYear, Branch, School
from parent_portal.models import Family, FamilyStudent
from students.models import Student

from .forms import DirectStudentRegistrationForm
from .models import FeePayment, GradeFee, RegistrationSettings, StudentRegistration, TransportRoute
from .services import (
    create_student_registration,
    find_existing_siblings,
    resolve_sibling_discount_for_form,
    sibling_discount_already_used,
    sibling_discount_used_registration,
)
from .financial_services import (
    build_family_payment_preview,
    create_siblings_fee_payment,
    safe_delete_fee_payment,
)
from student_support.services import financial_support_access_scope, visible_students_for_scope
from accounting.models import FeeCategory, StudentInvoice, StudentPayment


class CanonicalRegistrationIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("registrar", password="pass", is_staff=True)
        self.school = School.objects.create(name="مدرسة التسجيل", is_active=True)
        self.branch = Branch.objects.create(school=self.school, name="الرئيسي", is_main=True)
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            is_current=True,
        )
        self.grade = Grade.objects.create(school=self.school, name="الأول")
        self.section = Section.objects.create(
            academic_year=self.year, branch=self.branch, grade=self.grade, name="الشعبة العامة", is_default=True
        )
        GradeFee.objects.create(
            school=self.school, academic_year=self.year, grade=self.grade, tuition_fee="1000.00"
        )

    def test_one_registration_creates_official_student_enrollment_and_family(self):
        form = DirectStudentRegistrationForm(
            data={
                "first_name": "أحمد",
                "father_name": "محمد",
                "grandfather_name": "علي",
                "family_name": "الاختبار",
                "gender": "male",
                "guardian_name": "محمد علي",
                "guardian_identity_type": "national",
                "guardian_identity_number": "PARENT-NID-1",
                "mother_name": "الأم",
                "phone": "0791234567",
                "address": "عمان",
                "grade": self.grade.pk,
                "section": self.section.pk,
                "transport_type": "none",
                "discount_type": "none",
                "admin_discount_value": "0",
            },
            school=self.school,
            academic_year=self.year,
        )
        self.assertTrue(form.is_valid(), form.errors)
        registration = create_student_registration(form, self.user)
        self.assertEqual(Student.objects.count(), 1)
        self.assertTrue(Enrollment.objects.filter(student=registration.student, academic_year=self.year, status="active").exists())
        self.assertTrue(FamilyStudent.objects.filter(student=registration.student, is_active=True).exists())
        self.assertTrue(registration.parent_initial_username)
        self.assertTrue(registration.parent_initial_password)
        self.assertEqual(registration.student.national_id, "")
        self.assertEqual(registration.guardian_identity_number, "PARENTNID1")
        self.assertEqual(registration.first_payment, Decimal("200.00"))
        self.assertEqual(registration.remaining_amount, Decimal("800.00"))

    def test_manual_form_uses_guardian_identity_not_student_national_id(self):
        form = DirectStudentRegistrationForm(school=self.school, academic_year=self.year)
        self.assertNotIn("national_id", form.fields)
        self.assertIn("guardian_identity_number", form.fields)
        self.assertTrue(form.fields["guardian_identity_number"].required)
        self.assertEqual(list(form.fields["gender"].choices), [("", "---------"), ("male", "ذكر"), ("female", "أنثى")])

    def test_same_guardian_identity_links_siblings_to_one_family(self):
        common = {
            "father_name": "محمد",
            "grandfather_name": "علي",
            "family_name": "الاختبار",
            "gender": "male",
            "guardian_name": "محمد علي",
            "guardian_identity_type": "national",
            "guardian_identity_number": "PARENT-NID-SHARED",
            "mother_name": "الأم",
            "phone": "0791234567",
            "address": "عمان",
            "grade": self.grade.pk,
            "section": self.section.pk,
            "transport_type": "none",
            "discount_type": "none",
            "admin_discount_value": "0",
        }
        first_form = DirectStudentRegistrationForm(
            data={**common, "first_name": "أحمد"}, school=self.school, academic_year=self.year
        )
        self.assertTrue(first_form.is_valid(), first_form.errors)
        first = create_student_registration(first_form, self.user)

        second_form = DirectStudentRegistrationForm(
            data={**common, "first_name": "محمود"}, school=self.school, academic_year=self.year
        )
        self.assertTrue(second_form.is_valid(), second_form.errors)
        second = create_student_registration(second_form, self.user)

        first_family = FamilyStudent.objects.get(student=first.student, is_active=True).family
        second_family = FamilyStudent.objects.get(student=second.student, is_active=True).family
        self.assertEqual(first_family.pk, second_family.pk)

    def test_edited_first_payment_is_saved_instead_of_forcing_default_percent(self):
        form = DirectStudentRegistrationForm(
            data={
                "first_name": "ليان",
                "father_name": "خالد",
                "grandfather_name": "علي",
                "family_name": "التجربة",
                "gender": "female",
                "guardian_name": "خالد علي",
                "guardian_identity_type": "national",
                "guardian_identity_number": "PARENT-EDITED-PAYMENT",
                "mother_name": "الأم",
                "phone": "0799999999",
                "address": "عمان",
                "grade": self.grade.pk,
                "section": self.section.pk,
                "transport_type": "none",
                "discount_type": "none",
                "admin_discount_value": "0",
                "first_payment": "350.00",
            },
            school=self.school,
            academic_year=self.year,
        )
        self.assertTrue(form.is_valid(), form.errors)
        registration = create_student_registration(form, self.user)
        self.assertEqual(registration.first_payment, Decimal("350.00"))
        self.assertEqual(registration.payment.amount, Decimal("350.00"))
        self.assertEqual(registration.remaining_amount, Decimal("650.00"))

    def test_registration_token_prevents_double_submission(self):
        token = uuid.uuid4()
        data = {
            "registration_token": str(token), "first_name": "سارة", "father_name": "علي",
            "family_name": "منع التكرار", "gender": "female", "guardian_name": "علي",
            "guardian_identity_type": "national", "guardian_identity_number": "DUP-GUARDIAN",
            "phone": "0793333333", "address": "عمان", "grade": self.grade.pk,
            "section": self.section.pk, "transport_type": "none", "discount_type": "none",
            "admin_discount_value": "0", "payment_method": "cash",
        }
        form = DirectStudentRegistrationForm(data=data, school=self.school, academic_year=self.year)
        self.assertTrue(form.is_valid(), form.errors)
        first = create_student_registration(form, self.user)
        second = create_student_registration(form, self.user)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Student.objects.count(), 1)

        other_school = School.objects.create(name="مدرسة تسجيل أخرى", is_active=True)
        form.school = other_school
        with self.assertRaisesMessage(ValidationError, "معرف العملية مستخدم في مدرسة أخرى"):
            create_student_registration(form, self.user)

    def test_fee_payment_token_and_safe_delete(self):
        student = Student.objects.create(student_number="PAY-DUP", full_name="طالب دفع", grade="الأول")
        category = FeeCategory.objects.create(name="اختبار منع التكرار", amount="500")
        invoice = StudentInvoice.objects.create(
            student=student, academic_year=self.year, fee_category=category,
            amount="500", due_date=date.today(),
        )
        token = uuid.uuid4()
        first = create_siblings_fee_payment(
            main_student=student, amount="100", user=self.user,
            payment_method="cash", operation_token=token, school=self.school,
        )
        second = create_siblings_fee_payment(
            main_student=student, amount="100", user=self.user,
            payment_method="cash", operation_token=token, school=self.school,
        )
        self.assertEqual(first.pk, second.pk)
        for changed_student, changed_amount, changed_method in (
            (student, "101", "cash"),
            (student, "100", "card"),
            (
                Student.objects.create(
                    student_number="PAY-DUP-OTHER",
                    full_name="طالب آخر في المدرسة نفسها",
                    grade="الأول",
                ),
                "100",
                "cash",
            ),
        ):
            with self.subTest(student=changed_student.pk, amount=changed_amount, method=changed_method):
                with self.assertRaises(ValidationError):
                    create_siblings_fee_payment(
                        main_student=changed_student,
                        amount=changed_amount,
                        user=self.user,
                        payment_method=changed_method,
                        operation_token=token,
                        school=self.school,
                    )
        other_school = School.objects.create(name="مدرسة أخرى", is_active=True)
        with self.assertRaisesMessage(ValidationError, "معرف العملية مستخدم في مدرسة أخرى"):
            create_siblings_fee_payment(
                main_student=student, amount="100", user=self.user,
                payment_method="cash", operation_token=token, school=other_school,
            )
        self.assertEqual(invoice.payments.filter(status="posted").count(), 1)
        safe_delete_fee_payment(fee_payment=first, user=self.user, reason="اختبار تصحيح")
        invoice.refresh_from_db()
        first.refresh_from_db()
        self.assertTrue(first.is_deleted)
        self.assertEqual(invoice.remaining, Decimal("500"))
        self.assertEqual(first.receipt_number, second.receipt_number)


class FamilyPaymentDistributionTests(SimpleTestCase):
    def test_skips_fully_paid_students_and_splits_evenly(self):
        rows = [
            {"student": "A", "total": Decimal("100"), "paid": Decimal("100"), "remaining": Decimal("0")},
            {"student": "B", "total": Decimal("100"), "paid": Decimal("0"), "remaining": Decimal("100")},
            {"student": "C", "total": Decimal("100"), "paid": Decimal("50"), "remaining": Decimal("50")},
        ]
        data, left = distribute_amount(rows, Decimal("60"))
        self.assertEqual(left, Decimal("0.00"))
        self.assertEqual(data[0]["allocated"], Decimal("0.00"))
        self.assertEqual(data[1]["allocated"], Decimal("30.00"))
        self.assertEqual(data[2]["allocated"], Decimal("30.00"))

    def test_caps_each_student_at_remaining_balance(self):
        rows = [
            {"student": "A", "total": Decimal("10"), "paid": Decimal("0"), "remaining": Decimal("10")},
            {"student": "B", "total": Decimal("100"), "paid": Decimal("0"), "remaining": Decimal("100")},
        ]
        data, left = distribute_amount(rows, Decimal("50"))
        self.assertEqual(left, Decimal("0.00"))
        self.assertEqual(data[0]["allocated"], Decimal("10.00"))
        self.assertEqual(data[1]["allocated"], Decimal("40.00"))

    def test_returns_excess_for_validation(self):
        rows = [
            {"student": "A", "total": Decimal("10"), "paid": Decimal("0"), "remaining": Decimal("10")},
        ]
        data, left = distribute_amount(rows, Decimal("12.50"))
        self.assertEqual(data[0]["allocated"], Decimal("10.00"))
        self.assertEqual(left, Decimal("2.50"))

    def test_rounding_is_deterministic_to_one_cent(self):
        rows = [
            {"student": "A", "total": Decimal("10"), "paid": Decimal("0"), "remaining": Decimal("10")},
            {"student": "B", "total": Decimal("10"), "paid": Decimal("0"), "remaining": Decimal("10")},
            {"student": "C", "total": Decimal("10"), "paid": Decimal("0"), "remaining": Decimal("10")},
        ]
        data, left = distribute_amount(rows, Decimal("10.00"))
        self.assertEqual(left, Decimal("0.00"))
        self.assertEqual(sum((row["allocated"] for row in data), Decimal("0.00")), Decimal("10.00"))
        self.assertEqual([row["allocated"] for row in data], [Decimal("3.34"), Decimal("3.33"), Decimal("3.33")])


class AdmissionsSchoolScopeSecurityTests(TestCase):
    def setUp(self):
        # Create the foreign school first so an accidental active_school() lookup
        # resolves to the wrong tenant and is caught by these view tests.
        self.other_school = School.objects.create(name="مدرسة التسجيل الخارجية")
        self.school = School.objects.create(name="مدرسة التسجيل المصرح بها")
        self.branch = Branch.objects.create(school=self.school, name="فرع المستخدم")
        self.other_branch = Branch.objects.create(school=self.school, name="فرع آخر")
        self.other_school_branch = Branch.objects.create(school=self.other_school, name="الفرع الخارجي")
        self.year = self._year(self.school, "عام المدرسة المصرح بها")
        self.other_year = self._year(self.other_school, "عام المدرسة الخارجية")
        self.grade = Grade.objects.create(school=self.school, name="الصف المصرح به", order=1)
        self.other_grade = Grade.objects.create(school=self.other_school, name="الصف الخارجي", order=1)
        self.section = Section.objects.create(
            academic_year=self.year,
            branch=self.branch,
            grade=self.grade,
            name="أ",
        )
        self.other_branch_section = Section.objects.create(
            academic_year=self.year,
            branch=self.other_branch,
            grade=self.grade,
            name="ب",
        )
        self.other_school_section = Section.objects.create(
            academic_year=self.other_year,
            branch=self.other_school_branch,
            grade=self.other_grade,
            name="أ",
        )
        GradeFee.objects.create(
            school=self.school,
            academic_year=self.year,
            grade=self.grade,
            tuition_fee=Decimal("1000.00"),
        )
        GradeFee.objects.create(
            school=self.other_school,
            academic_year=self.other_year,
            grade=self.other_grade,
            tuition_fee=Decimal("9000.00"),
        )
        self.route = TransportRoute.objects.create(
            school=self.school,
            name="جولة المدرسة المصرح بها",
            full_fee=Decimal("300.00"),
        )
        self.other_route = TransportRoute.objects.create(
            school=self.other_school,
            name="جولة المدرسة الخارجية",
            full_fee=Decimal("8000.00"),
        )
        self.branch_user = self._user("admissions-branch-user", "secretary", self.branch)
        self.branch_accountant = self._user("admissions-branch-accountant", "accountant", self.branch)
        self.school_owner = self._user("admissions-school-owner", "school_owner")
        self.sibling = self._student_with_family(
            "ADM-SIBLING-LOCAL",
            "أخ من فرع آخر",
            self.school,
            self.year,
            self.other_branch_section,
            self.grade,
            "SCOPE-GUARDIAN-001",
        )
        self.external_sibling = self._student_with_family(
            "ADM-SIBLING-EXTERNAL",
            "أخ من مدرسة خارجية",
            self.other_school,
            self.other_year,
            self.other_school_section,
            self.other_grade,
            "SCOPE-GUARDIAN-001",
        )

    @staticmethod
    def _year(school, name):
        return AcademicYear.objects.create(
            school=school,
            name=name,
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            is_current=True,
        )

    def _user(self, username, role_code, branch=None):
        role, _created = Role.objects.get_or_create(
            code=role_code,
            defaults={"name": role_code, "is_active": True},
        )
        user = User.objects.create_user(
            username=username,
            password="test-password-123",
            is_staff=True,
        )
        UserProfile.objects.create(
            user=user,
            school=self.school,
            branch=branch,
            role=role,
        )
        return user

    @staticmethod
    def _student_with_family(number, name, school, year, section, grade, identity):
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
        family = Family.objects.create(
            school=school,
            guardian_name="ولي أمر النطاق",
            identity_number=identity,
        )
        FamilyStudent.objects.create(family=family, student=student)
        return student

    def _registration(self, number, school, branch, year, section, grade):
        return StudentRegistration.objects.create(
            school=school,
            branch=branch,
            academic_year=year,
            registration_number=number,
            first_name=number,
            full_name=number,
            grade=grade,
            section=section,
        )

    def test_sibling_lookup_and_discount_usage_are_limited_to_the_registration_school(self):
        siblings = find_existing_siblings(
            school=self.school,
            guardian_identity_number="scope guardian 001",
        )
        self.assertEqual(list(siblings), [self.sibling])
        self.assertFalse(
            find_existing_siblings(guardian_identity_number="SCOPE-GUARDIAN-001").exists()
        )

        external_discount = StudentRegistration.objects.create(
            school=self.other_school,
            branch=self.other_school_branch,
            academic_year=self.other_year,
            registration_number="ADM-EXTERNAL-SIBLING-DISCOUNT",
            first_name="خارجي",
            full_name="تسجيل خارجي",
            discount_type="sibling",
            sibling_student=self.external_sibling,
        )
        self.assertIsNone(sibling_discount_used_registration(siblings, school=self.school))
        self.assertEqual(
            sibling_discount_used_registration(
                find_existing_siblings(
                    school=self.other_school,
                    guardian_identity_number="SCOPE-GUARDIAN-001",
                ),
                school=self.other_school,
            ),
            external_discount,
        )
        self.assertFalse(sibling_discount_already_used(self.external_sibling, school=self.school))

        discount_type, matched_sibling, _message = resolve_sibling_discount_for_form(
            {"guardian_identity_number": "SCOPE-GUARDIAN-001"},
            RegistrationSettings.objects.create(school=self.school),
            school=self.school,
        )
        self.assertEqual(discount_type, "sibling")
        self.assertEqual(matched_sibling, self.sibling)

    def test_admission_list_is_limited_to_the_users_school_and_branch(self):
        own = self._registration(
            "ADM-SCOPE-OWN", self.school, self.branch, self.year, self.section, self.grade
        )
        other_branch = self._registration(
            "ADM-SCOPE-OTHER-BRANCH",
            self.school,
            self.other_branch,
            self.year,
            self.other_branch_section,
            self.grade,
        )
        external = self._registration(
            "ADM-SCOPE-EXTERNAL",
            self.other_school,
            self.other_school_branch,
            self.other_year,
            self.other_school_section,
            self.other_grade,
        )

        self.client.force_login(self.branch_user)
        branch_response = self.client.get(reverse("admissions:admission_list"), secure=True)
        self.assertEqual(branch_response.status_code, 200)
        self.assertEqual(
            set(branch_response.context["registrations"].values_list("pk", flat=True)),
            {own.pk},
        )

        self.client.force_login(self.school_owner)
        school_response = self.client.get(reverse("admissions:admission_list"), secure=True)
        self.assertEqual(school_response.status_code, 200)
        self.assertEqual(
            set(school_response.context["registrations"].values_list("pk", flat=True)),
            {own.pk, other_branch.pk},
        )
        self.assertNotIn(external.pk, school_response.context["registrations"].values_list("pk", flat=True))

    def test_direct_registration_uses_the_authorized_school_and_branch(self):
        self.client.force_login(self.branch_user)
        response = self.client.get(reverse("admissions:direct_registration"), secure=True)

        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertEqual(form.school, self.school)
        self.assertEqual(form.fields["grade"].queryset.get(), self.grade)
        self.assertEqual(form.fields["section"].queryset.get(), self.section)
        self.assertEqual(form.fields["transport_route"].queryset.get(), self.route)
        self.assertFalse(form.fields["sibling_student"].queryset.filter(pk=self.sibling.pk).exists())

    def test_registration_calculation_only_uses_school_local_grade_and_route_fees(self):
        self.client.force_login(self.school_owner)
        url = reverse("admissions:registration_calculate_api")
        local = self.client.get(
            url,
            {"grade": self.grade.pk, "transport_route": self.route.pk, "transport_type": "both"},
            secure=True,
        )
        self.assertEqual(local.status_code, 200)
        self.assertEqual(local.json()["tuition_fee"], "1000.00")
        self.assertEqual(local.json()["transport_fee"], "300.00")

        foreign = self.client.get(
            url,
            {
                "grade": self.other_grade.pk,
                "transport_route": self.other_route.pk,
                "transport_type": "both",
            },
            secure=True,
        )
        self.assertEqual(foreign.status_code, 200)
        self.assertEqual(foreign.json()["tuition_fee"], "0.00")
        self.assertEqual(foreign.json()["transport_fee"], "0.00")

    def test_family_payment_uses_only_current_school_invoices_and_keeps_balances_consistent(self):
        local_invoice = StudentInvoice.objects.create(
            student=self.sibling,
            academic_year=self.year,
            fee_category=FeeCategory.objects.create(name="رسوم محلية لاختبار الدفع", amount="500.00"),
            amount=Decimal("500.00"),
            due_date=date(2027, 5, 1),
        )
        foreign_invoice = StudentInvoice.objects.create(
            student=self.external_sibling,
            academic_year=self.other_year,
            fee_category=local_invoice.fee_category,
            amount=Decimal("9000.00"),
            due_date=date(2027, 5, 1),
        )

        payment = create_siblings_fee_payment(
            main_student=self.sibling,
            amount=Decimal("125.00"),
            user=self.school_owner,
            payment_method="cash",
            operation_token=uuid.uuid4(),
            school=self.school,
        )

        allocation = payment.allocations.get()
        local_invoice.refresh_from_db()
        foreign_invoice.refresh_from_db()
        self.assertEqual(payment.school_id, self.school.pk)
        self.assertEqual(allocation.student_id, self.sibling.pk)
        self.assertEqual(allocation.invoice_id, local_invoice.pk)
        self.assertEqual(allocation.amount, payment.total_amount)
        self.assertEqual(payment.total_due_before - payment.total_due_after, payment.total_amount)
        self.assertEqual(local_invoice.remaining, Decimal("375.00"))
        self.assertEqual(foreign_invoice.remaining, Decimal("9000.00"))

    def test_sibling_payment_rejects_out_of_branch_family_from_preview_and_creation(self):
        selected_student = self._student_with_family(
            "ADM-SIBLING-PAYMENT-LOCAL",
            "طالب الفرع المصرح",
            self.school,
            self.year,
            self.section,
            self.grade,
            "SCOPE-PAYMENT-GUARDIAN",
        )
        family = selected_student.family_links.get().family
        self.sibling.family_links.filter(is_active=True).update(family=family)
        category = FeeCategory.objects.create(name="رسوم الأسرة خارج الفرع", amount=Decimal("500.00"))
        for student, number in (
            (selected_student, "ADM-SCOPE-PAYMENT-LOCAL"),
            (self.sibling, "ADM-SCOPE-PAYMENT-OTHER-BRANCH"),
        ):
            StudentInvoice.objects.create(
                student=student,
                academic_year=self.year,
                fee_category=category,
                amount=Decimal("500.00"),
                due_date=date(2027, 5, 1),
                invoice_number=number,
            )

        self.client.force_login(self.branch_accountant)
        preview_response = self.client.get(
            reverse("admissions:fee_payment_preview_api"),
            {"student": selected_student.pk, "amount": "100.00"},
            secure=True,
        )
        self.assertEqual(preview_response.status_code, 404)
        for method in ("get", "post"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(
                    reverse("admissions:fee_payment_create"),
                    {"student": selected_student.pk, "amount": "100.00", "payment_method": "cash"},
                    secure=True,
                )
                self.assertEqual(response.status_code, 404)

        scope = financial_support_access_scope(self.branch_accountant)
        visible_students = visible_students_for_scope(scope)
        with self.assertRaisesMessage(ValidationError, "خارج نطاق الصلاحية"):
            build_family_payment_preview(
                selected_student,
                "100.00",
                academic_year=self.year,
                school=self.school,
                visible_students=visible_students,
            )
        with self.assertRaisesMessage(ValidationError, "خارج نطاق الصلاحية"):
            create_siblings_fee_payment(
                main_student=selected_student,
                amount="100.00",
                user=self.branch_accountant,
                payment_method="cash",
                operation_token=uuid.uuid4(),
                school=self.school,
                visible_students=visible_students,
            )
        self.assertFalse(FeePayment.objects.filter(main_student=selected_student).exists())
        self.assertFalse(StudentPayment.objects.filter(invoice__student__in=[selected_student, self.sibling]).exists())

    def test_sibling_check_hides_cross_school_and_out_of_branch_student_identity(self):
        self.client.force_login(self.branch_user)
        response = self.client.get(
            reverse("admissions:sibling_check_api"),
            {"guardian_identity_number": "SCOPE-GUARDIAN-001"},
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["has_sibling"])
        self.assertEqual(response.json()["sibling_id"], "")
        self.assertEqual(response.json()["sibling_name"], "")
        self.assertNotIn("أخ من فرع آخر", response.json()["message"])
        self.assertNotIn("أخ من مدرسة خارجية", response.json()["message"])

        self.client.force_login(self.school_owner)
        school_response = self.client.get(
            reverse("admissions:sibling_check_api"),
            {"guardian_identity_number": "SCOPE-GUARDIAN-001"},
            secure=True,
        )
        self.assertEqual(school_response.status_code, 200)
        self.assertEqual(school_response.json()["sibling_id"], self.sibling.pk)
        self.assertEqual(school_response.json()["sibling_name"], self.sibling.full_name)
        self.assertNotIn("أخ من مدرسة خارجية", school_response.json()["message"])

    def test_registration_calculation_and_sibling_check_require_management_access(self):
        ordinary_user = User.objects.create_user("ordinary-admissions-user", password="test-password-123")
        self.client.force_login(ordinary_user)

        for route in (
            reverse("admissions:registration_calculate_api"),
            reverse("admissions:sibling_check_api"),
        ):
            with self.subTest(route=route):
                response = self.client.get(route, secure=True)
                self.assertEqual(response.status_code, 302)


class LegacyAdmissionApplicationRemovalTests(SimpleTestCase):
    def test_legacy_admission_application_model_is_not_registered(self):
        with self.assertRaises(LookupError):
            apps.get_model("admissions", "AdmissionApplication")

    def test_canonical_admission_list_uses_student_registrations_only(self):
        from pathlib import Path
        from django.conf import settings

        source = (Path(settings.BASE_DIR) / "admissions" / "views.py").read_text(encoding="utf-8")
        self.assertNotIn("AdmissionApplication", source)
        self.assertIn("StudentRegistration.objects", source)
