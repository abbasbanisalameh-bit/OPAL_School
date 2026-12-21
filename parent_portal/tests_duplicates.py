from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import UserProfile
from academics.models import Enrollment, Grade, Section
from core.models import AcademicYear, Branch, School
from student_support.services import support_access_scope
from students.models import Student

from .duplicate_services import guardian_duplicate_groups, merge_guardian_group
from .models import Family, FamilyStudent


class GuardianDuplicateMergeTests(TestCase):
    def enroll_children_in_school(self, school, children):
        branch = Branch.objects.create(school=school, name="الرئيسي", is_main=True)
        year = AcademicYear.objects.create(
            school=school,
            name="2026-2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            midyear_break_start=date(2027, 1, 15),
            midyear_break_end=date(2027, 1, 25),
            is_current=True,
        )
        for student in children:
            grade, _ = Grade.objects.get_or_create(
                school=school,
                name=student.grade,
                defaults={"order": len(children)},
            )
            section = Section.objects.create(
                academic_year=year,
                branch=branch,
                grade=grade,
                name="أ",
            )
            Enrollment.objects.create(
                student=student,
                academic_year=year,
                grade=grade,
                section=section,
                status="active",
            )

    def test_phone_match_is_reviewed_and_merged_without_deleting_history(self):
        school = School.objects.create(name="مدرسة الدمج")
        user = User.objects.create_superuser("merge-manager", "merge@example.test", "x")
        UserProfile.objects.create(user=user, school=school)
        scope = support_access_scope(user)
        first = Family.objects.create(school=school, guardian_name="ولي واحد", phone="0791111111")
        second = Family.objects.create(school=school, guardian_name="ولي واحد مكرر", phone="0791111111")
        child1 = Student.objects.create(student_number="M-1", full_name="الابن الأول", grade="الأول")
        child2 = Student.objects.create(student_number="M-2", full_name="الابن الثاني", grade="الثاني")
        self.enroll_children_in_school(school, [child1, child2])
        FamilyStudent.objects.create(family=first, student=child1)
        FamilyStudent.objects.create(family=second, student=child2)

        groups = guardian_duplicate_groups(scope)
        self.assertEqual(len(groups), 1)
        canonical, count = merge_guardian_group(
            family_ids=[first.pk, second.pk], canonical_id=first.pk, user=user, scope=scope,
        )
        self.assertEqual(count, 1)
        second.refresh_from_db()
        self.assertFalse(second.is_active)
        self.assertEqual(second.merged_into_id, canonical.pk)
        self.assertEqual(set(canonical.children.filter(is_active=True).values_list("student_id", flat=True)), {child1.pk, child2.pk})
        self.assertTrue(Family.objects.filter(pk=second.pk).exists())

    def test_same_name_alone_is_never_a_duplicate_group(self):
        school = School.objects.create(name="مدرسة الأسماء")
        user = User.objects.create_superuser("names-manager", "names@example.test", "x")
        UserProfile.objects.create(user=user, school=school)
        scope = support_access_scope(user)
        Family.objects.create(school=school, guardian_name="اسم متشابه", phone="0791000001")
        Family.objects.create(school=school, guardian_name="اسم متشابه", phone="0791000002")
        self.assertEqual(guardian_duplicate_groups(scope), [])
