import importlib
from datetime import date

from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase

from academics.models import Enrollment, Section
from core.models import AcademicYear
from documents.models import IssuedDocument, StudentIssuedDocument
from parent_portal.models import Family
from teachers.models import Teacher
from student_support.tests import StudentSupportTestDataMixin

populate_school_branch_scope = importlib.import_module(
    "documents.migrations.0008_issueddocument_scope"
).populate_school_branch_scope


class IssuedDocumentScopeMigrationTests(StudentSupportTestDataMixin, TestCase):
    def test_backfill_preserves_documents_and_only_assigns_unambiguous_scopes(self):
        single_school_document = IssuedDocument.objects.create(
            student=self.other_branch_student,
            document_number="DOC-MIG-SINGLE",
            title="وثيقة محفوظة",
            content="محتوى محفوظ",
        )
        link = StudentIssuedDocument.objects.create(
            student=self.other_branch_student,
            issued_document=single_school_document,
        )
        moved_student = self.make_student("ST-MOVED", "طالب انتقل بين فرعين")
        Enrollment.objects.create(
            student=moved_student,
            academic_year=self.year,
            grade=self.grade,
            section=self.section,
            status="completed",
        )
        later_year = AcademicYear.objects.create(
            school=self.school,
            name="2027-2028",
            start_date=date(2027, 9, 1),
            end_date=date(2028, 6, 30),
        )
        later_section = Section.objects.create(
            academic_year=later_year,
            branch=self.other_branch,
            grade=self.grade,
            name="أ",
        )
        Enrollment.objects.create(
            student=moved_student,
            academic_year=later_year,
            grade=self.grade,
            section=later_section,
            status="active",
        )
        moved_document = IssuedDocument.objects.create(
            student=moved_student,
            document_number="DOC-MIG-MOVED",
            title="وثيقة طالب انتقل بين فرعين",
            content="تحدد المدرسة دون تخمين الفرع التاريخي",
        )

        cross_school_student = self.student
        Enrollment.objects.create(
            student=cross_school_student,
            academic_year=self.other_year,
            grade=self.other_grade,
            section=self.external_section,
            status="active",
        )
        ambiguous_document = IssuedDocument.objects.create(
            student=cross_school_student,
            document_number="DOC-MIG-AMBIGUOUS",
            title="وثيقة متعددة المدارس",
            content="تبقى محفوظة بلا تخمين للمالك",
        )
        teacher = Teacher.objects.create(
            employee_number="DOC-MIG-TEACHER",
            full_name="معلم نطاق الهجرة",
            school=self.school,
            branch=self.branch,
        )
        teacher_document = IssuedDocument.objects.create(
            teacher=teacher,
            document_number="DOC-MIG-TEACHER",
            title="وثيقة معلم",
            content="محتوى محفوظ",
        )
        family = Family.objects.create(
            school=self.school,
            guardian_name="ولي أمر نطاق الهجرة",
        )
        guardian_document = IssuedDocument.objects.create(
            guardian=family,
            document_number="DOC-MIG-GUARDIAN",
            title="وثيقة ولي أمر",
            content="محتوى محفوظ",
        )
        orphan_document = IssuedDocument.objects.create(
            document_number="DOC-MIG-UNRESOLVED",
            title="وثيقة بلا مستفيد مرتبط",
            content="تبقى محفوظة للمراجعة الإدارية",
        )
        original_ids = {
            single_school_document.pk,
            moved_document.pk,
            ambiguous_document.pk,
            teacher_document.pk,
            guardian_document.pk,
            orphan_document.pk,
        }
        original_count = IssuedDocument.objects.count()

        populate_school_branch_scope(apps, None)

        self.assertEqual(IssuedDocument.objects.count(), original_count)
        self.assertEqual(
            set(IssuedDocument.objects.filter(pk__in=original_ids).values_list("pk", flat=True)),
            original_ids,
        )
        single_school_document.refresh_from_db()
        self.assertEqual(single_school_document.school_id, self.school.pk)
        self.assertEqual(single_school_document.branch_id, self.other_branch.pk)
        moved_document.refresh_from_db()
        self.assertEqual(moved_document.school_id, self.school.pk)
        self.assertIsNone(moved_document.branch_id)
        self.assertTrue(
            StudentIssuedDocument.objects.filter(pk=link.pk, issued_document=single_school_document).exists()
        )

        ambiguous_document.refresh_from_db()
        self.assertIsNone(ambiguous_document.school_id)
        self.assertIsNone(ambiguous_document.branch_id)
        teacher_document.refresh_from_db()
        self.assertEqual(teacher_document.school_id, self.school.pk)
        self.assertEqual(teacher_document.branch_id, self.branch.pk)
        guardian_document.refresh_from_db()
        self.assertEqual(guardian_document.school_id, self.school.pk)
        self.assertIsNone(guardian_document.branch_id)
        orphan_document.refresh_from_db()
        self.assertIsNone(orphan_document.school_id)
        self.assertIsNone(orphan_document.branch_id)


class IssuedDocumentScopeMigrationExecutorTests(TransactionTestCase):
    """Exercise the real schema/data migration and its rollback on SQLite."""

    @staticmethod
    def _targets(document_target):
        executor = MigrationExecutor(connection)
        return [
            ("documents", document_target) if app_label == "documents" else node
            for node in executor.loader.graph.leaf_nodes()
            for app_label in (node[0],)
        ]

    def tearDown(self):
        MigrationExecutor(connection).migrate(self._targets("0008_issueddocument_scope"))
        super().tearDown()

    def test_real_migration_backfills_and_rollback_preserves_issued_and_link_rows(self):
        migrate_from = self._targets("0007_remove_candidate_documents")
        migrate_to = self._targets("0008_issueddocument_scope")
        executor = MigrationExecutor(connection)
        executor.migrate(migrate_from)
        old_apps = executor.loader.project_state(migrate_from).apps

        School = old_apps.get_model("core", "School")
        Branch = old_apps.get_model("core", "Branch")
        Teacher = old_apps.get_model("teachers", "Teacher")
        Student = old_apps.get_model("students", "Student")
        IssuedDocument = old_apps.get_model("documents", "IssuedDocument")
        StudentIssuedDocument = old_apps.get_model("documents", "StudentIssuedDocument")

        school = School.objects.create(name="Migration Executor School", is_active=True)
        branch = Branch.objects.create(school_id=school.pk, name="Migration Executor Branch")
        teacher = Teacher.objects.create(
            employee_number="DOC-EXECUTOR-1",
            full_name="Migration Executor Teacher",
            school_id=school.pk,
            branch_id=branch.pk,
        )
        student = Student.objects.create(
            student_number="DOC-EXECUTOR-STUDENT",
            full_name="Migration Executor Student",
            grade="Grade one",
            section="A",
        )
        document = IssuedDocument.objects.create(
            teacher_id=teacher.pk,
            document_number="DOC-EXECUTOR-1",
            title="Historical issued document",
            content="Keep this record through migration and rollback.",
        )
        link = StudentIssuedDocument.objects.create(
            student_id=student.pk,
            issued_document_id=document.pk,
        )

        MigrationExecutor(connection).migrate(migrate_to)
        new_apps = MigrationExecutor(connection).loader.project_state(migrate_to).apps
        ScopedIssuedDocument = new_apps.get_model("documents", "IssuedDocument")
        ScopedLink = new_apps.get_model("documents", "StudentIssuedDocument")
        scoped_document = ScopedIssuedDocument.objects.get(pk=document.pk)
        self.assertEqual(scoped_document.school_id, school.pk)
        self.assertEqual(scoped_document.branch_id, branch.pk)
        self.assertTrue(ScopedLink.objects.filter(pk=link.pk, issued_document_id=document.pk).exists())

        MigrationExecutor(connection).migrate(migrate_from)
        rolled_back_apps = MigrationExecutor(connection).loader.project_state(migrate_from).apps
        RolledBackDocument = rolled_back_apps.get_model("documents", "IssuedDocument")
        RolledBackLink = rolled_back_apps.get_model("documents", "StudentIssuedDocument")
        self.assertTrue(RolledBackDocument.objects.filter(pk=document.pk).exists())
        self.assertTrue(RolledBackLink.objects.filter(pk=link.pk, issued_document_id=document.pk).exists())

        MigrationExecutor(connection).migrate(migrate_to)
        reapplied_apps = MigrationExecutor(connection).loader.project_state(migrate_to).apps
        ReappliedDocument = reapplied_apps.get_model("documents", "IssuedDocument")
        ReappliedLink = reapplied_apps.get_model("documents", "StudentIssuedDocument")
        reapplied_document = ReappliedDocument.objects.get(pk=document.pk)
        self.assertEqual(reapplied_document.school_id, school.pk)
        self.assertEqual(reapplied_document.branch_id, branch.pk)
        self.assertTrue(ReappliedLink.objects.filter(pk=link.pk).exists())
