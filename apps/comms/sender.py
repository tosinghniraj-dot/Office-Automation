"""
The email engine: sends QUEUED emails from the Outbox, safely.

Safety rules, in order, for every run (each minute, from the automation):
  * nothing is sent unless Mail settings are complete and sending is switched on;
  * only within the sending hours, and never more than the daily limit;
  * TEST MODE sends every email to the office test address, with the real recipient shown in the subject;
  * a reminder is checked again just before sending — if the data has since arrived, the task is closed or the
    client's reminders were switched off, it is cancelled instead of sent;
  * a failure is retried twice (after 10 and 20 minutes) and then marked FAILED with the error, for a person to see.
"""
import logging
from datetime import timedelta

from django.core.mail import EmailMessage, get_connection
from django.core.mail.message import make_msgid
from django.db.models import Q
from django.utils import timezone

from apps.comms.models import MailSettings

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
BATCH = 25


def connection(cfg):
    return get_connection(
        host=cfg.host, port=cfg.port, username=cfg.username, password=cfg.password(),
        use_tls=cfg.port == 587, use_ssl=cfg.port == 465, timeout=30, fail_silently=False,
    )


def build_email(cfg, msg_or_none, to, subject, body):
    real_to = to
    if cfg.test_mode:
        subject = f"[TEST for {real_to}] {subject}"
        to = cfg.test_address
    email = EmailMessage(
        subject=subject, body=body, from_email=f"{cfg.from_name} <{cfg.username}>", to=[to],
        reply_to=[cfg.reply_to] if cfg.reply_to else None,
        bcc=[cfg.bcc_office] if cfg.bcc_office and not cfg.test_mode and msg_or_none is not None
        and msg_or_none.client_id else None,
    )
    return email, to


def still_needed(m):
    """For reminders: is the reminder still right at the moment of sending? (reason if not)"""
    from apps.comms.alerts import still_needed as staff_alert_needed
    from apps.comms.render import STAFF_KINDS
    from apps.work.models import OutgoingMessage, Stage

    if m.kind in STAFF_KINDS:
        return staff_alert_needed(m)
    if m.kind not in (OutgoingMessage.Kind.REMINDER, OutgoingMessage.Kind.OVERDUE) or not m.task_id:
        return ""
    t = m.task
    if t.stage != Stage.WAITING or t.reminders_stopped:
        return "No longer needed (data received / task moved on)"
    if not t.client.reminders_enabled:
        return "Reminders switched off for this client"
    return ""


def send_queued(now=None):
    """Send what is due. Returns a summary dict."""
    from apps.work.models import OutgoingMessage

    now = now or timezone.now()
    cfg = MailSettings.get()
    ok, why = cfg.ready
    if not ok:
        return {"sent": 0, "skipped": why}
    local = timezone.localtime(now)
    if not cfg.send_from_hour <= local.hour < cfg.send_until_hour and not _has_internal_due(now):
        return {"sent": 0, "skipped": "outside sending hours"}
    sent_today = OutgoingMessage.objects.filter(
        channel=OutgoingMessage.Channel.EMAIL, status=OutgoingMessage.Status.SENT,
        sent_at__date=local.date(), sent_to__gt="").count()
    room = max(0, cfg.daily_limit - sent_today)
    if not room:
        return {"sent": 0, "skipped": "daily limit reached"}
    due = (OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.EMAIL, status=OutgoingMessage.Status.QUEUED,
                                          send_after__lte=now).exclude(to="")
           .select_related("task__client", "client").order_by("send_after", "pk"))
    in_hours = cfg.send_from_hour <= local.hour < cfg.send_until_hour
    if not in_hours:  # outside hours only internal mail (reports to partners) goes
        due = due.filter(client__isnull=True)
    sent = failed = cancelled = 0
    conn = None
    for m in due[:min(room, BATCH)]:
        reason = still_needed(m)
        if reason:
            m.status, m.cancel_reason = OutgoingMessage.Status.CANCELLED, reason[:120]
            m.save(update_fields=["status", "cancel_reason"])
            cancelled += 1
            continue
        try:
            if conn is None:
                conn = connection(cfg)
                conn.open()
            email, actual = build_email(cfg, m, m.to, m.subject, m.body)
            # our own Message-ID, so a client's reply (In-Reply-To) can be traced back to this task
            msg_id = make_msgid(domain=(cfg.username.rsplit("@", 1)[-1] or None))
            email.extra_headers["Message-ID"] = msg_id
            email.connection = conn
            email.send()
            m.status, m.sent_at, m.sent_to, m.last_error = OutgoingMessage.Status.SENT, timezone.now(), actual, ""
            m.email_message_id = msg_id[:255]
            m.save(update_fields=["status", "sent_at", "sent_to", "last_error", "email_message_id"])
            sent += 1
        except Exception as exc:  # network, login, refused recipient...
            logger.warning("Email %s failed: %s", m.pk, exc)
            m.attempts += 1
            m.last_error = f"{type(exc).__name__}: {exc}"[:255]
            if m.attempts >= MAX_ATTEMPTS:
                m.status = OutgoingMessage.Status.FAILED
            else:
                m.send_after = timezone.now() + timedelta(minutes=10 * m.attempts)
            m.save(update_fields=["attempts", "last_error", "status", "send_after"])
            failed += 1
            conn = None  # reconnect for the next one
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    return {"sent": sent, "failed": failed, "cancelled": cancelled}


def _has_internal_due(now):
    from apps.work.models import OutgoingMessage

    return OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.EMAIL, status=OutgoingMessage.Status.QUEUED,
                                          send_after__lte=now, client__isnull=True).exclude(to="").exists()


def send_test(to):
    """Send one test email straight away (Mail settings → Send test). Returns (ok, text)."""
    cfg = MailSettings.get()
    if not (cfg.username and cfg.host and cfg.password()):
        return False, "Fill in the mailbox and set OFFICE_SMTP_PASSWORD in config.env first."
    try:
        email = EmailMessage(
            subject="Office Automation – test email",
            body="This is a test email from the office automation app. If you can read it, sending works.",
            from_email=f"{cfg.from_name} <{cfg.username}>", to=[to], connection=connection(cfg))
        email.send()
        result = (True, f"Test email sent to {to} at {timezone.localtime():%d-%m-%Y %H:%M}.")
    except Exception as exc:
        result = (False, f"Could not send: {type(exc).__name__}: {exc}"[:250])
    cfg.last_test = result[1][:255]
    cfg.save(update_fields=["last_test"])
    return result


def release_held_emails():
    """When sending is switched on: move held client emails (with an address) to the queue."""
    from apps.work.models import OutgoingMessage

    return (OutgoingMessage.objects.filter(channel=OutgoingMessage.Channel.EMAIL, status=OutgoingMessage.Status.HELD)
            .exclude(Q(to="") | Q(to__isnull=True)).update(status=OutgoingMessage.Status.QUEUED,
                                                           send_after=timezone.now()))
