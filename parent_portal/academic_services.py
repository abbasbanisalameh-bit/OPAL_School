from academics.models import Enrollment
from exams.models import StudentMark
from teachers.models import Homework


def current_enrollment(student, *, school=None):
    enrollments = Enrollment.objects.filter(student=student, status="active")
    if school is not None:
        enrollments = enrollments.filter(academic_year__school=school)
    return (
        enrollments
        .select_related("academic_year", "grade", "section")
        .order_by("-academic_year__start_date", "-pk")
        .first()
    )


def student_class_rank(student, *, school=None):
    from exams.analytics import student_class_rank as official_student_class_rank

    return official_student_class_rank(student, school=school)


def homework_for_student(student, *, school=None):
    enrollment = current_enrollment(student, school=school)
    if enrollment is None or enrollment.section_id is None:
        return Homework.objects.none()
    return (
        Homework.objects.filter(
            assignment__academic_year=enrollment.academic_year,
            assignment__section=enrollment.section,
            assignment__is_active=True,
            is_active=True,
        )
        .select_related("assignment__subject", "assignment__teacher", "assignment__section")
        .order_by("-assigned_date", "due_date")
    )


def homework_rows_for_students(students, *, school=None):
    return [
        {"student": student, "items": homework_for_student(student, school=school)}
        for student in students
    ]
