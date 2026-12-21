from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from academics.models import Grade, Subject
from core.models import AcademicYear, School
from enterprise_ops.models import Notification
from parent_portal.models import Family, FamilyStudent
from students.models import Student

from .models import Exam, StudentMark
from .views import _notify_parents_exam_published


class ExamPublishedNotificationScopeTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة نتائج الاختبار")
        self.foreign_school = School.objects.create(name="مدرسة أجنبية")
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
        )
        self.grade = Grade.objects.create(school=self.school, name="الصف الأول", order=1)
        self.subject = Subject.objects.create(
            academic_year=self.year,
            name="رياضيات",
            grade=self.grade,
        )
        self.exam = Exam.objects.create(
            exam_type="first",
            academic_year=self.year,
            semester=self.year.semesters.get(code="first"),
            grade=self.grade,
            subject=self.subject,
            status="closed",
            is_locked=True,
        )

    def _add_mark(self, number, name):
        student = Student.objects.create(
            student_number=number,
            full_name=name,
            grade=self.grade.name,
        )
        StudentMark.objects.create(exam=self.exam, student=student, mark=Decimal("15.00"))
        return student

    def test_exam_results_notify_only_active_guardians_owned_by_the_exam_school(self):
        User = get_user_model()
        local_student = self._add_mark("EX-NOTIFY-LOCAL", "طالب محلي")
        local_user = User.objects.create_user("local-exam-guardian")
        local_family = Family.objects.create(
            school=self.school,
            user=local_user,
            guardian_name="ولي أمر محلي",
        )
        FamilyStudent.objects.create(family=local_family, student=local_student)

        foreign_student = self._add_mark("EX-NOTIFY-FOREIGN", "طالب ولي أمر أجنبي")
        foreign_user = User.objects.create_user("foreign-exam-guardian")
        foreign_family = Family.objects.create(
            school=self.foreign_school,
            user=foreign_user,
            guardian_name="ولي أمر أجنبي",
        )
        FamilyStudent.objects.create(family=foreign_family, student=foreign_student)

        merged_student = self._add_mark("EX-NOTIFY-MERGED", "طالب ملف مدمج")
        merged_user = User.objects.create_user("merged-exam-guardian")
        canonical_family = Family.objects.create(
            school=self.school,
            guardian_name="الملف الأساسي",
        )
        merged_family = Family.objects.create(
            school=self.school,
            user=merged_user,
            guardian_name="ملف مدمج",
            merged_into=canonical_family,
            is_active=True,
        )
        FamilyStudent.objects.create(family=merged_family, student=merged_student)

        inactive_student = self._add_mark("EX-NOTIFY-INACTIVE", "طالب ملف غير نشط")
        inactive_user = User.objects.create_user("inactive-exam-guardian")
        inactive_family = Family.objects.create(
            school=self.school,
            user=inactive_user,
            guardian_name="ولي أمر غير نشط",
            is_active=False,
        )
        FamilyStudent.objects.create(family=inactive_family, student=inactive_student)

        sent = _notify_parents_exam_published(self.exam)

        self.assertEqual(sent, 1)
        notifications = Notification.objects.filter(event_key__startswith=f"exam:{self.exam.pk}:")
        self.assertEqual(list(notifications.values_list("recipient_id", flat=True)), [local_user.pk])
