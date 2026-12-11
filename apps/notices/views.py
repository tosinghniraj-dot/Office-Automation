import io
from datetime import timedelta
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_POST

from apps.core import audit
from apps.core.models import ActivityLog
from apps.notices import actions
from apps.notices.actions import NoticeError
from apps.notices.forms import DocumentForm, HearingForm, NoticeForm, OrderForm, ReplyForm
from apps.notices.models import Hearing, Notice, NoticeDocument

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _get(request, pk):
    n = get_object_or_404(Notice.objects.select_related("client", "gst_registration", "assigned_to", "partner",
                                                        "follows"), pk=pk)
    if not actions.can_view(request.user, n):
        raise PermissionDenied("This notice is handled by others. Ask the Partner if you need to see it.")
    return n


def _filtered(request):
    today = timezone.localdate()
    qs = actions.visible_to(request.user, Notice.objects.select_related("client", "assigned_to", "partner"))
    f = {k: request.GET.get(k, "").strip() for k in ("q", "status", "law", "staff", "risk", "due", "client")}
    if f["q"]:
        q = f["q"]
        qs = qs.filter(Q(client__name__icontains=q) | Q(client__file_no__iexact=q) | Q(title__icontains=q)
                       | Q(reference_no__icontains=q) | Q(din__icontains=q) | Q(form_no__icontains=q)
                       | Q(section__icontains=q) | Q(period__icontains=q) | Q(order_ref__icontains=q))
    if f["status"] == "all":
        pass
    elif f["status"] in Notice.Status.values:
        qs = qs.filter(status=f["status"])
    elif f["status"] == "closed":
        qs = qs.filter(status=Notice.Status.CLOSED)
    else:
        qs = qs.exclude(status=Notice.Status.CLOSED)
    if f["law"] in Notice.Law.values:
        qs = qs.filter(law=f["law"])
    if f["risk"] in Notice.Risk.values:
        qs = qs.filter(risk=f["risk"])
    if f["staff"].isdigit():
        qs = qs.filter(Q(assigned_to_id=int(f["staff"])) | Q(partner_id=int(f["staff"])))
    if f["client"].isdigit():
        qs = qs.filter(client_id=int(f["client"]))
    pending = Q(status__in=Notice.REPLY_PENDING)
    due = Q(extended_to__isnull=False) & Q(extended_to__lte=today + timedelta(days=7)) | \
        Q(extended_to__isnull=True, reply_due__lte=today + timedelta(days=7))
    late = Q(extended_to__isnull=False) & Q(extended_to__lt=today) | Q(extended_to__isnull=True, reply_due__lt=today)
    if f["due"] == "week":
        qs = qs.filter(pending & due)
    elif f["due"] == "late":
        qs = qs.filter(pending & late)
    elif f["due"] == "hearing":
        qs = qs.filter(hearings__on__gte=today, hearings__on__lte=today + timedelta(days=7)).distinct()
    elif f["due"] == "appeal":
        qs = qs.filter(status=Notice.Status.ORDER, appeal_due__isnull=False)
    return qs, f, (pending, due, late)


def notice_list(request):
    qs, f, (pending, due, late) = _filtered(request)
    today = timezone.localdate()
    mine = actions.visible_to(request.user)
    open_qs = mine.exclude(status=Notice.Status.CLOSED)
    rows = sorted(qs, key=lambda n: (not n.is_open, n.deadline[0] or today + timedelta(days=9999), -n.pk))
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    amounts = open_qs.aggregate(t=Sum("tax_amount"), i=Sum("interest"), p=Sum("penalty"))
    from apps.accounts.models import User

    return render(request, "notices/list.html", {
        "page": page, "f": f, "query": query.urlencode(), "today": today,
        "kpi": {
            "open": open_qs.count(), "week": open_qs.filter(pending & due).count(),
            "late": open_qs.filter(pending & late).count(),
            "hearings": Hearing.objects.filter(notice__in=open_qs, on__gte=today, on__lte=today + timedelta(days=7)).count(),
            "appeal": open_qs.filter(status=Notice.Status.ORDER).count(),
            "amount": sum(v or 0 for v in amounts.values()),
        },
        "statuses": Notice.Status.choices, "laws": Notice.Law.choices, "risks": Notice.Risk.choices,
        "staff": User.objects.filter(is_active=True) if request.user.can_edit_masters else [],
    })


def export_xlsx(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    qs, _, _ = _filtered(request)
    wb = Workbook()
    ws = wb.active
    ws.title = "Notices"
    ws.append(["#", "File No.", "Client", "Law", "Type", "Form", "Section", "Reference no.", "DIN", "Period",
               "Issued by", "Date of notice", "Received on", "Reply due", "Extended to", "Tax", "Interest", "Penalty",
               "Risk", "Status", "Handled by", "Partner / reviewer", "Reply filed on", "Reply ack.", "Order dated",
               "Demand confirmed", "Appeal by", "Issue", "Outcome"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for n in qs.order_by("-received_on")[:20000]:
        ws.append([n.pk, n.client.file_no, n.client.name, n.get_law_display(), n.get_category_display(), n.form_no,
                   n.section, n.reference_no, n.din, n.period, n.authority, n.issued_on, n.received_on, n.reply_due,
                   n.extended_to, n.tax_amount, n.interest, n.penalty, n.get_risk_display(), n.get_status_display(),
                   str(n.assigned_to or ""), str(n.partner or ""), n.replied_on, n.reply_ack, n.order_on,
                   n.order_amount, n.appeal_due, n.title, n.outcome])
    for col in ("L", "M", "N", "O", "W", "Y", "AA"):
        for cell in ws[col][1:]:
            cell.number_format = "DD-MM-YYYY"
    for col in ("P", "Q", "R", "Z"):
        for cell in ws[col][1:]:
            cell.number_format = "#,##,##0.00"
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    audit.log(request.user, ActivityLog.Action.OTHER, model="Notice", note="Notice register exported to Excel")
    resp = HttpResponse(buf.getvalue(), content_type=XLSX)
    resp["Content-Disposition"] = 'attachment; filename="notice-register.xlsx"'
    return resp


def notice_create(request):
    initial = {"received_on": timezone.localdate()}
    if request.GET.get("client", "").isdigit():
        initial["client"] = int(request.GET["client"])
    if not request.user.can_edit_masters:
        initial["assigned_to"] = request.user.pk
    form = NoticeForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        n = form.save(commit=False)
        n.created_by = request.user
        if not n.partner_id:
            n.partner = n.client.partner_in_charge
        if not (request.user.can_edit_masters or n.assigned_to_id):
            n.assigned_to = request.user
        n.save()
        actions.event(n, request.user, "Notice recorded", to_status=n.status)
        audit.log(request.user, ActivityLog.Action.CREATE, n)
        messages.success(request, "Notice recorded. Upload the notice copy and plan the reply below.")
        return redirect(n)
    return render(request, "notices/form.html", {"form": form})


def notice_update(request, pk):
    n = _get(request, pk)
    if not actions.can_handle(request.user, n):
        raise PermissionDenied("Only the person handling this notice or a Partner / Manager can edit it.")
    form = NoticeForm(request.POST or None, instance=n)
    if not request.user.can_edit_masters:  # staff cannot hand the notice to someone else or change the reviewer
        form.fields["assigned_to"].disabled = form.fields["partner"].disabled = True
    if request.method == "POST" and form.is_valid():
        changes = audit.form_changes(form)
        old_due = Notice.objects.get(pk=n.pk).due
        n = form.save()
        if n.due != old_due:
            actions.event(n, request.user, f"Due date now {n.due:%d-%m-%Y}" if n.due else "Due date removed")
        audit.log(request.user, ActivityLog.Action.UPDATE, n, changes)
        messages.success(request, "Saved.")
        return redirect(n)
    return render(request, "notices/form.html", {"form": form, "object": n})


def notice_detail(request, pk):
    n = _get(request, pk)
    today = timezone.localdate()
    when, what = n.deadline
    return render(request, "notices/detail.html", {
        "n": n, "today": today, "deadline": when, "deadline_what": what,
        "days": (when - today).days if when else None,
        "can_handle": actions.can_handle(request.user, n), "can_review": actions.can_review(request.user, n),
        "can_record_reply": actions.can_review(request.user, n) or (n.partner_id is None and actions.can_handle(request.user, n)),
        "staff_statuses": [(v, l) for v, l in Notice.Status.choices if v in Notice.STAFF_STATUSES and v != n.status],
        "events": n.events.select_related("user")[:60], "hearings": n.hearings.select_related("attended_by"),
        "documents": n.documents.select_related("uploaded_by"), "follow_ups": n.follow_ups.all(),
        "reply_form": ReplyForm(initial={"filed_on": today}), "hearing_form": HearingForm(initial={"attended_by": n.assigned_to_id}),
        "order_form": OrderForm(initial={"on": today}), "doc_form": DocumentForm(),
        "messages_sent": n.client.messages.filter(kind="NT_DOCS", dedupe_key__startswith=f"ntd:{n.pk}:")[:10],
        "time_minutes": _time_minutes(n),
    })


def _time_minutes(n):
    from apps.work.models import TimeEntry

    label = f"Notice: {n.form_no or n.get_category_display()} {n.period} – "
    return TimeEntry.objects.filter(client=n.client, description__startswith=label).aggregate(m=Sum("minutes"))["m"] or 0


@require_POST
def notice_action(request, pk):
    n = _get(request, pk)
    p, user = request.POST, request.user
    action = p.get("action", "")
    try:
        if action == "status":
            actions.set_status(n, user, p.get("to", ""), p.get("note", "").strip())
            messages.success(request, f"Now: {n.get_status_display()}.")
        elif action == "reply":
            form = ReplyForm(p)
            if not form.is_valid():
                raise NoticeError("Enter the date and the acknowledgement number.")
            actions.record_reply(n, user, form.cleaned_data["filed_on"], form.cleaned_data["ack"], form.cleaned_data["note"])
            messages.success(request, "Reply recorded. Add the hearing date if one is fixed, or record the order when it comes.")
        elif action == "hearing":
            form = HearingForm(p)
            if not form.is_valid():
                raise NoticeError("Enter the hearing date. " + " ".join(e[0] for e in form.errors.values()))
            d = form.cleaned_data
            actions.add_hearing(n, user, d["on"], d["at_time"], d["mode"], d["venue"], d["attended_by"])
            messages.success(request, "Hearing added. Reminders go the day before and on the day.")
        elif action == "outcome":
            h = get_object_or_404(Hearing, pk=p.get("hearing"), notice=n)
            actions.hearing_outcome(h, user, p.get("outcome", ""))
            messages.success(request, "Recorded.")
        elif action == "order":
            form = OrderForm(p)
            if not form.is_valid():
                raise NoticeError("Enter the order date and the outcome.")
            d = form.cleaned_data
            actions.record_order(n, user, d["on"], d["ref"], d["amount"], d["outcome"], d["appeal_due"])
            messages.success(request, "Order recorded." + (f" Appeal to be filed by {n.appeal_due:%d-%m-%Y}."
                                                           if n.appeal_due else ""))
        elif action == "close":
            actions.close(n, user, p.get("outcome", ""))
            messages.success(request, "Notice closed.")
        elif action == "reopen":
            actions.reopen(n, user, p.get("reason", ""))
            messages.success(request, "Re-opened.")
        elif action == "note":
            actions.add_note(n, user, p.get("note", ""))
        elif action == "time":
            try:
                minutes = int(p.get("minutes") or 0)
            except ValueError:
                minutes = 0
            actions.log_time(n, user, minutes, p.get("note", ""))
            messages.success(request, "Time logged on the timesheet (billable, against the client).")
        elif action == "ask":
            made = actions.ask_documents(n, user, p.get("documents", ""))
            messages.success(request, f"{made} message(s) to the client are in the Outbox.")
        elif action == "followup":
            new = actions.follow_up(n, user)
            messages.success(request, "Follow-up started — complete its details.")
            return redirect("notices:update", pk=new.pk)
        else:
            raise NoticeError("Unknown action.")
    except NoticeError as exc:
        messages.error(request, str(exc))
    return redirect(n)


@require_POST
def document_upload(request, pk):
    n = _get(request, pk)
    if not actions.can_handle(request.user, n) and request.user.pk != n.partner_id:
        raise PermissionDenied
    form = DocumentForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, " ".join(e[0] for e in form.errors.values()))
        return redirect(n)
    f = form.cleaned_data["file"]
    name = Path(f.name).name[:200]
    f.name = get_valid_filename(name) or "document"
    doc = NoticeDocument.objects.create(notice=n, kind=form.cleaned_data["kind"], file=f, name=name, size=f.size,
                                        uploaded_by=request.user)
    actions.event(n, request.user, f"{doc.get_kind_display()} uploaded: {name}")
    audit.log(request.user, ActivityLog.Action.CREATE, doc, note=f"Uploaded to notice #{n.pk}")
    messages.success(request, "Uploaded.")
    return redirect(n)


def document_download(request, pk, doc_pk):
    n = _get(request, pk)
    doc = get_object_or_404(NoticeDocument, pk=doc_pk, notice=n)
    try:
        handle = doc.file.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404("The file is missing on the server.")
    audit.log(request.user, ActivityLog.Action.OTHER, doc, note=f"Opened {doc.name}"[:255])
    return FileResponse(handle, as_attachment=True, filename=doc.name)


@require_POST
def document_delete(request, pk, doc_pk):
    n = _get(request, pk)
    if not actions.can_review(request.user, n):
        raise PermissionDenied("Only the Partner / reviewer or a Partner / Manager can remove a document.")
    doc = get_object_or_404(NoticeDocument, pk=doc_pk, notice=n)
    name = doc.name
    doc.file.delete(save=False)
    doc.delete()
    actions.event(n, request.user, f"Document removed: {name}")
    audit.log(request.user, ActivityLog.Action.DELETE, model="NoticeDocument", note=f"{name} (notice #{n.pk})")
    messages.success(request, "Removed.")
    return redirect(n)
