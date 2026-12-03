"""
Phase 3 — messages to clients and staff.

MailSettings     how the office mailbox sends (Gmail first; Outlook / any SMTP possible). The PASSWORD IS NOT
                 STORED HERE: it is read from OFFICE_SMTP_PASSWORD in config.env (or the server's environment),
                 so it never sits in the database or in its backups.
MessageTemplate  the wording of every automatic message, per channel, editable by the office.
"""
import os

from django.core.exceptions import ValidationError
from django.db import models

PROVIDERS = {
    "GMAIL": ("smtp.gmail.com", 587),
    "OUTLOOK": ("smtp.office365.com", 587),
}


class MailSettings(models.Model):
    class Provider(models.TextChoices):
        GMAIL = "GMAIL", "Gmail / Google Workspace"
        OUTLOOK = "OUTLOOK", "Outlook / Microsoft 365"
        OTHER = "OTHER", "Other mail server (SMTP)"

    enabled = models.BooleanField("Send emails", default=False,
                                  help_text="Off: emails wait in the Outbox. On: queued emails go out automatically.")
    test_mode = models.BooleanField(
        default=True, help_text="Every email goes to the test address below instead of the client. "
                                "Keep this on until a few test emails look right.")
    test_address = models.EmailField(blank=True, help_text="Office address that receives all emails in test mode.")
    provider = models.CharField(max_length=8, choices=Provider.choices, default=Provider.GMAIL)
    smtp_host = models.CharField("Mail server", max_length=120, blank=True, help_text="Only for 'Other'.")
    smtp_port = models.PositiveIntegerField(default=587)
    username = models.CharField("Mailbox (login)", max_length=120, blank=True,
                                help_text="The full email address of the office mailbox.")
    from_name = models.CharField("Sender name", max_length=80, default="Niraj Singh & Co.")
    reply_to = models.EmailField(blank=True, help_text="Optional: where client replies should go.")
    bcc_office = models.EmailField("Copy to (BCC)", blank=True,
                                   help_text="Optional: a copy of every client email, for the office record.")
    send_from_hour = models.PositiveSmallIntegerField(default=9, help_text="Emails go out only between these hours")
    send_until_hour = models.PositiveSmallIntegerField(default=19)
    daily_limit = models.PositiveIntegerField(
        default=300, help_text="Most emails per day. Gmail allows about 500 a day (Google Workspace 2,000).")
    daily_report_enabled = models.BooleanField("Email the daily report", default=True)
    daily_report_hour = models.PositiveSmallIntegerField(default=19, help_text="Hour of the day (0–23)")
    daily_report_to = models.CharField(max_length=255, blank=True,
                                       help_text="Comma-separated. Blank = every active Partner with an email address.")
    last_test = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        verbose_name = "mail settings"
        verbose_name_plural = "mail settings"

    def __str__(self):
        return "Mail settings"

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()

    @property
    def host(self):
        return PROVIDERS.get(self.provider, (self.smtp_host, self.smtp_port))[0]

    @property
    def port(self):
        return PROVIDERS.get(self.provider, (self.smtp_host, self.smtp_port))[1]

    @staticmethod
    def password():
        return os.environ.get("OFFICE_SMTP_PASSWORD", "")

    @property
    def ready(self):
        """(ok, reason) — can emails be sent at all?"""
        if not self.enabled:
            return False, "Email sending is switched off"
        if not (self.username and self.host):
            return False, "The mailbox / mail server is not filled in"
        if not self.password():
            return False, "OFFICE_SMTP_PASSWORD is not set in config.env"
        if self.test_mode and not self.test_address:
            return False, "Test mode is on but there is no test address"
        return True, ""

    def clean(self):
        errors = {}
        for f in ("send_from_hour", "send_until_hour", "daily_report_hour"):
            if getattr(self, f) > 23:
                errors[f] = "0 to 23."
        if self.send_until_hour <= self.send_from_hour:
            errors["send_until_hour"] = "Must be later than the start hour."
        if self.provider == self.Provider.OTHER and not self.smtp_host:
            errors["smtp_host"] = "Give the mail server name."
        if self.enabled and self.test_mode and not self.test_address:
            errors["test_address"] = "Needed while test mode is on."
        if errors:
            raise ValidationError(errors)


class MessageTemplate(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        WHATSAPP = "WHATSAPP", "WhatsApp"

    kind = models.CharField(max_length=10)  # OutgoingMessage.Kind value
    channel = models.CharField(max_length=8, choices=Channel.choices)
    subject = models.CharField(max_length=200, blank=True, help_text="Email only")
    body = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "channel"]
        constraints = [models.UniqueConstraint(fields=["kind", "channel"], name="uniq_template_kind_channel")]

    def __str__(self):
        return f"{self.kind} · {self.get_channel_display()}"

    def clean(self):
        from apps.comms.render import unknown_placeholders

        bad = unknown_placeholders(self.subject + " " + self.body)
        if bad:
            raise ValidationError(f"Unknown placeholder(s): {', '.join('{' + b + '}' for b in bad)}. "
                                  f"Use only those listed on the page.")
