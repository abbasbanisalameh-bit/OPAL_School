from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class SupportCase(models.Model):
    class Reason(models.TextChoices):
        ACADEMIC = "academic", "أكاديمي"
        ATTENDANCE = "attendance", "حضور ومواظبة"
        WELLBEING = "wellbeing", "رفاه ودعم طالب"
        FAMILY = "family", "تواصل أسري"
        FINANCIAL = "financial", "متابعة مالية"
        DATA_QUALITY = "data_quality", "جودة البيانات"
        ADMINISTRATIVE = "administrative", "إداري"
        OTHER = "other", "أخرى"

    class Status(models.TextChoices):
        OPEN = "open", "مفتوحة"
        IN_PROGRESS = "in_progress", "قيد المتابعة"
        CLOSED = "closed", "مغلقة"

    class Priority(models.TextChoices):
        LOW = "low", "منخفضة"
        NORMAL = "normal", "عادية"
        HIGH = "high", "مرتفعة"
        URGENT = "urgent", "عاجلة"

    class Source(models.TextChoices):
        ALERT = "student_alert", "تنبيه الطالب"
        DATA_QUALITY = "data_quality", "جودة البيانات"
        MANUAL = "manual", "إدخال يدوي"

    class Outcome(models.TextChoices):
        SUPPORTED = "supported", "تم تقديم الدعم"
        MONITORING = "monitoring", "تستمر المتابعة"
        REFERRED = "referred", "إحالة إلى جهة مختصة"
        UNABLE_TO_CONTACT = "unable_to_contact", "تعذر التواصل"
        NO_ACTION = "no_action", "لا يلزم إجراء إضافي"
        OTHER = "other", "أخرى"

    school = models.ForeignKey(
        "core.School", on_delete=models.PROTECT, related_name="student_support_cases"
    )
    # Branch and year are snapshots of the placement when the case was opened;
    # the student identity remains global and is never duplicated on transfer.
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_support_cases",
    )
    academic_year = models.ForeignKey(
        "core.AcademicYear", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_support_cases",
    )
    student = models.ForeignKey(
        "students.Student", on_delete=models.PROTECT, related_name="support_cases"
    )
    source = models.CharField(max_length=24, choices=Source.choices, default=Source.MANUAL)
    source_key = models.CharField(max_length=64, blank=True)
    title = models.CharField(max_length=180)
    reason = models.CharField(max_length=24, choices=Reason.choices, default=Reason.OTHER)
    summary = models.TextField(blank=True)
    # Only the case creator, current assignee, or an authorized school manager
    # receives this field in the support UI.
    private_notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    priority = models.CharField(max_length=12, choices=Priority.choices, default=Priority.NORMAL)
    due_date = models.DateField(db_index=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assigned_student_support_cases",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_student_support_cases",
    )
    outcome = models.CharField(max_length=24, choices=Outcome.choices, blank=True)
    outcome_notes = models.TextField(blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_date", "-created_at", "-pk"]
        indexes = [
            models.Index(fields=["school", "status", "due_date"], name="ss_case_school_due_idx"),
            models.Index(fields=["branch", "status", "due_date"], name="ss_case_branch_due_idx"),
            models.Index(fields=["school", "academic_year", "reason"], name="ss_case_year_reason_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "student", "source_key"],
                condition=~Q(source_key="") & ~Q(status="closed"),
                name="ss_case_active_alert_uniq",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.school_id and self.branch_id and self.branch.school_id != self.school_id:
            errors["branch"] = "يجب أن يتبع الفرع المدرسة نفسها المرتبطة بالحالة."
        if self.school_id and self.academic_year_id and self.academic_year.school_id != self.school_id:
            errors["academic_year"] = "يجب أن يتبع العام الدراسي المدرسة المرتبطة بالحالة."
        if self.status == self.Status.CLOSED and not self.outcome:
            errors["outcome"] = "حدد نتيجة بشرية موثقة قبل إغلاق الحالة."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    @property
    def is_overdue(self):
        return self.status != self.Status.CLOSED and self.due_date < timezone.localdate()

    def __str__(self):
        return f"{self.title} — {self.student}"


class SupportTask(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "مفتوحة"
        IN_PROGRESS = "in_progress", "قيد التنفيذ"
        COMPLETED = "completed", "مكتملة"
        CANCELLED = "cancelled", "ملغاة"

    case = models.ForeignKey(
        SupportCase, on_delete=models.PROTECT, related_name="tasks"
    )
    title = models.CharField(max_length=180)
    action = models.TextField()
    priority = models.CharField(max_length=12, choices=SupportCase.Priority.choices, default=SupportCase.Priority.NORMAL)
    due_date = models.DateField(db_index=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assigned_student_support_tasks",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_student_support_tasks",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    outcome = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_date", "-created_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "due_date"], name="ss_task_status_due_idx"),
            models.Index(fields=["assigned_to", "status", "due_date"], name="ss_task_owner_due_idx"),
        ]

    def clean(self):
        super().clean()
        if self.status == self.Status.COMPLETED and not (self.outcome or "").strip():
            raise ValidationError({"outcome": "اكتب نتيجة التنفيذ قبل إكمال المهمة."})
        if self.status == self.Status.CANCELLED and not (self.outcome or "").strip():
            raise ValidationError({"outcome": "اكتب سبب الإلغاء قبل حفظ المهمة كسجل ملغى."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    @property
    def is_overdue(self):
        return self.status in {self.Status.OPEN, self.Status.IN_PROGRESS} and self.due_date < timezone.localdate()

    def __str__(self):
        return self.title


class InterventionLog(models.Model):
    class Method(models.TextChoices):
        IN_PERSON = "in_person", "لقاء مباشر"
        PHONE = "phone", "اتصال هاتفي"
        SCHOOL_MEETING = "school_meeting", "اجتماع مدرسي"
        OTHER = "other", "أخرى"

    case = models.ForeignKey(
        SupportCase, on_delete=models.PROTECT, related_name="interventions"
    )
    action = models.TextField(help_text="الإجراء المتفق عليه أو الذي نُفّذ يدويًا.")
    method = models.CharField(max_length=20, choices=Method.choices, default=Method.OTHER)
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_support_interventions",
    )
    follow_up_date = models.DateField()
    result = models.TextField(blank=True)
    private_notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_student_support_interventions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["case", "follow_up_date"], name="ss_interv_case_follow_idx")]

    def __str__(self):
        return f"{self.case_id} — {self.follow_up_date}"


class SupportAuditEvent(models.Model):
    case = models.ForeignKey(
        SupportCase, on_delete=models.PROTECT, related_name="audit_events"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_support_audit_events",
    )
    event_type = models.CharField(max_length=32)
    summary = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["case", "created_at"], name="ss_audit_case_created_idx")]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("سجل تدقيق المتابعة غير قابل للتعديل.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("سجل تدقيق المتابعة لا يُحذف.")

    def __str__(self):
        return f"{self.event_type}: {self.case_id}"


class DataQualityIssue(models.Model):
    class IssueType(models.TextChoices):
        MISSING_PHONE = "missing_phone", "هاتف ولي الأمر غير مكتمل"
        MISSING_GUARDIAN = "missing_guardian", "بيانات ولي الأمر غير مكتملة"
        MISSING_GENDER = "missing_gender", "الجنس غير محدد"
        MISSING_ENROLLMENT = "missing_enrollment", "لا يوجد تسجيل أكاديمي نشط"
        POSSIBLE_DUPLICATE = "possible_duplicate", "تشابه محتمل مع سجل آخر"

    class Status(models.TextChoices):
        PENDING = "pending", "بانتظار المراجعة"
        CONFIRMED = "confirmed", "تم التأكيد"
        RESOLVED = "resolved", "تمت المعالجة يدويًا"
        DISMISSED = "dismissed", "استبعاد بعد المراجعة"

    school = models.ForeignKey(
        "core.School", on_delete=models.PROTECT, related_name="student_data_quality_issues"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_data_quality_issues",
    )
    academic_year = models.ForeignKey(
        "core.AcademicYear", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_data_quality_issues",
    )
    student = models.ForeignKey(
        "students.Student", on_delete=models.PROTECT, related_name="data_quality_issues"
    )
    comparison_student = models.ForeignKey(
        "students.Student", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="possible_duplicate_issues",
    )
    issue_type = models.CharField(max_length=24, choices=IssueType.choices)
    # Stable key prevents repeated scans from flooding the human review queue.
    fingerprint = models.CharField(max_length=128, unique=True)
    evidence = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    detected_at = models.DateTimeField(default=timezone.now)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="reviewed_student_data_quality_issues",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["status", "-detected_at", "-pk"]
        indexes = [
            models.Index(fields=["school", "status", "issue_type"], name="ss_quality_school_idx"),
            models.Index(fields=["branch", "status"], name="ss_quality_branch_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.school_id and self.branch_id and self.branch.school_id != self.school_id:
            errors["branch"] = "يجب أن يتبع الفرع المدرسة نفسها المرتبطة بالمراجعة."
        if self.school_id and self.academic_year_id and self.academic_year.school_id != self.school_id:
            errors["academic_year"] = "يجب أن يتبع العام الدراسي المدرسة المرتبطة بالمراجعة."
        if self.comparison_student_id and self.comparison_student_id == self.student_id:
            errors["comparison_student"] = "اختر سجلًا مختلفًا للمقارنة."
        if self.status == self.Status.PENDING:
            if self.reviewed_by_id or self.reviewed_at:
                errors["reviewed_at"] = "لا تُسجل مراجعة بشرية قبل اتخاذ قرار."
        elif not self.reviewed_by_id or not self.reviewed_at or not (self.review_notes or "").strip():
            errors["review_notes"] = "يتطلب القرار توثيق الموظف ووقت المراجعة وسببها."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_issue_type_display()} — {self.student}"
