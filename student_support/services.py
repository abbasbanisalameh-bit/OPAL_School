"""School/branch-scoped access and human-reviewed support services."""
from __future__ import annotations

import re
from dataclasses import dataclass
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import F, Q
from django.utils import timezone

from accounts.workflow import get_user_profile
from academics.models import Enrollment
from admissions.models import StudentRegistration
from core.models import Branch, School
from enterprise_ops.permissions import is_management
from students.models import Student

from .models import DataQualityIssue, SupportCase, SupportAuditEvent


SCHOOLWIDE_ROLE_CODES = frozenset({"super_admin", "school_owner", "principal"})
FINANCIAL_SUPPORT_ROLE_CODES = SCHOOLWIDE_ROLE_CODES | {"accountant"}


@dataclass(frozen=True)
class SupportAccessScope:
    user: object
    school: School
    branch: Branch | None
    is_schoolwide: bool


def _active_role_code(user):
    profile = get_user_profile(user)
    role = getattr(profile, "role", None) if profile is not None else None
    return role.code if role and role.is_active else ""


def support_access_scope(user) -> SupportAccessScope:
    """Resolve an explicit school and branch authorization for support work.

    Whole-school access is limited to superusers and the school's owner,
    principal, or system administrator. Other management staff must have an
    assigned branch; a missing branch is never treated as permission for every
    branch.
    """
    if not is_management(user):
        raise PermissionDenied("يتطلب مركز المتابعة صلاحية إدارية.")

    profile = get_user_profile(user)
    profile_school = getattr(profile, "school", None)
    profile_branch = getattr(profile, "branch", None)
    code = _active_role_code(user)
    is_schoolwide = bool(getattr(user, "is_superuser", False) or code in SCHOOLWIDE_ROLE_CODES)
    school = profile_school or (profile_branch.school if profile_branch else None)

    if school is None:
        # Never infer a tenant from database ordering. Even a schoolwide role
        # must have an explicit school association before seeing student data.
        raise PermissionDenied("اربط الحساب بمدرسة محددة قبل فتح مركز المتابعة.")
    if not school.is_active:
        raise PermissionDenied("المدرسة المرتبطة بالحساب غير نشطة.")
    if profile_branch and profile_branch.school_id != school.pk:
        raise PermissionDenied("الفرع المحدد لا يتبع المدرسة المرتبطة بالحساب.")
    if not is_schoolwide and profile_branch is None:
        raise PermissionDenied("يجب تعيين الموظف على فرع محدد قبل الوصول إلى بياناته.")

    return SupportAccessScope(
        user=user,
        school=school,
        branch=None if is_schoolwide else profile_branch,
        is_schoolwide=is_schoolwide,
    )


def can_manage_financial_support(user) -> bool:
    return bool(
        getattr(user, "is_superuser", False)
        or _active_role_code(user) in FINANCIAL_SUPPORT_ROLE_CODES
    )


def financial_support_access_scope(user) -> SupportAccessScope:
    """Resolve a school/branch scope for finance-only student workflows."""
    if not can_manage_financial_support(user):
        raise PermissionDenied("لا تملك صلاحية الوصول إلى البيانات المالية للطلاب.")
    return support_access_scope(user)


def can_view_private_case_notes(user, case: SupportCase) -> bool:
    return bool(
        getattr(user, "is_superuser", False)
        or _active_role_code(user) in SCHOOLWIDE_ROLE_CODES
        or case.assigned_to_id == getattr(user, "pk", None)
        or case.created_by_id == getattr(user, "pk", None)
    )


def case_queryset_for_scope(scope: SupportAccessScope):
    queryset = SupportCase.objects.filter(school=scope.school)
    if not scope.is_schoolwide:
        queryset = queryset.filter(branch=scope.branch)
    if not can_manage_financial_support(scope.user):
        queryset = queryset.exclude(reason=SupportCase.Reason.FINANCIAL)
    return queryset


def quality_issue_queryset_for_scope(scope: SupportAccessScope):
    queryset = DataQualityIssue.objects.filter(school=scope.school)
    if not scope.is_schoolwide:
        queryset = queryset.filter(branch=scope.branch)
    return queryset


def _active_enrollment(student, school):
    return (
        Enrollment.objects.filter(
            student=student,
            status="active",
            academic_year__school=school,
        )
        .select_related("academic_year", "section", "section__branch")
        .order_by("-academic_year__start_date", "-pk")
        .first()
    )


def _registration_branch(registration, school):
    if registration is None:
        return None
    branch = registration.branch if registration.branch_id else (
        registration.section.branch if registration.section_id else None
    )
    return branch if branch and branch.school_id == school.pk else None


def _placement_branch(enrollment, registration, school):
    """Resolve a placement branch without borrowing an unrelated year's data."""
    if enrollment is not None:
        section_branch = (
            enrollment.section.branch
            if enrollment.section_id and enrollment.section.branch_id
            else None
        )
        if section_branch and section_branch.school_id == school.pk:
            return section_branch
        if registration and registration.academic_year_id == enrollment.academic_year_id:
            return _registration_branch(registration, school)
        return None
    return _registration_branch(registration, school)


def student_placement_snapshot(student, school):
    """Return the best known school/year/branch without changing enrollment data."""
    enrollment = _active_enrollment(student, school)
    if enrollment:
        same_year_registration = (
            StudentRegistration.objects.filter(
                student=student,
                school=school,
                academic_year_id=enrollment.academic_year_id,
            )
            .select_related("branch", "section__branch")
            .order_by("-created_at", "-pk")
            .first()
        )
        return {
            "school": school,
            "branch": _placement_branch(enrollment, same_year_registration, school),
            "academic_year": enrollment.academic_year,
            "enrollment": enrollment,
            "registration": same_year_registration,
        }

    registration = (
        StudentRegistration.objects.filter(student=student, school=school)
        .select_related("branch", "section__branch", "academic_year")
        .order_by(F("academic_year__start_date").desc(nulls_last=True), "-created_at", "-pk")
        .first()
    )
    if registration:
        return {
            "school": school,
            "branch": _placement_branch(None, registration, school),
            "academic_year": registration.academic_year,
            "enrollment": None,
            "registration": registration,
        }
    return {
        "school": school,
        "branch": None,
        "academic_year": None,
        "enrollment": None,
        "registration": None,
    }


def student_is_visible_in_scope(student, scope: SupportAccessScope) -> bool:
    """Check one student's school/branch placement using the canonical resolver."""
    placement = student_placement_snapshot(student, scope.school)
    if placement["enrollment"] is None and placement["registration"] is None:
        return False
    if scope.is_schoolwide:
        return True
    branch = placement["branch"]
    return bool(branch and scope.branch and branch.pk == scope.branch.pk)


def visible_students_for_scope(scope: SupportAccessScope):
    """Return identities with a placement in this school and authorized branch."""
    registration_rows = (
        StudentRegistration.objects.filter(school=scope.school, student__isnull=False)
        .select_related("branch", "section__branch", "academic_year")
        .order_by(
            "student_id",
            F("academic_year__start_date").desc(nulls_last=True),
            "-created_at",
            "-pk",
        )
    )
    registrations_by_student = {}
    registrations_by_student_year = {}
    for registration in registration_rows:
        registrations_by_student.setdefault(registration.student_id, registration)
        if registration.academic_year_id:
            registrations_by_student_year.setdefault(
                (registration.student_id, registration.academic_year_id), registration
            )

    enrollment_rows = (
        Enrollment.objects.filter(
            student_id__isnull=False,
            status="active",
            academic_year__school=scope.school,
        )
        .select_related("academic_year", "section", "section__branch")
        .order_by("student_id", "-academic_year__start_date", "-pk")
    )
    placement_branch_by_student = {}
    for enrollment in enrollment_rows:
        if enrollment.student_id in placement_branch_by_student:
            continue
        registration = registrations_by_student_year.get(
            (enrollment.student_id, enrollment.academic_year_id)
        )
        branch = _placement_branch(enrollment, registration, scope.school)
        placement_branch_by_student[enrollment.student_id] = branch.pk if branch else None

    for student_id, registration in registrations_by_student.items():
        placement_branch_by_student.setdefault(
            student_id,
            (branch.pk if (branch := _placement_branch(None, registration, scope.school)) else None),
        )

    allowed_ids = [
        student_id
        for student_id, branch_id in placement_branch_by_student.items()
        if scope.is_schoolwide or branch_id == scope.branch.pk
    ]
    return Student.objects.filter(pk__in=allowed_ids)


def eligible_assignees(scope: SupportAccessScope):
    """Active management employees in the case's school and authorized branch."""
    User = get_user_model()
    employee_roles = set(SCHOOLWIDE_ROLE_CODES) | {"accountant", "secretary"}
    queryset = User.objects.filter(is_active=True).filter(
        Q(is_staff=True) | Q(is_superuser=True) | Q(profile__role__code__in=employee_roles)
    )
    queryset = queryset.filter(
        Q(profile__school=scope.school)
        | Q(profile__branch__school=scope.school)
        | Q(is_superuser=True)
    )
    if not scope.is_schoolwide:
        queryset = queryset.filter(
            Q(profile__branch=scope.branch)
            | Q(profile__role__code__in=SCHOOLWIDE_ROLE_CODES)
            | Q(is_superuser=True)
        )
    return queryset.distinct().order_by("first_name", "last_name", "username")


def record_case_event(case, actor, event_type, summary):
    return SupportAuditEvent.objects.create(
        case=case,
        actor=actor,
        event_type=event_type[:32],
        summary=summary[:500],
    )


def scan_data_quality_issues(scope: SupportAccessScope):
    """Create review candidates only; this service never edits student records."""
    students = list(
        visible_students_for_scope(scope)
        .prefetch_related("enrollments__academic_year", "enrollments__section__branch")
        .order_by("full_name", "pk")
    )
    if not students:
        return {"created": 0, "existing": 0}

    active_enrollment_ids = set(
        Enrollment.objects.filter(
            student_id__in=[student.pk for student in students],
            academic_year__school=scope.school,
            status="active",
        ).values_list("student_id", flat=True)
    )
    placements = {
        student.pk: student_placement_snapshot(student, scope.school)
        for student in students
    }
    candidates = []
    for student in students:
        placement = placements[student.pk]
        if not scope.is_schoolwide and (placement["branch"] is None or placement["branch"].pk != scope.branch.pk):
            continue
        missing = []
        if not (student.phone or "").strip():
            missing.append((DataQualityIssue.IssueType.MISSING_PHONE, "رقم هاتف ولي الأمر غير مدخل."))
        if not (student.guardian_name or "").strip():
            missing.append((DataQualityIssue.IssueType.MISSING_GUARDIAN, "اسم ولي الأمر غير مدخل."))
        if not (student.gender or "").strip():
            missing.append((DataQualityIssue.IssueType.MISSING_GENDER, "الجنس غير محدد."))
        if student.pk not in active_enrollment_ids:
            missing.append((DataQualityIssue.IssueType.MISSING_ENROLLMENT, "لا يوجد تسجيل أكاديمي نشط في المدرسة."))
        for issue_type, evidence in missing:
            candidates.append({
                "school": scope.school,
                "branch": placement["branch"],
                "academic_year": placement["academic_year"],
                "student": student,
                "comparison_student": None,
                "issue_type": issue_type,
                "fingerprint": f"school:{scope.school.pk}:student:{student.pk}:{issue_type}"[:128],
                "evidence": evidence,
            })

    by_name = {}
    for student in students:
        normalized = re.sub(r"\s+", " ", (student.full_name or "").strip().casefold())
        if normalized:
            by_name.setdefault(normalized, []).append(student)
    for same_name_students in by_name.values():
        if len(same_name_students) < 2:
            continue
        same_name_students.sort(key=lambda row: row.pk)
        first = same_name_students[0]
        first_placement = placements[first.pk]
        for other in same_name_students[1:]:
            other_placement = placements[other.pk]
            # A cross-branch possible match is visible only to a whole-school
            # manager; branch staff never receive a candidate exposing another
            # branch's student identity.
            if not scope.is_schoolwide and (
                first_placement["branch"] is None
                or other_placement["branch"] is None
                or first_placement["branch"].pk != scope.branch.pk
                or other_placement["branch"].pk != scope.branch.pk
            ):
                continue
            same_branch = (
                first_placement["branch"] is not None
                and other_placement["branch"] is not None
                and first_placement["branch"].pk == other_placement["branch"].pk
            )
            ids = sorted((first.pk, other.pk))
            fingerprint = f"school:{scope.school.pk}:possible-duplicate:{ids[0]}:{ids[1]}"
            candidates.append({
                "school": scope.school,
                "branch": first_placement["branch"] if same_branch else None,
                "academic_year": first_placement["academic_year"],
                "student": first,
                "comparison_student": other,
                "issue_type": DataQualityIssue.IssueType.POSSIBLE_DUPLICATE,
                "fingerprint": fingerprint[:128],
                "evidence": "تشابه كامل في الاسم؛ يلزم التحقق من السجلات يدويًا.",
            })

    created = 0
    for values in candidates:
        _issue, was_created = DataQualityIssue.objects.get_or_create(
            fingerprint=values["fingerprint"],
            defaults=values,
        )
        created += int(was_created)
    return {"created": created, "existing": len(candidates) - created}


def case_notification_link(case):
    from django.urls import reverse

    return reverse("student_support:case_detail", args=[case.pk])
