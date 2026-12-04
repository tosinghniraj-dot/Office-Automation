from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.india import (
    PAN_STATUS,
    QRMP_3B_GROUP,
    STATE_CHOICES,
    STATE_NAMES,
    clean_code,
    validate_cin,
    validate_gstin,
    validate_llpin,
    validate_mobile,
    validate_pan,
    validate_pincode,
    validate_tan,
)


class Constitution(models.TextChoices):
    INDIVIDUAL = "INDIVIDUAL", "Individual"
    PROPRIETORSHIP = "PROPRIETORSHIP", "Proprietorship"
    HUF = "HUF", "HUF"
    PARTNERSHIP = "PARTNERSHIP", "Partnership Firm"
    LLP = "LLP", "LLP"
    PVT_LTD = "PVT_LTD", "Private Limited Company"
    PUBLIC_LTD = "PUBLIC_LTD", "Public Limited Company"
    OPC = "OPC", "One Person Company"
    SECTION8 = "SECTION8", "Section 8 Company"
    TRUST = "TRUST", "Trust"
    SOCIETY = "SOCIETY", "Society"
    AOP = "AOP", "AOP / BOI"
    GOVT = "GOVT", "Government / Local Authority"


# The PAN 4th character expected for each constitution. A proprietorship uses the proprietor's PAN.
EXPECTED_PAN_STATUS = {
    Constitution.INDIVIDUAL: {"P"},
    Constitution.PROPRIETORSHIP: {"P"},
    Constitution.HUF: {"H"},
    Constitution.PARTNERSHIP: {"F"},
    Constitution.LLP: {"F"},
    Constitution.PVT_LTD: {"C"},
    Constitution.PUBLIC_LTD: {"C"},
    Constitution.OPC: {"C"},
    Constitution.SECTION8: {"C"},
    Constitution.TRUST: {"T", "A"},
    Constitution.SOCIETY: {"A", "T"},
    Constitution.AOP: {"A", "B"},
    Constitution.GOVT: {"G", "L", "J"},
}
COMPANY_TYPES = {Constitution.PVT_LTD, Constitution.PUBLIC_LTD, Constitution.OPC, Constitution.SECTION8}


class BillingBasis(models.TextChoices):
    RETAINER = "RETAINER", "Retainer (fixed monthly fee)"
    RETAINER_EXTRA = "RETAINER_EXTRA", "Retainer + extra time billed"
    HOURLY = "HOURLY", "Hourly (time billed)"
    ASSIGNMENT = "ASSIGNMENT", "Per assignment"


class CustomField(models.Model):
    """An extra field the office wants on every client (e.g. 'Tally company code'). Data, not code."""

    class Kind(models.TextChoices):
        TEXT = "TEXT", "Text"
        NUMBER = "NUMBER", "Number"
        DATE = "DATE", "Date"
        YESNO = "YESNO", "Yes / No"
        CHOICE = "CHOICE", "Choice from a list"

    label = models.CharField(max_length=60, unique=True)
    kind = models.CharField(max_length=6, choices=Kind.choices, default=Kind.TEXT)
    choices = models.CharField(max_length=255, blank=True, help_text="For 'Choice': options separated by commas")
    help_text = models.CharField(max_length=120, blank=True)
    required = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=10)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "label"]

    def __str__(self):
        return self.label

    @property
    def key(self):
        return f"cf_{self.pk}"

    @property
    def choice_list(self):
        return [c.strip() for c in self.choices.split(",") if c.strip()]

    def form_field(self):
        from django import forms

        common = {"label": self.label, "required": self.required and self.kind != self.Kind.YESNO,
                  "help_text": self.help_text}
        if self.kind == self.Kind.NUMBER:
            return forms.DecimalField(**common)
        if self.kind == self.Kind.DATE:
            return forms.DateField(**common)
        if self.kind == self.Kind.YESNO:
            return forms.BooleanField(**common)
        if self.kind == self.Kind.CHOICE:
            return forms.ChoiceField(choices=[("", "— choose —")] + [(c, c) for c in self.choice_list], **common)
        return forms.CharField(max_length=200, **common)

    def display(self, value):
        if value in (None, ""):
            return "—"
        if self.kind == self.Kind.YESNO:
            return "Yes" if value else "No"
        if self.kind == self.Kind.DATE:
            from datetime import date

            try:
                return date.fromisoformat(value).strftime("%d-%m-%Y")
            except (TypeError, ValueError):
                return value
        return value


class ClientGroup(models.Model):
    """A family or business group, e.g. all entities of one promoter, billed and managed together."""

    name = models.CharField(max_length=120, unique=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Client(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        PROSPECT = "PROSPECT", "Prospect"
        INACTIVE = "INACTIVE", "Inactive / Left"

    file_no = models.CharField(
        "File No.", max_length=20, unique=True,
        help_text="Office file number, e.g. M3 or B13 (same as in MyTask, so records can be matched).",
    )
    name = models.CharField("Legal name", max_length=200, db_index=True)
    trade_name = models.CharField(max_length=200, blank=True)
    constitution = models.CharField(max_length=20, choices=Constitution.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    group = models.ForeignKey(ClientGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name="clients")

    pan = models.CharField("PAN", max_length=10, blank=True, db_index=True, validators=[validate_pan])
    tan = models.CharField("TAN", max_length=10, blank=True, validators=[validate_tan])
    cin = models.CharField("CIN", max_length=21, blank=True, validators=[validate_cin])
    llpin = models.CharField("LLPIN", max_length=8, blank=True, validators=[validate_llpin])
    date_of_incorporation = models.DateField("Date of birth / incorporation", null=True, blank=True)

    address = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=2, choices=STATE_CHOICES, blank=True)
    pincode = models.CharField("PIN code", max_length=6, blank=True, validators=[validate_pincode])
    email = models.EmailField(blank=True)
    mobile = models.CharField(max_length=15, blank=True, validators=[validate_mobile])

    tax_audit_applicable = models.BooleanField("Tax audit applicable", default=False)
    statutory_audit_applicable = models.BooleanField(default=False)

    partner_in_charge = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="partner_clients"
    )
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="managed_clients"
    )
    primary_staff = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="primary_clients",
        help_text="Usually handles this client; preferred by allocation.",
    )
    onboarded_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    # Billing (used in Phase 4)
    billing_basis = models.CharField(max_length=15, choices=BillingBasis.choices, default=BillingBasis.RETAINER)
    monthly_fee = models.DecimalField("Monthly fee (₹)", max_digits=12, decimal_places=2, null=True, blank=True)
    hourly_rate = models.DecimalField(
        "Hourly rate override (₹)", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Leave blank to use the standard rate.",
    )
    reminders_enabled = models.BooleanField(
        "Send reminders to this client", default=True,
        help_text="Untick to stop all automatic reminders to this client (work is still tracked).",
    )
    whatsapp_opt_in = models.BooleanField(
        "Agreed to WhatsApp messages", default=False,
        help_text="Tick only when the client has agreed (engagement letter, form, email or a WhatsApp reply) to "
                  "receive reminders from the firm on WhatsApp. Needed before WhatsApp goes out automatically.",
    )
    whatsapp_opt_in_source = models.CharField(
        "How the client agreed", max_length=120, blank=True,
        help_text="e.g. 'Engagement letter 01-04-2026' or 'Email dated 05-12-2026'. Keep the proof on file.",
    )
    whatsapp_opt_in_at = models.DateTimeField(null=True, blank=True, editable=False)
    custom_data = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.file_no})"

    def get_absolute_url(self):
        return reverse("clients:detail", args=[self.pk])

    @property
    def state_name(self):
        return STATE_NAMES.get(self.state, "")

    @property
    def is_company(self):
        return self.constitution in COMPANY_TYPES

    def clean(self):
        for f in ("file_no", "pan", "tan", "cin", "llpin"):
            setattr(self, f, clean_code(getattr(self, f)))
        errors = {}
        if self.pan and self.constitution:
            expected = EXPECTED_PAN_STATUS.get(self.constitution, set())
            if len(self.pan) == 10 and expected and self.pan[3] not in expected:
                errors["pan"] = (
                    f"PAN 4th character '{self.pan[3]}' means {PAN_STATUS.get(self.pan[3], 'unknown')}, "
                    f"which does not match the constitution '{self.get_constitution_display()}'."
                )
        if self.cin and not self.is_company:
            errors["cin"] = "CIN applies only to companies."
        if self.llpin and self.constitution != Constitution.LLP:
            errors["llpin"] = "LLPIN applies only to LLPs."
        if self.pan:
            dup = Client.objects.filter(pan=self.pan).exclude(pk=self.pk)
            # A proprietor may legitimately have more than one file (e.g. personal ITR + business).
            if dup.exists() and self.constitution not in (Constitution.PROPRIETORSHIP, Constitution.INDIVIDUAL):
                errors["pan"] = f"This PAN is already used for {dup.first()}."
        if self.whatsapp_opt_in and not self.mobile:
            errors["whatsapp_opt_in"] = "Enter the client's mobile number first."
        if self.whatsapp_opt_in and not self.whatsapp_opt_in_source.strip() and not self.whatsapp_opt_in_at:
            errors["whatsapp_opt_in_source"] = "Record how the client agreed (keep the proof on file)."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # when the client agreed to WhatsApp is part of the consent record
        if self.whatsapp_opt_in and not self.whatsapp_opt_in_at:
            from django.utils import timezone

            self.whatsapp_opt_in_at = timezone.now()
        elif not self.whatsapp_opt_in:
            self.whatsapp_opt_in_at = None
        super().save(*args, **kwargs)


class GSTRegistration(models.Model):
    """One GSTIN of a client. A client may hold several (one per state / business vertical).
    GST returns are filed per GSTIN, so GST services are attached to the registration."""

    class Scheme(models.TextChoices):
        MONTHLY = "MONTHLY", "Regular – monthly returns"
        QRMP = "QRMP", "Regular – QRMP (quarterly returns)"
        COMPOSITION = "COMPOSITION", "Composition"
        TDS_TCS = "TDS_TCS", "GST TDS / TCS"
        OTHER = "OTHER", "Other (NRTP / OIDAR / UIN)"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_registrations")
    gstin = models.CharField("GSTIN", max_length=15, unique=True, validators=[validate_gstin])
    scheme = models.CharField(max_length=12, choices=Scheme.choices, default=Scheme.MONTHLY)
    trade_name = models.CharField(max_length=200, blank=True)
    registered_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True, help_text="Untick when the registration is cancelled.")
    cancelled_on = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["gstin"]
        verbose_name = "GST registration"

    def __str__(self):
        return f"{self.gstin} ({self.state_name})"

    @property
    def state_code(self):
        return self.gstin[:2]

    @property
    def state_name(self):
        return STATE_NAMES.get(self.state_code, self.state_code)

    @property
    def qrmp_3b_group(self):
        return QRMP_3B_GROUP.get(self.state_code, "B")

    def clean(self):
        self.gstin = clean_code(self.gstin)
        errors = {}
        if self.client_id and self.client.pan and len(self.gstin) == 15:
            if self.gstin[2:12] != self.client.pan:
                errors["gstin"] = f"PAN inside the GSTIN ({self.gstin[2:12]}) differs from the client's PAN ({self.client.pan})."
        if not self.is_active and not self.cancelled_on:
            errors["cancelled_on"] = "Enter the date of cancellation."
        if errors:
            raise ValidationError(errors)


class ClientContact(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField(max_length=120)
    designation = models.CharField(max_length=80, blank=True, help_text="e.g. Proprietor, Director, Accountant")
    mobile = models.CharField(max_length=15, blank=True, validators=[validate_mobile])
    email = models.EmailField(blank=True)
    is_primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["-is_primary", "name"]

    def __str__(self):
        return self.name


class DigitalSignature(models.Model):
    """Digital Signature Certificate (DSC) kept for a client's authorised signatory."""

    class Custody(models.TextChoices):
        OFFICE = "OFFICE", "With our office"
        CLIENT = "CLIENT", "With the client"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="dscs")
    holder_name = models.CharField(max_length=120)
    holder_pan = models.CharField("Holder PAN", max_length=10, blank=True, validators=[validate_pan])
    dsc_class = models.CharField("Class", max_length=20, default="Class 3")
    purpose = models.CharField(max_length=30, default="Signing", help_text="Signing / Signing & Encryption")
    issued_by = models.CharField("Certifying authority", max_length=80, blank=True)
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField()
    custody = models.CharField(max_length=10, choices=Custody.choices, default=Custody.OFFICE)
    token_location = models.CharField(max_length=120, blank=True, help_text="e.g. DSC box 2, slot 14")
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["valid_until"]
        verbose_name = "digital signature (DSC)"

    def __str__(self):
        return f"{self.holder_name} – valid until {self.valid_until:%d-%m-%Y}"

    def clean(self):
        self.holder_pan = clean_code(self.holder_pan)
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValidationError({"valid_until": "Expiry must be after the start date."})

    @property
    def days_left(self):
        return (self.valid_until - timezone.localdate()).days

    @property
    def status(self):
        """(label, tone) for the status chip."""
        d = self.days_left
        if d < 0:
            return "Expired", "red"
        if d <= 30:
            return f"Expires in {d} day{'s' if d != 1 else ''}", "amber"
        return "Valid", "green"

    @classmethod
    def expiring(cls, days=30):
        today = timezone.localdate()
        return cls.objects.filter(valid_until__lte=today + timedelta(days=days), client__status=Client.Status.ACTIVE)
