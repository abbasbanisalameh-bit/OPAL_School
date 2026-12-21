from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, UserProfile
from academics.models import Enrollment, Grade, Section
from admissions.models import StudentRegistration
from core.models import AcademicYear, Branch, School
from students.models import Student

from .forms import SupportCaseCreateForm, SupportTaskCreateForm
from .models import DataQualityIssue, SupportAuditEvent, SupportCase, SupportTask
from .services import (
    can_manage_financial_support,
    case_queryset_for_scope,
    financial_support_access_scope,
    scan_data_quality_issues,
    student_is_visible_in_scope,
    support_access_scope,
    visible_students_for_scope,
)


User = get_user_model()


class StudentSupportTestDataMixin:
    def setUp(self):
        self.school = School.objects.create(name="مدرسة النطاق")
        self.other_school = School.objects.create(name="مدرسة أخرى")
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
        self.grade = Grade.objects.create(school=self.school, name="الصف الأول", order=1)
        self.other_grade = Grade.objects.create(school=self.other_school, name="الصف الأول", order=1)
        self.section = Section.objects.create(
            academic_year=self.year,
            branch=self.branch,
            grade=self.grade,
            name="أ",
        )
        self.other_section = Section.objects.create(
            academic_year=self.year,
            branch=self.other_branch,
            grade=self.grade,
            name="ب",
        )
        self.external_section = Section.objects.create(
            academic_year=self.other_year,
            branch=self.external_branch,
            grade=self.other_grade,
            name="أ",
        )
        self.student = self.make_student("ST-100", "طالب الفرع الأول")
        self.other_branch_student = self.make_student("ST-200", "طالب الفرع الثاني")
        self.external_student = self.make_student("ST-300", "طالب المدرسة الأخرى")
        self.unplaced_student = self.make_student("ST-400", "طالب بلا تسجيل مدرسة")
        self.add_enrollment(self.student, self.section, self.year, self.grade)
        self.add_enrollment(self.other_branch_student, self.other_section, self.year, self.grade)
        self.add_enrollment(self.external_student, self.external_section, self.other_year, self.other_grade)
        self.schoolwide_user = self.make_user("schoolwide", "school_owner", self.school)
        self.branch_user = self.make_user("branch_staff", "secretary", self.school, self.branch)
        self.accountant = self.make_user("accountant", "accountant", self.school, self.branch)

    @staticmethod
    def make_student(number, name, **values):
        return Student.objects.create(
            student_number=number,
            full_name=name,
            grade="الصف الأول",
            **values,
        )

    @staticmethod
    def add_enrollment(student, section, year, grade):
        return Enrollment.objects.create(
            student=student,
            academic_year=year,
            grade=grade,
            section=section,
            status="active",
        )

    @staticmethod
    def make_user(username, role_code, school=None, branch=None, *, is_superuser=False):
        role, _ = Role.objects.get_or_create(
            code=role_code,
            defaults={"name": role_code, "is_active": True},
        )
        user = User.objects.create_user(
            username=username,
            password="test-password-123",
            is_staff=True,
            is_superuser=is_superuser,
        )
        UserProfile.objects.create(user=user, school=school, branch=branch, role=role)
        return user


class SupportScopeTests(StudentSupportTestDataMixin, TestCase):
    def test_schoolwide_students_are_limited_to_the_selected_school(self):
        scope = support_access_scope(self.schoolwide_user)
        visible_ids = set(visible_students_for_scope(scope).values_list("pk", flat=True))

        self.assertEqual(visible_ids, {self.student.pk, self.other_branch_student.pk})
        self.assertNotIn(self.external_student.pk, visible_ids)
        self.assertNotIn(self.unplaced_student.pk, visible_ids)

    def test_branch_staff_only_see_students_placed_in_their_branch(self):
        scope = support_access_scope(self.branch_user)
        visible_ids = set(visible_students_for_scope(scope).values_list("pk", flat=True))

        self.assertEqual(visible_ids, {self.student.pk})

    def test_individual_student_scope_matches_the_visible_queryset_and_registration_fallback(self):
        registration_only_branch_placement = self.make_student(
            "ST-REG-BRANCH",
            "طالب قيده بلا شعبة",
        )
        Enrollment.objects.create(
            student=registration_only_branch_placement,
            academic_year=self.year,
            grade=self.grade,
            section=None,
            status="active",
        )
        StudentRegistration.objects.create(
            school=self.school,
            branch=self.branch,
            academic_year=self.year,
            registration_number="REG-SCOPE-BRANCH",
            student=registration_only_branch_placement,
            grade=self.grade,
            first_name="طالب",
            full_name=registration_only_branch_placement.full_name,
        )

        branch_scope = support_access_scope(self.branch_user)
        visible_ids = set(visible_students_for_scope(branch_scope).values_list("pk", flat=True))
        for student in (
            self.student,
            self.other_branch_student,
            self.external_student,
            self.unplaced_student,
            registration_only_branch_placement,
        ):
            with self.subTest(student=student.student_number):
                self.assertEqual(
                    student_is_visible_in_scope(student, branch_scope),
                    student.pk in visible_ids,
                )
        self.assertIn(registration_only_branch_placement.pk, visible_ids)

    def test_schoolwide_user_without_school_is_denied_instead_of_using_first_active_school(self):
        unassigned_manager = self.make_user("unassigned", "super_admin")

        with self.assertRaises(PermissionDenied):
            support_access_scope(unassigned_manager)

    def test_inactive_schoolwide_role_does_not_preserve_elevated_access(self):
        manager = self.make_user("inactive-schoolwide", "school_owner", self.school)
        manager.profile.role.is_active = False
        manager.profile.role.save(update_fields=["is_active"])

        self.assertFalse(can_manage_financial_support(manager))
        with self.assertRaises(PermissionDenied):
            support_access_scope(manager)
        with self.assertRaises(PermissionDenied):
            financial_support_access_scope(manager)

    def test_case_queryset_hides_financial_cases_from_unauthorized_branch_staff(self):
        common = {
            "school": self.school,
            "branch": self.branch,
            "academic_year": self.year,
            "student": self.student,
            "title": "متابعة",
            "due_date": date(2027, 1, 10),
            "created_by": self.branch_user,
        }
        public_case = SupportCase.objects.create(
            **common,
            reason=SupportCase.Reason.ATTENDANCE,
        )
        financial_values = {**common, "title": "متابعة مالية"}
        financial_case = SupportCase.objects.create(
            **financial_values,
            reason=SupportCase.Reason.FINANCIAL,
        )

        branch_scope = support_access_scope(self.branch_user)
        accountant_scope = support_access_scope(self.accountant)
        self.assertEqual(
            set(case_queryset_for_scope(branch_scope).values_list("pk", flat=True)),
            {public_case.pk},
        )
        self.assertEqual(
            set(case_queryset_for_scope(accountant_scope).values_list("pk", flat=True)),
            {public_case.pk, financial_case.pk},
        )

    def test_create_forms_use_scoped_students_and_task_form_initializes(self):
        scope = support_access_scope(self.branch_user)
        case_form = SupportCaseCreateForm(scope=scope)
        task_form = SupportTaskCreateForm(scope=scope)

        self.assertEqual(
            set(case_form.fields["student"].queryset.values_list("pk", flat=True)),
            {self.student.pk},
        )
        self.assertEqual(
            set(task_form.fields), {"title", "action", "priority", "due_date", "assigned_to"}
        )


class SupportWorkflowTests(StudentSupportTestDataMixin, TestCase):
    def test_case_task_and_closure_workflow_requires_human_outcomes(self):
        self.client.force_login(self.schoolwide_user)
        response = self.client.post(
            reverse("student_support:case_create"),
            {
                "student": self.student.pk,
                "title": "متابعة حضور",
                "reason": SupportCase.Reason.ATTENDANCE,
                "priority": SupportCase.Priority.NORMAL,
                "due_date": "2027-01-20",
                "assigned_to": self.schoolwide_user.pk,
                "summary": "مراجعة سجل الحضور مع الفريق.",
                "private_notes": "ملاحظة للفريق المسؤول.",
                "initial_action": "مراجعة سجل الحضور وتحديد موعد متابعة.",
            },
            secure=True,
        )

        case = SupportCase.objects.get(student=self.student)
        first_task = case.tasks.get()
        self.assertRedirects(
            response,
            reverse("student_support:case_detail", args=[case.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(first_task.status, SupportTask.Status.OPEN)
        self.assertEqual(case.audit_events.count(), 2)

        detail_response = self.client.get(
            reverse("student_support:case_detail", args=[case.pk]),
            secure=True,
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "ملاحظة للفريق المسؤول")

        response = self.client.post(
            reverse("student_support:task_update", args=[first_task.pk]),
            {"status": SupportTask.Status.COMPLETED, "outcome": "تمت مراجعة الحضور مع مربي الصف."},
            secure=True,
        )
        self.assertRedirects(
            response,
            reverse("student_support:case_detail", args=[case.pk]),
            fetch_redirect_response=False,
        )
        first_task.refresh_from_db()
        self.assertEqual(first_task.status, SupportTask.Status.COMPLETED)
        self.assertEqual(first_task.outcome, "تمت مراجعة الحضور مع مربي الصف.")

        response = self.client.post(
            reverse("student_support:case_update", args=[case.pk]),
            {
                "status": SupportCase.Status.CLOSED,
                "priority": SupportCase.Priority.NORMAL,
                "due_date": "2027-01-20",
                "assigned_to": self.schoolwide_user.pk,
                "outcome": SupportCase.Outcome.SUPPORTED,
                "outcome_notes": "جرى تقديم الدعم ومراجعة الخطة.",
                "private_notes": "ملاحظة للفريق المسؤول.",
            },
            secure=True,
        )
        self.assertRedirects(response, reverse("student_support:case_detail", args=[case.pk]), fetch_redirect_response=False)
        case.refresh_from_db()
        self.assertEqual(case.status, SupportCase.Status.CLOSED)
        self.assertEqual(case.outcome, SupportCase.Outcome.SUPPORTED)
        self.assertTrue(case.closed_at)

        response = self.client.post(
            reverse("student_support:task_create", args=[case.pk]),
            {},
            secure=True,
        )
        self.assertRedirects(
            response,
            reverse("student_support:case_detail", args=[case.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(case.tasks.count(), 1)

    def test_data_quality_scan_creates_review_candidates_without_changing_student(self):
        registration_only = self.make_student("ST-500", "سجل يحتاج مراجعة")
        StudentRegistration.objects.create(
            school=self.school,
            branch=self.branch,
            academic_year=self.year,
            registration_number="REG-SUPPORT-500",
            student=registration_only,
            grade=self.grade,
            first_name="سجل",
            full_name=registration_only.full_name,
        )
        original_fields = (
            registration_only.phone,
            registration_only.guardian_name,
            registration_only.gender,
            registration_only.grade,
        )
        scope = support_access_scope(self.schoolwide_user)

        first_scan = scan_data_quality_issues(scope)
        second_scan = scan_data_quality_issues(scope)

        registration_only.refresh_from_db()
        self.assertEqual(original_fields, (
            registration_only.phone,
            registration_only.guardian_name,
            registration_only.gender,
            registration_only.grade,
        ))
        self.assertGreater(first_scan["created"], 0)
        self.assertEqual(second_scan["created"], 0)
        self.assertEqual(
            DataQualityIssue.objects.filter(student=registration_only, status=DataQualityIssue.Status.PENDING).count(),
            4,
        )
        self.assertFalse(SupportAuditEvent.objects.exists())

    def test_report_ignores_malformed_branch_and_year_filters(self):
        self.client.force_login(self.schoolwide_user)
        response = self.client.get(
            reverse("student_support:reports"),
            {"branch": "not-a-number", "year": "also-not-a-number"},
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_branch"], "")
        self.assertEqual(response.context["selected_year"], "")


class StudentFinancialViewPermissionTests(StudentSupportTestDataMixin, TestCase):
    def test_financial_pages_require_finance_role_and_respect_branch_scope(self):
        student_record_url = reverse("admissions:student_financial_record", args=[self.student.pk])
        student_statement_url = reverse("accounting:student_statement", args=[self.student.pk])
        self.client.force_login(self.branch_user)
        for url in (student_record_url, student_statement_url):
            response = self.client.get(url, secure=True)
            self.assertEqual(response.status_code, 403, url)

        self.client.force_login(self.accountant)
        self.assertEqual(self.client.get(student_record_url, secure=True).status_code, 200)
        self.assertEqual(self.client.get(student_statement_url, secure=True).status_code, 200)

        other_branch_record_url = reverse(
            "admissions:student_financial_record", args=[self.other_branch_student.pk]
        )
        other_branch_statement_url = reverse(
            "accounting:student_statement", args=[self.other_branch_student.pk]
        )
        self.assertEqual(self.client.get(other_branch_record_url, secure=True).status_code, 404)
        self.assertEqual(self.client.get(other_branch_statement_url, secure=True).status_code, 404)


class Student360PrintPermissionTests(StudentSupportTestDataMixin, TestCase):
    @patch("students.views.build_student_profile_context")
    def test_print_context_hides_financial_data_from_branch_staff(self, mocked_builder):
        mocked_builder.return_value = {
            "student": self.student,
            "finance": {"total": 7543.21, "paid": 1200.00, "remaining": 6343.21},
            "allocations": ["RCPT-PRIVATE"],
            "attendance_rate": 96,
            "activity_timeline": [
                {"kind": "payment", "description": "PAYMENT-AMOUNT-PRIVATE"},
                {"kind": "attendance", "description": "ATTENDANCE-RETAINED"},
            ],
        }
        self.client.force_login(self.branch_user)

        response = self.client.get(
            reverse("students:student_360_print", args=[self.student.pk]),
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_manage_financial_support"])
        self.assertEqual(
            response.context["activity_timeline"],
            [{"kind": "attendance", "description": "ATTENDANCE-RETAINED"}],
        )
        self.assertNotContains(response, "رسوم السنة الحالية")
        self.assertNotContains(response, "آخر الدفعات")
        self.assertNotContains(response, "RCPT-PRIVATE")

    def test_print_view_keeps_students_inside_authorized_branch(self):
        self.client.force_login(self.branch_user)

        response = self.client.get(
            reverse("students:student_360_print", args=[self.other_branch_student.pk]),
            secure=True,
        )

        self.assertEqual(response.status_code, 404)
