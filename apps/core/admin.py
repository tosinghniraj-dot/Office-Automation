from django.contrib import admin

from apps.core.models import ActivityLog, FirmProfile

admin.site.register(FirmProfile)


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ("at", "user", "action", "model", "object_repr")
    list_filter = ("action", "model")

    def has_change_permission(self, request, obj=None):
        return False  # the audit trail cannot be edited

    def has_delete_permission(self, request, obj=None):
        return False
