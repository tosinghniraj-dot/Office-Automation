from django.urls import path

from apps.notices import views

app_name = "notices"
urlpatterns = [
    path("", views.notice_list, name="list"),
    path("export/", views.export_xlsx, name="export"),
    path("new/", views.notice_create, name="create"),
    path("<int:pk>/", views.notice_detail, name="detail"),
    path("<int:pk>/edit/", views.notice_update, name="update"),
    path("<int:pk>/action/", views.notice_action, name="action"),
    path("<int:pk>/documents/", views.document_upload, name="doc_upload"),
    path("<int:pk>/documents/<int:doc_pk>/", views.document_download, name="doc_download"),
    path("<int:pk>/documents/<int:doc_pk>/delete/", views.document_delete, name="doc_delete"),
]
