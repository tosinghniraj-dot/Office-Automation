"""
Smart allocation — who should do this task, and why.

Every eligible staff member gets four scores between 0 and 1:
  skill         has the skill the service needs (1) or not (0); 1 when the service needs no particular skill
  availability  1 − (open work in the next 14 days ÷ capacity in those 14 days); leave days reduce capacity
  affinity      "knows the client": assigned on the client's service (1.0), client's primary staff (0.8),
                otherwise earlier completed work for this client / this service
  cost          cheaper cost rate scores higher (all equal when rates are not filled in)
The weights are Office Settings. The ranking and the reason are shown on the task, so nothing is guessed.

Not eligible: inactive staff, Partners and Office Administration (they can still be chosen by override),
staff on leave today, staff below the service's minimum level. (A missing skill lowers the score only.)
A Partner / Manager override needs a reason and locks the task, so the automation never moves it.
"""
from datetime import timedelta

from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounts.models import Role, StaffLeave, User
from apps.core.models import OfficeSettings
from apps.work.models import OPEN_STAGES, Stage, Task, TaskEvent

WINDOW_DAYS = 14
WORKING_DAYS_IN_WINDOW = 10


def _leave_days(user, start, end):
    days = 0
    for lv in user.leaves.filter(start__lte=end, end__gte=start):
        a, b = max(lv.start, start), min(lv.end, end)
        d = a
        while d <= b:
            if d.weekday() < 6:  # Mon–Sat are working days in most CA offices
                days += 1
            d += timedelta(days=1)
    return days


def rank_candidates(task, today=None):
    """List of dicts sorted best first: {user, score, parts, eligible, why_not}."""
    today = today or timezone.localdate()
    cfg = OfficeSettings.get()
    weights = {"skill": cfg.weight_skill, "availability": cfg.weight_availability,
               "affinity": cfg.weight_affinity, "cost": cfg.weight_cost}
    total_w = sum(weights.values()) or 1
    svc = task.service
    cs = task.client_service
    staff = list(User.objects.filter(is_active=True).prefetch_related("skills", "leaves"))
    rates = [float(u.cost_rate_per_hour) for u in staff if u.cost_rate_per_hour]
    lo, hi = (min(rates), max(rates)) if rates else (0, 0)
    window_end = today + timedelta(days=WINDOW_DAYS)

    loads = dict(
        Task.objects.filter(stage__in=OPEN_STAGES, due_date__lte=window_end, assigned_to__isnull=False)
        .exclude(pk=task.pk).values_list("assigned_to").annotate(m=Sum("service__standard_minutes"))
    )
    # earlier completed work, counted in Python to stay database-neutral
    done = Task.objects.filter(stage=Stage.COMPLETED).filter(Q(client=task.client) | Q(service=svc))
    hist_c, hist_s = {}, {}
    for t in done.values("assigned_to", "client_id", "service_id"):
        if t["client_id"] == task.client_id:
            hist_c[t["assigned_to"]] = hist_c.get(t["assigned_to"], 0) + 1
        if t["service_id"] == svc.pk:
            hist_s[t["assigned_to"]] = hist_s.get(t["assigned_to"], 0) + 1

    out = []
    for u in staff:
        why_not = ""
        if u.role in (Role.PARTNER, Role.ADMIN) or (u.is_superuser and u.role == Role.PARTNER):
            why_not = "Partner / administration — choose by override only"
        elif u.on_leave(today):
            why_not = "On leave today"
        elif u.level < svc.min_level:
            why_not = f"Level {u.level} is below the required level {svc.min_level}"

        if not svc.required_skill_id:
            skill = 1.0
        else:
            skill = 1.0 if svc.required_skill_id in {s.pk for s in u.skills.all()} else 0.0
        capacity = u.capacity_minutes_per_day * max(0, WORKING_DAYS_IN_WINDOW - _leave_days(u, today, window_end))
        load = loads.get(u.pk, 0) or 0
        availability = max(0.0, 1 - load / capacity) if capacity else 0.0
        if cs.assigned_to_id == u.pk:
            affinity = 1.0
        elif task.client.primary_staff_id == u.pk:
            affinity = 0.8
        else:
            affinity = min(0.6, 0.2 * hist_c.get(u.pk, 0)) + min(0.2, 0.02 * hist_s.get(u.pk, 0))
        if rates and u.cost_rate_per_hour and hi > lo:
            cost = 1 - (float(u.cost_rate_per_hour) - lo) / (hi - lo)
        else:
            cost = 0.5
        parts = {"skill": skill, "availability": availability, "affinity": affinity, "cost": cost}
        score = sum(parts[k] * weights[k] for k in parts) / total_w * 100
        out.append({"user": u, "score": round(score), "parts": {k: round(v * 100) for k, v in parts.items()},
                    "eligible": not why_not, "why_not": why_not, "load_minutes": load})
    out.sort(key=lambda r: (not r["eligible"], -r["score"], r["user"].first_name))
    return out


def _event(task, user, text, from_stage="", to_stage=""):
    TaskEvent.objects.create(task=task, user=user, text=text[:255], from_stage=from_stage, to_stage=to_stage)


def allocate(task, actor=None, override_user=None, reason="", today=None):
    """Allocate a task. Returns the chosen user (or None). Locked tasks are left alone unless overridden.
    When a person does it (actor given) and the work is ready to start, the new assignee gets a staff alert."""
    before = task.assigned_to_id
    chosen = _allocate(task, actor, override_user, reason, today)
    if actor is not None and chosen is not None and chosen.pk != before and task.stage != Stage.WAITING:
        from apps.comms.alerts import work_ready

        work_ready(task, actor)
    return chosen


def _allocate(task, actor, override_user, reason, today):
    if override_user is not None:
        task.assigned_to = override_user
        task.allocation_locked = True
        task.allocation_reason = f"Chosen by {actor or 'office'}: {reason}"[:255]
        if not task.reviewer_id:
            task.reviewer = task.client_service.reviewer or task.client.manager
        task.save(update_fields=["assigned_to", "allocation_locked", "allocation_reason", "reviewer"])
        _event(task, actor, f"Allocated to {override_user} by override — {reason}")
        return override_user
    if task.allocation_locked:
        return task.assigned_to
    ranking = rank_candidates(task, today)
    best = next((r for r in ranking if r["eligible"]), None)
    if best is None:
        task.assigned_to = None
        task.allocation_reason = "No eligible staff member — allocate by hand."
    else:
        p = best["parts"]
        task.assigned_to = best["user"]
        task.allocation_reason = (
            f"Score {best['score']}: skill {p['skill']}%, availability {p['availability']}%, "
            f"knows the client {p['affinity']}%, cost {p['cost']}%"
        )
    if not task.reviewer_id:
        task.reviewer = task.client_service.reviewer or task.client.manager
    task.save(update_fields=["assigned_to", "allocation_reason", "reviewer"])
    _event(task, actor, f"Allocated to {task.assigned_to or 'nobody'} automatically ({task.allocation_reason})")
    return task.assigned_to


def reallocate_for_leave(leave: StaffLeave, actor=None, today=None):
    """Move the open, unlocked work of a staff member on leave. Returns (moved, locked_left).
    A leave that is already over moves nothing."""
    today = today or timezone.localdate()
    if leave.end < today:
        return [], []
    tasks = Task.objects.filter(
        assigned_to=leave.user, stage__in=[Stage.WAITING, Stage.RECEIVED, Stage.IN_PROGRESS],
        due_date__lte=leave.end + timedelta(days=3),
    ).select_related("client", "service", "client_service")
    moved, locked = [], []
    for t in tasks:
        if t.allocation_locked:
            locked.append(t)
            continue
        old = t.assigned_to
        t.assigned_to = None
        t.save(update_fields=["assigned_to"])
        # rank as of the first leave day, so the person on leave is not eligible
        new = allocate(t, actor, today=max(leave.start, today))
        _event(t, actor, f"Moved from {old} (on leave {leave.start:%d-%m}–{leave.end:%d-%m}) to {new or 'nobody'}")
        moved.append(t)
    return moved, locked
