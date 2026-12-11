from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.db import models

from apps.core.india import validate_mobile


class Role(models.TextChoices):
    PARTNER = "PARTNER", "Partner / Proprietor"
    MANAGER = "MANAGER", "Manager"
    SENIOR = "SENIOR", "Senior Associate"
    ACCOUNTANT = "ACCOUNTANT", "Accountant"
    ARTICLE = "ARTICLE", "Article Assistant"
    ADMIN = "ADMIN", "Office Administration"


class Skill(models.Model):
    """An area of work, e.g. GST, Income Tax. Staff hold skills; services may require one."""

    name = models.CharField(max_length=60, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class User(AbstractUser):
    """A staff member who signs in. The Staff Master is this table.

    Access levels (kept simple and explicit):
      * Partner (or superuser): everything, including staff, cost rates and the audit trail.
      * Manager: may add and edit clients, registrations, DSCs and client services.
      * Everyone else: read-only access to masters and the compliance calendar.
    """

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.ACCOUNTANT)
    employee_code = models.CharField(max_length=20, unique=True, null=True, blank=True)
    designation = models.CharField(max_length=80, blank=True)
    mobile = models.CharField(max_length=15, blank=True, validators=[validate_mobile])
    alert_channel = models.CharField(
        "Work alerts by", max_length=5, default="EMAIL",
        choices=[("EMAIL", "Email"), ("SMS", "SMS (email until office SMS is set up)"), ("NONE", "No alerts")],
        help_text="New work ready, review requests, returned work and the morning work list (see Staff alerts).")
    date_of_joining = models.DateField(null=True, blank=True)
    date_of_leaving = models.DateField(null=True, blank=True)
    reports_to = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="team"
    )
    min_daily_hours = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("7.00"),
        help_text="Minimum hours expected in the daily timesheet (used from Phase 2).",
    )
    level = models.PositiveSmallIntegerField(
        default=2, choices=[(1, "1 – Trainee"), (2, "2 – Junior"), (3, "3 – Experienced"), (4, "4 – Senior"), (5, "5 – Expert")],
        help_text="Used by allocation: a service can require a minimum level.",
    )
    skills = models.ManyToManyField(Skill, blank=True, related_name="staff")
    failed_logins = models.PositiveSmallIntegerField(default=0, editable=False)
    locked_until = models.DateTimeField(null=True, blank=True, editable=False)
    cost_rate_per_hour = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Confidential. Internal cost per hour, for client profitability (Phase 4). Visible to Partner only.",
    )

    class Meta:
        ordering = ["first_name", "last_name", "username"]
        verbose_name = "staff member"

    def __str__(self):
        return self.full_name

    @property
    def capacity_minutes_per_day(self):
        return int(self.min_daily_hours * 60)

    @property
    def is_locked(self):
        from django.utils import timezone

        return bool(self.locked_until and self.locked_until > timezone.now())

    def on_leave(self, day):
        return self.leaves.filter(start__lte=day, end__gte=day).exists()

    @property
    def full_name(self):
        return self.get_full_name() or self.username

    @property
    def initials(self):
        parts = [p for p in [self.first_name, self.last_name] if p]
        if not parts:
            return (self.username[:2] or "?").upper()
        return "".join(p[0] for p in parts[:2]).upper()

    @property
    def is_partner(self):
        return self.is_superuser or self.role == Role.PARTNER

    @property
    def can_edit_masters(self):
        return self.is_partner or self.role == Role.MANAGER

    @property
    def can_manage_staff(self):
        return self.is_partner


class StaffLeave(models.Model):
    """Leave of a staff member. Saving a leave re-allocates their open work (see apps.work.allocation)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="leaves")
    start = models.DateField()
    end = models.DateField()
    reason = models.CharField(max_length=120, blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start"]
        verbose_name = "staff leave"

    def __str__(self):
        return f"{self.user} on leave {self.start:%d-%m-%Y} to {self.end:%d-%m-%Y}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.start and self.end and self.end < self.start:
            raise ValidationError({"end": "The leave ends before it starts."})
