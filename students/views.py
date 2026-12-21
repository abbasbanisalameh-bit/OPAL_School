from django.db.models import Prefetch
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.views.decorators.http import require_POST
from enterprise_ops.permissions import management_required
from .models import Student, StudentNote
from .forms import StudentForm
from .lifecycle import build_student_profile_context
from .profile_access import build_scoped_student_profile

from admissions.models import StudentRegistration
from admissions.services import current_academic_year
from admissions.financial_services import students_current_year_finance_snapshots
from student_support.services import (
    can_manage_financial_support,
    support_access_scope,
    visible_students_for_scope,
)

@management_required
def student_list(request):
    status_filter = request.GET.get("status", "").strip()

    scope = support_access_scope(request.user)
    school = scope.school
    academic_year = current_academic_year(school)
    students = visible_students_for_scope(scope).order_by("full_name")

    if status_filter:
        students = students.filter(status=status_filter)

    students = list(
        students.prefetch_related(
            Prefetch(
                "registrations",
                queryset=StudentRegistration.objects.filter(academic_year=academic_year).select_related("academic_year", "grade", "section").order_by("-created_at", "-pk"),
                to_attr="current_registrations",
            )
        )
    )
    can_view_financial = can_manage_financial_support(request.user)
    snapshots = (
        students_current_year_finance_snapshots(students, academic_year=academic_year)
        if students and can_view_financial else {}
    )
    for student in students:
        registration = student.current_registrations[0] if getattr(student, "current_registrations", []) else None
        student.registered_grade = registration.grade if registration else getattr(student, "grade", None)
        student.registered_section = registration.section if registration else getattr(student, "section", None)
        student.current_registration = registration
        if can_view_financial:
            student.finance_summary = snapshots.get(
                student.pk,
                {"total": 0, "paid": 0, "remaining": 0, "status": ""},
            )

    return render(request, "students/student_list.html", {
        "students": students,
        "status_filter": status_filter,
        "status_choices": Student.STATUS_CHOICES,
        "current_year": academic_year,
        "can_manage_financial_support": can_view_financial,
    })

@management_required
def student_detail(request, pk):
    # The compatibility route keeps the same branch boundary as Student 360.
    scope = support_access_scope(request.user)
    get_object_or_404(visible_students_for_scope(scope), pk=pk)
    return redirect("students:student_360", pk=pk)

@management_required
def student_create(request):
    # تم اعتماد نموذج التسجيل الذكي كنموذج التسجيل الوحيد في النظام.
    return redirect("admissions:direct_registration")

@management_required
def student_update(request, pk):
    scope = support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=pk)
    if request.method == "POST":
        form = StudentForm(request.POST, request.FILES, instance=student)
        if form.is_valid():
            form.save()
            return redirect("students:student_360", pk=student.pk)
    else:
        form = StudentForm(instance=student)
    return render(request, "students/student_form.html", {"form": form, "title": "تعديل طالب"})

@management_required
def student_archive(request, pk):
    scope = support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=pk)
    # Status changes must pass through the audited academic lifecycle service.
    return redirect("academics:lifecycle_action", student_id=student.pk)


@management_required
def student_360(request, pk):
    scope = support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=pk)
    context = build_scoped_student_profile(
        student,
        scope,
        request.user,
        builder=build_student_profile_context,
    )
    return render(request, "students/student_360.html", context)


@management_required
def student_360_print(request, pk):
    scope = support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=pk)
    context = build_scoped_student_profile(
        student,
        scope,
        request.user,
        builder=build_student_profile_context,
    )
    return render(request, "students/student_360_print.html", context)


@management_required
@require_POST
def student_note_create(request, pk):
    scope = support_access_scope(request.user)
    student = get_object_or_404(visible_students_for_scope(scope), pk=pk)
    content = (request.POST.get("content") or "").strip()
    if not content:
        messages.error(request, "اكتب نص الملاحظة أولًا.")
        return redirect(request.POST.get("next") or "students:student_list")
    note = StudentNote.objects.create(student=student, author=request.user, role="management", content=content)
    from enterprise_ops.services import audit
    audit(request, "create", "students.StudentNote", note.pk, f"إضافة ملاحظة إدارية للطالب {student.full_name}")
    messages.success(request, "تم حفظ الملاحظة الإدارية للطالب.")
    return redirect(request.POST.get("next") or "students:student_list")
