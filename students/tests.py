from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, UserProfile
from academics.models import Enrollment, Grade, Section
from core.models import AcademicYear, Branch, School
from .forms import StudentForm
from .models import Student


def make_scoped_school_manager(username):
    school = School.objects.create(name=f"مدرسة {username}", is_active=True)
    branch = Branch.objects.create(school=school, name="الرئيسي", is_main=True)
    year = AcademicYear.objects.create(
        school=school,
        name="2026/2027",
        start_date=date(2026, 9, 1),
        end_date=date(2027, 6, 30),
        midyear_break_start=date(2027, 1, 15),
        midyear_break_end=date(2027, 1, 25),
        is_current=True,
    )
    grade = Grade.objects.create(school=school, name="الأول", order=1)
    section = Section.objects.create(
        academic_year=year,
        branch=branch,
        grade=grade,
        name="أ",
    )
    staff = User.objects.create_user(username, password="pass", is_staff=True)
    role, _ = Role.objects.get_or_create(
        code="school_owner",
        defaults={"name": "مالك المدرسة", "is_active": True},
    )
    UserProfile.objects.create(user=staff, school=school, role=role)
    return staff, year, grade, section


def enroll(student, year, grade, section):
    Enrollment.objects.create(
        student=student,
        academic_year=year,
        grade=grade,
        section=section,
        status="active",
    )


class CanonicalStudentEntryTests(TestCase):
    def setUp(self):
        self.staff, self.year, self.grade, self.section = make_scoped_school_manager("student_manager")
        self.student = Student.objects.create(
            student_number="CAN-001",
            full_name="طالب موحد",
            grade=self.grade.name,
            section=self.section.name,
        )
        enroll(self.student, self.year, self.grade, self.section)

    def test_legacy_create_route_redirects_to_canonical_registration(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("students:student_create"))
        self.assertRedirects(response, reverse("admissions:direct_registration"), fetch_redirect_response=False)

    def test_personal_edit_cannot_change_academic_or_lifecycle_fields(self):
        fields = StudentForm(instance=self.student).fields
        for protected in ("student_number", "grade", "section", "status", "is_active", "ministry_student_id"):
            self.assertNotIn(protected, fields)

    def test_archive_route_is_lifecycle_redirect_not_direct_mutation(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("students:student_archive", args=[self.student.pk]))
        self.assertRedirects(
            response,
            reverse("academics:lifecycle_action", args=[self.student.pk]),
            fetch_redirect_response=False,
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, "active")

    def test_non_staff_cannot_open_student_update(self):
        user = User.objects.create_user("ordinary_user", password="pass")
        self.client.force_login(user)
        response = self.client.get(reverse("students:student_update", args=[self.student.pk]))
        self.assertEqual(response.status_code, 302)


class Student360MergeTests(TestCase):
    def setUp(self):
        self.staff, self.year, self.grade, self.section = make_scoped_school_manager("student_360_manager")
        self.student = Student.objects.create(
            student_number="CAN-360",
            full_name="طالب 360",
            grade=self.grade.name,
            section=self.section.name,
            gender="male",
        )
        enroll(self.student, self.year, self.grade, self.section)
        self.client.force_login(self.staff)

    def test_legacy_detail_redirects_to_360(self):
        response = self.client.get(reverse("students:student_detail", args=[self.student.pk]))
        self.assertRedirects(
            response,
            reverse("students:student_360", args=[self.student.pk]),
            fetch_redirect_response=False,
        )

    def test_student_list_has_one_unified_profile_action(self):
        response = self.client.get(reverse("students:student_list"))
        self.assertContains(response, "بطاقة الطالب")
        self.assertNotContains(response, ">عرض<")

    def test_gender_is_rendered_from_canonical_choices(self):
        response = self.client.get(reverse("students:student_360", args=[self.student.pk]))
        self.assertContains(response, "ذكر")
