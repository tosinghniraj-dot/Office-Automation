import calendar as pycal
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone

from apps.accounts.models import User
from apps.clients.models import Client
from apps.compliance.engine import due_items, suggested_service_codes
from apps.compliance.forms import ClientServiceForm, OverrideForm, ServiceForm, SuggestServicesForm
from apps.compliance.models import ClientService, DueDateOverride, Service
from apps.core import audit
from apps.core.india import fy_start_year
from apps.core.models import ActivityLog
from apps.core.permissions import MasterEditorRequired
from apps.core.views_base import AuditCreateView, AuditDeleteView, AuditUpdateView

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ── Service catalogue ────────────────────────────────────────────────────────

def service_list(request):
    services = Service.objects.annotate(
        n_clients=Count("client_services__client", distinct=True,
                        filter=Q(client_services__effective_to__isnull=True)),
    )
    show = request.GET.get("show", "active")
    if show == "active":
        services = services.filter(is_active=True)
    groups = {}
    for s in services:
        groups.setdefault(s.get_category_display(), []).append(s)
    return render(request, "compliance/service_list.html", {"groups": groups, "show": show,
                                                             "total": services.count()})


class ServiceCreate(MasterEditorRequired, AuditCreateView):
    model = Service
    form_class = ServiceForm
    template_name = "compliance/service_form.html"
    success_url = reverse_lazy("compliance:services")
    success_message = "Service {obj} added to the catalogue."


class ServiceUpdate(MasterEditorRequired, AuditUpdateView):
    model = Service
    form_class = ServiceForm
    template_name = "compliance/service_form.html"
    success_url = reverse_lazy("compliance:services")
    success_message = "Service {obj} saved. Due dates everywhere now follow the new rule."


class ServiceDelete(MasterEditorRequired, AuditDeleteView):
    model = Service
    success_url = reverse_lazy("compliance:services")
    success_message = "Service {obj} deleted."

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, "Clients use this service, so it cannot be deleted. Untick 'Active' instead.")
            return redirect("compliance:service_update", pk=self.kwargs["pk"])


# ── Services of a client ─────────────────────────────────────────────────────

class ClientServiceMixin(MasterEditorRequired):
    model = ClientService
    form_class = ClientServiceForm
    template_name = "clients/child_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.client = get_object_or_404(Client, pk=kwargs["client_pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return ClientService.objects.filter(client=self.client)

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        if self.form_class is ClientServiceForm:
            kw["client"] = self.client
        return kw

    def get_success_url(self):
        return reverse("clients:detail", args=[self.client.pk]) + "?tab=services"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(client=self.client, title=self.title, back=self.get_success_url())
        return ctx


class ClientServiceCreate(ClientServiceMixin, AuditCreateView):
    title = "Add service"
    success_message = "Service {obj} added."

    def get_initial(self):
        return {"effective_from": date(fy_start_year(timezone.localdate()), 4, 1), "service": self.request.GET.get("service")}


class ClientServiceUpdate(ClientServiceMixin, AuditUpdateView):
    title = "Edit service"
    success_message = "Service {obj} saved."


class ClientServiceDelete(ClientServiceMixin, AuditDeleteView):
    title = "Remove service"
    form_class = forms.Form
    success_message = "Service {obj} removed."

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["warning"] = "To stop a service that the office handled earlier, set an end date instead, so the history stays."
        return ctx


def suggest_services(request, client_pk):
    client = get_object_or_404(Client, pk=client_pk)
    if not request.user.can_edit_masters:
        messages.error(request, "Only a Partner or Manager can set up services.")
        return redirect("clients:detail", pk=client.pk)
    by_code = {s.code: s for s in Service.objects.filter(is_active=True)}
    existing = {(cs.service_id, cs.gst_registration_id) for cs in client.services.all()}
    options = []
    for code, reg in suggested_service_codes(client):
        svc = by_code.get(code)
        if svc and (svc.pk, reg.pk if reg else None) not in existing:
            options.append({"key": f"{svc.pk}-{reg.pk if reg else 0}", "service": svc, "reg": reg})
    form = SuggestServicesForm(request.POST or None, initial={
        "effective_from": date(fy_start_year(timezone.localdate()), 4, 1),
        "assigned_to": client.manager_id,
    })
    if request.method == "POST" and form.is_valid():
        chosen = set(request.POST.getlist("pick"))
        made = 0
        with transaction.atomic():
            for opt in options:
                if opt["key"] not in chosen:
                    continue
                cs = ClientService(client=client, service=opt["service"], gst_registration=opt["reg"],
                                   assigned_to=form.cleaned_data["assigned_to"], reviewer=form.cleaned_data["reviewer"],
                                   effective_from=form.cleaned_data["effective_from"])
                cs.full_clean()
                cs.save()
                audit.log(request.user, ActivityLog.Action.CREATE, cs, note=f"Suggested service for {client}")
                made += 1
        messages.success(request, f"{made} service{'s' if made != 1 else ''} set up for {client.name}.")
        return redirect(reverse("clients:detail", args=[client.pk]) + "?tab=services")
    return render(request, "compliance/suggest_services.html", {"client": client, "options": options, "form": form})


# ── Compliance calendar ──────────────────────────────────────────────────────

def _calendar_items(request):
    today = timezone.localdate()
    try:
        y, m = (int(x) for x in request.GET.get("month", f"{today:%Y-%m}").split("-"))
        first = date(y, m, 1)
    except (ValueError, TypeError):
        first = today.replace(day=1)
    view = request.GET.get("view", "month")
    if view == "week":
        start, end = today, today + timedelta(days=6)
    else:
        start, end = first, date(first.year, first.month, pycal.monthrange(first.year, first.month)[1])

    qs = ClientService.objects.filter(client__status=Client.Status.ACTIVE).select_related(
        "client", "service", "gst_registration", "assigned_to", "reviewer")
    f = {k: request.GET.get(k, "") for k in ("category", "staff", "q", "statutory")}
    if f["category"]:
        qs = qs.filter(service__category=f["category"])
    if f["staff"] == "me":
        qs = qs.filter(Q(assigned_to=request.user) | Q(reviewer=request.user))
    elif f["staff"]:
        qs = qs.filter(assigned_to_id=f["staff"])
    if f["q"]:
        qs = qs.filter(Q(client__name__icontains=f["q"]) | Q(client__file_no__iexact=f["q"]))
    if f["statutory"] == "1":
        qs = qs.filter(service__is_statutory=True)
    items = due_items(qs, start, end)
    return items, start, end, first, view, f, today


def compliance_calendar(request):
    items, start, end, first, view, f, today = _calendar_items(request)
    days = {}
    for it in items:
        days.setdefault(it.due_date, []).append(it)
    prev_m = (first - timedelta(days=1)).replace(day=1)
    next_m = (first + timedelta(days=32)).replace(day=1)
    by_service = {}
    for it in items:
        by_service[it.service.name] = by_service.get(it.service.name, 0) + 1
    return render(request, "compliance/calendar.html", {
        "days": sorted(days.items()), "count": len(items), "start": start, "end": end, "first": first,
        "view": view, "f": f, "today": today, "prev_m": prev_m, "next_m": next_m,
        "categories": Service.Category.choices, "staff": User.objects.filter(is_active=True),
        "by_service": sorted(by_service.items(), key=lambda kv: -kv[1])[:8],
        "n_clients": len({it.client.pk for it in items}),
        "n_unassigned": sum(1 for it in items if not it.client_service.assigned_to_id),
    })


def calendar_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    items, start, end, *_ = _calendar_items(request)
    wb = Workbook()
    ws = wb.active
    ws.title = "Due dates"
    ws.append([f"Compliance calendar {start:%d-%m-%Y} to {end:%d-%m-%Y}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    head = ["Due date", "Client", "File No", "GSTIN", "Service", "Form", "Period", "Assigned to", "Reviewer",
            "Statutory date", "Extension reference"]
    ws.append(head)
    for c in ws[3]:
        c.font = Font(bold=True)
    for it in items:
        cs = it.client_service
        ws.append([it.due_date, it.client.name, it.client.file_no,
                   cs.gst_registration.gstin if cs.gst_registration else "", it.service.name, it.service.form_name,
                   it.period.label, str(cs.assigned_to or ""), str(cs.reviewer or ""), it.statutory_date,
                   it.extension.reference if it.extension else ""])
    for row in ws.iter_rows(min_row=4):
        for idx in (0, 9):
            row[idx].number_format = "DD-MM-YYYY"
    for col, width in zip("ABCDEFGHIJK", [12, 36, 9, 18, 34, 14, 26, 18, 18, 13, 34]):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A4"
    resp = HttpResponse(content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="Compliance_Calendar_{start:%Y-%m-%d}.xlsx"'
    wb.save(resp)
    return resp


# ── Due date extensions ──────────────────────────────────────────────────────

def override_list(request):
    return render(request, "compliance/override_list.html", {
        "overrides": DueDateOverride.objects.select_related("service", "created_by"),
    })


class OverrideCreate(MasterEditorRequired, AuditCreateView):
    model = DueDateOverride
    form_class = OverrideForm
    template_name = "compliance/override_form.html"
    success_url = reverse_lazy("compliance:overrides")
    success_message = "Extension recorded: {obj}."

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        try:
            return super().form_valid(form)
        except IntegrityError:
            form.add_error("period_key", "An extension for this service, period and state already exists — edit that one.")
            return self.form_invalid(form)


class OverrideUpdate(MasterEditorRequired, AuditUpdateView):
    model = DueDateOverride
    form_class = OverrideForm
    template_name = "compliance/override_form.html"
    success_url = reverse_lazy("compliance:overrides")
    success_message = "Extension saved: {obj}."


class OverrideDelete(MasterEditorRequired, AuditDeleteView):
    model = DueDateOverride
    success_url = reverse_lazy("compliance:overrides")
    success_message = "Extension {obj} removed; the statutory due date applies again."
