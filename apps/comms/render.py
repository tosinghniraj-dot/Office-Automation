"""
Message wording: templates with {placeholders}, the default texts, and the one function that queues a message.

Placeholders are replaced by plain text only — no code runs inside a template, so an office user editing a
template cannot break anything (an unknown placeholder is refused when the template is saved).
"""
import re

from django.utils import timezone

PLACEHOLDERS = {
    "client_name": "Client's legal name",
    "file_no": "Client file number",
    "service": "Work, e.g. GSTR-3B (monthly)",
    "period": "Period, e.g. Nov 2026",
    "due_date": "Due date, dd-mm-yyyy",
    "days_left": "e.g. '3 days left', 'today', '5 days overdue'",
    "documents": "Documents needed, one per line",
    "document": "Document received (acknowledgement)",
    "received_on": "Date and time received (acknowledgement)",
    "work_list": "Work the received document is for (acknowledgement)",
    "staff_name": "Staff member allocated",
    "stage": "Present stage of the task",
    "recipient": "Staff alerts: the staff member receiving it",
    "note": "Staff alerts: the reviewer's note (returned work)",
    "due_today": "Morning list: number due today",
    "overdue_count": "Morning list: number overdue",
    "review_count": "Morning list: number waiting for your review",
    "open_count": "Morning list: all your open work",
    "day_list": "Morning list: the work, one per line (email)",
    "notice_title": "Notice: subject in brief",
    "notice_ref": "Notice: form / reference no. and date",
    "authority": "Notice: issued by",
    "deadline": "Notice: what is due (Reply / Appeal)",
    "hearing_on": "Notice: hearing date, time and place",
    "firm_name": "Firm name",
    "firm_signature": "Regards + firm name + description",
}
_PH = re.compile(r"\{([a-zA-Z_]+)\}")

_SIGN = "{firm_signature}"
DEFAULTS = {
    ("REMINDER", "EMAIL"): (
        "Reminder: data for {service} – {period}",
        "Dear {client_name},\n\n{service} for {period} is due on {due_date} ({days_left}). Kindly share:\n"
        "{documents}\n\nIf you have already sent it, please ignore this message.\n\n" + _SIGN),
    ("REMINDER", "WHATSAPP"): (
        "",
        "Dear {client_name}, {service} for {period} is due on {due_date} ({days_left}). Kindly share:\n"
        "{documents}\nIf already sent, please ignore. – {firm_name}"),
    ("OVERDUE", "EMAIL"): (
        "Overdue: {service} – {period}",
        "Dear {client_name},\n\n{service} for {period} was due on {due_date}. We have not yet received:\n"
        "{documents}\n\nLate filing may attract late fee and interest. Kindly share the data at the earliest.\n\n" + _SIGN),
    ("OVERDUE", "WHATSAPP"): (
        "",
        "Dear {client_name}, {service} for {period} was due on {due_date} and we have not received the data:\n"
        "{documents}\nLate fee and interest may apply. Kindly share at the earliest. – {firm_name}"),
    ("ACK", "EMAIL"): (
        "Received: {document} – {client_name}",
        "Dear {client_name},\n\nWe acknowledge receipt of {document} on {received_on}.\n\nThis will be used for:\n"
        "{work_list}\n\nThank you.\n\n" + _SIGN),
    ("ACK", "WHATSAPP"): (
        "",
        "Dear {client_name}, we have received {document} on {received_on}, for:\n{work_list}\nThank you. – {firm_name}"),
    ("ESCALATION", "EMAIL"): (
        "Overdue {days_left}: {client_name} – {service}",
        "{service} – {period} of {client_name} ({file_no}) was due on {due_date} and is still '{stage}'.\n"
        "Allocated to: {staff_name}."),
}
DEFAULTS.update({
    ("ST_WORK", "EMAIL"): (
        "Work ready: {client_name} – {service} {period}",
        "Dear {recipient},\n\n{service} – {period} of {client_name} ({file_no}) is ready for you to start.\n"
        "Due date: {due_date} ({days_left}).\n\nOpen My work in the office app.\n\n– {firm_name}"),
    ("ST_WORK", "SMS"): (
        "", "Dear {recipient}, work ready: {client_name} {service} {period}, due {due_date}. Please start. "
            "- {firm_name}"),
    ("ST_REVIEW", "EMAIL"): (
        "Review requested: {client_name} – {service} {period}",
        "Dear {recipient},\n\n{staff_name} has sent {service} – {period} of {client_name} ({file_no}) for "
        "your review.\nDue date: {due_date} ({days_left}).\n\n– {firm_name}"),
    ("ST_REVIEW", "SMS"): (
        "", "Dear {recipient}, review requested: {client_name} {service} {period}, due {due_date}. "
            "- {firm_name}"),
    ("ST_RETURN", "EMAIL"): (
        "Returned for correction: {client_name} – {service} {period}",
        "Dear {recipient},\n\n{service} – {period} of {client_name} ({file_no}) has been returned for "
        "correction:\n{note}\n\nDue date: {due_date} ({days_left}).\n\n– {firm_name}"),
    ("ST_RETURN", "SMS"): (
        "", "Dear {recipient}, returned for correction: {client_name} {service} {period}. See the note in the "
            "app. - {firm_name}"),
    ("ST_DAY", "EMAIL"): (
        "Your work today: {due_today} due, {overdue_count} overdue",
        "Dear {recipient},\n\nDue today: {due_today}   Overdue: {overdue_count}   For your review: "
        "{review_count}   All open: {open_count}\n\n{day_list}\n\n– {firm_name}"),
    ("ST_DAY", "SMS"): (
        "", "Dear {recipient}, today: {due_today} due, {overdue_count} overdue, {review_count} for review, "
            "{open_count} open. - {firm_name}"),
})
DEFAULTS.update({
    ("ST_NOTICE", "EMAIL"): (
        "{deadline} due {days_left}: {client_name} – {notice_title}",
        "Dear {recipient},\n\n{deadline} in the notice below is due on {due_date} ({days_left}).\n\n"
        "Client: {client_name} ({file_no})\nNotice: {notice_ref}\nIssue: {notice_title}\nIssued by: {authority}\n"
        "Period: {period}\nStatus: {stage}\n\n– {firm_name}"),
    ("ST_NOTICE", "SMS"): (
        "", "Dear {recipient}, notice {deadline} due {due_date} ({days_left}): {client_name} {notice_ref}. "
            "- {firm_name}"),
    ("ST_HEARING", "EMAIL"): (
        "Hearing {hearing_on}: {client_name}",
        "Dear {recipient},\n\nHearing: {hearing_on}\n\nClient: {client_name} ({file_no})\nNotice: {notice_ref}\n"
        "Issue: {notice_title}\nBefore: {authority}\n\nPlease carry the reply, acknowledgement and authorisation."
        "\n\n– {firm_name}"),
    ("ST_HEARING", "SMS"): (
        "", "Dear {recipient}, hearing {hearing_on}: {client_name} {notice_ref}. - {firm_name}"),
    ("NT_DOCS", "EMAIL"): (
        "Notice {notice_ref} – documents needed",
        "Dear {client_name},\n\nWith reference to the notice {notice_ref} issued by {authority} for {period} "
        "regarding \"{notice_title}\", kindly share the following to enable us to prepare the reply:\n{documents}\n\n"
        "The reply is due on {due_date}. Kindly send the documents at the earliest.\n\n" + _SIGN),
    ("NT_DOCS", "WHATSAPP"): (
        "",
        "Dear {client_name}, for the notice {notice_ref} ({notice_title}), kindly share:\n{documents}\n"
        "Reply due on {due_date}. – {firm_name}"),
})
STAFF_KINDS = ("ST_WORK", "ST_REVIEW", "ST_RETURN", "ST_DAY", "ST_NOTICE", "ST_HEARING")

KIND_LABELS = {"REMINDER": "Data reminder", "OVERDUE": "Overdue reminder", "ACK": "Acknowledgement of data received",
               "ESCALATION": "Escalation to Partner (internal)", "ST_WORK": "Staff alert: work ready",
               "ST_REVIEW": "Staff alert: review requested", "ST_RETURN": "Staff alert: returned for correction",
               "ST_DAY": "Staff alert: morning work list", "ST_NOTICE": "Staff alert: notice deadline",
               "ST_HEARING": "Staff alert: notice hearing", "NT_DOCS": "Notice: documents asked from the client"}


def unknown_placeholders(text):
    return sorted({m for m in _PH.findall(text or "") if m not in PLACEHOLDERS})


def fill(text, ctx):
    return _PH.sub(lambda m: str(ctx.get(m.group(1), m.group(0))), text or "")


def render(kind, channel, ctx):
    """(subject, body) from the office's template, or the default text if the office has none."""
    from apps.comms.models import MessageTemplate

    tpl = MessageTemplate.objects.filter(kind=kind, channel=channel).first()
    if tpl:
        subject, body = tpl.subject, tpl.body
    else:
        subject, body = DEFAULTS.get((kind, channel)) or DEFAULTS.get((kind, "EMAIL"), ("", ""))
    return fill(subject, ctx)[:200], fill(body, ctx)


def firm_context():
    from apps.core.models import FirmProfile

    firm = FirmProfile.get()
    return {"firm_name": firm.name, "firm_signature": f"Regards,\n{firm.name}\n{firm.description}"}


def days_left_words(due, today=None):
    d = (due - (today or timezone.localdate())).days
    if d == 0:
        return "today"
    if d > 0:
        return f"{d} day{'s' if d != 1 else ''} left"
    return f"{-d} day{'s' if d != -1 else ''} overdue"


def task_context(task, today=None):
    docs = task.service.document_list
    return {
        **firm_context(),
        "client_name": task.client.name, "file_no": task.client.file_no, "service": task.service.name,
        "period": task.period_label, "due_date": f"{task.due_date:%d-%m-%Y}",
        "days_left": days_left_words(task.due_date, today),
        "documents": "\n".join(f"  • {d}" for d in docs) or "  • the data for this work",
        "staff_name": str(task.assigned_to or "nobody"), "stage": task.get_stage_display(),
    }


def initial_status(channel, to, kind=None, client=None):
    """Email goes out automatically once sending is set up. WhatsApp goes automatically only to a client who has
    agreed to WhatsApp, for a message type whose template Meta has approved — otherwise it is click-to-send."""
    from apps.comms.models import MailSettings
    from apps.comms.whatsapp import can_go_automatically
    from apps.work.models import OutgoingMessage

    if channel == OutgoingMessage.Channel.EMAIL and to and MailSettings.get().enabled:
        return OutgoingMessage.Status.QUEUED
    if channel == OutgoingMessage.Channel.WHATSAPP and can_go_automatically(kind, to, client):
        return OutgoingMessage.Status.QUEUED
    if channel == OutgoingMessage.Channel.SMS and to:
        from apps.comms.models import StaffAlertSettings

        if StaffAlertSettings.get().sms_ready[0]:
            return OutgoingMessage.Status.QUEUED
    return OutgoingMessage.Status.HELD


def queue_message(dedupe_key, kind, channel, to, ctx, **fields):
    """Create one message unless the same dedupe key exists. Returns True if created."""
    from apps.work.models import OutgoingMessage

    subject, body = render(kind, channel, ctx)
    client = fields.get("client")
    if client is None and fields.get("task") is not None:
        client = fields["task"].client
    # WhatsApp keeps the values, so the approved Meta template can be filled in when it is sent
    params = fields.pop("params", None) or (
        {k: str(v) for k, v in ctx.items() if k in PLACEHOLDERS} if channel == OutgoingMessage.Channel.WHATSAPP else {})
    _, created = OutgoingMessage.objects.get_or_create(
        dedupe_key=dedupe_key[:120],
        defaults=dict(kind=kind, channel=channel, to=to or "", subject=subject or KIND_LABELS.get(kind, kind),
                      body=body, status=initial_status(channel, to, kind, client), params=params, **fields),
    )
    return created
