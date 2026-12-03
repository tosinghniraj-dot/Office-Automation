from django.urls import path

from apps.compliance import views

app_name = "compliance"
urlpatterns = [
    path("calendar/", views.compliance_calendar, name="calendar"),
    path("calendar/export/", views.calendar_export, name="calendar_export"),
    path("services/", views.service_list, name="services"),
    path("services/new/", views.ServiceCreate.as_view(), name="service_create"),
    path("services/<int:pk>/edit/", views.ServiceUpdate.as_view(), name="service_update"),
    path("services/<int:pk>/delete/", views.ServiceDelete.as_view(), name="service_delete"),
    path("extensions/", views.override_list, name="overrides"),
    path("extensions/new/", views.OverrideCreate.as_view(), name="override_create"),
    path("extensions/<int:pk>/edit/", views.OverrideUpdate.as_view(), name="override_update"),
    path("extensions/<int:pk>/delete/", views.OverrideDelete.as_view(), name="override_delete"),
    path("client/<int:client_pk>/new/", views.ClientServiceCreate.as_view(), name="cs_create"),
    path("client/<int:client_pk>/suggest/", views.suggest_services, name="cs_suggest"),
    path("client/<int:client_pk>/<int:pk>/edit/", views.ClientServiceUpdate.as_view(), name="cs_update"),
    path("client/<int:client_pk>/<int:pk>/delete/", views.ClientServiceDelete.as_view(), name="cs_delete"),
]
