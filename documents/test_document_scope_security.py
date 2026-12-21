from django.test import TestCase
from django.urls import reverse

from documents.models import IssuedDocument
from student_support.tests import StudentSupportTestDataMixin


class DocumentScopeSecurityTests(StudentSupportTestDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.own_document = IssuedDocument.objects.create(
            school=self.school,
            branch=self.branch,
            student=self.student,
            applicant_name=self.student.full_name,
            document_number="DOC-SCOPE-OWN",
            title="وثيقة الفرع المصرح",
            content="محتوى آمن",
        )
        self.other_branch_document = IssuedDocument.objects.create(
            school=self.school,
            branch=self.other_branch,
            student=self.other_branch_student,
            applicant_name=self.other_branch_student.full_name,
            document_number="DOC-SCOPE-OTHER",
            title="وثيقة فرع آخر",
            content="محتوى خاص بفرع آخر",
        )
        self.other_school_document = IssuedDocument.objects.create(
            school=self.other_school,
            branch=self.external_branch,
            student=self.external_student,
            applicant_name=self.external_student.full_name,
            document_number="DOC-SCOPE-SCHOOL-OTHER",
            title="وثيقة مدرسة أخرى",
            content="محتوى خاص بمدرسة أخرى",
        )
        self.unscoped_document = IssuedDocument.objects.create(
            student=self.unplaced_student,
            applicant_name=self.unplaced_student.full_name,
            document_number="DOC-SCOPE-UNSCOPED",
            title="وثيقة تاريخية غير محددة المدرسة",
            content="سجل محفوظ للمراجعة الإدارية فقط",
        )
        self.client.force_login(self.branch_user)

    def test_archive_and_document_detail_are_branch_scoped(self):
        response = self.client.get(reverse("documents:document_list"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.own_document.document_number)
        self.assertNotContains(response, self.other_branch_document.document_number)
        self.assertNotContains(response, self.other_school_document.document_number)

        for document in (self.other_branch_document, self.other_school_document):
            with self.subTest(document=document.document_number):
                response = self.client.get(
                    reverse("documents:document_detail", args=[document.pk]),
                    secure=True,
                )
                self.assertEqual(response.status_code, 404)

    def test_cancel_and_reissue_reject_out_of_scope_document_ids(self):
        for document in (self.other_branch_document, self.other_school_document):
            with self.subTest(document=document.document_number):
                cancel = self.client.post(
                    reverse("documents:document_cancel", args=[document.pk]),
                    {"reason": "محاولة خارج النطاق"},
                    secure=True,
                )
                reissue = self.client.post(
                    reverse("documents:document_reissue", args=[document.pk]),
                    secure=True,
                )

                self.assertEqual(cancel.status_code, 404)
                self.assertEqual(reissue.status_code, 404)
                document.refresh_from_db()
                self.assertEqual(document.status, "active")
                self.assertFalse(document.replacement_documents.exists())

    def test_unscoped_legacy_archive_is_visible_only_to_superusers_and_read_only(self):
        branch_response = self.client.get(
            reverse("documents:document_list"),
            secure=True,
        )
        self.assertEqual(branch_response.status_code, 200)
        self.assertNotContains(branch_response, self.unscoped_document.document_number)
        self.assertEqual(
            self.client.get(
                reverse("documents:unscoped_document_list"),
                secure=True,
            ).status_code,
            302,
        )

        platform_admin = self.make_user(
            "document-platform-admin",
            "super_admin",
            self.school,
            is_superuser=True,
        )
        self.client.force_login(platform_admin)
        archive = self.client.get(
            reverse("documents:unscoped_document_list"),
            secure=True,
        )
        self.assertEqual(archive.status_code, 200)
        self.assertContains(archive, self.unscoped_document.document_number)

        detail = self.client.get(
            reverse("documents:unscoped_document_detail", args=[self.unscoped_document.pk]),
            secure=True,
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "قراءة فقط")
        self.assertNotContains(detail, "إلغاء آمن")
        self.assertNotContains(detail, "إعادة إصدار")

        self.assertEqual(
            self.client.get(
                reverse("documents:unscoped_document_detail", args=[self.own_document.pk]),
                secure=True,
            ).status_code,
            404,
        )

    def test_branch_staff_cannot_edit_schoolwide_settings_or_global_templates(self):
        settings_url = reverse("documents:settings")
        templates_url = reverse("documents:template_list")
        settings_response = self.client.get(settings_url, secure=True)
        self.assertEqual(settings_response.status_code, 403)
        self.assertEqual(self.client.get(templates_url, secure=True).status_code, 302)

        archive = self.client.get(reverse("documents:document_list"), secure=True)
        self.assertNotContains(archive, settings_url)
        self.assertNotContains(archive, templates_url)

    def test_schoolwide_owner_can_manage_own_settings_but_not_global_templates(self):
        self.client.force_login(self.schoolwide_user)
        settings_response = self.client.get(reverse("documents:settings"), secure=True)
        self.assertEqual(settings_response.status_code, 200)
        self.assertEqual(
            self.client.get(reverse("documents:template_list"), secure=True).status_code,
            302,
        )
        archive = self.client.get(reverse("documents:document_list"), secure=True)
        self.assertContains(archive, reverse("documents:settings"))
        self.assertNotContains(archive, reverse("documents:template_list"))

    def test_student_document_issue_rejects_cross_branch_student(self):
        response = self.client.get(
            reverse("documents:issue_student", args=[self.other_branch_student.pk]),
            secure=True,
        )
        self.assertEqual(response.status_code, 404)
