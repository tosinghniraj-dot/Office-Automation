from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.billing import services
from apps.billing.forms import (BillingSettingsForm, BulkDraftForm, CancelForm, InvoiceForm, LineFormSet,
                                NewInvoiceForm, ReceiptForm, ServiceRateForm, TallyExportForm, TallySettingsForm)
from apps.billing.models import BillingSettings, Invoice, Receipt, ServiceRate, TallyExport, TallySettings, fy_of
from apps.clients.models import Client
from apps.compliance.models import Service
from apps.core import audit
from apps.core.models import ActivityLog, FirmProfile

AGE_HELP = "Age is counted in days from the invoice date; \"past due date\" uses the due date printed on the invoice."
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _need_editor(user):
    if not user.can_edit_masters:
        raise PermissionDenied("Billing is for the Partner and Managers.")


def _need_partner(user, what="do this"):
    if not user.is_partner:
        raise PermissionDenied(f"Only a Partner can {what}.")


def _fy_range(request):
    """(start, end, label) from ?from=&to= or the current financial year."""
    today = timezone.localdate()
    start_y = today.year if today.month >= 4 else today.year - 1
    start, end = date(start_y, 4, 1), date(start_y + 1, 3, 31)
    try:
        start = date.fromisoformat(request.GET["from"])
    except (KeyError, ValueError):
        pass
    try:
        end = date.fromisoformat(request.GET["to"])
    except (KeyError, ValueError):
        pass
    return start, end


# ── invoices ────────────────────────────────────────────────────────────────

def invoices(request):
    _need_editor(request.user)
    qs = Invoice.objects.select_related("client").prefetch_related("allocations__receipt")
    status = request.GET.get("status", "")
    if status in Invoice.Status.values:
        qs = qs.filter(status=status)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(client__name__icontains=q) | qs.filter(number__icontains=q)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    unbilled = services.unbilled_summary()
    clients = {c.pk: c for c in Client.objects.filter(pk__in=unbilled)}
    unbilled_rows = sorted(((clients[k], v) for k, v in unbilled.items() if k in clients), key=lambda x: -x[1])
    today = timezone.localdate()
    return render(request, "billing/invoices.html", {
        "page": page, "status": status, "q": q, "statuses": Invoice.Status.choices,
        "new_form": NewInvoiceForm(initial={"month": _last_month(today)}),
        "bulk_form": BulkDraftForm(initial={"month": _last_month(today)}),
        "drafts": Invoice.objects.filter(status=Invoice.Status.DRAFT).count(),
        "unbilled_rows": unbilled_rows[:10],
        "firm_registered": bool(FirmProfile.get().gstin),
    })


def _last_month(today):
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{y}-{m:02d}"


@require_POST
def invoice_new(request):
    _need_editor(request.user)
    form = NewInvoiceForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose the client and the month.")
        return redirect("billing:invoices")
    client, (y, m) = form.cleaned_data["client"], form.cleaned_data["month"]
    lines = [] if form.cleaned_data["blank"] else None
    if lines is None and not services.suggest_lines(client, y, m):
        lines = []
        messages.info(request, f"Nothing to propose for {client.name} for that month (billing basis: "
                               f"{client.get_billing_basis_display()}). Type the lines.")
    if lines == []:
        inv = Invoice(client=client, gst_registration=services.default_registration(client),
                      billing_month=f"{y}-{m:02d}", created_by=request.user)
        inv.fill_parties()
        inv.save()
    else:
        inv = services.create_draft(client, y, m, request.user)
    audit.log(request.user, ActivityLog.Action.CREATE, inv, note="Draft invoice")
    return redirect("billing:invoice", inv.pk)


@require_POST
def drafts_bulk(request):
    _need_editor(request.user)
    form = BulkDraftForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose the month.")
        return redirect("billing:invoices")
    y, m = form.cleaned_data["month"]
    created, existing = services.monthly_drafts(y, m, request.user)
    audit.log(request.user, ActivityLog.Action.CREATE, model="Invoice",
              note=f"Monthly drafts for {y}-{m:02d}: {len(created)} created")
    messages.success(request, f"{len(created)} draft invoice(s) made for {date(y, m, 1):%B %Y}"
                              + (f"; {existing} client(s) already had an invoice for the month." if existing else ".")
                              + " Check each draft, then issue it.")
    return redirect(f"{_url('billing:invoices')}?status=DRAFT")


def _url(name, *args):
    from django.urls import reverse

    return reverse(name, args=args)


def invoice(request, pk):
    _need_editor(request.user)
    inv = get_object_or_404(Invoice.objects.select_related("client", "gst_registration"), pk=pk)
    if not inv.is_draft:
        return render(request, "billing/invoice_view.html", _view_context(inv, request))
    form = InvoiceForm(request.POST or None, instance=inv)
    formset = LineFormSet(request.POST or None, instance=inv)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            inv = form.save(commit=False)
            inv.fill_parties()
            inv.save()
            formset.save()
            inv.recalculate()
            inv.save()
        if "issue" in request.POST:
            return _issue(request, inv)
        messages.success(request, "Draft saved.")
        return redirect("billing:invoice", inv.pk)
    inv.recalculate()  # show current totals
    return render(request, "billing/invoice_edit.html", {
        "inv": inv, "form": form, "formset": formset, "problems": services.issue_problems(inv),
        "words": services.amount_in_words(inv.total),
    })


def _view_context(inv, request):
    return {"inv": inv, "words": services.amount_in_words(inv.total), "cancel_form": CancelForm(),
            "allocations": inv.allocations.select_related("receipt").order_by("receipt__date")}


def _issue(request, inv):
    _need_partner(request.user, "issue an invoice")
    try:
        inv = services.issue(inv, request.user)
    except ValidationError as e:
        for msg in e.messages:
            messages.error(request, msg)
        return redirect("billing:invoice", inv.pk)
    audit.log(request.user, ActivityLog.Action.OTHER, inv, note=f"Invoice issued: ₹{inv.total}")
    messages.success(request, f"Invoice {inv.number} issued.")
    return redirect("billing:invoice", inv.pk)


@require_POST
def invoice_issue(request, pk):
    inv = get_object_or_404(Invoice, pk=pk)
    return _issue(request, inv)


@require_POST
def invoice_cancel(request, pk):
    _need_partner(request.user, "cancel an invoice")
    inv = get_object_or_404(Invoice, pk=pk)
    form = CancelForm(request.POST)
    try:
        services.cancel(inv, request.user, form.data.get("reason", ""))
    except ValidationError as e:
        for msg in e.messages:
            messages.error(request, msg)
        return redirect("billing:invoice", inv.pk)
    audit.log(request.user, ActivityLog.Action.OTHER, inv, note=f"Invoice cancelled: {inv.cancel_reason}")
    messages.success(request, f"Invoice {inv.number} cancelled. The number stays used, so the series has no gap.")
    return redirect("billing:invoice", inv.pk)


@require_POST
def invoice_delete(request, pk):
    _need_editor(request.user)
    inv = get_object_or_404(Invoice, pk=pk)
    if not inv.is_draft:
        raise PermissionDenied("An issued invoice is never deleted; cancel it instead.")
    audit.log(request.user, ActivityLog.Action.DELETE, inv, note="Draft invoice deleted")
    inv.delete()
    messages.success(request, "Draft deleted.")
    return redirect("billing:invoices")


def invoice_print(request, pk):
    _need_editor(request.user)
    inv = get_object_or_404(Invoice.objects.select_related("client"), pk=pk)
    return render(request, "billing/invoice_print.html", {
        "inv": inv, "firm": FirmProfile.get(), "cfg": BillingSettings.get(), "lines": inv.lines.all(),
        "tax_lines": inv.tax_lines(), "words": services.amount_in_words(inv.total),
    })


def register_xlsx(request):
    _need_editor(request.user)
    start, end = _fy_range(request)
    data = services.register(start, end)
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from apps.core.india import STATE_NAMES

    wb = Workbook()
    ws = wb.active
    ws.title = "Invoices"
    sheets = [(ws, ["Date", "Invoice no.", "Status", "Client", "GSTIN", "Place of supply", "Tax type", "Taxable value",
                    "IGST", "CGST", "SGST", "Reimbursements", "Round off", "Total", "Received", "Balance",
                    "Cancel reason"])]
    for i in data["all"]:
        ws.append([i.date, i.number, i.get_status_display(), i.recipient_name, i.recipient_gstin, i.place_of_supply_name,
                   i.get_tax_type_display(), i.taxable_value, i.igst, i.cgst, i.sgst, i.reimbursements, i.round_off,
                   i.total, i.received, i.balance, i.cancel_reason])

    def sheet(title, head, rows):
        s = wb.create_sheet(title)
        s.append(head)
        for r in rows:
            s.append(r)
        sheets.append((s, head))

    pos = lambda code: f"{code}-{STATE_NAMES.get(code, '')}"  # noqa: E731
    sheet("B2B", ["GSTIN of recipient", "Receiver name", "Invoice no.", "Invoice date", "Invoice value",
                  "Place of supply", "Reverse charge", "Rate", "Taxable value", "IGST", "CGST", "SGST"],
          [[i.recipient_gstin, i.recipient_name, i.number, i.date, i.total, pos(i.place_of_supply), "N", r, base,
            *(_split(i, base, r))] for i in data["b2b"] for r, base in _by_rate(i)])
    sheet("B2CL", ["Invoice no.", "Invoice date", "Invoice value", "Place of supply", "Rate", "Taxable value", "IGST"],
          [[i.number, i.date, i.total, pos(i.place_of_supply), r, base, _split(i, base, r)[0]]
           for i in data["b2cl"] for r, base in _by_rate(i)])
    sheet("B2CS", ["Type", "Place of supply", "Rate", "Taxable value", "IGST", "CGST", "SGST"],
          [[kind, pos(p), r, v["taxable"], v["igst"], v["cgst"], v["sgst"]] for (p, kind, r), v in data["b2cs"].items()])
    sheet("HSN-SAC", ["SAC", "UQC", "Quantity", "Rate", "Taxable value", "IGST", "CGST", "SGST"],
          [[s, "OTH", v["qty"], r, v["taxable"], v["igst"], v["cgst"], v["sgst"]] for (s, r), v in data["sac"].items()])
    d = data["docs"]
    sheet("Docs", ["Nature of document", "Sr. no. from", "Sr. no. to", "Total number", "Cancelled"],
          [["Invoices for outward supply", d["first"], d["last"], d["total"], d["cancelled"]]] if d else [])
    for s, head in sheets:
        for c in s[1]:
            c.font = Font(bold=True)
        for col in s.columns:
            s.column_dimensions[col[0].column_letter].width = max(12, min(40, max(len(str(c.value or "")) for c in col) + 2))
    resp = HttpResponse(content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="invoice-register-{start}-to-{end}.xlsx"'
    wb.save(resp)
    audit.log(request.user, ActivityLog.Action.OTHER, model="Invoice", note=f"Invoice register exported {start} to {end}")
    return resp


def _by_rate(inv):
    rates = {}
    for ln in inv.lines.all():
        if not ln.is_reimbursement:
            rates[ln.gst_rate] = rates.get(ln.gst_rate, Decimal("0")) + ln.amount
    return sorted(rates.items())


def _split(inv, base, rate):
    from apps.billing.models import money

    if inv.tax_type == Invoice.TaxType.INTER:
        return [money(base * rate / 100), Decimal("0"), Decimal("0")]
    half = money(base * rate / 200)
    return [Decimal("0"), half, half]


# ── receipts ────────────────────────────────────────────────────────────────

def receipts(request):
    _need_editor(request.user)
    qs = Receipt.objects.select_related("client").prefetch_related("allocations__invoice")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(client__name__icontains=q) | qs.filter(number__icontains=q)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "billing/receipts.html", {"page": page, "q": q, "cancel_form": CancelForm()})


def receipt_new(request):
    _need_editor(request.user)
    client = None
    cid = request.POST.get("client") or request.GET.get("client")
    if cid and str(cid).isdigit():
        client = Client.objects.filter(pk=cid).first()
    form = ReceiptForm(request.POST or None, initial={"client": client, "date": timezone.localdate()})
    open_invs = services.open_invoices(client) if client else []
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        allocations = {}
        try:
            for inv in open_invs:
                raw = (request.POST.get(f"alloc_{inv.pk}") or "").strip()
                if raw:
                    allocations[inv.pk] = Decimal(raw)
        except InvalidOperation:
            form.add_error(None, "An allocation is not a number.")
        if not form.errors:
            try:
                r = services.record_receipt(d["client"], request.user, d["amount"], d["tds"], d["date"], d["mode"],
                                            d["reference"], d["notes"], allocations or None)
            except ValidationError as e:
                form.add_error(None, " ".join(e.messages))
            else:
                audit.log(request.user, ActivityLog.Action.CREATE, r,
                          note=f"Receipt ₹{r.amount} + TDS ₹{r.tds}; on account ₹{r.on_account}")
                messages.success(request, f"Receipt {r.number} recorded."
                                 + (f" ₹{r.on_account} kept on account." if r.on_account > 0 else ""))
                return redirect("billing:receipts")
    alloc_values = {i.pk: request.POST.get(f"alloc_{i.pk}", "") for i in open_invs}
    return render(request, "billing/receipt_form.html", {"form": form, "client": client, "open_invs": open_invs,
                                                         "alloc_values": alloc_values})


@require_POST
def receipt_cancel(request, pk):
    _need_partner(request.user, "cancel a receipt")
    r = get_object_or_404(Receipt, pk=pk)
    try:
        services.cancel_receipt(r, request.POST.get("reason", ""))
    except ValidationError as e:
        messages.error(request, " ".join(e.messages))
    else:
        audit.log(request.user, ActivityLog.Action.OTHER, r, note=f"Receipt cancelled: {r.cancel_reason}")
        messages.success(request, f"Receipt {r.number} cancelled; its invoices are open again.")
    return redirect("billing:receipts")


@require_POST
def apply_on_account(request, client_pk):
    _need_editor(request.user)
    client = get_object_or_404(Client, pk=client_pk)
    done = services.apply_on_account(client)
    audit.log(request.user, ActivityLog.Action.OTHER, client, note=f"Money on account allocated: ₹{done}")
    messages.success(request, f"₹{done} on account allocated to open invoices of {client.name}.")
    return redirect("billing:outstanding")


# ── reports ─────────────────────────────────────────────────────────────────

def outstanding(request):
    _need_editor(request.user)
    today = timezone.localdate()
    rows, totals = services.outstanding(today)
    buckets = [b[2] for b in services.AGE_BUCKETS]
    if request.GET.get("format") == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = "Outstanding"
        ws.append([f"Outstanding fees as on {today:%d-%m-%Y} (age = days since invoice date)"])
        ws["A1"].font = Font(bold=True, size=13)
        head = ["Client", *buckets, "Total due", "Past due date", "On account", "Net due"]
        ws.append(head)
        for c in ws[2]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([r["client"].name, *r["bucket_list"], r["total"], r["overdue"], r["on_account"], r["net"]])
        ws.append(["Total", *totals["bucket_list"], totals["total"], totals["overdue"], totals["on_account"], totals["net"]])
        s = wb.create_sheet("Invoices")
        s.append(["Client", "Invoice no.", "Date", "Due date", "Days", "Total", "Received", "Balance"])
        for c in s[1]:
            c.font = Font(bold=True)
        for r in rows:
            for i in r["invoices"]:
                s.append([r["client"].name, i.number, i.date, i.due_date, (today - i.date).days, i.total, i.received,
                          i.balance])
        for sheet in wb.worksheets:
            sheet.column_dimensions["A"].width = 36
        resp = HttpResponse(content_type=XLSX)
        resp["Content-Disposition"] = f'attachment; filename="outstanding-{today}.xlsx"'
        wb.save(resp)
        return resp
    return render(request, "billing/outstanding.html", {"rows": rows, "totals": totals, "buckets": buckets,
                                                        "today": today, "age_help": AGE_HELP})


def profitability(request):
    _need_partner(request.user, "see client profitability")
    start, end = _fy_range(request)
    rows, totals = services.profitability(start, end)
    uncosted = sum(r["uncosted"] for r in rows)
    return render(request, "billing/profitability.html", {"rows": rows, "totals": totals, "start": start, "end": end,
                                                          "uncosted": round(uncosted / 60, 1), "fy": fy_of(start)})


def billing_settings(request):
    _need_partner(request.user, "change the billing settings")
    cfg = BillingSettings.get()
    form = BillingSettingsForm(request.POST or None, instance=cfg)
    svc = list(Service.objects.filter(is_active=True).order_by("category", "sort_order", "name"))
    rate_forms = []
    for s in svc:
        inst = ServiceRate.objects.filter(service=s).first() or ServiceRate(service=s)
        f = ServiceRateForm(request.POST or None, instance=inst, prefix=f"s{s.pk}")
        rate_forms.append((s, f, services.SAC_BY_CATEGORY.get(s.category, cfg.default_sac)))
    if request.method == "POST" and form.is_valid() and all(f.is_valid() for _, f, _ in rate_forms):
        changes = audit.form_changes(form)
        form.save()
        for s, f, _ in rate_forms:
            if f.has_changed():
                obj = f.save(commit=False)
                obj.service = s
                obj.save()
                changes[f"rate:{s.name}"] = [str(f.initial), f"{obj.sac} / {obj.fee}"]
        audit.log(request.user, ActivityLog.Action.UPDATE, cfg, changes)
        messages.success(request, "Billing settings saved.")
        return redirect("billing:settings")
    example = cfg.number_for(fy_of(timezone.localdate()), 1)
    return render(request, "billing/settings.html", {"form": form, "rate_forms": rate_forms, "example": example,
                                                     "firm": FirmProfile.get()})


# ── Tally ───────────────────────────────────────────────────────────────────

def tally(request):
    _need_editor(request.user)
    start, end = _fy_range(request)
    form = TallyExportForm(request.POST or None, initial={"date_from": start, "date_to": end})
    if request.method == "POST" and form.is_valid():
        from apps.billing import tally as tx

        d = form.cleaned_data
        what, label = d["what"], dict(TallyExportForm.WHAT)[d["what"]]
        stamp = f"{d['date_from']:%Y%m%d}-{d['date_to']:%Y%m%d}"
        if what == "ledgers":
            ids = set(Invoice.objects.filter(date__gte=d["date_from"], date__lte=d["date_to"])
                      .exclude(status=Invoice.Status.DRAFT).values_list("client_id", flat=True))
            ids |= set(Receipt.objects.filter(date__gte=d["date_from"], date__lte=d["date_to"])
                       .values_list("client_id", flat=True))
            clients = Client.objects.filter(pk__in=ids).prefetch_related("gst_registrations").order_by("name")
            data, n = tx.ledgers_xml(clients, include_firm=d["firm_ledgers"])
            TallyExport.objects.create(user=request.user, date_from=d["date_from"], date_to=d["date_to"], what=label,
                                       ledgers=n)
            audit.log(request.user, ActivityLog.Action.OTHER, None, model="Tally export",
                      note=f"Tally ledgers exported: {n}")
            return _xml(data, f"tally-ledgers-{stamp}.xml")
        invoices, receipts, _hand, _rc = tx.select(d["date_from"], d["date_to"], d["include_earlier"])
        if what == "invoices":
            receipts = []
        elif what == "receipts":
            invoices = []
        if not invoices and not receipts:
            messages.info(request, "Nothing to export for these dates" + ("" if d["include_earlier"] else
                                   " that has not gone to Tally already") + ".")
            return redirect(request.path + f"?from={d['date_from']}&to={d['date_to']}")
        data = tx.vouchers_xml(invoices, receipts)
        problems = tx.check_balanced(data)
        if problems:  # never hand out a file Tally would reject or post wrongly
            messages.error(request, "Export stopped — " + "; ".join(problems[:5]))
            return redirect("billing:tally")
        with transaction.atomic():
            tx.mark_exported(invoices, receipts)
            TallyExport.objects.create(user=request.user, date_from=d["date_from"], date_to=d["date_to"], what=label,
                                       invoices=len(invoices), receipts=len(receipts),
                                       included_earlier=d["include_earlier"])
            audit.log(request.user, ActivityLog.Action.OTHER, None, model="Tally export",
                      note=f"Tally vouchers exported {d['date_from']:%d-%m-%Y} to {d['date_to']:%d-%m-%Y}: "
                           f"{len(invoices)} invoices, {len(receipts)} receipts")
        return _xml(data, f"tally-vouchers-{stamp}.xml")
    from apps.billing import tally as tx

    pending_inv, pending_rec, cancel_by_hand, receipts_cancelled = tx.select(start, end)
    return render(request, "billing/tally.html", {
        "form": form, "tab": "tally", "ts": TallySettings.get(), "exports": TallyExport.objects.select_related("user")[:20],
        "pending_inv": len(pending_inv), "pending_rec": len(pending_rec), "cancel_by_hand": cancel_by_hand,
        "receipts_cancelled": receipts_cancelled, "start": start, "end": end,
    })


def _xml(data, name):
    resp = HttpResponse(data, content_type="application/xml; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


def tally_settings(request):
    _need_partner(request.user, "change the Tally settings")
    ts = TallySettings.get()
    form = TallySettingsForm(request.POST or None, instance=ts)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.log(request.user, ActivityLog.Action.UPDATE, ts, changes={k: form.cleaned_data[k] for k in form.changed_data})
        messages.success(request, "Tally settings saved.")
        return redirect("billing:tally")
    return render(request, "billing/tally_settings.html", {"form": form, "tab": "tally"})
