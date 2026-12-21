from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, UserProfile
from academics.models import Enrollment, Grade, Section
from core.models import AcademicYear, Branch, School
from .lifecycle import build_student_profile_context
from .models import Student
from .student360 import build_student_360_context


class StudentLifecycleContractTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة دورة الحياة", is_active=True)
        self.branch = Branch.objects.create(school=self.school, name="الرئيسي", is_main=True)
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            midyear_break_start=date(2027, 1, 15),
            midyear_break_end=date(2027, 1, 25),
            is_current=True,
        )
        self.grade = Grade.objects.create(school=self.school, name="الأول", order=1)
        self.section = Section.objects.create(
            academic_year=self.year,
            branch=self.branch,
            grade=self.grade,
            name="أ",
        )
        self.staff = User.objects.create_user("lifecycle_manager", password="pass", is_staff=True)
        role, _ = Role.objects.get_or_create(
            code="school_owner",
            defaults={"name": "مالك المدرسة", "is_active": True},
        )
        UserProfile.objects.create(user=self.staff, school=self.school, role=role)
        self.student = Student.objects.create(
            student_number="LIFE-001",
            full_name="طالب دورة الحياة",
            grade=self.grade.name,
            section=self.section.name,
        )
        Enrollment.objects.create(
            student=self.student,
            academic_year=self.year,
            grade=self.grade,
            section=self.section,
            status="active",
        )
        self.client.force_login(self.staff)

    def test_public_entry_point_delegates_to_existing_student360_builder(self):
        self.assertIs(build_student_profile_context.__globals__["build_student_360_context"], build_student_360_context)

    @patch("students.views.build_student_profile_context")
    def test_profile_and_print_views_use_same_lifecycle_entry_point(self, mocked_builder):
        mocked_builder.return_value = {"student": self.student}
        self.client.get(reverse("students:student_360", args=[self.student.pk]))
        self.client.get(reverse("students:student_360_print", args=[self.student.pk]))
        self.assertEqual(mocked_builder.call_count, 2)
