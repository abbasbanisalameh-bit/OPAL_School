"""Permission-aware construction of Student 360 presentation context."""
from decimal import Decimal

from parent_portal.access import family_queryset_for_scope
from student_support.services import can_manage_financial_support, visible_students_for_scope

from .lifecycle import build_student_profile_context


def build_scoped_student_profile(student, scope, user, *, builder=None):
    """Build a profile without querying or exposing data outside user scope."""
    can_view_financial = can_manage_financial_support(user)
    visible_student_ids = visible_students_for_scope(scope).values_list("pk", flat=True)
    visible_family_ids = family_queryset_for_scope(scope).values_list("pk", flat=True)
    profile_builder = builder or build_student_profile_context
    context = profile_builder(
        student,
        visible_student_ids=visible_student_ids,
        visible_family_ids=visible_family_ids,
        school=scope.school,
        branch=scope.branch,
        include_financial=can_view_financial,
    )
    context["can_manage_financial_support"] = can_view_financial

    # Keep this boundary effective even when a caller substitutes the canonical
    # builder (for example, a downstream integration or a test double).
    if not can_view_financial:
        context["finance"] = {
            "total": Decimal("0.00"),
            "paid": Decimal("0.00"),
            "remaining": Decimal("0.00"),
            "status": "restricted",
            "status_label": "غير متاح",
            "status_class": "secondary",
            "payment_rate": 0,
            "previous_remaining": Decimal("0.00"),
            "combined_remaining": Decimal("0.00"),
        }
        context["previous_debt"] = {
            "has_debt": False,
            "total": Decimal("0.00"),
            "rows": [],
            "years_text": "",
        }
        for key in ("invoices", "payments", "allocations", "current_invoices", "previous_invoices"):
            context[key] = []
        context["alerts"] = [
            alert for alert in context.get("alerts", []) if alert.get("key") != "fee_balance"
        ]
        context["activity_timeline"] = [
            item for item in context.get("activity_timeline", [])
            if item.get("kind") != "payment"
        ]
    return context
