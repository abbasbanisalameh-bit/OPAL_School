from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from academics.models import Enrollment, Section, Subject
from core.models import AcademicYear
from exams.analytics import student_rankings
from exams.models import AnnualStudentResult, Exam, StudentMark
from student_support.tests import StudentSupportTestDataMixin


class ExamScopeSecurityTests(StudentSupportTestDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.subject = Subject.objects.create(
            academic_year=self.year,
            name="رياضيات النطاق",
            grade=self.grade,
        )
        self.external_subject = Subject.objects.create(
            academic_year=self.other_year,
            name="رياضيات خارجية",
            grade=self.other_grade,
        )
        self.client.force_login(self.accountant)

    @staticmethod
    def make_exam(*, year, grade, subject, section, exam_type="first"):
        return Exam.objects.create(
            exam_type=exam_type,
            academic_year=year,
            semester=year.semesters.get(code="first"),
            grade=grade,
            section=section,
            subject=subject,
            status="closed",
            is_locked=True,
        )

    def test_section_ranking_ignores_marks_from_sibling_sections(self):
        peer = self.make_student("ST-RANK-PEER", "طالب شعبة الترتيب")
        self.add_enrollment(peer, self.section, self.year, self.grade)
        own_exam = self.make_exam(
            year=self.year,
            grade=self.grade,
            subject=self.subject,
            section=self.section,
        )
        other_section_exam = self.make_exam(
            year=self.year,
            grade=self.grade,
            subject=self.subject,
            section=self.other_section,
        )
        StudentMark.objects.create(exam=own_exam, student=self.student, mark=Decimal("10.00"))
        StudentMark.objects.create(exam=own_exam, student=peer, mark=Decimal("15.00"))
        StudentMark.objects.create(
            exam=other_section_exam,
            student=self.student,
            mark=Decimal("20.00"),
        )

        rankings = student_rankings(
            academic_year=self.year,
            section=self.section,
            guardian=True,
        )
        by_student = {row["student"].pk: row for row in rankings}

        self.assertEqual(by_student[self.student.pk]["rank"], 2)
        self.assertEqual(by_student[self.student.pk]["exam_count"], 1)
        self.assertEqual(by_student[peer.pk]["rank"], 1)

    def test_gradebook_and_scope_options_only_expose_the_users_school_and_branch(self):
        response = self.client.get(
            reverse("exams:exam_list"),
            {"academic_year": self.other_year.pk},
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["filters"]["year"])
        self.assertEqual(
            set(response.context["academic_years"].values_list("pk", flat=True)),
            {self.year.pk},
        )

        response = self.client.get(
            reverse("exams:exam_list"),
            {
                "academic_year": self.year.pk,
                "grade": self.grade.pk,
                "section": self.other_section.pk,
                "subject": self.subject.pk,
            },
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.context["sections"].values_list("pk", flat=True)),
            {self.section.pk},
        )
        self.assertEqual(response.context["rows"], [])

        options = self.client.get(
            reverse("exams:exam_scope_options"),
            {
                "academic_year": self.year.pk,
                "grade": self.grade.pk,
                "section": self.other_section.pk,
                "subject": self.subject.pk,
            },
            secure=True,
        )
        self.assertEqual(options.status_code, 200)
        self.assertEqual([row["id"] for row in options.json()["sections"]], [self.section.pk])
        self.assertIsNone(options.json()["teacher"])

    def test_exam_detail_export_and_mutations_hide_other_branch_exams(self):
        other_branch_exam = self.make_exam(
            year=self.year,
            grade=self.grade,
            subject=self.subject,
            section=self.other_section,
        )
        self.assertEqual(
            self.client.get(
                reverse("exams:exam_detail", args=[other_branch_exam.pk]), secure=True
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("exams:exam_export_csv", args=[other_branch_exam.pk]), secure=True
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("exams:exam_action", args=[other_branch_exam.pk]),
                {"action": "reopen"},
                secure=True,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("exams:exam_update", args=[other_branch_exam.pk]), secure=True
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("exams:exam_delete", args=[other_branch_exam.pk]), secure=True
            ).status_code,
            404,
        )

    def test_branch_exam_form_rejects_a_section_from_another_branch(self):
        response = self.client.get(reverse("exams:exam_create"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            self.other_section.pk,
            set(response.context["form"].fields["section"].queryset.values_list("pk", flat=True)),
        )
        response = self.client.post(
            reverse("exams:exam_create"),
            {
                "academic_year": self.year.pk,
                "semester": self.year.semesters.get(code="first").pk,
                "grade": self.grade.pk,
                "section": self.other_section.pk,
                "subject": self.subject.pk,
                "exam_type": "first",
                "pass_percentage": "60",
            },
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Exam.objects.exists())

    def test_branch_exam_cycle_is_not_opened_for_the_whole_school(self):
        response = self.client.get(reverse("exams:exam_cycle_center"), secure=True)
        self.assertEqual(response.status_code, 403)

    def test_student_records_and_report_years_are_scoped_to_school_and_branch(self):
        own_exam = self.make_exam(
            year=self.year,
            grade=self.grade,
            subject=self.subject,
            section=self.section,
        )
        other_branch_exam = self.make_exam(
            year=self.year,
            grade=self.grade,
            subject=self.subject,
            section=self.other_section,
        )
        external_exam = self.make_exam(
            year=self.other_year,
            grade=self.other_grade,
            subject=self.external_subject,
            section=self.external_section,
        )
        for exam, mark in ((own_exam, 18), (other_branch_exam, 17), (external_exam, 16)):
            StudentMark.objects.create(
                exam=exam,
                student=self.student,
                mark=Decimal(mark),
            )

        record = self.client.get(
            reverse("exams:student_record", args=[self.student.pk]), secure=True
        )
        self.assertEqual(record.status_code, 200)
        self.assertEqual(
            {row.exam_id for row in record.context["record"]["marks"]},
            {own_exam.pk},
        )
        self.assertEqual(
            self.client.get(
                reverse("exams:student_record", args=[self.other_branch_student.pk]),
                secure=True,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("exams:student_report_card", args=[self.other_branch_student.pk]),
                secure=True,
            ).status_code,
            404,
        )

        old_year = AcademicYear.objects.create(
            school=self.school,
            name="2025/2026",
            start_date=date(2025, 9, 1),
            end_date=date(2026, 6, 30),
        )
        old_branch_section = Section.objects.create(
            academic_year=old_year,
            branch=self.other_branch,
            grade=self.grade,
            name="تاريخية",
        )
        Enrollment.objects.create(
            student=self.student,
            academic_year=old_year,
            grade=self.grade,
            section=old_branch_section,
            status="transferred",
        )

        AnnualStudentResult.objects.create(
            academic_year=self.year,
            student=self.student,
            general_average=Decimal("99.00"),
            subject_count=1,
        )
        default_report = self.client.get(
            reverse("exams:student_report_card", args=[self.student.pk]), secure=True
        )
        self.assertEqual(default_report.status_code, 200)
        self.assertEqual(default_report.context["report"]["academic_year"].pk, self.year.pk)
        self.assertFalse(default_report.context["report"]["is_snapshot"])
        self.assertNotEqual(default_report.context["report"]["annual_average"], Decimal("99.00"))
        other_branch_year = self.client.get(
            reverse("exams:student_report_card", args=[self.student.pk]),
            {"year": old_year.pk},
            secure=True,
        )
        self.assertEqual(other_branch_year.status_code, 200)
        self.assertIsNone(other_branch_year.context["report"])
        other_school_year = self.client.get(
            reverse("exams:student_report_card", args=[self.student.pk]),
            {"year": self.other_year.pk},
            secure=True,
        )
        self.assertEqual(other_school_year.status_code, 200)
        self.assertIsNone(other_school_year.context["report"])
