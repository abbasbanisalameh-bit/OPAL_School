from datetime import datetime, time
from decimal import Decimal

from django.db.models import Avg, Count, Sum
from django.utils import timezone

from academics.models import Enrollment
from accounting.models import StudentInvoice, StudentPayment
from admissions.financial_services import (
    fee_payments_for_student_scope,
    find_sibling_students,
    student_finance_snapshot,
)
from admissions.models import FeePaymentAllocation
from attendance_v2.analytics import build_student_attendance_snapshot
from documents.models import StudentIssuedDocument
from exams.models import StudentMark
from exams.services import semester_report
from exams.analytics import student_class_rank
from parent_portal.models import FamilyStudent
from timetable.models import TimetableEntry


def _as_aware_datetime(value):
    """Normalize date/datetime values so mixed activity rows can be sorted safely."""
    if value is None:
        return timezone.now()
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.combine(value, time.min)
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _build_student_timeline(enrollments, allocations, attendance_recent, marks, documents):
    rows = []

    for row in allocations[:20]:
        rows.append({
            "at": _as_aware_datetime(row.created_at),
            "kind": "payment",
            "icon": "cash-coin",
            "label": "دفعة مالية",
            "description": f"تم توزيع {row.amount:.2f} على حساب الطالب",
        })

    for row in attendance_recent[:20]:
        rows.append({
            "at": _as_aware_datetime(row.date),
            "kind": "attendance",
            "icon": "calendar-check",
            "label": "حضور",
            "description": f"تم تسجيل الحالة: {row.get_status_display()}",
        })

    for row in marks[:20]:
        rows.append({
            "at": _as_aware_datetime(row.created_at),
            "kind": "mark",
            "icon": "bar-chart",
            "label": "علامة جديدة",
            "description": f"{row.exam.subject}: {row.mark} من {row.exam.max_mark}",
        })

    for row in documents[:20]:
        rows.append({
            "at": _as_aware_datetime(row.created_at),
            "kind": "document",
            "icon": "file-earmark-text",
            "label": "وثيقة",
            "description": getattr(row.issued_document, "title", "تم إصدار وثيقة"),
        })

    for row in enrollments[:10]:
        rows.append({
            "at": _as_aware_datetime(getattr(row, "joined_at", None) or getattr(row, "created_at", None)),
            "kind": "academic",
            "icon": "mortarboard",
            "label": "تسجيل أكاديمي",
            "description": f"{row.academic_year} - {row.grade or '-'} / {row.section or '-'}",
        })

    rows.sort(key=lambda item: item["at"], reverse=True)
    return rows[:30]


def _build_academic_profile(student, *, school=None, branch=None):
    """Build the canonical academic enrollment view within the caller's tenant."""
    enrollments_qs = Enrollment.objects.filter(student=student)
    if school is not None:
        enrollments_qs = enrollments_qs.filter(academic_year__school=school)
    if branch is not None:
        enrollments_qs = enrollments_qs.filter(section__branch=branch)
    enrollments = list(
        enrollments_qs
        .select_related("academic_year", "grade", "section", "section__branch")
        .order_by("-academic_year__start_date", "-pk")
    )
    current_enrollment = next(
        (row for row in enrollments if row.status == "active"),
        enrollments[0] if enrollments else None,
    )
    return {
        "enrollments": enrollments,
        "current_enrollment": current_enrollment,
    }




def _build_family_profile(
    student,
    *,
    visible_student_ids=None,
    visible_family_ids=None,
    school=None,
):
    """Build family links and only identities visible in the caller's scope."""
    family_links = FamilyStudent.objects.filter(student=student, is_active=True)
    if school is not None:
        family_links = family_links.filter(family__school=school)
    if visible_family_ids is not None:
        family_links = family_links.filter(family_id__in=visible_family_ids)
    family_link = family_links.select_related("family", "family__user").first()
    family = family_link.family if family_link else None
    siblings_queryset = find_sibling_students(student).exclude(pk=student.pk)
    if visible_student_ids is not None:
        siblings_queryset = siblings_queryset.filter(pk__in=visible_student_ids)
    siblings = list(siblings_queryset)
    guardian_links_queryset = FamilyStudent.objects.filter(student=student, is_active=True)
    if school is not None:
        guardian_links_queryset = guardian_links_queryset.filter(family__school=school)
    if visible_family_ids is not None:
        guardian_links_queryset = guardian_links_queryset.filter(family_id__in=visible_family_ids)
    guardian_links = list(
        guardian_links_queryset.select_related("family").order_by("family__guardian_name")
    )
    return {
        "family_link": family_link,
        "family": family,
        "siblings": siblings,
        "guardian_links": guardian_links,
    }

def _build_finance_profile(student, *, academic_year=None, school=None, include_financial=True):
    """Build a school-scoped current-year financial summary when permitted."""
    if not include_financial:
        snapshot = {
            "total": Decimal("0.00"),
            "paid": Decimal("0.00"),
            "remaining": Decimal("0.00"),
            "status": "restricted",
        }
    else:
        if school is not None:
            if academic_year is not None and academic_year.school_id != school.pk:
                academic_year = None
            if academic_year is None:
                from core.academic_context import resolve_academic_context

                academic_year = resolve_academic_context(
                    school=school,
                    persist=False,
                ).year
            snapshot = (
                student_finance_snapshot(student, academic_year=academic_year)
                if academic_year is not None
                else {
                    "total": Decimal("0.00"),
                    "paid": Decimal("0.00"),
                    "remaining": Decimal("0.00"),
                    "status": "paid",
                }
            )
        else:
            snapshot = (
                student_finance_snapshot(student, academic_year=academic_year)
                if academic_year is not None
                else student_finance_snapshot(student)
            )
    total = snapshot["total"]
    paid = snapshot["paid"]
    remaining = snapshot["remaining"]
    status = snapshot["status"]
    return {
        "total": total,
        "paid": paid,
        "remaining": remaining,
        "status": status,
        "academic_year": academic_year,
        "status_label": {
            "paid": "مسدد بالكامل",
            "partial": "مسدد جزئيًا",
            "unpaid": "غير مسدد",
            "restricted": "غير متاح",
        }.get(status, status),
        "status_class": {
            "paid": "success",
            "partial": "warning",
            "unpaid": "danger",
        }.get(status, "secondary"),
        "payment_rate": round((float(paid) / float(total)) * 100, 1) if total and total > 0 else 0,
    }



def _build_attendance_profile(student, *, school=None, branch=None):
    """Build Student 360 attendance from in-scope registers and exceptions."""
    return build_student_attendance_snapshot(student, school=school, branch=branch)


def _build_documents_profile(student, *, school=None, branch=None):
    """Build the issued-document history inside the caller's school/branch."""
    documents_qs = StudentIssuedDocument.objects.filter(student=student)
    if school is not None:
        documents_qs = documents_qs.filter(issued_document__school=school)
    if branch is not None:
        documents_qs = documents_qs.filter(issued_document__branch=branch)
    documents = list(
        documents_qs
        .select_related("issued_document", "issued_document__template")
        .order_by("-created_at")[:100]
    )
    return {"documents": documents}


def _build_marks_profile(student, *, school=None, branch=None):
    """Build the canonical assessment summary inside the caller's scope."""
    marks_qs = StudentMark.objects.filter(student=student)
    if school is not None:
        marks_qs = marks_qs.filter(exam__academic_year__school=school)
    if branch is not None:
        marks_qs = marks_qs.filter(exam__section__branch=branch)
    marks_qs = marks_qs.select_related("exam", "exam__subject")
    summary = marks_qs.aggregate(count=Count("id"), average=Avg("mark"), total_marks=Sum("mark"))
    marks = list(marks_qs.order_by("-exam__exam_date", "exam__subject__name")[:100])
    percentages = [row.percentage for row in marks]
    percentage_average = round(sum(percentages) / len(percentages), 1) if percentages else 0
    return {
        "marks": marks,
        "summary": summary,
        "percentage_average": percentage_average,
    }



def _build_student_alerts_and_risk(
    student,
    *,
    current_enrollment,
    family,
    finance,
    attendance,
    marks_profile,
):
    """Build the canonical alerts and risk indicator used by Student 360."""
    total = finance["total"]
    remaining = finance["remaining"]
    attendance_total = attendance["total"]
    attendance_rate = attendance["rate"]
    marks = marks_profile["marks"]
    percentage_average = marks_profile["percentage_average"]

    alerts = []
    if not current_enrollment:
        alerts.append({"key": "missing_enrollment", "level": "danger", "text": "لا يوجد تسجيل أكاديمي حالي للطالب."})
    if not family:
        alerts.append({"key": "missing_guardian", "level": "warning", "text": "الطالب غير مرتبط بملف ولي أمر رسمي."})
    if remaining and remaining > 0:
        alerts.append({"key": "fee_balance", "level": "warning", "text": f"يوجد متبقٍ من رسوم السنة الحالية بقيمة {remaining:.2f}."})
    if attendance_total >= 5 and attendance_rate < 80:
        alerts.append({"key": "low_attendance", "level": "danger", "text": f"نسبة الحضور منخفضة ({attendance_rate}%)."})
    if marks and percentage_average < 60:
        alerts.append({"key": "low_academic_performance", "level": "danger", "text": f"متوسط التحصيل أقل من 60% ({percentage_average}%)."})
    if student.source == "openemis" and not student.national_id:
        alerts.append({"key": "openemis_id_missing", "level": "info", "text": "الرقم الوطني للطالب غير وارد من OpenEMIS."})

    risk_score = 0
    risk_score += 2 if not current_enrollment else 0
    risk_score += 1 if not family else 0
    risk_score += 2 if attendance_total >= 5 and attendance_rate < 80 else 0
    risk_score += 2 if marks and percentage_average < 60 else 0
    risk_score += 1 if remaining and total and float(remaining) / float(total) >= 0.5 else 0

    if risk_score >= 5:
        risk = {"label": "مرتفع", "class": "danger", "score": risk_score}
    elif risk_score >= 2:
        risk = {"label": "متوسط", "class": "warning", "score": risk_score}
    else:
        risk = {"label": "منخفض", "class": "success", "score": risk_score}

    return {"alerts": alerts, "risk": risk}


def _build_student_supporting_profile(
    student,
    *,
    current_enrollment,
    enrollments,
    attendance_profile,
    marks_profile,
    documents_profile,
    family,
    school=None,
    branch=None,
    include_financial=True,
):
    """Build the remaining operational records used by Student 360."""
    if include_financial:
        invoices_qs = StudentInvoice.objects.filter(student=student)
        payments_qs = StudentPayment.objects.filter(invoice__student=student, status="posted")
        # Branch authorization determines which student can be opened; financial
        # ledgers are school/year-owned and have no branch foreign key. Keep the
        # full in-school history for an authorized student, matching accounting
        # invoice statements rather than silently dropping older school years.
        valid_fee_payments = fee_payments_for_student_scope(
            [student.pk],
            school=school,
        )
        allocations_qs = FeePaymentAllocation.objects.filter(
            student=student,
            fee_payment__in=valid_fee_payments,
        )
        if school is not None:
            invoices_qs = invoices_qs.filter(academic_year__school=school)
            payments_qs = payments_qs.filter(invoice__academic_year__school=school)
        invoices = list(
            invoices_qs
            .exclude(carry_forward_record__source_invoices__isnull=False)
            .distinct()
            .select_related("fee_category", "academic_year")
            .prefetch_related("payments")
            .order_by("-due_date", "-id")
        )
        payments = list(
            payments_qs
            .select_related("invoice", "invoice__fee_category")
            .order_by("-payment_date", "-id")[:100]
        )
        allocations = list(
            allocations_qs
            .select_related("fee_payment", "fee_payment__created_by")
            .order_by("-created_at")[:100]
        )
    else:
        invoices = []
        payments = []
        allocations = []

    timetable = []
    if current_enrollment and current_enrollment.section_id:
        timetable = list(
            TimetableEntry.objects.filter(
                section=current_enrollment.section,
                academic_year=current_enrollment.academic_year,
                is_active=True,
            )
            .select_related("subject", "teacher", "time_slot", "section__grade")
            .order_by("day", "time_slot__order")
        )

    completeness_fields = [
        student.phone,
        student.address,
        student.guardian_name,
        student.gender,
        student.blood_type,
        student.enrollment_date,
        current_enrollment,
        family,
    ]
    data_completeness = round(
        (sum(bool(value) for value in completeness_fields) / len(completeness_fields)) * 100
    )

    activity_timeline = _build_student_timeline(
        enrollments,
        allocations,
        attendance_profile["recent"],
        marks_profile["marks"],
        documents_profile["documents"],
    )
    from timetable.workflow import build_horizontal_schedule_matrix

    return {
        "invoices": invoices,
        "payments": payments,
        "allocations": allocations,
        "timetable": timetable,
        "timetable_matrix": build_horizontal_schedule_matrix(
            timetable,
            school=current_enrollment.academic_year.school if current_enrollment else None,
        ),
        "data_completeness": data_completeness,
        "activity_timeline": activity_timeline,
    }

def _assemble_student_360_context(
    student,
    *,
    academic_profile,
    family_profile,
    invoices,
    payments,
    allocations,
    finance,
    attendance,
    marks_profile,
    documents_profile,
    timetable,
    timetable_matrix,
    alert_profile,
    data_completeness,
    activity_timeline,
):
    """Assemble the canonical Student 360 payload, including its timetable matrix."""
    return {
        "student": student,
        "enrollments": academic_profile["enrollments"],
        "current_enrollment": academic_profile["current_enrollment"],
        "family": family_profile["family"],
        "family_link": family_profile["family_link"],
        "siblings": family_profile["siblings"],
        "guardian_links": family_profile["guardian_links"],
        "invoices": invoices,
        "payments": payments,
        "allocations": allocations,
        "finance": finance,
        "attendance_recent": attendance["recent"],
        "attendance_counts": attendance["counts"],
        "attendance_total": attendance["total"],
        "attendance_rate": attendance["rate"],
        "absent_count": attendance["absent_count"],
        "departed_count": attendance["departed_count"],
        "marks": marks_profile["marks"],
        "mark_summary": marks_profile["summary"],
        "percentage_average": marks_profile["percentage_average"],
        "documents": documents_profile["documents"],
        "timetable": timetable,
        "timetable_matrix": timetable_matrix,
        "alerts": alert_profile["alerts"],
        "risk": alert_profile["risk"],
        "data_completeness": data_completeness,
        "activity_timeline": activity_timeline,
    }


def build_student_360_context(
    student,
    *,
    visible_student_ids=None,
    visible_family_ids=None,
    school=None,
    branch=None,
    include_financial=True,
):
    academic_profile = _build_academic_profile(
        student,
        school=school,
        branch=branch,
    )
    current_enrollment = academic_profile["current_enrollment"]
    financial_year = current_enrollment.academic_year if current_enrollment else None
    if financial_year is None and school is not None:
        from core.academic_context import resolve_academic_context

        financial_year = resolve_academic_context(school=school, persist=False).year

    family_profile = _build_family_profile(
        student,
        visible_student_ids=visible_student_ids,
        visible_family_ids=visible_family_ids,
        school=school,
    )
    family = family_profile["family"]

    attendance = _build_attendance_profile(student, school=school, branch=branch)
    marks_profile = _build_marks_profile(student, school=school, branch=branch)
    marks_reports = {"first": None, "second": None}
    if current_enrollment and current_enrollment.academic_year:
        current_enrollment.academic_year.ensure_semesters()
        for semester in current_enrollment.academic_year.semesters.all():
            if semester.code in marks_reports:
                marks_reports[semester.code] = semester_report(
                    student=student,
                    academic_year=current_enrollment.academic_year,
                    semester=semester,
                    branch=branch,
                )
    documents_profile = _build_documents_profile(
        student,
        school=school,
        branch=branch,
    )
    finance = _build_finance_profile(
        student,
        academic_year=financial_year,
        school=school,
        include_financial=include_financial,
    )

    supporting_profile = _build_student_supporting_profile(
        student,
        current_enrollment=current_enrollment,
        enrollments=academic_profile["enrollments"],
        attendance_profile=attendance,
        marks_profile=marks_profile,
        documents_profile=documents_profile,
        family=family,
        school=school,
        branch=branch,
        include_financial=include_financial,
    )

    alert_profile = _build_student_alerts_and_risk(
        student,
        current_enrollment=current_enrollment,
        family=family,
        finance=finance,
        attendance=attendance,
        marks_profile=marks_profile,
    )

    context = _assemble_student_360_context(
        student,
        academic_profile=academic_profile,
        family_profile=family_profile,
        invoices=supporting_profile["invoices"],
        payments=supporting_profile["payments"],
        allocations=supporting_profile["allocations"],
        finance=finance,
        attendance=attendance,
        marks_profile=marks_profile,
        documents_profile=documents_profile,
        timetable=supporting_profile["timetable"],
        timetable_matrix=supporting_profile["timetable_matrix"],
        alert_profile=alert_profile,
        data_completeness=supporting_profile["data_completeness"],
        activity_timeline=supporting_profile["activity_timeline"],
    )
    # Keep the canonical 27-key assembler contract stable while exposing
    # presentation-only semester reports to the Student 360 template.
    context["marks_reports"] = marks_reports
    if include_financial and (school is None or financial_year is not None):
        from accounting.previous_debt_services import student_previous_debt_snapshot

        context["previous_debt"] = student_previous_debt_snapshot(
            student,
            academic_year=financial_year,
            school=school,
        )
    else:
        context["previous_debt"] = {
            "student": student,
            "current_year": financial_year,
            "has_debt": False,
            "total": Decimal("0.00"),
            "rows": [],
            "years_text": "",
        }
    context["finance"]["previous_remaining"] = context["previous_debt"]["total"]
    context["finance"]["combined_remaining"] = (
        context["finance"]["remaining"] + context["previous_debt"]["total"]
    )
    current_year = financial_year
    context["student_rank"] = student_class_rank(
        student,
        school=school,
        branch=branch,
    )
    registrations = student.registrations.filter(academic_year=current_year) if current_year else None
    if registrations is not None and school is not None:
        registrations = registrations.filter(school=school)
    if registrations is not None and branch is not None:
        registrations = registrations.filter(branch=branch)
    context["current_registration"] = (
        registrations.order_by("-created_at", "-pk").first()
        if registrations is not None else None
    )
    context["current_invoices"] = [
        invoice
        for invoice in supporting_profile["invoices"]
        if current_year is not None and invoice.academic_year_id == current_year.pk
    ]
    context["previous_invoices"] = [
        invoice
        for invoice in supporting_profile["invoices"]
        if current_year is not None
        and invoice.academic_year_id
        and invoice.academic_year.start_date < current_year.start_date
    ]
    return context
