from django.urls import path

from apps.vault import views

app_name = "vault"
urlpatterns = [
    path("", views.home, name="home"),
    path("add/", views.edit, name="add"),
    path("<int:pk>/", views.edit, name="edit"),
    path("<int:pk>/reveal/", views.reveal, name="reveal"),
    path("<int:pk>/mark/", views.mark, name="mark"),
    path("<int:pk>/undo/", views.undo, name="undo"),
    path("<int:pk>/delete/", views.delete, name="delete"),
    path("setup/", views.setup, name="setup"),
    path("unlock/", views.unlock, name="unlock"),
    path("lock/", views.lock, name="lock"),
    path("passphrase/", views.passphrase, name="passphrase"),
    path("template.xlsx", views.template, name="template"),
    path("import/", views.import_file, name="import"),
    path("portals/", views.portals, name="portals"),
    path("log/", views.access_log, name="log"),
]
