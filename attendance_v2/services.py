from enterprise_ops.services import notify
from django.urls import reverse


def notify_parent_for_attendance(record):
    if record.status not in {"absent", "departed"}:
        return []
    from parent_portal.notification_services import guardian_users_for_student

    school = record.academic_year.school if record.academic_year_id else None
    recipients = {
        user.pk: user
        for user in guardian_users_for_student(record.student, school=school)
    }
    label = record.get_status_display()
    title = f"تنبيه حضور: {record.student.full_name}"
    message = f"تم تسجيل حالة الطالب {label} بتاريخ {record.date}."
    return [
        notify(
            user,
            title,
            message,
            "warning",
            f"{reverse('parent_portal:attendance')}?student={record.student_id}&date={record.date.isoformat()}",
            event_key=f"attendance:{record.pk}:{record.status}:user:{user.pk}",
        )
        for user in recipients.values()
    ]
