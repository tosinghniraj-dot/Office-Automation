from datetime import date, timedelta
from urllib.parse import quote

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import StaffLeave, User
from apps.clients.models import Client
from apps.compliance.models import Service
from apps.core import audit
from apps.core.models import ActivityLog, OfficeSettings
from apps.core.permissions import MasterEditorRequired
from apps.core.views_base import AuditCreateView, AuditDeleteView, AuditUpdateView
from apps.work import automation, workflow
from apps.work.allocation import allocate, rank_candidates, reallocate_for_leave
from apps.work.forms import (
    DocumentTypeForm, InOutForm, LeaveForm, ManualTaskForm, OfficeSettingsForm, OverrideAllocationForm,
    TimeEntryForm,
)
from apps.work.models import (
    OPEN_STAGES, STAGE_TONE, DocumentType, InOutEntry, OutgoingMessage, Stage, Task, TaskEvent, TimeEntry,
)

EXTRA_TAPS = [15, 30, 45, 60, 90]


def _need_editor(user):
    if not user.can_edit_masters:
        raise PermissionDenied("Only a Partner or Manager can do this.")


def _need_partner(user):
    if not user.is_partner:
        raise PermissionDenied("Only a Partner can do this.")


def _safe_next(request, default):
    nxt = request.POST.get("next", "")
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else default


def _staff_for(request):
    """The staff member whose work is shown: yourself, or (Partner / Manager) anyone via ?staff=."""
    sid = request.GET.get("staff")
    if sid and request.user.can_edit_masters:
        return get_object_or_404(User, pk=sid)
    return request.user


# ── My work ──────────────────────────────────────────────────────────────────

def my_work(request):
    staff = _staff_for(request)
    today = timezone.localdate()
    base = Task.objects.select_related("client", "service", "client_service__gst_registration", "assigned_to", "reviewer")
    mine = base.filter(assigned_to=staff)
    columns = [
        ("Ready to start", "blue", "inbox", mine.filter(stage=Stage.RECEIVED)),
        ("In progress", "purple", "play-circle", mine.filter(stage=Stage.IN_PROGRESS)),
        ("With reviewer", "teal", "hourglass-split", mine.filter(stage=Stage.REVIEW)),
        ("To review", "amber", "patch-check", base.filter(stage=Stage.REVIEW, reviewer=staff).exclude(assigned_to=staff)),
    ]
    waiting = mine.filter(stage=Stage.WAITING)
    done = mine.filter(stage=Stage.COMPLETED, completed_at__date__gte=today - timedelta(days=14)).order_by("-completed_at")
    logged = TimeEntry.objects.filter(user=staff, date=today).aggregate(m=Sum("minutes"))["m"] or 0
    ctx = {
        "staff": staff, "columns": columns, "waiting": waiting, "done": done[:15], "today": today,
        "logged_today": logged, "target_today": staff.capacity_minutes_per_day,
        "overdue": mine.filter(stage__in=OPEN_STAGES, due_date__lt=today).count(),
        "staff_list": User.objects.filter(is_active=True) if request.user.can_edit_masters else None,
        "on_leave": staff.on_leave(today),
    }
    return render(request, "work/my_work.html", ctx)


# ── Task list and task page ──────────────────────────────────────────────────

def task_list(request):
    tasks = Task.objects.select_related("client", "service", "assigned_to", "client_service__gst_registration")
    g = request.GET
    stage = g.get("stage", "open")
    if stage == "open":
        tasks = tasks.filter(stage__in=OPEN_STAGES)
    elif stage == "overdue":
        tasks = tasks.filter(stage__in=OPEN_STAGES, due_date__lt=timezone.localdate())
    elif stage in Stage.values:
        tasks = tasks.filter(stage=stage)
    if g.get("staff") == "none":
        tasks = tasks.filter(assigned_to__isnull=True)
    elif g.get("staff") == "me":
        tasks = tasks.filter(assigned_to=request.user)
    elif g.get("staff", "").isdigit():
        tasks = tasks.filter(assigned_to_id=g["staff"])
    if g.get("category"):
        tasks = tasks.filter(service__category=g["category"])
    if g.get("client", "").isdigit():
        tasks = tasks.filter(client_id=g["client"])
    if g.get("month"):
        try:
            y, m = (int(x) for x in g["month"].split("-"))
            tasks = tasks.filter(due_date__year=y, due_date__month=m)
        except ValueError:
            pass
    q = g.get("q", "").strip()
    if q:
        tasks = tasks.filter(Q(client__name__icontains=q) | Q(client__file_no__iexact=q) | Q(service__name__icontains=q)
                             | Q(filing_reference__icontains=q))
    counts = dict(Task.objects.values_list("stage").annotate(n=Count("pk")))
    page = Paginator(tasks.order_by("due_date", "client__name"), 50).get_page(g.get("page"))
    return render(request, "work/task_list.html", {
        "page": page, "stage": stage, "stages": Stage.choices, "counts": counts, "q": q,
        "staff_list": User.objects.filter(is_active=True), "categories": Service.Category.choices,
        "today": timezone.localdate(),
    })


def task_detail(request, pk):
    task = get_object_or_404(Task.objects.select_related(
        "client", "service", "assigned_to", "reviewer", "completed_by", "client_service__gst_registration"), pk=pk)
    user = request.user
    ctx = {
        "task": task, "events": task.events.select_related("user")[:50],
        "time_entries": task.time_entries.select_related("user"),
        "messages_out": task.messages.all()[:20], "taps": EXTRA_TAPS, "today": timezone.localdate(),
        "can_work": workflow.can_work_on(user, task), "can_review": workflow.can_review(user, task),
        "needs_review": bool(task.reviewer_id and task.reviewer_id != task.assigned_to_id),
        "inout": task.inout_entries.select_related("document_type")[:10],
    }
    if user.can_edit_masters:
        ctx["ranking"] = rank_candidates(task)
        ctx["override_form"] = OverrideAllocationForm(initial={"assigned_to": task.assigned_to})
    return render(request, "work/task_detail.html", ctx)


@require_POST
def task_action(request, pk):
    task = get_object_or_404(Task, pk=pk)
    user, p = request.user, request.POST
    action = p.get("action", "")
    try:
        if action == "received":
            if not (workflow.can_work_on(user, task) or user.can_edit_masters):
                raise workflow.WorkflowError("Not allowed.")
            workflow.mark_received(task, user, "Data received (marked on the task)")
            msg = "Marked as data received. Reminders stopped."
        elif action == "start":
            workflow.start(task, user)
            msg = "Work started."
        elif action == "review":
            workflow.send_for_review(task, user, p.get("note", ""))
            msg = f"Sent to {task.reviewer or 'review'}."
        elif action == "return":
            workflow.return_for_rework(task, user, p.get("note", ""))
            msg = "Returned for correction."
        elif action == "complete":
            filed = p.get("filed_on") or None
            workflow.complete(task, user, p.get("filing_reference", ""),
                              date.fromisoformat(filed) if filed else None)
            msg = "Completed. Standard time logged."
        elif action == "not_required":
            workflow.mark_not_required(task, user, p.get("note", ""))
            msg = "Marked as not required."
        elif action == "reopen":
            workflow.reopen(task, user, p.get("note", ""))
            msg = "Task re-opened."
        elif action == "extra":
            if not workflow.can_work_on(user, task):
                raise workflow.WorkflowError("You are not working on this task.")
            minutes = int(p.get("minutes") or 0)
            workflow.add_time(task, user, minutes, p.get("note", ""))
            msg = "Extra time logged."
        elif action == "remind":
            if not workflow.can_work_on(user, task):
                raise workflow.WorkflowError("You are not working on this task.")
            n = workflow.remind_now(task, user)
            msg = f"Reminder prepared ({n} message(s)) — see the Outbox." if n else "The client has no email or mobile on record."
        elif action == "notes":
            if not workflow.can_work_on(user, task):
                raise workflow.WorkflowError("You are not working on this task.")
            task.notes = p.get("notes", "")[:5000]
            task.save(update_fields=["notes"])
            msg = "Notes saved."
        else:
            raise workflow.WorkflowError("Unknown action.")
        messages.success(request, msg)
    except workflow.WorkflowError as exc:
        messages.error(request, str(exc))
    except ValueError:
        messages.error(request, "Enter valid values.")
    return redirect(_safe_next(request, task.get_absolute_url()))


@require_POST
def task_allocate(request, pk):
    _need_editor(request.user)
    task = get_object_or_404(Task, pk=pk)
    if request.POST.get("auto"):
        task.allocation_locked = False
        task.assigned_to = None
        task.save(update_fields=["allocation_locked", "assigned_to"])
        who = allocate(task, request.user)
        messages.success(request, f"Allocated automatically to {who or 'nobody'}.")
    else:
        form = OverrideAllocationForm(request.POST)
        if form.is_valid():
            allocate(task, request.user, override_user=form.cleaned_data["assigned_to"], reason=form.cleaned_data["reason"])
            audit.log(request.user, ActivityLog.Action.UPDATE, task,
                      {"assigned_to": ["", str(form.cleaned_data["assigned_to"])]}, note=f"Override: {form.cleaned_data['reason']}")
            messages.success(request, f"Allocated to {task.assigned_to}; locked against automatic changes.")
        else:
            messages.error(request, "Choose a staff member and give the reason.")
    return redirect(task)


def task_create(request):
    _need_editor(request.user)
    form = ManualTaskForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        cs, d = form.cleaned_data["client_service"], form.cleaned_data["due_date"]
        svc = cs.service
        try:
            with transaction.atomic():
                task = Task.objects.create(
                    client_service=cs, client=cs.client, service=svc, period_key=f"T{timezone.now():%y%m%d%H%M}"[:10],
                    period_label=form.cleaned_data["title"], period_start=d, period_end=d, statutory_date=d, due_date=d,
                    stage=Stage.WAITING if svc.data_needed_from_client else Stage.RECEIVED,
                    reviewer=cs.reviewer or cs.client.manager, reminders_stopped=not svc.data_needed_from_client,
                )
        except IntegrityError:
            form.add_error(None, "A task was just created for this service; wait a minute and try again.")
        else:
            TaskEvent.objects.create(task=task, user=request.user, to_stage=task.stage, text="Created by hand")
            allocate(task, request.user)
            audit.log(request.user, ActivityLog.Action.CREATE, task)
            messages.success(request, f"Task created and allocated to {task.assigned_to or 'nobody'}.")
            return redirect(task)
    return render(request, "work/simple_form.html", {
        "form": form, "title": "New task", "crumb": ("Tasks", reverse("work:tasks")),
        "intro": "For work outside the periodic calendar — CMA data, certificates, notice replies. "
                 "The client must have the service in their profile (add it on the client's Services tab).",
    })


# ── In-Out register ──────────────────────────────────────────────────────────

def inout_list(request):
    entries = InOutEntry.objects.select_related("client", "document_type", "recorded_by").prefetch_related("tasks")
    g = request.GET
    if g.get("client", "").isdigit():
        entries = entries.filter(client_id=g["client"])
    if g.get("direction") in ("IN", "OUT"):
        entries = entries.filter(direction=g["direction"])
    q = g.get("q", "").strip()
    if q:
        entries = entries.filter(Q(client__name__icontains=q) | Q(description__icontains=q) | Q(document_type__name__icontains=q))
    page = Paginator(entries, 50).get_page(g.get("page"))
    return render(request, "work/inout_list.html", {"page": page, "q": q})


def inout_create(request):
    initial = {}
    if request.GET.get("client", "").isdigit():
        initial["client"] = request.GET["client"]
    form = InOutForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        entry = form.save(commit=False)
        entry.recorded_by = request.user
        entry.save()
        moved = workflow.process_inout(entry, request.user)
        if moved:
            messages.success(request, f"Recorded. {len(moved)} task(s) moved to 'Data received' and allocated; reminders stopped.")
        else:
            messages.info(request, entry.result)
        if request.POST.get("another"):
            return redirect(f"{reverse('work:inout_create')}?client={entry.client_id}")
        return redirect("work:inout")
    waiting = None
    cid = form["client"].value()
    if cid and str(cid).isdigit():
        waiting = Task.objects.filter(client_id=cid, stage=Stage.WAITING).select_related("service").order_by("due_date")
    return render(request, "work/inout_form.html", {"form": form, "waiting": waiting})


# ── Time ─────────────────────────────────────────────────────────────────────

def timesheet(request):
    staff = _staff_for(request)
    today = timezone.localdate()
    try:
        week_start = date.fromisoformat(request.GET["week"])
    except (KeyError, ValueError):
        week_start = today
    week_start -= timedelta(days=week_start.weekday())
    days = [week_start + timedelta(days=i) for i in range(7)]
    entries = TimeEntry.objects.filter(user=staff, date__range=(days[0], days[-1])).select_related("client", "task__service")
    by_day = {d: [] for d in days}
    for e in entries:
        by_day[e.date].append(e)
    totals = {d: sum(e.minutes for e in by_day[d]) for d in days}
    form = None
    if staff == request.user:
        form = TimeEntryForm(user=request.user, initial={"date": today})
    return render(request, "work/timesheet.html", {
        "staff": staff, "days": days, "by_day": by_day, "totals": totals, "week_total": sum(totals.values()),
        "target": staff.capacity_minutes_per_day, "form": form, "today": today,
        "prev": days[0] - timedelta(days=7), "next": days[0] + timedelta(days=7),
        "staff_list": User.objects.filter(is_active=True) if request.user.can_edit_masters else None,
    })


def time_add(request):
    form = TimeEntryForm(request.POST or None, user=request.user, initial={"date": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        e = form.save(commit=False)
        e.user, e.kind = request.user, TimeEntry.Kind.MANUAL
        e.save()
        messages.success(request, "Time logged.")
        return redirect(f"{reverse('work:timesheet')}?week={e.date.isoformat()}")
    return render(request, "work/simple_form.html", {"form": form, "title": "Log time",
                                                      "crumb": ("Timesheet", reverse("work:timesheet"))})


def time_edit(request, pk):
    e = get_object_or_404(TimeEntry, pk=pk)
    if e.user != request.user or e.approved:
        raise PermissionDenied("Only your own entries that are not yet approved can be changed.")
    if request.method == "POST" and request.POST.get("delete"):
        e.delete()
        messages.success(request, "Entry deleted.")
        return redirect(f"{reverse('work:timesheet')}?week={e.date.isoformat()}")
    form = TimeEntryForm(request.POST or None, instance=e, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Entry updated.")
        return redirect(f"{reverse('work:timesheet')}?week={e.date.isoformat()}")
    return render(request, "work/simple_form.html", {"form": form, "title": "Change time entry", "delete": True,
                                                      "crumb": ("Timesheet", reverse("work:timesheet"))})


def approvals(request):
    _need_partner(request.user)
    pending = TimeEntry.objects.filter(approved=False).select_related("user", "client", "task__service")
    if request.GET.get("staff", "").isdigit():
        pending = pending.filter(user_id=request.GET["staff"])
    if request.method == "POST":
        ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
        if request.POST.get("unlock", "").isdigit():
            TimeEntry.objects.filter(pk=request.POST["unlock"]).update(approved=False, approved_by=None, approved_at=None)
            audit.log(request.user, ActivityLog.Action.UPDATE, model="Time entry",
                      note=f"Unlocked time entry #{request.POST['unlock']}")
            messages.success(request, "Entry unlocked; the staff member can correct it.")
            return redirect("work:approvals")
        n = TimeEntry.objects.filter(pk__in=ids, approved=False).update(
            approved=True, approved_by=request.user, approved_at=timezone.now())
        audit.log(request.user, ActivityLog.Action.UPDATE, model="Time entry", note=f"Approved {n} time entries")
        messages.success(request, f"{n} entries approved and locked.")
        return redirect(request.get_full_path())
    by_user = {}
    for e in pending.order_by("user__first_name", "date"):
        by_user.setdefault(e.user, []).append(e)
    recent = TimeEntry.objects.filter(approved=True).select_related("user", "client", "approved_by").order_by("-approved_at")[:20]
    return render(request, "work/approvals.html", {"by_user": by_user, "recent": recent,
                                                   "staff_list": User.objects.filter(is_active=True)})


# ── Outbox (messages are held until the sending engine is set up in Phase 3) ──

def outbox(request):
    _need_editor(request.user)
    msgs = OutgoingMessage.objects.select_related("client", "staff", "task__service")
    status = request.GET.get("status", "HELD")
    if status in OutgoingMessage.Status.values:
        msgs = msgs.filter(status=status)
    if request.GET.get("channel") in OutgoingMessage.Channel.values:
        msgs = msgs.filter(channel=request.GET["channel"])
    counts = dict(OutgoingMessage.objects.values_list("status").annotate(n=Count("pk")))
    page = Paginator(msgs, 40).get_page(request.GET.get("page"))
    for m in page:
        m.wa_link = m.mail_link = ""
        if m.channel == OutgoingMessage.Channel.WHATSAPP and m.to and m.status != OutgoingMessage.Status.QUEUED:
            digits = "".join(ch for ch in m.to if ch.isdigit())[-10:]
            m.wa_link = f"https://wa.me/91{digits}?text={quote(m.body)}"
        elif m.channel == OutgoingMessage.Channel.EMAIL and m.to:
            m.mail_link = f"mailto:{m.to}?subject={quote(m.subject)}&body={quote(m.body)}"
    return render(request, "work/outbox.html", {"page": page, "status": status, "counts": counts,
                                                "statuses": OutgoingMessage.Status.choices})


@require_POST
def outbox_action(request, pk):
    _need_editor(request.user)
    m = get_object_or_404(OutgoingMessage, pk=pk)
    action = request.POST.get("action")
    if action == "sent" and m.status in (OutgoingMessage.Status.HELD, OutgoingMessage.Status.QUEUED):
        m.status, m.sent_at = OutgoingMessage.Status.SENT, timezone.now()
        m.cancel_reason = f"Sent by hand by {request.user}"[:120]
        m.save(update_fields=["status", "sent_at", "cancel_reason"])
        messages.success(request, "Marked as sent.")
    elif action == "retry" and m.status == OutgoingMessage.Status.FAILED:
        m.status, m.attempts, m.send_after = OutgoingMessage.Status.QUEUED, 0, timezone.now()
        m.save(update_fields=["status", "attempts", "send_after"])
        messages.success(request, "Queued again; it goes with the next automation run (within a minute).")
    elif action == "cancel" and m.status in (OutgoingMessage.Status.HELD, OutgoingMessage.Status.QUEUED):
        m.status, m.cancel_reason = OutgoingMessage.Status.CANCELLED, f"Cancelled by {request.user}"[:120]
        m.save(update_fields=["status", "cancel_reason"])
        messages.success(request, "Message cancelled.")
    audit.log(request.user, ActivityLog.Action.UPDATE, m, note=f"Outbox: {action}")
    return redirect(_safe_next(request, reverse("work:outbox")))


# ── Leave ────────────────────────────────────────────────────────────────────

def leave_list(request):
    _need_editor(request.user)
    today = timezone.localdate()
    form = LeaveForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        leave = form.save(commit=False)
        leave.created_by = request.user
        leave.save()
        audit.log(request.user, ActivityLog.Action.CREATE, leave)
        moved, locked = reallocate_for_leave(leave, request.user)
        text = f"Leave recorded. {len(moved)} open task(s) re-allocated."
        if locked:
            text += f" {len(locked)} task(s) were allocated by override and were left — re-allocate them by hand."
        messages.success(request, text)
        return redirect("work:leave")
    leaves = StaffLeave.objects.select_related("user").filter(end__gte=today - timedelta(days=60))
    return render(request, "work/leave.html", {"form": form, "leaves": leaves, "today": today})


@require_POST
def leave_delete(request, pk):
    _need_editor(request.user)
    leave = get_object_or_404(StaffLeave, pk=pk)
    audit.log(request.user, ActivityLog.Action.DELETE, leave)
    leave.delete()
    messages.success(request, "Leave removed. Tasks already moved stay with their new owner.")
    return redirect("work:leave")


# ── Document types ───────────────────────────────────────────────────────────

def doctype_list(request):
    return render(request, "work/doctype_list.html", {
        "doctypes": DocumentType.objects.prefetch_related("services").annotate(n=Count("entries"))})


class DocTypeCreate(MasterEditorRequired, AuditCreateView):
    model = DocumentType
    form_class = DocumentTypeForm
    template_name = "work/simple_form.html"
    success_url = reverse_lazy("work:doctypes")
    extra_context = {"title": "New document type", "crumb": ("Document types", reverse_lazy("work:doctypes"))}


class DocTypeUpdate(MasterEditorRequired, AuditUpdateView):
    model = DocumentType
    form_class = DocumentTypeForm
    template_name = "work/simple_form.html"
    success_url = reverse_lazy("work:doctypes")
    extra_context = {"title": "Edit document type", "crumb": ("Document types", reverse_lazy("work:doctypes"))}


class DocTypeDelete(MasterEditorRequired, AuditDeleteView):
    model = DocumentType
    success_url = reverse_lazy("work:doctypes")


# ── Office settings and the automation ───────────────────────────────────────

def office_settings(request):
    _need_partner(request.user)
    cfg = OfficeSettings.get()
    form = OfficeSettingsForm(request.POST or None, instance=cfg)
    if request.method == "POST" and form.is_valid():
        changes = audit.form_changes(form)
        form.save()
        audit.log(request.user, ActivityLog.Action.UPDATE, cfg, changes)
        messages.success(request, "Office settings saved.")
        return redirect("work:office_settings")
    return render(request, "work/office_settings.html", {
        "form": form, "cfg": cfg, "held": OutgoingMessage.objects.filter(status=OutgoingMessage.Status.HELD).count()})


@require_POST
def run_automation(request):
    _need_editor(request.user)
    result = automation.run(force=True)
    if "skipped" in result:
        messages.info(request, f"Not run: {result['skipped']}.")
    else:
        messages.success(request, (
            f"Automation run: {result['tasks_created']} tasks created, {result['due_dates_changed']} due dates "
            f"changed, {result['reminders_queued']} reminders and {result['escalations_queued']} escalations queued."))
        audit.log(request.user, ActivityLog.Action.OTHER, model="Automation", note="Run by hand")
    return redirect(_safe_next(request, reverse("dashboard")))


def stage_summary(user=None):
    """Counts by stage for the dashboard cards (open stages + completed this month)."""
    today = timezone.localdate()
    qs = Task.objects.all()
    if user is not None:
        qs = qs.filter(assigned_to=user)
    counts = dict(qs.filter(stage__in=OPEN_STAGES).values_list("stage").annotate(n=Count("pk")))
    done = qs.filter(stage=Stage.COMPLETED, completed_at__date__gte=today.replace(day=1)).count()
    cards = [(s, Stage(s).label, STAGE_TONE[s], counts.get(s, 0)) for s in OPEN_STAGES]
    cards.append((Stage.COMPLETED, "Completed this month", "green", done))
    return cards
