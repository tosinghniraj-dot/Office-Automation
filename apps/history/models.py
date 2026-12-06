"""
Work history brought over from MyTask (or any earlier register), kept as an archive.

History records are separate from live tasks on purpose: they never create reminders, never move the work engine
and never change allocation. They answer "what was done for this client, when, by whom, with which ARN" and are
shown on the client page, searchable and exportable. Each import is a batch that a Partner can remove as a whole.
"""
import hashlib

from django.conf import settings
from django.db import models
from django.urls import reverse


class ImportBatch(models.Model):
    file_name = models.CharField(max_length=200)
    source = models.CharField(max_length=40, default="MyTask")
    mapping = models.JSONField(default=dict, help_text="Which column of the file went into which field")
    rows_read = models.PositiveIntegerField(default=0)
    rows_imported = models.PositiveIntegerField(default=0)
    rows_duplicate = models.PositiveIntegerField(default=0)
    rows_unmatched = models.PositiveIntegerField(default=0, help_text="Imported without a matching client")
    imported_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-imported_at"]

    def __str__(self):
        return f"{self.file_name} ({self.imported_at:%d-%m-%Y})"


class HistoryRecord(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="records")
    client = models.ForeignKey("clients.Client", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="history")
    file_no = models.CharField(max_length=20, blank=True, db_index=True)
    client_name = models.CharField(max_length=200, blank=True)
    work = models.CharField("Work / task", max_length=200)
    service = models.ForeignKey("compliance.Service", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="history")
    period = models.CharField(max_length=60, blank=True)
    due_date = models.DateField(null=True, blank=True)
    completed_on = models.DateField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=60, blank=True)
    staff_name = models.CharField(max_length=120, blank=True)
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="history")
    arn = models.CharField("ARN / acknowledgement", max_length=80, blank=True)
    hours = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    remarks = models.TextField(blank=True)
    fingerprint = models.CharField(max_length=40, unique=True, editable=False,
                                   help_text="Same client, work, period, dates and ARN = the same record")

    class Meta:
        ordering = ["-completed_on", "-due_date", "pk"]

    def __str__(self):
        return f"{self.client_name or self.file_no} · {self.work} · {self.period}"

    def get_absolute_url(self):
        return reverse("history:list") + f"?client={self.client_id or ''}"

    @property
    def on_time(self):
        if self.completed_on and self.due_date:
            return self.completed_on <= self.due_date
        return None

    @staticmethod
    def make_fingerprint(file_no, client_name, work, period, due_date, completed_on, arn):
        key = "|".join(str(x or "").strip().lower() for x in
                       (file_no or client_name, work, period, due_date, completed_on, arn))
        return hashlib.sha1(key.encode("utf-8")).hexdigest()
