"""School- and branch-scoped read orchestration for OPAL exams and grades.

This module centralises gradebooks, student records and report cards while
keeping their existing calculations behind explicit management data scopes.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db.models import Avg, Count, DecimalField, ExpressionWrapper, F, Q, Value

from academics.models import Enrollment, Grade, Section, Subject
from core.subject_colors import canonical_subject_color
from core.models import AcademicYear, Semester
from students.models import Student
from teachers.models import Teacher, TeacherAssignment

from .mark_entry_service import build_mark_rows, resolve_mark_entry_scope, save_exam_marks
from .models import Exam, StudentMark
from .services import annual_report, dashboard_statistics, exam_statistics, student_academic_record, student_marks_matrix


def current_scope(*, school=None):
    from core.academic_context import resolve_academic_context

    context = resolve_academic_context(school=school, persist=False)
    return context.year, context.semester


def selected_scope(request, *, access_scope=None):
    from student_support.services import support_access_scope

    access_scope = access_scope or support_access_scope(request.user)
    current_year, _ = current_scope(school=access_scope.school)
    requested_year_id = request.GET.get("academic_year")
    if requested_year_id:
        year = AcademicYear.objects.filter(
            pk=requested_year_id,
            school=access_scope.school,
        ).first()
    else:
        year = current_year
    semester_id = request.GET.get("semester")
    if not semester_id and year:
        default_semester = year.semesters.filter(is_current=True).first() or year.semesters.order_by("code").first()
        semester_id = str(default_semester.pk) if default_semester else ""
    semester = Semester.objects.filter(pk=semester_id, academic_year=year).first() if semester_id and year else None
    return {
        "access_scope": access_scope,
        "school": access_scope.school,
        "branch": access_scope.branch,
        "year": year,
        "semester": semester,
        "year_id": str(year.pk) if year else "",
        "semester_id": str(semester.pk) if semester else "",
        "grade_id": request.GET.get("grade", ""),
        "section_id": request.GET.get("section", ""),
        "subject_id": request.GET.get("subject", ""),
        "teacher_id": request.GET.get("teacher", ""),
        "student_id": request.GET.get("student", ""),
        "view_by": request.GET.get("view_by", "subject"),
    }


def scope_filter_context(scope):
    year = scope["year"]
    school = scope["school"]
    branch = scope["branch"]
    grade_id = scope["grade_id"]
    sections = Section.objects.filter(
        academic_year__school=school,
        branch__school=school,
        is_active=True,
    ).select_related("grade", "academic_year")
    grades = Grade.objects.filter(school=school, is_active=True)
    subjects = Subject.objects.filter(academic_year__school=school, is_active=True).select_related("grade")
    teachers = Teacher.objects.filter(school=school, is_active=True)
    if year:
        sections = sections.filter(academic_year=year)
        subjects = subjects.filter(academic_year=year)
    if branch is not None:
        sections = sections.filter(branch=branch)
        grades = grades.filter(sections__branch=branch)
        if year:
            grades = grades.filter(sections__academic_year=year)
        teacher_assignments = TeacherAssignment.objects.filter(section__branch=branch)
        if year:
            teacher_assignments = teacher_assignments.filter(academic_year=year)
        teachers = teachers.filter(pk__in=teacher_assignments.values("teacher_id"))
    if grade_id:
        sections = sections.filter(grade_id=grade_id)
        subjects = subjects.filter(grade_id=grade_id)
    else:
        subjects = subjects.none()
    students = Student.objects.none()
    if year and scope["section_id"]:
        selected_sections = sections.filter(pk=scope["section_id"])
        students = Student.objects.filter(
            enrollments__academic_year=year,
            enrollments__section__in=selected_sections,
            enrollments__status="active",
        ).distinct().order_by("full_name")
    return {
        "academic_years": AcademicYear.objects.filter(school=school).order_by("-start_date"),
        "semesters": year.semesters.all().order_by("code") if year else Semester.objects.none(),
        "grades": grades.distinct().order_by("order", "name"),
        "sections": sections.order_by("grade__order", "name"),
        "subjects": subjects.order_by("name"),
        "teachers": teachers.order_by("full_name"),
        "students": students,
        "filters": scope,
    }


def gradebook_rows(scope):
    year, semester = scope["year"], scope["semester"]
    section_id, subject_id = scope["section_id"], scope["subject_id"]
    if not all([year, semester, section_id, subject_id]):
        return [], {}, None
    sections = Section.objects.filter(
        pk=section_id,
        academic_year=year,
        branch__school=scope["school"],
        is_active=True,
    )
    if scope["branch"] is not None:
        sections = sections.filter(branch=scope["branch"])
    section = sections.select_related("grade").first()
    subject = Subject.objects.filter(
        pk=subject_id,
        academic_year=year,
        grade=section.grade if section else None,
        is_active=True,
    ).first()
    if not section or not subject:
        return [], {}, None
    assignment = TeacherAssignment.objects.filter(
        academic_year=year, section=section, subject=subject, is_active=True, teacher__is_active=True
    ).select_related("teacher", "section", "subject").first()
    exams = {
        item.exam_type: item
        for item in Exam.objects.filter(
            academic_year=year, semester=semester, section=section, subject=subject, is_active=True,
        ).select_related("teacher_assignment__teacher")
    }
    enrollments = Enrollment.objects.filter(
        academic_year=year, section=section, status="active"
    ).select_related("student").order_by("student__full_name")
    students = [item.student for item in enrollments]
    marks = defaultdict(dict)
    for item in StudentMark.objects.filter(
        exam_id__in=[exam.pk for exam in exams.values()], student__in=students
    ).select_related("exam"):
        marks[item.student_id][item.exam.exam_type] = item
    rows = []
    for student in students:
        cells = []
        total = Decimal("0.00")
        for exam_type, label in Exam.EXAM_TYPES:
            exam = exams.get(exam_type)
            mark = marks[student.pk].get(exam_type)
            value = Decimal(mark.mark) if mark else None
            if value is not None:
                total += value
            cells.append({"type": exam_type, "label": label, "exam": exam, "mark": mark, "value": value})
        rows.append({"student": student, "cells": cells, "total": total})
    return rows, exams, assignment


def selected_student_mark_groups(scope):
    """Marks for one manager-selected student, grouped by subject or teacher."""
    year = scope["year"]
    section_id = scope["section_id"]
    student_id = scope["student_id"]
    if not (year and section_id and student_id):
        return None, []
    enrollments = Enrollment.objects.filter(
        academic_year=year,
        section_id=section_id,
        status="active",
    )
    if scope["branch"] is not None:
        enrollments = enrollments.filter(section__branch=scope["branch"])
    student = Student.objects.filter(
        pk=student_id,
        enrollments__in=enrollments,
    ).distinct().first()
    if student is None:
        return None, []
    marks = StudentMark.objects.filter(
        student=student,
        exam__academic_year=year,
        exam__section_id=section_id,
        exam__is_active=True,
    ).select_related("exam", "exam__subject", "exam__teacher_assignment__teacher").order_by(
        "exam__subject__name", "exam__exam_date", "exam__name"
    )
    if scope["semester"]:
        marks = marks.filter(exam__semester=scope["semester"])
    if scope["subject_id"]:
        marks = marks.filter(exam__subject_id=scope["subject_id"])
    grouped = {}
    group_by_teacher = scope["view_by"] == "teacher"
    for mark in marks:
        teacher = mark.exam.teacher_assignment.teacher if mark.exam.teacher_assignment_id else None
        key = (teacher.pk if teacher else 0) if group_by_teacher else mark.exam.subject_id
        label = teacher.full_name if group_by_teacher and teacher else ("غير محدد" if group_by_teacher else mark.exam.subject.name)
        group = grouped.setdefault(key, {"label": label, "marks": []})
        group["marks"].append(mark)
    return student, list(grouped.values())


def build_gradebook_context(request):
    scope = selected_scope(request)
    rows, exams, assignment = gradebook_rows(scope)
    context = scope_filter_context(scope)
    selected_student, student_mark_groups = selected_student_mark_groups(scope)
    analytics = build_exam_dashboard_context(request, access_scope=scope["access_scope"])
    context.update({
        "rows": rows,
        "assessment_exams": exams,
        "assignment": assignment,
        "pending_count": _filtered_exams(scope).filter(status="submitted").count(),
        "scope_complete": bool(rows or all([scope["year"], scope["semester"], scope["section_id"], scope["subject_id"]])),
        "selected_student": selected_student,
        "student_mark_groups": student_mark_groups,
        "student_matrix": (
            student_marks_matrix(selected_student, scope["year"], branch=scope["branch"])
            if selected_student else None
        ),
        "student_view_mode": request.GET.get("student_view", "subject"),
        "selected_exam_key": request.GET.get("exam", ""),
        "analytics_stats": analytics["stats"],
        "analytics_exams": analytics["recent_exams"],
        "teacher_results": analytics["teacher_results"],
        "recent_marks": build_mark_list_queryset().filter(
            exam__in=_filtered_exams(scope),
            exam__status__in=["approved", "published", "closed"],
        ).order_by("-exam__exam_date", "student__full_name")[:100],
    })
    return context


def _filtered_exams(scope):
    exams = Exam.objects.select_related(
        "academic_year", "semester", "grade", "section", "subject", "teacher_assignment__teacher"
    ).filter(academic_year__school=scope["school"])
    if scope["branch"] is not None:
        exams = exams.filter(section__branch=scope["branch"])
    else:
        exams = exams.filter(Q(section__isnull=True) | Q(section__branch__school=scope["school"]))
    if scope["year"]:
        exams = exams.filter(academic_year=scope["year"])
    if scope["semester"]:
        exams = exams.filter(semester=scope["semester"])
    for key in ("grade", "section", "subject"):
        value = scope[f"{key}_id"]
        if value:
            exams = exams.filter(**{f"{key}_id": value})
    return exams


def build_exam_definitions_context(request, *, access_scope=None):
    scope = selected_scope(request, access_scope=access_scope)
    context = scope_filter_context(scope)
    context["exams"] = _filtered_exams(scope).order_by("grade__order", "section__name", "subject__name", "exam_type")
    return context


def build_exam_dashboard_context(request, *, access_scope=None):
    scope = selected_scope(request, access_scope=access_scope)
    exams = _filtered_exams(scope).filter(status__in=["approved", "published", "closed"], is_active=True)
    if scope["teacher_id"]:
        exams = exams.filter(teacher_assignment__teacher_id=scope["teacher_id"])
    exams = exams.order_by("-exam_date", "name")
    stats = dashboard_statistics(exams)
    recent_exams = list(exams[:30])
    for exam in recent_exams:
        exam.analytics = exam_statistics(exam)
    normalized = ExpressionWrapper(
        F("mark") * Value(Decimal("100.00")) / F("exam__max_mark"),
        output_field=DecimalField(max_digits=7, decimal_places=2),
    )
    teacher_results = list(
        StudentMark.objects.filter(exam__in=exams).exclude(exam__teacher_assignment=None)
        .annotate(normalized=normalized)
        .values(
            "exam__teacher_assignment__teacher_id", "exam__teacher_assignment__teacher__full_name",
            "exam__subject__name", "exam__section__name", "exam__grade__name",
        )
        .annotate(average=Avg("normalized"), results=Count("id"))
        .order_by("-average")
    )
    from academics.grade_names import class_display_name
    for row in teacher_results:
        row["class_label"] = class_display_name(
            row.get("exam__grade__name", ""), row.get("exam__section__name", "")
        )
        subject_name = row.get("exam__subject__name", "")
        row["opal_subject_color"] = canonical_subject_color(subject_name)
    context = scope_filter_context(scope)
    context.update({"stats": stats, "recent_exams": recent_exams, "teacher_results": teacher_results})
    return context


def build_scope_options_payload(*, access_scope, year_id=None, grade_id=None, section_id=None, subject_id=None):
    year = AcademicYear.objects.filter(
        pk=year_id,
        school=access_scope.school,
    ).first() if year_id else None
    semesters = year.semesters.order_by("code") if year else Semester.objects.none()
    grade = Grade.objects.filter(
        pk=grade_id,
        school=access_scope.school,
        is_active=True,
    ).first() if grade_id else None
    sections = Section.objects.filter(
        academic_year=year,
        grade=grade,
        branch__school=access_scope.school,
        is_active=True,
    ) if year and grade else Section.objects.none()
    if access_scope.branch is not None:
        sections = sections.filter(branch=access_scope.branch)
    sections = sections.order_by("name")
    subjects = Subject.objects.filter(
        academic_year=year,
        grade=grade,
        is_active=True,
    ).order_by("name") if year and grade else Subject.objects.none()
    assignment = None
    if year and section_id and subject_id:
        assignments = TeacherAssignment.objects.filter(
            academic_year=year,
            section__in=sections,
            subject__in=subjects,
            section_id=section_id,
            subject_id=subject_id,
            is_active=True,
            teacher__is_active=True,
        )
        assignment = assignments.select_related("teacher").first()
    return {
        "semesters": [{"id": item.pk, "label": item.get_code_display(), "current": item.is_current} for item in semesters],
        "sections": [{"id": item.pk, "label": str(item)} for item in sections],
        "subjects": [{"id": item.pk, "label": item.name} for item in subjects],
        "teacher": {"id": assignment.teacher_id, "name": assignment.teacher.full_name} if assignment else None,
    }


def build_mark_list_queryset():
    return StudentMark.objects.select_related("student", "exam", "exam__subject", "exam__section").all()


def build_exam_detail_context(exam):
    analytics = exam_statistics(exam)
    return {"exam": exam, "marks": analytics.pop("marks"), "stats": analytics}


def build_student_record_context(student, *, published_only=False, school=None, branch=None):
    return {
        "student": student,
        "record": student_academic_record(
            student,
            published_only=published_only,
            school=school,
            branch=branch,
        ),
    }


def resolve_report_year(student, year_id=None, *, school=None, branch=None):
    enrollments = student.enrollments.select_related("academic_year", "section__branch")
    if school is not None:
        enrollments = enrollments.filter(academic_year__school=school)
    if branch is not None:
        enrollments = enrollments.filter(section__branch=branch)
    if year_id:
        enrollment = enrollments.filter(academic_year_id=year_id).order_by("-pk").first()
        if enrollment is None:
            return None
        if school is not None and enrollment.academic_year.school_id != school.pk:
            return None
        return enrollment.academic_year
    enrollment = enrollments.order_by("-academic_year__start_date", "-pk").first()
    if enrollment:
        return enrollment.academic_year
    if school is not None or branch is not None:
        return None
    return AcademicYear.objects.filter(is_current=True, is_closed=False).first()


def build_student_report_card_context(student, *, year_id=None, school=None, branch=None):
    academic_year = resolve_report_year(
        student,
        year_id,
        school=school,
        branch=branch,
    )
    report = (
        annual_report(student=student, academic_year=academic_year, branch=branch)
        if academic_year else None
    )
    return {"student": student, "report": report}


__all__ = [
    "build_exam_dashboard_context", "build_exam_definitions_context", "build_exam_detail_context",
    "build_gradebook_context", "build_mark_list_queryset", "build_mark_rows",
    "build_scope_options_payload", "build_student_record_context", "build_student_report_card_context",
    "resolve_mark_entry_scope", "resolve_report_year", "save_exam_marks",
]
