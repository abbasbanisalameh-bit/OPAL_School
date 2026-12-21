from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from student_support.tests import StudentSupportTestDataMixin


class BranchAdministrationScopeSecurityTests(StudentSupportTestDataMixin, TestCase):
    def test_branch_manager_cannot_manage_schoolwide_settings(self):
        self.client.force_login(self.accountant)
        for route_name in ("core:system_settings", "core:branch_list"):
            with self.subTest(route_name=route_name):
                self.assertEqual(self.client.get(reverse(route_name)).status_code, 403)

        original_branch_count = self.school.branches.count()
        response = self.client.post(
            reverse("core:branch_list"),
            {"name": "فرع غير مصرح", "is_active": "on"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.school.branches.count(), original_branch_count)

    def test_schoolwide_admin_cannot_edit_branch_owned_by_another_school(self):
        self.client.force_login(self.schoolwide_user)
        response = self.client.get(
            reverse("core:branch_update", args=[self.external_branch.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_management_account_without_explicit_school_is_denied(self):
        unassigned = User.objects.create_user(
            "unassigned-system-manager", password="test-password", is_staff=True
        )
        self.client.force_login(unassigned)
        self.assertEqual(
            self.client.get(reverse("core:system_settings")).status_code,
            403,
        )
