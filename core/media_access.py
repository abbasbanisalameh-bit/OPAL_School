"""Authorize the existing /media/ bridge against canonical file records.

A filename alone is not a permission: unreferenced files and unknown prefixes
fail closed. The static file server is invoked only after this check.
"""
from django.conf import settings
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect
from django.views.decorators.http import require_safe
from django.views.static import serve

from accounts.workflow import get_user_profile, is_management_user


def _school_scope(user, school_id):
    if user.is_superuser:
        return True
    profile = get_user_profile(user)
    if profile and profile.school_id == school_id:
        return True
    teacher = getattr(user, "teacher_profile", None)
    if teacher and teacher.is_active and teacher.school_id == school_id:
        return True
    from parent_portal.models import Family
    return Family.objects.filter(user=user, is_active=True, school_id=school_id).exists()


def _student_access(user, student, *, allow_teacher=True):
    if is_management_user(user):
        return any(
            _school_scope(user, school_id)
            for school_id in student.enrollments.filter(status="active").values_list("academic_year__school_id", flat=True).distinct()
        )
    if student.family_links.filter(is_active=True, family__is_active=True, family__user=user).exists():
        return True
    teacher = getattr(user, "teacher_profile", None) if allow_teacher else None
    return bool(
        teacher and teacher.is_active and student.enrollments.filter(
            section__teacherassignment__teacher=teacher,
            section__teacherassignment__is_active=True,
            status="active",
        ).exists()
    )


def _allowed(request, path):
    from academics.models import StudentDocument
    from accounting.models import CanteenTransaction, ExpenseEntry
    from accounts.models import UserProfile
    from core.models import School
    from students.models import Student
    from teachers.models import Homework, Teacher, TeacherDocument

    user = request.user
    if path.startswith(("school_logos/", "school_dashboard/")):
        school = School.objects.filter(Q(logo=path) | Q(dashboard_image=path)).first()
        return bool(school and user.is_authenticated and _school_scope(user, school.pk))
    if path.startswith("profiles/"):
        return bool(user.is_authenticated and (user.is_superuser or UserProfile.objects.filter(user=user, photo=path).exists()))
    if path.startswith("students/photos/"):
        student = Student.objects.filter(photo=path).first()
        if student and user.is_authenticated:
            return _student_access(user, student)
        # Registration photos can precede the canonical student record.
        from admissions.models import StudentRegistration
        registration = StudentRegistration.objects.filter(photo=path).first()
        return bool(registration and user.is_authenticated and is_management_user(user)
                    and _school_scope(user, registration.school_id))
    if path.startswith("student_documents/"):
        document = StudentDocument.objects.select_related("student").filter(file=path).first()
        return bool(document and user.is_authenticated and _student_access(user, document.student, allow_teacher=False))
    if path.startswith("teachers/documents/"):
        document = TeacherDocument.objects.select_related("teacher").filter(file=path).first()
        return bool(document and user.is_authenticated and (
            (is_management_user(user) and _school_scope(user, document.teacher.school_id))
            or document.teacher.user_id == user.pk
        ))
    if path.startswith("teachers/"):
        teacher = Teacher.objects.filter(photo=path).first()
        return bool(teacher and user.is_authenticated and (
            _school_scope(user, teacher.school_id) or teacher.user_id == user.pk
        ))
    if path.startswith("finance/"):
        if not user.is_authenticated or not is_management_user(user):
            return False
        expense = ExpenseEntry.objects.filter(invoice_file=path).first()
        canteen = CanteenTransaction.objects.filter(invoice_file=path).first()
        return bool((expense and _school_scope(user, expense.school_id)) or
                    (canteen and _school_scope(user, canteen.school_id)))
    if path.startswith("homework/"):
        homework = Homework.objects.select_related("assignment__teacher", "assignment__section").filter(attachment=path).first()
        if not homework or not user.is_authenticated:
            return False
        assignment = homework.assignment
        if is_management_user(user):
            return _school_scope(user, assignment.teacher.school_id)
        if assignment.teacher.user_id == user.pk:
            return True
        from parent_portal.models import FamilyStudent
        return FamilyStudent.objects.filter(
            family__user=user, family__is_active=True, is_active=True,
            student__enrollments__section=assignment.section,
            student__enrollments__academic_year=assignment.academic_year,
            student__enrollments__status="active",
        ).exists()
    if path.startswith("learning_lessons/"):
        from learning_platform.models import LearningAccount, LearningLesson
        from learning_platform.services import learner_can_access_course
        from learning_platform.session_auth import get_learning_account
        lesson = LearningLesson.objects.select_related("course__subject").filter(attachment=path).first()
        account = get_learning_account(request)
        if not lesson:
            return False
        # OPAL staff can manage the same lessons from the existing ERP gateway.
        if user.is_authenticated and is_management_user(user):
            return True
        if not account:
            return False
        if account.role == LearningAccount.Role.MANAGER or lesson.course.teacher_id == account.pk:
            return True
        return bool(lesson.is_published and learner_can_access_course(account, lesson.course))
    return False


@require_safe
def protected_media(request, path):
    if not request.user.is_authenticated and not path.startswith("learning_lessons/"):
        return redirect(f"{settings.LOGIN_URL}?next={request.path}")
    if not _allowed(request, path):
        raise Http404("الملف غير موجود.")
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
