from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from apps.accounts.models import User


@admin.register(User)
class StaffAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Office", {"fields": ("role", "employee_code", "designation", "mobile", "date_of_joining",
                               "date_of_leaving", "reports_to", "min_daily_hours", "cost_rate_per_hour")}),
    )
    list_display = ("username", "first_name", "last_name", "role", "is_active")
