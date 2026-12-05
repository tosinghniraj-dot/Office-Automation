"""
Reading client emails from the office mailbox (IMAP) — Phase 3.6.

What it does, every few minutes (from the automation):
  * opens the office mailbox READ-ONLY: nothing is marked as read, moved or deleted, so people using the mailbox
    in Gmail see it exactly as before;
  * looks only at emails that arrived since the last look (by IMAP UID). The first run starts from "now", so the
    old mailbox is not copied;
  * keeps an email only if it is a reply to an email the app sent (its In-Reply-To / References names one of our
    Message-IDs — then the task is known too), or it comes from a client's email address or a client contact's
    address. Everything else in the mailbox is left alone (data minimisation — DPDP Act, 2023);
  * skips auto-replies (out-of-office, delivery reports) and the office's own emails;
  * suggests the document from the subject and the attachment names (Document types → keywords), and keeps a copy
    of the attachments on this server if Mail settings say so;
  * lists them under Client mail, where one click records the email in the In-Out register — which then moves the
    waiting work, stops reminders and acknowledges, exactly as when it is recorded by hand.

It never acts on an email by itself: a person confirms the client and the document.
Microsoft 365 permits IMAP only with Microsoft sign-in (OAuth); that is not supported yet. Gmail / Google
Workspace works with the same App Password that sends the emails.
"""
import email
import email.policy
import imaplib
import logging
import re
import socket
from datetime import timedelta
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.text import get_valid_filename

logger = logging.getLogger(__name__)
BATCH = 50
BODY_LIMIT = 20_000
MAIL_DIR_NAME = "mail_attachments"
_MSGID = re.compile(r"<[^<>\s]+>")


def mail_dir():
    return Path(getattr(settings, "MAIL_ATTACHMENTS_DIR", Path(settings.BASE_DIR) / MAIL_DIR_NAME))


# ── matching ────────────────────────────────────────────────────────────────

def find_task_by_reply(msg):
    """The task whose email this one replies to, from In-Reply-To / References. (task, message) or (None, None)."""
    from apps.work.models import OutgoingMessage

    ids = _MSGID.findall(f"{msg.get('In-Reply-To', '')} {msg.get('References', '')}")
    if not ids:
        return None, None
    sent = (OutgoingMessage.objects.filter(email_message_id__in=ids).exclude(email_message_id="")
            .select_related("task", "client").order_by("-pk").first())
    return (sent.task, sent) if sent else (None, None)


def clients_for_address(address):
    """Active clients whose email, or a contact's email, is this address."""
    from apps.clients.models import Client

    address = (address or "").strip().lower()
    if not address:
        return []
    return list(Client.objects.filter(Q(email__iexact=address) | Q(contacts__email__iexact=address))
                .exclude(status=Client.Status.INACTIVE)
                .distinct().order_by("pk")[:5])


def suggest_document(text):
    """The document type whose keywords appear most in `text` (subject + file names). None if unclear."""
    from apps.work.models import DocumentType

    text = f" {re.sub(r'[^a-z0-9]+', ' ', (text or '').lower())} "
    best, best_score, tie = None, 0, False
    for dt in DocumentType.objects.filter(is_active=True).exclude(keywords=""):
        score = 0
        for word in (w.strip().lower() for w in dt.keywords.split(",")):
            word = re.sub(r"[^a-z0-9]+", " ", word).strip()
            if word and f" {word} " in text:
                score += 2 if " " in word else 1  # a phrase is stronger evidence than one word
        if score > best_score:
            best, best_score, tie = dt, score, False
        elif score and score == best_score:
            tie = True
    return None if tie else best


def is_auto_reply(msg):
    auto = (msg.get("Auto-Submitted", "") or "").lower()
    if auto and auto != "no":
        return True
    if msg.get("X-Autoreply") or msg.get("X-Autorespond") or (msg.get("Precedence", "") or "").lower() in ("bulk", "junk", "auto_reply"):
        return True
    sender = parseaddr(msg.get("From", ""))[1].lower()
    return sender.startswith(("mailer-daemon@", "postmaster@", "no-reply@", "noreply@"))


# ── parsing ─────────────────────────────────────────────────────────────────

def _body_text(msg):
    part = msg.get_body(preferencelist=("plain", "html")) if hasattr(msg, "get_body") else None
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, UnicodeError, AttributeError):
        return ""
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:BODY_LIMIT]


def _attachments(msg):
    out = []
    for part in msg.iter_attachments():
        name = part.get_filename() or f"attachment.{part.get_content_subtype() or 'bin'}"
        try:
            data = part.get_payload(decode=True) or b""
        except Exception:  # broken encoding in one part must not lose the email
            data = b""
        out.append((name, data))
    return out


def _received_at(msg):
    try:
        dt = parsedate_to_datetime(msg.get("Date", ""))
        return dt if dt.tzinfo else timezone.make_aware(dt)
    except (TypeError, ValueError, IndexError):
        return timezone.now()


# ── the run ─────────────────────────────────────────────────────────────────

def read_mailbox(now=None, force=False, imap_factory=None):
    """Read new client emails. Returns a summary dict. `force` ignores the read interval (Read now)."""
    from apps.comms.models import MailSettings

    now = now or timezone.now()
    cfg = MailSettings.get()
    ok, why = cfg.read_ready
    if not ok:
        return {"read": 0, "skipped": why}
    if not force and cfg.last_read_at and now < cfg.last_read_at + timedelta(minutes=cfg.read_every_minutes):
        return {"read": 0, "skipped": "not yet time"}
    factory = imap_factory or (lambda host: imaplib.IMAP4_SSL(host, 993, timeout=30))
    summary = {"read": 0, "kept": 0, "skipped_mail": 0}
    conn = None
    try:
        conn = factory(cfg.incoming_host)
        conn.login(cfg.username, cfg.password())
        status, data = conn.select(_quote(cfg.imap_folder), readonly=True)
        if status != "OK":
            raise imaplib.IMAP4.error(f"folder '{cfg.imap_folder}' not found")
        uidvalidity = _uidvalidity(conn)
        known = uidvalidity == cfg.imap_uidvalidity
        # after the first read, ask only for what is newer than the last email seen
        status, data = conn.uid("SEARCH", None, f"UID {cfg.imap_last_uid + 1}:*" if known else "ALL")
        uids = sorted(int(u) for u in (data[0] or b"").split()) if status == "OK" and data else []
        if not known:
            # first run, or the server renumbered the folder: start from the newest email, copy nothing old
            cfg.imap_uidvalidity, cfg.imap_last_uid = uidvalidity, (uids[-1] if uids else 0)
            summary["started_from_uid"] = cfg.imap_last_uid
        new = [u for u in uids if u > cfg.imap_last_uid][:BATCH]
        for uid in new:
            status, parts = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
            raw = next((p[1] for p in parts or [] if isinstance(p, tuple) and len(p) > 1), None)
            if status == "OK" and raw:
                summary["read"] += 1
                kept = keep_if_from_client(raw, uid, cfg)
                summary["kept" if kept else "skipped_mail"] += 1
            cfg.imap_last_uid = uid  # move on even past an unreadable email, so it cannot block the rest
        result = f"{summary['read']} new email(s), {summary['kept']} from clients"
    except (imaplib.IMAP4.error, OSError, socket.timeout) as exc:
        logger.warning("Reading the mailbox failed: %s", exc)
        summary["error"] = result = f"Could not read the mailbox: {type(exc).__name__}: {exc}"[:255]
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass
    cfg.last_read_at, cfg.last_read_result = now, f"{timezone.localtime(now):%d-%m-%Y %H:%M} — {result}"[:255]
    cfg.save(update_fields=["imap_uidvalidity", "imap_last_uid", "last_read_at", "last_read_result"])
    return summary


def _quote(folder):
    return f'"{folder}"' if " " in folder and not folder.startswith('"') else folder


def _uidvalidity(conn):
    try:
        status, data = conn.response("UIDVALIDITY")
        if data and data[0]:
            return (data[0].decode() if isinstance(data[0], bytes) else str(data[0]))[:20]
    except Exception:
        pass
    return "0"


def keep_if_from_client(raw, uid, cfg):
    """Parse one email; store it as an InboundEmail if it concerns a client. Returns True if kept."""
    from apps.comms.models import InboundEmail

    msg = email.message_from_bytes(raw, policy=email.policy.default)
    from_name, from_addr = parseaddr(str(msg.get("From", "")))
    from_addr = from_addr.lower()
    message_id = (str(msg.get("Message-ID", "")).strip() or f"<uid-{cfg.imap_uidvalidity}-{uid}@office>")[:255]
    if (not from_addr or from_addr == (cfg.username or "").lower() or is_auto_reply(msg)
            or InboundEmail.objects.filter(message_id=message_id).exists()):
        return False
    task, sent = find_task_by_reply(msg)
    if task is not None or sent is not None:
        client = task.client if task else sent.client
        note = f"Reply to the office's email '{sent.subject[:80]}'"
    else:
        found = clients_for_address(from_addr)
        if not found:
            return False  # not a client: leave it in the mailbox only
        client = found[0] if len(found) == 1 else None
        note = ("From the client's email address" if client
                else f"Address used by {len(found)} clients: " + ", ".join(c.file_no for c in found))[:160]
    files = _attachments(msg)
    subject = str(msg.get("Subject", ""))[:255]
    inbound = InboundEmail.objects.create(
        message_id=message_id, imap_uid=uid, received_at=_received_at(msg), from_address=from_addr[:254],
        from_name=(from_name or "")[:120], subject=subject, body_text=_body_text(msg), client=client, task=task,
        match_note=note, suggested_document=suggest_document(subject + " " + " ".join(n for n, _ in files)),
        attachments=[{"name": n[:200], "size": len(d), "path": ""} for n, d in files],
    )
    total = sum(len(d) for _, d in files)
    if files and cfg.save_attachments and total <= cfg.attachment_limit_mb * 1024 * 1024:
        inbound.attachments = _save_files(inbound, files)
        inbound.save(update_fields=["attachments"])
    return True


def _save_files(inbound, files):
    folder = mail_dir() / f"{inbound.received_at:%Y}" / f"{inbound.received_at:%m}" / str(inbound.pk)
    folder.mkdir(parents=True, exist_ok=True)
    out, used = [], set()
    for i, (name, data) in enumerate(files, start=1):
        safe = get_valid_filename(Path(name).name)[:120] or f"attachment-{i}"
        if safe in used:
            safe = f"{i}-{safe}"
        used.add(safe)
        (folder / safe).write_bytes(data)
        out.append({"name": name[:200], "size": len(data), "path": str((folder / safe).relative_to(mail_dir()))})
    return out


def attachment_path(inbound, index):
    """Absolute path of a kept attachment, or None — never outside the attachments folder."""
    try:
        rel = inbound.attachments[index]["path"]
    except (IndexError, KeyError, TypeError):
        return None
    if not rel:
        return None
    base = mail_dir().resolve()
    path = (base / rel).resolve()
    return path if path.is_relative_to(base) and path.is_file() else None


def record(inbound, user, client, document_type, period_key=""):
    """Record the email in the In-Out register (which runs the trigger). Returns (entry, moved tasks)."""
    from apps.comms.models import InboundEmail
    from apps.work import workflow
    from apps.work.models import InOutEntry

    names = ", ".join(a["name"] for a in inbound.attachments)[:120]
    entry = InOutEntry.objects.create(
        at=inbound.received_at, client=client, direction=InOutEntry.Direction.IN, mode=InOutEntry.Mode.EMAIL,
        document_type=document_type, period_key=period_key,
        description=(f"Email: {inbound.subject or '(no subject)'}" + (f" — {names}" if names else ""))[:255],
        recorded_by=user)
    moved = workflow.process_inout(entry, user)
    inbound.status, inbound.inout_entry, inbound.client = InboundEmail.Status.RECORDED, entry, client
    inbound.handled_by, inbound.handled_at = user, timezone.now()
    inbound.save(update_fields=["status", "inout_entry", "client", "handled_by", "handled_at"])
    return entry, moved
