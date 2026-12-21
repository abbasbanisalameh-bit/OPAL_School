"""Public entry points for the OPAL student lifecycle experience.

Keep views and other apps coupled to this module rather than to the internal
Student 360 context builder. The implementation remains delegated to the
existing builder to preserve current behaviour.
"""

from .student360 import build_student_360_context


def build_student_profile_context(
    student,
    *,
    visible_student_ids=None,
    visible_family_ids=None,
    school=None,
    branch=None,
    include_financial=True,
):
    """Return the canonical profile context under the caller's data scope."""
    return build_student_360_context(
        student,
        visible_student_ids=visible_student_ids,
        visible_family_ids=visible_family_ids,
        school=school,
        branch=branch,
        include_financial=include_financial,
    )
