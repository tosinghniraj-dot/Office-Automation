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
KIND_LABELS = {"REMINDER": "Data reminder", "OVERDUE": "Overdue reminder", "ACK": "Acknowledgement of data received",
               "ESCALATION": "Escalation to Partner (internal)"}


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
    return OutgoingMessage.Status.HELD


def queue_message(dedupe_key, kind, channel, to, ctx, **fields):
    """Create one message unless the same dedupe key exists. Returns True if created."""
    from apps.work.models import OutgoingMessage

    subject, body = render(kind, channel, ctx)
    client = fields.get("client")
    if client is None and fields.get("task") is not None:
        client = fields["task"].client
    # WhatsApp keeps the values, so the approved Meta template can be filled in when it is sent
    params = ({k: str(v) for k, v in ctx.items() if k in PLACEHOLDERS}
              if channel == OutgoingMessage.Channel.WHATSAPP else {})
    _, created = OutgoingMessage.objects.get_or_create(
        dedupe_key=dedupe_key[:120],
        defaults=dict(kind=kind, channel=channel, to=to or "", subject=subject or KIND_LABELS.get(kind, kind),
                      body=body, status=initial_status(channel, to, kind, client), params=params, **fields),
    )
    return created
