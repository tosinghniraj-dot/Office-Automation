from django.urls import path

from apps.work import views

app_name = "work"

urlpatterns = [
    path("my/", views.my_work, name="my"),
    path("tasks/", views.task_list, name="tasks"),
    path("tasks/new/", views.task_create, name="task_create"),
    path("tasks/<int:pk>/", views.task_detail, name="task"),
    path("tasks/<int:pk>/action/", views.task_action, name="task_action"),
    path("tasks/<int:pk>/allocate/", views.task_allocate, name="task_allocate"),
    path("in-out/", views.inout_list, name="inout"),
    path("in-out/new/", views.inout_create, name="inout_create"),
    path("time/", views.timesheet, name="timesheet"),
    path("time/add/", views.time_add, name="time_add"),
    path("time/<int:pk>/", views.time_edit, name="time_edit"),
    path("time/approvals/", views.approvals, name="approvals"),
    path("outbox/", views.outbox, name="outbox"),
    path("outbox/<int:pk>/", views.outbox_action, name="outbox_action"),
    path("leave/", views.leave_list, name="leave"),
    path("leave/<int:pk>/delete/", views.leave_delete, name="leave_delete"),
    path("document-types/", views.doctype_list, name="doctypes"),
    path("document-types/new/", views.DocTypeCreate.as_view(), name="doctype_create"),
    path("document-types/<int:pk>/edit/", views.DocTypeUpdate.as_view(), name="doctype_update"),
    path("document-types/<int:pk>/delete/", views.DocTypeDelete.as_view(), name="doctype_delete"),
    path("settings/", views.office_settings, name="office_settings"),
    path("automation/run/", views.run_automation, name="run_automation"),
]
