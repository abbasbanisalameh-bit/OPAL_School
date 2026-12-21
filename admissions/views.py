import logging
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from enterprise_ops.permissions import management_required
from django.shortcuts import render, redirect, get_object_or_404
from django.http import Http404, JsonResponse
from django.db.models import Q
import json
import uuid
from .models import StudentRegistration, GradeFee, TransportRoute
from .forms import DirectStudentRegistrationForm
from .services import (
    get_registration_settings, calculate_registration_totals,
    current_academic_year, find_existing_siblings,
    sibling_discount_used_registration,
)
from .workflow import create_student_registration
from .financial_services import (
    fee_payments_for_student_scope, search_students, find_sibling_students,
    student_separated_finance_snapshot, students_current_year_finance_snapshots,
    create_siblings_fee_payment,
    build_family_payment_preview, safe_delete_fee_payment, safe_delete_registration_payment,
)
from core.finance_constants import ACTIVE_PAYMENT_METHOD_CHOICES
from enterprise_ops.services import audit
from django.core.exceptions import ValidationError
from django.views.decorators.http import require_POST
from student_support.services import (
    can_manage_financial_support,
    financial_support_access_scope,
    support_access_scope,
    visible_students_for_scope,
)
from parent_portal.access import family_has_out_of_scope_children
from parent_portal.models import Family, FamilyStudent
from core.identifiers import normalize_phone
from core.identifiers import normalize_identifier
from accounting.models import Receipt
from accounting.previous_debt_services import (
    create_previous_debt_payment,
    previous_debt_receipt_breakdown,
    student_previous_debt_snapshot,
)


logger = logging.getLogger(__name__)


def _financial_scope_and_students(user):
    scope = financial_support_access_scope(user)
    return scope, visible_students_for_scope(scope)


def _fee_payments_in_scope(scope, visible_students, *, include_deleted=False):
    student_ids = visible_students.values_list("pk", flat=True)
    return fee_payments_for_student_scope(
        student_ids,
        include_deleted=include_deleted,
        school=scope.school,
    )


def _visible_student_or_404(visible_students, student_id):
    try:
        student_id = int(student_id)
    except (TypeError, ValueError):
        raise Http404
    return get_object_or_404(visible_students, pk=student_id)


def _has_out_of_scope_family_children(student_ids, scope, visible_students):
    family_links = FamilyStudent.objects.filter(
        student_id__in=student_ids,
        is_active=True,
    ).select_related("family")
    return any(
        family_has_out_of_scope_children(
            link.family,
            scope,
            visible_students=visible_students,
        )
        for link in family_links
    )


def can_manage_registration(user):
    return user.is_superuser or user.is_staff


@management_required
def admission_list(request):
    scope = support_access_scope(request.user)
    registrations = StudentRegistration.objects.filter(school=scope.school)
    if not scope.is_schoolwide:
        registrations = registrations.filter(
            Q(branch=scope.branch) | Q(section__branch=scope.branch)
        )
    registrations = registrations.select_related("student", "grade", "section", "receipt")
    return render(request, "admissions/admission_list.html", {
        "registrations": registrations,
        "scope": scope,
    })



@management_required
def direct_registration(request):
    scope = support_access_scope(request.user)
    school = scope.school
    branch = None if scope.is_schoolwide else scope.branch
    visible_siblings = visible_students_for_scope(scope)
    academic_year = current_academic_year(school)
    if academic_year is None:
        messages.error(request, "لا يوجد عام دراسي مفتوح ومفعّل. فعّل العام من شاشة الأعوام قبل تسجيل الطلاب.")
    if request.method == "POST":
        form = DirectStudentRegistrationForm(
            request.POST,
            request.FILES,
            school=school,
            academic_year=academic_year,
            branch=branch,
            sibling_students=visible_siblings,
        )
        form.fields["transport_route"].queryset = TransportRoute.objects.filter(
            school=school,
            is_active=True,
        )
        if form.is_valid():
            try:
                registration = create_student_registration(form, request.user)
            except ValidationError as exc:
                form.add_error(None, exc.messages[0] if exc.messages else str(exc))
            else:
                password = getattr(registration, "parent_initial_password", "")
                if password:
                    request.session[f"parent_credentials_{registration.pk}"] = {
                        "username": getattr(registration, "parent_initial_username", ""),
                        "password": password,
                    }
                messages.success(request, "تم تسجيل الطالب وإنشاء الإيصال بنجاح.")
                return redirect("admissions:registration_receipt", pk=registration.pk)
    else:
        form = DirectStudentRegistrationForm(
            school=school,
            academic_year=academic_year,
            branch=branch,
            sibling_students=visible_siblings,
        )
        form.fields["transport_route"].queryset = TransportRoute.objects.filter(
            school=school,
            is_active=True,
        )

    settings = get_registration_settings(school)
    grade_fees = {
        str(item.grade_id): float(item.tuition_fee)
        for item in GradeFee.objects.filter(school=school, academic_year=academic_year, is_active=True).order_by("-updated_at", "-pk")
    }
    route_fees = {str(item.id): float(item.full_fee) for item in TransportRoute.objects.filter(school=school, is_active=True)}
    return render(request, "admissions/direct_registration.html", {
        "form": form,
        "settings": settings,
        "grade_fees_json": json.dumps(grade_fees),
        "route_fees_json": json.dumps(route_fees),
        "academic_year": academic_year,
    })


@management_required
def registration_receipt(request, pk):
    scope = support_access_scope(request.user)
    registration_queryset = StudentRegistration.objects.filter(
        school=scope.school,
        student__in=visible_students_for_scope(scope),
    )
    if not can_manage_financial_support(request.user):
        registration_queryset = registration_queryset.filter(created_by=request.user)
    registration = get_object_or_404(
        registration_queryset.select_related(
            "student", "payment", "receipt", "grade", "section", "school", "created_by"
        ),
        pk=pk,
    )
    if registration.payment_id and registration.payment.status != "posted":
        messages.error(request, "دفعة هذا التسجيل محذوفة بأمان ولا يمكن طباعة إيصالها.")
        return redirect("admissions:fee_payment_archive")
    receiver_name, receiver_title = receiver_identity(registration.created_by)
    digits = normalize_phone(registration.phone)
    parent_family = None
    guardian_identity = normalize_identifier(registration.guardian_identity_number)
    if guardian_identity:
        parent_family = Family.objects.filter(
            school=registration.school,
            identity_number=guardian_identity,
        ).select_related("user").first()
    if parent_family is None and digits:
        parent_family = Family.objects.filter(
            school=registration.school,
            phone__icontains=digits[-9:],
        ).select_related("user").first()
    if parent_family is None and registration.guardian_name:
        parent_family = Family.objects.filter(
            school=registration.school,
            guardian_name__iexact=registration.guardian_name,
        ).select_related("user").first()
    credentials = request.session.pop(f"parent_credentials_{registration.pk}", {})
    parent_username = credentials.get("username") or (parent_family.user.username if parent_family and parent_family.user else "-")
    parent_initial_password = credentials.get("password") or "-"
    return render(request, "admissions/registration_receipt.html", {
        "registration": registration,
        "receipt_copies": ["نسخة المدرسة", "نسخة ولي الأمر"],
        "receiver_name": receiver_name,
        "receiver_title": receiver_title,
        "parent_family": parent_family,
        "parent_username": parent_username,
        "parent_initial_password": parent_initial_password,
    })


def receiver_identity(user):
    if not user:
        return "-", ""
    profile = getattr(user, "profile", None)
    name = getattr(profile, "full_name", "") or user.username
    title = getattr(getattr(profile, "role", None), "name", "") or ""
    return name, title


@login_required
@user_passes_test(can_manage_registration)
def registration_settings(request):
    """رابط توافق قديم؛ إعدادات التسجيل أصبحت ضمن إعدادات النظام الموحدة."""
    return redirect("core:system_settings")


@login_required
@management_required
def registration_calculate_api(request):
    from academics.models import Grade

    scope = support_access_scope(request.user)
    school = scope.school
    academic_year = current_academic_year(school)
    grade = Grade.objects.filter(
        pk=request.GET.get("grade"),
        school=school,
        is_active=True,
    ).first()
    route = TransportRoute.objects.filter(
        pk=request.GET.get("transport_route"),
        school=school,
        is_active=True,
    ).first()
    totals = calculate_registration_totals(
        grade=grade,
        transport_route=route,
        transport_type=request.GET.get("transport_type", "none"),
        discount_type=request.GET.get("discount_type", "none"),
        admin_discount_value=request.GET.get("admin_discount_value", 0),
        first_payment=request.GET.get("first_payment") or None,
        school=school,
        academic_year=academic_year,
    )
    return JsonResponse({k: str(v) for k, v in totals.items()})


@login_required
@management_required
def sibling_check_api(request):
    scope = support_access_scope(request.user)
    school = scope.school
    settings = get_registration_settings(school)
    siblings = find_existing_siblings(
        school=school,
        phone=request.GET.get("phone", "").strip(),
        father_name=request.GET.get("father_name", "").strip(),
        family_name=request.GET.get("family_name", "").strip(),
        mother_name=request.GET.get("mother_name", "").strip(),
        guardian_name=request.GET.get("guardian_name", "").strip(),
        guardian_identity_type=request.GET.get("guardian_identity_type", "national").strip(),
        guardian_identity_number=request.GET.get("guardian_identity_number", "").strip(),
    )
    if not siblings.exists():
        return JsonResponse({"has_sibling": False, "apply_discount": False, "message": "", "sibling_id": ""})

    first_sibling = siblings.first()
    used = sibling_discount_used_registration(siblings, school=school)
    visible_students = visible_students_for_scope(scope) if not scope.is_schoolwide else None
    visible_sibling = first_sibling
    if visible_students is not None:
        visible_sibling = siblings.filter(pk__in=visible_students).first()
    sibling_label = f"{visible_sibling.full_name}" if visible_sibling else "في المدرسة"

    if settings.sibling_discount_once_per_family and used:
        if visible_sibling:
            used_student = used.student or used.sibling_student
            can_name_used_student = bool(
                used_student
                and (
                    scope.is_schoolwide
                    or visible_students.filter(pk=used_student.pk).exists()
                )
            )
            used_name = (
                used_student.full_name
                if can_name_used_student
                else "أحد أبناء الأسرة"
            )
            message = (
                f"يوجد أخ مسجل: {sibling_label}. لكن {used_name} استفاد سابقًا "
                "من خصم الإخوة، لذلك تم إلغاء خصم الإخوة لهذا الطالب."
            )
        else:
            message = "يوجد أخ مسجل في المدرسة، لكن خصم الإخوة استُخدم سابقًا لهذا الملف."
        return JsonResponse({
            "has_sibling": True,
            "apply_discount": False,
            "sibling_id": visible_sibling.pk if visible_sibling else "",
            "sibling_name": visible_sibling.full_name if visible_sibling else "",
            "message": message,
        })

    return JsonResponse({
        "has_sibling": True,
        "apply_discount": True,
        "sibling_id": visible_sibling.pk if visible_sibling else "",
        "sibling_name": visible_sibling.full_name if visible_sibling else "",
        "message": f"تم التعرف على أخ مسجل: {sibling_label}. تم تفعيل خصم الإخوة تلقائيًا.",
    })


@login_required
@management_required
def fee_payment_create(request):
    scope, visible_students = _financial_scope_and_students(request.user)
    school = scope.school
    academic_year = current_academic_year(school)
    query = request.GET.get("q", "").strip()
    student_id = request.GET.get("student") or request.POST.get("student")
    selected_student = _visible_student_or_404(visible_students, student_id) if student_id else None
    if selected_student and _has_out_of_scope_family_children(
        [selected_student.pk], scope, visible_students
    ):
        raise Http404
    search_results = search_students(query, students=visible_students) if query and not selected_student else []
    siblings_data = []
    has_unpaid_other_siblings = False

    if selected_student:
        siblings = list(find_sibling_students(selected_student).filter(pk__in=visible_students))
        finance_snapshots = students_current_year_finance_snapshots(
            siblings,
            academic_year=academic_year,
            school=school,
        )
        for student in siblings:
            finance = finance_snapshots[student.pk]
            previous_debt = student_previous_debt_snapshot(
                student,
                academic_year=academic_year,
                school=school,
            )
            row = {
                "student": student,
                "total": finance["total"],
                "paid": finance["paid"],
                "remaining": finance["remaining"],
                "status": finance["status"],
                "previous_debt": previous_debt,
                "combined_remaining": finance["remaining"] + previous_debt["total"],
            }
            siblings_data.append(row)
            if student.pk != selected_student.pk and row["remaining"] > 0:
                has_unpaid_other_siblings = True

    if request.method == "POST" and selected_student:
        amount = request.POST.get("amount") or "0"
        notes = request.POST.get("notes") or ""
        payment_method = request.POST.get("payment_method") or ""
        operation_token = request.POST.get("operation_token") or str(uuid.uuid4())
        try:
            fee_payment = create_siblings_fee_payment(
                main_student=selected_student,
                amount=amount,
                user=request.user,
                payment_method=payment_method,
                operation_token=operation_token,
                notes=notes,
                school=school,
                visible_students=visible_students,
            )
            payment_label = "دفعة عن جميع الإخوة" if fee_payment.scope == "all_siblings" else "دفعة الطالب"
            messages.success(request, f"تم تسجيل {payment_label} وإصدار الإيصال بنجاح.")
            return redirect("admissions:fee_payment_receipt", pk=fee_payment.pk)
        except Exception as exc:
            message = getattr(exc, "messages", None)
            messages.error(request, message[0] if message else f"تعذر تسجيل الدفعة: {exc}")

    return render(request, "admissions/fee_payment_form.html", {
        "query": query,
        "search_results": search_results,
        "selected_student": selected_student,
        "siblings_data": siblings_data,
        "current_year": academic_year,
        "family_total_current_remaining": sum((row["remaining"] for row in siblings_data), 0),
        "family_total_previous_remaining": sum((row["previous_debt"]["total"] for row in siblings_data), 0),
        "family_total_combined_remaining": sum((row["combined_remaining"] for row in siblings_data), 0),
        # Compatibility alias: the ordinary payment limit is current-year only.
        "family_total_remaining": sum((row["remaining"] for row in siblings_data), 0),
        "has_payable_siblings": any(row["remaining"] > 0 for row in siblings_data),
        "has_unpaid_other_siblings": has_unpaid_other_siblings,
        "payment_methods": ACTIVE_PAYMENT_METHOD_CHOICES,
        "selected_payment_method": request.POST.get("payment_method", "cash"),
        "operation_token": request.POST.get("operation_token") or str(uuid.uuid4()),
    })


@login_required
@management_required
def previous_debt_payment(request, student_id):
    scope, visible_students = _financial_scope_and_students(request.user)
    academic_year = current_academic_year(scope.school)
    student = _visible_student_or_404(visible_students, student_id)
    if _has_out_of_scope_family_children([student.pk], scope, visible_students):
        raise Http404
    snapshot = student_previous_debt_snapshot(
        student,
        academic_year=academic_year,
        school=scope.school,
    )
    if not snapshot["has_debt"] and request.method != "POST":
        messages.info(request, "لا توجد متبقيات رسوم سابقة على هذا الطالب.")
        return redirect("students:student_360", pk=student.pk)

    operation_token = request.POST.get("operation_token") or str(uuid.uuid4())
    selected_payment_method = request.POST.get("payment_method", "cash")
    if request.method == "POST":
        try:
            fee_payment = create_previous_debt_payment(
                student=student,
                amount=request.POST.get("amount") or "0",
                user=request.user,
                payment_method=selected_payment_method,
                operation_token=operation_token,
                notes=request.POST.get("notes") or "",
                academic_year=academic_year,
                school=scope.school,
            )
            audit(
                request,
                "create",
                "admissions.FeePayment",
                fee_payment.pk,
                f"دفعة من متبقيات الرسوم السابقة للطالب {student.full_name} بقيمة {fee_payment.total_amount}",
            )
            messages.success(request, "تم تسجيل دفعة متبقيات الرسوم السابقة وإصدار الإيصال بنجاح.")
            return redirect("admissions:fee_payment_receipt", pk=fee_payment.pk)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            snapshot = student_previous_debt_snapshot(
                student,
                academic_year=academic_year,
                school=scope.school,
            )
        except Exception:
            logger.exception("Previous-debt payment failed for student_id=%s", student.pk)
            messages.error(request, "تعذر تسجيل دفعة متبقيات الرسوم السابقة. لم تُحفظ أي دفعة جزئية.")
    snapshot = student_previous_debt_snapshot(
        student,
        academic_year=academic_year,
        school=scope.school,
    )

    return render(request, "admissions/previous_debt_payment.html", {
        "student": student,
        "previous_debt": snapshot,
        "payment_methods": ACTIVE_PAYMENT_METHOD_CHOICES,
        "selected_payment_method": selected_payment_method,
        "operation_token": operation_token,
    })


@login_required
@management_required
def fee_payment_search_api(request):
    scope, visible_students = _financial_scope_and_students(request.user)
    query = request.GET.get("q", "").strip()
    results = search_students(query, students=visible_students) if query else []
    payload = []
    for student in results:
        family_link = student.family_links.filter(is_active=True).filter(
            Q(family__school=scope.school) | Q(family__school__isnull=True)
        ).select_related("family").first()
        family = family_link.family if family_link else None
        if family and family_has_out_of_scope_children(
            family,
            scope,
            visible_students=visible_students,
        ):
            family = None
        payload.append({
            "id": student.pk,
            "student_number": student.student_number,
            "full_name": student.full_name,
            "guardian_name": student.guardian_name or getattr(family, "guardian_name", "") or "-",
            "guardian_identity": getattr(family, "identity_number", "") or "-",
            "national_id": student.national_id or "-",
            "phone": student.phone or getattr(family, "phone", "") or "-",
            "grade": student.grade or "-",
        })
    return JsonResponse({"results": payload})


@login_required
@management_required
def fee_payment_preview_api(request):
    scope, visible_students = _financial_scope_and_students(request.user)
    student = _visible_student_or_404(visible_students, request.GET.get("student"))
    if _has_out_of_scope_family_children([student.pk], scope, visible_students):
        raise Http404
    amount = request.GET.get("amount") or "0"
    try:
        preview = build_family_payment_preview(
            student,
            amount,
            academic_year=current_academic_year(scope.school),
            school=scope.school,
            visible_students=visible_students,
        )
        return JsonResponse({
            "ok": True,
            "amount": str(preview["amount"]),
            "allocated_total": str(preview["allocated_total"]),
            "unused_amount": str(preview["unused_amount"]),
            "due_before": str(preview["due_before"]),
            "due_after": str(preview["due_after"]),
            "is_valid": preview["is_valid"],
            "academic_year": preview["academic_year"].name,
            "rows": [
                {
                    "student_id": row["student"].pk,
                    "student_name": row["student"].full_name,
                    "total": str(row["total"]),
                    "paid_before": str(row["paid"]),
                    "remaining_before": str(row["remaining"]),
                    "allocated": str(row["allocated"]),
                    "remaining_after": str(row["remaining_after"]),
                    "status_after": row["status_after"],
                    "status_after_label": row["status_after_label"],
                }
                for row in preview["rows"]
            ],
        })
    except Exception as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=400)


@login_required
@management_required
def fee_payment_receipt(request, pk):
    scope, visible_students = _financial_scope_and_students(request.user)
    payment_queryset = _fee_payments_in_scope(
        scope,
        visible_students,
        include_deleted=True,
    )
    fee_payment = get_object_or_404(
        payment_queryset.select_related("school", "main_student", "created_by").prefetch_related(
            "allocations__student",
            "allocations__invoice__academic_year",
        ),
        pk=pk,
    )
    receipt_student_ids = set(fee_payment.allocations.values_list("student_id", flat=True))
    if _has_out_of_scope_family_children(receipt_student_ids, scope, visible_students):
        raise Http404
    if fee_payment.is_deleted:
        messages.error(request, "هذا الإيصال محذوف بأمان ولا يمكن طباعته.")
        return redirect("admissions:fee_payment_archive")
    receiver_name, receiver_title = receiver_identity(fee_payment.created_by)
    receipt_allocations = list(fee_payment.allocations.all())
    allocation_count = len(receipt_allocations)
    receipt_academic_year = next(
        (
            allocation.invoice.academic_year
            for allocation in receipt_allocations
            if allocation.invoice_id and allocation.invoice.academic_year_id
        ),
        None,
    )
    receipt_density = "very-dense" if allocation_count > 7 else ("dense" if allocation_count > 4 else "")
    previous_debt_receipt = previous_debt_receipt_breakdown(fee_payment)
    return render(request, "admissions/fee_payment_receipt.html", {
        "fee_payment": fee_payment,
        "receipt_copies": ["نسخة المدرسة", "نسخة ولي الأمر"],
        "receiver_name": receiver_name,
        "receiver_title": receiver_title,
        "receipt_density": receipt_density,
        "previous_debt_receipt": previous_debt_receipt,
        "receipt_academic_year": receipt_academic_year,
    })


@login_required
@management_required
def fee_payment_archive(request):
    scope, visible_students = _financial_scope_and_students(request.user)
    show_deleted = request.GET.get("show_deleted") == "1"
    student_id = request.GET.get("student")
    payments = (
        _fee_payments_in_scope(scope, visible_students, include_deleted=show_deleted)
        .select_related("main_student", "created_by", "deleted_by")
        .prefetch_related("allocations__student")
        .order_by("-created_at", "-pk")
    )
    registrations = StudentRegistration.objects.filter(
        school=scope.school,
        student__in=visible_students,
    ).select_related("student", "receipt__payment", "created_by", "grade").order_by(
        "-created_at", "-pk"
    )
    registration_receipt_ids = registrations.exclude(receipt_id=None).values_list("receipt_id", flat=True)
    legacy_receipts = (
        Receipt.objects.filter(
            payment__invoice__student__in=visible_students,
            payment__invoice__academic_year__school=scope.school,
        )
        .exclude(pk__in=registration_receipt_ids)
        .select_related(
            "payment__invoice__student", "payment__created_by", "payment__deleted_by"
        )
        .order_by("-created_at", "-pk")
    )
    if student_id:
        try:
            student_id = int(student_id)
        except (TypeError, ValueError):
            student_id = None
            payments = payments.none()
            registrations = registrations.none()
            legacy_receipts = legacy_receipts.none()
        if student_id is not None:
            payments = payments.filter(main_student_id=student_id)
            registrations = registrations.filter(student_id=student_id)
            legacy_receipts = legacy_receipts.filter(payment__invoice__student_id=student_id)
    if not show_deleted:
        registrations = registrations.filter(payment__status="posted")
        legacy_receipts = legacy_receipts.filter(payment__status="posted")
    return render(request, "admissions/fee_payment_archive.html", {
        "payments": payments,
        "registrations": registrations,
        "legacy_receipts": legacy_receipts,
        "show_deleted": show_deleted,
    })


@login_required
@management_required
@require_POST
def fee_payment_safe_delete(request, pk):
    scope, visible_students = _financial_scope_and_students(request.user)
    payment = get_object_or_404(
        _fee_payments_in_scope(scope, visible_students, include_deleted=True),
        pk=pk,
    )
    student_ids = set(payment.allocations.values_list("student_id", flat=True))
    if _has_out_of_scope_family_children(student_ids, scope, visible_students):
        raise Http404
    reason = request.POST.get("reason", "").strip()
    try:
        changed = safe_delete_fee_payment(fee_payment=payment, user=request.user, reason=reason)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        if changed:
            audit(request, "delete", "admissions.FeePayment", payment.pk, f"حذف آمن للإيصال {payment.receipt_number}: {reason}")
            messages.success(request, "تم حذف الإيصال بأمان وتحديث الأرصدة مع الاحتفاظ بسجل العملية.")
        else:
            messages.info(request, "الإيصال محذوف بأمان مسبقًا.")
    return redirect("admissions:fee_payment_archive")


@login_required
@management_required
@require_POST
def registration_payment_safe_delete(request, pk):
    scope, visible_students = _financial_scope_and_students(request.user)
    registration = get_object_or_404(
        StudentRegistration.objects.filter(
            school=scope.school,
            student__in=visible_students,
        ),
        pk=pk,
    )
    reason = request.POST.get("reason", "").strip()
    try:
        changed = safe_delete_registration_payment(registration=registration, user=request.user, reason=reason)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        if changed:
            audit(request, "delete", "admissions.StudentRegistration", registration.pk, f"حذف آمن لدفعة التسجيل: {reason}")
            messages.success(request, "تم حذف دفعة التسجيل بأمان وتحديث رصيد الطالب.")
        else:
            messages.info(request, "دفعة التسجيل محذوفة مسبقًا.")
    return redirect("admissions:fee_payment_archive")


@login_required
@management_required
def student_financial_record(request, student_id):
    scope = financial_support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=student_id)
    current_year = current_academic_year(scope.school)
    invoices = list(
        student.invoices.filter(academic_year__school=scope.school)
        .select_related("fee_category", "academic_year")
        .exclude(carry_forward_record__source_invoices__isnull=False)
        .distinct()
        .prefetch_related("payments")
        .all()
    )
    allocations = student.fee_payment_allocations.filter(
        fee_payment__school=scope.school,
        fee_payment__is_deleted=False,
        amount__gt=0,
    ).filter(
        Q(invoice__isnull=True)
        | Q(invoice__student=student, invoice__academic_year__school=scope.school)
    ).select_related(
        "fee_payment",
        "fee_payment__created_by",
        "invoice__academic_year",
    )
    registrations = student.registrations.filter(school=scope.school).select_related(
        "receipt", "created_by"
    )
    finance = student_separated_finance_snapshot(
        student,
        academic_year=current_year,
        school=scope.school,
    )
    current_invoices = [
        invoice for invoice in invoices
        if current_year is not None and invoice.academic_year_id == current_year.pk
    ]
    previous_invoices = [
        invoice for invoice in invoices
        if current_year is not None
        and invoice.academic_year_id
        and invoice.academic_year.start_date < current_year.start_date
    ]
    other_invoices = [
        invoice for invoice in invoices
        if invoice not in current_invoices and invoice not in previous_invoices
    ]
    return render(request, "admissions/student_financial_record.html", {
        "student": student,
        "invoices": invoices,
        "current_invoices": current_invoices,
        "previous_invoices": previous_invoices,
        "other_invoices": other_invoices,
        "allocations": allocations,
        "registrations": registrations,
        "current_year": current_year,
        "finance": finance,
        "previous_debt": finance["previous"],
        "total_fees": finance["current"]["total"],
        "total_paid": finance["current"]["paid"],
        "remaining": finance["current"]["remaining"],
    })
