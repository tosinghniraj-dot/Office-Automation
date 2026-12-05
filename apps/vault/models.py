"""
Credential vault: clients' portal login IDs and passwords (income tax, GST, TRACES, MCA, EPFO, ...).

Passwords are stored only encrypted (see crypto.py). Banking / net-banking credentials are not kept — by office
decision. Every view, copy and change is recorded in VaultAccess (who, which client and portal, when, why);
the password itself never enters any log, export, email or report.
"""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

BANKING_WORDS = re.compile(r"bank|net\s*-?\s*banking|upi|card|demat", re.I)


class Portal(models.Model):
    code = models.SlugField(max_length=20, unique=True)
    name = models.CharField(max_length=80, unique=True)
    url = models.URLField("Login page", blank=True)
    login_hint = models.CharField(max_length=120, blank=True, help_text="e.g. 'PAN', 'GST username', 'TAN'")
    is_active = models.BooleanField(default=True)
    order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def clean(self):
        if BANKING_WORDS.search(f"{self.name} {self.code}"):
            raise ValidationError("Banking, UPI, card and demat credentials are not kept in the vault (office "
                                  "decision). Only tax and statutory portals.")


class VaultKey(models.Model):
    """The vault key, wrapped twice (never stored in the clear). One record."""

    dpapi_blob = models.BinaryField(null=True, editable=False)
    recovery_blob = models.BinaryField(editable=False)
    recovery_salt = models.BinaryField(editable=False)
    check_blob = models.BinaryField(editable=False, help_text="Encrypted test value: proves a key is the right one")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    recovery_changed_at = models.DateTimeField(null=True, blank=True)


class Credential(models.Model):
    class Status(models.TextChoices):
        WORKING = "WORKING", "Working"
        REJECTED = "REJECTED", "Rejected by the portal — needs the new password"
        UNKNOWN = "UNKNOWN", "Not yet used"

    client = models.ForeignKey("clients.Client", on_delete=models.CASCADE, related_name="credentials")
    portal = models.ForeignKey(Portal, on_delete=models.PROTECT, related_name="credentials")
    label = models.CharField(
        max_length=40, blank=True,
        help_text="Only when the client has more than one login for this portal, e.g. the GSTIN or the TAN.")
    login_id = models.CharField("Login ID / user name", max_length=150)
    secret = models.BinaryField(editable=False)
    previous_secret = models.BinaryField(null=True, editable=False)
    previous_until = models.DateTimeField(null=True, blank=True)
    registered_mobile = models.CharField("Mobile registered on the portal", max_length=20, blank=True)
    registered_email = models.CharField("Email registered on the portal", max_length=120, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.UNKNOWN)
    status_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True, help_text="Never write a password, OTP or PIN here.")
    changed_at = models.DateTimeField(default=timezone.now)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["client__name", "portal__order", "label"]
        constraints = [models.UniqueConstraint(fields=["client", "portal", "label"], name="uniq_credential")]

    def __str__(self):
        return f"{self.client.name} · {self.portal.name}{' · ' + self.label if self.label else ''}"

    @property
    def context(self):
        """Associated data bound into the encryption: the password belongs to this client and portal only."""
        return f"credential:{self.client_id}:{self.portal_id}:{self.label}".encode()

    @property
    def mobile_hint(self):
        m = re.sub(r"\D", "", self.registered_mobile)
        return f"••••••{m[-4:]}" if len(m) >= 4 else ""

    @property
    def email_hint(self):
        e = self.registered_email
        if "@" not in e:
            return ""
        user, _, domain = e.partition("@")
        return f"{user[:2]}•••@{domain}"

    @property
    def tone(self):
        return {"WORKING": "green", "REJECTED": "red"}.get(self.status, "grey")


class VaultAccess(models.Model):
    class Action(models.TextChoices):
        VIEW = "VIEW", "Viewed"
        COPY = "COPY", "Copied"
        CREATE = "CREATE", "Added"
        UPDATE = "UPDATE", "Changed password"
        DETAILS = "DETAILS", "Changed details"
        REJECTED = "REJECTED", "Marked rejected"
        WORKING = "WORKING", "Marked working"
        UNDO = "UNDO", "Restored previous password"
        DELETE = "DELETE", "Deleted"
        IMPORT = "IMPORT", "Imported"
        DENIED = "DENIED", "Refused"

    at = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="vault_accesses")
    credential = models.ForeignKey(Credential, null=True, blank=True, on_delete=models.SET_NULL, related_name="accesses")
    client = models.ForeignKey("clients.Client", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    portal = models.CharField(max_length=80, blank=True)
    action = models.CharField(max_length=8, choices=Action.choices)
    reason = models.CharField(max_length=200, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name_plural = "vault accesses"

    def __str__(self):
        return f"{self.user} {self.get_action_display()} {self.portal} {self.at:%d-%m-%Y %H:%M}"


class VaultEvent(models.Model):
    """Unlock / lock / setup / recovery events (no secrets)."""

    at = models.DateTimeField(default=timezone.now)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    text = models.CharField(max_length=200)

    class Meta:
        ordering = ["-at", "-pk"]
