import io

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core import audit
from apps.core.models import ActivityLog
from apps.history import importer
from apps.history.forms import UploadForm
from apps.history.models import HistoryRecord, ImportBatch

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _need_editor(user):
    if not user.can_edit_masters:
        raise PermissionDenied("Work history is for the Partner and Managers; staff see it on the client page.")


def _need_partner(user):
    if not user.is_partner:
        raise PermissionDenied("Only a Partner can import or remove work history.")


def _filtered(request):
    qs = HistoryRecord.objects.select_related("client", "service", "staff", "batch")
    f = {k: request.GET.get(k, "").strip() for k in ("q", "client", "year", "staff", "batch", "unmatched")}
    if f["q"]:
        q = f["q"]
        qs = qs.filter(Q(client_name__icontains=q) | Q(file_no__iexact=q) | Q(work__icontains=q)
                       | Q(period__icontains=q) | Q(arn__icontains=q) | Q(remarks__icontains=q)
                       | Q(staff_name__icontains=q))
    if f["client"].isdigit():
        qs = qs.filter(client_id=int(f["client"]))
    if f["year"].isdigit() and len(f["year"]) == 4:  # financial year starting in that year, by completion date
        y = int(f["year"])
        qs = qs.filter(Q(completed_on__gte=f"{y}-04-01", completed_on__lte=f"{y + 1}-03-31")
                       | Q(completed_on__isnull=True, due_date__gte=f"{y}-04-01", due_date__lte=f"{y + 1}-03-31"))
    if f["staff"]:
        qs = qs.filter(Q(staff_name__icontains=f["staff"]) | Q(staff__username__iexact=f["staff"]))
    if f["batch"].isdigit():
        qs = qs.filter(batch_id=int(f["batch"]))
    if f["unmatched"]:
        qs = qs.filter(client__isnull=True)
    return qs, f


def records(request):
    _need_editor(request.user)
    qs, f = _filtered(request)
    page = Paginator(qs, 100).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "history/list.html", {
        "page": page, "f": f, "total": HistoryRecord.objects.count(), "query": query.urlencode(),
        "unmatched": HistoryRecord.objects.filter(client__isnull=True).count(),
    })


def export_xlsx(request):
    _need_editor(request.user)
    from openpyxl import Workbook
    from openpyxl.styles import Font

    qs, _ = _filtered(request)
    wb = Workbook()
    ws = wb.active
    ws.title = "Work history"
    ws.append(["File No.", "Client", "Work", "Service (matched)", "Period", "Due date", "Completed on", "On time",
               "Status", "Done by", "ARN / ack.", "Hours", "Remarks", "Imported from"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in qs[:100000]:
        ws.append([r.file_no, r.client.name if r.client else r.client_name, r.work, r.service.name if r.service else "",
                   r.period, r.due_date, r.completed_on, {True: "Yes", False: "Late", None: ""}[r.on_time], r.status,
                   r.staff.full_name if r.staff else r.staff_name, r.arn, r.hours, r.remarks, r.batch.file_name])
    for col in "FG":
        for cell in ws[col][1:]:
            cell.number_format = "DD-MM-YYYY"
    for letter, width in zip("ABCDEFGHIJKLMN", (9, 34, 30, 24, 14, 12, 13, 8, 12, 18, 20, 7, 30, 24)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type=XLSX)
    resp["Content-Disposition"] = 'attachment; filename="work-history.xlsx"'
    return resp


def import_file(request):
    _need_partner(request.user)
    ctx = {"fields": importer.FIELDS, "form": UploadForm()}
    if request.method == "POST" and "file" in request.FILES:
        form = UploadForm(request.POST, request.FILES)
        ctx["form"] = form
        if form.is_valid():
            up = form.cleaned_data["file"]
            try:
                token, headers, rows = importer.stash(up.read(), up.name, request.user)
            except importer.HistoryImportError as e:
                form.add_error("file", str(e))
                return render(request, "history/import.html", ctx)
            mapping = importer.suggest_mapping(headers)
            source = form.cleaned_data["source"]
            return _preview(request, ctx, token, headers, rows, mapping, source)
    elif request.method == "POST" and request.POST.get("token"):
        token, source = request.POST["token"], request.POST.get("source", "MyTask")[:40]
        try:
            _p, headers, rows = importer.load(token, request.user)
        except importer.HistoryImportError as e:
            messages.error(request, str(e))
            return redirect("history:import")
        mapping = importer.clean_mapping(request.POST, headers)
        if request.POST.get("step") == "commit" and not importer.mapping_errors(mapping):
            try:
                batch = importer.commit(token, mapping, request.user, source)
            except importer.HistoryImportError as e:
                messages.error(request, str(e))
            else:
                audit.log(request.user, ActivityLog.Action.IMPORT, batch, note=(
                    f"Work history: {batch.rows_imported} records imported from {batch.file_name}; "
                    f"{batch.rows_duplicate} duplicates skipped; {batch.rows_unmatched} without a client"))
                messages.success(request, f"{batch.rows_imported} records imported. {batch.rows_unmatched} could not "
                                          f"be matched to a client — they are kept and can be linked later.")
                return redirect(f"{_list_url()}?batch={batch.pk}")
        return _preview(request, ctx, token, headers, rows, mapping, source)
    return render(request, "history/import.html", ctx)


def _list_url():
    from django.urls import reverse

    return reverse("history:list")


def _preview(request, ctx, token, headers, rows, mapping, source):
    errors = importer.mapping_errors(mapping)
    parsed = [] if errors else importer.build(rows, mapping)
    by_col = {i: k for k, i in mapping.items()}
    ctx.update(token=token, headers=list(enumerate(headers)), mapping=mapping, by_col=by_col, source=source,
               mapping_errors=errors, rows_count=len(rows),
               sample=[[importer._text(c) for c in r] for _n, r in rows[:5]],
               summary=importer.summary(parsed) if parsed else None,
               problems=[p for p in parsed if p["error"]][:200],
               preview=[p for p in parsed if p["rec"] and not p["duplicate"]][:30],
               unmatched_rows=[p for p in parsed if p["rec"] and not p["duplicate"] and not p["client"]][:50],
               field_rows=[(k, label, req, mapping.get(k)) for k, label, req, _n in importer.FIELDS])
    return render(request, "history/import.html", ctx)


def batches(request):
    _need_editor(request.user)
    return render(request, "history/batches.html", {"batches": ImportBatch.objects.select_related("imported_by")})


@require_POST
def batch_delete(request, pk):
    _need_partner(request.user)
    batch = get_object_or_404(ImportBatch, pk=pk)
    n = batch.records.count()
    audit.log(request.user, ActivityLog.Action.DELETE, batch, note=f"Work history batch removed: {n} records")
    batch.delete()
    messages.success(request, f"Batch removed with its {n} records.")
    return redirect("history:batches")


@require_POST
def relink(request):
    _need_partner(request.user)
    n = importer.relink(request.user)
    if n:
        audit.log(request.user, ActivityLog.Action.UPDATE, None, model="History record",
                  note=f"Work history: {n} records linked to clients")
    messages.success(request, f"{n} records linked to clients." if n else "No further records could be matched.")
    return redirect("history:batches")
