from tempfile import TemporaryDirectory
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from accounts.models import Role, UserProfile
from academics.models import Enrollment, Grade, StudentDocument, Subject
from accounting.models import ExpenseEntry
from core.models import AcademicYear, School
from learning_platform.models import LearningAccount, LearningSubject, LearningCourse, LearningLesson
from learning_platform.session_auth import LEARNING_SESSION_KEY, LEARNING_AUTH_VERSION_KEY
from parent_portal.models import Family, FamilyStudent
from students.models import Student
from teachers.models import Homework, Teacher, TeacherAssignment, TeacherDocument
from student_support.tests import StudentSupportTestDataMixin


class ProtectedMediaTests(TestCase):
    def setUp(self):
        self.storage = TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.media_root = Path(self.storage.name)
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.schools = [School.objects.create(name=name) for name in ("أ", "ب")]
        school_owner_role, _created = Role.objects.get_or_create(
            code="school_owner",
            defaults={"name": "مالك المدرسة", "is_active": True},
        )
        self.users = []
        for index, school in enumerate(self.schools):
            user = User.objects.create_user(username=f"staff-{index}", is_staff=True)
            UserProfile.objects.create(user=user, school=school, role=school_owner_role)
            self.users.append(user)
        self.students = []
        for index, school in enumerate(self.schools):
            grade = Grade.objects.create(school=school, name=f"صف {index}")
            year = AcademicYear.objects.create(
                school=school, name=f"2026-{index}", start_date="2026-01-01",
                end_date="2026-12-31", midyear_break_start="2026-06-01",
                midyear_break_end="2026-06-10",
            )
            student = Student.objects.create(student_number=f"S-{index}", full_name=f"طالب {index}", grade=grade.name)
            Enrollment.objects.create(student=student, academic_year=year, grade=grade)
            self.students.append(student)
        self.file_name = "student_documents/private.pdf"
        path = self.media_root / self.file_name
        path.parent.mkdir(parents=True)
        path.write_bytes(b"private content")
        StudentDocument.objects.create(student=self.students[0], title="private", file=self.file_name)

    def create_learning_attachment(self, slug, *, role=LearningAccount.Role.TEACHER):
        account = LearningAccount.objects.create(
            email=f"{slug}@example.com", full_name=slug, role=role
        )
        subject = LearningSubject.objects.create(name=slug, slug=f"{slug}-subject")
        course = LearningCourse.objects.create(
            subject=subject,
            teacher=account,
            title=slug,
            slug=f"{slug}-course",
        )
        file_name = f"learning_lessons/{slug}.pdf"
        folder = self.media_root / "learning_lessons"
        folder.mkdir(exist_ok=True)
        (self.media_root / file_name).write_bytes(b"lesson attachment")
        LearningLesson.objects.create(
            course=course,
            title=slug,
            slug=f"{slug}-lesson",
            attachment=file_name,
        )
        return account, file_name

    def test_only_school_staff_can_read_own_student_document(self):
        self.client.force_login(self.users[0])
        response = self.client.get("/media/" + self.file_name)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"private content")
        self.assertIn("no-store", response["Cache-Control"])
        self.client.force_login(self.users[1])
        self.assertEqual(self.client.get("/media/" + self.file_name).status_code, 404)

    def test_parent_only_reads_linked_child_document(self):
        parent = User.objects.create_user(username="parent-media")
        family = Family.objects.create(school=self.schools[0], user=parent, guardian_name="ولي الأمر")
        FamilyStudent.objects.create(family=family, student=self.students[0])
        self.client.force_login(parent)
        self.assertEqual(self.client.get("/media/" + self.file_name).status_code, 200)
        other = User.objects.create_user(username="unrelated-parent")
        Family.objects.create(school=self.schools[0], user=other, guardian_name="ولي آخر")
        self.client.force_login(other)
        self.assertEqual(self.client.get("/media/" + self.file_name).status_code, 404)

    def test_cross_school_family_link_does_not_grant_private_student_document(self):
        external_file = "student_documents/external-school-private.pdf"
        file_path = self.media_root / external_file
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(b"external student document")
        StudentDocument.objects.create(
            student=self.students[1],
            title="وثيقة مدرسة أخرى",
            file=external_file,
        )
        parent = User.objects.create_user(username="cross-school-parent")
        family = Family.objects.create(
            school=self.schools[0],
            user=parent,
            guardian_name="ولي أمر بربط خاطئ",
        )
        FamilyStudent.objects.create(family=family, student=self.students[1])

        self.client.force_login(parent)
        self.assertEqual(self.client.get(f"/media/{external_file}").status_code, 404)

    def test_unknown_file_is_not_exposed_even_to_staff(self):
        (self.media_root / "student_documents/untracked.pdf").write_bytes(b"untracked")
        self.client.force_login(self.users[0])
        self.assertEqual(self.client.get("/media/student_documents/untracked.pdf").status_code, 404)

    def test_learning_manager_session_can_open_lesson_attachment(self):
        account = LearningAccount.objects.create(email="media-manager@example.com", full_name="مدير", role=LearningAccount.Role.MANAGER)
        subject = LearningSubject.objects.create(name="الرياضيات", slug="math-media")
        course = LearningCourse.objects.create(subject=subject, teacher=account, title="دورة", slug="media-course")
        file_name = "learning_lessons/lesson.pdf"
        (self.media_root / "learning_lessons").mkdir()
        (self.media_root / file_name).write_bytes(b"lesson")
        LearningLesson.objects.create(course=course, title="درس", slug="lesson-media", attachment=file_name)
        self.assertEqual(self.client.get("/media/" + file_name).status_code, 404)
        session = self.client.session
        session[LEARNING_SESSION_KEY] = account.pk
        session[LEARNING_AUTH_VERSION_KEY] = account.auth_version
        session.save()
        response = self.client.get("/media/" + file_name)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"lesson")
        self.client.force_login(self.users[0])
        self.assertEqual(self.client.get("/media/" + file_name).status_code, 200)

    def test_staff_flag_alone_cannot_bypass_learning_attachment_scope(self):
        _account, file_name = self.create_learning_attachment("staff-private")
        self.client.force_login(self.users[0])
        self.assertEqual(self.client.get("/media/" + file_name).status_code, 404)

    def test_super_admin_role_can_read_private_learning_attachment(self):
        _account, file_name = self.create_learning_attachment("admin-private")
        role = Role.objects.create(code="super_admin", name="مدير النظام")
        administrator = User.objects.create_user("media-platform-admin", is_staff=False)
        UserProfile.objects.create(
            user=administrator, school=self.schools[0], role=role
        )
        self.client.force_login(administrator)
        response = self.client.get("/media/" + file_name)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"lesson attachment")

    def test_course_teacher_can_read_their_unpublished_learning_attachment(self):
        account, file_name = self.create_learning_attachment("teacher-private")
        session = self.client.session
        session[LEARNING_SESSION_KEY] = account.pk
        session[LEARNING_AUTH_VERSION_KEY] = account.auth_version
        session.save()
        response = self.client.get("/media/" + file_name)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"lesson attachment")

    def test_unauthenticated_user_is_sent_to_login(self):
        response = self.client.get("/media/" + self.file_name)
        self.assertEqual(response.status_code, 302)
        self.assertIn("accounts/login", response.url)


class ProtectedMediaBranchScopeTests(StudentSupportTestDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.storage = TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.media_root = Path(self.storage.name)
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.documents = {
            self.student: "student_documents/branch-own.pdf",
            self.other_branch_student: "student_documents/branch-other.pdf",
            self.external_student: "student_documents/school-other.pdf",
        }
        for student, file_name in self.documents.items():
            file_path = self.media_root / file_name
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(student.student_number.encode("utf-8"))
            StudentDocument.objects.create(
                student=student,
                title=f"وثيقة {student.student_number}",
                file=file_name,
            )

    def test_student_documents_follow_the_same_branch_and_school_scope_as_student_360(self):
        self.client.force_login(self.branch_user)
        own_path = self.documents[self.student]
        other_branch_path = self.documents[self.other_branch_student]
        other_school_path = self.documents[self.external_student]

        self.assertEqual(self.client.get(f"/media/{own_path}").status_code, 200)
        self.assertEqual(self.client.get(f"/media/{other_branch_path}").status_code, 404)
        self.assertEqual(self.client.get(f"/media/{other_school_path}").status_code, 404)

        self.client.force_login(self.schoolwide_user)
        self.assertEqual(self.client.get(f"/media/{other_branch_path}").status_code, 200)
        self.assertEqual(self.client.get(f"/media/{other_school_path}").status_code, 404)

    def test_unassigned_staff_cannot_use_the_media_endpoint_to_bypass_scope(self):
        unassigned = User.objects.create_user("unassigned-media-staff", is_staff=True)
        UserProfile.objects.create(user=unassigned, school=self.school)
        self.client.force_login(unassigned)
        self.assertEqual(
            self.client.get(f"/media/{self.documents[self.student]}").status_code,
            404,
        )

    def test_teacher_and_finance_files_follow_their_management_scope(self):
        teacher_photo = "teachers/other-branch.jpg"
        teacher_document = "teachers/documents/other-branch-id.pdf"
        expense_file = "finance/expense_invoices/school-invoice.pdf"
        for file_name in (teacher_photo, teacher_document, expense_file):
            file_path = self.media_root / file_name
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(b"sensitive test file")

        teacher = Teacher.objects.create(
            employee_number="MEDIA-TEACHER-01",
            full_name="معلم فرع آخر",
            school=self.school,
            branch=self.other_branch,
            photo=teacher_photo,
        )
        TeacherDocument.objects.create(
            teacher=teacher,
            document_type="identity",
            title="هوية المعلم",
            file=teacher_document,
        )
        ExpenseEntry.objects.create(
            school=self.school,
            expense_number="MEDIA-EXPENSE-01",
            title="فاتورة مدرسية",
            amount=Decimal("25.00"),
            payment_method="cash",
            supplier_invoice_number="SUPPLIER-01",
            invoice_file=expense_file,
        )

        self.client.force_login(self.branch_user)
        for file_name in (teacher_photo, teacher_document):
            with self.subTest(file_name=file_name):
                self.assertEqual(self.client.get(f"/media/{file_name}").status_code, 404)
        self.client.force_login(self.accountant)
        self.assertEqual(self.client.get(f"/media/{expense_file}").status_code, 404)

        self.client.force_login(self.schoolwide_user)
        for file_name in (teacher_photo, teacher_document, expense_file):
            with self.subTest(file_name=file_name):
                self.assertEqual(self.client.get(f"/media/{file_name}").status_code, 200)

    def test_homework_attachments_are_branch_and_school_scoped(self):
        own_subject = Subject.objects.create(
            name="رياضيات فرع آخر",
            academic_year=self.year,
            grade=self.grade,
        )
        other_branch_teacher = Teacher.objects.create(
            employee_number="MEDIA-HW-TEACHER-01",
            full_name="معلم الواجب",
            school=self.school,
            branch=self.other_branch,
        )
        own_assignment = TeacherAssignment.objects.create(
            teacher=other_branch_teacher,
            academic_year=self.year,
            section=self.other_section,
            subject=own_subject,
        )
        own_homework_file = "homework/other-branch.pdf"
        own_file_path = self.media_root / own_homework_file
        own_file_path.parent.mkdir(parents=True, exist_ok=True)
        own_file_path.write_bytes(b"homework for linked child")
        Homework.objects.create(
            assignment=own_assignment,
            title="واجب الفرع الآخر",
            description="واجب تجريبي",
            due_date="2027-01-30",
            attachment=own_homework_file,
        )

        external_subject = Subject.objects.create(
            name="رياضيات المدرسة الخارجية",
            academic_year=self.other_year,
            grade=self.other_grade,
        )
        external_teacher = Teacher.objects.create(
            employee_number="MEDIA-HW-TEACHER-02",
            full_name="معلم المدرسة الخارجية",
            school=self.other_school,
            branch=self.external_branch,
        )
        external_assignment = TeacherAssignment.objects.create(
            teacher=external_teacher,
            academic_year=self.other_year,
            section=self.external_section,
            subject=external_subject,
        )
        external_homework_file = "homework/external-school.pdf"
        external_file_path = self.media_root / external_homework_file
        external_file_path.write_bytes(b"external homework")
        Homework.objects.create(
            assignment=external_assignment,
            title="واجب المدرسة الخارجية",
            description="واجب تجريبي",
            due_date="2027-01-30",
            attachment=external_homework_file,
        )

        family_user = User.objects.create_user("homework-parent")
        family = Family.objects.create(
            school=self.school,
            user=family_user,
            guardian_name="ولي أمر الطالب",
        )
        FamilyStudent.objects.create(family=family, student=self.other_branch_student)

        self.client.force_login(self.branch_user)
        self.assertEqual(self.client.get(f"/media/{own_homework_file}").status_code, 404)
        self.client.force_login(self.schoolwide_user)
        self.assertEqual(self.client.get(f"/media/{own_homework_file}").status_code, 200)
        self.client.force_login(family_user)
        self.assertEqual(self.client.get(f"/media/{own_homework_file}").status_code, 200)

        cross_school_parent = User.objects.create_user("cross-school-homework-parent")
        cross_school_family = Family.objects.create(
            school=self.school,
            user=cross_school_parent,
            guardian_name="ولي أمر بربط خاطئ",
        )
        FamilyStudent.objects.create(family=cross_school_family, student=self.external_student)
        self.client.force_login(cross_school_parent)
        self.assertEqual(self.client.get(f"/media/{external_homework_file}").status_code, 404)
