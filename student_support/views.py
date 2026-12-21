from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from enterprise_ops.permissions import management_required
from enterprise_ops.services import audit, notify
from students.profile_access import build_scoped_student_profile

from .forms import (
    DataQualityReviewForm,
    InterventionLogForm,
    SupportCaseCreateForm,
    SupportCaseUpdateForm,
    SupportTaskCreateForm,
    SupportTaskUpdateForm,
)
from .models import DataQualityIssue, InterventionLog, SupportCase, SupportTask
from .services import (
    can_manage_financial_support,
    can_view_private_case_notes,
    case_notification_link,
    case_queryset_for_scope,
    quality_issue_queryset_for_scope,
    record_case_event,
    scan_data_quality_issues,
    student_placement_snapshot,
    support_access_scope,
    visible_students_for_scope,
)


OPEN_CASE_STATUSES = (SupportCase.Status.OPEN, SupportCase.Status.IN_PROGRESS)
OPEN_TASK_STATUSES = (SupportTask.Status.OPEN, SupportTask.Status.IN_PROGRESS)
ALERT_REASON = {
    "missing_enrollment": SupportCase.Reason.DATA_QUALITY,
    "missing_guardian": SupportCase.Reason.FAMILY,
    "fee_balance": SupportCase.Reason.FINANCIAL,
    "low_attendance": SupportCase.Reason.ATTENDANCE,
    "low_academic_performance": SupportCase.Reason.ACADEMIC,
    "openemis_id_missing": SupportCase.Reason.DATA_QUALITY,
}


def _scope_and_cases(user):
    scope = support_access_scope(user)
    return scope, case_queryset_for_scope(scope)


def _positive_int(value):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _render_case_create(request, scope, *, source=SupportCase.Source.MANUAL, source_key="", initial=None, fixed_student=None, origin=""):
    defaults = {
        "priority": SupportCase.Priority.NORMAL,
        "due_date": timezone.localdate() + timedelta(days=7),
        "assigned_to": request.user.pk,
        "initial_action": "مراجعة الحالة وتحديد الخطوة التالية مع الطالب أو الفريق المعني.",
    }
    defaults.update(initial or {})
    form = SupportCaseCreateForm(request.POST or None, scope=scope, initial=defaults)
    if fixed_student is not None:
        form.fields["student"].initial = fixed_student
        form.fields["student"].disabled = True

    if request.method == "POST" and form.is_valid():
        student = fixed_student or form.cleaned_data["student"]
        if source_key:
            existing = case_queryset_for_scope(scope).filter(
                student=student, source_key=source_key
            ).exclude(status=SupportCase.Status.CLOSED).first()
            if existing:
                messages.info(request, "توجد متابعة مفتوحة مرتبطة بهذا التنبيه أو البلاغ.")
                return redirect("student_support:case_detail", pk=existing.pk)
        placement = student_placement_snapshot(student, scope.school)
        if not scope.is_schoolwide and (
            placement["branch"] is None or placement["branch"].pk != scope.branch.pk
        ):
            raise PermissionDenied("لا يمكن إنشاء متابعة لطالب خارج الفرع المصرح به.")
        reason = form.cleaned_data["reason"]
        if reason == SupportCase.Reason.FINANCIAL and not can_manage_financial_support(request.user):
            raise PermissionDenied("المتابعة المالية متاحة للمحاسب وإدارة المدرسة المخولة فقط.")

        try:
            with transaction.atomic():
                case = SupportCase.objects.create(
                    school=scope.school,
                    branch=placement["branch"],
                    academic_year=placement["academic_year"],
                    student=student,
                    source=source,
                    source_key=source_key,
                    title=form.cleaned_data["title"],
                    reason=reason,
                    summary=form.cleaned_data["summary"],
                    private_notes=form.cleaned_data.get("private_notes", ""),
                    status=SupportCase.Status.OPEN,
                    priority=form.cleaned_data["priority"],
                    due_date=form.cleaned_data["due_date"],
                    assigned_to=form.cleaned_data["assigned_to"],
                    created_by=request.user,
                )
                task = SupportTask.objects.create(
                    case=case,
                    title=f"المتابعة الأولى: {case.title}"[:180],
                    action=form.cleaned_data["initial_action"],
                    priority=case.priority,
                    due_date=case.due_date,
                    assigned_to=case.assigned_to,
                    created_by=request.user,
                )
                record_case_event(case, request.user, "created", "إنشاء حالة متابعة ومهمة أولى.")
                record_case_event(case, request.user, "task_created", f"إنشاء المهمة #{task.pk} وإسنادها.")
                if case.assigned_to_id and case.assigned_to_id != request.user.pk:
                    notify(
                        case.assigned_to,
                        f"متابعة طالب جديدة #{case.pk}",
                        f"أُسندت إليك متابعة للطالب {student.full_name}: {case.title}.",
                        "warning" if case.priority in {SupportCase.Priority.HIGH, SupportCase.Priority.URGENT} else "info",
                        case_notification_link(case),
                        event_key=f"student-support-case:{case.pk}:assigned:{case.assigned_to_id}",
                    )
        except IntegrityError:
            existing = case_queryset_for_scope(scope).filter(
                student=student, source_key=source_key
            ).exclude(status=SupportCase.Status.CLOSED).first() if source_key else None
            if existing:
                messages.info(request, "توجد متابعة مفتوحة مرتبطة بهذا التنبيه أو البلاغ.")
                return redirect("student_support:case_detail", pk=existing.pk)
            raise

        audit(request, "create", "student_support.SupportCase", case.pk, f"إنشاء متابعة للطالب #{student.pk} من المصدر {source or 'manual'}")
        messages.success(request, "تم إنشاء الحالة وإسناد المهمة الأولى للموظف المحدد.")
        return redirect("student_support:case_detail", pk=case.pk)

    return render(request, "student_support/case_form.html", {
        "form": form,
        "source_label": dict(SupportCase.Source.choices).get(source, "إدخال يدوي"),
        "origin": origin,
        "fixed_student": fixed_student,
    })


@login_required
@management_required
def case_list(request):
    scope, cases = _scope_and_cases(request.user)
    today = timezone.localdate()
    mode = (request.GET.get("view") or "open").strip()
    if mode == "overdue":
        cases = cases.filter(status__in=OPEN_CASE_STATUSES, due_date__lt=today)
    elif mode == "closed":
        cases = cases.filter(status=SupportCase.Status.CLOSED)
    elif mode == "all":
        pass
    else:
        mode = "open"
        cases = cases.filter(status__in=OPEN_CASE_STATUSES)
    status_filter = (request.GET.get("status") or "").strip()
    if status_filter in SupportCase.Status.values:
        cases = cases.filter(status=status_filter)
    reason_filter = (request.GET.get("reason") or "").strip()
    if reason_filter in SupportCase.Reason.values and (
        reason_filter != SupportCase.Reason.FINANCIAL or can_manage_financial_support(request.user)
    ):
        cases = cases.filter(reason=reason_filter)
    query = (request.GET.get("q") or "").strip()[:100]
    if query:
        cases = cases.filter(Q(student__full_name__icontains=query) | Q(title__icontains=query))
    base = case_queryset_for_scope(scope)
    counts = {
        "open": base.filter(status__in=OPEN_CASE_STATUSES).count(),
        "overdue": base.filter(status__in=OPEN_CASE_STATUSES, due_date__lt=today).count(),
        "closed": base.filter(status=SupportCase.Status.CLOSED).count(),
    }
    return render(request, "student_support/case_list.html", {
        "cases": cases.select_related("student", "branch", "academic_year", "assigned_to").annotate(task_count=Count("tasks", distinct=True)),
        "mode": mode,
        "status_filter": status_filter,
        "reason_filter": reason_filter,
        "query": query,
        "counts": counts,
        "status_choices": SupportCase.Status.choices,
        "reason_choices": [choice for choice in SupportCase.Reason.choices if choice[0] != SupportCase.Reason.FINANCIAL or can_manage_financial_support(request.user)],
        "can_manage_financial_support": can_manage_financial_support(request.user),
        "scope": scope,
    })


@login_required
@management_required
def case_create(request):
    scope = support_access_scope(request.user)
    initial = {}
    student_id = request.GET.get("student")
    if student_id:
        parsed_student_id = _positive_int(student_id)
        if parsed_student_id is None:
            raise Http404("رقم الطالب غير صحيح.")
        student = get_object_or_404(visible_students_for_scope(scope), pk=parsed_student_id)
        initial["student"] = student
    return _render_case_create(request, scope, initial=initial, origin="manual")


@login_required
@management_required
def case_create_from_alert(request, student_id, alert_key):
    scope = support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=student_id)
    reason = ALERT_REASON.get(alert_key)
    if reason is None:
        raise PermissionDenied("نوع التنبيه غير متاح للتحويل إلى متابعة.")
    if reason == SupportCase.Reason.FINANCIAL and not can_manage_financial_support(request.user):
        raise PermissionDenied("المتابعة المالية متاحة للمحاسب وإدارة المدرسة المخولة فقط.")

    profile = build_scoped_student_profile(student, scope, request.user)
    alert = next((row for row in profile.get("alerts", []) if row.get("key") == alert_key), None)
    if alert is None:
        messages.info(request, "لم يعد هذا التنبيه قائمًا؛ راجع بطاقة الطالب قبل فتح متابعة جديدة.")
        return redirect("students:student_360", pk=student.pk)
    summaries = {
        "fee_balance": "يوجد تنبيه مالي في سجل الطالب؛ راجع السجل المالي المعتمد دون نسخ مبالغ حساسة إلى ملاحظات المتابعة.",
    }
    alert_title = (
        "متابعة مالية للطالب"
        if alert_key == "fee_balance"
        else f"متابعة: {alert['text'][:145]}"
    )
    initial = {
        "student": student,
        "title": alert_title,
        "reason": reason,
        "summary": summaries.get(alert_key, alert["text"]),
        "priority": SupportCase.Priority.HIGH if alert.get("level") == "danger" else SupportCase.Priority.NORMAL,
    }
    return _render_case_create(
        request,
        scope,
        source=SupportCase.Source.ALERT,
        source_key=alert_key,
        initial=initial,
        fixed_student=student,
        origin="student-alert",
    )


@login_required
@management_required
def case_create_from_quality_issue(request, issue_id):
    scope = support_access_scope(request.user)
    issue = get_object_or_404(
        quality_issue_queryset_for_scope(scope).select_related("student", "branch"),
        pk=issue_id,
    )
    if issue.status not in {DataQualityIssue.Status.PENDING, DataQualityIssue.Status.CONFIRMED}:
        messages.info(request, "لا يمكن فتح حالة متابعة من اقتراح تمت معالجته أو استبعاده.")
        return redirect("student_support:data_quality_list")
    initial = {
        "student": issue.student,
        "title": f"مراجعة بيانات: {issue.get_issue_type_display()}",
        "reason": SupportCase.Reason.DATA_QUALITY,
        "summary": issue.evidence,
        "priority": SupportCase.Priority.NORMAL,
        "initial_action": "مراجعة المصدر يدويًا، ثم توثيق الإجراء في المسارات المعتمدة دون دمج أو حذف أو تعديل آلي.",
    }
    return _render_case_create(
        request,
        scope,
        source=SupportCase.Source.DATA_QUALITY,
        source_key=f"quality:{issue.pk}",
        initial=initial,
        fixed_student=issue.student,
        origin="data-quality",
    )


@login_required
@management_required
def case_detail(request, pk):
    scope, cases = _scope_and_cases(request.user)
    case = get_object_or_404(
        cases.select_related("student", "branch", "academic_year", "assigned_to", "created_by"),
        pk=pk,
    )
    private_access = can_view_private_case_notes(request.user, case)
    update_form = SupportCaseUpdateForm(
        scope=scope,
        can_view_private=private_access,
        initial={
            "status": case.status,
            "priority": case.priority,
            "due_date": case.due_date,
            "assigned_to": case.assigned_to_id,
            "outcome": case.outcome,
            "outcome_notes": case.outcome_notes,
            "private_notes": case.private_notes,
        },
    )
    task_form = SupportTaskCreateForm(
        scope=scope,
        initial={
            "priority": case.priority,
            "due_date": max(case.due_date, timezone.localdate()),
            "assigned_to": case.assigned_to_id or request.user.pk,
        },
    )
    intervention_form = InterventionLogForm(
        scope=scope,
        can_view_private=private_access,
        initial={"responsible": request.user.pk, "follow_up_date": timezone.localdate() + timedelta(days=7)},
    )
    return render(request, "student_support/case_detail.html", {
        "case": case,
        "tasks": case.tasks.select_related("assigned_to", "created_by").all(),
        "interventions": case.interventions.select_related("responsible", "created_by").all(),
        "events": case.audit_events.select_related("actor").all(),
        "update_form": update_form,
        "task_form": task_form,
        "intervention_form": intervention_form,
        "can_view_private_notes": private_access,
        "can_manage_financial_support": can_manage_financial_support(request.user),
        "scope": scope,
        "open_task_count": case.tasks.filter(status__in=OPEN_TASK_STATUSES).count(),
    })


@login_required
@management_required
@require_POST
def case_update(request, pk):
    scope, cases = _scope_and_cases(request.user)
    case = get_object_or_404(cases.select_related("assigned_to"), pk=pk)
    private_access = can_view_private_case_notes(request.user, case)
    form = SupportCaseUpdateForm(
        request.POST,
        scope=scope,
        can_view_private=private_access,
    )
    if form.is_valid():
        data = form.cleaned_data
        if data["status"] == SupportCase.Status.CLOSED and case.tasks.filter(status__in=OPEN_TASK_STATUSES).exists():
            form.add_error("status", "أكمل المهام المفتوحة أو ألغها بعد المراجعة قبل إغلاق الحالة.")
        else:
            old_assignee_id = case.assigned_to_id
            old_status = case.status
            case.status = data["status"]
            case.priority = data["priority"]
            case.due_date = data["due_date"]
            case.assigned_to = data["assigned_to"]
            if case.status == SupportCase.Status.CLOSED:
                case.outcome = data["outcome"]
                case.outcome_notes = data["outcome_notes"]
                case.closed_at = case.closed_at or timezone.now()
            else:
                if old_status == SupportCase.Status.CLOSED:
                    case.outcome = ""
                    case.outcome_notes = ""
                case.closed_at = None
            if private_access and "private_notes" in data:
                case.private_notes = data["private_notes"]
            case.save()
            if old_status != case.status:
                record_case_event(case, request.user, "status_changed", f"تغيير الحالة من {old_status} إلى {case.status}.")
            if old_assignee_id != case.assigned_to_id:
                record_case_event(case, request.user, "reassigned", "تغيير الموظف المسؤول.")
                if case.assigned_to_id and case.assigned_to_id != request.user.pk:
                    notify(
                        case.assigned_to,
                        f"أُسندت إليك متابعة طالب #{case.pk}",
                        f"تحديث مسؤوليتك عن الحالة: {case.title}.",
                        "warning" if case.priority in {SupportCase.Priority.HIGH, SupportCase.Priority.URGENT} else "info",
                        case_notification_link(case),
                        event_key=f"student-support-case:{case.pk}:assigned:{case.assigned_to_id}:{case.updated_at.isoformat()}",
                    )
            record_case_event(case, request.user, "updated", "تحديث أولوية أو موعد أو بيانات المتابعة.")
            audit(request, "update", "student_support.SupportCase", case.pk, f"تحديث حالة متابعة الطالب #{case.student_id}")
            messages.success(request, "تم حفظ تحديثات الحالة وتوثيقها في سجل التدقيق.")
            return redirect("student_support:case_detail", pk=case.pk)
    messages.error(request, "تحقق من حالة الإغلاق والمهام والنتيجة المطلوبة.")
    return render(request, "student_support/case_detail.html", {
        "case": case,
        "tasks": case.tasks.select_related("assigned_to", "created_by").all(),
        "interventions": case.interventions.select_related("responsible", "created_by").all(),
        "events": case.audit_events.select_related("actor").all(),
        "update_form": form,
        "task_form": SupportTaskCreateForm(scope=scope),
        "intervention_form": InterventionLogForm(scope=scope, can_view_private=private_access),
        "can_view_private_notes": private_access,
        "can_manage_financial_support": can_manage_financial_support(request.user),
        "scope": scope,
        "open_task_count": case.tasks.filter(status__in=OPEN_TASK_STATUSES).count(),
    })


@login_required
@management_required
@require_POST
def task_create(request, case_id):
    scope, cases = _scope_and_cases(request.user)
    case = get_object_or_404(cases, pk=case_id)
    if case.status == SupportCase.Status.CLOSED:
        messages.error(request, "لا يمكن إضافة مهمة إلى حالة مغلقة.")
        return redirect("student_support:case_detail", pk=case.pk)
    form = SupportTaskCreateForm(request.POST, scope=scope)
    if not form.is_valid():
        messages.error(request, "تعذر إضافة المهمة؛ تحقق من الموظف والإجراء وموعد الاستحقاق.")
        return redirect("student_support:case_detail", pk=case.pk)
    task = SupportTask.objects.create(
        case=case,
        title=form.cleaned_data["title"],
        action=form.cleaned_data["action"],
        priority=form.cleaned_data["priority"],
        due_date=form.cleaned_data["due_date"],
        assigned_to=form.cleaned_data["assigned_to"],
        created_by=request.user,
    )
    record_case_event(case, request.user, "task_created", f"إنشاء المهمة #{task.pk} وإسنادها.")
    if task.assigned_to_id and task.assigned_to_id != request.user.pk:
        notify(
            task.assigned_to,
            f"مهمة متابعة جديدة #{task.pk}",
            f"أُسندت إليك مهمة ضمن متابعة الطالب {case.student.full_name}: {task.title}.",
            "warning" if task.priority in {SupportCase.Priority.HIGH, SupportCase.Priority.URGENT} else "info",
            case_notification_link(case),
            event_key=f"student-support-task:{task.pk}:assigned:{task.assigned_to_id}",
        )
    audit(request, "create", "student_support.SupportTask", task.pk, f"إضافة مهمة للحالة #{case.pk}")
    messages.success(request, "تمت إضافة المهمة وتسجيلها في سجل الحالة.")
    return redirect("student_support:case_detail", pk=case.pk)


@login_required
@management_required
@require_POST
def task_update(request, pk):
    scope, cases = _scope_and_cases(request.user)
    task = get_object_or_404(
        SupportTask.objects.select_related("case"), case__in=cases, pk=pk
    )
    if task.status in {SupportTask.Status.COMPLETED, SupportTask.Status.CANCELLED}:
        messages.info(request, "المهمة المكتملة أو الملغاة محفوظة كسجل ولا يمكن تغييرها.")
        return redirect("student_support:case_detail", pk=task.case_id)
    form = SupportTaskUpdateForm(request.POST)
    if form.is_valid():
        previous = task.status
        task.status = form.cleaned_data["status"]
        task.outcome = form.cleaned_data["outcome"]
        task.completed_at = timezone.now() if task.status in {SupportTask.Status.COMPLETED, SupportTask.Status.CANCELLED} else None
        task.save()
        record_case_event(task.case, request.user, "task_updated", f"تحديث حالة المهمة #{task.pk} من {previous} إلى {task.status}.")
        audit(request, "update", "student_support.SupportTask", task.pk, f"تحديث مهمة الحالة #{task.case_id}")
        messages.success(request, "تم تحديث المهمة وحفظ النتيجة.")
    else:
        messages.error(request, "اكتب نتيجة التنفيذ أو سبب الإلغاء قبل تحديث المهمة.")
    return redirect("student_support:case_detail", pk=task.case_id)


@login_required
@management_required
@require_POST
def intervention_create(request, case_id):
    scope, cases = _scope_and_cases(request.user)
    case = get_object_or_404(cases, pk=case_id)
    if case.status == SupportCase.Status.CLOSED:
        messages.error(request, "لا يمكن إضافة تدخل جديد إلى حالة مغلقة.")
        return redirect("student_support:case_detail", pk=case.pk)
    private_access = can_view_private_case_notes(request.user, case)
    form = InterventionLogForm(request.POST, scope=scope, can_view_private=private_access)
    if not form.is_valid():
        messages.error(request, "تحقق من الإجراء المتفق عليه والموظف المسؤول وتاريخ المتابعة.")
        return redirect("student_support:case_detail", pk=case.pk)
    data = form.cleaned_data
    log = InterventionLog.objects.create(
        case=case,
        action=data["action"],
        method=data["method"],
        responsible=data["responsible"],
        follow_up_date=data["follow_up_date"],
        result=data["result"],
        private_notes=data.get("private_notes", ""),
        created_by=request.user,
    )
    record_case_event(case, request.user, "intervention_logged", f"تسجيل تدخل يدوي #{log.pk} ومتابعته بتاريخ {log.follow_up_date}.")
    audit(request, "create", "student_support.InterventionLog", log.pk, f"تسجيل تدخل للحالة #{case.pk}")
    messages.success(request, "تم توثيق الإجراء والموظف وتاريخ المتابعة والنتيجة. لم يُرسل أي شيء إلى ولي الأمر آليًا.")
    return redirect("student_support:case_detail", pk=case.pk)


@login_required
@management_required
def task_list(request):
    scope, cases = _scope_and_cases(request.user)
    tasks = SupportTask.objects.filter(case__in=cases).select_related(
        "case__student", "case__branch", "assigned_to"
    )
    mode = (request.GET.get("view") or "open").strip()
    if mode == "overdue":
        tasks = tasks.filter(status__in=OPEN_TASK_STATUSES, due_date__lt=timezone.localdate())
    elif mode == "all":
        pass
    else:
        mode = "open"
        tasks = tasks.filter(status__in=OPEN_TASK_STATUSES)
    if request.GET.get("mine") == "1":
        tasks = tasks.filter(assigned_to=request.user)
    return render(request, "student_support/task_list.html", {
        "tasks": tasks,
        "mode": mode,
        "mine_only": request.GET.get("mine") == "1",
        "scope": scope,
        "overdue_count": SupportTask.objects.filter(case__in=cases, status__in=OPEN_TASK_STATUSES, due_date__lt=timezone.localdate()).count(),
    })


@login_required
@management_required
def data_quality_list(request):
    scope = support_access_scope(request.user)
    issues = quality_issue_queryset_for_scope(scope).select_related(
        "student", "comparison_student", "branch", "academic_year", "reviewed_by"
    )
    status = (request.GET.get("status") or DataQualityIssue.Status.PENDING).strip()
    if status in DataQualityIssue.Status.values:
        issues = issues.filter(status=status)
    issue_type = (request.GET.get("type") or "").strip()
    if issue_type in DataQualityIssue.IssueType.values:
        issues = issues.filter(issue_type=issue_type)
    counts = {
        value: quality_issue_queryset_for_scope(scope).filter(status=value).count()
        for value, _label in DataQualityIssue.Status.choices
    }
    return render(request, "student_support/data_quality_list.html", {
        "issues": issues,
        "status_filter": status,
        "issue_type_filter": issue_type,
        "status_choices": DataQualityIssue.Status.choices,
        "issue_type_choices": DataQualityIssue.IssueType.choices,
        "counts": counts,
        "scope": scope,
    })


@login_required
@management_required
@require_POST
def data_quality_scan(request):
    scope = support_access_scope(request.user)
    result = scan_data_quality_issues(scope)
    audit(
        request,
        "view",
        "student_support.DataQualityIssue",
        description=f"فحص يدوي أنشأ {result['created']} اقتراحًا؛ لا تعديل آلي على سجلات الطلاب.",
    )
    messages.success(
        request,
        f"اكتمل الفحص اليدوي: {result['created']} اقتراح جديد و{result['existing']} اقتراح سبق تسجيله. لم تُعدّل أي بيانات طالب.",
    )
    return redirect("student_support:data_quality_list")


@login_required
@management_required
@require_POST
def data_quality_review(request, pk):
    scope = support_access_scope(request.user)
    issue = get_object_or_404(quality_issue_queryset_for_scope(scope), pk=pk)
    form = DataQualityReviewForm(request.POST)
    if form.is_valid():
        previous_status = issue.status
        issue.status = form.cleaned_data["status"]
        issue.review_notes = form.cleaned_data["review_notes"]
        issue.reviewed_by = request.user
        issue.reviewed_at = timezone.now()
        issue.save()
        audit(
            request,
            "update",
            "student_support.DataQualityIssue",
            issue.pk,
            f"مراجعة يدوية للسجل #{issue.student_id}: {previous_status} ← {issue.status}.",
        )
        messages.success(request, "تم حفظ قرار المراجعة البشرية فقط؛ لم يُحذف أو يُدمج أو يُصحح أي سجل طالب تلقائيًا.")
    else:
        messages.error(request, "اكتب قرارًا وسببًا واضحًا للمراجعة البشرية.")
    return redirect("student_support:data_quality_list")


@login_required
@management_required
def support_reports(request):
    scope, cases = _scope_and_cases(request.user)
    base = cases.select_related("branch", "academic_year")
    branches = scope.school.branches.order_by("name")
    if not scope.is_schoolwide:
        branches = branches.filter(pk=scope.branch.pk)
    years = scope.school.academic_years.order_by("-start_date", "name")
    selected_branch_id = _positive_int(request.GET.get("branch"))
    if selected_branch_id and branches.filter(pk=selected_branch_id).exists():
        selected_branch = str(selected_branch_id)
        base = base.filter(branch_id=selected_branch_id)
    else:
        selected_branch = ""
    selected_year_id = _positive_int(request.GET.get("year"))
    if selected_year_id and years.filter(pk=selected_year_id).exists():
        selected_year = str(selected_year_id)
        base = base.filter(academic_year_id=selected_year_id)
    else:
        selected_year = ""

    today = timezone.localdate()
    total = base.count()
    open_count = base.filter(status__in=OPEN_CASE_STATUSES).count()
    overdue_count = base.filter(status__in=OPEN_CASE_STATUSES, due_date__lt=today).count()
    closed_count = base.filter(status=SupportCase.Status.CLOSED).count()
    missing_outcome_count = base.filter(status=SupportCase.Status.CLOSED, outcome="").count()

    def dimension_rows(group_fields, label_builder):
        groups = base.values(*group_fields).annotate(
            total=Count("pk"),
            open_count=Count("pk", filter=Q(status__in=OPEN_CASE_STATUSES)),
            overdue_count=Count("pk", filter=Q(status__in=OPEN_CASE_STATUSES, due_date__lt=today)),
            closed_count=Count("pk", filter=Q(status=SupportCase.Status.CLOSED)),
        ).order_by(*group_fields)
        return [
            {
                "label": label_builder(row),
                "total": row["total"],
                "open": row["open_count"],
                "overdue": row["overdue_count"],
                "closed": row["closed_count"],
            }
            for row in groups
        ]

    def named_dimension(field_id, field_name, fallback):
        return dimension_rows(
            [field_id, field_name],
            lambda row: row[field_name] if row[field_id] is not None and row[field_name] else fallback,
        )

    reasons = dict(SupportCase.Reason.choices)
    statuses = dict(SupportCase.Status.choices)
    outcomes = dict(SupportCase.Outcome.choices)
    task_workload = SupportTask.objects.filter(case__in=base).values(
        "assigned_to_id", "assigned_to__first_name", "assigned_to__last_name", "assigned_to__username", "status"
    ).annotate(
        total=Count("pk"),
        overdue=Count("pk", filter=Q(status__in=OPEN_TASK_STATUSES, due_date__lt=today)),
    ).order_by("assigned_to__first_name", "assigned_to__last_name", "assigned_to__username", "status")
    workload_by_employee = {}
    for row in task_workload:
        if row["assigned_to_id"] is None:
            label = "غير مسندة"
        else:
            label = " ".join(filter(None, [row["assigned_to__first_name"], row["assigned_to__last_name"]])) or row["assigned_to__username"]
        item = workload_by_employee.setdefault(label, {"label": label, "total": 0, "open": 0, "overdue": 0, "completed": 0})
        item["total"] += row["total"]
        item["overdue"] += row["overdue"]
        if row["status"] in OPEN_TASK_STATUSES:
            item["open"] += row["total"]
        if row["status"] == SupportTask.Status.COMPLETED:
            item["completed"] += row["total"]

    return render(request, "student_support/reports.html", {
        "summary": {
            "total": total,
            "open": open_count,
            "overdue": overdue_count,
            "closed": closed_count,
            "missing_outcome": missing_outcome_count,
        },
        "by_branch": named_dimension("branch_id", "branch__name", "غير محدد"),
        "by_year": named_dimension("academic_year_id", "academic_year__name", "غير محدد"),
        "by_reason": dimension_rows(["reason"], lambda row: reasons.get(row["reason"], "غير محدد")),
        "by_status": dimension_rows(["status"], lambda row: statuses.get(row["status"], "غير محدد")),
        "by_outcome": dimension_rows(["outcome"], lambda row: outcomes.get(row["outcome"], "لم تسجل نتيجة")),
        "workload": list(workload_by_employee.values()),
        "branches": branches,
        "years": years,
        "selected_branch": selected_branch,
        "selected_year": selected_year,
        "scope": scope,
    })
