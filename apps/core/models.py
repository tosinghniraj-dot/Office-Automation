import hashlib
import json

from django.conf import settings
from django.db import models
from django.utils import timezone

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


class OfficeSettings(models.Model):
    """Settings of the automation (one record). Everything here can be changed without code."""

    task_start_date = models.DateField(
        null=True, blank=True,
        help_text="Tasks are created only for due dates on or after this date (avoids old history). "
                  "Set automatically on the first run.",
    )
    task_horizon_days = models.PositiveSmallIntegerField(
        default=45, help_text="Create tasks this many days before their due date.")
    automation_enabled = models.BooleanField(default=True, help_text="The automation runs every minute while on.")
    last_automation_run = models.DateTimeField(null=True, blank=True, editable=False)
    last_automation_summary = models.CharField(max_length=255, blank=True, editable=False)
    last_backup_on = models.DateField(null=True, blank=True, editable=False)
    weight_skill = models.PositiveSmallIntegerField("Weight – skill fit", default=35)
    weight_availability = models.PositiveSmallIntegerField("Weight – availability", default=30)
    weight_affinity = models.PositiveSmallIntegerField("Weight – knows the client", default=25)
    weight_cost = models.PositiveSmallIntegerField("Weight – cost", default=10)
    server_port = models.PositiveIntegerField(default=8000, help_text="Port the office server listens on.")

    class Meta:
        verbose_name = "office settings"
        verbose_name_plural = "office settings"

    def __str__(self):
        return "Office settings"

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()


class ActivityLog(models.Model):
    """Audit trail: who created, changed or deleted which record, and what changed.

    Each entry stores a SHA-256 hash of its own content plus the previous entry's hash, so the entries form a
    chain. Changing or deleting any old entry directly in the database breaks the chain, which
    `verify_chain()` detects (Audit trail page → Verify).
    """

    class Action(models.TextChoices):
        CREATE = "CREATE", "Created"
        UPDATE = "UPDATE", "Changed"
        DELETE = "DELETE", "Deleted"
        IMPORT = "IMPORT", "Imported"
        LOGIN = "LOGIN", "Signed in"
        OTHER = "OTHER", "Other"

    at = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=10, choices=Action.choices)
    model = models.CharField(max_length=60)
    object_id = models.CharField(max_length=40, blank=True)
    object_repr = models.CharField(max_length=200, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True)
    prev_hash = models.CharField(max_length=64, blank=True, editable=False)
    hash = models.CharField(max_length=64, blank=True, editable=False)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return f"{self.get_action_display()} {self.model} {self.object_repr}"

    def compute_hash(self):
        payload = json.dumps({
            "at": self.at.isoformat(), "user": self.user_id, "action": self.action, "model": self.model,
            "object_id": self.object_id, "object_repr": self.object_repr, "changes": self.changes,
            "note": self.note, "prev": self.prev_hash,
        }, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        if not self.pk:
            if not self.at:
                self.at = timezone.now()
            last = ActivityLog.objects.order_by("-pk").only("hash").first()
            self.prev_hash = last.hash if last else ""
            # JSON round-trip so the hash is computed on exactly what the database will return
            self.changes = json.loads(json.dumps(self.changes or {}, default=str))
            self.hash = self.compute_hash()
        super().save(*args, **kwargs)

    @classmethod
    def verify_chain(cls):
        """(ok, checked, first_bad_entry_or_None)."""
        prev = ""
        n = 0
        for entry in cls.objects.order_by("pk").iterator():
            n += 1
            if entry.prev_hash != prev or entry.compute_hash() != entry.hash:
                return False, n, entry
            prev = entry.hash
        return True, n, None
