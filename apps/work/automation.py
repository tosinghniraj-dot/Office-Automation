"""
The automation run — every minute on the office server (serve.py) or by `python manage.py run_automation`.

1. Create tasks for every active client service whose due date falls between the task start date and
   today + horizon (Office Settings). New tasks start "Waiting for client data", or "Data received" when
   the service needs nothing from the client, and are allocated at once.
2. Keep due dates of open tasks in step with the catalogue and with Due Date Extensions.
3. Queue client reminders on the service's reminder days, overdue reminders, and a Partner escalation.
   Nothing goes to a client while the sending engine is not set up: messages are HELD in the Outbox.
   Client reminders go by email and WhatsApp only (no SMS to clients, by office policy).
4. Once a day: back up the SQLite database to backups/ (last 30 kept).
Each step is idempotent: running it twice does nothing new.
"""
import logging
import shutil
import sqlite3
import threading
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.compliance.engine import due_items, find_extension, load_overrides, statutory_due_date
from apps.compliance.models import ClientService
from apps.core.models import FirmProfile, OfficeSettings
from apps.work.allocation import allocate
from apps.work.models import OPEN_STAGES, OutgoingMessage, Stage, Task, TaskEvent

logger = logging.getLogger(__name__)
_lock = threading.Lock()
OVERDUE_REMINDER_DAYS = (1, 4, 8)  # days after the due date
ESCALATE_AFTER_DAYS = 3


def _client_services():
    return (ClientService.objects.filter(client__status="ACTIVE", service__is_active=True)
            .select_related("client", "service", "gst_registration", "assigned_to", "reviewer"))


def generate_tasks(today, cfg):
    start = cfg.task_start_date or today
    end = today + timedelta(days=cfg.task_horizon_days)
    existing = set(Task.objects.values_list("client_service_id", "period_key"))
    created = []
    for item in due_items(_client_services(), start, end):
        cs = item.client_service
        if (cs.pk, item.period.key) in existing:
            continue
        svc = cs.service
        stage = Stage.WAITING if svc.data_needed_from_client else Stage.RECEIVED
        try:
            with transaction.atomic():
                task = Task.objects.create(
                    client_service=cs, client=cs.client, service=svc, period_key=item.period.key,
                    period_label=item.period.label, period_start=item.period.start, period_end=item.period.end,
                    statutory_date=item.statutory_date, due_date=item.due_date, stage=stage,
                    reviewer=cs.reviewer or cs.client.manager,
                    reminders_stopped=not svc.data_needed_from_client,
                )
        except IntegrityError:  # created by a parallel run
            continue
        TaskEvent.objects.create(task=task, to_stage=stage, text=(
            f"Created automatically; due {item.due_date:%d-%m-%Y}"
            + (f" (extended: {item.extension.reference})" if item.extension else "")))
        allocate(task)
        created.append(task)
    return created


def sync_due_dates(today):
    overrides = load_overrides()
    changed = 0
    tasks = Task.objects.filter(stage__in=OPEN_STAGES).exclude(service__frequency="EVENT").select_related(
        "service", "client", "client_service__gst_registration")
    from apps.compliance.engine import Period

    for t in tasks:
        reg = t.client_service.gst_registration
        state = reg.state_code if reg else (t.client.state or "")
        period = Period(t.period_start, t.period_end, t.period_key, t.period_label)
        stat = statutory_due_date(t.service, period, state)
        ext = find_extension(t.service, period, state, overrides)
        due = ext.due_date if ext else stat
        if due != t.due_date or stat != t.statutory_date:
            old = t.due_date
            t.statutory_date, t.due_date = stat, due
            t.save(update_fields=["statutory_date", "due_date"])
            TaskEvent.objects.create(task=t, text=(
                f"Due date changed {old:%d-%m-%Y} → {due:%d-%m-%Y}" + (f" ({ext.reference})" if ext else "")))
            changed += 1
    return changed


def _queue(dedupe_key, **fields):
    _, created = OutgoingMessage.objects.get_or_create(dedupe_key=dedupe_key[:120], defaults=fields)
    return created


def _client_channels(client):
    out = []
    if client.email:
        out.append((OutgoingMessage.Channel.EMAIL, client.email))
    if client.mobile:
        out.append((OutgoingMessage.Channel.WHATSAPP, client.mobile))
    # no contact on record: still queue one (to blank) so the Outbox shows the office whom to call
    return out or [(OutgoingMessage.Channel.EMAIL, "")]


def queue_reminders(today):
    firm = FirmProfile.get()
    n = 0
    waiting = Task.objects.filter(stage=Stage.WAITING, reminders_stopped=False, client__reminders_enabled=True,
                                  service__data_needed_from_client=True).select_related("client", "service")
    for t in waiting:
        days_left = (t.due_date - today).days
        docs = t.service.document_list
        doc_text = "\n".join(f"  • {d}" for d in docs) or "  • the data for this work"
        sign = f"\n\nRegards,\n{firm.name}\n{firm.description}"
        if days_left >= 0:
            # the most recent reminder day reached (catches up once if the server was off, never floods)
            due_days = [d for d in t.service.reminder_day_list if d >= days_left]
            if not due_days:
                continue
            d = min(due_days)
            kind, key = OutgoingMessage.Kind.REMINDER, f"rem:{t.pk}:{d}"
            when = "today" if days_left == 0 else f"on {t.due_date:%d-%m-%Y} ({days_left} day{'s' if days_left != 1 else ''} left)"
            subject = f"Reminder: data for {t.service.name} – {t.period_label}"
            body = (f"Dear {t.client.name},\n\n{t.service.name} for {t.period_label} is due {when}. "
                    f"Kindly share:\n{doc_text}\n\nIf already sent, please ignore this message.{sign}")
        else:
            late = -days_left
            marks = [d for d in OVERDUE_REMINDER_DAYS if d <= late]
            if not marks:
                continue
            d = max(marks)
            kind, key = OutgoingMessage.Kind.OVERDUE, f"ovd:{t.pk}:{d}"
            subject = f"Overdue: {t.service.name} – {t.period_label}"
            body = (f"Dear {t.client.name},\n\n{t.service.name} for {t.period_label} was due on "
                    f"{t.due_date:%d-%m-%Y}. We have not yet received:\n{doc_text}\n\n"
                    f"Late filing may attract late fee and interest. Kindly share the data at the earliest.{sign}")
        for channel, to in _client_channels(t.client):
            if _queue(f"{key}:{channel}", channel=channel, kind=kind, client=t.client, task=t, to=to,
                      subject=subject, body=body):
                n += 1
    return n


def queue_escalations(today):
    n = 0
    late = Task.objects.filter(stage__in=OPEN_STAGES, due_date__lt=today - timedelta(days=ESCALATE_AFTER_DAYS - 1)
                               ).select_related("client", "service", "assigned_to", "client__partner_in_charge")
    for t in late:
        partner = t.client.partner_in_charge
        if not partner:
            continue
        body = (f"{t.service.name} – {t.period_label} of {t.client.name} was due on {t.due_date:%d-%m-%Y} and is "
                f"still '{t.get_stage_display()}'. Assigned to: {t.assigned_to or 'nobody'}.")
        if _queue(f"esc:{t.pk}", channel=OutgoingMessage.Channel.EMAIL, kind=OutgoingMessage.Kind.ESCALATION,
                  staff=partner, task=t, client=t.client, to=partner.email,
                  subject=f"Overdue {(today - t.due_date).days} days: {t.client.name} – {t.service.name}", body=body):
            n += 1
    return n


def backup_database(today, cfg, keep=30):
    db = settings.DATABASES["default"]
    if "sqlite3" not in db["ENGINE"] or cfg.last_backup_on == today:
        return None
    folder = Path(settings.BASE_DIR) / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"office-{today:%Y-%m-%d}.sqlite3"
    src = sqlite3.connect(str(db["NAME"]))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)  # consistent copy even while the app is in use
    finally:
        dst.close()
        src.close()
    for old in sorted(folder.glob("office-*.sqlite3"))[:-keep]:
        old.unlink(missing_ok=True)
    cfg.last_backup_on = today
    cfg.save(update_fields=["last_backup_on"])
    return target


def run(today=None, force=False, backup=True):
    """One automation run. Returns a summary dict. `force` runs even when automation is switched off."""
    if not _lock.acquire(blocking=False):
        return {"skipped": "another run is in progress"}
    try:
        cfg = OfficeSettings.get()
        if not cfg.automation_enabled and not force:
            return {"skipped": "automation is switched off"}
        today = today or timezone.localdate()
        if cfg.task_start_date is None:
            # first run: start from the beginning of this month, so years of old history are not created
            cfg.task_start_date = today.replace(day=1)
            cfg.save(update_fields=["task_start_date"])
        summary = {
            "tasks_created": len(generate_tasks(today, cfg)),
            "due_dates_changed": sync_due_dates(today),
            "reminders_queued": queue_reminders(today),
            "escalations_queued": queue_escalations(today),
        }
        if backup:
            try:
                summary["backup"] = str(backup_database(today, cfg) or "")
            except Exception as exc:  # a failed backup must not stop the office work
                logger.exception("Backup failed")
                summary["backup"] = f"FAILED: {exc}"
        cfg.last_automation_run = timezone.now()
        cfg.last_automation_summary = (
            f"{summary['tasks_created']} tasks created, {summary['due_dates_changed']} due dates changed, "
            f"{summary['reminders_queued']} reminders and {summary['escalations_queued']} escalations queued"
            + (" — BACKUP FAILED" if str(summary.get("backup", "")).startswith("FAILED") else ""))[:255]
        cfg.save(update_fields=["last_automation_run", "last_automation_summary"])
        return summary
    finally:
        _lock.release()
