from django.contrib import messages
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth import update_session_auth_hash
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch, Q
from django.shortcuts import render, get_object_or_404, redirect
from django.http import Http404, HttpResponse
import csv

from .models import FamilyStudent, TeacherMonthlyEvaluation
from students.models import StudentNote
from .services import ensure_family_account, reset_family_password
from .services import update_family_identity
from .receipt_services import build_guardian_receipt_history
from .forms import FamilyIdentityForm, ParentFamilyPersonalForm, ParentPhotoForm, ParentStudentPersonalForm
from .permissions import parent_required
from attendance_v2.models import Attendance
from announcements.models import Announcement
from accounts.models import UserProfile
from .academic_services import current_enrollment, homework_for_student
from .parent360 import build_parent360_context
from .workflow import (
    build_dashboard_context,
    build_family_finance_context,
    build_fees_context,
    build_student_card,
    build_student_detail_context,
    family_for_user,
    student_for_user_or_403,
    students_for_user,
)
from enterprise_ops.permissions import management_required
from enterprise_ops.services import audit
from django.views.decorators.http import require_POST
from django.utils import timezone
from django.utils.dateparse import parse_date
from core.models import AcademicYear
from exams.services import semester_report
from django.core.exceptions import ValidationError
from .duplicate_services import guardian_duplicate_groups, merge_guardian_group
from .access import family_children_for_scope, family_queryset_for_scope, family_has_out_of_scope_children
from student_support.services import (
    can_manage_financial_support,
    financial_support_access_scope,
    support_access_scope,
    visible_students_for_scope,
)
from .financial_access import guardian_feature_allowed
from .evaluation_services import teachers_for_family_students

try:
    from documents.models import StudentIssuedDocument
except Exception:  # keeps portal safe if documents app changes later
    StudentIssuedDocument = None


def _students_for_user(user):
    return students_for_user(user)


def _normalized_students_for_user(user):
    return students_for_user(user)


def _family_for_user(user):
    return family_for_user(user)


def _student_or_403(user, student_id):
    return student_for_user_or_403(user, student_id)


def _student_card(student):
    return build_student_card(student)


@parent_required
def dashboard(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")

    return render(request, "parent_portal/dashboard.html", build_dashboard_context(request.user))


@parent_required
def parent_360(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    family = _family_for_user(request.user)
    if family is None:
        return render(request, "parent_portal/no_profile.html")
    context = build_parent360_context(family, students)
    return render(request, "parent_portal/parent_360.html", context)


@parent_required
def children(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    family = _family_for_user(request.user)
    marks_allowed = guardian_feature_allowed(family, "marks")
    return render(request, "parent_portal/children.html", {
        "cards": [
            build_student_card(
                student,
                marks_allowed=marks_allowed,
                school=(family.school if family and family.school_id else None),
            )
            for student in students
        ],
    })


@parent_required
def student_detail(request, student_id):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    student = _student_or_403(request.user, student_id)
    family = _family_for_user(request.user)
    context = build_student_detail_context(
        student,
        school=(family.school if family and family.school_id else None),
    )
    if not guardian_feature_allowed(family, "marks"):
        context["marks"] = []
        context["financial_restriction"] = "النتائج محجوبة وفق السياسة المالية المحددة لهذا الحساب."
    if not guardian_feature_allowed(family, "documents"):
        context["documents"] = []
    return render(request, "parent_portal/student_detail.html", context)


@parent_required
def fees(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    return render(request, "parent_portal/fees.html", build_fees_context(request.user, request.GET.get("year")))


@parent_required
def attendance(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    authorized_students = students
    selected_student_id = (request.GET.get("student") or "").strip()
    selected_student = _student_or_403(request.user, selected_student_id) if selected_student_id else None
    if selected_student is not None:
        students = [selected_student]
    selected_date = parse_date((request.GET.get("date") or "").strip())
    family = _family_for_user(request.user)
    year_scope = AcademicYear.objects.filter(is_current=True)
    if family and family.school_id:
        year_scope = year_scope.filter(school_id=family.school_id)
    else:
        year_scope = AcademicYear.objects.none()
    current_year = year_scope.order_by("-start_date", "-pk").first()
    records_by_student = {student.pk: [] for student in students}
    counts_by_student = {student.pk: {"absent": 0, "departed": 0} for student in students}
    if current_year:
        records = Attendance.objects.filter(
            student__in=students, academic_year=current_year, status__in=["absent", "departed"]
        )
        if selected_date:
            records = records.filter(date=selected_date)
        records = records.select_related("student").order_by("-date", "-departure_time")
        for record in records:
            records_by_student[record.student_id].append(record)
            counts_by_student[record.student_id][record.status] += 1
    children = []
    for student in students:
        children.append({
            "student": student,
            "records": records_by_student[student.pk],
            "absent_count": counts_by_student[student.pk]["absent"],
            "departed_count": counts_by_student[student.pk]["departed"],
        })
    return render(request, "parent_portal/attendance.html", {
        "children": children,
        "students": authorized_students,
        "current_year": current_year,
        "selected_student": selected_student,
        "selected_date": selected_date,
    })


@parent_required
def marks(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    authorized_students = students
    family = _family_for_user(request.user)
    if not guardian_feature_allowed(family, "marks"):
        return render(request, "parent_portal/financial_restriction.html", {"feature": "النتائج والشهادات"})
    selected_student_id = (request.GET.get("student") or "").strip()
    selected_student = _student_or_403(request.user, selected_student_id) if selected_student_id else None
    if selected_student is not None:
        students = [selected_student]
    year_scope = AcademicYear.objects.filter(is_current=True)
    if family and family.school_id:
        year_scope = year_scope.filter(school_id=family.school_id)
    else:
        year_scope = AcademicYear.objects.none()
    current_year = year_scope.order_by("-start_date", "-pk").first()
    selected_code = request.GET.get("semester", "first")
    if selected_code not in {"first", "second"}:
        selected_code = "first"
    children = []
    if current_year:
        current_year.ensure_semesters()
        semesters = {item.code: item for item in current_year.semesters.all()}
        selected_semester = semesters.get(selected_code)
        for student in students:
            report = semester_report(student=student, academic_year=current_year, semester=selected_semester) if selected_semester else {"rows": [], "average": 0, "complete": False}
            children.append({"student": student, "report": report})
    return render(request, "parent_portal/marks.html", {
        "children": children,
        "students": authorized_students,
        "current_year": current_year,
        "selected_semester": selected_code,
        "selected_student": selected_student,
        "selected_student_id": selected_student_id,
    })


@parent_required
def notes(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    family = _family_for_user(request.user)
    notes_queryset = StudentNote.objects.filter(student__in=students)
    if family is None or family.school_id is None:
        notes_queryset = notes_queryset.none()
    else:
        notes_queryset = notes_queryset.filter(
            Q(
                role="subject",
                subject__academic_year__school=family.school,
                author__teacher_profile__school=family.school,
            )
            | Q(role="homeroom", author__teacher_profile__school=family.school)
            | Q(role="management", author__profile__school=family.school)
        )
    notes = list(
        notes_queryset.select_related("student", "author", "subject")
        .order_by("student__full_name", "-created_at")
    )
    grouped = {student.pk: [] for student in students}
    for note in notes:
        grouped[note.student_id].append(note)
    children = [{"student": student, "notes": grouped[student.pk]} for student in students]
    return render(request, "parent_portal/notes.html", {"children": children})


@parent_required
def homework(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    if not guardian_feature_allowed(_family_for_user(request.user), "homework"):
        return render(request, "parent_portal/financial_restriction.html", {"feature": "الخدمات غير الأساسية"})
    student_id = request.GET.get("student", "")
    subject_id = request.GET.get("subject", "")
    selected_student = _student_or_403(request.user, student_id) if student_id else None
    items = []
    subjects = []
    family = _family_for_user(request.user)
    school = family.school if family and family.school_id else None
    if selected_student and school is not None:
        enrollment = current_enrollment(selected_student, school=school)
        if enrollment and enrollment.section_id:
            from academics.models import Subject
            subjects = Subject.objects.filter(
                teacherassignment__academic_year=enrollment.academic_year,
                teacherassignment__section=enrollment.section,
                teacherassignment__is_active=True,
            ).distinct().order_by("name")
        items = homework_for_student(selected_student, school=school)
        if subject_id:
            items = items.filter(assignment__subject_id=subject_id)
    return render(request, "parent_portal/homework.html", {
        "students": students, "selected_student": selected_student, "student_id": student_id,
        "subject_id": subject_id, "subjects": subjects, "items": items,
    })


@parent_required
def teacher_evaluations(request):
    students = _normalized_students_for_user(request.user)
    family = _family_for_user(request.user)
    if not students or family is None:
        return render(request, "parent_portal/no_profile.html")
    today = timezone.localdate()
    period = today.replace(day=1)
    rows = (
        teachers_for_family_students(students, school=family.school)
        if family.school_id else []
    )
    evaluations = {
        item.teacher_id: item
        for item in TeacherMonthlyEvaluation.objects.filter(
            family=family, period=period, teacher_id__in=[row["teacher"].pk for row in rows]
        )
    }
    for row in rows:
        row["evaluation"] = evaluations.get(row["teacher"].pk)
    return render(request, "parent_portal/teacher_evaluations.html", {
        "rows": rows,
        "period": period,
    })


@require_POST
@parent_required
def submit_monthly_teacher_evaluations(request):
    """Compatibility URL routed into the single central monthly workflow."""
    from enterprise_ops.views import submit_monthly_evaluations

    return submit_monthly_evaluations(request)


@parent_required
def student_personal_update(request, student_id):
    student = _student_or_403(request.user, student_id)
    form = ParentStudentPersonalForm(request.POST or None, request.FILES or None, instance=student)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تم تحديث الصورة والمعلومات الشخصية المسموح بها للطالب.")
        return redirect("parent_portal:student_detail", student_id=student.pk)
    return render(request, "parent_portal/student_personal_form.html", {"student": student, "form": form})


@parent_required
def timetable(request):
    if not guardian_feature_allowed(_family_for_user(request.user), "timetable"):
        return render(request, "parent_portal/financial_restriction.html", {"feature": "الخدمات غير الأساسية"})
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    from academics.models import Enrollment, Subject
    from timetable.models import TimetableEntry

    family = _family_for_user(request.user)
    school = family.school if family and family.school_id else None
    student_id = request.GET.get("student", "")
    day = request.GET.get("day", "")
    subject_id = request.GET.get("subject", "")
    selected_students = students
    if student_id:
        selected_students = [student for student in students if str(student.pk) == student_id]

    enrollment_scope = Enrollment.objects.filter(
        student__in=students,
        status="active",
        academic_year__school=school,
    ) if school is not None else Enrollment.objects.none()
    enrollments = enrollment_scope.filter(student__in=selected_students).select_related(
        "student", "section", "section__grade", "academic_year"
    )
    rows = []
    all_matrix_entries = []
    all_enrollments = enrollment_scope
    all_entry_scope = TimetableEntry.objects.filter(
        section_id__in=all_enrollments.values_list("section_id", flat=True),
        academic_year_id__in=all_enrollments.values_list("academic_year_id", flat=True),
        is_active=True,
    ).distinct()
    for enrollment in enrollments:
        entries = TimetableEntry.objects.filter(
            section=enrollment.section,
            academic_year=enrollment.academic_year,
            is_active=True,
        ).select_related("subject", "teacher", "time_slot", "section__grade")
        if day:
            entries = entries.filter(day=day)
        if subject_id:
            entries = entries.filter(subject_id=subject_id)
        entry_list = list(entries)
        all_matrix_entries.extend(entry_list)
        rows.append({"student": enrollment.student, "enrollment": enrollment, "entries": entry_list})

    from timetable.workflow import build_horizontal_schedule_matrix
    matrix_school = enrollments.first().academic_year.school if enrollments.exists() else None
    shared_matrix = build_horizontal_schedule_matrix(all_matrix_entries, selected_day=day, school=matrix_school)
    for row in rows:
        row["schedule_matrix"] = build_horizontal_schedule_matrix(
            row["entries"], selected_day=day, periods=shared_matrix["periods"], school=row["enrollment"].academic_year.school
        )

    subjects = Subject.objects.filter(timetableentry__in=all_entry_scope).select_related("grade").distinct().order_by("grade__order", "name")
    audit(request, "view", "parent_portal.Timetable", description="عرض جدول الأبناء")
    return render(request, "parent_portal/timetable.html", {
        "rows": rows,
        "students": students,
        "subjects": subjects,
        "days": TimetableEntry.DAYS,
        "filters": {"student": student_id, "day": day, "subject": subject_id},
    })

@parent_required
def documents(request):
    students = _normalized_students_for_user(request.user)
    if not students:
        return render(request, "parent_portal/no_profile.html")
    family = _family_for_user(request.user)
    if not guardian_feature_allowed(family, "documents"):
        return render(request, "parent_portal/financial_restriction.html", {"feature": "الوثائق والشهادات"})
    records = []
    if StudentIssuedDocument and family and family.school_id:
        records = StudentIssuedDocument.objects.filter(
            student__in=students,
            issued_document__school_id=family.school_id,
        ).select_related("student", "issued_document")[:100]
    return render(request, "parent_portal/documents.html", {"records": records})


@parent_required
def announcements(request):
    records = Announcement.objects.filter(is_active=True).order_by("-created_at")[:100]
    return render(request, "parent_portal/announcements.html", {"records": records})


@parent_required
def account(request):
    family = _family_for_user(request.user)
    if family is None:
        return render(request, "parent_portal/no_profile.html")
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    action = request.POST.get("action", "") if request.method == "POST" else ""
    family_form = ParentFamilyPersonalForm(
        request.POST if action == "personal" else None, instance=family, prefix="family"
    )
    photo_form = ParentPhotoForm(
        request.POST if action == "photo" else None,
        request.FILES if action == "photo" else None,
        instance=profile,
        prefix="photo",
    )
    password_form = PasswordChangeForm(
        request.user, request.POST if action == "password" else None, prefix="password"
    )
    for field in password_form.fields.values():
        field.widget.attrs.setdefault("class", "form-control")

    if request.method == "POST" and action == "personal" and family_form.is_valid():
        family_form.save()
        messages.success(request, "تم تحديث معلومات ولي الأمر الشخصية.")
        return redirect("parent_portal:account")
    if request.method == "POST" and action == "photo" and photo_form.is_valid():
        photo_form.save()
        messages.success(request, "تم تحديث الصورة الشخصية.")
        return redirect("parent_portal:account")
    if request.method == "POST" and action == "password" and password_form.is_valid():
        user = password_form.save()
        update_session_auth_hash(request, user)
        messages.success(request, "تم تغيير كلمة المرور بنجاح.")
        return redirect("parent_portal:account")

    return render(request, "parent_portal/account.html", {
        "family": family,
        "profile": profile,
        "family_form": family_form,
        "photo_form": photo_form,
        "password_form": password_form,
        "form": password_form,
    })

@management_required
def family_management(request):
    scope = support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    child_links = FamilyStudent.objects.filter(
        is_active=True,
        student__in=visible_students,
    ).select_related("student")
    families = (
        family_queryset_for_scope(scope, visible_students=visible_students)
        .filter(is_active=True, merged_into__isnull=True)
        .select_related("user", "school")
        .prefetch_related(Prefetch("children", queryset=child_links, to_attr="visible_children"))
        .order_by("guardian_name", "phone", "id")
    )
    return render(request, "parent_portal/family_management.html", {
        "families": families,
        "can_review_duplicates": scope.is_schoolwide,
        "scope": scope,
    })


@management_required
def guardian_duplicates(request):
    scope = support_access_scope(request.user)
    if not scope.is_schoolwide:
        raise PermissionDenied("فحص ودمج ملفات أولياء الأمور متاح لإدارة المدرسة المخولة فقط.")
    return render(request, "parent_portal/guardian_duplicates.html", {
        "groups": guardian_duplicate_groups(scope),
        "scope": scope,
    })


@management_required
@require_POST
def guardian_duplicate_merge(request):
    scope = support_access_scope(request.user)
    if not scope.is_schoolwide:
        raise PermissionDenied("دمج ملفات أولياء الأمور متاح لإدارة المدرسة المخولة فقط.")
    ids = [value for value in request.POST.get("family_ids", "").split(",") if value.strip().isdigit()]
    try:
        canonical, count = merge_guardian_group(
            family_ids=ids,
            canonical_id=int(request.POST.get("canonical_id", "0")),
            user=request.user,
            scope=scope,
        )
    except (ValidationError, ValueError) as exc:
        messages.error(request, getattr(exc, "messages", [str(exc)])[0])
    else:
        audit(request, "update", "parent_portal.Family", canonical.pk, f"دمج {count} ملفات مكررة في ملف ولي الأمر {canonical.pk}")
        messages.success(request, f"تم دمج {count} ملفات في الملف الأساسي مع نقل روابط الأبناء وإيقاف الحسابات المكررة.")
    return redirect("parent_portal:guardian_duplicates")


def _family_finance_context(family, *, students=None, school=None):
    return build_family_finance_context(family, students=students, school=school)


@management_required
def family_detail(request, pk):
    scope = support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("user", "school"),
        pk=pk,
    )
    can_view_financial = can_manage_financial_support(request.user)
    can_manage_family_identity = not family_has_out_of_scope_children(
        family, scope, visible_students=visible_students
    )
    if can_view_financial:
        context = _family_finance_context(
            family,
            students=visible_students,
            school=scope.school,
        )
    else:
        links = list(family_children_for_scope(family, scope, visible_students=visible_students))
        context = {
            "family": family,
            "links": links,
            "totals": {"students_count": len(links)},
        }
    context.update({
        "can_manage_financial_support": can_view_financial,
        "can_manage_family_identity": can_manage_family_identity,
        "can_print_receipts": can_view_financial,
        "receipt_family_pk": family.pk,
    })
    return render(request, "parent_portal/family_detail.html", context)


@management_required
def family_receipt_print(request, pk, source_type, receipt_pk):
    scope = financial_support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("school"),
        pk=pk,
    )
    if source_type not in {"fee", "accounting"}:
        raise Http404("نوع الإيصال غير معروف.")
    out_of_scope_children = family_has_out_of_scope_children(
        family, scope, visible_students=visible_students
    )
    history = build_guardian_receipt_history(
        [link.student for link in family_children_for_scope(family, scope, visible_students=visible_students)],
        include_family_fee_payments=not out_of_scope_children,
        school=scope.school,
    )
    receipt = next(
        (item for item in history if item.get("source_type") == source_type and item.get("source_id") == receipt_pk),
        None,
    )
    if receipt is None:
        raise Http404("الإيصال لا يتبع ملف ولي الأمر المحدد.")
    return render(request, "parent_portal/guardian_receipt_print.html", {"family": family, "receipt": receipt})


@management_required
def family_update(request, pk):
    scope = support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("user", "school"),
        pk=pk,
    )
    if family_has_out_of_scope_children(family, scope, visible_students=visible_students):
        raise PermissionDenied("لا يمكن تعديل هوية أسرة تضم أبناء خارج نطاق المدرسة أو الفرع المصرح.")
    can_view_financial = can_manage_financial_support(request.user)
    form = FamilyIdentityForm(request.POST or None, instance=family)
    if not can_view_financial:
        form.fields.pop("financial_policy", None)
    if request.method == "POST" and form.is_valid():
        try:
            update_family_identity(
                family,
                guardian_name=form.cleaned_data["guardian_name"],
                phone=form.cleaned_data["phone"],
                identity_type=form.cleaned_data.get("identity_type", "national"),
                identity_number=form.cleaned_data.get("identity_number", ""),
                relation=form.cleaned_data.get("relation", "ولي أمر"),
            )
        except Exception as exc:
            message = getattr(exc, "messages", None)
            form.add_error(None, message[0] if message else str(exc))
        else:
            if can_view_financial and "financial_policy" in form.cleaned_data and family.financial_policy != form.cleaned_data["financial_policy"]:
                family.financial_policy = form.cleaned_data["financial_policy"]
                family.save(update_fields=["financial_policy", "updated_at"])
            messages.success(request, "تم تحديث المصدر الرسمي لبيانات ولي الأمر ومزامنة الأبناء.")
            return redirect("parent_portal:family_detail", pk=family.pk)
    return render(request, "parent_portal/family_form.html", {"family": family, "form": form})


@management_required
def family_statement_print(request, pk):
    scope = financial_support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("user", "school"),
        pk=pk,
    )
    return render(
        request,
        "parent_portal/family_statement_print.html",
        _family_finance_context(
            family,
            students=visible_students,
            school=scope.school,
        ),
    )


@management_required
def family_account_create(request, pk):
    scope = support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("user", "school"),
        pk=pk,
    )
    if family_has_out_of_scope_children(family, scope, visible_students=visible_students):
        raise PermissionDenied("لا يمكن إنشاء حساب لأسرة تضم أبناء خارج نطاق المدرسة أو الفرع المصرح.")
    if request.method != "POST":
        return redirect("parent_portal:family_detail", pk=family.pk)
    user, password, created = ensure_family_account(family)
    if not created:
        messages.info(request, "ملف ولي الأمر مرتبط بحساب مستخدم بالفعل.")
        return redirect("parent_portal:family_detail", pk=family.pk)
    return render(request, "parent_portal/family_credentials.html", {"family": family, "username": user.username, "password": password, "created": True})


@management_required
def family_account_reset(request, pk):
    scope = support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("user", "school"),
        pk=pk,
    )
    if family_has_out_of_scope_children(family, scope, visible_students=visible_students):
        raise PermissionDenied("لا يمكن إعادة تعيين حساب لأسرة تضم أبناء خارج نطاق المدرسة أو الفرع المصرح.")
    if request.method != "POST":
        return redirect("parent_portal:family_detail", pk=family.pk)
    user, password = reset_family_password(family)
    return render(request, "parent_portal/family_credentials.html", {"family": family, "username": user.username, "password": password, "created": False})


@management_required
def family_statement_csv(request, pk):
    scope = financial_support_access_scope(request.user)
    visible_students = visible_students_for_scope(scope)
    family = get_object_or_404(
        family_queryset_for_scope(scope, visible_students=visible_students).select_related("user", "school"),
        pk=pk,
    )
    context = _family_finance_context(
        family,
        students=visible_students,
        school=scope.school,
    )
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="guardian-{family.pk}-statement.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(["ولي الأمر", family.guardian_name, "الهاتف", family.phone, "رقم ملف ولي الأمر", family.family_code])
    writer.writerow([])
    writer.writerow([
        "الطالب",
        "الصف",
        "رسوم السنة الحالية",
        "مدفوع السنة الحالية",
        "متبقي السنة الحالية",
        "متبقيات السنوات السابقة",
        "الإجمالي المطلوب",
        "حالة السنة الحالية",
    ])
    for card in context["cards"]:
        writer.writerow([
            card["student"].full_name,
            f'{card["student"].grade} {card["student"].section}',
            card["total"],
            card["paid"],
            card["remaining"],
            card["previous_debt"]["total"],
            card["combined_remaining"],
            card["status_label"],
        ])
    writer.writerow([])
    writer.writerow(["الإيصال", "التاريخ", "النوع", "المبلغ", "المتبقي بعد العملية"])
    for payment in context["payments"]:
        writer.writerow([
            payment.receipt_number,
            payment.created_at.strftime("%Y-%m-%d %H:%M"),
            f"{payment.payment_period_label} — {payment.get_scope_display()}",
            payment.total_amount,
            payment.total_due_after,
        ])
    return response
