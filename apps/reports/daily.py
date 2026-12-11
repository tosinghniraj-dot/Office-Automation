"""
CEO reports — the numbers a Partner needs each evening and each month.

daily_figures(day)      what was completed, what is overdue, who logged how much time, missing timesheets,
                        messages sent / failed, what falls due in the next 7 days
monthly_figures(y, m)   completed on time / late by area and by staff, hours logged (billable), open overdue work
queue_daily_report(now) emails the daily report to the Partners once a day, at the hour set in Mail settings
"""
from datetime import date, timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.work.models import OPEN_STAGES, OutgoingMessage, Stage, Task, TimeEntry


def previous_working_day(day):
    d = day - timedelta(days=1)
    while d.weekday() == 6:  # Sunday off (Mon–Sat office)
        d -= timedelta(days=1)
    return d


def _staff():
    return User.objects.filter(is_active=True).exclude(role__in=[Role.PARTNER, Role.ADMIN]).exclude(is_superuser=True)


def timesheet_status(day):
    logged = dict(TimeEntry.objects.filter(date=day).values_list("user").annotate(m=Sum("minutes")))
    rows = []
    for u in _staff():
        if u.on_leave(day):
            continue
        m = logged.get(u.pk, 0) or 0
        rows.append({"user": u, "minutes": m, "target": u.capacity_minutes_per_day,
                     "short": m < u.capacity_minutes_per_day})
    return rows


def daily_figures(day=None):
    day = day or timezone.localdate()
    done = Task.objects.filter(stage=Stage.COMPLETED, completed_at__date=day).select_related("client", "service", "assigned_to")
    overdue = (Task.objects.filter(stage__in=OPEN_STAGES, due_date__lt=day)
               .select_related("client", "service", "assigned_to").order_by("due_date"))
    week = (Task.objects.filter(stage__in=OPEN_STAGES, due_date__range=(day, day + timedelta(days=7)))
            .select_related("client", "service", "assigned_to").order_by("due_date"))
    msgs = OutgoingMessage.objects.filter(created_at__date=day)
    prev = previous_working_day(day)
    from apps.notices.actions import upcoming

    notices = upcoming(days=7, today=day)
    return {
        "day": day,
        "notices": notices, "notices_late": sum(1 for n in notices if n.due < day),
        "completed": list(done),
        "completed_late": sum(1 for t in done if t.completed_at and timezone.localtime(t.completed_at).date() > t.due_date),
        "overdue": list(overdue[:50]), "overdue_count": overdue.count(),
        "overdue_waiting": overdue.filter(stage=Stage.WAITING).count(),
        "week": list(week[:50]), "week_count": week.count(),
        "stage_counts": dict(Task.objects.filter(stage__in=OPEN_STAGES).values_list("stage").annotate(n=Count("pk"))),
        "today_time": timesheet_status(day),
        "missing_prev": [r for r in timesheet_status(prev) if r["short"]], "prev_day": prev,
        "emails_sent": OutgoingMessage.objects.filter(status=OutgoingMessage.Status.SENT, sent_at__date=day,
                                                      channel=OutgoingMessage.Channel.EMAIL).count(),
        "emails_failed": OutgoingMessage.objects.filter(status=OutgoingMessage.Status.FAILED).count(),
        "to_send_by_hand": OutgoingMessage.objects.filter(status=OutgoingMessage.Status.HELD).count(),
        "messages_today": msgs.count(),
    }


def monthly_figures(year, month):
    start = date(year, month, 1)
    end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    done = Task.objects.filter(stage=Stage.COMPLETED, completed_at__date__range=(start, end)).select_related("service", "assigned_to")
    by_area, by_staff = {}, {}
    for t in done:
        on_time = timezone.localtime(t.completed_at).date() <= t.due_date
        a = by_area.setdefault(t.service.get_category_display(), {"done": 0, "on_time": 0})
        s = by_staff.setdefault(t.assigned_to, {"done": 0, "on_time": 0, "minutes": 0, "billable": 0})
        for row in (a, s):
            row["done"] += 1
            row["on_time"] += on_time
    time = TimeEntry.objects.filter(date__range=(start, end))
    for r in time.values("user").annotate(m=Sum("minutes"), b=Sum("minutes", filter=Q(billable=True))):
        u = User.objects.filter(pk=r["user"]).first()
        s = by_staff.setdefault(u, {"done": 0, "on_time": 0, "minutes": 0, "billable": 0})
        s["minutes"], s["billable"] = r["m"] or 0, r["b"] or 0
    for row in list(by_area.values()) + list(by_staff.values()):
        row["pct"] = round(row["on_time"] * 100 / row["done"]) if row["done"] else None
    due_in_month = Task.objects.filter(due_date__range=(start, end)).exclude(stage=Stage.NOT_REQUIRED)
    still_open = due_in_month.filter(stage__in=OPEN_STAGES)
    total_done = len(done)
    return {
        "start": start, "end": end, "completed": total_done,
        "on_time": sum(r["on_time"] for r in by_area.values()),
        "on_time_pct": round(sum(r["on_time"] for r in by_area.values()) * 100 / total_done) if total_done else None,
        "by_area": sorted(by_area.items(), key=lambda kv: -kv[1]["done"]),
        "by_staff": sorted(by_staff.items(), key=lambda kv: (-kv[1]["done"], str(kv[0]))),
        "due_in_month": due_in_month.count(), "still_open": still_open.count(),
        "open_list": list(still_open.select_related("client", "service", "assigned_to").order_by("due_date")[:100]),
        "minutes": time.aggregate(m=Sum("minutes"))["m"] or 0,
        "billable_minutes": time.filter(billable=True).aggregate(m=Sum("minutes"))["m"] or 0,
        "unapproved": time.filter(approved=False).count(),
    }


def report_text(f, base_url=""):
    from apps.work.timefmt import hm

    lines = [
        f"Office report for {f['day']:%A, %d %B %Y}",
        "",
        f"Completed today: {len(f['completed'])}" + (f" ({f['completed_late']} after the due date)" if f["completed_late"] else ""),
        f"Overdue and still open: {f['overdue_count']} (of which waiting for client data: {f['overdue_waiting']})",
        f"Due in the next 7 days: {f['week_count']}",
        f"Notice replies due in 7 days: {len(f['notices'])}" + (f" ({f['notices_late']} overdue)" if f["notices_late"] else ""),
        f"Emails sent today: {f['emails_sent']} · failed (need attention): {f['emails_failed']} · "
        f"WhatsApp / other messages to send by hand: {f['to_send_by_hand']}",
        "",
    ]
    if f["overdue"]:
        lines.append("OVERDUE")
        for t in f["overdue"][:15]:
            lines.append(f"  {t.due_date:%d-%m} {t.client.name} – {t.service.name} {t.period_label} "
                         f"[{t.get_stage_display()}, {t.assigned_to or 'not allocated'}]")
        if f["overdue_count"] > 15:
            lines.append(f"  … and {f['overdue_count'] - 15} more")
        lines.append("")
    if f["notices"]:
        lines.append("NOTICES – REPLY DUE")
        for n in f["notices"][:15]:
            lines.append(f"  {n.due:%d-%m} {n.client.name} – {n.get_law_display()} {n.form_no or n.get_category_display()} "
                         f"{n.period} [{n.get_status_display()}, {n.assigned_to or 'not assigned'}]")
        lines.append("")
    lines.append("TIME LOGGED TODAY")
    for r in f["today_time"]:
        lines.append(f"  {r['user']}: {hm(r['minutes'])} of {hm(r['target'])}")
    if f["missing_prev"]:
        lines.append("")
        lines.append(f"Timesheet short on {f['prev_day']:%d-%m-%Y}: " +
                     ", ".join(f"{r['user']} ({hm(r['minutes'])})" for r in f["missing_prev"]))
    if base_url:
        lines += ["", f"Full report: {base_url}reports/daily/"]
    return "\n".join(lines)


def queue_daily_report(now=None):
    """Once a day, after the set hour, queue the report email to the Partners. Returns the number queued."""
    from apps.comms.models import MailSettings
    from apps.comms.render import initial_status

    now = now or timezone.localtime()
    cfg = MailSettings.get()
    if not (cfg.enabled and cfg.daily_report_enabled) or now.hour < cfg.daily_report_hour:
        return 0
    if cfg.daily_report_to.strip():
        recipients = [(None, a.strip()) for a in cfg.daily_report_to.split(",") if a.strip()]
    else:
        partners = User.objects.filter(is_active=True).filter(Q(role=Role.PARTNER) | Q(is_superuser=True)).exclude(email="")
        recipients = [(p, p.email) for p in partners]
    text = None
    n = 0
    for staff, addr in recipients:
        key = f"report:{now.date().isoformat()}:{addr}"
        if OutgoingMessage.objects.filter(dedupe_key=key).exists():
            continue
        text = text or report_text(daily_figures(now.date()))
        OutgoingMessage.objects.create(
            dedupe_key=key, kind=OutgoingMessage.Kind.REPORT, channel=OutgoingMessage.Channel.EMAIL, to=addr, staff=staff,
            subject=f"Office report {now:%d-%m-%Y}", body=text,
            status=initial_status(OutgoingMessage.Channel.EMAIL, addr))
        n += 1
    return n
