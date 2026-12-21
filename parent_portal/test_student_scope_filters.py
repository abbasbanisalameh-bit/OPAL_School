from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounting.models import FeeCategory, Receipt, StudentInvoice, StudentPayment
from academics.models import Enrollment, Grade, Section, Subject
from attendance_v2.models import Attendance
from core.models import AcademicYear, Branch, School
from enterprise_ops.models import Notification
from exams.models import Exam, StudentMark
from students.models import Student

from .models import Family, FamilyStudent
from .notification_services import notify_guardian_for_student


class ParentAuthorizedChildFilterTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة الأسرة")
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026-2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            midyear_break_start=date(2027, 1, 15),
            midyear_break_end=date(2027, 1, 25),
            is_current=True,
        )
        self.parent = User.objects.create_user(username="parent-scope", password="test-password-123")
        self.family = Family.objects.create(
            user=self.parent,
            school=self.school,
            guardian_name="ولي الأمر",
        )
        self.first_child = Student.objects.create(
            student_number="PS-1",
            full_name="الابن الأول",
            grade="الصف الأول",
        )
        self.second_child = Student.objects.create(
            student_number="PS-2",
            full_name="الابن الثاني",
            grade="الصف الثاني",
        )
        self.other_student = Student.objects.create(
            student_number="PS-3",
            full_name="طالب غير مرتبط",
            grade="الصف الثالث",
        )
        FamilyStudent.objects.create(family=self.family, student=self.first_child)
        FamilyStudent.objects.create(family=self.family, student=self.second_child)
        Attendance.objects.create(
            student=self.first_child,
            academic_year=self.year,
            date=date(2026, 10, 3),
            status="absent",
        )
        Attendance.objects.create(
            student=self.first_child,
            academic_year=self.year,
            date=date(2026, 10, 4),
            status="departed",
        )
        Attendance.objects.create(
            student=self.second_child,
            academic_year=self.year,
            date=date(2026, 10, 3),
            status="absent",
        )
        Attendance.objects.create(
            student=self.other_student,
            academic_year=self.year,
            date=date(2026, 10, 3),
            status="absent",
        )
        self.client.force_login(self.parent)

    def test_attendance_filters_by_authorized_child_and_date(self):
        response = self.client.get(
            reverse("parent_portal:attendance"),
            {"student": self.first_child.pk, "date": "2026-10-03"},
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_student"], self.first_child)
        self.assertEqual(response.context["selected_date"], date(2026, 10, 3))
        self.assertEqual(len(response.context["children"]), 1)
        child = response.context["children"][0]
        self.assertEqual(child["student"], self.first_child)
        self.assertEqual([row.date for row in child["records"]], [date(2026, 10, 3)])
        self.assertContains(response, "الابن الأول")
        self.assertNotContains(response, "طالب غير مرتبط")

    def test_marks_filter_stays_on_authorized_child_across_semesters(self):
        response = self.client.get(
            reverse("parent_portal:marks"),
            {"student": self.second_child.pk, "semester": "second"},
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_student"], self.second_child)
        self.assertEqual([item["student"] for item in response.context["children"]], [self.second_child])
        self.assertContains(response, f"?semester=first&amp;student={self.second_child.pk}")
        self.assertContains(response, f"?semester=second&amp;student={self.second_child.pk}")
        self.assertNotContains(response, "طالب غير مرتبط")

    def test_parent_cannot_select_an_unlinked_or_malformed_student_id(self):
        for student_id in (self.other_student.pk, "not-an-id"):
            with self.subTest(student_id=student_id):
                response = self.client.get(
                    reverse("parent_portal:attendance"),
                    {"student": student_id},
                    secure=True,
                )
                self.assertEqual(response.status_code, 403)

    def test_children_cards_restrict_finance_to_the_family_school(self):
        foreign_school = School.objects.create(name="مدرسة الفواتير الخارجية")
        foreign_year = AcademicYear.objects.create(
            school=foreign_school,
            name="2026-2027 خارجية",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            is_current=True,
        )
        local_category = FeeCategory.objects.create(name="رسوم الأسرة", amount=Decimal("120.00"))
        foreign_category = FeeCategory.objects.create(name="رسوم مدرسة أخرى", amount=Decimal("9000.00"))
        StudentInvoice.objects.create(
            student=self.first_child,
            academic_year=self.year,
            fee_category=local_category,
            amount=Decimal("120.00"),
            due_date=date(2027, 1, 1),
        )
        StudentInvoice.objects.create(
            student=self.first_child,
            academic_year=foreign_year,
            fee_category=foreign_category,
            amount=Decimal("9000.00"),
            due_date=date(2027, 1, 1),
        )

        response = self.client.get(reverse("parent_portal:children"), secure=True)

        self.assertEqual(response.status_code, 200)
        cards_by_student = {card["student"].pk: card for card in response.context["cards"]}
        self.assertEqual(cards_by_student[self.first_child.pk]["total"], Decimal("120.00"))
        self.assertEqual(cards_by_student[self.second_child.pk]["total"], Decimal("0.00"))
        self.assertNotContains(response, "9000.00")

    def test_parent_academic_cards_reports_and_timetable_stay_in_family_school(self):
        foreign_school = School.objects.create(name="مدرسة أكاديمية خارجية")
        foreign_year = AcademicYear.objects.create(
            school=foreign_school,
            name="2026-2027 خارجية",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            is_current=True,
        )
        local_branch = Branch.objects.create(school=self.school, name="فرع الأسرة")
        foreign_branch = Branch.objects.create(school=foreign_school, name="فرع خارجي")
        local_grade = Grade.objects.create(school=self.school, name="الصف الأكاديمي", order=1)
        foreign_grade = Grade.objects.create(school=foreign_school, name="الصف الأكاديمي", order=1)
        local_section = Section.objects.create(
            academic_year=self.year,
            branch=local_branch,
            grade=local_grade,
            name="أ",
        )
        foreign_section = Section.objects.create(
            academic_year=foreign_year,
            branch=foreign_branch,
            grade=foreign_grade,
            name="أ",
        )
        Enrollment.objects.create(
            student=self.first_child,
            academic_year=self.year,
            grade=local_grade,
            section=local_section,
            status="active",
        )
        Enrollment.objects.create(
            student=self.first_child,
            academic_year=foreign_year,
            grade=foreign_grade,
            section=foreign_section,
            status="active",
        )
        local_subject = Subject.objects.create(
            academic_year=self.year,
            grade=local_grade,
            name="مادة مدرسة الأسرة",
        )
        foreign_subject = Subject.objects.create(
            academic_year=foreign_year,
            grade=foreign_grade,
            name="مادة مدرسة أخرى",
        )
        self.year.ensure_semesters()
        foreign_year.ensure_semesters()
        local_exam = Exam.objects.create(
            exam_type="first",
            academic_year=self.year,
            semester=self.year.semesters.get(code="first"),
            grade=local_grade,
            section=local_section,
            subject=local_subject,
            status="closed",
            is_locked=True,
        )
        foreign_exam = Exam.objects.create(
            exam_type="first",
            academic_year=foreign_year,
            semester=foreign_year.semesters.get(code="first"),
            grade=foreign_grade,
            section=foreign_section,
            subject=foreign_subject,
            status="closed",
            is_locked=True,
        )
        StudentMark.objects.create(exam=local_exam, student=self.first_child, mark=18)
        StudentMark.objects.create(exam=foreign_exam, student=self.first_child, mark=4)
        Attendance.objects.create(
            student=self.first_child,
            academic_year=foreign_year,
            date=date(2026, 10, 5),
            status="absent",
        )

        child_cards = self.client.get(reverse("parent_portal:children"), secure=True)
        card = next(item for item in child_cards.context["cards"] if item["student"] == self.first_child)
        self.assertEqual([item.exam_id for item in card["marks"]], [local_exam.pk])
        self.assertEqual(
            {item.date for item in card["attendance"]},
            {date(2026, 10, 3), date(2026, 10, 4)},
        )
        self.assertEqual(
            card["learning_access"]["enrollment"].academic_year.school_id,
            self.school.pk,
        )
        self.assertEqual(card["rank"]["enrollment"].academic_year_id, self.year.pk)

        parent360 = self.client.get(reverse("parent_portal:parent_360"), secure=True)
        child360 = next(
            item for item in parent360.context["children360"]
            if item["student"] == self.first_child
        )
        self.assertEqual([item.exam_id for item in child360["marks"]], [local_exam.pk])
        self.assertEqual(child360["attendance"]["days"], 2)
        self.assertEqual(child360["attendance"]["present"], 0)
        self.assertEqual(child360["attendance"]["absent"], 1)
        self.assertEqual(child360["attendance"]["departed"], 1)

        timetable = self.client.get(
            reverse("parent_portal:timetable"),
            {"student": self.first_child.pk},
            secure=True,
        )
        self.assertEqual(timetable.status_code, 200)
        self.assertEqual(
            {row["enrollment"].academic_year_id for row in timetable.context["rows"]},
            {self.year.pk},
        )

    def test_legacy_family_without_school_does_not_fall_back_to_unscoped_history(self):
        self.family.school = None
        self.family.save(update_fields=["school"])
        category = FeeCategory.objects.create(name="رسوم ملف بلا مدرسة", amount=Decimal("9000.00"))
        invoice = StudentInvoice.objects.create(
            student=self.first_child,
            academic_year=self.year,
            fee_category=category,
            amount=Decimal("9000.00"),
            due_date=date(2027, 1, 1),
        )
        payment = StudentPayment.objects.create(
            invoice=invoice,
            amount=Decimal("50.00"),
            payment_method="cash",
        )
        Receipt.objects.create(payment=payment, receipt_number="LEGACY-NO-SCHOOL-001")

        foreign_school = School.objects.create(name="مدرسة قيد غير محدد")
        foreign_year = AcademicYear.objects.create(
            school=foreign_school,
            name="2026-2027 غير محددة",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            is_current=True,
        )
        foreign_branch = Branch.objects.create(school=foreign_school, name="فرع غير محدد")
        foreign_grade = Grade.objects.create(school=foreign_school, name="صف غير محدد", order=1)
        foreign_section = Section.objects.create(
            academic_year=foreign_year,
            branch=foreign_branch,
            grade=foreign_grade,
            name="أ",
        )
        Enrollment.objects.create(
            student=self.first_child,
            academic_year=foreign_year,
            grade=foreign_grade,
            section=foreign_section,
            status="active",
        )
        foreign_subject = Subject.objects.create(
            academic_year=foreign_year,
            grade=foreign_grade,
            name="مادة غير محددة",
        )
        foreign_year.ensure_semesters()
        foreign_exam = Exam.objects.create(
            exam_type="first",
            academic_year=foreign_year,
            semester=foreign_year.semesters.get(code="first"),
            grade=foreign_grade,
            section=foreign_section,
            subject=foreign_subject,
            status="closed",
            is_locked=True,
        )
        foreign_mark = StudentMark.objects.create(
            exam=foreign_exam,
            student=self.first_child,
            mark=Decimal("1.00"),
        )
        Attendance.objects.create(
            student=self.first_child,
            academic_year=foreign_year,
            date=date(2026, 10, 6),
            status="absent",
        )

        dashboard = self.client.get(reverse("parent_portal:dashboard"), secure=True)
        card = dashboard.context["cards"][0]
        self.assertEqual(card["total"], Decimal("0.00"))
        self.assertEqual(card["paid"], Decimal("0.00"))
        self.assertEqual(list(card["attendance"]), [])
        self.assertEqual(list(card["marks"]), [])
        self.assertFalse(card["learning_access"]["enabled"])
        self.assertFalse(card["rank"]["available"])
        self.assertEqual(dashboard.context["receipt_history"], [])
        self.assertNotContains(dashboard, "9000.00")
        self.assertNotContains(dashboard, "LEGACY-NO-SCHOOL-001")

        fees = self.client.get(reverse("parent_portal:fees"), secure=True)
        self.assertEqual(list(fees.context["statement_years"]), [])
        self.assertEqual(fees.context["receipt_history"], [])
        self.assertIsNone(fees.context["annual_statement"])
        self.assertNotContains(fees, "9000.00")

        attendance = self.client.get(reverse("parent_portal:attendance"), secure=True)
        self.assertIsNone(attendance.context["current_year"])
        self.assertEqual(attendance.context["children"][0]["records"], [])
        marks = self.client.get(reverse("parent_portal:marks"), secure=True)
        self.assertIsNone(marks.context["current_year"])
        self.assertEqual(marks.context["children"], [])

        parent360 = self.client.get(reverse("parent_portal:parent_360"), secure=True)
        child360 = parent360.context["children360"][0]
        self.assertEqual(child360["fees"], Decimal("0.00"))
        self.assertEqual(child360["marks"], [])
        self.assertEqual(child360["attendance"]["days"], 0)
        self.assertEqual(parent360.context["receipt_history"], [])
        self.assertEqual(parent360.context["totals360"]["payments"], 0)


class GuardianNotificationSchoolScopeTests(TestCase):
    def test_notification_reaches_only_the_guardian_owned_by_event_school(self):
        event_school = School.objects.create(name="مدرسة حدث الإشعار")
        foreign_school = School.objects.create(name="مدرسة ولي الأمر الخارجية")
        parent = User.objects.create_user(username="notification-parent", password="test-password-123")
        foreign_parent = User.objects.create_user(username="foreign-notification-parent", password="test-password-123")
        student = Student.objects.create(
            student_number="NOTIFY-SCOPE-1",
            full_name="طالب الإشعار",
        )
        family = Family.objects.create(
            school=foreign_school,
            user=foreign_parent,
            guardian_name="ولي من مدرسة أخرى",
        )
        FamilyStudent.objects.create(family=family, student=student)

        self.assertEqual(
            notify_guardian_for_student(
                student,
                "حدث محلي",
                "رسالة محلية",
                school=event_school,
                event_key="notification-school-scope:foreign",
            ),
            [],
        )
        self.assertFalse(Notification.objects.filter(recipient=foreign_parent).exists())

        family.school = event_school
        family.user = parent
        family.save(update_fields=["school", "user"])
        notifications = notify_guardian_for_student(
            student,
            "حدث محلي",
            "رسالة محلية",
            school=event_school,
            event_key="notification-school-scope:local",
        )

        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0].recipient_id, parent.pk)
        self.assertFalse(Notification.objects.filter(recipient=foreign_parent).exists())
