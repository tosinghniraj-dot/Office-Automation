from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.clients.models import Client, GSTRegistration
from apps.core.india import STATE_CHOICES


class Service(models.Model):
    """One line of the firm's service catalogue, with the rule that gives its statutory due date.

    Due-date rule (applied to each period):
        due date = day `due_day` of the month that is `due_month_offset` months after the period ends.
        `due_day` 31 means "last day of that month".
        For a period ending in March, `year_end_month_offset` / `year_end_due_day` (if set) apply
        instead — e.g. TDS deposited for March is due on 30 April, Q4 TDS return on 31 May.
        `qrmp_state_day` = due on the 22nd or the 24th depending on the GSTIN's state (GSTR-3B QRMP).
    Statutory extensions are not hard-coded: record them as a Due Date Extension.
    """

    class Category(models.TextChoices):
        GST = "GST", "GST"
        INCOME_TAX = "INCOME_TAX", "Income Tax"
        TDS = "TDS", "TDS / TCS"
        ROC = "ROC", "ROC / MCA"
        AUDIT = "AUDIT", "Audit"
        ACCOUNTING = "ACCOUNTING", "Accounting"
        LABOUR = "LABOUR", "PF / ESI / Labour"
        OTHER = "OTHER", "Other"

    class Frequency(models.TextChoices):
        MONTHLY = "MONTHLY", "Monthly"
        MONTHLY_Q12 = "MONTHLY_Q12", "Monthly – first two months of each quarter"
        QUARTERLY = "QUARTERLY", "Quarterly"
        HALF_YEARLY = "HALF_YEARLY", "Half-yearly"
        ANNUAL = "ANNUAL", "Annual (financial year)"
        EVENT = "EVENT", "As and when (no fixed due date)"

    class Level(models.TextChoices):
        CLIENT = "CLIENT", "Per client (PAN)"
        GSTIN = "GSTIN", "Per GST registration"

    code = models.SlugField(max_length=20, unique=True, help_text="Short code, e.g. GSTR3B_M")
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=12, choices=Category.choices)
    frequency = models.CharField(max_length=12, choices=Frequency.choices)
    level = models.CharField(max_length=6, choices=Level.choices, default=Level.CLIENT)
    gst_schemes = models.CharField(
        max_length=60, blank=True,
        help_text="For GSTIN-level services: schemes it applies to, comma-separated (MONTHLY, QRMP, COMPOSITION).",
    )
    is_statutory = models.BooleanField(default=True, help_text="Untick for internal targets (e.g. monthly bookkeeping).")
    form_name = models.CharField(max_length=80, blank=True)
    law_reference = models.CharField(max_length=160, blank=True)
    due_month_offset = models.PositiveSmallIntegerField(default=1)
    due_day = models.PositiveSmallIntegerField(default=20, help_text="1–31; 31 = last day of the month")
    year_end_month_offset = models.PositiveSmallIntegerField(null=True, blank=True)
    year_end_due_day = models.PositiveSmallIntegerField(null=True, blank=True)
    qrmp_state_day = models.BooleanField(
        "Due 22nd / 24th by state", default=False,
        help_text="GSTR-3B (QRMP): 22nd for Group A states, 24th for Group B states.",
    )
    description = models.TextField(blank=True)
    # Work and reminders (Phase 1.5 / 2)
    standard_minutes = models.PositiveIntegerField(
        default=60, help_text="Normal time to do this work once, in minutes. Logged automatically on completion.")
    documents_needed = models.TextField(blank=True, help_text="One document per line, e.g. Sales register")
    reminder_days = models.CharField(
        max_length=30, default="7,3,1,0", blank=True,
        help_text="Days before the due date on which the client is reminded for data, e.g. 7,3,1,0. Blank = no reminders.")
    data_needed_from_client = models.BooleanField(
        default=True, help_text="Untick if the office can start without waiting for client data (e.g. advance tax working).")
    required_skill = models.ForeignKey(
        "accounts.Skill", null=True, blank=True, on_delete=models.SET_NULL, related_name="services")
    min_level = models.PositiveSmallIntegerField("Minimum staff level", default=1)
    is_billable = models.BooleanField(default=True, help_text="Time on this work can be billed (hourly clients).")
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ["category", "sort_order", "name"]

    def __str__(self):
        return self.name

    @property
    def scheme_list(self):
        return [s.strip().upper() for s in self.gst_schemes.split(",") if s.strip()]

    @property
    def reminder_day_list(self):
        out = []
        for part in (self.reminder_days or "").split(","):
            part = part.strip()
            if part.isdigit():
                out.append(int(part))
        return sorted(set(out), reverse=True)

    @property
    def document_list(self):
        return [d.strip() for d in (self.documents_needed or "").splitlines() if d.strip()]

    @property
    def rule_text(self):
        """Plain-English statement of the due-date rule, shown on the catalogue page."""
        if self.frequency == self.Frequency.EVENT:
            return "No fixed due date"
        day = "last day" if self.due_day >= 31 else _ordinal(self.due_day)
        if self.qrmp_state_day:
            day = "22nd / 24th (by state)"
        after = {0: "of the period's last month", 1: "of the next month"}.get(
            self.due_month_offset, f"of the {_ordinal(self.due_month_offset)} month after the period"
        )
        if self.frequency == self.Frequency.ANNUAL:
            text = f"{day} {after} (FY ends March)"
        else:
            text = f"{day} {after}"
        if self.year_end_month_offset is not None:
            ye_day = "last day" if (self.year_end_due_day or 31) >= 31 else _ordinal(self.year_end_due_day)
            text += f"; for March period: {ye_day} of month +{self.year_end_month_offset}"
        return text

    def clean(self):
        errors = {}
        if not 1 <= self.due_day <= 31:
            errors["due_day"] = "Day must be between 1 and 31."
        if self.year_end_due_day is not None and not 1 <= self.year_end_due_day <= 31:
            errors["year_end_due_day"] = "Day must be between 1 and 31."
        if (self.year_end_month_offset is None) != (self.year_end_due_day is None):
            errors["year_end_due_day"] = "Fill both year-end fields, or neither."
        bad = [p for p in (self.reminder_days or "").split(",") if p.strip() and not p.strip().isdigit()]
        if bad:
            errors["reminder_days"] = "Use whole numbers of days separated by commas, e.g. 7,3,1,0."
        if not 1 <= self.min_level <= 5:
            errors["min_level"] = "Level must be 1 to 5."
        if self.level == self.Level.GSTIN and not self.scheme_list:
            errors["gst_schemes"] = "Name at least one GST scheme for a GSTIN-level service."
        if errors:
            raise ValidationError(errors)


def _ordinal(n):
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


class ClientService(models.Model):
    """A service the firm handles for a client (the client's compliance profile).
    Phase 2 will generate a task for each period of each active client service."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="services")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="client_services")
    gst_registration = models.ForeignKey(
        GSTRegistration, null=True, blank=True, on_delete=models.CASCADE, related_name="services",
        verbose_name="GSTIN",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_services"
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="review_services"
    )
    effective_from = models.DateField(help_text="First period handled by the firm (periods ending earlier are ignored).")
    effective_to = models.DateField(null=True, blank=True, help_text="Leave blank while the service continues.")
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["client__name", "service__category", "service__sort_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["client", "service", "gst_registration"], name="uniq_client_service_gstin",
                condition=Q(gst_registration__isnull=False),
            ),
            models.UniqueConstraint(
                fields=["client", "service"], name="uniq_client_service_pan",
                condition=Q(gst_registration__isnull=True),
            ),
        ]

    def __str__(self):
        suffix = f" – {self.gst_registration.gstin}" if self.gst_registration_id else ""
        return f"{self.service.name}{suffix}"

    @property
    def is_current(self):
        from django.utils import timezone

        return self.effective_to is None or self.effective_to >= timezone.localdate()

    def clean(self):
        errors = {}
        svc = getattr(self, "service", None) if self.service_id else None
        if svc:
            if svc.level == Service.Level.GSTIN:
                if not self.gst_registration_id:
                    errors["gst_registration"] = "Choose the GSTIN this GST service is for."
                else:
                    reg = self.gst_registration
                    if reg.client_id != self.client_id:
                        errors["gst_registration"] = "This GSTIN belongs to another client."
                    elif svc.scheme_list and reg.scheme not in svc.scheme_list:
                        errors["service"] = (
                            f"{svc.name} applies to {', '.join(svc.scheme_list)} registrations; "
                            f"{reg.gstin} is {reg.get_scheme_display()}."
                        )
            elif self.gst_registration_id:
                errors["gst_registration"] = "This service is per client, not per GSTIN — leave GSTIN blank."
        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            errors["effective_to"] = "End date is before the start date."
        if errors:
            raise ValidationError(errors)


class DueDateOverride(models.Model):
    """A statutory extension of a due date (CBIC / CBDT / MCA notification or order).
    Applies to every client with that service for that period, optionally only in one state."""

    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="overrides")
    period_key = models.CharField(
        max_length=10,
        help_text="Period code: monthly 2026-04, quarterly 2026-Q1, half-yearly 2026-H1, annual 2026 (FY start year).",
    )
    state = models.CharField(max_length=2, choices=STATE_CHOICES, blank=True, help_text="Blank = all states")
    due_date = models.DateField("Extended due date")
    reference = models.CharField(max_length=160, help_text="Notification / circular / order no. and date")
    notes = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-due_date"]
        verbose_name = "due date extension"
        constraints = [
            models.UniqueConstraint(fields=["service", "period_key", "state"], name="uniq_override_period_state"),
        ]

    def __str__(self):
        return f"{self.service.code} {self.period_key} → {self.due_date:%d-%m-%Y}"

    def clean(self):
        from apps.compliance.engine import parse_period_key

        if self.period_key:
            self.period_key = self.period_key.strip().upper()
            try:
                parse_period_key(self.period_key)
            except ValueError as exc:
                raise ValidationError({"period_key": str(exc)})
