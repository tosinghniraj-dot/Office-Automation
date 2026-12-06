"""Phase 3 — templates, the email engine and its safety rules, click-to-send WhatsApp, reports."""
import os
from datetime import date, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comms import sender
from apps.comms.models import MailSettings, MessageTemplate
from apps.comms.render import render, unknown_placeholders
from apps.reports.daily import queue_daily_report
from apps.work import automation, workflow
from apps.work.models import OutgoingMessage, Stage, Task

from .test_work import TODAY, EngineBase

IST = ZoneInfo("Asia/Kolkata")
NOON = datetime(2026, 12, 4, 12, 0, tzinfo=IST)
# Automation runs in these tests happen before office hours, so nothing is sent until a test calls the sender
# itself — the results must not depend on the time of day at which the tests are run.
EARLY = datetime(2026, 12, 4, 7, 0, tzinfo=IST)


def run_automation_before_hours():
    """Run the automation at EARLY; what it queues is due from EARLY (the model's send_after default reads the
    real clock, which a frozen timezone.now does not reach)."""
    automation.run(today=TODAY, force=True, backup=False, now=EARLY)
    OutgoingMessage.objects.update(send_after=EARLY)


def setup_mail(**kw):
    cfg = MailSettings.get()
    values = dict(enabled=True, test_mode=False, username="office@example.com", test_address="test@example.com")
    values.update(kw)
    for k, v in values.items():
        setattr(cfg, k, v)
    cfg.save()
    return cfg


@mock.patch.dict(os.environ, {"OFFICE_SMTP_PASSWORD": "app-password"})
@mock.patch("django.utils.timezone.now", new=lambda: EARLY)  # the clock stands at EARLY; tests send at NOON
class EmailEngineTests(EngineBase):
    def test_nothing_sent_until_set_up(self):
        run_automation_before_hours()
        m = OutgoingMessage.objects.get(kind="REMINDER")
        self.assertEqual(m.status, OutgoingMessage.Status.HELD)  # email off → waits in the Outbox
        self.assertEqual(sender.send_queued(NOON)["skipped"], "Email sending is switched off")
        self.assertEqual(len(mail.outbox), 0)

    def test_sends_queued_reminder_and_whatsapp_stays_click_to_send(self):
        setup_mail()
        self.c.mobile = "9876543210"
        self.c.save()
        run_automation_before_hours()
        email = OutgoingMessage.objects.get(kind="REMINDER", channel="EMAIL")
        wa = OutgoingMessage.objects.get(kind="REMINDER", channel="WHATSAPP")
        self.assertEqual(wa.status, OutgoingMessage.Status.HELD)
        self.assertEqual(email.status, OutgoingMessage.Status.QUEUED)
        result = sender.send_queued(NOON)
        self.assertEqual(result["sent"], 1)
        email.refresh_from_db()
        self.assertEqual((email.status, email.sent_to), (OutgoingMessage.Status.SENT, "client@example.com"))
        self.assertEqual(mail.outbox[0].to, ["client@example.com"])
        self.assertIn("TDS", mail.outbox[0].subject)

    def test_test_mode_redirects_every_email(self):
        setup_mail(test_mode=True)
        run_automation_before_hours()
        sender.send_queued(NOON)
        self.assertEqual(mail.outbox[0].to, ["test@example.com"])
        self.assertTrue(mail.outbox[0].subject.startswith("[TEST for client@example.com]"))

    def test_sending_hours_and_daily_limit(self):
        setup_mail(daily_limit=1)
        run_automation_before_hours()
        night = NOON.replace(hour=22)
        self.assertEqual(sender.send_queued(night)["skipped"], "outside sending hours")
        OutgoingMessage.objects.create(dedupe_key="x1", kind="ACK", channel="EMAIL", to="a@example.com", client=self.c,
                                       subject="s", body="b", status=OutgoingMessage.Status.QUEUED)
        self.assertEqual(sender.send_queued(NOON)["sent"], 1)
        self.assertEqual(sender.send_queued(NOON)["skipped"], "daily limit reached")

    def test_reminder_cancelled_if_data_arrived_before_sending(self):
        setup_mail()
        run_automation_before_hours()
        email = OutgoingMessage.objects.get(kind="REMINDER", channel="EMAIL")
        Task.objects.filter(pk=email.task_id).update(stage=Stage.RECEIVED)  # e.g. changed outside the In-Out flow
        self.assertEqual(sender.send_queued(NOON)["cancelled"], 1)
        email.refresh_from_db()
        self.assertEqual(email.status, OutgoingMessage.Status.CANCELLED)
        self.assertEqual(len(mail.outbox), 0)

    def test_failure_retries_then_fails(self):
        setup_mail()
        run_automation_before_hours()
        email = OutgoingMessage.objects.get(kind="REMINDER", channel="EMAIL")
        with mock.patch("django.core.mail.EmailMessage.send", side_effect=OSError("connection refused")):
            for i in range(3):
                sender.send_queued(NOON + timedelta(hours=i))
        email.refresh_from_db()
        self.assertEqual((email.status, email.attempts), (OutgoingMessage.Status.FAILED, 3))
        self.assertIn("connection refused", email.last_error)

    def test_daily_report_once_to_partners(self):
        setup_mail()
        evening = NOON.replace(hour=19, minute=5)
        self.assertEqual(queue_daily_report(NOON), 0)  # before the set hour
        self.assertEqual(queue_daily_report(evening), 1)  # partner has an email address
        self.assertEqual(queue_daily_report(evening), 0)
        report = OutgoingMessage.objects.get(kind="REPORT")
        self.assertIn("Office report", report.body)
        self.assertEqual(report.staff, self.partner)


class TemplateTests(EngineBase):
    def test_office_wording_is_used_and_unknown_placeholders_refused(self):
        self.assertEqual(unknown_placeholders("Dear {client_name}, {secret}"), ["secret"])
        MessageTemplate.objects.create(kind="REMINDER", channel="WHATSAPP", body="Namaste {client_name} – {service}")
        _, body = render("REMINDER", "WHATSAPP", {"client_name": "D1 Traders", "service": "GSTR-1"})
        self.assertEqual(body, "Namaste D1 Traders – GSTR-1")

    def test_template_edit_preview_and_save(self):
        self.client.force_login(self.manager)
        url = reverse("comms:template_edit", args=["ACK", "WHATSAPP"])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url + "?preview=1", {"subject": "", "body": "Got {document} {oops}"})
        self.assertContains(r, "Unknown placeholder")
        self.assertFalse(MessageTemplate.objects.exists())
        self.client.post(url, {"subject": "", "body": "Received {document}, thank you. – {firm_name}"})
        self.assertTrue(MessageTemplate.objects.filter(kind="ACK", channel="WHATSAPP").exists())

    def test_manual_reminder_from_task(self):
        automation.run(today=TODAY, force=True, backup=False, now=EARLY)
        t = Task.objects.get(client_service=self.cs_3b, period_key="2026-11")
        self.assertEqual(workflow.remind_now(t, self.rahul), 1)  # email only; client has no mobile
        self.assertTrue(OutgoingMessage.objects.filter(task=t, dedupe_key__startswith="man:").exists())


class ReportPageTests(EngineBase):
    def test_reports_and_settings_pages(self):
        automation.run(today=TODAY, force=True, backup=False, now=EARLY)
        self.client.force_login(self.partner)
        for name in ("reports:daily", "reports:monthly", "comms:settings", "comms:templates"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        r = self.client.get(reverse("reports:monthly") + "?month=2026-12&format=xlsx")
        self.assertEqual(r["Content-Type"].split(";")[0], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.client.force_login(self.anita)
        for name in ("reports:daily", "reports:monthly", "comms:settings", "comms:templates"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_mail_settings_saved_without_password_in_database(self):
        self.client.force_login(self.partner)
        r = self.client.post(reverse("comms:settings"), {
            "enabled": "on", "test_mode": "on", "test_address": "test@example.com", "provider": "GMAIL",
            "smtp_port": 587, "username": "office@example.com", "from_name": "Niraj Singh & Co.",
            "send_from_hour": 9, "send_until_hour": 19, "daily_limit": 300, "daily_report_hour": 19,
            "imap_folder": "INBOX", "read_every_minutes": 5, "attachment_limit_mb": 25})
        self.assertEqual(r.status_code, 302)
        cfg = MailSettings.get()
        self.assertTrue(cfg.enabled and cfg.test_mode)
        self.assertNotIn("password", [f.name for f in MailSettings._meta.fields])
