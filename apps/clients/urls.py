from django.urls import path

from apps.clients import views

app_name = "clients"
urlpatterns = [
    path("", views.client_list, name="list"),
    path("export/", views.client_export, name="export"),
    path("import/", views.client_import, name="import"),
    path("import/template/", views.import_template, name="import_template"),
    path("dsc/", views.dsc_register, name="dsc_register"),
    path("custom-fields/", views.custom_field_list, name="custom_fields"),
    path("custom-fields/new/", views.CustomFieldCreate.as_view(), name="custom_field_create"),
    path("custom-fields/<int:pk>/edit/", views.CustomFieldUpdate.as_view(), name="custom_field_update"),
    path("custom-fields/<int:pk>/delete/", views.CustomFieldDelete.as_view(), name="custom_field_delete"),
    path("new/", views.ClientCreate.as_view(), name="create"),
    path("<int:pk>/", views.ClientDetail.as_view(), name="detail"),
    path("<int:pk>/edit/", views.ClientUpdate.as_view(), name="update"),
    path("<int:pk>/delete/", views.ClientDelete.as_view(), name="delete"),
    path("<int:client_pk>/gst/new/", views.gst_create, name="gst_create"),
    path("<int:client_pk>/gst/<int:pk>/edit/", views.gst_update, name="gst_update"),
    path("<int:client_pk>/gst/<int:pk>/delete/", views.gst_delete, name="gst_delete"),
    path("<int:client_pk>/contacts/new/", views.contact_create, name="contact_create"),
    path("<int:client_pk>/contacts/<int:pk>/edit/", views.contact_update, name="contact_update"),
    path("<int:client_pk>/contacts/<int:pk>/delete/", views.contact_delete, name="contact_delete"),
    path("<int:client_pk>/dsc/new/", views.dsc_create, name="dsc_create"),
    path("<int:client_pk>/dsc/<int:pk>/edit/", views.dsc_update, name="dsc_update"),
    path("<int:client_pk>/dsc/<int:pk>/delete/", views.dsc_delete, name="dsc_delete"),
]
