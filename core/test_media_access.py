from tempfile import TemporaryDirectory
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from accounts.models import UserProfile
from academics.models import Enrollment, Grade, StudentDocument
from core.models import AcademicYear, School
from parent_portal.models import Family, FamilyStudent
from learning_platform.models import LearningAccount, LearningSubject, LearningCourse, LearningLesson
from learning_platform.session_auth import LEARNING_SESSION_KEY, LEARNING_AUTH_VERSION_KEY
from students.models import Student


class ProtectedMediaTests(TestCase):
    def setUp(self):
        self.storage = TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.media_root = Path(self.storage.name)
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.schools = [School.objects.create(name=name) for name in ("أ", "ب")]
        self.users = []
        for index, school in enumerate(self.schools):
            user = User.objects.create_user(username=f"staff-{index}", is_staff=True)
            UserProfile.objects.create(user=user, school=school)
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

    def test_unauthenticated_user_is_sent_to_login(self):
        response = self.client.get("/media/" + self.file_name)
        self.assertEqual(response.status_code, 302)
        self.assertIn("accounts/login", response.url)
