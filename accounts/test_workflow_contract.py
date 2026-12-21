from django.contrib.auth.models import AnonymousUser, User
from django.test import TestCase

from accounts.models import Role, UserProfile
from accounts.workflow import (
    can_manage_roles,
    impersonation_target_kind,
    is_management_user,
    is_platform_manager,
    role_code,
)
from core.models import School
from parent_portal.models import Family
from teachers.models import Teacher


class AccountAccessWorkflowContractTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة عقد الصلاحيات", is_active=True)
        self.management_role = Role.objects.create(code="principal", name="مدير المدرسة")
        self.teacher_role = Role.objects.create(code="teacher", name="معلم")

    def test_role_resolution_and_management_policy_are_preserved(self):
        anonymous = AnonymousUser()
        self.assertEqual(role_code(anonymous), "")
        self.assertFalse(is_management_user(anonymous))

        manager = User.objects.create_user("role-manager", password="pass")
        UserProfile.objects.create(user=manager, school=self.school, role=self.management_role)
        self.assertEqual(role_code(manager), "principal")
        self.assertTrue(is_management_user(manager))
        self.assertFalse(can_manage_roles(manager))

        owner = User.objects.create_superuser("role-owner", "owner@example.test", "pass")
        self.assertTrue(is_management_user(owner))
        self.assertTrue(can_manage_roles(owner))

    def test_platform_manager_rule_is_narrower_than_general_opal_management(self):
        staff_user = User.objects.create_user("staff-only", password="pass", is_staff=True)
        self.assertTrue(is_management_user(staff_user))
        self.assertFalse(is_platform_manager(staff_user))

        principal = User.objects.create_user("principal-only", password="pass")
        UserProfile.objects.create(user=principal, school=self.school, role=self.management_role)
        self.assertTrue(is_management_user(principal))
        self.assertFalse(is_platform_manager(principal))

        platform_role = Role.objects.create(code="super_admin", name="مدير النظام")
        platform_user = User.objects.create_user("platform-admin", password="pass")
        UserProfile.objects.create(user=platform_user, school=self.school, role=platform_role)
        self.assertTrue(is_platform_manager(platform_user))

        platform_role.is_active = False
        platform_role.save(update_fields=["is_active"])
        self.assertFalse(is_platform_manager(platform_user))
        platform_role.is_active = True
        platform_role.save(update_fields=["is_active"])
        platform_user.is_active = False
        platform_user.save(update_fields=["is_active"])
        self.assertFalse(is_platform_manager(platform_user))

        root = User.objects.create_superuser("platform-root", "root@example.test", "pass")
        self.assertTrue(is_platform_manager(root))
        root.is_active = False
        root.save(update_fields=["is_active"])
        self.assertFalse(is_platform_manager(root))

    def test_impersonation_targets_remain_teacher_or_parent_only(self):
        teacher_user = User.objects.create_user("role-teacher", password="pass")
        Teacher.objects.create(
            user=teacher_user,
            employee_number="ROLE-T-1",
            full_name="معلم عقد الصلاحيات",
            school=self.school,
        )
        self.assertEqual(impersonation_target_kind(teacher_user), "teacher")

        parent_user = User.objects.create_user("role-parent", password="pass")
        Family.objects.create(
            user=parent_user,
            school=self.school,
            guardian_name="ولي أمر عقد الصلاحيات",
            phone="0799999999",
        )
        self.assertEqual(impersonation_target_kind(parent_user), "parent")

        staff_user = User.objects.create_user("role-staff", password="pass", is_staff=True)
        self.assertEqual(impersonation_target_kind(staff_user), "")
