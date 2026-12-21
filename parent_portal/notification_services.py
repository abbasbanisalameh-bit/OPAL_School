from enterprise_ops.services import notify
from django.urls import reverse


def guardian_users_for_student(student, *, school):
    """Return only guardian accounts explicitly owned by the event's school."""
    if school is None:
        return []
    return [
        link.family.user
        for link in student.family_links.filter(
            is_active=True,
            family__is_active=True,
            family__merged_into__isnull=True,
            family__user__isnull=False,
            family__school=school,
        )
        .select_related("family__user")
    ]


def notify_guardian_for_student(student, title, message, *, school, event_key, link=None):
    # When a producer omits a destination, open this student's local record
    # rather than sending the guardian to the generic portal home.
    link = link or reverse("parent_portal:student_detail", args=[student.pk])
    items = []
    for user in guardian_users_for_student(student, school=school):
        items.append(notify(user, title, message, "info", link, event_key=f"{event_key}:user:{user.pk}"))
    return items


def notify_guardians_for_fee_payment(fee_payment):
    students = {
        allocation.student_id: allocation.student
        for allocation in fee_payment.allocations.select_related("student")
        if allocation.amount > 0
    }
    names = "، ".join(student.full_name for student in students.values())
    for student in students.values():
        notify_guardian_for_student(
            student,
            f"تم تسجيل {fee_payment.payment_period_label}",
            f"تم تسجيل دفعة بقيمة {fee_payment.total_amount} د.أ ضمن {fee_payment.payment_period_label} وتوزيعها على: {names}. رقم الإيصال {fee_payment.receipt_number}.",
            school=fee_payment.school,
            event_key=f"fee-payment:{fee_payment.pk}",
            link=reverse("parent_portal:student_detail", args=[student.pk]),
        )


def notify_guardian_for_registration(registration):
    if registration.student_id and registration.first_payment > 0:
        notify_guardian_for_student(
            registration.student,
            "تم تسجيل الدفعة الأولى",
            f"تم تسجيل {registration.first_payment} د.أ للطالب {registration.student.full_name}. رقم الإيصال {registration.receipt.receipt_number if registration.receipt else '-'}.",
            school=registration.school,
            event_key=f"registration-payment:{registration.pk}",
            link=reverse("parent_portal:student_detail", args=[registration.student.pk]),
        )
