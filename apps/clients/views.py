from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.generic import DetailView

from apps.accounts.models import User
from apps.clients.forms import ClientForm, ClientImportForm, ContactForm, CustomFieldForm, DSCForm, GSTRegistrationForm
from apps.clients.importer import import_clients, template_workbook
from apps.clients.models import (
    Client, ClientContact, ClientGroup, Constitution, CustomField, DigitalSignature, GSTRegistration,
)
from apps.core import audit
from apps.core.models import ActivityLog
from apps.core.permissions import MasterEditorRequired
from apps.core.views_base import AuditCreateView, AuditDeleteView, AuditUpdateView

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def filtered_clients(params):
    qs = Client.objects.select_related("group", "manager", "partner_in_charge").annotate(
        n_gstins=Count("gst_registrations", filter=Q(gst_registrations__is_active=True), distinct=True),
        n_services=Count("services", filter=Q(services__effective_to__isnull=True), distinct=True),
    )
    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(trade_name__icontains=q) | Q(file_no__iexact=q) | Q(pan__iexact=q)
            | Q(gst_registrations__gstin__iexact=q) | Q(group__name__icontains=q)
        ).distinct()
    status = params.get("status", "ACTIVE")
    if status:
        qs = qs.filter(status=status)
    for f in ("constitution", "group", "manager"):
        if params.get(f):
            qs = qs.filter(**{f: params[f]})
    return qs.order_by("name")


def client_list(request):
    qs = filtered_clients(request.GET)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "clients/client_list.html", {
        "page": page,
        "clients": page.object_list,
        "total": qs.count(),
        "statuses": Client.Status.choices,
        "constitutions": Constitution.choices,
        "groups": ClientGroup.objects.all(),
        "managers": User.objects.filter(managed_clients__isnull=False).distinct(),
        "f": {k: request.GET.get(k, "ACTIVE" if k == "status" else "") for k in
              ("q", "status", "constitution", "group", "manager")},
    })


def client_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    qs = filtered_clients(request.GET).prefetch_related("gst_registrations")
    wb = Workbook()
    ws = wb.active
    ws.title = "Clients"
    head = ["File No", "Client Name", "Trade Name", "Constitution", "Status", "Group", "PAN", "GSTIN(s)", "TAN",
            "CIN / LLPIN", "City", "State", "Email", "Mobile", "Manager", "Tax Audit", "Active services"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for c in qs:
        ws.append([
            c.file_no, c.name, c.trade_name, c.get_constitution_display(), c.get_status_display(),
            c.group.name if c.group else "", c.pan,
            ", ".join(r.gstin for r in c.gst_registrations.all() if r.is_active), c.tan, c.cin or c.llpin,
            c.city, c.get_state_display(), c.email, c.mobile, str(c.manager or ""),
            "Yes" if c.tax_audit_applicable else "No", c.n_services,
        ])
    for col, width in zip("ABCDEFGHIJKLMNOPQ", [9, 36, 24, 22, 10, 18, 12, 34, 12, 23, 14, 18, 26, 12, 18, 9, 9]):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "C2"
    audit.log(request.user, ActivityLog.Action.OTHER, None, model="Client", note=f"Exported {qs.count()} clients to Excel")
    resp = HttpResponse(content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="Clients_{timezone.localdate():%Y-%m-%d}.xlsx"'
    wb.save(resp)
    return resp


def _client_notices(user, client):
    from apps.notices.actions import visible_to

    return list(visible_to(user, client.notices.select_related("assigned_to")).order_by("-received_on")[:50])


class ClientDetail(DetailView):
    model = Client
    template_name = "clients/client_detail.html"
    context_object_name = "client"

    def get_queryset(self):
        return Client.objects.select_related("group", "manager", "partner_in_charge", "created_by")

    def get_context_data(self, **kw):
        from apps.compliance.engine import due_items

        ctx = super().get_context_data(**kw)
        c = self.object
        today = timezone.localdate()
        services = c.services.select_related("service", "gst_registration", "assigned_to", "reviewer")
        ctx.update(
            registrations=c.gst_registrations.all(),
            contacts=c.contacts.all(),
            dscs=c.dscs.all(),
            services=services,
            upcoming=due_items([s for s in services if s.is_current], today - timedelta(days=7), today + timedelta(days=60))[:15],
            activity=ActivityLog.objects.filter(
                Q(model="Client", object_id=str(c.pk)) | Q(object_repr__contains=f"({c.file_no})")
            )[:10],
            tab=self.request.GET.get("tab", "overview"),
            notices=_client_notices(self.request.user, c),
            today=today,
            custom_values=[(cf.label, cf.display((c.custom_data or {}).get(cf.key)))
                           for cf in CustomField.objects.filter(is_active=True)],
            tasks=c.tasks.select_related("service", "assigned_to").order_by("-due_date")[:25],
            inout=c.inout.select_related("document_type", "recorded_by")[:15],
        )
        ctx["portal_logins"] = c.credentials.count()
        ctx["history"] = c.history.select_related("staff")[:25]
        ctx["history_count"] = c.history.count()
        if self.request.user.can_edit_masters:
            from apps.billing.services import client_balance

            due, on_account = client_balance(c)
            ctx.update(fees_due=due, fees_on_account=on_account,
                       recent_invoices=c.invoices.exclude(status="DRAFT").order_by("-date", "-seq")[:5])
        return ctx


class ClientCreate(MasterEditorRequired, AuditCreateView):
    model = Client
    form_class = ClientForm
    template_name = "clients/client_form.html"
    success_message = "Client {obj} added. Next: add GSTINs and the services the office handles."

    def get_initial(self):
        return {"onboarded_on": timezone.localdate(), "partner_in_charge": self.request.user if self.request.user.is_partner else None}

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)


class ClientUpdate(MasterEditorRequired, AuditUpdateView):
    model = Client
    form_class = ClientForm
    template_name = "clients/client_form.html"
    success_message = "Client {obj} saved."


class ClientDelete(MasterEditorRequired, AuditDeleteView):
    model = Client
    success_message = "Client {obj} deleted."

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_partner:
            messages.error(request, "Only a Partner can delete a client. Mark the client Inactive instead.")
            return redirect("clients:detail", pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        return reverse("clients:list")

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["warning"] = ("All GSTINs, contacts, DSC records and services of this client will also be deleted. "
                          "If the client has only left the office, mark it Inactive instead — that keeps the history.")
        return ctx


# ── Child records (GSTIN, contact, DSC) ─────────────────────────────────────

class ClientChildMixin(MasterEditorRequired):
    tab = "overview"
    template_name = "clients/child_form.html"
    title = ""

    def dispatch(self, request, *args, **kwargs):
        self.client = get_object_or_404(Client, pk=kwargs["client_pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return self.model.objects.filter(client=self.client)

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.instance.client = self.client
        return form

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(client=self.client, title=self.title, back=self.get_success_url())
        return ctx

    def get_success_url(self):
        return reverse("clients:detail", args=[self.client.pk]) + f"?tab={self.tab}"


def _child_views(model, form, tab, noun):
    class Create(ClientChildMixin, AuditCreateView):
        pass

    class Update(ClientChildMixin, AuditUpdateView):
        pass

    class Delete(ClientChildMixin, AuditDeleteView):
        def form_valid(self, f):
            try:
                return super().form_valid(f)
            except ProtectedError:
                messages.error(self.request, f"This {noun} is in use and cannot be deleted.")
                return redirect(self.get_success_url())

    for cls, verb in ((Create, "Add"), (Update, "Edit"), (Delete, "Delete")):
        cls.model, cls.tab, cls.title = model, tab, f"{verb} {noun}"
        if cls is not Delete:
            cls.form_class = form
        cls.success_message = f"{noun[0].upper() + noun[1:]} {{obj}} " + {"Add": "added.", "Edit": "saved.", "Delete": "deleted."}[verb]
    return Create.as_view(), Update.as_view(), Delete.as_view()


gst_create, gst_update, gst_delete = _child_views(GSTRegistration, GSTRegistrationForm, "gst", "GST registration")
contact_create, contact_update, contact_delete = _child_views(ClientContact, ContactForm, "contacts", "contact")
dsc_create, dsc_update, dsc_delete = _child_views(DigitalSignature, DSCForm, "dsc", "digital signature")


# ── DSC register (all clients) ──────────────────────────────────────────────

def dsc_register(request):
    today = timezone.localdate()
    show = request.GET.get("show", "attention")
    qs = DigitalSignature.objects.select_related("client").filter(client__status=Client.Status.ACTIVE)
    counts = {
        "expired": qs.filter(valid_until__lt=today).count(),
        "soon": qs.filter(valid_until__gte=today, valid_until__lte=today + timedelta(days=30)).count(),
        "all": qs.count(),
    }
    if show == "attention":
        qs = qs.filter(valid_until__lte=today + timedelta(days=30))
    elif show == "expired":
        qs = qs.filter(valid_until__lt=today)
    return render(request, "clients/dsc_register.html", {"dscs": qs.order_by("valid_until"), "show": show, "counts": counts})


# ── Import ───────────────────────────────────────────────────────────────────

def client_import(request):
    if not request.user.can_edit_masters:
        messages.error(request, "Only a Partner or Manager can import clients.")
        return redirect("clients:list")
    result = None
    form = ClientImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        check_only = form.cleaned_data["check_only"]
        try:
            result = import_clients(form.cleaned_data["file"], request.user, check_only=check_only)
        except ValueError as exc:
            form.add_error("file", str(exc))
        except Exception:  # unreadable file
            form.add_error("file", "The file could not be read. Save it as .xlsx or .csv using the template and try again.")
        else:
            if result.saved:
                audit.log(request.user, ActivityLog.Action.IMPORT, None, model="Client",
                          note=f"Imported {len(result.created)} clients from {form.cleaned_data['file'].name}; "
                               f"{len(result.errors)} rows with errors, {len(result.skipped)} skipped")
                messages.success(request, f"{len(result.created)} clients imported.")
    return render(request, "clients/client_import.html", {"form": form, "result": result})


def import_template(request):
    resp = HttpResponse(content_type=XLSX)
    resp["Content-Disposition"] = 'attachment; filename="Client_Import_Template.xlsx"'
    template_workbook().save(resp)
    return resp


# ── Custom client fields (data, not code) ────────────────────────────────────

def custom_field_list(request):
    return render(request, "clients/custom_fields.html", {"fields": CustomField.objects.all()})


class CustomFieldCreate(MasterEditorRequired, AuditCreateView):
    model = CustomField
    form_class = CustomFieldForm
    template_name = "work/simple_form.html"
    success_url = "/clients/custom-fields/"
    extra_context = {"title": "New client field", "crumb": ("Client fields", "/clients/custom-fields/")}


class CustomFieldUpdate(MasterEditorRequired, AuditUpdateView):
    model = CustomField
    form_class = CustomFieldForm
    template_name = "work/simple_form.html"
    success_url = "/clients/custom-fields/"
    extra_context = {"title": "Edit client field", "crumb": ("Client fields", "/clients/custom-fields/")}


class CustomFieldDelete(MasterEditorRequired, AuditDeleteView):
    model = CustomField
    success_url = "/clients/custom-fields/"
