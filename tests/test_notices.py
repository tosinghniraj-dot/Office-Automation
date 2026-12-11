"""Phase 6 — notices & litigation tracker: register, who may do what, deadlines and alerts, order → appeal."""
import shutil
import tempfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.comms.alerts import still_needed
from apps.core.models import ActivityLog
from apps.notices import actions
from apps.notices.actions import NoticeError
from apps.notices.models import Notice, add_months
from apps.notices.reminders import queue_notice_alerts
from apps.work.models import OutgoingMessage, TimeEntry

from . import helpers as h
from .test_comms import setup_mail

IST = ZoneInfo("Asia/Kolkata")
TMP = tempfile.mkdtemp(prefix="notice-test-")


@override_settings(NOTICE_FILES_DIR=TMP)
class NoticeBase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.partner = h.user("partner", role="PARTNER", email="p@example.com")
        self.manager = h.user("manager", role="MANAGER", email="m@example.com")
        self.rahul = h.user("rahul", role="SENIOR", email="rahul@example.com")
        self.anita = h.user("anita", role="ACCOUNTANT", email="anita@example.com")
        self.c = h.client(email="client@example.com", mobile="9876543210", partner_in_charge=self.partner)
        self.today = timezone.localdate()

    def notice(self, **kw):
        values = dict(client=self.c, law=Notice.Law.GST, category=Notice.Category.QUERY, form_no="ASMT-10",
                      title="ITC in GSTR-3B more than GSTR-2B", period="FY 2023-24", issued_on=self.today - timedelta(days=2),
                      received_on=self.today - timedelta(days=1), reply_due=self.today + timedelta(days=28),
                      tax_amount=150000, assigned_to=self.rahul, partner=self.partner)
        values.update(kw)
        return Notice.objects.create(**values)


class RegisterTests(NoticeBase):
    def test_staff_records_a_notice_and_sees_only_their_own(self):
        self.client.force_login(self.anita)
        r = self.client.post(reverse("notices:create"), {
            "client": self.c.pk, "law": "IT", "category": "SCRUTINY", "title": "Scrutiny – cash deposits",
            "form_no": "143(2)", "period": "AY 2024-25", "issued_on": "2026-11-20", "received_on": "2026-11-21",
            "mode": "PORTAL", "reply_due": "2026-12-20", "risk": "HIGH"})
        self.assertEqual(r.status_code, 302)
        n = Notice.objects.get()
        self.assertEqual((n.assigned_to, n.partner, n.created_by), (self.anita, self.partner, self.anita))
        self.assertTrue(n.din_missing)  # income tax without a DIN is flagged
        other = self.notice()
        self.assertEqual(self.client.get(other.get_absolute_url()).status_code, 403)
        page = self.client.get(reverse("notices:list"))
        self.assertContains(page, "143(2)")
        self.assertNotContains(page, "ASMT-10")
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("notices:list")), "ASMT-10")

    def test_dates_checked(self):
        n = self.notice()
        n.reply_due = n.issued_on - timedelta(days=1)
        n.extended_to = n.issued_on - timedelta(days=2)
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError) as e:
            n.full_clean()
        self.assertIn("reply_due", e.exception.message_dict)
        self.assertIn("extended_to", e.exception.message_dict)

    def test_pages_export_and_client_tab(self):
        n = self.notice()
        self.client.force_login(self.partner)
        self.assertContains(self.client.get(n.get_absolute_url()), "ITC in GSTR-3B")
        self.assertEqual(self.client.get(reverse("notices:update", args=[n.pk])).status_code, 200)
        r = self.client.get(reverse("notices:export"))
        self.assertTrue(r["Content-Type"].startswith("application/vnd.openxmlformats"))
        self.assertContains(self.client.get(reverse("clients:detail", args=[self.c.pk]) + "?tab=notices"), "ASMT-10")
        self.assertContains(self.client.get(reverse("reports:daily")), "Notices")


class FlowTests(NoticeBase):
    def test_staff_drafts_partner_files_reply(self):
        n = self.notice()
        actions.set_status(n, self.rahul, "DRAFTING")
        actions.set_status(n, self.rahul, "REVIEW", "Draft ready")
        with self.assertRaises(NoticeError):
            actions.set_status(n, self.anita, "DRAFTING")  # not handling it
        with self.assertRaises(NoticeError):
            actions.record_reply(n, self.rahul, self.today, "ACK123")  # the reviewer records it
        with self.assertRaises(NoticeError):
            actions.record_reply(n, self.partner, self.today, " ")
        with self.assertRaises(NoticeError):
            actions.record_reply(n, self.partner, self.today + timedelta(days=1), "ACK123")
        actions.record_reply(n, self.partner, self.today, "ZA0712260012345")
        n.refresh_from_db()
        self.assertEqual((n.status, n.reply_ack, n.replied_on), ("FILED", "ZA0712260012345", self.today))
        self.assertEqual(n.events.filter(to_status="FILED").count(), 1)
        self.assertTrue(ActivityLog.objects.filter(model="Notice", object_id=str(n.pk)).exists())

    def test_without_reviewer_handler_records_reply(self):
        n = self.notice(partner=None)
        actions.record_reply(n, self.rahul, self.today, "ACK1")
        self.assertEqual(Notice.objects.get(pk=n.pk).status, "FILED")

    def test_hearing_order_appeal_follow_up(self):
        n = self.notice(status="FILED")
        hd = actions.add_hearing(n, self.rahul, self.today + timedelta(days=5), mode="VIDEO")
        self.assertEqual((Notice.objects.get(pk=n.pk).status, hd.attended_by), ("HEARING", self.rahul))
        with self.assertRaises(NoticeError):
            actions.record_order(n, self.rahul, self.today, "", None, "Demand confirmed")
        actions.record_order(n, self.partner, date(2026, 11, 30), "ZD0711260000001", 90000, "Demand of ₹ 90,000 confirmed")
        n.refresh_from_db()
        self.assertEqual((n.status, n.appeal_due), ("ORDER", date(2027, 2, 28)))  # GST: 3 months
        appeal = actions.follow_up(n, self.partner)
        self.assertEqual((appeal.category, appeal.follows, appeal.reply_due, appeal.tax_amount),
                         ("APPEAL", n, date(2027, 2, 28), 90000))
        it = self.notice(law="IT", form_no="143(3)", din="ITBA/AST/S/143(3)/2026-27/1000000001")
        actions.record_order(it, self.partner, date(2026, 12, 1), "", None, "Addition of ₹ 5 lakh")
        self.assertEqual(Notice.objects.get(pk=it.pk).appeal_due, date(2026, 12, 31))  # 30 days
        self.assertEqual(add_months(date(2026, 11, 30), 3), date(2027, 2, 28))

    def test_close_and_reopen(self):
        n = self.notice()
        with self.assertRaises(NoticeError):
            actions.close(n, self.partner, "")
        with self.assertRaises(NoticeError):
            actions.close(n, self.rahul, "Dropped")
        actions.close(n, self.partner, "Proceedings dropped after reply")
        with self.assertRaises(NoticeError):
            actions.reopen(n, self.manager, "Again")
        actions.reopen(n, self.partner, "Fresh notice on the same issue")
        self.assertEqual(Notice.objects.get(pk=n.pk).status, "DRAFTING")

    def test_ask_client_and_log_time(self):
        n = self.notice()
        self.assertEqual(actions.ask_documents(n, self.rahul, "Purchase register FY 2023-24\n- GSTR-2B workings"), 2)
        msgs = OutgoingMessage.objects.filter(kind="NT_DOCS", client=self.c)
        self.assertEqual(set(msgs.values_list("channel", flat=True)), {"EMAIL", "WHATSAPP"})
        self.assertIn("GSTR-2B workings", msgs.get(channel="EMAIL").body)
        self.assertEqual(Notice.objects.get(pk=n.pk).status, "DOCS")
        actions.log_time(n, self.rahul, 90, "Reconciliation")
        t = TimeEntry.objects.get(user=self.rahul)
        self.assertEqual((t.client, t.minutes, t.billable), (self.c, 90, True))
        with self.assertRaises(NoticeError):
            actions.log_time(n, self.anita, 30)

    def test_documents(self):
        n = self.notice()
        self.client.force_login(self.rahul)
        up = reverse("notices:doc_upload", args=[n.pk])
        self.client.post(up, {"kind": "NOTICE", "file": SimpleUploadedFile("ASMT-10 notice.pdf", b"%PDF-1.4 test")})
        doc = n.documents.get()
        self.assertEqual(doc.name, "ASMT-10 notice.pdf")
        r = self.client.get(reverse("notices:doc_download", args=[n.pk, doc.pk]))
        self.assertEqual(b"".join(r.streaming_content), b"%PDF-1.4 test")
        self.assertIn("attachment", r["Content-Disposition"])
        self.client.post(up, {"kind": "OTHER", "file": SimpleUploadedFile("run.exe", b"MZ")})
        self.assertEqual(n.documents.count(), 1)
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("notices:doc_download", args=[n.pk, doc.pk])).status_code, 403)

    def test_action_view(self):
        n = self.notice()
        self.client.force_login(self.rahul)
        self.client.post(reverse("notices:action", args=[n.pk]), {"action": "status", "to": "DRAFTING"})
        self.client.post(reverse("notices:action", args=[n.pk]), {"action": "note", "note": "Spoke to the officer"})
        self.assertEqual(Notice.objects.get(pk=n.pk).status, "DRAFTING")
        self.assertTrue(n.events.filter(text="Spoke to the officer").exists())


class AlertTests(NoticeBase):
    def at(self, d, hour=10):
        return datetime(d.year, d.month, d.day, hour, tzinfo=IST)

    def test_reply_due_alerts_once_and_partner_on_the_day(self):
        setup_mail()
        n = self.notice(reply_due=self.today + timedelta(days=3))
        self.assertEqual(queue_notice_alerts(self.at(self.today)), 1)
        self.assertEqual(queue_notice_alerts(self.at(self.today)), 0)
        m = OutgoingMessage.objects.get(kind="ST_NOTICE")
        self.assertEqual((m.staff, m.params["notice"]), (self.rahul, n.pk))
        self.assertIn("Reply due", m.subject)
        queue_notice_alerts(self.at(self.today + timedelta(days=3)))
        self.assertTrue(OutgoingMessage.objects.filter(kind="ST_NOTICE", staff=self.partner).exists())
        queue_notice_alerts(self.at(self.today + timedelta(days=4)))  # overdue → reviewer
        self.assertTrue(OutgoingMessage.objects.filter(kind="ST_NOTICE", dedupe_key__startswith="ntl:").exists())

    def test_extension_moves_the_deadline_and_filing_cancels(self):
        setup_mail()
        n = self.notice(reply_due=self.today + timedelta(days=2), extended_to=self.today + timedelta(days=20))
        self.assertEqual(queue_notice_alerts(self.at(self.today)), 0)  # 20 days away now
        n.extended_to = None
        n.save()
        queue_notice_alerts(self.at(self.today))
        m = OutgoingMessage.objects.get(kind="ST_NOTICE")
        actions.record_reply(n, self.partner, self.today, "ACK9")
        self.assertEqual(still_needed(m), "The reply has been filed")

    def test_hearing_and_appeal_alerts(self):
        setup_mail()
        n = self.notice(status="FILED")
        actions.add_hearing(n, self.rahul, self.today + timedelta(days=1), attended_by=self.anita)
        queue_notice_alerts(self.at(self.today))
        self.assertEqual(set(OutgoingMessage.objects.filter(kind="ST_HEARING").values_list("staff__username", flat=True)),
                         {"anita", "rahul"})
        actions.record_order(n, self.partner, self.today - timedelta(days=80), "", None, "Demand confirmed")
        queue_notice_alerts(self.at(self.today))
        appeal = OutgoingMessage.objects.filter(kind="ST_NOTICE", dedupe_key__startswith="nta:")
        self.assertTrue(appeal.exists())
        self.assertIn("Appeal due", appeal.first().subject)

    def test_no_alerts_while_mail_off(self):
        self.notice(reply_due=self.today)
        self.assertEqual(queue_notice_alerts(self.at(self.today)), 0)
        self.assertFalse(OutgoingMessage.objects.exists())


class PageStatesTests(NoticeBase):
    def test_detail_page_in_every_status(self):
        n = self.notice(law="IT", form_no="148A(b)")
        actions.add_hearing(n, self.rahul, self.today - timedelta(days=1))
        n.order_on, n.appeal_due, n.outcome = self.today, self.today + timedelta(days=30), "Addition confirmed"
        n.save()
        for status in Notice.Status.values:
            Notice.objects.filter(pk=n.pk).update(status=status)
            for u in (self.partner, self.rahul):
                self.client.force_login(u)
                r = self.client.get(n.get_absolute_url())
                self.assertEqual(r.status_code, 200, (status, u))
        self.assertContains(r, "No DIN entered")
