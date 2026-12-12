from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.clients.models import Client, Constitution, DigitalSignature, GSTRegistration
from apps.compliance.engine import due_items
from apps.compliance.models import ClientService, Service
from apps.core import audit
from apps.core.forms import FirmProfileForm
from apps.core.models import ActivityLog, FirmProfile

TONES = ["blue", "teal", "purple", "amber", "green", "grey"]


def _greeting(now):
    h = now.hour
    return "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"


def dashboard(request):
    now = timezone.localtime()
    today = now.date()
    user = request.user
    mine = request.GET.get("scope") == "mine" or not user.can_edit_masters

    active = Client.objects.filter(status=Client.Status.ACTIVE)
    services = ClientService.objects.filter(client__status=Client.Status.ACTIVE).select_related(
        "client", "service", "gst_registration", "assigned_to")
    if mine:
        services = services.filter(Q(assigned_to=user) | Q(reviewer=user))
    week = due_items(services, today, today + timedelta(days=6))
    month_end = (today.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    month = due_items(services, today, month_end)
    dsc = DigitalSignature.expiring(30).select_related("client").order_by("valid_until")
    n_dsc_expired = dsc.filter(valid_until__lt=today).count()

    clients_without_services = active.annotate(n=Count("services")).filter(n=0).count()
    unassigned = services.filter(assigned_to__isnull=True, effective_to__isnull=True).count()

    n_active = active.count()
    by_const = (active.values("constitution").annotate(n=Count("id")).order_by("-n"))
    labels = dict(Constitution.choices)
    mix = [{"label": labels.get(r["constitution"], r["constitution"]), "n": r["n"],
            "pct": round(r["n"] * 100 / n_active) if n_active else 0} for r in by_const[:6]]

    scheme_counts = dict(GSTRegistration.objects.filter(is_active=True, client__status=Client.Status.ACTIVE)
                         .values_list("scheme").annotate(n=Count("id")))

    queue = []
    if n_dsc_expired:
        queue.append({"url": reverse("clients:dsc_register") + "?show=expired", "icon": "usb-drive", "tone": "red",
                      "title": "DSCs expired", "text": "Renew before the next filing", "count": n_dsc_expired})
    if dsc.count() - n_dsc_expired:
        queue.append({"url": reverse("clients:dsc_register"), "icon": "usb-drive", "tone": "amber",
                      "title": "DSCs expiring in 30 days", "text": "Inform the clients now", "count": dsc.count() - n_dsc_expired})
    if clients_without_services and not mine:
        queue.append({"url": reverse("clients:list") + "?status=ACTIVE", "icon": "ui-checks", "tone": "amber",
                      "title": "Clients without services", "text": "Their due dates cannot be tracked yet",
                      "count": clients_without_services})
    if unassigned and not mine:
        queue.append({"url": reverse("compliance:calendar"), "icon": "person-x", "tone": "amber",
                      "title": "Services with no staff assigned", "text": "Assign a person to each service",
                      "count": unassigned})

    # Phase 2: the work engine
    from apps.work.models import OPEN_STAGES, OutgoingMessage, Stage, Task
    from apps.work.views import stage_summary

    stage_cards = stage_summary(user if mine else None)
    # show who the TASK is allocated to (the automation may differ from the service's default person)
    keyed = {(t.client_service_id, t.period_key): t for t in Task.objects.filter(
        client_service_id__in=[i.client_service.pk for i in week[:12]]).select_related("assigned_to")}
    for it in week[:12]:
        it.task = keyed.get((it.client_service.pk, it.period.key))
    tasks = Task.objects.filter(assigned_to=user) if mine else Task.objects.all()
    n_overdue = tasks.filter(stage__in=OPEN_STAGES, due_date__lt=today).count()
    if n_overdue:
        queue.insert(0, {"url": reverse("work:tasks") + "?stage=overdue" + ("&staff=me" if mine else ""),
                         "icon": "exclamation-octagon", "tone": "red", "title": "Overdue tasks",
                         "text": "Past the due date and still open", "count": n_overdue})
    n_review = Task.objects.filter(stage=Stage.REVIEW, reviewer=user).count()
    if n_review:
        queue.insert(0, {"url": reverse("work:my") + "#to-review", "icon": "patch-check", "tone": "teal",
                         "title": "Waiting for your review", "text": "Check and complete", "count": n_review})
    n_held = OutgoingMessage.objects.filter(status=OutgoingMessage.Status.HELD).count() if user.can_edit_masters else 0
    if n_held:
        queue.append({"url": reverse("work:outbox"), "icon": "envelope-paper", "tone": "blue",
                      "title": "Messages in the Outbox", "text": "Reminders held until email / WhatsApp sending is set up",
                      "count": n_held})
    team = []
    if user.can_edit_masters and not mine:
        open_counts = dict(Task.objects.filter(stage__in=OPEN_STAGES).values_list("assigned_to").annotate(n=Count("pk")))
        late_counts = dict(Task.objects.filter(stage__in=OPEN_STAGES, due_date__lt=today)
                           .values_list("assigned_to").annotate(n=Count("pk")))
        peak = max(open_counts.values(), default=0) or 1
        for u in User.objects.filter(is_active=True):
            n = open_counts.get(u.pk, 0)
            team.append({"user": u, "open": n, "late": late_counts.get(u.pk, 0), "pct": round(n * 100 / peak),
                         "leave": u.on_leave(today)})
        if open_counts.get(None):
            team.append({"user": None, "open": open_counts[None], "late": late_counts.get(None, 0),
                         "pct": round(open_counts[None] * 100 / peak), "leave": False})
    from apps.core.models import OfficeSettings

    summary = (f"{len(week)} compliance item{'s' if len(week) != 1 else ''} due in the next 7 days"
               + (f", {dsc.count()} DSC{'s' if dsc.count() != 1 else ''} need attention" if dsc.count() else "")
               + ".")
    return render(request, "core/dashboard.html", {
        "greeting": _greeting(now), "today": today, "summary": summary, "mine": mine,
        "kpis": [
            {"icon": "buildings", "tone": "blue", "value": n_active, "label": "Active clients",
             "foot": f"{Client.objects.filter(status=Client.Status.PROSPECT).count()} prospects"},
            {"icon": "calendar-week", "tone": "amber" if week else "teal", "value": len(week), "label": "Due in next 7 days",
             "foot": f"{len({i.client.pk for i in week})} clients"},
            {"icon": "calendar3", "tone": "purple", "value": len(month), "label": f"Due by {month_end:%d %b}",
             "foot": "Rest of this month"},
            {"icon": "usb-drive", "tone": "red" if n_dsc_expired else ("amber" if dsc.count() else "green"),
             "value": dsc.count(), "label": "DSC expired / expiring",
             "foot": f"{n_dsc_expired} already expired" if n_dsc_expired else "Within 30 days"},
        ],
        "week": week[:12], "week_more": max(0, len(week) - 12),
        "dsc": dsc[:6], "queue": queue, "mix": mix, "n_active": n_active,
        "schemes": [("Monthly", scheme_counts.get("MONTHLY", 0), "blue"), ("QRMP", scheme_counts.get("QRMP", 0), "teal"),
                    ("Composition", scheme_counts.get("COMPOSITION", 0), "purple")],
        "n_staff": User.objects.filter(is_active=True).count(),
        "n_services": Service.objects.filter(is_active=True).count(),
        "recent": Client.objects.order_by("-created_at")[:6],
        "stage_cards": stage_cards, "team": team, "cfg": OfficeSettings.get(),
    })


def search(request):
    q = (request.GET.get("q") or "").strip()
    clients = regs = staff = []
    if len(q) >= 2:
        clients = Client.objects.filter(
            Q(name__icontains=q) | Q(trade_name__icontains=q) | Q(file_no__iexact=q) | Q(pan__iexact=q)
            | Q(tan__iexact=q) | Q(cin__iexact=q) | Q(llpin__iexact=q) | Q(contacts__name__icontains=q)
        ).distinct()[:30]
        regs = GSTRegistration.objects.filter(gstin__icontains=q).select_related("client")[:20]
        staff = User.objects.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(username__icontains=q) | Q(employee_code__iexact=q)
        )[:10]
        if len(clients) == 1 and not regs and not staff:
            return redirect(clients[0])
    return render(request, "core/search.html", {"q": q, "clients": clients, "regs": regs, "staff": staff})


def activity_log(request):
    if not request.user.is_partner:
        raise PermissionDenied("Only a Partner can see the audit trail.")
    qs = ActivityLog.objects.select_related("user")
    f = {k: request.GET.get(k, "") for k in ("user", "action", "model")}
    if f["user"]:
        qs = qs.filter(user_id=f["user"])
    if f["action"]:
        qs = qs.filter(action=f["action"])
    if f["model"]:
        qs = qs.filter(model=f["model"])
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "core/activity_log.html", {
        "page": page, "f": f, "users": User.objects.all(), "actions": ActivityLog.Action.choices,
        "models": ActivityLog.objects.values_list("model", flat=True).distinct().order_by("model"),
    })


def verify_audit_chain(request):
    if not request.user.is_partner:
        raise PermissionDenied("Only a Partner can verify the audit trail.")
    ok, n, bad = ActivityLog.verify_chain()
    if ok:
        messages.success(request, f"Audit trail verified: all {n} entries are intact (hash chain unbroken).")
    else:
        messages.error(request, (
            f"Audit trail check FAILED at entry #{bad.pk} ({bad.at:%d-%m-%Y %H:%M}, {bad}). That entry, or the one "
            f"before it, was changed or removed outside the app. Preserve the database and backups as they are."))
    audit.log(request.user, ActivityLog.Action.OTHER, model="Audit trail",
              note=f"Hash chain verified: {'intact' if ok else 'BROKEN at #' + str(bad.pk)} ({n} checked)")
    return redirect("activity_log")


def _lan_addresses():
    """IPv4 addresses of this computer on the office network (best effort, no external calls)."""
    import socket

    found = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    try:  # the address used for the default route; UDP connect sends no packet
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        found.insert(0, s.getsockname()[0])
        s.close()
    except OSError:
        pass
    out = []
    for ip in found:
        if not ip.startswith("127.") and ip not in out:
            out.append(ip)
    return out


def connect_devices(request):
    """How other PCs and phones in the office open the app: address + QR code."""
    import segno

    from apps.core.models import OfficeSettings

    from apps.core import tls

    port = request.get_port() or str(OfficeSettings.get().server_port)
    scheme = "https" if request.is_secure() else "http"
    links = []
    for ip in _lan_addresses():
        url = f"{scheme}://{ip}:{port}/"
        links.append({"url": url, "svg": segno.make(url, error="m").svg_inline(scale=5, dark="#13284D")})
    ca = _ca_path()
    return render(request, "core/connect.html", {
        "links": links, "current": request.build_absolute_uri("/"), "secure": request.is_secure(),
        "ca_fingerprint": tls.fingerprint(ca) if ca.exists() else "",
    })


def _ca_path():
    from django.conf import settings as dj

    return dj.BASE_DIR / "certs" / "office-ca.crt"


def office_certificate(request):
    """The office CA certificate (public; no key), so PCs and phones can trust the office https address."""
    ca = _ca_path()
    if not ca.exists():
        return HttpResponse("HTTPS is not switched on.", status=404, content_type="text/plain")
    resp = HttpResponse(ca.read_bytes(), content_type="application/x-x509-ca-cert")
    resp["Content-Disposition"] = 'attachment; filename="office-ca.crt"'
    return resp


def firm_settings(request):
    if not request.user.is_partner:
        raise PermissionDenied("Only a Partner can change the firm settings.")
    firm = FirmProfile.get()
    form = FirmProfileForm(request.POST or None, instance=firm)
    if request.method == "POST" and form.is_valid():
        changes = audit.form_changes(form)
        form.save()
        if changes:
            audit.log(request.user, ActivityLog.Action.UPDATE, firm, changes)
        messages.success(request, "Firm settings saved.")
        return redirect("firm_settings")
    return render(request, "core/firm_settings.html", {"form": form})


def health(request):
    return JsonResponse({"success": True})


def _error_template(request):
    """base.html builds links for the signed-in user (e.g. their profile), which cannot be reversed for an
    anonymous visitor; open paths (certificate, WhatsApp webhook) get a standalone page instead."""
    user = getattr(request, "user", None)
    return "core/error.html" if user is not None and user.is_authenticated else "core/error_public.html"


def error_403(request, exception=None):
    return render(request, _error_template(request), {"code": 403, "title": "Not allowed",
                                               "text": str(exception) if exception else "Your role does not allow this page."}, status=403)


def error_404(request, exception=None):
    return render(request, _error_template(request), {"code": 404, "title": "Page not found",
                                               "text": "The record may have been deleted, or the link is wrong."}, status=404)
