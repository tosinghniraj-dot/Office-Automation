from django.urls import path

from apps.comms import views

app_name = "comms"
urlpatterns = [
    path("settings/", views.mail_settings, name="settings"),
    path("settings/test/", views.send_test, name="send_test"),
    path("settings/release/", views.release_held, name="release_held"),
    path("templates/", views.template_list, name="templates"),
    path("templates/<str:kind>/<str:channel>/", views.template_edit, name="template_edit"),
]
