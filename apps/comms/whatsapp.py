"""
WhatsApp Business Platform (Cloud API, by Meta) — automatic WhatsApp to clients, with the same care as email.

How a message goes out automatically
  * WhatsApp allows a business to START a conversation only with a template that Meta has approved. The office
    wording (Message templates) is turned into the text to submit to Meta: firm-level words (firm name, signature)
    are written in as they are, each per-message placeholder becomes {{1}}, {{2}} … in order. Once Meta approves it,
    its name is entered on the template page — from then on that message type can go automatically.
  * The client must have AGREED to WhatsApp messages (ticked on the client, with how they agreed). WhatsApp's
    Business Policy requires this opt-in, and it is good practice under the DPDP Act, 2023.
  * Otherwise the message stays click-to-send in the Outbox, exactly as before.

Safety rules for every run (each minute, from the automation) — the same as email:
  nothing unless WhatsApp settings are complete and switched on; only within sending hours and the daily limit;
  TEST MODE sends everything to the office test number; a reminder is re-checked just before sending; a client who
  has since withdrawn consent is never messaged; network failures are retried twice, a refusal by Meta is not.

Delivery ticks and client replies come back through the webhook (/messages/whatsapp/webhook/). Meta can reach it
only when the app has a public HTTPS address — on the office LAN, messages still go out; ticks and replies wait
until the app is hosted.

The access token is read from OFFICE_WHATSAPP_TOKEN in config.env (never the database); the webhook needs
OFFICE_WHATSAPP_APP_SECRET (to check Meta's signature) and OFFICE_WHATSAPP_VERIFY_TOKEN.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.utils import timezone

logger = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"
MAX_ATTEMPTS = 3
BATCH = 25
TEMPLATE_NAME_RE = re.compile(r"^[a-z0-9_]{1,512}$")
# message types that may go by WhatsApp (escalations and reports are internal email)
WA_KINDS = ("REMINDER", "OVERDUE", "ACK")
# placeholders that are the same in every message: written into the Meta text as they are
FIRM_LEVEL = ("firm_name", "firm_signature")
STOP_WORDS = {"STOP", "UNSUBSCRIBE", "STOP MESSAGES", "BAND KARO", "बंद करो"}
STATUS_RANK = {"sent": 1, "delivered": 2, "read": 3, "failed": 4}
_PH = re.compile(r"\{([a-zA-Z_]+)\}")


# ── template text for Meta ──────────────────────────────────────────────────

def meta_template(body, firm=None):
    """(text to submit to Meta, [placeholder names in the order of {{1}}, {{2}} …])."""
    from apps.comms.render import firm_context

    firm = firm or firm_context()
    params = []

    def repl(m):
        name = m.group(1)
        if name in FIRM_LEVEL:
            return str(firm.get(name, ""))
        params.append(name)
        return "{{%d}}" % len(params)

    return _PH.sub(repl, body or ""), params


def meta_problems(body):
    """Meta's rules for a template body that the office wording could break. '' if fine."""
    text, params = meta_template(body)
    stripped = text.strip()
    if not params:
        return ""
    if stripped.startswith("{{"):
        return "For WhatsApp the message may not start with a placeholder — begin with a word, e.g. 'Dear'."
    if stripped.endswith("}}"):
        return "For WhatsApp the message may not end with a placeholder — end with words, e.g. '– {firm_name}'."
    if re.search(r"\}\}\s*\{\{", text):
        return "For WhatsApp two placeholders may not stand next to each other — put a word between them."
    return ""


def param_value(value):
    """Meta refuses parameters with line breaks, tabs or more than 4 spaces in a row: lists become 'a; b'."""
    lines = [ln.strip().lstrip("•-*").strip() for ln in str(value).splitlines()]
    text = "; ".join(ln for ln in lines if ln)
    return re.sub(r"\s{2,}", " ", text)[:1000] or "-"


def linked_template(kind):
    """The office template for `kind` if it is linked to an approved Meta template, else None."""
    from apps.comms.models import MessageTemplate

    return (MessageTemplate.objects.filter(kind=kind, channel="WHATSAPP").exclude(wa_template_name="").first()
            if kind in WA_KINDS else None)


def can_go_automatically(kind, to, client):
    """Should a new WhatsApp message be queued for automatic sending (else: click-to-send)?"""
    from apps.comms.models import WhatsAppSettings

    return bool(to and client is not None and client.whatsapp_opt_in and WhatsAppSettings.get().enabled
                and linked_template(kind))


def wa_number(mobile):
    digits = "".join(ch for ch in str(mobile or "") if ch.isdigit())[-10:]
    return f"91{digits}" if len(digits) == 10 else ""


# ── the Cloud API ───────────────────────────────────────────────────────────

class SendError(Exception):
    def __init__(self, text, retry):
        super().__init__(text)
        self.retry = retry


def _post(cfg, payload):
    """POST one message to the Cloud API. Returns Meta's message id; raises SendError."""
    url = f"{GRAPH}/{cfg.api_version}/{cfg.phone_number_id}/messages"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {cfg.token()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read() or b"{}").get("error", {})
        except ValueError:
            err = {}
        code = err.get("code", exc.code)
        text = f"WhatsApp refused ({code}): {err.get('error_user_msg') or err.get('message') or exc.reason}"
        # 429 / 5xx / Meta's throttling codes are worth another try; a refusal (bad template, number…) is not
        raise SendError(text, retry=exc.code == 429 or exc.code >= 500 or code in (4, 80007, 130429, 131048, 131056))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SendError(f"No connection to WhatsApp: {exc}", retry=True)
    try:
        return data["messages"][0]["id"]
    except (KeyError, IndexError, TypeError):
        raise SendError(f"Unexpected answer from WhatsApp: {str(data)[:150]}", retry=False)


def template_payload(to, tpl_name, language, values):
    comp = [{"type": "body", "parameters": [{"type": "text", "text": param_value(v)} for v in values]}] if values else []
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "template",
            "template": {"name": tpl_name, "language": {"code": language}, "components": comp}}


def still_needed(m):
    from apps.comms import sender

    reason = sender.still_needed(m)
    if reason:
        return reason
    if m.client_id and not m.client.whatsapp_opt_in:
        return "Client has not agreed to WhatsApp (or withdrew)"
    return ""


def send_queued(now=None):
    """Send the QUEUED WhatsApp messages that are due. Returns a summary dict."""
    from apps.comms.models import WhatsAppSettings
    from apps.work.models import OutgoingMessage

    now = now or timezone.now()
    cfg = WhatsAppSettings.get()
    ok, why = cfg.ready
    if not ok:
        return {"sent": 0, "skipped": why}
    local = timezone.localtime(now)
    if not cfg.send_from_hour <= local.hour < cfg.send_until_hour:
        return {"sent": 0, "skipped": "outside sending hours"}
    sent_today = OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.WHATSAPP, sent_at__date=local.date(),
                                                status=OutgoingMessage.Status.SENT).exclude(provider_message_id="").count()
    room = max(0, cfg.daily_limit - sent_today)
    if not room:
        return {"sent": 0, "skipped": "daily limit reached"}
    due = (OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.WHATSAPP, status=OutgoingMessage.Status.QUEUED,
                                          send_after__lte=now).exclude(to="")
           .select_related("task__client", "client").order_by("send_after", "pk"))
    sent = failed = cancelled = held = 0
    for m in due[:min(room, BATCH)]:
        reason = still_needed(m)
        if reason:
            m.status, m.cancel_reason = OutgoingMessage.Status.CANCELLED, reason[:120]
            m.save(update_fields=["status", "cancel_reason"])
            cancelled += 1
            continue
        tpl = linked_template(m.kind)
        names = meta_template(tpl.body)[1] if tpl else []
        if not tpl or any(n not in m.params for n in names):
            # template unlinked since, or the message was prepared before this wording: send it by hand
            m.status = OutgoingMessage.Status.HELD
            m.last_error = "Not sent automatically: no approved template for this wording — send by hand"
            m.save(update_fields=["status", "last_error"])
            held += 1
            continue
        to = wa_number(cfg.test_number if cfg.test_mode else m.to)
        try:
            msg_id = _post(cfg, template_payload(to, tpl.wa_template_name, tpl.wa_language, [m.params[n] for n in names]))
        except SendError as exc:
            logger.warning("WhatsApp %s failed: %s", m.pk, exc)
            m.attempts += 1
            m.last_error = str(exc)[:255]
            if m.attempts >= MAX_ATTEMPTS or not exc.retry:
                m.status = OutgoingMessage.Status.FAILED
            else:
                m.send_after = timezone.now() + timedelta(minutes=10 * m.attempts)
            m.save(update_fields=["attempts", "last_error", "status", "send_after"])
            failed += 1
            continue
        m.status, m.sent_at, m.sent_to, m.last_error = OutgoingMessage.Status.SENT, timezone.now(), to, ""
        m.provider_message_id, m.delivery_status, m.delivery_updated_at = msg_id, "sent", timezone.now()
        m.save(update_fields=["status", "sent_at", "sent_to", "last_error", "provider_message_id",
                              "delivery_status", "delivery_updated_at"])
        sent += 1
    return {"sent": sent, "failed": failed, "cancelled": cancelled, "held": held}


def send_test(to):
    """Send Meta's ready-made 'hello_world' template (every new WhatsApp account has it) to `to`. (ok, text)"""
    from apps.comms.models import WhatsAppSettings

    cfg = WhatsAppSettings.get()
    number = wa_number(to)
    if not (cfg.phone_number_id and cfg.token()):
        result = (False, "Fill in the Phone number ID and set OFFICE_WHATSAPP_TOKEN in config.env first.")
    elif not number:
        result = (False, "Enter a 10-digit mobile number.")
    else:
        try:
            _post(cfg, template_payload(number, "hello_world", "en_US", []))
            result = (True, f"Test WhatsApp sent to {to} at {timezone.localtime():%d-%m-%Y %H:%M}.")
        except SendError as exc:
            result = (False, str(exc)[:250])
    cfg.last_test = result[1][:255]
    cfg.save(update_fields=["last_test"])
    return result


def release_held():
    """When automatic WhatsApp is switched on: queue held messages that may now go automatically."""
    from apps.work.models import OutgoingMessage

    n = 0
    held = (OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.WHATSAPP, status=OutgoingMessage.Status.HELD)
            .exclude(to="").select_related("client"))
    for m in held:
        tpl = linked_template(m.kind)
        if (tpl and m.client and m.client.whatsapp_opt_in
                and all(name in m.params for name in meta_template(tpl.body)[1])):
            m.status, m.send_after, m.last_error = OutgoingMessage.Status.QUEUED, timezone.now(), ""
            m.save(update_fields=["status", "send_after", "last_error"])
            n += 1
    return n


# ── webhook: delivery ticks, replies, STOP ──────────────────────────────────

def verify_token():
    return os.environ.get("OFFICE_WHATSAPP_VERIFY_TOKEN", "")


def signature_ok(raw_body, header):
    """Meta signs every webhook call with the app secret (X-Hub-Signature-256: sha256=<hex>)."""
    secret = os.environ.get("OFFICE_WHATSAPP_APP_SECRET", "")
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


def _when(ts):
    try:
        return datetime.fromtimestamp(int(ts), tz=dt_timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return timezone.now()


def handle_webhook(payload):
    """Apply one webhook call. Returns counts {statuses, replies, opt_outs}."""
    out = {"statuses": 0, "replies": 0, "opt_outs": 0}
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for st in value.get("statuses") or []:
                out["statuses"] += _apply_status(st)
            for msg in value.get("messages") or []:
                replied, stopped = _record_reply(msg)
                out["replies"] += replied
                out["opt_outs"] += stopped
    return out


def _apply_status(st):
    from apps.work.models import OutgoingMessage

    status = str(st.get("status", "")).lower()
    m = OutgoingMessage.objects.filter(provider_message_id=str(st.get("id", ""))).first() if st.get("id") else None
    if not m or status not in STATUS_RANK or STATUS_RANK[status] <= STATUS_RANK.get(m.delivery_status, 0):
        return 0  # unknown message, or older news than what we have (ticks can arrive out of order)
    m.delivery_status, m.delivery_updated_at = status, _when(st.get("timestamp"))
    fields = ["delivery_status", "delivery_updated_at"]
    if status == "failed":
        err = (st.get("errors") or [{}])[0]
        m.status = OutgoingMessage.Status.FAILED
        m.last_error = f"Not delivered ({err.get('code', '')}): {err.get('title') or err.get('message') or ''}"[:255]
        fields += ["status", "last_error"]
    m.save(update_fields=fields)
    return 1


def _record_reply(msg):
    from apps.clients.models import Client
    from apps.comms.models import WhatsAppInbound

    msg_id = str(msg.get("id", ""))
    if not msg_id or WhatsAppInbound.objects.filter(wa_message_id=msg_id).exists():
        return 0, 0  # Meta may deliver the same call twice
    kind = str(msg.get("type", ""))[:20]
    text = ((msg.get("text") or {}).get("body") or (msg.get("button") or {}).get("text")
            or (msg.get("interactive") or {}).get("button_reply", {}).get("title") or "")
    if not text and kind:
        text = f"[{kind} received — open WhatsApp on the office phone to see it]"
    sender_no = str(msg.get("from", ""))[:20]
    last10 = "".join(ch for ch in sender_no if ch.isdigit())[-10:]
    client = Client.objects.filter(mobile__endswith=last10).order_by("pk").first() if len(last10) == 10 else None
    WhatsAppInbound.objects.create(wa_message_id=msg_id, from_number=sender_no, client=client,
                                   received_at=_when(msg.get("timestamp")), kind=kind, text=text[:4000])
    stopped = 0
    if client and client.whatsapp_opt_in and text.strip().upper().rstrip(".!") in STOP_WORDS:
        client.whatsapp_opt_in = False
        client.whatsapp_opt_in_source = f"Withdrawn: client replied '{text.strip()[:20]}' on " \
                                        f"{timezone.localtime():%d-%m-%Y}"
        client.save(update_fields=["whatsapp_opt_in", "whatsapp_opt_in_source", "whatsapp_opt_in_at"])
        from apps.core import audit
        from apps.core.models import ActivityLog

        audit.log(None, ActivityLog.Action.UPDATE, client, note="WhatsApp consent withdrawn by the client (STOP)")
        stopped = 1
    return 1, stopped
