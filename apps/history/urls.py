from django.urls import path

from apps.history import views

app_name = "history"
urlpatterns = [
    path("", views.records, name="list"),
    path("export.xlsx", views.export_xlsx, name="export"),
    path("import/", views.import_file, name="import"),
    path("batches/", views.batches, name="batches"),
    path("batches/<int:pk>/delete/", views.batch_delete, name="batch_delete"),
    path("relink/", views.relink, name="relink"),
]
