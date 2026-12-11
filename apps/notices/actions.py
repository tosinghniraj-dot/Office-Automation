"""
Everything that changes a notice goes through here, so each change writes the notice's history and the audit trail.

Who may do what
  * see a notice: Partner / Manager, the person handling it, its Partner / reviewer, anyone attending a hearing;
  * work on it (status up to "With Partner for review", notes, hearings, documents, time, ask the client): the person
    handling it, or a Partner / Manager;
  * reply filed, order, closing, re-opening: the notice's Partner / reviewer or a Partner / Manager — the reply is
    reviewed before it goes. If no reviewer is set, the person handling it may record the reply.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.audit import log
from apps.core.models import ActivityLog
from apps.notices.models import Hearing, Notice, NoticeEvent


class NoticeError(Exception):
    """A change that is not allowed; the message is shown to the user."""


def can_view(user, n):
    return (user.can_edit_masters or user.pk in (n.assigned_to_id, n.partner_id)
            or n.hearings.filter(attended_by=user).exists())


def can_handle(user, n):
    return user.can_edit_masters or user.pk == n.assigned_to_id


def can_review(user, n):
    return user.can_edit_masters or user.pk == n.partner_id


def visible_to(user, qs=None):
    from django.db.models import Q

    qs = Notice.objects.all() if qs is None else qs
    if user.can_edit_masters:
        return qs
    return qs.filter(Q(assigned_to=user) | Q(partner=user) | Q(hearings__attended_by=user)).distinct()


def event(n, user, text, from_status="", to_status=""):
    NoticeEvent.objects.create(notice=n, user=user, text=text[:255], from_status=from_status, to_status=to_status)


def _move(n, user, to, text, **fields):
    old = n.status
    n.status = to
    for k, v in fields.items():
        setattr(n, k, v)
    n.save()
    label = Notice.Status(to).label
    event(n, user, text or f"{Notice.Status(old).label} → {label}", old, to)
    log(user, ActivityLog.Action.UPDATE, n, {"status": [Notice.Status(old).label, label]}, note=text[:255])


def set_status(n, user, to, note=""):
    if to not in Notice.Status.values or to == n.status:
        raise NoticeError("Choose a different status.")
    if to in Notice.STAFF_STATUSES and n.status in Notice.STAFF_STATUSES:
        if not can_handle(user, n):
            raise NoticeError("Only the person handling this notice or a Partner / Manager can change it.")
    elif to in ("FILED", "ORDER", "CLOSED"):
        raise NoticeError("Use the form for this step (reply filed, order or closing) — it asks for the details.")
    elif not can_review(user, n):
        raise NoticeError("Only the Partner / reviewer of this notice or a Partner / Manager can make this change.")
    _move(n, user, to, f"{Notice.Status(n.status).label} → {Notice.Status(to).label}" + (f": {note}" if note else ""))


def record_reply(n, user, filed_on, ack, note=""):
    if not (can_review(user, n) or (n.partner_id is None and can_handle(user, n))):
        raise NoticeError("The reply is recorded by the Partner / reviewer after review.")
    if not n.is_open:
        raise NoticeError("This notice is closed.")
    if not ack.strip():
        raise NoticeError("Enter the acknowledgement / reference number of the reply.")
    if filed_on > timezone.localdate():
        raise NoticeError("The reply cannot be filed on a future date.")
    late = n.due and filed_on > n.due
    _move(n, user, Notice.Status.FILED,
          f"Reply filed on {filed_on:%d-%m-%Y}, ack. {ack.strip()}" + (" — after the due date" if late else "")
          + (f": {note}" if note else ""), replied_on=filed_on, reply_ack=ack.strip()[:80])


def add_hearing(n, user, on, at_time=None, mode=Hearing.Mode.PERSONAL, venue="", attended_by=None):
    if not can_handle(user, n):
        raise NoticeError("Only the person handling this notice or a Partner / Manager can add a hearing.")
    h = Hearing.objects.create(notice=n, on=on, at_time=at_time, mode=mode, venue=venue[:200],
                               attended_by=attended_by or n.assigned_to)
    text = f"Hearing fixed for {h.when} ({h.get_mode_display()})" + (f" — {h.attended_by} attending" if h.attended_by else "")
    if n.status in ("NEW", "DOCS", "DRAFTING", "REVIEW", "FILED") and on >= timezone.localdate():
        _move(n, user, Notice.Status.HEARING, text)
    else:
        event(n, user, text)
    log(user, ActivityLog.Action.CREATE, h, note=text[:255])
    return h


def hearing_outcome(h, user, outcome):
    if not can_handle(user, h.notice) and user.pk != h.attended_by_id:
        raise NoticeError("Only the person attending, the person handling or a Partner / Manager can record this.")
    if not outcome.strip():
        raise NoticeError("Write what happened at the hearing.")
    h.outcome = outcome.strip()
    h.save(update_fields=["outcome"])
    event(h.notice, user, f"Hearing {h.when}: {outcome.strip()}")


def record_order(n, user, on, ref="", amount=None, outcome="", appeal_due=None):
    if not can_review(user, n):
        raise NoticeError("Only the Partner / reviewer of this notice or a Partner / Manager can record the order.")
    if not outcome.strip():
        raise NoticeError("Write the outcome in brief (e.g. dropped; demand of ₹ 1,20,000 confirmed).")
    n.order_on, n.order_ref, n.order_amount, n.outcome = on, ref.strip()[:80], amount, outcome.strip()
    n.appeal_due = appeal_due or n.default_appeal_due()
    _move(n, user, Notice.Status.ORDER, f"Order dated {on:%d-%m-%Y}" + (f" ({ref.strip()})" if ref.strip() else "")
          + f": {outcome.strip()}" + (f" — appeal by {n.appeal_due:%d-%m-%Y}" if n.appeal_due else ""))


def close(n, user, outcome):
    if not can_review(user, n):
        raise NoticeError("Only the Partner / reviewer of this notice or a Partner / Manager can close it.")
    if not n.is_open:
        raise NoticeError("Already closed.")
    if not outcome.strip():
        raise NoticeError("Write why it is closed (e.g. proceedings dropped, demand paid, appeal filed).")
    n.outcome = (n.outcome + "\n" if n.outcome else "") + outcome.strip()
    _move(n, user, Notice.Status.CLOSED, f"Closed: {outcome.strip()}")


def reopen(n, user, reason):
    if not user.is_partner:
        raise NoticeError("Only a Partner can re-open a closed notice.")
    if n.is_open:
        raise NoticeError("The notice is open.")
    if not reason.strip():
        raise NoticeError("Give the reason for re-opening.")
    _move(n, user, Notice.Status.DRAFTING, f"Re-opened: {reason.strip()}")


def add_note(n, user, text):
    if not can_view(user, n):
        raise NoticeError("You cannot see this notice.")
    if not text.strip():
        raise NoticeError("Write the note.")
    event(n, user, text.strip())


def log_time(n, user, minutes, description=""):
    from apps.work.models import TimeEntry
    from apps.work.timefmt import hm

    if not can_handle(user, n) and user.pk != n.partner_id:
        raise NoticeError("Only those working on this notice can log time on it.")
    if minutes <= 0 or minutes > 16 * 60:
        raise NoticeError("Enter between 1 minute and 16 hours.")
    entry = TimeEntry.objects.create(
        user=user, client=n.client, minutes=minutes, kind=TimeEntry.Kind.MANUAL, billable=True,
        description=(f"Notice: {n.form_no or n.get_category_display()} {n.period} – "
                     f"{description.strip() or n.title}")[:255])
    event(n, user, f"{hm(minutes)} logged" + (f": {description.strip()}" if description.strip() else ""))
    return entry


def notice_context(n, today=None):
    from apps.comms.render import days_left_words, firm_context

    due = n.due
    ref = " ".join(x for x in (n.form_no, n.reference_no) if x) or n.get_category_display()
    return {
        **firm_context(), "client_name": n.client.name, "file_no": n.client.file_no,
        "notice_title": n.title, "notice_ref": f"{ref} dated {n.issued_on:%d-%m-%Y}", "authority": n.authority or "-",
        "period": n.period or "-", "due_date": f"{due:%d-%m-%Y}" if due else "-",
        "days_left": days_left_words(due, today) if due else "-", "staff_name": str(n.assigned_to or "nobody"),
        "stage": n.get_status_display(), "deadline": "Reply",
    }


@transaction.atomic
def ask_documents(n, user, documents):
    """Prepare a request to the client (email / WhatsApp, same rules as other client messages)."""
    from apps.comms.render import queue_message
    from apps.work.models import OutgoingMessage

    if not can_handle(user, n):
        raise NoticeError("Only the person handling this notice or a Partner / Manager can write to the client.")
    lines = [ln.strip().lstrip("•-*").strip() for ln in documents.splitlines() if ln.strip()]
    if not lines:
        raise NoticeError("List the documents needed, one per line.")
    ctx = {**notice_context(n), "documents": "\n".join(f"  • {ln}" for ln in lines)}
    stamp = timezone.now().strftime("%Y%m%d%H%M%S")
    made = 0
    for channel, to in ((OutgoingMessage.Channel.EMAIL, n.client.email),
                        (OutgoingMessage.Channel.WHATSAPP, n.client.mobile)):
        if to and queue_message(f"ntd:{n.pk}:{stamp}:{channel}", OutgoingMessage.Kind.NT_DOCS, channel, to, ctx,
                                client=n.client):
            made += 1
    if not made:
        raise NoticeError("The client has no email or mobile on record.")
    text = f"Documents asked from the client ({made} message(s)): " + "; ".join(lines)
    if n.status in ("NEW", "DRAFTING"):
        _move(n, user, Notice.Status.DOCS, text)
    else:
        event(n, user, text)
    return made


def follow_up(n, user):
    """Start the next proceeding (e.g. appeal against the order), linked to this one."""
    if not can_review(user, n):
        raise NoticeError("Only the Partner / reviewer of this notice or a Partner / Manager can start a follow-up.")
    new = Notice.objects.create(
        client=n.client, gst_registration=n.gst_registration, law=n.law, category=Notice.Category.APPEAL,
        title=f"Appeal against order {n.order_ref or ''} dated {n.order_on:%d-%m-%Y}".replace("  ", " ")
        if n.order_on else f"Follow-up: {n.title}"[:200],
        period=n.period, issued_on=n.order_on or timezone.localdate(), received_on=timezone.localdate(),
        reply_due=n.appeal_due, tax_amount=n.order_amount, risk=n.risk, assigned_to=n.assigned_to,
        partner=n.partner, follows=n, created_by=user, status=Notice.Status.DRAFTING)
    event(new, user, f"Started from notice #{n.pk}")
    event(n, user, f"Follow-up #{new.pk} started")
    log(user, ActivityLog.Action.CREATE, new, note=f"Follow-up of notice #{n.pk}")
    return new


def upcoming(user=None, days=7, today=None):
    """Open notices whose reply is due within `days` (or overdue), for the dashboard and reports."""
    today = today or timezone.localdate()
    qs = Notice.objects.filter(status__in=Notice.REPLY_PENDING).select_related("client", "assigned_to")
    qs = [n for n in qs if n.due and n.due <= today + timedelta(days=days)]
    if user is not None and not user.can_edit_masters:
        qs = [n for n in qs if user.pk in (n.assigned_to_id, n.partner_id)]
    return sorted(qs, key=lambda n: n.due)
