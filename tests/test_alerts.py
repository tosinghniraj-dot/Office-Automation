"""Phase 3.7 — alerts to staff about their own work: email now, SMS (DLT) when set up. Never SMS to clients."""
import os
from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts.models import StaffLeave
from apps.comms import alerts, sms
from apps.comms.models import MessageTemplate, StaffAlertSettings
from apps.work import workflow
from apps.work.models import DocumentType, InOutEntry, OutgoingMessage, Stage, Task

from .test_comms import setup_mail
from .test_work import EngineBase

IST = ZoneInfo("Asia/Kolkata")
FRIDAY = datetime(2026, 12, 4, 9, 30, tzinfo=IST)
SUNDAY = datetime(2026, 12, 6, 9, 30, tzinfo=IST)
KEY = {"OFFICE_SMS_API_KEY": "sms-key-123"}


class Resp:
    def __init__(self, body=b'{"type":"success"}'):
        self.body = body

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def setup_sms(**kw):
    cfg = StaffAlertSettings.get()
    values = dict(sms_enabled=True, sms_test_mode=False, sms_test_mobile="9000000001", dlt_entity_id="1201160000000012345",
                  sender_id="NSCOCA", gateway_url="https://sms.example.com/api/send", gateway_method="GET",
                  gateway_params="authkey={api_key}\nmobiles={mobile91}\nmessage={message}\nsender={sender_id}\n"
                                 "DLT_TE_ID={template_id}", success_text="success")
    values.update(kw)
    for k, v in values.items():
        setattr(cfg, k, v)
    cfg.save()
    return cfg


class AlertBase(EngineBase):
    def setUp(self):
        super().setUp()
        for u, email in ((self.rahul, "rahul@example.com"), (self.anita, "anita@example.com"),
                         (self.manager, "manager@example.com")):
            u.email = email
            u.mobile = "98765" + str(43210 + u.pk)[-5:]
            u.save()
        self.run_engine()
        self.tds = Task.objects.get(client_service=self.cs_tds, period_key="2026-11")
        Task.objects.filter(pk=self.tds.pk).update(assigned_to=self.rahul, reviewer=self.manager)
        self.tds.refresh_from_db()

    def due_now(self):
        """Messages are stamped with the real clock; make them due for the fixed test time."""
        OutgoingMessage.objects.update(send_after=FRIDAY.replace(hour=8))

    def data_in(self, actor):
        entry = InOutEntry.objects.create(client=self.c, document_type=DocumentType.objects.get(name__startswith="Salary"),
                                          recorded_by=actor)
        return workflow.process_inout(entry, actor)

    def alerts(self, kind=None):
        qs = OutgoingMessage.objects.filter(kind__startswith="ST_")
        return qs.filter(kind=kind) if kind else qs


class EmailAlertTests(AlertBase):
    def test_no_alerts_while_email_is_off_and_nothing_held(self):
        self.data_in(self.anita)
        self.assertFalse(self.alerts().exists())

    def test_work_ready_review_and_return(self):
        setup_mail()
        self.data_in(self.anita)
        work = self.alerts("ST_WORK").get()
        self.assertEqual((work.to, work.staff, work.status), ("rahul@example.com", self.rahul, "QUEUED"))
        self.assertIn("Dear Rahul", work.body)
        self.assertIsNone(work.client)  # internal: never copied to the office BCC as a client mail
        self.tds.refresh_from_db()
        workflow.start(self.tds, self.rahul)
        workflow.send_for_review(self.tds, self.rahul)
        self.assertEqual(self.alerts("ST_REVIEW").get().staff, self.manager)
        workflow.return_for_rework(self.tds, self.manager, "Challan 281 amount differs")
        ret = self.alerts("ST_RETURN").get()
        self.assertEqual(ret.staff, self.rahul)
        self.assertIn("Challan 281 amount differs", ret.body)

    def test_no_alert_to_the_person_who_did_it_or_who_chose_none(self):
        setup_mail()
        self.data_in(self.rahul)  # rahul recorded it himself
        self.assertFalse(self.alerts("ST_WORK").exists())
        self.anita.alert_channel = "NONE"
        self.anita.save()
        self.tds.refresh_from_db()
        workflow.start(self.tds, self.rahul)
        Task.objects.filter(pk=self.tds.pk).update(reviewer=self.anita)
        self.tds.refresh_from_db()
        workflow.send_for_review(self.tds, self.rahul)
        self.assertFalse(self.alerts("ST_REVIEW").exists())

    def test_automation_does_not_alert_one_by_one(self):
        setup_mail()
        self.run_engine(self.tds.due_date - timedelta(days=1))  # advance-tax work etc. created at "Data received"
        self.assertFalse(self.alerts("ST_WORK").exists())

    def test_stale_alert_cancelled_at_sending(self):
        setup_mail()
        self.data_in(self.anita)
        Task.objects.filter(pk=self.tds.pk).update(assigned_to=self.anita)
        from apps.comms.sender import still_needed

        self.assertEqual(still_needed(self.alerts("ST_WORK").get()), "The work has moved to someone else")

    def test_morning_list_once_a_day_not_sunday_not_on_leave(self):
        setup_mail()
        due = datetime.combine(self.tds.due_date, FRIDAY.timetz())  # the TDS work is due that day
        self.assertEqual(alerts.queue_morning_lists(due.replace(hour=8)), 0)  # before the set hour
        self.assertGreaterEqual(alerts.queue_morning_lists(due), 1)
        self.assertEqual(alerts.queue_morning_lists(due + timedelta(minutes=5)), 0)
        day = self.alerts("ST_DAY").get(staff=self.rahul)
        self.assertIn("TDS", day.body)
        self.assertIn("Due today: 1", day.body)
        self.assertEqual(alerts.queue_morning_lists(SUNDAY), 0)
        later = due + timedelta(days=1 if due.weekday() != 5 else 2)
        StaffLeave.objects.create(user=self.rahul, start=later.date(), end=later.date(), reason="Personal")
        alerts.queue_morning_lists(later)
        self.assertFalse(self.alerts("ST_DAY").filter(staff=self.rahul, dedupe_key__contains=f"{later:%Y%m%d}").exists())
        self.assertTrue(self.alerts("ST_DAY").filter(staff=self.anita, dedupe_key__contains=f"{later:%Y%m%d}").exists()
                        or not Task.objects.filter(assigned_to=self.anita).exists())


@mock.patch.dict(os.environ, KEY)
class SmsAlertTests(AlertBase):
    def link(self, kind="ST_WORK", dlt="1207170000000000001"):
        from apps.comms.render import DEFAULTS

        MessageTemplate.objects.create(kind=kind, channel="SMS", body=DEFAULTS[(kind, "SMS")][1], dlt_template_id=dlt)

    def test_sms_needs_dlt_id_else_email(self):
        setup_mail()
        setup_sms()
        self.rahul.alert_channel = "SMS"
        self.rahul.save()
        self.data_in(self.anita)
        self.assertEqual(self.alerts("ST_WORK").get().channel, "EMAIL")  # no DLT template yet

    def test_sms_sent_through_provider_with_dlt_values(self):
        setup_sms()
        self.link()
        self.rahul.alert_channel = "SMS"
        self.rahul.save()
        self.data_in(self.anita)
        m = self.alerts("ST_WORK").get()
        self.assertEqual((m.channel, m.status, m.params["template_id"]), ("SMS", "QUEUED", "1207170000000000001"))
        self.due_now()
        with mock.patch("apps.comms.sms.urllib.request.urlopen", return_value=Resp()) as call:
            self.assertEqual(sms.send_queued(FRIDAY.replace(hour=11))["sent"], 1)
        q = parse_qs(urlparse(call.call_args.args[0].full_url).query)
        self.assertEqual(q["mobiles"], ["91" + self.rahul.mobile])
        self.assertEqual(q["DLT_TE_ID"], ["1207170000000000001"])
        self.assertEqual(q["authkey"], ["sms-key-123"])
        self.assertIn("Maa Test Traders", q["message"][0])
        m.refresh_from_db()
        self.assertEqual((m.status, m.sent_to), ("SENT", self.rahul.mobile))

    def test_test_mode_and_refusal(self):
        setup_sms(sms_test_mode=True)
        self.link()
        self.rahul.alert_channel = "SMS"
        self.rahul.save()
        self.data_in(self.anita)
        self.due_now()
        with mock.patch("apps.comms.sms.urllib.request.urlopen", return_value=Resp(b'{"type":"error","msg":"DLT"}')) as call:
            self.assertEqual(sms.send_queued(FRIDAY.replace(hour=11))["failed"], 1)
        self.assertIn("mobiles=919000000001", call.call_args.args[0].full_url)
        m = self.alerts("ST_WORK").get()
        self.assertEqual(m.status, "FAILED")  # a refusal is not retried
        self.assertIn("DLT", m.last_error)

    def test_values_cut_to_thirty_characters(self):
        self.c.name = "A Very Long Client Name Private Limited Trading Co"
        self.c.save()
        setup_sms()
        self.link()
        self.rahul.alert_channel = "SMS"
        self.rahul.save()
        self.data_in(self.anita)
        self.assertIn("A Very Long Client Name Privat ", self.alerts("ST_WORK").get().body)

    def test_outside_hours_nothing_sent(self):
        setup_sms()
        self.assertEqual(sms.send_queued(FRIDAY.replace(hour=22))["skipped"], "outside sending hours")


class SmsSetupTests(AlertBase):
    def test_settings_rules(self):
        cfg = StaffAlertSettings.get()
        cfg.gateway_url = "http://sms.example.com/send"
        cfg.gateway_params = "key={api_key}\nto={mobile}\ntext={msg}"
        cfg.sender_id = "nsco"
        with self.assertRaises(ValidationError) as e:
            cfg.full_clean()
        self.assertEqual({"gateway_url", "gateway_params", "sender_id"} - set(e.exception.message_dict), set())

    def test_dlt_text_and_problems(self):
        self.assertEqual(sms.dlt_text("Dear {recipient}, due {due_date}. - {firm_name}", {"firm_name": "NS & Co"}),
                         "Dear {#var#}, due {#var#}. - NS & Co")
        self.assertIn("line breaks", sms.dlt_problems("Dear {recipient},\nhello"))
        self.assertIn("list", sms.dlt_problems("Dear {recipient}: {documents}"))

    def test_pages_and_unlink_on_wording_change(self):
        self.client.force_login(self.partner)
        self.assertEqual(self.client.get(reverse("comms:staff_alerts")).status_code, 200)
        url = reverse("comms:template_edit", args=["ST_WORK", "SMS"])
        self.assertContains(self.client.get(url), "{#var#}")
        self.client.post(url, {"body": "Dear {recipient}, work ready: {client_name}. - {firm_name}",
                               "dlt_template_id": "1207170000000000001"})
        self.assertEqual(MessageTemplate.objects.get(kind="ST_WORK", channel="SMS").dlt_template_id, "1207170000000000001")
        self.client.post(url, {"body": "Dear {recipient}, new work: {client_name}. - {firm_name}",
                               "dlt_template_id": "1207170000000000001"})
        self.assertEqual(MessageTemplate.objects.get(kind="ST_WORK", channel="SMS").dlt_template_id, "")
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("comms:staff_alerts")).status_code, 403)

    def test_clients_never_get_sms(self):
        setup_sms()
        self.run_engine(self.tds.due_date)
        self.assertFalse(OutgoingMessage.objects.filter(channel="SMS", client__isnull=False).exists())
        self.assertFalse(OutgoingMessage.objects.filter(channel="SMS", kind__in=["REMINDER", "OVERDUE", "ACK"]).exists())
