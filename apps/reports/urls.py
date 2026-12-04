from django.urls import path

from apps.reports import views

app_name = "reports"
urlpatterns = [
    path("daily/", views.daily, name="daily"),
    path("monthly/", views.monthly, name="monthly"),
]
