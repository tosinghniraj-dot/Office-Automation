from django.conf import settings
from django.db import models

from apps.core.india import STATE_CHOICES, validate_gstin, validate_pan


class FirmProfile(models.Model):
    """The firm's own details (one record). Used on the screens now and on invoices in Phase 4."""

    name = models.CharField(max_length=150, default="Niraj Singh & Co.")
    description = models.CharField(max_length=150, default="Chartered Accountants")
    frn = models.CharField("Firm Registration No. (ICAI)", max_length=20, blank=True)
    pan = models.CharField("PAN", max_length=10, blank=True, validators=[validate_pan])
    gstin = models.CharField("GSTIN", max_length=15, blank=True, validators=[validate_gstin])
    address = models.TextField(blank=True)
    state = models.CharField(max_length=2, choices=STATE_CHOICES, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    app_name = models.CharField(max_length=60, default="Office Automation")

    class Meta:
        verbose_name = "firm profile"

    def __str__(self):
        return self.name

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()


class ActivityLog(models.Model):
    """Audit trail: who created, changed or deleted which record, and what changed."""

    class Action(models.TextChoices):
        CREATE = "CREATE", "Created"
        UPDATE = "UPDATE", "Changed"
        DELETE = "DELETE", "Deleted"
        IMPORT = "IMPORT", "Imported"
        LOGIN = "LOGIN", "Signed in"
        OTHER = "OTHER", "Other"

    at = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=10, choices=Action.choices)
    model = models.CharField(max_length=60)
    object_id = models.CharField(max_length=40, blank=True)
    object_repr = models.CharField(max_length=200, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.get_action_display()} {self.model} {self.object_repr}"
