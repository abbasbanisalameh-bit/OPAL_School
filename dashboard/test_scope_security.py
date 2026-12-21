from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.workflow_catalog import get_operations_for_user
from student_support.tests import StudentSupportTestDataMixin


class ExecutiveDashboardScopeSecurityTests(StudentSupportTestDataMixin, TestCase):
    def test_branch_managers_cannot_access_schoolwide_dashboard_or_exports(self):
        routes = (
            "dashboard:home",
            "dashboard:attendance_detail",
            "dashboard:executive_export_csv",
        )
        for user in (self.branch_user, self.accountant):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                for route_name in routes:
                    with self.subTest(route=route_name):
                        response = self.client.get(reverse(route_name))
                        self.assertEqual(response.status_code, 403)

        self.assertNotIn(
            "executive-dashboard",
            {item["key"] for item in get_operations_for_user(self.accountant)},
        )

    def test_unassigned_management_user_cannot_access_schoolwide_dashboard(self):
        user = get_user_model().objects.create_user(
            "unassigned-dashboard-manager",
            password="test-password-123",
            is_staff=True,
        )
        self.client.force_login(user)

        for route_name in (
            "dashboard:home",
            "dashboard:attendance_detail",
            "dashboard:executive_export_csv",
        ):
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 403)

    def test_schoolwide_manager_can_access_dashboard_and_csv_export(self):
        self.client.force_login(self.schoolwide_user)

        dashboard_response = self.client.get(reverse("dashboard:home"))
        attendance_response = self.client.get(reverse("dashboard:attendance_detail"))
        export_response = self.client.get(reverse("dashboard:executive_export_csv"))

        self.assertEqual(dashboard_response.status_code, 200)
        self.assertEqual(attendance_response.status_code, 200)
        self.assertEqual(export_response.status_code, 200)
        self.assertIn("text/csv", export_response["Content-Type"])
        self.assertIn(self.school.name.encode("utf-8"), export_response.content)
