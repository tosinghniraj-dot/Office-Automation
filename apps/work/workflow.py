"""
Stage changes, the In-Out register trigger and time logging — the only places that move a task.

    WAITING ──(data received in the In-Out register)──▶ RECEIVED ──(start)──▶ IN_PROGRESS
        ──(send for review)──▶ REVIEW ──(complete, with ARN)──▶ COMPLETED
    REVIEW ──(return with a note)──▶ IN_PROGRESS          any open stage ──▶ NOT_REQUIRED (Partner / Manager)
    COMPLETED ──(re-open, Partner only)──▶ IN_PROGRESS

Every change writes a TaskEvent (the task's own history) and the audit trail.
"""
from django.db import transaction
from django.utils import timezone

from apps.core.audit import log
from apps.core.models import ActivityLog
from apps.work.allocation import allocate
from apps.work.models import InOutEntry, OutgoingMessage, Stage, Task, TaskEvent, TimeEntry
from apps.work.timefmt import hm


def _alerts():
    from apps.comms import alerts

    return alerts


class WorkflowError(Exception):
    """A stage change that is not allowed; the message is shown to the user."""


def can_work_on(user, task):
    return user.can_edit_masters or user.pk in (task.assigned_to_id, task.reviewer_id)


def can_review(user, task):
    return user.can_edit_masters or user.pk == task.reviewer_id


def set_stage(task, to_stage, user, text="", **fields):
    old = task.stage
    task.stage = to_stage
    for k, v in fields.items():
        setattr(task, k, v)
    task.save()
    TaskEvent.objects.create(task=task, user=user, from_stage=old, to_stage=to_stage,
                             text=(text or f"{Stage(old).label} → {Stage(to_stage).label}")[:255])
    log(user, ActivityLog.Action.UPDATE, task, {"stage": [Stage(old).label, Stage(to_stage).label]}, note=text)


def _cancel_reminders(task, reason):
    return OutgoingMessage.objects.filter(
        task=task, kind__in=[OutgoingMessage.Kind.REMINDER, OutgoingMessage.Kind.OVERDUE],
        status__in=[OutgoingMessage.Status.HELD, OutgoingMessage.Status.QUEUED],
    ).update(status=OutgoingMessage.Status.CANCELLED, cancel_reason=reason[:120])


def mark_received(task, user, note="Data received"):
    if task.stage != Stage.WAITING:
        raise WorkflowError("Only a task waiting for client data can be marked as received.")
    set_stage(task, Stage.RECEIVED, user, note, data_received_at=timezone.now(), reminders_stopped=True)
    _cancel_reminders(task, "Data received")
    if not task.assigned_to_id:
        allocate(task, user)
    _alerts().work_ready(task, user)


def start(task, user):
    if task.stage not in (Stage.RECEIVED, Stage.WAITING):
        raise WorkflowError("This task has already been started.")
    if not can_work_on(user, task):
        raise WorkflowError("Only the assigned staff member, the reviewer or a Partner / Manager can start this task.")
    extra = {"started_at": timezone.now()}
    if task.stage == Stage.WAITING:
        # started without logging data in the In-Out register (e.g. the office already has it)
        extra.update(reminders_stopped=True, data_received_at=task.data_received_at or timezone.now())
        _cancel_reminders(task, "Work started")
    if not task.assigned_to_id:
        extra["assigned_to"] = user
    set_stage(task, Stage.IN_PROGRESS, user, "Work started", **extra)


def send_for_review(task, user, note=""):
    if task.stage != Stage.IN_PROGRESS:
        raise WorkflowError("Only work in progress can be sent for review.")
    if not can_work_on(user, task):
        raise WorkflowError("You are not working on this task.")
    set_stage(task, Stage.REVIEW, user, f"Sent for review{': ' + note if note else ''}", sent_for_review_at=timezone.now())
    _alerts().review_requested(task, user)


def return_for_rework(task, user, note):
    if task.stage != Stage.REVIEW:
        raise WorkflowError("Only a task under review can be returned.")
    if not can_review(user, task):
        raise WorkflowError("Only the reviewer or a Partner / Manager can return this task.")
    if not note.strip():
        raise WorkflowError("Write what needs to be corrected.")
    set_stage(task, Stage.IN_PROGRESS, user, f"Returned for correction: {note}")
    _alerts().returned(task, user, note)


@transaction.atomic
def complete(task, user, filing_reference="", filed_on=None):
    """Complete the task and log its standard time for the person who did it.
    A task with a reviewer must be completed by the reviewer (or a Partner / Manager) after review."""
    if task.stage not in (Stage.IN_PROGRESS, Stage.REVIEW, Stage.RECEIVED):
        raise WorkflowError("This task cannot be completed from its present stage.")
    needs_review = task.reviewer_id and task.reviewer_id != task.assigned_to_id
    if needs_review and not can_review(user, task):
        raise WorkflowError("Send this task for review; the reviewer completes it.")
    if not can_work_on(user, task):
        raise WorkflowError("You are not working on this task.")
    if task.service.is_statutory and task.service.frequency != "EVENT" and not filing_reference.strip():
        raise WorkflowError("Enter the ARN / acknowledgement number of the filing.")
    doer = task.assigned_to or user
    set_stage(task, Stage.COMPLETED, user, f"Completed{' — ARN ' + filing_reference if filing_reference else ''}",
              completed_at=timezone.now(), completed_by=user, filing_reference=filing_reference.strip(),
              filed_on=filed_on or timezone.localdate(), reminders_stopped=True)
    _cancel_reminders(task, "Task completed")
    if not task.time_entries.filter(kind=TimeEntry.Kind.STANDARD).exists() and task.service.standard_minutes:
        TimeEntry.objects.create(
            user=doer, task=task, client=task.client, minutes=task.service.standard_minutes,
            kind=TimeEntry.Kind.STANDARD, billable=task.service.is_billable,
            description=f"{task.service.name} – {task.period_label} (standard time)",
        )


def mark_not_required(task, user, reason):
    if not user.can_edit_masters:
        raise WorkflowError("Only a Partner or Manager can mark a task as not required.")
    if not task.is_open:
        raise WorkflowError("The task is already closed.")
    if not reason.strip():
        raise WorkflowError("Give the reason (e.g. nil return filed by client, registration cancelled).")
    set_stage(task, Stage.NOT_REQUIRED, user, f"Not required: {reason}", reminders_stopped=True)
    _cancel_reminders(task, "Not required")


def reopen(task, user, reason):
    if not user.is_partner:
        raise WorkflowError("Only a Partner can re-open a closed task.")
    if task.is_open:
        raise WorkflowError("The task is already open.")
    if not reason.strip():
        raise WorkflowError("Give the reason for re-opening.")
    set_stage(task, Stage.IN_PROGRESS, user, f"Re-opened: {reason}", completed_at=None)


def add_time(task, user, minutes, description="", kind=TimeEntry.Kind.EXTRA):
    if minutes <= 0 or minutes > 16 * 60:
        raise WorkflowError("Enter between 1 minute and 16 hours.")
    entry = TimeEntry.objects.create(
        user=user, task=task, client=task.client, minutes=minutes, kind=kind,
        billable=task.service.is_billable, description=description or f"{task.service.name} – extra time",
    )
    TaskEvent.objects.create(task=task, user=user, text=f"{hm(minutes)} extra time logged")
    return entry


# ── In-Out register: the trigger ─────────────────────────────────────────────

def _ack_message(entry, tasks):
    from apps.comms.render import firm_context, queue_message

    client = entry.client
    ctx = {
        **firm_context(), "client_name": client.name, "file_no": client.file_no,
        "document": f"{entry.document_type}{' – ' + entry.description if entry.description else ''}",
        "received_on": f"{timezone.localtime(entry.at):%d-%m-%Y %H:%M} ({entry.get_mode_display()})",
        "work_list": "\n".join(f"  • {t.service.name} – {t.period_label}" for t in tasks) or "  • our records",
    }
    for channel, to in ((OutgoingMessage.Channel.EMAIL, client.email), (OutgoingMessage.Channel.WHATSAPP, client.mobile)):
        if to:
            queue_message(f"ack:{entry.pk}:{channel}", OutgoingMessage.Kind.ACK, channel, to, ctx, client=client)


@transaction.atomic
def process_inout(entry: InOutEntry, user):
    """Run the trigger for a saved In-Out entry. Returns the list of tasks moved forward."""
    moved = []
    if entry.direction == InOutEntry.Direction.IN:
        services = list(entry.document_type.services.values_list("pk", flat=True))
        waiting = Task.objects.filter(client=entry.client, stage=Stage.WAITING, service_id__in=services)
        if entry.period_key:
            waiting = waiting.filter(period_key=entry.period_key.strip().upper())
            chosen = list(waiting)
        else:  # oldest waiting period of each of the client's services
            chosen, seen = [], set()
            for t in waiting.order_by("period_end"):
                if t.client_service_id not in seen:
                    seen.add(t.client_service_id)
                    chosen.append(t)
        for t in chosen:
            mark_received(t, user, f"Data received: {entry.document_type} ({entry.get_mode_display()})")
            moved.append(t)
        entry.tasks.set(moved)
        if moved:
            lines = [f"{t.service.name} – {t.period_label} → Data received, allocated to {t.assigned_to or 'nobody'}"
                     for t in moved]
            entry.result = "Moved forward:\n" + "\n".join(lines) + "\nReminders stopped; acknowledgement queued."
        else:
            entry.result = "Recorded. No task was waiting for this document" + (
                f" for period {entry.period_key}." if entry.period_key else ".")
        _ack_message(entry, moved)
    else:
        entry.result = "Recorded as sent to the client."
    entry.save(update_fields=["result"])
    log(user, ActivityLog.Action.CREATE, entry, note=entry.result.splitlines()[0][:255])
    return moved


def remind_now(task, user):
    """A reminder asked for by a person (task page). Uses the same templates; not limited to reminder days."""
    from apps.comms.render import queue_message, task_context

    if task.stage != Stage.WAITING:
        raise WorkflowError("Reminders are only for work waiting for client data.")
    kind = OutgoingMessage.Kind.OVERDUE if task.due_date < timezone.localdate() else OutgoingMessage.Kind.REMINDER
    stamp = timezone.now().strftime("%Y%m%d%H%M%S")
    n = 0
    for channel, to in ((OutgoingMessage.Channel.EMAIL, task.client.email), (OutgoingMessage.Channel.WHATSAPP, task.client.mobile)):
        if to and queue_message(f"man:{task.pk}:{stamp}:{channel}", kind, channel, to, task_context(task),
                                client=task.client, task=task):
            n += 1
    TaskEvent.objects.create(task=task, user=user, text=f"Reminder to client prepared by hand ({n} message(s))")
    return n
