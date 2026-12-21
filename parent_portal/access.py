"""School and branch scope helpers for management-facing family records."""
from __future__ import annotations

from .models import Family, FamilyStudent
from student_support.services import SupportAccessScope, visible_students_for_scope


def family_queryset_for_scope(scope: SupportAccessScope, *, visible_students=None):
    """Return family identities owned by the scoped school and visible branches.

    Families are school-level identities, while their children can be placed in
    different branches. Schoolwide staff may see all families owned by their
    school; branch staff see only identities linked to at least one student in
    their branch. Legacy families without an explicit school are visible only
    through an active child link inside the same authorized student scope.
    A family explicitly owned by another school is never admitted through a
    student link.
    """
    visible_students = visible_students if visible_students is not None else visible_students_for_scope(scope)
    linked_family_ids = FamilyStudent.objects.filter(
        is_active=True,
        student__in=visible_students,
    ).values_list("family_id", flat=True)

    school_families = Family.objects.filter(school_id=scope.school.pk)
    if not scope.is_schoolwide:
        school_families = school_families.filter(pk__in=linked_family_ids)
    legacy_families = Family.objects.filter(
        school__isnull=True,
        pk__in=linked_family_ids,
    )
    return (school_families | legacy_families).distinct()


def family_children_for_scope(family, scope: SupportAccessScope, *, visible_students=None):
    """Return only active child links the current management scope may inspect."""
    visible_students = visible_students if visible_students is not None else visible_students_for_scope(scope)
    return FamilyStudent.objects.filter(
        family=family,
        is_active=True,
        student__in=visible_students,
    ).select_related("student")


def family_has_out_of_scope_children(family, scope: SupportAccessScope, *, visible_students=None) -> bool:
    """Whether a family identity or action reaches outside this school/branch."""
    if family.school_id is not None and family.school_id != scope.school.pk:
        return True
    visible_students = visible_students if visible_students is not None else visible_students_for_scope(scope)
    return FamilyStudent.objects.filter(family=family, is_active=True).exclude(
        student__in=visible_students,
    ).exists()
