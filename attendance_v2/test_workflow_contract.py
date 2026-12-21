from datetime import date
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase

from academics.models import Grade, Section
from core.models import AcademicYear, Branch, School
from enterprise_ops.models import Notification
from parent_portal.models import Family, FamilyStudent
from students.models import Student

from .models import Attendance, AttendanceRegister
from .services import notify_parent_for_attendance
from .workflow import (
    build_attendance_dashboard_context,
    build_attendance_report_context,
    parse_attendance_date,
    update_attendance_lock,
    update_register_state,
)


class AttendanceWorkflowContractTest(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة اختبار سير الحضور")
        self.branch = Branch.objects.create(school=self.school, name="الفرع الأول")
        self.other_branch = Branch.objects.create(school=self.school, name="الفرع الثاني")
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026/2027",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
        )
        self.grade = Grade.objects.create(school=self.school, name="الأول")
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
        self.scope = SimpleNamespace(school=self.school, branch=self.branch)
        self.student = Student.objects.create(
            student_number="ATT-WF-1",
            full_name="طالب اختبار الحضور",
            grade="الأول",
        )
        self.record = Attendance.objects.create(
            student=self.student,
            academic_year=self.year,
            grade=self.grade,
            section=self.section,
            date=date(2026, 7, 21),
            status="absent",
        )
        self.other_student = Student.objects.create(
            student_number="ATT-WF-2",
            full_name="طالب الفرع الثاني",
            grade="الأول",
        )
        self.other_record = Attendance.objects.create(
            student=self.other_student,
            academic_year=self.year,
            grade=self.grade,
            section=self.other_section,
            date=date(2026, 7, 21),
            status="absent",
        )

    def test_dashboard_keeps_unregistered_exception_out_of_authoritative_counts(self):
        context = build_attendance_dashboard_context(
            scope=self.scope,
            target_date=date(2026, 7, 21),
        )
        self.assertEqual(context["total_today"], 0)
        self.assertEqual(context["absent_today"], 0)
        self.assertEqual(context["present_today"], 0)
        self.assertEqual(context["unregistered_exceptions"], 1)

    def test_report_context_preserves_filters_and_results(self):
        params = RequestFactory().get(
            "/attendance/report/",
            {"status": "absent", "q": "اختبار"},
        ).GET
        context = build_attendance_report_context(params=params, scope=self.scope)
        self.assertEqual(list(context["records"]), [self.record])
        self.assertEqual(context["filters"]["status"], "absent")
        self.assertEqual(list(context["sections"]), [self.section])

    def test_branch_scope_excludes_other_branch_exceptions_and_mutations(self):
        request = RequestFactory().post("/attendance/lock/")
        request.user = None
        lock_result = update_attendance_lock(
            request=request,
            selected_date=date(2026, 7, 21),
            scope=self.scope,
            section_id=self.other_section.pk,
            action="lock",
        )
        self.assertEqual(lock_result["count"], 0)
        self.other_record.refresh_from_db()
        self.assertFalse(self.other_record.is_locked)

        other_register = AttendanceRegister.objects.create(
            academic_year=self.year,
            grade=self.grade,
            section=self.other_section,
            date=date(2026, 7, 21),
        )
        with self.assertRaises(PermissionDenied):
            update_register_state(
                request=request,
                register=other_register,
                scope=self.scope,
                action="close",
            )

    def test_attendance_notifications_only_reach_guardians_owned_by_event_school(self):
        User = get_user_model()
        foreign_user = User.objects.create_user("foreign-attendance-guardian")
        foreign_school = School.objects.create(name="مدرسة ولي الأمر الأجنبية")
        foreign_family = Family.objects.create(
            school=foreign_school,
            user=foreign_user,
            guardian_name="ولي أمر خارج المدرسة",
        )
        FamilyStudent.objects.create(family=foreign_family, student=self.student)

        notify_parent_for_attendance(self.record)

        self.assertFalse(Notification.objects.filter(recipient=foreign_user).exists())

        local_user = User.objects.create_user("local-attendance-guardian")
        local_family = Family.objects.create(
            school=self.school,
            user=local_user,
            guardian_name="ولي أمر المدرسة",
        )
        FamilyStudent.objects.create(family=local_family, student=self.other_student)

        notify_parent_for_attendance(self.other_record)

        self.assertEqual(
            Notification.objects.filter(recipient=local_user).values_list("event_key", flat=True).get(),
            f"attendance:{self.other_record.pk}:absent:user:{local_user.pk}",
        )
        self.assertFalse(Notification.objects.filter(recipient=foreign_user).exists())

    def test_attendance_notifications_skip_guardian_families_merged_into_another_record(self):
        User = get_user_model()
        merged_user = User.objects.create_user("merged-attendance-guardian")
        canonical_family = Family.objects.create(
            school=self.school,
            guardian_name="الملف الأساسي",
        )
        merged_family = Family.objects.create(
            school=self.school,
            user=merged_user,
            guardian_name="ملف مدمج قديم",
            merged_into=canonical_family,
            is_active=True,
        )
        FamilyStudent.objects.create(family=merged_family, student=self.student)

        notify_parent_for_attendance(self.record)

        self.assertFalse(Notification.objects.filter(recipient=merged_user).exists())

    def test_date_parser_keeps_safe_fallback(self):
        fallback = date(2026, 1, 1)
        self.assertEqual(parse_attendance_date("invalid", fallback=fallback), fallback)
