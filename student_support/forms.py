from django import forms

from .models import DataQualityIssue, InterventionLog, SupportCase, SupportTask
from .services import can_manage_financial_support, eligible_assignees, visible_students_for_scope


class SupportCaseCreateForm(forms.Form):
    student = forms.ModelChoiceField(label="الطالب", queryset=None)
    title = forms.CharField(label="عنوان الحالة", max_length=180)
    reason = forms.ChoiceField(label="سبب المتابعة", choices=SupportCase.Reason.choices)
    priority = forms.ChoiceField(label="الأولوية", choices=SupportCase.Priority.choices)
    due_date = forms.DateField(
        label="موعد الاستحقاق",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    assigned_to = forms.ModelChoiceField(label="الموظف المسؤول", queryset=None)
    summary = forms.CharField(
        label="ملخص المتابعة", required=False, max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    private_notes = forms.CharField(
        label="ملاحظة حساسة للفريق المسؤول", required=False, max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    initial_action = forms.CharField(
        label="الإجراء الأول المتفق عليه", max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, scope, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = visible_students_for_scope(scope).order_by("full_name", "pk")
        self.fields["assigned_to"].queryset = eligible_assignees(scope)
        if not can_manage_financial_support(scope.user):
            self.fields["reason"].choices = tuple(
                choice for choice in SupportCase.Reason.choices
                if choice[0] != SupportCase.Reason.FINANCIAL
            )


class SupportCaseUpdateForm(forms.Form):
    status = forms.ChoiceField(label="حالة المتابعة", choices=SupportCase.Status.choices)
    priority = forms.ChoiceField(label="الأولوية", choices=SupportCase.Priority.choices)
    due_date = forms.DateField(
        label="موعد الاستحقاق",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    assigned_to = forms.ModelChoiceField(label="الموظف المسؤول", queryset=None, required=False)
    outcome = forms.ChoiceField(
        label="النتيجة عند الإغلاق", choices=[("", "— لم تسجل بعد —"), *SupportCase.Outcome.choices], required=False
    )
    outcome_notes = forms.CharField(
        label="تفاصيل النتيجة", required=False, max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    private_notes = forms.CharField(
        label="ملاحظة حساسة للفريق المسؤول", required=False, max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, scope, can_view_private=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = eligible_assignees(scope)
        if not can_view_private:
            self.fields.pop("private_notes")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("status") == SupportCase.Status.CLOSED and not cleaned.get("outcome"):
            self.add_error("outcome", "حدد نتيجة موثقة قبل إغلاق الحالة.")
        return cleaned


class SupportTaskCreateForm(forms.Form):
    title = forms.CharField(label="عنوان المهمة", max_length=180)
    action = forms.CharField(label="الإجراء المطلوب", max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))
    priority = forms.ChoiceField(label="الأولوية", choices=SupportCase.Priority.choices)
    due_date = forms.DateField(
        label="موعد الاستحقاق",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    assigned_to = forms.ModelChoiceField(label="الموظف المسؤول", queryset=None)

    def __init__(self, *args, scope, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = eligible_assignees(scope)


class SupportTaskUpdateForm(forms.Form):
    status = forms.ChoiceField(label="حالة المهمة", choices=SupportTask.Status.choices)
    outcome = forms.CharField(
        label="نتيجة التنفيذ", required=False, max_length=4000,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        outcome = (cleaned.get("outcome") or "").strip()
        if status == SupportTask.Status.COMPLETED and not outcome:
            self.add_error("outcome", "اكتب النتيجة قبل إكمال المهمة.")
        elif status == SupportTask.Status.CANCELLED and not outcome:
            self.add_error("outcome", "اكتب سبب الإلغاء قبل حفظ المهمة كسجل ملغى.")
        return cleaned


class InterventionLogForm(forms.Form):
    action = forms.CharField(label="الإجراء المتفق عليه أو المنفذ", max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))
    method = forms.ChoiceField(label="طريقة التدخل", choices=InterventionLog.Method.choices)
    responsible = forms.ModelChoiceField(label="الموظف المسؤول", queryset=None)
    follow_up_date = forms.DateField(
        label="تاريخ المتابعة", input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    result = forms.CharField(label="النتيجة", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))
    private_notes = forms.CharField(
        label="ملاحظة حساسة للفريق المسؤول", required=False, max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, scope, can_view_private=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["responsible"].queryset = eligible_assignees(scope)
        if not can_view_private:
            self.fields.pop("private_notes")


class DataQualityReviewForm(forms.Form):
    status = forms.ChoiceField(
        label="قرار المراجعة",
        choices=[
            (DataQualityIssue.Status.CONFIRMED, "تأكيد الحاجة إلى متابعة"),
            (DataQualityIssue.Status.RESOLVED, "تمت المعالجة يدويًا خارج هذه القائمة"),
            (DataQualityIssue.Status.DISMISSED, "استبعاد بعد التحقق اليدوي"),
        ],
    )
    review_notes = forms.CharField(
        label="سبب القرار أو الإجراء اليدوي", max_length=3000,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean_review_notes(self):
        notes = (self.cleaned_data.get("review_notes") or "").strip()
        if len(notes) < 4:
            raise forms.ValidationError("اكتب ملاحظة مراجعة واضحة قبل حفظ القرار.")
        return notes
