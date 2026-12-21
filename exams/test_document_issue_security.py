from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from documents.models import DocumentTemplate, IssuedDocument, StudentIssuedDocument
from student_support.tests import StudentSupportTestDataMixin


class ExamReportCardIssueSecurityTests(StudentSupportTestDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.template = DocumentTemplate.objects.create(
            code="test-report-card",
            audience="student",
            document_type="report_card",
            name="كشف علامات للاختبار",
            title="كشف علامات",
            body="كشف رسمي",
            is_active=True,
        )
        self.client.force_login(self.accountant)
        self.url = lambda student: reverse(
            "exams:issue_student_report_card", args=[student.pk]
        )

    def test_report_card_issue_rejects_get_and_cross_branch_student(self):
        get_response = self.client.get(self.url(self.student), secure=True)
        self.assertEqual(get_response.status_code, 405)

        cross_branch_response = self.client.post(
            self.url(self.other_branch_student), secure=True
        )
        self.assertEqual(cross_branch_response.status_code, 404)
        self.assertEqual(IssuedDocument.objects.count(), 0)

    @patch(
        "exams.views.build_student_report_card_context",
        return_value={"report": {"complete": True, "annual_average": Decimal("89.50")}},
    )
    def test_report_card_issuance_uses_scoped_canonical_document_creation(self, _report):
        response = self.client.post(self.url(self.student), secure=True)

        issued = IssuedDocument.objects.get()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(issued.school_id, self.school.pk)
        self.assertEqual(issued.branch_id, self.branch.pk)
        self.assertEqual(issued.student_id, self.student.pk)
        self.assertTrue(issued.document_number.startswith("DOC-"))
        self.assertEqual(issued.payload["annual_average"], "89.50")
        self.assertTrue(
            StudentIssuedDocument.objects.filter(
                student=self.student, issued_document=issued
            ).exists()
        )
