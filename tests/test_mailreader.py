"""Phase 3.6 — reading client emails (IMAP): read-only, from-now start, matching by reply / address, skipping
non-clients and auto-replies, document suggestion, attachments, recording into the In-Out register, and the pages."""
import imaplib
import os
import shutil
import tempfile
from datetime import datetime, timedelta
from email.message import EmailMessage
from unittest import mock
from zoneinfo import ZoneInfo

from django.core import mail
from django.test import override_settings
from django.urls import reverse

from apps.clients.models import ClientContact
from apps.comms import mailreader, sender
from apps.comms.models import InboundEmail, MailSettings
from apps.work import automation
from apps.work.models import DocumentType, InOutEntry, OutgoingMessage, Stage, Task

from . import helpers as h
from .test_work import TODAY, EngineBase

IST = ZoneInfo("Asia/Kolkata")
EARLY = datetime(2026, 12, 4, 7, 0, tzinfo=IST)
NOON = datetime(2026, 12, 4, 12, 0, tzinfo=IST)


def make_mail(frm="client@example.com", subject="Data", body="Please find attached.", files=(), **headers):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "office@example.com", subject
    m["Date"] = "Fri, 04 Dec 2026 11:30:00 +0530"
    m["Message-ID"] = headers.pop("message_id", f"<{abs(hash((frm, subject, body)))}@client.example>")
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    m.set_content(body)
    for name, data in files:
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes()


class FakeIMAP:
    """Just enough of imaplib.IMAP4_SSL. `box` maps UID → raw email bytes."""

    def __init__(self, box, uidvalidity=b"777", fail_login=False):
        self.box, self.uidvalidity, self.fail_login = box, uidvalidity, fail_login
        self.selected_readonly = None
        self.commands = []

    def __call__(self, host):
        self.host = host
        return self

    def login(self, user, password):
        if self.fail_login:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")
        return "OK", [b"Logged in"]

    def select(self, folder, readonly=False):
        self.selected_readonly = readonly
        return "OK", [str(len(self.box)).encode()]

    def response(self, code):
        return code, [self.uidvalidity]

    def uid(self, command, *args):
        self.commands.append((command, args))
        if command == "SEARCH":
            criteria = args[-1]
            uids = sorted(self.box)
            if criteria.startswith("UID "):  # "UID n:*" — like real servers, '*' always matches the newest
                low = int(criteria[4:].split(":")[0])
                uids = [u for u in uids if u >= low] or uids[-1:]
            return "OK", [b" ".join(str(u).encode() for u in uids)]
        if command == "FETCH":
            uid = int(args[0])
            return "OK", [(f"{uid} (UID {uid} BODY[] {{{len(self.box[uid])}}}".encode(), self.box[uid]), b")"]
        raise AssertionError(command)

    def logout(self):
        return "BYE", []


@mock.patch.dict(os.environ, {"OFFICE_SMTP_PASSWORD": "app-password"})
class ReaderTests(EngineBase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        override = override_settings(MAIL_ATTACHMENTS_DIR=self.tmp)
        override.enable()
        self.addCleanup(override.disable)
        cfg = MailSettings.get()
        cfg.read_enabled, cfg.username = True, "office@example.com"
        cfg.save()
        automation.run(today=TODAY, force=True, backup=False, now=EARLY)  # tasks; TDS for Nov waits for data
        self.tds = Task.objects.get(client_service=self.cs_tds, period_key="2026-11")
        self.old = {1: make_mail(subject="Old mail 1"), 2: make_mail(subject="Old mail 2")}

    def read(self, box, **kw):
        fake = FakeIMAP(box, **kw)
        return mailreader.read_mailbox(NOON, force=True, imap_factory=fake), fake

    def first_read(self):
        result, _ = self.read(dict(self.old))
        self.assertEqual((result["read"], result["started_from_uid"]), (0, 2))  # history is not copied

    def test_first_read_starts_now_and_mailbox_is_read_only(self):
        self.first_read()
        self.assertFalse(InboundEmail.objects.exists())
        box = {**self.old, 3: make_mail(subject="Sales data Nov")}
        result, fake = self.read(box)
        self.assertEqual((result["read"], result["kept"]), (1, 1))
        self.assertTrue(fake.selected_readonly)
        self.assertEqual([a[1] for c, a in fake.commands if c == "FETCH"], ["(BODY.PEEK[])"])  # not marked as read
        self.assertEqual(self.read(box)[0]["read"], 0)  # never read twice
        self.assertEqual(self.read(box)[1].commands[0], ("SEARCH", (None, "UID 4:*")))
        self.assertEqual(MailSettings.get().imap_last_uid, 3)

    def test_reply_to_reminder_names_the_task_and_document(self):
        OutgoingMessage.objects.filter(task=self.tds, channel="EMAIL").update(email_message_id="<rem-1@example.com>")
        self.first_read()
        box = {**self.old, 3: make_mail(frm="Accounts <accounts@elsewhere.example>", subject="Re: Reminder",
                                       files=[("TDS vendor bills Nov.xlsx", b"x" * 100)],
                                       In_Reply_To="<rem-1@example.com>")}
        self.read(box)
        m = InboundEmail.objects.get()
        self.assertEqual((m.client, m.task), (self.c, self.tds))
        self.assertEqual(m.suggested_document.name, "Payments liable to TDS (vendor bills)")
        self.assertEqual(m.attachments[0]["size"], 100)
        self.assertTrue(m.attachments[0]["path"])

    def test_only_clients_are_kept(self):
        self.first_read()
        other = h.client(file_no="D2", name="Demo Two Traders", pan="ABCPD1234E")
        ClientContact.objects.create(client=other, name="Accountant", email="books@demo2.example")
        box = {**self.old,
               3: make_mail(frm="someone@unknown.example", subject="Newsletter"),
               4: make_mail(subject="Out of office", Auto_Submitted="auto-replied"),
               5: make_mail(frm="office@example.com", subject="Our own copy"),
               6: make_mail(frm="Books <books@demo2.example>", subject="Bank statement Nov"),
               7: make_mail(frm="mailer-daemon@mail.example", subject="Undeliverable")}
        result, _ = self.read(box)
        self.assertEqual((result["read"], result["kept"]), (5, 1))
        m = InboundEmail.objects.get()
        self.assertEqual((m.client, m.suggested_document.name), (other, "Bank statement"))

    def test_address_shared_by_two_clients_asks_which(self):
        self.first_read()
        h.client(file_no="D2", name="Demo Two Traders", pan="ABCPD1234E", email="client@example.com")
        self.read({**self.old, 3: make_mail(subject="Purchase register")})
        m = InboundEmail.objects.get()
        self.assertIsNone(m.client)
        self.assertIn("2 clients", m.match_note)

    def test_record_moves_the_work_like_the_in_out_register(self):
        self.first_read()
        self.read({**self.old, 3: make_mail(subject="TDS vendor bills for November")})
        m = InboundEmail.objects.get()
        entry, moved = mailreader.record(m, self.manager, self.c, m.suggested_document)
        self.assertEqual(moved, [self.tds])
        self.tds.refresh_from_db()
        self.assertEqual(self.tds.stage, Stage.RECEIVED)
        self.assertEqual((entry.mode, entry.at), (InOutEntry.Mode.EMAIL, m.received_at))
        self.assertTrue(OutgoingMessage.objects.filter(kind="ACK").exists())
        m.refresh_from_db()
        self.assertEqual((m.status, m.inout_entry), (InboundEmail.Status.RECORDED, entry))

    def test_large_mail_is_listed_but_not_copied(self):
        cfg = MailSettings.get()
        cfg.attachment_limit_mb = 1
        cfg.save()
        self.first_read()
        self.read({**self.old, 3: make_mail(subject="Books", files=[("tally backup.zip", b"x" * (2 * 1024 * 1024))])})
        a = InboundEmail.objects.get().attachments[0]
        self.assertEqual((a["path"], a["size"]), ("", 2 * 1024 * 1024))

    def test_attachment_path_never_leaves_the_folder(self):
        m = InboundEmail.objects.create(message_id="<x>", received_at=NOON, from_address="a@b.c",
                                        attachments=[{"name": "p", "size": 1, "path": "../../config/settings.py"}])
        self.assertIsNone(mailreader.attachment_path(m, 0))
        self.assertIsNone(mailreader.attachment_path(m, 5))

    def test_failures_and_rules(self):
        result, _ = self.read(dict(self.old), fail_login=True)
        self.assertIn("AUTHENTICATIONFAILED", result["error"])
        self.assertIn("Could not read", MailSettings.get().last_read_result)
        cfg = MailSettings.get()
        cfg.last_read_at = NOON
        cfg.save()
        self.assertEqual(mailreader.read_mailbox(NOON + timedelta(minutes=2))["skipped"], "not yet time")
        cfg.provider = MailSettings.Provider.OUTLOOK
        cfg.save()
        self.assertIn("Microsoft", mailreader.read_mailbox(NOON, force=True)["skipped"])

    def test_sent_email_records_its_message_id(self):
        cfg = MailSettings.get()
        cfg.enabled, cfg.test_mode = True, False
        cfg.save()
        OutgoingMessage.objects.create(dedupe_key="m1", kind="ACK", channel="EMAIL", to="client@example.com",
                                       client=self.c, subject="s", body="b", send_after=EARLY,
                                       status=OutgoingMessage.Status.QUEUED)
        sender.send_queued(NOON)
        m = OutgoingMessage.objects.get(dedupe_key="m1")
        self.assertTrue(m.email_message_id.endswith("@example.com>"))
        self.assertEqual(mail.outbox[0].extra_headers["Message-ID"], m.email_message_id)

    def test_document_keywords_are_installed(self):
        self.assertIn("gstr1", DocumentType.objects.get(name="Sales register / sales invoices").keywords)


@mock.patch.dict(os.environ, {"OFFICE_SMTP_PASSWORD": "app-password"})
class ClientMailPageTests(EngineBase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        override = override_settings(MAIL_ATTACHMENTS_DIR=self.tmp)
        override.enable()
        self.addCleanup(override.disable)
        os.makedirs(os.path.join(self.tmp, "x"))
        with open(os.path.join(self.tmp, "x", "sales.xlsx"), "wb") as f:
            f.write(b"sheet")
        self.m = InboundEmail.objects.create(
            message_id="<p1>", received_at=NOON, from_address="client@example.com", client=self.c,
            subject="Sales Nov", attachments=[{"name": "sales.xlsx", "size": 5, "path": "x/sales.xlsx"}],
            suggested_document=DocumentType.objects.get(name="Sales register / sales invoices"))

    def test_pages_permissions_record_and_download(self):
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("comms:client_mail")).status_code, 403)
        self.client.force_login(self.manager)
        r = self.client.get(reverse("comms:client_mail"))
        self.assertContains(r, "Sales Nov")
        r = self.client.get(reverse("comms:client_mail_file", args=[self.m.pk, 0]))
        self.assertEqual(r["Content-Disposition"].split(";")[0], "attachment")
        self.assertEqual(b"".join(r.streaming_content), b"sheet")
        doc = self.m.suggested_document
        self.client.post(reverse("comms:client_mail_detail", args=[self.m.pk]),
                         {"action": "record", f"m{self.m.pk}-client": self.c.pk, f"m{self.m.pk}-document_type": doc.pk})
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, InboundEmail.Status.RECORDED)
        self.assertEqual(InOutEntry.objects.get().mode, "EMAIL")

    def test_ignore_and_read_now(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("comms:client_mail_detail", args=[self.m.pk]), {"action": "ignore"})
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, InboundEmail.Status.IGNORED)
        self.assertEqual(self.client.post(reverse("comms:read_now")).status_code, 403)  # Partner only
        self.client.force_login(self.partner)
        r = self.client.post(reverse("comms:read_now"), follow=True)
        self.assertContains(r, "Reading client emails is switched off")
