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

from apps.comms.render import queue_message, task_context
from apps.compliance.engine import due_items, find_extension, load_overrides, statutory_due_date
from apps.compliance.models import ClientService
from apps.core.models import OfficeSettings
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


def _client_channels(client):
    out = []
    if client.email:
        out.append((OutgoingMessage.Channel.EMAIL, client.email))
    if client.mobile:
        out.append((OutgoingMessage.Channel.WHATSAPP, client.mobile))
    # no contact on record: still queue one (to blank) so the Outbox shows the office whom to call
    return out or [(OutgoingMessage.Channel.EMAIL, "")]


def queue_reminders(today):
    n = 0
    waiting = Task.objects.filter(stage=Stage.WAITING, reminders_stopped=False, client__reminders_enabled=True,
                                  service__data_needed_from_client=True).select_related("client", "service", "assigned_to")
    for t in waiting:
        days_left = (t.due_date - today).days
        if days_left >= 0:
            # the most recent reminder day reached (catches up once if the server was off, never floods)
            due_days = [d for d in t.service.reminder_day_list if d >= days_left]
            if not due_days:
                continue
            kind, key = OutgoingMessage.Kind.REMINDER, f"rem:{t.pk}:{min(due_days)}"
        else:
            marks = [d for d in OVERDUE_REMINDER_DAYS if d <= -days_left]
            if not marks:
                continue
            kind, key = OutgoingMessage.Kind.OVERDUE, f"ovd:{t.pk}:{max(marks)}"
        ctx = task_context(t, today)
        for channel, to in _client_channels(t.client):
            if queue_message(f"{key}:{channel}", kind, channel, to, ctx, client=t.client, task=t):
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
        if queue_message(f"esc:{t.pk}", OutgoingMessage.Kind.ESCALATION, OutgoingMessage.Channel.EMAIL,
                         partner.email, task_context(t, today), staff=partner, task=t, client=t.client):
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


def run(today=None, force=False, backup=True, now=None):
    """One automation run. Returns a summary dict. `force` runs even when automation is switched off.
    `now` (default: the current time) decides sending hours and the daily-report hour."""
    if not _lock.acquire(blocking=False):
        return {"skipped": "another run is in progress"}
    try:
        cfg = OfficeSettings.get()
        if not cfg.automation_enabled and not force:
            return {"skipped": "automation is switched off"}
        now = now or timezone.now()
        today = today or timezone.localdate(now)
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
        from apps.comms import sender
        from apps.reports.daily import queue_daily_report

        summary["daily_report"] = queue_daily_report(timezone.localtime(now))
        try:
            from apps.comms.alerts import queue_morning_lists

            summary["morning_lists"] = queue_morning_lists(now)  # before sending, so email lists go this run
        except Exception:
            logger.exception("Morning work lists failed")
        try:
            from apps.notices.reminders import queue_notice_alerts

            summary["notice_alerts"] = queue_notice_alerts(now)
        except Exception:
            logger.exception("Notice alerts failed")
        try:
            summary["email"] = sender.send_queued(now)
        except Exception as exc:  # sending must never stop the rest of the automation
            logger.exception("Email sending failed")
            summary["email"] = {"error": str(exc)}
        try:
            from apps.comms import mailreader

            summary["mail_read"] = mailreader.read_mailbox(now)
        except Exception as exc:  # reading must never stop the rest of the automation
            logger.exception("Reading the mailbox failed")
            summary["mail_read"] = {"error": str(exc)}
        try:
            from apps.comms import whatsapp

            summary["whatsapp"] = whatsapp.send_queued(now)
        except Exception as exc:
            logger.exception("WhatsApp sending failed")
            summary["whatsapp"] = {"error": str(exc)}
        try:
            from apps.comms import sms

            summary["sms"] = sms.send_queued(now)
        except Exception as exc:
            logger.exception("Staff alerts failed")
            summary["sms"] = {"error": str(exc)}
        try:
            from apps.vault.keyring import purge_old_previous

            purge_old_previous()  # previous passwords are kept 30 days only
        except Exception:
            logger.exception("Vault clean-up failed")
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
