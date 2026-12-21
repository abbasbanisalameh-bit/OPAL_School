from django.db import migrations, models
import django.db.models.deletion


def _student_scope(Enrollment, StudentRegistration, student_id):
    enrollments = list(
        Enrollment.objects.filter(student_id=student_id)
        .select_related("academic_year", "section__branch")
        .order_by("-academic_year__start_date", "-pk")
    )
    registrations = list(
        StudentRegistration.objects.filter(student_id=student_id)
        .select_related("branch", "section__branch", "academic_year")
        .order_by("-created_at", "-pk")
    )
    school_ids = {
        row.academic_year.school_id
        for row in enrollments
        if row.academic_year_id
    } | {row.school_id for row in registrations}

    # A historical student may have moved across school tenants. Since the old
    # document did not store its issuing school, leave it unscoped rather than
    # guessing which tenant owns the record.
    if len(school_ids) != 1:
        return None, None

    school_id = next(iter(school_ids))
    school_enrollments = [
        row for row in enrollments
        if row.academic_year_id and row.academic_year.school_id == school_id
    ]
    school_registrations = [
        row for row in registrations if row.school_id == school_id
    ]
    branch_ids = set()
    unresolved_branch = False

    # A document has no issuance-time placement snapshot. Only assign it to a
    # branch when every historical placement we can inspect points to the same
    # valid branch; a student who moved branches remains school-scoped only.
    for enrollment in school_enrollments:
        if not enrollment.section_id or not enrollment.section.branch_id:
            unresolved_branch = True
            continue
        branch = enrollment.section.branch
        if branch.school_id != school_id:
            unresolved_branch = True
        else:
            branch_ids.add(branch.pk)

    for registration in school_registrations:
        branch = registration.branch if registration.branch_id else (
            registration.section.branch if registration.section_id else None
        )
        if branch is None or branch.school_id != school_id:
            unresolved_branch = True
        else:
            branch_ids.add(branch.pk)

    branch_id = (
        next(iter(branch_ids))
        if len(branch_ids) == 1 and not unresolved_branch
        else None
    )
    return school_id, branch_id


def populate_school_branch_scope(apps, schema_editor):
    IssuedDocument = apps.get_model("documents", "IssuedDocument")
    Enrollment = apps.get_model("academics", "Enrollment")
    StudentRegistration = apps.get_model("admissions", "StudentRegistration")
    Teacher = apps.get_model("teachers", "Teacher")
    Family = apps.get_model("parent_portal", "Family")
    Branch = apps.get_model("core", "Branch")

    for document in IssuedDocument.objects.filter(school_id__isnull=True).iterator():
        recipient_scopes = []
        unresolved_recipient = False
        if document.student_id:
            school_id, branch_id = _student_scope(
                Enrollment, StudentRegistration, document.student_id
            )
            if school_id is None:
                unresolved_recipient = True
            else:
                recipient_scopes.append((school_id, branch_id))
        if document.teacher_id:
            teacher = Teacher.objects.filter(pk=document.teacher_id).values(
                "school_id", "branch_id"
            ).first()
            if teacher is None:
                unresolved_recipient = True
            else:
                recipient_scopes.append((teacher["school_id"], teacher["branch_id"]))
        if document.guardian_id:
            school_id = Family.objects.filter(pk=document.guardian_id).values_list(
                "school_id", flat=True
            ).first()
            if school_id is None:
                unresolved_recipient = True
            else:
                recipient_scopes.append((school_id, None))

        if unresolved_recipient or not recipient_scopes:
            continue
        school_ids = {scope[0] for scope in recipient_scopes}
        if len(school_ids) != 1:
            continue
        school_id = next(iter(school_ids))

        # Only retain branch ownership when every linked recipient resolves to
        # the same valid branch. Cross-branch documents remain school-scoped,
        # so a branch employee cannot infer another branch's records.
        branch_ids = {scope[1] for scope in recipient_scopes}
        branch_id = next(iter(branch_ids)) if len(branch_ids) == 1 else None
        if branch_id is not None and not Branch.objects.filter(
            pk=branch_id, school_id=school_id
        ).exists():
            branch_id = None

        IssuedDocument.objects.filter(pk=document.pk).update(
            school_id=school_id,
            branch_id=branch_id,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("academics", "0018_alter_subject_canonical_key_alter_subject_grade"),
        ("admissions", "0013_delete_admissionapplication"),
        ("core", "0016_school_dashboard_branding"),
        ("documents", "0007_remove_candidate_documents"),
    ]

    operations = [
        migrations.AddField(
            model_name="issueddocument",
            name="school",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="issued_documents",
                to="core.school",
            ),
        ),
        migrations.AddField(
            model_name="issueddocument",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="issued_documents",
                to="core.branch",
            ),
        ),
        migrations.RunPython(populate_school_branch_scope, migrations.RunPython.noop),
    ]
