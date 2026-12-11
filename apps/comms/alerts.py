"""
Alerts to staff about their own work (Phase 3.7).

    work ready          a person moved work to "Data received" (In-Out register, client mail) or allocated it by
                        hand / for leave → the person allocated
    review requested    → the reviewer
    returned            the reviewer returned it with a note → the person allocated
    morning work list   each working morning (not Sunday, not on leave): due today, overdue, for review, open

Each staff member chooses (Staff master → "Work alerts by"): Email, SMS or none. SMS goes only when Staff alerts has
SMS set up and the alert's SMS wording has its DLT template ID; otherwise the alert goes by email, and only once
Mail settings is switched on. Nothing is held in the Outbox for staff — they also see all of it in My work.
Tasks created by the automation do not alert anyone one by one; the morning list covers them.
"""
from django.utils import timezone

from apps.comms.models import MailSettings, MessageTemplate, StaffAlertSettings
from apps.comms.render import STAFF_KINDS, firm_context, queue_message, task_context


def _route(user, kind):
    """(channel, to, dlt template id) for this person and alert, or None if it cannot go automatically."""
    if user.alert_channel == "SMS" and user.mobile and StaffAlertSettings.get().sms_ready[0]:
        tpl = MessageTemplate.objects.filter(kind=kind, channel="SMS").exclude(dlt_template_id="").first()
        if tpl:
            return "SMS", user.mobile, tpl.dlt_template_id
    if user.email and MailSettings.get().enabled:
        return "EMAIL", user.email, ""
    return None


def send_alert(kind, user, ctx, key, task=None, params=None):
    """Queue one alert. Returns True if a message was created."""
    from apps.comms.sms import FIRM_LEVEL, sms_value

    if user is None or not user.is_active or user.alert_channel == "NONE":
        return False
    route = _route(user, kind)
    if route is None:
        return False
    channel, to, template_id = route
    ctx = {**firm_context(), **ctx, "recipient": user.first_name or user.full_name}
    params = dict(params or {})
    if channel == "SMS":
        ctx = {k: (v if k in FIRM_LEVEL else sms_value(v)) for k, v in ctx.items()}
        params["template_id"] = template_id
    return queue_message(key, kind, channel, to, ctx, staff=user, task=task, params=params)


def _stamp():
    return timezone.now().strftime("%Y%m%d%H%M%S%f")


def work_ready(task, actor=None):
    cfg = StaffAlertSettings.get()
    user = task.assigned_to
    if not cfg.work_ready or user is None or user == actor:
        return False
    return send_alert("ST_WORK", user, task_context(task), f"stw:{task.pk}:{user.pk}", task=task)


def review_requested(task, actor=None):
    cfg = StaffAlertSettings.get()
    user = task.reviewer
    if not cfg.review_request or user is None or user == actor:
        return False
    return send_alert("ST_REVIEW", user, task_context(task), f"str:{task.pk}:{_stamp()}", task=task)


def returned(task, actor=None, note=""):
    cfg = StaffAlertSettings.get()
    user = task.assigned_to
    if not cfg.returned or user is None or user == actor:
        return False
    return send_alert("ST_RETURN", user, {**task_context(task), "note": note}, f"stx:{task.pk}:{_stamp()}", task=task)


def morning_figures(user, today):
    from apps.work.models import OPEN_STAGES, Stage, Task

    mine = Task.objects.filter(assigned_to=user, stage__in=OPEN_STAGES)
    review = Task.objects.filter(reviewer=user, stage=Stage.REVIEW).exclude(assigned_to=user)
    rows = list(mine.filter(due_date__lte=today).select_related("client", "service").order_by("due_date")[:15])
    rows += list(review.select_related("client", "service").order_by("due_date")[:5])
    return {
        "due_today": mine.filter(due_date=today).count(), "overdue_count": mine.filter(due_date__lt=today).count(),
        "review_count": review.count(), "open_count": mine.count(),
        "day_list": "\n".join(
            f"  • {t.due_date:%d-%m} {t.service.name} – {t.period_label} – {t.client.name} ({t.get_stage_display()})"
            for t in rows) or "  • nothing due or overdue",
    }


def queue_morning_lists(now=None):
    from apps.accounts.models import User

    cfg = StaffAlertSettings.get()
    local = timezone.localtime(now or timezone.now())
    if not cfg.morning_list or local.hour < cfg.morning_hour or local.weekday() == 6:
        return 0
    today = local.date()
    n = 0
    for user in User.objects.filter(is_active=True).exclude(alert_channel="NONE"):
        key = f"std:{today:%Y%m%d}:{user.pk}"
        if user.on_leave(today):
            continue
        figures = morning_figures(user, today)
        if not (figures["open_count"] or figures["review_count"]):
            continue
        if send_alert("ST_DAY", user, {k: str(v) for k, v in figures.items()}, key):
            n += 1
    return n


def still_needed(m, now=None):
    """Is a staff alert still right at the moment of sending? ('' if yes, else the reason.)"""
    from apps.work.models import Stage

    if m.kind not in STAFF_KINDS:
        return ""
    if m.kind in ("ST_NOTICE", "ST_HEARING"):
        from apps.notices.models import Notice

        n = Notice.objects.filter(pk=(m.params or {}).get("notice")).first()
        if n is None or not n.is_open:
            return "The notice is closed"
        if m.kind == "ST_NOTICE" and not (n.reply_pending or n.status == Notice.Status.ORDER):
            return "The reply has been filed"
        return ""
    if m.kind == "ST_DAY":
        sent_day = timezone.localdate(now or timezone.now())
        return "" if timezone.localdate(m.created_at) == sent_day else "An earlier day's work list"
    t = m.task
    if t is None or not t.is_open:
        return "The work is already closed"
    if m.kind == "ST_WORK" and (t.assigned_to_id != m.staff_id or t.stage == Stage.WAITING):
        return "The work has moved to someone else"
    if m.kind == "ST_REVIEW" and (t.stage != Stage.REVIEW or t.reviewer_id != m.staff_id):
        return "The review is no longer pending"
    if m.kind == "ST_RETURN" and (t.stage != Stage.IN_PROGRESS or t.assigned_to_id != m.staff_id):
        return "The work has moved on"
    return ""
