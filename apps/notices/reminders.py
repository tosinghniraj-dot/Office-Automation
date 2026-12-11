"""
Deadline alerts for notices — run with the automation (every minute; each alert once).

  reply due     7, 3, 1 and 0 days before the (extended) due date → the person handling it; on the last day also the
                Partner / reviewer. Catches up once if the server was off; never floods.
  reply late    once per due date → the Partner / reviewer (or the Partner in charge of the client).
  hearing       the day before and on the day → the person attending and the person handling it.
  appeal        15, 7 and 3 days before the appeal time limit after an order → handling person and Partner.

They go as staff alerts (email, or SMS after DLT) — see apps.comms.alerts.
"""
from datetime import timedelta

from django.utils import timezone

from apps.comms.alerts import send_alert
from apps.notices.actions import notice_context
from apps.notices.models import Hearing, Notice

REPLY_MARKS = (7, 3, 1, 0)
APPEAL_MARKS = (15, 7, 3)


def _send(kind, users, n, key, extra=None, today=None):
    sent = 0
    for u in {u for u in users if u is not None}:
        ctx = {**notice_context(n, today), **(extra or {})}
        if send_alert(kind, u, ctx, f"{key}:{u.pk}", params={"notice": n.pk}):
            sent += 1
    return sent


def _reviewer(n):
    return n.partner or n.client.partner_in_charge


def queue_notice_alerts(now=None):
    local = timezone.localtime(now or timezone.now())
    today = local.date()
    n_sent = 0
    pending = Notice.objects.filter(status__in=Notice.REPLY_PENDING).select_related(
        "client__partner_in_charge", "assigned_to", "partner")
    for n in pending:
        if not n.due:
            continue
        d = (n.due - today).days
        if d >= 0:
            marks = [m for m in REPLY_MARKS if m >= d]
            if marks:
                mark = min(marks)
                users = [n.assigned_to] + ([_reviewer(n)] if mark == 0 else [])
                n_sent += _send("ST_NOTICE", users, n, f"ntc:{n.pk}:{n.due:%Y%m%d}:{mark}", today=today)
        else:
            n_sent += _send("ST_NOTICE", [_reviewer(n), n.assigned_to], n, f"ntl:{n.pk}:{n.due:%Y%m%d}", today=today)
    for h in Hearing.objects.filter(on__gte=today, on__lte=today + timedelta(days=1),
                                    notice__status__in=["FILED", "HEARING", "NEW", "DOCS", "DRAFTING", "REVIEW"]
                                    ).select_related("notice__client", "notice__assigned_to", "attended_by"):
        n = h.notice
        mark = (h.on - today).days
        extra = {"hearing_on": f"{h.when} ({h.get_mode_display()}{', ' + h.venue if h.venue else ''})"}
        n_sent += _send("ST_HEARING", [h.attended_by, n.assigned_to], n, f"nth:{h.pk}:{mark}", extra, today)
    for n in Notice.objects.filter(status=Notice.Status.ORDER, appeal_due__gte=today).select_related(
            "client__partner_in_charge", "assigned_to", "partner"):
        d = (n.appeal_due - today).days
        marks = [m for m in APPEAL_MARKS if m >= d]
        if marks:
            extra = {"due_date": f"{n.appeal_due:%d-%m-%Y}", "deadline": "Appeal",
                     "days_left": f"{d} day{'s' if d != 1 else ''} left" if d else "today"}
            n_sent += _send("ST_NOTICE", [n.assigned_to, _reviewer(n)], n,
                            f"nta:{n.pk}:{n.appeal_due:%Y%m%d}:{min(marks)}", extra, today)
    return n_sent
