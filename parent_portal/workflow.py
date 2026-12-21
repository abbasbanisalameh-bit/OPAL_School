"""Unified read-side workflow for the OPAL guardian portal.

This module keeps the existing portal behaviour intact while providing one
stable entry point for family, children, finance, attendance, marks,
documents and timetable contexts.
"""
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404

from core.models import AcademicYear

from admissions.financial_services import fee_payments_for_student_scope, student_separated_finance_snapshot
from attendance_v2.models import Attendance
from exams.models import StudentMark

from .academic_services import homework_for_student, student_class_rank
from .financial_services import build_guardian_annual_statement, guardian_financial_years
from .models import Family, FamilyStudent
from .financial_access import guardian_feature_allowed
from .receipt_services import build_guardian_receipt_history


_UNSCOPED = object()
ZERO = Decimal("0.00")


def _unavailable_finance_snapshot():
    return {
        "current_year": None,
        "current": {
            "total": ZERO,
            "paid": ZERO,
            "remaining": ZERO,
            "status": "unavailable",
        },
        "previous": {
            "has_debt": False,
            "total": ZERO,
            "rows": [],
            "years_text": "",
        },
        "combined_remaining": ZERO,
    }


def _unavailable_rank():
    return {
        "available": False,
        "rank": None,
        "average": ZERO,
        "exam_count": 0,
        "class_count": 0,
        "enrollment": None,
    }


def _unavailable_learning_access():
    return {
        "enabled": False,
        "source": "none",
        "label": "تعذر تحديد المدرسة المرتبطة بملف ولي الأمر",
        "enrollment": None,
        "settings": None,
    }


def family_for_user(user):
    if not getattr(user, "is_authenticated", False):
        return None
    return (
        Family.objects.filter(user=user, is_active=True, merged_into__isnull=True)
        .select_related("school")
        .first()
    )


def authorized_family_student_links(family):
    """Return active links consistent with the family's owning school.

    Old unplaced student identities remain linkable for compatibility, but an
    identity that has school records only in another school is not authorized
    by this family. A student with records in multiple schools is allowed only
    because the family-school relationship is independently evidenced; all
    downstream academic and financial queries remain school-filtered.
    """
    if family is None or not family.is_active or family.merged_into_id:
        return FamilyStudent.objects.none()

    links = FamilyStudent.objects.filter(family=family, is_active=True)
    if not family.school_id:
        return links

    from academics.models import Enrollment
    from admissions.models import StudentRegistration

    any_enrollment = Enrollment.objects.filter(student_id=OuterRef("student_id"))
    any_registration = StudentRegistration.objects.filter(student_id=OuterRef("student_id"))
    family_enrollment = Enrollment.objects.filter(
        student_id=OuterRef("student_id"),
        academic_year__school_id=family.school_id,
    )
    family_registration = StudentRegistration.objects.filter(
        student_id=OuterRef("student_id"),
        school_id=family.school_id,
    )
    return (
        links.annotate(
            family_school_match=Exists(family_enrollment) | Exists(family_registration),
            has_any_school_placement=Exists(any_enrollment) | Exists(any_registration),
        )
        .filter(Q(family_school_match=True) | Q(has_any_school_placement=False))
    )


def student_is_authorized_for_parent(user, student):
    family = family_for_user(user)
    return authorized_family_student_links(family).filter(student_id=student.pk).exists()


def students_for_user(user):
    family = family_for_user(user)
    if not family:
        return []
    return [
        link.student
        for link in authorized_family_student_links(family)
        .select_related("student")
        .order_by("student__full_name")
    ]


def student_for_user_or_403(user, student_id):
    students = students_for_user(user)
    try:
        requested_student_id = int(student_id)
    except (TypeError, ValueError):
        raise PermissionDenied("معرف الطالب غير صحيح أو لا تملك صلاحية الوصول إليه.")
    allowed_ids = {student.pk for student in students}
    if requested_student_id not in allowed_ids or not students:
        raise PermissionDenied("لا تملك صلاحية الوصول إلى هذا الطالب.")
    return get_object_or_404(type(students[0]).objects.all(), pk=requested_student_id)


def build_student_card(student, *, marks_allowed=True, school=_UNSCOPED):
    from learning_platform.school_bridge import student_learning_access

    scope_required = school is not _UNSCOPED
    if not scope_required or school is not None:
        effective_school = None if school is _UNSCOPED else school
        separated = student_separated_finance_snapshot(student, school=effective_school)
        finance = separated["current"]
        paid = finance["paid"]
        remaining = finance["remaining"]
        previous_debt = separated["previous"]
        attendance = Attendance.objects.filter(student=student)
        marks = StudentMark.objects.filter(
            student=student,
            exam__status__in=["published", "closed"],
        )
        if effective_school is not None:
            attendance = attendance.filter(academic_year__school=effective_school)
            marks = marks.filter(exam__academic_year__school=effective_school)
        rank = student_class_rank(student, school=effective_school)
        homework = homework_for_student(student, school=effective_school)[:5]
        learning_access = student_learning_access(student, school=effective_school)
        current_year = separated["current_year"]
        total = finance["total"]
        combined_remaining = separated["combined_remaining"]
        status = finance["status"]
        status_label = "مسدد بالكامل" if remaining <= 0 else ("غير مسدد" if paid <= 0 else "متبقٍ جزئي")
        status_class = "success" if remaining <= 0 else ("danger" if paid <= 0 else "warning")
    else:
        # A parent family without an owning school cannot safely select one of
        # a child's possibly cross-school academic or financial histories.
        separated = _unavailable_finance_snapshot()
        finance = separated["current"]
        paid = remaining = total = combined_remaining = ZERO
        previous_debt = separated["previous"]
        attendance = Attendance.objects.none()
        marks = StudentMark.objects.none()
        rank = _unavailable_rank()
        homework = []
        learning_access = _unavailable_learning_access()
        current_year = None
        status = "unavailable"
        status_label = "غير متاح"
        status_class = "secondary"

    return {
        "student": student,
        "current_year": current_year,
        "previous_debt": previous_debt,
        "total": total,
        "paid": paid,
        "remaining": remaining,
        "combined_remaining": combined_remaining,
        "status": status,
        "status_label": status_label,
        "status_class": status_class,
        "attendance": attendance.order_by("-date")[:5],
        "marks": marks.select_related("exam", "exam__subject")[:5] if marks_allowed else [],
        "rank": rank,
        "homework": homework,
        "learning_access": learning_access,
    }


def build_dashboard_context(user):
    students = students_for_user(user)
    family = family_for_user(user)
    school = family.school if family and family.school_id else None
    marks_allowed = guardian_feature_allowed(family, "marks")
    cards = [
        build_student_card(
            student,
            marks_allowed=marks_allowed,
            school=school,
        )
        for student in students
    ]
    return {
        "family": family,
        "marks_restricted": not marks_allowed,
        "students": students,
        "cards": cards,
        "receipt_history": (
            build_guardian_receipt_history(students, school=school)
            if school is not None else []
        ),
        "totals": {
            "students_count": len(students),
            "total": sum((card["total"] for card in cards), 0),
            "paid": sum((card["paid"] for card in cards), 0),
            "remaining": sum((card["remaining"] for card in cards), 0),
            "previous_debt": sum((card["previous_debt"]["total"] for card in cards), 0),
            "combined_remaining": sum((card["combined_remaining"] for card in cards), 0),
        },
    }


def build_student_detail_context(student, *, school=_UNSCOPED):
    """Return a lightweight profile summary and direct the parent to each official service.

    Detailed finance, attendance, marks, homework and document tables live in
    their dedicated guardian gateways.  This prevents the student summary from
    becoming a second, competing route to the same information.
    """
    from learning_platform.school_bridge import student_learning_access

    if school is None:
        separated = _unavailable_finance_snapshot()
        learning_access = _unavailable_learning_access()
        rank = _unavailable_rank()
    else:
        effective_school = None if school is _UNSCOPED else school
        separated = student_separated_finance_snapshot(student, school=effective_school)
        learning_access = student_learning_access(student, school=effective_school)
        rank = student_class_rank(student, school=effective_school)
    finance = separated["current"]
    return {
        "student": student,
        "learning_access": learning_access,
        "rank": rank,
        "current_year": separated["current_year"],
        "total": finance["total"],
        "paid": finance["paid"],
        "remaining": finance["remaining"],
        "combined_remaining": separated["combined_remaining"],
        "previous_debt": separated["previous"],
    }


def build_fees_context(user, requested_year=None):
    students = students_for_user(user)
    family = family_for_user(user)
    school = family.school if family and family.school_id else None
    cards = [build_student_card(student, school=school) for student in students]
    years = guardian_financial_years(students, school=school) if school is not None else AcademicYear.objects.none()
    selected = years.filter(pk=requested_year).first() if requested_year else None
    selected = selected or years.filter(is_current=True).first() or years.first()
    return {
        "family": family,
        "cards": cards,
        "receipt_history": (
            build_guardian_receipt_history(students, school=school)
            if school is not None else []
        ),
        "statement_years": years,
        "selected_year": selected,
        "annual_statement": build_guardian_annual_statement(students, selected) if selected else None,
        "current_year": next((card["current_year"] for card in cards if card["current_year"]), None),
        "previous_total": sum((card["previous_debt"]["total"] for card in cards), 0),
        "current_remaining": sum((card["remaining"] for card in cards), 0),
        "combined_remaining": sum((card["combined_remaining"] for card in cards), 0),
    }


def build_family_finance_context(
    family,
    *,
    students=None,
    include_family_fee_payments=True,
    school=None,
):
    if school is None and family.school_id:
        school = family.school
    if school is None:
        include_family_fee_payments = False
    links_queryset = FamilyStudent.objects.filter(family=family, is_active=True)
    if students is not None:
        links_queryset = links_queryset.filter(student__in=students)
        has_unscoped_children = FamilyStudent.objects.filter(
            family=family,
            is_active=True,
        ).exclude(student__in=students).exists()
        include_family_fee_payments = include_family_fee_payments and not has_unscoped_children
    links = list(links_queryset.select_related("student").order_by("student__full_name"))
    cards = [build_student_card(link.student, school=school) for link in links]
    student_ids = [link.student_id for link in links]
    payments = []
    if include_family_fee_payments and student_ids and school is not None:
        family_payments = fee_payments_for_student_scope(student_ids, school=school)
        payments = list(
            family_payments.select_related("created_by").order_by("-created_at")[:200]
        )
    return {
        "family": family,
        "links": links,
        "cards": cards,
        "payments": payments,
        "receipt_history": (
            build_guardian_receipt_history(
                [link.student for link in links],
                include_family_fee_payments=include_family_fee_payments,
                school=school,
            )
            if school is not None else []
        ),
        "totals": {
            "students_count": len(cards),
            "total": sum((card["total"] for card in cards), 0),
            "paid": sum((card["paid"] for card in cards), 0),
            "remaining": sum((card["remaining"] for card in cards), 0),
            "previous_debt": sum((card["previous_debt"]["total"] for card in cards), 0),
            "combined_remaining": sum((card["combined_remaining"] for card in cards), 0),
            "current_year": next((card["current_year"] for card in cards if card["current_year"]), None),
        },
    }
