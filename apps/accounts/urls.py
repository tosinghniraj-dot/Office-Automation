from django.urls import path

from apps.accounts import views

app_name = "accounts"
urlpatterns = [
    path("", views.StaffList.as_view(), name="list"),
    path("new/", views.staff_create, name="create"),
    path("<int:pk>/", views.StaffDetail.as_view(), name="detail"),
    path("<int:pk>/edit/", views.staff_update, name="update"),
    path("<int:pk>/password/", views.staff_set_password, name="set_password"),
    path("me/password/", views.password_change, name="password_change"),
]
