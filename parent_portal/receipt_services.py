from __future__ import annotations

from decimal import Decimal

from django.db.models import Prefetch

from accounting.models import Receipt
from admissions.financial_services import fee_payments_for_student_scope
from admissions.models import FeePaymentAllocation, StudentRegistration


def _receiver_details(user):
    if user is None:
        return "النظام", ""
    profile = getattr(user, "profile", None)
    name = (
        getattr(profile, "full_name", "")
        or user.get_full_name()
        or user.get_username()
        or "النظام"
    )
    role = getattr(getattr(profile, "role", None), "name", "")
    return name, role


def _row(
    *,
    receipt_number,
    created_at,
    amount,
    payment_type,
    allocations,
    created_by=None,
    status_label="معتمد",
    source_type="",
    source_id=None,
):
    receiver, receiver_title = _receiver_details(created_by)
    allocations = [item for item in allocations if Decimal(item["amount"] or 0) > 0]
    return {
        "receipt_number": receipt_number or "-",
        "created_at": created_at,
        "amount": Decimal(amount or 0),
        "payment_type": payment_type,
        "payment_method": "-",
        "allocations": allocations,
        "children_names": "، ".join(item["student_name"] for item in allocations) or "-",
        "receiver": receiver,
        "receiver_title": receiver_title,
        "status_label": status_label,
        "source_type": source_type,
        "source_id": source_id,
    }


def build_guardian_receipt_history(
    students,
    *,
    include_family_fee_payments=True,
    school=None,
):
    """Return every receipt for authorized children as one read-only timeline.

    The three supported sources are canonical fee payments, registration receipts,
    and older accounting receipts. Registration receipts are excluded from the
    older source so the same receipt is never displayed twice.
    """
    student_ids = sorted({student.pk for student in students if getattr(student, "pk", None)})
    if not student_ids:
        return []

    history = []
    allocation_qs = FeePaymentAllocation.objects.filter(
        student_id__in=student_ids
    ).select_related("student")
    # A canonical family FeePayment can point at the underlying accounting
    # StudentPayment.  In that case the family receipt is the authoritative
    # receipt shown to the guardian; do not display the same money again as a
    # registration/legacy accounting receipt.
    canonical_accounting_payment_ids = set(
        allocation_qs.exclude(accounting_payment_id=None)
        .values_list("accounting_payment_id", flat=True)
    )
    if include_family_fee_payments:
        fee_payments = fee_payments_for_student_scope(student_ids, school=school)
        fee_payments = fee_payments.select_related(
            "created_by", "created_by__profile", "created_by__profile__role"
        ).prefetch_related(
            Prefetch("allocations", queryset=allocation_qs, to_attr="guardian_allocations")
        )
    else:
        # When the caller sees only part of a family's children, family-level
        # receipts and balances are intentionally withheld. Underlying
        # accounting receipts for those family allocations must not become a
        # back door around the family-level receipt restriction.
        fee_payments = []
    for payment in fee_payments:
        allocations = [
            {"student_name": item.student.full_name, "amount": item.amount}
            for item in payment.guardian_allocations
        ]
        if payment.payment_period == "previous":
            payment_type = "دفعة من متبقيات السنوات السابقة"
        elif payment.scope == "all_siblings":
            payment_type = "تسديد رسوم السنة الحالية لجميع الأبناء"
        else:
            payment_type = "تسديد رسوم السنة الحالية لطالب"
        history.append(
            _row(
                receipt_number=payment.receipt_number,
                created_at=payment.created_at,
                amount=payment.total_amount,
                payment_type=payment_type,
                allocations=allocations,
                created_by=payment.created_by,
                source_type="fee",
                source_id=payment.pk,
            )
        )
        history[-1]["payment_method"] = payment.get_payment_method_display()

    registration_queryset = StudentRegistration.objects.filter(
        student_id__in=student_ids,
        receipt__isnull=False,
        first_payment__gt=0,
        payment__status="posted",
    )
    if school is not None:
        registration_queryset = registration_queryset.filter(school=school)
    registrations = list(
        registration_queryset.exclude(payment_id__in=canonical_accounting_payment_ids).select_related(
            "student",
            "receipt",
            "created_by",
            "created_by__profile",
            "created_by__profile__role",
        )
    )
    registration_receipt_ids = [item.receipt_id for item in registrations]
    for registration in registrations:
        history.append(
            _row(
                receipt_number=registration.receipt.receipt_number,
                created_at=registration.receipt.created_at,
                amount=registration.first_payment,
                payment_type="دفعة التسجيل الأولى",
                allocations=[
                    {
                        "student_name": registration.student.full_name,
                        "amount": registration.first_payment,
                    }
                ],
                created_by=registration.created_by,
                status_label="ملغى" if registration.receipt.is_void else "معتمد",
                source_type="accounting",
                source_id=registration.receipt.pk,
            )
        )
        history[-1]["payment_method"] = registration.get_payment_method_display()

    older_receipt_queryset = Receipt.objects.filter(
        payment__invoice__student_id__in=student_ids,
        payment__status="posted",
    )
    if school is not None:
        older_receipt_queryset = older_receipt_queryset.filter(
            payment__invoice__academic_year__school=school
        )
    older_receipts = (
        older_receipt_queryset
        .exclude(pk__in=registration_receipt_ids)
        .exclude(payment_id__in=canonical_accounting_payment_ids)
        .select_related(
            "payment",
            "payment__invoice",
            "payment__invoice__student",
            "payment__created_by",
            "payment__created_by__profile",
            "payment__created_by__profile__role",
        )
    )
    for receipt in older_receipts:
        payment = receipt.payment
        student = payment.invoice.student
        history.append(
            _row(
                receipt_number=receipt.receipt_number,
                created_at=receipt.created_at,
                amount=payment.amount,
                payment_type="إيصال رسوم سابق",
                allocations=[{"student_name": student.full_name, "amount": payment.amount}],
                created_by=payment.created_by,
                status_label="ملغى" if receipt.is_void else "معتمد",
                source_type="accounting",
                source_id=receipt.pk,
            )
        )
        history[-1]["payment_method"] = payment.get_payment_method_display()

    return sorted(history, key=lambda item: (item["created_at"], item["receipt_number"]))
