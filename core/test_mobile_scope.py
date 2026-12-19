from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import UserProfile
from academics.models import Enrollment, Grade
from accounting.models import FeeCategory, StudentInvoice
from core.mobile_api import _issue_token
from core.models import AcademicYear, School
from documents.models import IssuedDocument
from students.models import Student


class MobileSchoolIsolationTests(TestCase):
    def setUp(self):
        self.schools = [School.objects.create(name=name) for name in ("مدرسة أ", "مدرسة ب")]
        self.users = []
        self.students = []
        category = FeeCategory.objects.create(name="رسوم", amount=10)
        for index, school in enumerate(self.schools):
            user = User.objects.create_user(username=f"mobile-{index}", is_staff=True)
            UserProfile.objects.create(user=user, school=school)
            self.users.append(user)
            grade = Grade.objects.create(school=school, name=f"صف {index}")
            year = AcademicYear.objects.create(
                school=school, name=f"2026-{index}", start_date=date(2026, 1, 1),
                end_date=date(2026, 12, 31), midyear_break_start=date(2026, 6, 1),
                midyear_break_end=date(2026, 6, 10), is_current=True,
            )
            student = Student.objects.create(student_number=f"M-{index}", full_name=f"طالب {index}", grade=grade.name)
            Enrollment.objects.create(student=student, academic_year=year, grade=grade)
            self.students.append(student)
            StudentInvoice.objects.create(student=student, academic_year=year, fee_category=category, amount=10, due_date=date(2026, 7, 1))
            IssuedDocument.objects.create(student=student, document_number=f"DOC-{index}", title=f"وثيقة {index}", content="test")

    def fetch(self, user, name):
        _, token = _issue_token(user)
        response = self.client.get(reverse(f"system_mobile_api:{name}"), HTTP_AUTHORIZATION=f"Bearer {token}")
        return response

    def test_school_staff_see_only_their_school_on_each_endpoint(self):
        for name in ("students", "finance", "documents"):
            with self.subTest(name=name):
                response = self.fetch(self.users[0], name)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.json()["data"]["items"]), 1)
                self.assertNotIn("طالب 1", response.content.decode())

    def test_missing_school_fails_closed(self):
        unscoped = User.objects.create_user(username="unscoped-mobile", is_staff=True)
        for name in ("students", "finance", "documents"):
            with self.subTest(name=name):
                response = self.fetch(unscoped, name)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["error"]["code"], "school_scope_required")

    def test_documents_remain_school_scoped_when_no_current_year(self):
        AcademicYear.objects.update(is_current=False)
        response = self.fetch(self.users[0], "documents")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["data"]["items"]), 1)
