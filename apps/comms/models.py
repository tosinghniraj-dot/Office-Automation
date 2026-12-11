"""
Phase 3 — messages to clients and staff.

MailSettings     how the office mailbox sends (Gmail first; Outlook / any SMTP possible). The PASSWORD IS NOT
                 STORED HERE: it is read from OFFICE_SMTP_PASSWORD in config.env (or the server's environment),
                 so it never sits in the database or in its backups.
MessageTemplate  the wording of every automatic message, per channel, editable by the office. A WhatsApp template
                 can be linked to the template Meta approved, so it can go out automatically (Phase 3.5).
WhatsAppSettings how the WhatsApp Business Platform (Cloud API) sends. The ACCESS TOKEN IS NOT STORED HERE: it is
                 read from OFFICE_WHATSAPP_TOKEN in config.env, like the email password.
WhatsAppInbound  replies and status words received from clients (needs the webhook, i.e. a hosted address).
InboundEmail     an email from a client read from the office mailbox (IMAP, Phase 3.6), waiting to be recorded in
                 the In-Out register.
"""
import os
import re

from django.core.exceptions import ValidationError
from django.db import models

PROVIDERS = {
    "GMAIL": ("smtp.gmail.com", 587),
    "OUTLOOK": ("smtp.office365.com", 587),
}
IMAP_HOSTS = {"GMAIL": "imap.gmail.com", "OUTLOOK": "outlook.office365.com"}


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

    # Phase 3.6 — reading client emails (IMAP). Read-only: nothing in the mailbox is marked, moved or deleted.
    read_enabled = models.BooleanField(
        "Read client emails", default=False,
        help_text="Every few minutes, look in the office mailbox for emails from clients (or replies to the "
                  "office's emails) and list them under Client mail, to record in the In-Out register.")
    imap_host = models.CharField("Incoming mail server (IMAP)", max_length=120, blank=True, help_text="Only for 'Other'.")
    imap_folder = models.CharField("Folder to read", max_length=80, default="INBOX")
    read_every_minutes = models.PositiveSmallIntegerField("Read every (minutes)", default=5)
    save_attachments = models.BooleanField(
        default=True, help_text="Keep a copy of the client's attachments on this server, to open from the app.")
    attachment_limit_mb = models.PositiveSmallIntegerField("Largest email to copy (MB)", default=25)
    imap_uidvalidity = models.CharField(max_length=20, blank=True, editable=False)
    imap_last_uid = models.PositiveBigIntegerField(default=0, editable=False)
    last_read_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_read_result = models.CharField(max_length=255, blank=True, editable=False)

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
    def incoming_host(self):
        return IMAP_HOSTS.get(self.provider, self.imap_host)

    @property
    def read_ready(self):
        """(ok, reason) — can the mailbox be read?"""
        if not self.read_enabled:
            return False, "Reading client emails is switched off"
        if self.provider == self.Provider.OUTLOOK:
            return False, ("Microsoft 365 allows mailbox reading only with Microsoft sign-in (OAuth), which is not "
                           "supported yet — use Gmail / Google Workspace, or another IMAP server")
        if not (self.username and self.incoming_host):
            return False, "The mailbox / incoming mail server is not filled in"
        if not self.password():
            return False, "OFFICE_SMTP_PASSWORD is not set in config.env"
        return True, ""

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
        if self.read_enabled and self.provider == self.Provider.OTHER and not self.imap_host:
            errors["imap_host"] = "Give the incoming (IMAP) mail server name."
        if not 1 <= self.read_every_minutes <= 60:
            errors["read_every_minutes"] = "1 to 60."
        if not 1 <= self.attachment_limit_mb <= 50:
            errors["attachment_limit_mb"] = "1 to 50."
        if errors:
            raise ValidationError(errors)


class MessageTemplate(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        WHATSAPP = "WHATSAPP", "WhatsApp"
        SMS = "SMS", "SMS (staff)"

    kind = models.CharField(max_length=10)  # OutgoingMessage.Kind value
    channel = models.CharField(max_length=8, choices=Channel.choices)
    subject = models.CharField(max_length=200, blank=True, help_text="Email only")
    body = models.TextField()
    wa_template_name = models.CharField(
        "Approved Meta template name", max_length=512, blank=True,
        help_text="WhatsApp only: the name under which Meta approved exactly the text shown on this page, "
                  "e.g. data_reminder. Blank = this message stays click-to-send.")
    wa_language = models.CharField(
        "Template language code", max_length=10, default="en",
        help_text="As chosen in Meta when the template was created, e.g. en, en_US, hi.")
    dlt_template_id = models.CharField(
        "DLT template ID", max_length=30, blank=True,
        help_text="SMS only: the ID under which the DLT portal approved exactly the text shown on this page. "
                  "Blank = this alert goes by email instead.")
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
        if self.channel == self.Channel.SMS:
            from apps.comms.sms import dlt_problems

            self.dlt_template_id = "".join(self.dlt_template_id.split())
            if self.dlt_template_id and not self.dlt_template_id.isdigit():
                raise ValidationError({"dlt_template_id": "Digits only, as shown on the DLT portal."})
            problems = dlt_problems(self.body)
            if problems:
                raise ValidationError({"body": problems})
        if self.wa_template_name:
            from apps.comms.whatsapp import TEMPLATE_NAME_RE, meta_problems

            if not TEMPLATE_NAME_RE.match(self.wa_template_name):
                raise ValidationError({"wa_template_name": "Meta template names use only small letters, digits "
                                                           "and underscores, e.g. data_reminder."})
            problems = meta_problems(self.body)
            if problems:
                raise ValidationError({"body": problems})


class WhatsAppSettings(models.Model):
    """One row. WhatsApp Business Platform (Cloud API, by Meta) — no middleman provider."""

    enabled = models.BooleanField(
        "Send WhatsApp automatically", default=False,
        help_text="Off: every WhatsApp message stays click-to-send in the Outbox. On: messages to clients who have "
                  "agreed to WhatsApp, whose template is approved by Meta, go out automatically.")
    test_mode = models.BooleanField(
        default=True, help_text="Every WhatsApp message goes to the test number below instead of the client.")
    test_number = models.CharField(
        max_length=15, blank=True, help_text="10-digit office mobile that receives all messages in test mode. It "
                                             "must be added as a recipient in Meta while the app is in development.")
    phone_number_id = models.CharField(
        "Phone number ID", max_length=30, blank=True,
        help_text="From Meta → WhatsApp → API setup (a long number; not the mobile number itself).")
    business_account_id = models.CharField("WhatsApp Business Account ID", max_length=30, blank=True,
                                           help_text="For reference only.")
    api_version = models.CharField("Graph API version", max_length=8, default="v23.0",
                                   help_text="As shown on Meta's API setup page, e.g. v23.0.")
    send_from_hour = models.PositiveSmallIntegerField(default=9, help_text="Messages go out only between these hours")
    send_until_hour = models.PositiveSmallIntegerField(default=19)
    daily_limit = models.PositiveIntegerField(
        default=200, help_text="Most messages per day. A new WhatsApp number may start clients' conversations with "
                               "about 250 people a day; Meta raises this as quality stays good.")
    last_test = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        verbose_name = "WhatsApp settings"
        verbose_name_plural = "WhatsApp settings"

    def __str__(self):
        return "WhatsApp settings"

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()

    @staticmethod
    def token():
        return os.environ.get("OFFICE_WHATSAPP_TOKEN", "")

    @property
    def ready(self):
        """(ok, reason) — can WhatsApp messages be sent automatically at all?"""
        if not self.enabled:
            return False, "Automatic WhatsApp is switched off"
        if not self.phone_number_id:
            return False, "The Phone number ID is not filled in"
        if not self.token():
            return False, "OFFICE_WHATSAPP_TOKEN is not set in config.env"
        if self.test_mode and not self.test_number:
            return False, "Test mode is on but there is no test number"
        return True, ""

    def clean(self):
        from apps.core.india import MOBILE_RE

        errors = {}
        for f in ("send_from_hour", "send_until_hour"):
            if getattr(self, f) > 23:
                errors[f] = "0 to 23."
        if self.send_until_hour <= self.send_from_hour:
            errors["send_until_hour"] = "Must be later than the start hour."
        self.test_number = "".join(ch for ch in self.test_number if ch.isdigit())[-10:]
        if self.test_number and not MOBILE_RE.match(self.test_number):
            errors["test_number"] = "Enter a 10-digit Indian mobile number."
        if self.phone_number_id and not self.phone_number_id.isdigit():
            errors["phone_number_id"] = "Digits only."
        if not re.match(r"^v\d{1,2}\.\d$", self.api_version or ""):
            errors["api_version"] = "Like v23.0."
        if self.enabled and self.test_mode and not self.test_number:
            errors["test_number"] = "Needed while test mode is on."
        if self.enabled and not self.phone_number_id:
            errors["phone_number_id"] = "Needed to send."
        if errors:
            raise ValidationError(errors)


class WhatsAppInbound(models.Model):
    """A message a client sent to the office WhatsApp number (received through the webhook)."""

    wa_message_id = models.CharField(max_length=128, unique=True)
    from_number = models.CharField(max_length=20)
    client = models.ForeignKey("clients.Client", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="whatsapp_replies")
    received_at = models.DateTimeField()
    kind = models.CharField(max_length=20, help_text="text, button, image, document …")
    text = models.TextField(blank=True)
    handled = models.BooleanField(default=False)
    handled_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-received_at", "-pk"]
        verbose_name = "WhatsApp reply"

    def __str__(self):
        return f"{self.from_number}: {self.text[:40]}"


class InboundEmail(models.Model):
    """An email from a client, read from the office mailbox. Only mail from a known client address, or a reply to an
    email the app sent, is kept — the rest of the mailbox is never copied."""

    class Status(models.TextChoices):
        NEW = "NEW", "To record"
        RECORDED = "RECORDED", "Recorded in In-Out register"
        IGNORED = "IGNORED", "Ignored"

    message_id = models.CharField(max_length=255, unique=True)
    imap_uid = models.PositiveBigIntegerField(default=0)
    received_at = models.DateTimeField(db_index=True)
    from_address = models.CharField(max_length=254)
    from_name = models.CharField(max_length=120, blank=True)
    subject = models.CharField(max_length=255, blank=True)
    body_text = models.TextField(blank=True)
    attachments = models.JSONField(default=list, blank=True, help_text="[{name, size, path}] — path empty if not kept")
    client = models.ForeignKey("clients.Client", null=True, blank=True, on_delete=models.SET_NULL, related_name="emails_in")
    task = models.ForeignKey("work.Task", null=True, blank=True, on_delete=models.SET_NULL, related_name="emails_in",
                             help_text="The task whose reminder this email replies to")
    match_note = models.CharField(max_length=160, blank=True)
    suggested_document = models.ForeignKey("work.DocumentType", null=True, blank=True, on_delete=models.SET_NULL,
                                           related_name="+")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.NEW, db_index=True)
    inout_entry = models.ForeignKey("work.InOutEntry", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    handled_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    handled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at", "-pk"]
        verbose_name = "client email"

    def __str__(self):
        return f"{self.from_address}: {self.subject[:60]}"


class StaffAlertSettings(models.Model):
    """One row. Alerts to staff about their own work — by email (Mail settings) or SMS (after DLT registration).
    SMS is never used for clients (office policy)."""

    class Method(models.TextChoices):
        GET = "GET", "GET (values in the address)"
        POST_FORM = "POST_FORM", "POST (form)"
        POST_JSON = "POST_JSON", "POST (JSON)"

    work_ready = models.BooleanField("Work ready for you", default=True,
                                     help_text="Data received (or work moved to you) — to the person allocated.")
    review_request = models.BooleanField("Review requested", default=True, help_text="To the reviewer.")
    returned = models.BooleanField("Returned for correction", default=True, help_text="To the person allocated.")
    morning_list = models.BooleanField("Morning work list", default=True,
                                       help_text="Each working morning: due today, overdue, for review, open.")
    morning_hour = models.PositiveSmallIntegerField(default=9)

    sms_enabled = models.BooleanField(
        "Send SMS to staff", default=False,
        help_text="Only after DLT registration. Off: staff who chose SMS get their alerts by email.")
    sms_test_mode = models.BooleanField(
        "SMS test mode", default=True, help_text="Every SMS goes to the test mobile below instead of the staff member.")
    sms_test_mobile = models.CharField("Test mobile", max_length=15, blank=True)
    dlt_entity_id = models.CharField("DLT principal entity ID", max_length=30, blank=True,
                                     help_text="The firm's PE ID on the DLT portal (digits).")
    sender_id = models.CharField("Sender ID (header)", max_length=6, blank=True,
                                 help_text="6 letters approved on DLT, e.g. NSCOCA.")
    gateway_url = models.URLField("SMS provider's address", max_length=300, blank=True,
                                  help_text="From the SMS provider's API page; must begin with https://")
    gateway_method = models.CharField("How the provider takes a message", max_length=9, choices=Method.choices,
                                      default=Method.GET)
    gateway_params = models.TextField(
        "Values to send", blank=True,
        help_text="One per line, name=value, as the provider's API page shows. Use {api_key}, {mobile} (10 digits), "
                  "{mobile91} (with 91), {message}, {template_id}, {sender_id}, {entity_id}.")
    gateway_key_header = models.CharField(
        "API key header", max_length=60, blank=True,
        help_text="If the provider wants the key in a header (e.g. authorization), its name; else leave blank and "
                  "use {api_key} in the values.")
    success_text = models.CharField(
        "Reply that means success", max_length=60, blank=True,
        help_text="Optional: text the provider's reply contains when the SMS is accepted, e.g. success.")
    send_from_hour = models.PositiveSmallIntegerField(default=9)
    send_until_hour = models.PositiveSmallIntegerField(default=20)
    daily_limit = models.PositiveIntegerField("SMS daily limit", default=100)
    last_test = models.CharField(max_length=255, blank=True, editable=False)

    PARAM_NAMES = ("api_key", "mobile", "mobile91", "message", "template_id", "sender_id", "entity_id")

    class Meta:
        verbose_name = "Staff alert settings"
        verbose_name_plural = "Staff alert settings"

    def __str__(self):
        return "Staff alert settings"

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()

    @staticmethod
    def api_key():
        return os.environ.get("OFFICE_SMS_API_KEY", "")

    def params(self):
        """[(name, value-with-placeholders)] from the 'Values to send' box."""
        out = []
        for line in (self.gateway_params or "").splitlines():
            if line.strip() and "=" in line:
                k, v = line.split("=", 1)
                out.append((k.strip(), v.strip()))
        return out

    @property
    def sms_ready(self):
        if not self.sms_enabled:
            return False, "SMS to staff is switched off"
        if not (self.gateway_url and self.params()):
            return False, "The SMS provider's address and values are not filled in"
        if not self.api_key():
            return False, "OFFICE_SMS_API_KEY is not set in config.env"
        if not (self.sender_id and self.dlt_entity_id):
            return False, "Sender ID and DLT entity ID are needed"
        if self.sms_test_mode and not self.sms_test_mobile:
            return False, "Test mode is on but there is no test mobile"
        return True, ""

    def clean(self):
        from apps.core.india import MOBILE_RE

        errors = {}
        for f in ("send_from_hour", "send_until_hour", "morning_hour"):
            if getattr(self, f) > 23:
                errors[f] = "0 to 23."
        if self.send_until_hour <= self.send_from_hour:
            errors["send_until_hour"] = "Must be later than the start hour."
        self.sms_test_mobile = "".join(ch for ch in self.sms_test_mobile if ch.isdigit())[-10:]
        if self.sms_test_mobile and not MOBILE_RE.match(self.sms_test_mobile):
            errors["sms_test_mobile"] = "Enter a 10-digit Indian mobile number."
        self.sender_id = (self.sender_id or "").strip().upper()
        if self.sender_id and not re.match(r"^[A-Z]{6}$", self.sender_id):
            errors["sender_id"] = "Exactly 6 letters."
        self.dlt_entity_id = "".join(self.dlt_entity_id.split())
        if self.dlt_entity_id and not self.dlt_entity_id.isdigit():
            errors["dlt_entity_id"] = "Digits only."
        if self.gateway_url and not self.gateway_url.lower().startswith("https://"):
            errors["gateway_url"] = "Must begin with https:// (the API key must not travel unencrypted)."
        names = []
        for line in (self.gateway_params or "").splitlines():
            if line.strip() and "=" not in line:
                errors["gateway_params"] = f"Each line is name=value: '{line.strip()[:40]}'."
                break
        for _, v in self.params():
            names += re.findall(r"\{([a-zA-Z0-9_]+)\}", v)
        bad = sorted(set(names) - set(self.PARAM_NAMES))
        if bad and "gateway_params" not in errors:
            errors["gateway_params"] = "Unknown: " + ", ".join("{" + b + "}" for b in bad)
        elif self.gateway_params and "message" not in names and "gateway_params" not in errors:
            errors["gateway_params"] = "One value must be {message}."
        if self.sms_enabled:
            for f in ("gateway_url", "gateway_params", "sender_id", "dlt_entity_id"):
                if not getattr(self, f) and f not in errors:
                    errors[f] = "Needed to send SMS."
            if self.sms_test_mode and not self.sms_test_mobile:
                errors["sms_test_mobile"] = "Needed while test mode is on."
        if errors:
            raise ValidationError(errors)
