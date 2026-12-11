"""
SMS to STAFF through an Indian SMS provider — never to clients (office policy: SMS is too easily spoofed).

Every commercial SMS in India must follow TRAI's TCCCPR, 2018 (DLT): the firm registers as a principal entity, gets
a 6-letter sender ID (header) and registers each message text as a template. The provider rejects any SMS whose
text does not match a registered template exactly. So, here:
  * the office wording of each staff alert (Message templates → SMS) is shown as the DLT text, with each
    per-message placeholder written as {#var#} and the firm name written in as it is;
  * once DLT approves it, its template ID is entered on that page — only then does that alert go by SMS;
  * each filled-in value is cut to 30 characters on one line (DLT's usual limit for a {#var#}).

The provider is not fixed: most Indian SMS APIs take the same few values (key, mobile, message, sender, DLT entity
and template IDs) by GET or POST, so the office copies the names from the provider's API page into Staff alerts.
The API key is read from OFFICE_SMS_API_KEY in config.env — never the database, never the logs.

Safety rules for every run (as for email and WhatsApp): only when set up and switched on; only within sending hours
and the daily limit; TEST MODE sends to the office test mobile; an alert that is no longer right (work completed,
moved to someone else) is cancelled instead of sent; network failures are retried twice, a refusal is not.
"""
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

from django.utils import timezone

from apps.comms.models import StaffAlertSettings

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
BATCH = 25
VAR_LIMIT = 30
FIRM_LEVEL = ("firm_name",)
MAX_LENGTH = 306  # two SMS parts
_PH = re.compile(r"\{([a-zA-Z_]+)\}")
_PARAM = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def dlt_text(body, firm=None):
    """The text to register on the DLT portal for this wording."""
    from apps.comms.render import firm_context

    firm = firm or firm_context()
    return _PH.sub(lambda m: str(firm.get(m.group(1), "")) if m.group(1) in FIRM_LEVEL else "{#var#}", body or "")


def dlt_problems(body):
    body = body or ""
    if "{firm_signature}" in body:
        return "Use {firm_name} in an SMS, not {firm_signature} (an SMS has no signature block)."
    if "\n" in body.strip():
        return "An SMS is one paragraph — remove the line breaks."
    for name in ("documents", "work_list", "day_list"):
        if "{" + name + "}" in body:
            return "{" + name + "} is a list and cannot go in an SMS."
    longest = len(dlt_text(body).replace("{#var#}", "x" * VAR_LIMIT))
    if longest > MAX_LENGTH:
        return f"Too long for an SMS: up to {longest} characters with full values; keep it under {MAX_LENGTH}."
    return ""


def sms_value(value):
    text = re.sub(r"\s+", " ", " ".join(ln.strip().lstrip("•-*").strip() for ln in str(value).splitlines())).strip()
    return text[:VAR_LIMIT] or "-"


def mobile10(mobile):
    digits = "".join(ch for ch in str(mobile or "") if ch.isdigit())[-10:]
    return digits if len(digits) == 10 else ""


class SendError(Exception):
    def __init__(self, text, retry):
        super().__init__(text)
        self.retry = retry


def _call(cfg, mobile, message, template_id):
    """Hand one SMS to the provider. Returns the provider's reply (shortened). Raises SendError."""
    values = {"api_key": cfg.api_key(), "mobile": mobile, "mobile91": f"91{mobile}", "message": message,
              "template_id": template_id, "sender_id": cfg.sender_id, "entity_id": cfg.dlt_entity_id}
    pairs = [(k, _PARAM.sub(lambda m: str(values.get(m.group(1), "")), v)) for k, v in cfg.params()]
    headers = {"User-Agent": "OfficeAutomation/1.0"}
    if cfg.gateway_key_header:
        headers[cfg.gateway_key_header] = cfg.api_key()
    url, data = cfg.gateway_url, None
    if cfg.gateway_method == StaffAlertSettings.Method.GET:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(pairs)
    elif cfg.gateway_method == StaffAlertSettings.Method.POST_JSON:
        data = json.dumps(dict(pairs)).encode()
        headers["Content-Type"] = "application/json"
    else:
        data = urllib.parse.urlencode(pairs).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="GET" if data is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            reply = resp.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read(300).decode("utf-8", "replace") if exc.fp else ""
        raise SendError(f"SMS provider refused ({exc.code}): {body or exc.reason}"[:250],
                        retry=exc.code == 429 or exc.code >= 500)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # the reason only — never the address, which may carry the API key
        raise SendError(f"Could not reach the SMS provider: {getattr(exc, 'reason', exc)}"[:250], retry=True)
    if cfg.success_text and cfg.success_text.lower() not in reply.lower():
        raise SendError(f"SMS provider's reply: {reply[:200]}", retry=False)
    return reply[:120]


def send_queued(now=None):
    from apps.comms.alerts import still_needed
    from apps.work.models import OutgoingMessage

    now = now or timezone.now()
    cfg = StaffAlertSettings.get()
    ok, why = cfg.sms_ready
    if not ok:
        return {"sent": 0, "skipped": why}
    local = timezone.localtime(now)
    if not cfg.send_from_hour <= local.hour < cfg.send_until_hour:
        return {"sent": 0, "skipped": "outside sending hours"}
    sent_today = OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.SMS, status=OutgoingMessage.Status.SENT,
                                                sent_at__date=local.date()).count()
    room = max(0, cfg.daily_limit - sent_today)
    if not room:
        return {"sent": 0, "skipped": "daily limit reached"}
    due = (OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.SMS, status=OutgoingMessage.Status.QUEUED,
                                          send_after__lte=now).exclude(to="")
           .select_related("task", "staff").order_by("send_after", "pk"))
    sent = failed = cancelled = 0
    for m in due[:min(room, BATCH)]:
        reason = still_needed(m, now)
        if reason:
            m.status, m.cancel_reason = OutgoingMessage.Status.CANCELLED, reason[:120]
            m.save(update_fields=["status", "cancel_reason"])
            cancelled += 1
            continue
        to = mobile10(cfg.sms_test_mobile if cfg.sms_test_mode else m.to)
        try:
            if not to:
                raise SendError("Not a 10-digit mobile number", retry=False)
            if not m.params.get("template_id"):
                raise SendError("No DLT template ID for this alert", retry=False)
            m.provider_message_id = _call(cfg, to, m.body, m.params["template_id"])[:128]
            m.status, m.sent_at, m.sent_to, m.last_error = OutgoingMessage.Status.SENT, timezone.now(), to, ""
            m.save(update_fields=["status", "sent_at", "sent_to", "last_error", "provider_message_id"])
            sent += 1
        except SendError as exc:
            logger.warning("SMS %s failed: %s", m.pk, exc)
            m.attempts += 1
            m.last_error = str(exc)[:255]
            if not exc.retry or m.attempts >= MAX_ATTEMPTS:
                m.status = OutgoingMessage.Status.FAILED
            else:
                m.send_after = timezone.now() + timedelta(minutes=10 * m.attempts)
            m.save(update_fields=["attempts", "last_error", "status", "send_after"])
            failed += 1
    return {"sent": sent, "failed": failed, "cancelled": cancelled}


def send_test(to):
    """Send the morning-list SMS with sample values to `to` straight away. Returns (ok, text)."""
    from apps.comms.models import MessageTemplate
    from apps.comms.render import firm_context, render

    cfg = StaffAlertSettings.get()
    mobile = mobile10(to)
    tpl = MessageTemplate.objects.filter(kind="ST_DAY", channel="SMS").exclude(dlt_template_id="").first()
    if not mobile:
        result = (False, "Enter a 10-digit mobile number.")
    elif not (cfg.gateway_url and cfg.params() and cfg.api_key()):
        result = (False, "Fill in the provider's address and values, and set OFFICE_SMS_API_KEY in config.env.")
    elif tpl is None:
        result = (False, "Enter the DLT template ID of the 'morning work list' SMS (Message templates) first.")
    else:
        _, body = render("ST_DAY", "SMS", {**firm_context(), "recipient": "Test", "due_today": "2",
                                          "overdue_count": "1", "review_count": "0", "open_count": "9"})
        try:
            reply = _call(cfg, mobile, body, tpl.dlt_template_id)
            result = (True, f"Test SMS handed to the provider for {mobile} at {timezone.localtime():%d-%m-%Y %H:%M}. "
                            f"Reply: {reply}")
        except SendError as exc:
            result = (False, str(exc))
    cfg.last_test = result[1][:255]
    cfg.save(update_fields=["last_test"])
    return result
