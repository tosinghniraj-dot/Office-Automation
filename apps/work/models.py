"""
Phase 2 — the work engine.

Task           one compliance item of one client for one period (e.g. GSTR-3B of M3 for Apr 2026)
TaskEvent      everything that happened to a task (stage changes, allocation, notes) — the task's history
TimeEntry      minutes spent, against a task or a client; staff edit until the Partner approves and locks
DocumentType   editable list of documents clients send ("Sales register", "Bank statement"...)
InOutEntry     the In-Out register: logging data received is THE trigger that moves waiting tasks forward
OutgoingMessage  queue of client / staff messages. Email is sent by apps.comms.sender once Mail settings are
               complete; WhatsApp is click-to-send (staff open it in WhatsApp and mark it sent); SMS is for staff
               only and not in use (DLT pending).
"""
from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client
from apps.compliance.models import ClientService, Service

User = settings.AUTH_USER_MODEL


class Stage(models.TextChoices):
    WAITING = "WAITING", "Waiting for client data"
    RECEIVED = "RECEIVED", "Data received"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    REVIEW = "REVIEW", "Review / sign-off"
    COMPLETED = "COMPLETED", "Completed"
    NOT_REQUIRED = "NOT_REQUIRED", "Not required"


OPEN_STAGES = [Stage.WAITING, Stage.RECEIVED, Stage.IN_PROGRESS, Stage.REVIEW]
STAGE_TONE = {
    Stage.WAITING: "amber", Stage.RECEIVED: "blue", Stage.IN_PROGRESS: "purple",
    Stage.REVIEW: "teal", Stage.COMPLETED: "green", Stage.NOT_REQUIRED: "grey",
}


class Task(models.Model):
    client_service = models.ForeignKey(ClientService, on_delete=models.CASCADE, related_name="tasks")
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="tasks")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="tasks")
    period_key = models.CharField(max_length=10)
    period_label = models.CharField(max_length=60)
    period_start = models.DateField()
    period_end = models.DateField()
    statutory_date = models.DateField(help_text="Due date by the catalogue rule")
    due_date = models.DateField(db_index=True, help_text="Due date after any extension")
    stage = models.CharField(max_length=12, choices=Stage.choices, default=Stage.WAITING, db_index=True)

    assigned_to = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks")
    reviewer = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="review_tasks")
    allocation_reason = models.CharField(max_length=255, blank=True)
    allocation_locked = models.BooleanField(default=False, help_text="Set by a Partner override; automation will not move it.")

    data_received_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    timer_started_at = models.DateTimeField(null=True, blank=True)
    sent_for_review_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    filing_reference = models.CharField("ARN / acknowledgement no.", max_length=60, blank=True)
    filed_on = models.DateField(null=True, blank=True)
    reminders_stopped = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "client__name"]
        constraints = [models.UniqueConstraint(fields=["client_service", "period_key"], name="uniq_task_period")]
        indexes = [models.Index(fields=["stage", "due_date"])]

    def __str__(self):
        return f"{self.service.name} – {self.client.name} – {self.period_label}"

    def get_absolute_url(self):
        return reverse("work:task", args=[self.pk])

    @property
    def gst_registration(self):
        return self.client_service.gst_registration

    @property
    def is_open(self):
        return self.stage in OPEN_STAGES

    @property
    def tone(self):
        return STAGE_TONE.get(self.stage, "grey")

    def days_left(self, today=None):
        return (self.due_date - (today or timezone.localdate())).days

    @property
    def is_overdue(self):
        return self.is_open and self.due_date < timezone.localdate()

    @property
    def logged_minutes(self):
        return sum(t.minutes for t in self.time_entries.all())


class TaskEvent(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(default=timezone.now)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    from_stage = models.CharField(max_length=12, blank=True)
    to_stage = models.CharField(max_length=12, blank=True)
    text = models.CharField(max_length=255)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return self.text


class TimeEntry(models.Model):
    class Kind(models.TextChoices):
        STANDARD = "STANDARD", "Standard time"
        EXTRA = "EXTRA", "Extra time"
        MANUAL = "MANUAL", "Manual entry"

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="time_entries")
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.SET_NULL, related_name="time_entries")
    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.PROTECT, related_name="time_entries")
    date = models.DateField(default=timezone.localdate, db_index=True)
    minutes = models.PositiveIntegerField()
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.MANUAL)
    description = models.CharField(max_length=255, blank=True)
    billable = models.BooleanField(default=True)
    approved = models.BooleanField(default=False)
    approved_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name_plural = "time entries"

    def __str__(self):
        from apps.work.timefmt import hm

        return f"{self.user} {hm(self.minutes)} on {self.date:%d-%m-%Y}"


class DocumentType(models.Model):
    name = models.CharField(max_length=80, unique=True)
    services = models.ManyToManyField(
        Service, blank=True, related_name="document_types",
        help_text="Work this document is for. Receiving it moves the waiting tasks of these services.",
    )
    keywords = models.CharField(
        max_length=255, blank=True,
        help_text="Comma-separated words that, in a client's email subject or file names, suggest this document "
                  "(e.g. sales, gstr1, outward). Used to pre-fill Client mail.")
    is_active = models.BooleanField(default=True)
    order = models.PositiveSmallIntegerField(default=10)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class InOutEntry(models.Model):
    class Direction(models.TextChoices):
        IN = "IN", "Received from client (In)"
        OUT = "OUT", "Sent to client (Out)"

    class Mode(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        WHATSAPP = "WHATSAPP", "WhatsApp"
        HAND = "HAND", "By hand"
        COURIER = "COURIER", "Courier / post"
        PORTAL = "PORTAL", "Portal / download"
        DRIVE = "DRIVE", "Pen drive / cloud link"
        OTHER = "OTHER", "Other"

    at = models.DateTimeField(default=timezone.now)
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="inout")
    direction = models.CharField(max_length=3, choices=Direction.choices, default=Direction.IN)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.EMAIL)
    document_type = models.ForeignKey(DocumentType, on_delete=models.PROTECT, related_name="entries")
    period_key = models.CharField(max_length=10, blank=True, help_text="Optional, e.g. 2026-11. Blank = oldest waiting period.")
    description = models.CharField(max_length=255, blank=True)
    tasks = models.ManyToManyField(Task, blank=True, related_name="inout_entries")
    result = models.TextField(blank=True, help_text="What the system did with this entry")
    recorded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name = "In-Out register entry"
        verbose_name_plural = "In-Out register"

    def __str__(self):
        return f"{self.get_direction_display()} · {self.client.name} · {self.document_type}"


class OutgoingMessage(models.Model):
    """One message to a client or staff member. Duplicates are prevented by `dedupe_key`."""

    class Channel(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        WHATSAPP = "WHATSAPP", "WhatsApp"
        SMS = "SMS", "SMS (staff only)"

    class Kind(models.TextChoices):
        REMINDER = "REMINDER", "Data reminder"
        OVERDUE = "OVERDUE", "Overdue reminder"
        ESCALATION = "ESCALATION", "Escalation to Partner"
        ACK = "ACK", "Acknowledgement"
        STAFF = "STAFF", "Staff update"
        REPORT = "REPORT", "Daily report"
        ST_WORK = "ST_WORK", "Staff: work ready"
        ST_REVIEW = "ST_REVIEW", "Staff: review request"
        ST_RETURN = "ST_RETURN", "Staff: returned for correction"
        ST_DAY = "ST_DAY", "Staff: morning work list"
        ST_NOTICE = "ST_NOTICE", "Staff: notice deadline"
        ST_HEARING = "ST_HEARING", "Staff: notice hearing"
        NT_DOCS = "NT_DOCS", "Notice: documents from client"

    class Status(models.TextChoices):
        HELD = "HELD", "To send by hand"
        QUEUED = "QUEUED", "Queued for automatic sending"
        SENT = "SENT", "Sent"
        CANCELLED = "CANCELLED", "Cancelled"
        FAILED = "FAILED", "Failed"

    created_at = models.DateTimeField(auto_now_add=True)
    channel = models.CharField(max_length=8, choices=Channel.choices, default=Channel.EMAIL)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.HELD, db_index=True)
    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.CASCADE, related_name="messages")
    staff = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name="messages")
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.CASCADE, related_name="messages")
    to = models.CharField(max_length=255, blank=True)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    send_after = models.DateTimeField(default=timezone.now)
    dedupe_key = models.CharField(max_length=120, unique=True)
    cancel_reason = models.CharField(max_length=120, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_to = models.CharField(max_length=255, blank=True, help_text="Address actually used (test mode: the test address)")
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True)
    params = models.JSONField(default=dict, blank=True,
                              help_text="WhatsApp: the values filled into the approved Meta template")
    provider_message_id = models.CharField(max_length=128, blank=True, db_index=True,
                                           help_text="WhatsApp message id given by Meta")
    delivery_status = models.CharField(max_length=10, blank=True, help_text="WhatsApp: sent / delivered / read / failed")
    delivery_updated_at = models.DateTimeField(null=True, blank=True)
    email_message_id = models.CharField(max_length=255, blank=True, db_index=True,
                                        help_text="Email: the Message-ID it was sent with, to recognise replies")

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()} → {self.to or self.client or self.staff}"
