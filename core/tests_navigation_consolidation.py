"""Regression checks for the OPAL single-entry navigation update."""

from datetime import date
from pathlib import Path
import tempfile

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from academics.models import Grade, Section, Subject
from accounts.models import Role, UserProfile
from core.models import AcademicYear, Branch, School
from core.update_engine_runtime import _patch_system_settings_template
from parent_portal.models import Family, FamilyStudent
from students.models import Student
from teachers.models import Teacher, TeacherAssignment

from .workflow_catalog import get_operations_for_user, navigation_sections_for_user


class NavigationConsolidationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="مدرسة تنظيم المسارات", is_active=True)
        self.branch = Branch.objects.create(school=self.school, name="الرئيسي", is_main=True)
        self.year = AcademicYear.objects.create(
            school=self.school,
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            is_current=True,
        )
        self.grade = Grade.objects.create(school=self.school, name="السابع", order=7)
        self.section = Section.objects.create(
            academic_year=self.year,
            branch=self.branch,
            grade=self.grade,
            name="أ",
        )
        self.subject = Subject.objects.create(academic_year=self.year, grade=self.grade, name="الرياضيات", code="M-7")
        self.manager = User.objects.create_user("nav_manager", password="pass", is_staff=True)
        self._attach_school_owner_profile(self.manager)

    def _attach_school_owner_profile(self, user):
        role, _ = Role.objects.get_or_create(
            code="school_owner",
            defaults={"name": "مالك المدرسة", "is_active": True},
        )
        return UserProfile.objects.create(user=user, school=self.school, role=role)

    def test_management_sidebar_r110_exact_order(self):
        administrator = User.objects.create_superuser(
            username="nav_r110_root", email="nav_r110_root@example.com", password="pass"
        )
        self._attach_school_owner_profile(administrator)
        sections = navigation_sections_for_user(administrator, route_name="dashboard:home", query_params={})
        labels = [section["label"] for section in sections]
        self.assertEqual(
            labels,
            [
                "الرئيسية", "منصة أوبال التعليمية", "الطلبة", "المعلمين",
                "أولياء الأمور", "الصفوف والشعب", "المواد الدراسية", "الامتحانات",
                "الجدول الأسبوعي", "المالية", "المواصلات", "الوثائق",
                "إعدادات النظام", "الملف الشخصي",
            ],
        )
        keys = [item["key"] for section in sections for item in section["items"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(len(section["items"]) == 1 for section in sections))

    def test_management_sidebar_r110_single_item_sections_render_as_direct_links(self):
        sidebar = (Path(__file__).resolve().parents[1] / "templates" / "includes" / "sidebar.html").read_text(encoding="utf-8")
        self.assertIn('{% if section.items|length == 1 %}', sidebar)
        self.assertIn('<span>{{ section.label }}</span>', sidebar)
        self.assertIn('class="opal-menu-group" data-sidebar-group', sidebar)
        self.assertIn('data-sidebar-toggle', sidebar)

    def test_update_center_overlay_adds_missing_entry_without_duplicating_existing_one(self):
        route = "{% url 'core:system_updates' %}"
        with tempfile.TemporaryDirectory() as temporary_directory:
            template_path = Path(temporary_directory) / "system_settings.html"
            template_path.write_text(
                '{% block content %}<a href="' + route + '">Existing action</a>{% endblock %}',
                encoding="utf-8",
            )
            _patch_system_settings_template(template_path)
            self.assertEqual(template_path.read_text(encoding="utf-8").count(route), 1)

            template_path.write_text("{% block content %}{% endblock %}", encoding="utf-8")
            _patch_system_settings_template(template_path)
            self.assertEqual(template_path.read_text(encoding="utf-8").count(route), 1)

    def test_r110_system_settings_internal_actions_have_one_entry_and_workflow_order(self):
        template = (Path(__file__).resolve().parents[1] / "templates" / "core" / "system_settings.html").read_text(encoding="utf-8")
        routes = [
            "core:branch_list",
            "core:system_updates",
            "accounts:role_list",
            "enterprise_ops:permission_matrix",
            "core:operations_center",
            "core:integrity_center",
            "core:production_launch_preparation",
            "learning_platform:manager_school_access",
            "openemis:settings",
            "openemis:logs",
            "development_center:dashboard",
        ]
        positions = {route: template.find("{% url '" + route + "'") for route in routes}
        self.assertEqual(template.count("{% url 'core:system_updates' %}"), 1)
        self.assertEqual(template.count("{% url 'core:production_launch_preparation' %}"), 1)
        present = [route for route in routes if positions[route] >= 0]
        self.assertEqual(present, [
            "core:branch_list",
            "core:system_updates",
            "accounts:role_list",
            "enterprise_ops:permission_matrix",
            "core:operations_center",
            "core:integrity_center",
            "core:production_launch_preparation",
            "learning_platform:manager_school_access",
            "openemis:settings",
            "openemis:logs",
            "development_center:dashboard",
        ])

    def test_management_sidebar_r110_keeps_logout_outside_navigation_entries(self):
        sidebar = (Path(__file__).resolve().parents[1] / "templates" / "includes" / "sidebar.html").read_text(encoding="utf-8")
        self.assertIn('class="opal-logout-form"', sidebar)
        self.assertIn("تسجيل الخروج", sidebar)
        self.assertNotIn('"logout"', sidebar)

    def test_sidebar_comes_from_available_operations_and_hides_system_only_actions(self):
        sections = navigation_sections_for_user(
            self.manager, route_name="documents:document_list", query_params={}
        )
        labels = [item["label"] for section in sections for item in section["items"]]
        self.assertIn("الوثائق", labels)
        self.assertNotIn("منصة أوبال التعليمية", labels)
        self.assertNotIn("تحديثات النظام", labels)
        self.assertNotIn("مركز التطوير", labels)

        keys = {item["key"] for item in get_operations_for_user(self.manager)}
        self.assertNotIn("learning-platform", keys)
        self.assertNotIn("system-updates", keys)
        self.assertNotIn("development", keys)

    def test_system_administrator_has_one_update_entry_under_settings(self):
        administrator = User.objects.create_superuser(
            username="nav_root", email="nav_root@example.com", password="pass"
        )
        self._attach_school_owner_profile(administrator)
        sections = navigation_sections_for_user(administrator, route_name="core:system_updates", query_params={})
        labels = [item["label"] for section in sections for item in section["items"]]
        self.assertIn("إعدادات النظام", labels)
        self.assertNotIn("تحديثات النظام", labels)
        self.assertIn("system-updates", {item["key"] for item in get_operations_for_user(administrator)})

    def test_staff_only_user_does_not_see_platform_access_link_in_system_settings(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("core:system_settings"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "إتاحة منصة أوبال التعليمية")

    def test_platform_manager_role_sees_learning_platform_entry_without_django_superuser(self):
        role = Role.objects.create(code="super_admin", name="مدير النظام")
        administrator = User.objects.create_user("nav_platform_admin", password="pass")
        UserProfile.objects.create(user=administrator, school=self.school, role=role)

        operations = get_operations_for_user(administrator)
        self.assertIn("learning-platform", {item["key"] for item in operations})
        self.client.force_login(administrator)
        settings_page = self.client.get(reverse("core:system_settings"))
        self.assertEqual(settings_page.status_code, 200)
        self.assertContains(settings_page, "إتاحة منصة أوبال التعليمية")

    def test_parent_profile_uses_the_single_guardian_account_screen(self):
        parent = User.objects.create_user("nav_parent", password="pass")
        family = Family.objects.create(user=parent, school=self.school, guardian_name="ولي اختبار")
        student = Student.objects.create(
            student_number="NAV-P-1",
            full_name="طالب ولي الاختبار",
            grade=self.grade.name,
            section=self.section.name,
        )
        FamilyStudent.objects.create(family=family, student=student, relation="والد")

        self.client.force_login(parent)
        response = self.client.get(reverse("accounts:my_profile"))
        self.assertRedirects(response, reverse("parent_portal:account"), fetch_redirect_response=False)

        response = self.client.get(reverse("parent_portal:dashboard"))
        self.assertContains(response, "وثائق الأبناء")
        self.assertNotContains(response, "الملف الشامل")

    def test_teacher_students_legacy_route_redirects_to_workspace_scope(self):
        teacher_user = User.objects.create_user("nav_teacher", password="pass")
        teacher = Teacher.objects.create(
            user=teacher_user,
            employee_number="NAV-T-1",
            full_name="معلم التنظيم",
            school=self.school,
            branch=self.branch,
        )
        assignment = TeacherAssignment.objects.create(
            teacher=teacher,
            academic_year=self.year,
            section=self.section,
            subject=self.subject,
        )

        self.client.force_login(teacher_user)
        response = self.client.get(reverse("teachers:portal_students", args=[assignment.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("teachers:portal_workspace"), response.url)
        self.assertIn("mode=students", response.url)
        self.assertIn(f"assignment={assignment.pk}", response.url)

    def test_principal_role_reaches_the_same_management_gateways_as_staff(self):
        principal = User.objects.create_user("nav_principal", password="pass")
        role = Role.objects.create(code="principal", name="مدير المدرسة")
        UserProfile.objects.create(user=principal, school=self.school, role=role)

        self.client.force_login(principal)
        for route in ("dashboard:home", "attendance_v2:dashboard", "timetable:dashboard"):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200, route)

        response = self.client.get(reverse("academics:dashboard"))
        self.assertRedirects(
            response, reverse("academics:academic_structure"), fetch_redirect_response=False
        )
