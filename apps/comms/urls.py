from django.urls import path

from apps.comms import views

app_name = "comms"
urlpatterns = [
    path("settings/", views.mail_settings, name="settings"),
    path("settings/test/", views.send_test, name="send_test"),
    path("settings/release/", views.release_held, name="release_held"),
    path("templates/", views.template_list, name="templates"),
    path("templates/<str:kind>/<str:channel>/", views.template_edit, name="template_edit"),
    path("settings/read-now/", views.read_now, name="read_now"),
    path("client-mail/", views.client_mail, name="client_mail"),
    path("client-mail/<int:pk>/", views.client_mail_detail, name="client_mail_detail"),
    path("client-mail/<int:pk>/file/<int:index>/", views.client_mail_file, name="client_mail_file"),
    path("whatsapp/", views.whatsapp_settings, name="whatsapp"),
    path("whatsapp/test/", views.whatsapp_test, name="whatsapp_test"),
    path("whatsapp/release/", views.whatsapp_release, name="whatsapp_release"),
    path("whatsapp/replies/", views.whatsapp_replies, name="whatsapp_replies"),
    path("whatsapp/replies/<int:pk>/handled/", views.whatsapp_reply_handled, name="whatsapp_reply_handled"),
    path("staff-alerts/", views.staff_alerts, name="staff_alerts"),
    path("staff-alerts/test/", views.staff_alerts_test, name="staff_alerts_test"),
    path("whatsapp/webhook/", views.whatsapp_webhook, name="whatsapp_webhook"),
]
