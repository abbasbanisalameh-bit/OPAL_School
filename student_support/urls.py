from django.urls import path

from . import views

app_name = "student_support"

urlpatterns = [
    path("", views.case_list, name="case_list"),
    path("cases/new/", views.case_create, name="case_create"),
    path("cases/<int:pk>/", views.case_detail, name="case_detail"),
    path("cases/<int:pk>/update/", views.case_update, name="case_update"),
    path("cases/<int:case_id>/tasks/new/", views.task_create, name="task_create"),
    path("tasks/<int:pk>/update/", views.task_update, name="task_update"),
    path("cases/<int:case_id>/interventions/new/", views.intervention_create, name="intervention_create"),
    path("students/<int:student_id>/alerts/<slug:alert_key>/new/", views.case_create_from_alert, name="case_create_from_alert"),
    path("data-quality/", views.data_quality_list, name="data_quality_list"),
    path("data-quality/scan/", views.data_quality_scan, name="data_quality_scan"),
    path("data-quality/<int:pk>/review/", views.data_quality_review, name="data_quality_review"),
    path("data-quality/<int:issue_id>/case/new/", views.case_create_from_quality_issue, name="case_create_from_quality_issue"),
    path("tasks/", views.task_list, name="task_list"),
    path("reports/", views.support_reports, name="reports"),
]
