"""Phase 3.5 — WhatsApp Business (Cloud API): Meta template text, consent, automatic sending and its safety rules,
the webhook (signature, delivery ticks, replies, STOP), and the pages."""
import hashlib
import hmac
import io
import json
import os
import urllib.error
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.comms import whatsapp
from apps.comms.models import MessageTemplate, WhatsAppInbound, WhatsAppSettings
from apps.comms.render import DEFAULTS, PLACEHOLDERS
from apps.work import automation
from apps.work.models import OutgoingMessage, Stage, Task

from . import helpers as h
from .test_work import TODAY, EngineBase

IST = ZoneInfo("Asia/Kolkata")
EARLY = datetime(2026, 12, 4, 7, 0, tzinfo=IST)
NOON = datetime(2026, 12, 4, 12, 0, tzinfo=IST)
ENV = {"OFFICE_WHATSAPP_TOKEN": "test-token", "OFFICE_WHATSAPP_APP_SECRET": "app-secret",
       "OFFICE_WHATSAPP_VERIFY_TOKEN": "verify-me"}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ok_response(msg_id="wamid.TEST1"):
    return FakeResponse(json.dumps({"messaging_product": "whatsapp", "messages": [{"id": msg_id}]}).encode())


def http_error(status, code, message="error"):
    body = io.BytesIO(json.dumps({"error": {"code": code, "message": message}}).encode())
    return urllib.error.HTTPError("https://graph.facebook.com/x", status, "Bad", {}, body)


def link_templates(name_prefix="office_"):
    for kind in whatsapp.WA_KINDS:
        MessageTemplate.objects.create(kind=kind, channel="WHATSAPP", body=DEFAULTS[(kind, "WHATSAPP")][1],
                                       wa_template_name=f"{name_prefix}{kind.lower()}", wa_language="en")


def setup_whatsapp(**kw):
    cfg = WhatsAppSettings.get()
    values = dict(enabled=True, test_mode=False, phone_number_id="123456789012345", test_number="9000000001")
    values.update(kw)
    for k, v in values.items():
        setattr(cfg, k, v)
    cfg.full_clean()
    cfg.save()
    return cfg


class MetaTemplateTests(EngineBase):
    def test_office_wording_becomes_meta_text(self):
        text, params = whatsapp.meta_template("Dear {client_name}, {service} is due on {due_date}. – {firm_name}",
                                              firm={"firm_name": "Demo & Co."})
        self.assertEqual(text, "Dear {{1}}, {{2}} is due on {{3}}. – Demo & Co.")
        self.assertEqual(params, ["client_name", "service", "due_date"])

    def test_default_whatsapp_wording_meets_meta_rules(self):
        for kind in whatsapp.WA_KINDS:
            self.assertEqual(whatsapp.meta_problems(DEFAULTS[(kind, "WHATSAPP")][1]), "", kind)

    def test_meta_rules_are_explained(self):
        self.assertIn("start", whatsapp.meta_problems("{client_name}, data please – {firm_name}"))
        self.assertIn("end", whatsapp.meta_problems("Dear {client_name}"))
        self.assertIn("next to each other", whatsapp.meta_problems("Dear {client_name} {service} due."))
        tpl = MessageTemplate(kind="ACK", channel="WHATSAPP", body="Dear {client_name}", wa_template_name="ack_1")
        with self.assertRaises(ValidationError):
            tpl.full_clean()
        tpl = MessageTemplate(kind="ACK", channel="WHATSAPP", body="Dear {client_name}, ok.", wa_template_name="Ack 1")
        with self.assertRaises(ValidationError):  # Meta names: small letters, digits, underscores
            tpl.full_clean()

    def test_lists_are_sent_on_one_line(self):
        self.assertEqual(whatsapp.param_value("  • Sales register\n  • Purchase register\n"),
                         "Sales register; Purchase register")
        self.assertEqual(whatsapp.param_value("a     b"), "a b")
        self.assertEqual(whatsapp.param_value(""), "-")


class ConsentTests(EngineBase):
    def test_opt_in_needs_mobile_and_how_agreed_and_is_time_stamped(self):
        self.c.whatsapp_opt_in = True
        with self.assertRaises(ValidationError) as e:
            self.c.full_clean()
        self.assertIn("whatsapp_opt_in", e.exception.message_dict)
        self.c.mobile = "9876543210"
        with self.assertRaises(ValidationError) as e:
            self.c.full_clean()
        self.assertIn("whatsapp_opt_in_source", e.exception.message_dict)
        self.c.whatsapp_opt_in_source = "Engagement letter 01-04-2026"
        self.c.full_clean()
        self.c.save()
        self.assertIsNotNone(self.c.whatsapp_opt_in_at)
        self.c.whatsapp_opt_in = False
        self.c.save()
        self.assertIsNone(self.c.whatsapp_opt_in_at)


@mock.patch.dict(os.environ, ENV)
@mock.patch("django.utils.timezone.now", new=lambda: EARLY)  # the clock stands at EARLY; tests send at NOON
class SendingTests(EngineBase):
    def setUp(self):
        super().setUp()
        self.c.mobile = "9876543210"
        self.c.whatsapp_opt_in, self.c.whatsapp_opt_in_source = True, "Engagement letter 01-04-2026"
        self.c.save()

    def run_automation(self):
        automation.run(today=TODAY, force=True, backup=False, now=EARLY)
        OutgoingMessage.objects.update(send_after=EARLY)  # the model default reads the real clock

    def wa(self, kind="REMINDER"):
        return OutgoingMessage.objects.get(kind=kind, channel="WHATSAPP", client=self.c)

    def test_click_to_send_until_set_up_and_agreed(self):
        self.run_automation()
        self.assertEqual(self.wa().status, OutgoingMessage.Status.HELD)  # settings off, no template linked
        OutgoingMessage.objects.all().delete()
        setup_whatsapp()
        link_templates()
        self.c.whatsapp_opt_in = False
        self.c.save()
        self.run_automation()
        self.assertEqual(self.wa().status, OutgoingMessage.Status.HELD)  # client has not agreed

    def test_sends_approved_template_with_values_in_order(self):
        setup_whatsapp()
        link_templates()
        self.run_automation()
        m = self.wa()
        self.assertEqual(m.status, OutgoingMessage.Status.QUEUED)
        self.assertIn("documents", m.params)
        with mock.patch("urllib.request.urlopen", return_value=ok_response()) as post:
            result = whatsapp.send_queued(NOON)
        self.assertEqual(result["sent"], 1)
        req = post.call_args[0][0]
        self.assertEqual(req.full_url, "https://graph.facebook.com/v23.0/123456789012345/messages")
        self.assertEqual(req.get_header("Authorization"), "Bearer test-token")
        payload = json.loads(req.data)
        self.assertEqual(payload["to"], "919876543210")
        self.assertEqual(payload["template"]["name"], "office_reminder")
        values = [p["text"] for p in payload["template"]["components"][0]["parameters"]]
        names = whatsapp.meta_template(DEFAULTS[("REMINDER", "WHATSAPP")][1])[1]
        self.assertEqual(len(values), len(names))
        self.assertEqual(values[0], self.c.name)
        self.assertTrue(all("\n" not in v for v in values))
        m.refresh_from_db()
        self.assertEqual((m.status, m.provider_message_id, m.delivery_status, m.sent_to),
                         (OutgoingMessage.Status.SENT, "wamid.TEST1", "sent", "919876543210"))

    def test_test_mode_sends_to_office_number(self):
        setup_whatsapp(test_mode=True)
        link_templates()
        self.run_automation()
        with mock.patch("urllib.request.urlopen", return_value=ok_response()) as post:
            whatsapp.send_queued(NOON)
        self.assertEqual(json.loads(post.call_args[0][0].data)["to"], "919000000001")

    def test_sending_hours_and_daily_limit(self):
        setup_whatsapp(daily_limit=1)
        link_templates()
        self.run_automation()
        self.assertEqual(whatsapp.send_queued(NOON.replace(hour=21))["skipped"], "outside sending hours")
        OutgoingMessage.objects.create(dedupe_key="w2", kind="ACK", channel="WHATSAPP", to="9876543210",
                                       client=self.c, subject="s", body="b", send_after=EARLY,
                                       status=OutgoingMessage.Status.QUEUED,
                                       params={n: "x" for n in PLACEHOLDERS})
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: ok_response(f"wamid.{os.urandom(4).hex()}")):
            self.assertEqual(whatsapp.send_queued(NOON)["sent"], 1)
            self.assertEqual(whatsapp.send_queued(NOON)["skipped"], "daily limit reached")

    def test_withdrawn_consent_or_data_received_cancels(self):
        setup_whatsapp()
        link_templates()
        self.run_automation()
        self.c.whatsapp_opt_in = False
        self.c.save()
        with mock.patch("urllib.request.urlopen") as post:
            self.assertEqual(whatsapp.send_queued(NOON)["cancelled"], 1)
        post.assert_not_called()
        self.assertIn("agreed", self.wa().cancel_reason)

    def test_reminder_cancelled_when_data_already_arrived(self):
        setup_whatsapp()
        link_templates()
        self.run_automation()
        Task.objects.filter(pk=self.wa().task_id).update(stage=Stage.RECEIVED)
        with mock.patch("urllib.request.urlopen") as post:
            self.assertEqual(whatsapp.send_queued(NOON)["cancelled"], 1)
        post.assert_not_called()

    def test_refusal_fails_at_once_network_error_retries(self):
        setup_whatsapp()
        link_templates()
        self.run_automation()
        with mock.patch("urllib.request.urlopen", side_effect=http_error(400, 132001, "Template does not exist")):
            whatsapp.send_queued(NOON)
        m = self.wa()
        self.assertEqual((m.status, m.attempts), (OutgoingMessage.Status.FAILED, 1))
        self.assertIn("132001", m.last_error)
        m.status, m.attempts = OutgoingMessage.Status.QUEUED, 0
        m.save()
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("no route")):
            for hour in (12, 13, 14):
                whatsapp.send_queued(NOON.replace(hour=hour))
        m.refresh_from_db()
        self.assertEqual((m.status, m.attempts), (OutgoingMessage.Status.FAILED, 3))

    def test_message_prepared_before_linking_goes_by_hand(self):
        setup_whatsapp()
        link_templates()
        self.run_automation()
        OutgoingMessage.objects.filter(channel="WHATSAPP").update(params={})
        with mock.patch("urllib.request.urlopen") as post:
            self.assertEqual(whatsapp.send_queued(NOON)["held"], 1)
        post.assert_not_called()
        self.assertEqual(self.wa().status, OutgoingMessage.Status.HELD)

    def test_release_held_queues_only_agreed_clients(self):
        self.run_automation()  # settings off: held
        other = h.client(file_no="D2", name="Demo Two Traders", pan="ABCPD1234E", mobile="9123456780")
        OutgoingMessage.objects.create(dedupe_key="o1", kind="REMINDER", channel="WHATSAPP", to=other.mobile,
                                       client=other, subject="s", body="b", params=self.wa().params)
        setup_whatsapp()
        link_templates()
        self.assertEqual(whatsapp.release_held(), 1)
        self.assertEqual(self.wa().status, OutgoingMessage.Status.QUEUED)
        self.assertEqual(OutgoingMessage.objects.get(dedupe_key="o1").status, OutgoingMessage.Status.HELD)


def signed(body):
    return "sha256=" + hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()


@mock.patch.dict(os.environ, ENV)
class WebhookTests(EngineBase):
    url = "/messages/whatsapp/webhook/"

    def setUp(self):
        super().setUp()
        self.c.mobile = "9876543210"
        self.c.whatsapp_opt_in, self.c.whatsapp_opt_in_source = True, "Engagement letter"
        self.c.save()
        self.m = OutgoingMessage.objects.create(
            dedupe_key="s1", kind="REMINDER", channel="WHATSAPP", to="9876543210", client=self.c, subject="s",
            body="b", status=OutgoingMessage.Status.SENT, provider_message_id="wamid.ABC", delivery_status="sent")

    def post(self, value, signature=None):
        body = json.dumps({"object": "whatsapp_business_account",
                           "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}]}).encode()
        return self.client.post(self.url, body, content_type="application/json",
                                HTTP_X_HUB_SIGNATURE_256=signature if signature is not None else signed(body))

    def test_verification_handshake_without_login(self):
        r = self.client.get(self.url, {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
        self.assertEqual((r.status_code, r.content), (200, b"42"))
        r = self.client.get(self.url, {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "42"})
        self.assertEqual(r.status_code, 403)

    def test_unsigned_or_wrongly_signed_calls_are_refused(self):
        status = {"statuses": [{"id": "wamid.ABC", "status": "read", "timestamp": "1764835200"}]}
        self.assertEqual(self.post(status, signature="").status_code, 403)
        self.assertEqual(self.post(status, signature="sha256=" + "0" * 64).status_code, 403)
        self.m.refresh_from_db()
        self.assertEqual(self.m.delivery_status, "sent")

    def test_delivery_ticks_never_go_backwards_and_failure_shows(self):
        self.post({"statuses": [{"id": "wamid.ABC", "status": "read", "timestamp": "1764835200"}]})
        self.post({"statuses": [{"id": "wamid.ABC", "status": "delivered", "timestamp": "1764835100"}]})
        self.m.refresh_from_db()
        self.assertEqual(self.m.delivery_status, "read")
        self.post({"statuses": [{"id": "wamid.ABC", "status": "failed", "timestamp": "1764835300",
                                 "errors": [{"code": 131026, "title": "Message undeliverable"}]}]})
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, OutgoingMessage.Status.FAILED)
        self.assertIn("131026", self.m.last_error)

    def test_reply_recorded_once_and_stop_withdraws_consent(self):
        msg = {"from": "919876543210", "id": "wamid.IN1", "timestamp": "1764835200", "type": "text",
               "text": {"body": "Sending the sales register today"}}
        self.post({"messages": [msg]})
        self.post({"messages": [msg]})  # Meta may repeat a call
        reply = WhatsAppInbound.objects.get()
        self.assertEqual((reply.client, reply.handled), (self.c, False))
        self.post({"messages": [{**msg, "id": "wamid.IN2", "text": {"body": "STOP"}}]})
        self.c.refresh_from_db()
        self.assertFalse(self.c.whatsapp_opt_in)
        self.assertIn("STOP", self.c.whatsapp_opt_in_source)


@mock.patch.dict(os.environ, ENV)
class PageTests(EngineBase):
    def test_settings_partner_only_and_test_send(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("comms:whatsapp")).status_code, 403)
        self.assertEqual(self.client.get(reverse("comms:whatsapp_replies")).status_code, 200)
        self.client.force_login(self.partner)
        self.assertEqual(self.client.get(reverse("comms:whatsapp")).status_code, 200)
        r = self.client.post(reverse("comms:whatsapp"), {
            "enabled": "on", "test_mode": "on", "test_number": "90000 00001", "phone_number_id": "123456789012345",
            "api_version": "v23.0", "send_from_hour": 9, "send_until_hour": 19, "daily_limit": 200})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(WhatsAppSettings.get().test_number, "9000000001")
        with mock.patch("urllib.request.urlopen", return_value=ok_response()) as post:
            self.client.post(reverse("comms:whatsapp_test"), {"to": "9000000001"})
        self.assertEqual(json.loads(post.call_args[0][0].data)["template"]["name"], "hello_world")
        self.assertIn("Test WhatsApp sent", WhatsAppSettings.get().last_test)

    def test_template_page_shows_meta_text_and_unlinks_on_change(self):
        self.client.force_login(self.manager)
        url = reverse("comms:template_edit", args=["ACK", "WHATSAPP"])
        r = self.client.get(url)
        self.assertContains(r, "Text to submit to Meta")
        self.assertContains(r, "{{1}}")
        body = DEFAULTS[("ACK", "WHATSAPP")][1]
        self.client.post(url, {"subject": "", "body": body, "wa_template_name": "office_ack", "wa_language": "en"})
        self.assertEqual(MessageTemplate.objects.get(kind="ACK", channel="WHATSAPP").wa_template_name, "office_ack")
        self.client.post(url, {"subject": "", "body": body.replace("Thank you", "Thanks"),
                               "wa_template_name": "office_ack", "wa_language": "en"})
        self.assertEqual(MessageTemplate.objects.get(kind="ACK", channel="WHATSAPP").wa_template_name, "")
        self.client.post(url, {"subject": "", "body": body.replace("Thank you", "Thanks"),
                               "wa_template_name": "office_ack_v2", "wa_language": "en"})
        self.assertEqual(MessageTemplate.objects.get(kind="ACK", channel="WHATSAPP").wa_template_name, "office_ack_v2")

    def test_client_form_records_consent(self):
        self.client.force_login(self.partner)
        r = self.client.get(reverse("clients:detail", args=[self.c.pk]))
        self.assertContains(r, "Not agreed")
