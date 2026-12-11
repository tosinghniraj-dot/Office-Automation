"""
Notices & litigation tracker (Phase 6).

Notice     one notice / proceeding of a client: GST, income tax, TDS, MCA or other law; its deadline (and extension),
           the amounts involved, who handles it and the Partner who reviews; the reply filed (acknowledgement) and the
           order with the appeal time limit. A follow-up (order → appeal) points back to the notice it arose from.
Hearing    each hearing date (personal / video / written), who attended and what happened.
NoticeEvent  the notice's own history (status changes, notes, time logged).
NoticeDocument  notice, reply, acknowledgement, order, client documents — kept on the server PC, never in a public
           folder; opened only through the app (as a download, logged).

Deadlines feed staff alerts (7, 3, 1 and 0 days before the reply is due; the day before a hearing; the appeal time
limit after an order) and the Partner is alerted when a reply is overdue.
"""
import calendar
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import LazyObject

from apps.clients.models import Client, GSTRegistration


class _NoticeStorage(LazyObject):
    def _setup(self):
        from pathlib import Path

        self._wrapped = FileSystemStorage(
            location=str(getattr(settings, "NOTICE_FILES_DIR", Path(settings.BASE_DIR) / "notice_files")))


notice_storage = _NoticeStorage()


def add_months(d, months):
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


class Notice(models.Model):
    class Law(models.TextChoices):
        GST = "GST", "GST"
        INCOME_TAX = "IT", "Income tax"
        TDS = "TDS", "TDS / TCS"
        MCA = "MCA", "Companies / LLP (MCA)"
        OTHER = "OTHER", "Other (PF, ESI, PT, ...)"

    class Category(models.TextChoices):
        QUERY = "QUERY", "Intimation / discrepancy / query"
        SCRUTINY = "SCRUTINY", "Scrutiny / assessment"
        SCN = "SCN", "Show cause notice"
        DEMAND = "DEMAND", "Demand / recovery"
        PENALTY = "PENALTY", "Penalty"
        AUDIT = "AUDIT", "Audit / inspection"
        SUMMONS = "SUMMONS", "Summons"
        APPEAL = "APPEAL", "Appeal (by the client)"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        NEW = "NEW", "Received – to study"
        DOCS = "DOCS", "Waiting for client documents"
        DRAFTING = "DRAFTING", "Reply being drafted"
        REVIEW = "REVIEW", "With Partner for review"
        FILED = "FILED", "Reply filed"
        HEARING = "HEARING", "Hearing fixed"
        ORDER = "ORDER", "Order received"
        CLOSED = "CLOSED", "Closed"

    class Risk(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"

    class Mode(models.TextChoices):
        PORTAL = "PORTAL", "Portal"
        EMAIL = "EMAIL", "Email"
        POST = "POST", "Post / speed post"
        HAND = "HAND", "By hand"

    # statuses in which the office still has to reply
    REPLY_PENDING = ("NEW", "DOCS", "DRAFTING", "REVIEW")
    STAFF_STATUSES = ("NEW", "DOCS", "DRAFTING", "REVIEW")  # the person handling may move between these

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="notices")
    gst_registration = models.ForeignKey(GSTRegistration, null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name="notices", verbose_name="GSTIN")
    law = models.CharField(max_length=5, choices=Law.choices, default=Law.GST)
    category = models.CharField(max_length=8, choices=Category.choices, default=Category.QUERY)
    title = models.CharField("Subject / issue in brief", max_length=200,
                             help_text="e.g. Mismatch between GSTR-3B and GSTR-2B ITC, FY 2023-24")
    form_no = models.CharField("Form", max_length=40, blank=True, help_text="e.g. ASMT-10, DRC-01, 143(2), 148A")
    section = models.CharField("Section / rule", max_length=80, blank=True)
    reference_no = models.CharField("Notice / reference no.", max_length=80, blank=True)
    din = models.CharField("DIN", max_length=40, blank=True,
                           help_text="Document Identification Number printed on the notice, if any.")
    period = models.CharField("Assessment year / period", max_length=40, blank=True,
                              help_text="e.g. AY 2024-25, FY 2023-24, Apr 2023 – Mar 2024")
    authority = models.CharField("Issued by", max_length=200, blank=True,
                                 help_text="Officer, ward / range / circle, jurisdiction")
    issued_on = models.DateField("Date of notice")
    received_on = models.DateField("Received / served on", default=timezone.localdate)
    mode = models.CharField("Received by", max_length=6, choices=Mode.choices, default=Mode.PORTAL)
    reply_due = models.DateField("Reply due by", null=True, blank=True)
    extended_to = models.DateField("Extension granted to", null=True, blank=True)
    tax_amount = models.DecimalField("Tax / amount involved (₹)", max_digits=14, decimal_places=2, null=True, blank=True)
    interest = models.DecimalField("Interest (₹)", max_digits=14, decimal_places=2, null=True, blank=True)
    penalty = models.DecimalField("Penalty / late fee (₹)", max_digits=14, decimal_places=2, null=True, blank=True)
    risk = models.CharField(max_length=6, choices=Risk.choices, default=Risk.MEDIUM)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.NEW, db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="notices", verbose_name="Handled by")
    partner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="notices_reviewed", verbose_name="Partner / reviewer")
    summary = models.TextField("What the department asks / alleges", blank=True)
    our_view = models.TextField("Our view / line of reply", blank=True)
    replied_on = models.DateField("Reply filed on", null=True, blank=True)
    reply_ack = models.CharField("Reply acknowledgement no.", max_length=80, blank=True)
    order_on = models.DateField("Order dated", null=True, blank=True)
    order_ref = models.CharField("Order no. / DIN", max_length=80, blank=True)
    order_amount = models.DecimalField("Demand confirmed (₹)", max_digits=14, decimal_places=2, null=True, blank=True)
    outcome = models.TextField(blank=True)
    appeal_due = models.DateField("Appeal to be filed by", null=True, blank=True)
    follows = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="follow_ups",
                                verbose_name="Arising from")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-received_on", "-pk"]
        indexes = [models.Index(fields=["status", "reply_due"])]

    def __str__(self):
        return f"{self.form_no or self.get_category_display()} – {self.client.name}"

    def get_absolute_url(self):
        return reverse("notices:detail", args=[self.pk])

    # ── deadlines ──
    @property
    def due(self):
        """The date the reply is actually due: the extension if granted."""
        return self.extended_to or self.reply_due

    @property
    def is_open(self):
        return self.status != self.Status.CLOSED

    @property
    def reply_pending(self):
        return self.status in self.REPLY_PENDING

    def days_left(self, today=None):
        if not self.due:
            return None
        return (self.due - (today or timezone.localdate())).days

    @property
    def deadline(self):
        """(date, what) of the next deadline the office must meet, or (None, '')."""
        if self.reply_pending and self.due:
            return self.due, "Reply"
        if self.status == self.Status.ORDER and self.appeal_due:
            return self.appeal_due, "Appeal"
        nxt = self.hearings.filter(on__gte=timezone.localdate()).order_by("on").first() \
            if self.status in (self.Status.FILED, self.Status.HEARING) else None
        if nxt:
            return nxt.on, "Hearing"
        return None, ""

    @property
    def tone(self):
        if not self.is_open:
            return "grey"
        when, _ = self.deadline
        if when is None:
            return "blue"
        d = (when - timezone.localdate()).days
        return "red" if d < 0 else "amber" if d <= 3 else "blue" if d > 7 else "purple"

    @property
    def total_amount(self):
        return sum((x or 0) for x in (self.tax_amount, self.interest, self.penalty))

    @property
    def din_missing(self):
        """Income-tax communications must carry a DIN (CBDT Circular 19/2019) — worth checking on the portal."""
        return self.law in (self.Law.INCOME_TAX, self.Law.TDS) and not self.din

    def default_appeal_due(self):
        """Default limitation from the order date — GST: 3 months (s.107(1) CGST Act); income tax / TDS: 30 days.
        Always verify against the date the order was served and the law in force."""
        if not self.order_on:
            return None
        if self.law == self.Law.GST:
            return add_months(self.order_on, 3)
        if self.law in (self.Law.INCOME_TAX, self.Law.TDS):
            return self.order_on + timedelta(days=30)
        return None

    def clean(self):
        errors = {}
        if self.issued_on and self.received_on and self.received_on < self.issued_on:
            errors["received_on"] = "Cannot be before the date of the notice."
        if self.issued_on and self.reply_due and self.reply_due < self.issued_on:
            errors["reply_due"] = "Cannot be before the date of the notice."
        if self.extended_to and self.reply_due and self.extended_to < self.reply_due:
            errors["extended_to"] = "An extension must be later than the original due date."
        if self.gst_registration_id and self.client_id and self.gst_registration.client_id != self.client_id:
            errors["gst_registration"] = "This GSTIN belongs to another client."
        if self.order_on and self.issued_on and self.order_on < self.issued_on:
            errors["order_on"] = "Cannot be before the date of the notice."
        for f in ("tax_amount", "interest", "penalty", "order_amount"):
            v = getattr(self, f)
            if v is not None and v < 0:
                errors[f] = "Cannot be negative."
        self.din = (self.din or "").strip().upper()
        if errors:
            raise ValidationError(errors)


class Hearing(models.Model):
    class Mode(models.TextChoices):
        PERSONAL = "PERSONAL", "In person"
        VIDEO = "VIDEO", "Video conference / e-hearing"
        WRITTEN = "WRITTEN", "Written submission only"

    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name="hearings")
    on = models.DateField("Hearing date")
    at_time = models.TimeField("Time", null=True, blank=True)
    mode = models.CharField(max_length=8, choices=Mode.choices, default=Mode.PERSONAL)
    venue = models.CharField(max_length=200, blank=True)
    attended_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="hearings", verbose_name="Attending")
    outcome = models.TextField("What happened", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["on", "at_time"]

    def __str__(self):
        return f"Hearing {self.on:%d-%m-%Y} – {self.notice}"

    @property
    def when(self):
        return f"{self.on:%d-%m-%Y}" + (f" {self.at_time:%H:%M}" if self.at_time else "")


class NoticeEvent(models.Model):
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    from_status = models.CharField(max_length=8, blank=True)
    to_status = models.CharField(max_length=8, blank=True)
    text = models.CharField(max_length=255)

    class Meta:
        ordering = ["-at", "-pk"]


def _upload_to(instance, filename):
    return f"{instance.notice_id}/{filename}"


class NoticeDocument(models.Model):
    class Kind(models.TextChoices):
        NOTICE = "NOTICE", "Notice"
        CLIENT = "CLIENT", "Client documents"
        REPLY = "REPLY", "Reply / submission"
        ACK = "ACK", "Acknowledgement"
        ORDER = "ORDER", "Order"
        OTHER = "OTHER", "Other"

    ALLOWED = (".pdf", ".jpg", ".jpeg", ".png", ".xlsx", ".xls", ".csv", ".docx", ".doc", ".zip", ".txt")
    MAX_MB = 25

    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField(max_length=6, choices=Kind.choices, default=Kind.NOTICE)
    file = models.FileField(upload_to=_upload_to, storage=notice_storage, max_length=300)
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "-uploaded_at"]

    def __str__(self):
        return self.name
