from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.core import audit
from apps.core.models import ActivityLog
from apps.vault import importer, keyring
from apps.vault.access import can_use, clients_for, is_safe_channel
from apps.vault.crypto import VaultError
from apps.vault.forms import (ChangePassphraseForm, CredentialForm, ImportForm, PortalForm, RevealForm, SetupForm,
                              UnlockForm)
from apps.vault.models import Credential, Portal, VaultAccess, VaultEvent

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
REVEALS_PER_HOUR = 60


def _need_partner(user, what="do this"):
    if not user.is_partner:
        raise PermissionDenied(f"Only a Partner can {what}.")


def _ip(request):
    return request.META.get("REMOTE_ADDR") or None


def _record(request, action, cred=None, reason="", client=None, portal=""):
    VaultAccess.objects.create(user=request.user, credential=cred, client=client or (cred.client if cred else None),
                               portal=portal or (cred.portal.name if cred else ""), action=action,
                               reason=reason[:200], ip=_ip(request))


def _credential(request, pk):
    cred = get_object_or_404(Credential.objects.select_related("client", "portal"), pk=pk)
    if not can_use(request.user, cred.client):
        _record(request, VaultAccess.Action.DENIED, cred, "not assigned to this client")
        raise PermissionDenied("This client is not assigned to you.")
    return cred


@never_cache
def home(request):
    visible = clients_for(request.user)
    qs = Credential.objects.filter(client__in=visible).select_related("client", "portal", "changed_by")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(client__name__icontains=q) | Q(client__file_no__iexact=q) | Q(login_id__icontains=q))
    client_id = request.GET.get("client", "")
    if client_id.isdigit():
        qs = qs.filter(client_id=client_id)
    portal = request.GET.get("portal", "")
    if portal:
        qs = qs.filter(portal__code=portal)
    status = request.GET.get("status", "")
    if status in Credential.Status.values:
        qs = qs.filter(status=status)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    st = keyring.status()
    ctx = dict(page=page, q=q, portal=portal, status=status, portals=Portal.objects.filter(is_active=True),
               statuses=Credential.Status.choices, vault=st, set_up=keyring.is_set_up(),
               safe=is_safe_channel(request), rejected=qs.model.objects.filter(client__in=visible,
                                                                               status="REJECTED").count(),
               client_filter=visible.filter(pk=client_id).first() if client_id.isdigit() else None)
    if request.user.is_partner:
        ctx.update(setup_form=SetupForm(), unlock_form=UnlockForm(), dpapi=keyring.crypto.dpapi_available(),
                   events=VaultEvent.objects.select_related("user")[:5])
    return render(request, "vault/home.html", ctx)


@require_POST
@never_cache
def reveal(request, pk):
    """Returns the password as JSON, for one view or copy, with the reason recorded."""
    cred = _credential(request, pk)
    if not is_safe_channel(request):
        _record(request, VaultAccess.Action.DENIED, cred, "not over HTTPS")
        return JsonResponse({"error": "Passwords are shown only over the office HTTPS address (or on the server "
                                      "PC itself)."}, status=403)
    form = RevealForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"error": "Give a short reason (e.g. 'GSTR-3B Nov')."}, status=400)
    hour = timezone.now() - timedelta(hours=1)
    if VaultAccess.objects.filter(user=request.user, at__gte=hour, action__in=["VIEW", "COPY"]).count() >= REVEALS_PER_HOUR:
        _record(request, VaultAccess.Action.DENIED, cred, "hourly limit reached")
        return JsonResponse({"error": f"More than {REVEALS_PER_HOUR} passwords in an hour. Ask the Partner."}, status=429)
    try:
        password = keyring.decrypt(cred)
    except VaultError as e:
        return JsonResponse({"error": str(e)}, status=423)
    action = form.cleaned_data.get("action") or "VIEW"
    _record(request, action, cred, form.cleaned_data["reason"])
    resp = JsonResponse({"password": password, "login_id": cred.login_id, "seconds": 30})
    resp["Cache-Control"] = "no-store"
    return resp


@never_cache
def edit(request, pk=None):
    cred = _credential(request, pk) if pk else None
    visible = clients_for(request.user)
    initial = {}
    if not cred and request.GET.get("client", "").isdigit():
        initial["client"] = request.GET["client"]
    form = CredentialForm(request.POST or None, instance=cred, clients=visible, initial=initial)
    if request.method == "POST" and form.is_valid():
        password = form.cleaned_data.get("password")
        obj = form.save(commit=False)
        if not can_use(request.user, obj.client):
            raise PermissionDenied("This client is not assigned to you.")
        details_changed = bool(set(form.changed_data) - {"password"})
        try:
            if password:
                keyring.set_password(obj, password, request.user)
            elif obj.pk is None:
                raise VaultError("Enter the password.")
            if details_changed and not password:
                obj.changed_at, obj.changed_by = timezone.now(), request.user
            obj.save()
        except VaultError as e:
            form.add_error(None, str(e))
        else:
            action = VaultAccess.Action.CREATE if cred is None else (
                VaultAccess.Action.UPDATE if password else VaultAccess.Action.DETAILS)
            _record(request, action, obj)
            audit.log(request.user, ActivityLog.Action.CREATE if cred is None else ActivityLog.Action.UPDATE, obj,
                      note=f"Portal login {VaultAccess.Action(action).label.lower()} (password never logged)",
                      model="Portal login")
            messages.success(request, f"{obj} saved.")
            return redirect(f"{_url('vault:home')}?client={obj.client_id}")
    return render(request, "vault/edit.html", {"form": form, "cred": cred, "vault": keyring.status()})


def _url(name, *args):
    from django.urls import reverse

    return reverse(name, args=args)


@require_POST
def mark(request, pk):
    cred = _credential(request, pk)
    new = request.POST.get("status")
    if new not in ("REJECTED", "WORKING"):
        raise PermissionDenied("Unknown status.")
    cred.status, cred.status_at = new, timezone.now()
    cred.save(update_fields=["status", "status_at"])
    _record(request, new, cred, request.POST.get("reason", ""))
    if new == "REJECTED":
        messages.warning(request, f"{cred}: marked rejected. Get the new password from the client and update it.")
    return redirect(_safe_next(request))


def _safe_next(request):
    from django.utils.http import url_has_allowed_host_and_scheme

    nxt = request.POST.get("next", "")
    return nxt if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}) else _url("vault:home")


@require_POST
def undo(request, pk):
    if not request.user.can_edit_masters:
        raise PermissionDenied("Only a Partner or Manager can restore a previous password.")
    cred = _credential(request, pk)
    if not cred.previous_secret:
        messages.error(request, "No previous password is kept (kept for 30 days after a change).")
        return redirect("vault:home")
    try:
        keyring.decrypt(cred, cred.previous_secret)  # unlocked and valid
    except VaultError as e:
        messages.error(request, str(e))
        return redirect("vault:home")
    cred.secret, cred.previous_secret = cred.previous_secret, cred.secret
    cred.changed_at, cred.changed_by = timezone.now(), request.user
    cred.save()
    _record(request, VaultAccess.Action.UNDO, cred)
    messages.success(request, f"{cred}: previous password restored.")
    return redirect(f"{_url('vault:home')}?client={cred.client_id}")


@require_POST
def delete(request, pk):
    _need_partner(request.user, "delete a portal login")
    cred = _credential(request, pk)
    _record(request, VaultAccess.Action.DELETE, cred)
    audit.log(request.user, ActivityLog.Action.DELETE, cred, model="Portal login", note="Portal login deleted")
    name = str(cred)
    cred.delete()
    messages.success(request, f"{name} deleted.")
    return redirect("vault:home")


# ── key management (Partner) ────────────────────────────────────────────────

@require_POST
@never_cache
def setup(request):
    _need_partner(request.user, "set up the vault")
    form = SetupForm(request.POST)
    if form.is_valid():
        try:
            keyring.setup(request.user, form.cleaned_data["passphrase"], request)
        except VaultError as e:
            messages.error(request, str(e))
        else:
            audit.log(request.user, ActivityLog.Action.CREATE, model="Credential vault", note="Vault set up")
            messages.success(request, "Vault set up and unlocked. Keep the recovery passphrase on paper in the safe.")
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect("vault:home")


@require_POST
@never_cache
def unlock(request):
    _need_partner(request.user, "unlock the vault")
    form = UnlockForm(request.POST)
    form.is_valid()
    try:
        keyring.unlock(request.user, form.cleaned_data.get("password"), form.cleaned_data.get("passphrase"), request)
    except VaultError as e:
        messages.error(request, str(e))
    else:
        audit.log(request.user, ActivityLog.Action.OTHER, model="Credential vault", note="Vault unlocked")
        messages.success(request, "Vault unlocked until you sign out (12 hours at most).")
    return redirect(_safe_next(request))


@require_POST
def lock(request):
    _need_partner(request.user, "lock the vault")
    keyring.lock(request.user, "locked by hand")
    audit.log(request.user, ActivityLog.Action.OTHER, model="Credential vault", note="Vault locked")
    messages.success(request, "Vault locked.")
    return redirect("vault:home")


@never_cache
def passphrase(request):
    _need_partner(request.user, "change the recovery passphrase")
    form = ChangePassphraseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            keyring.change_passphrase(request.user, form.cleaned_data["current"], form.cleaned_data["passphrase"])
        except VaultError as e:
            form.add_error(None, str(e))
        else:
            audit.log(request.user, ActivityLog.Action.UPDATE, model="Credential vault",
                      note="Recovery passphrase changed")
            messages.success(request, "Recovery passphrase changed. Replace the paper copy in the safe.")
            return redirect("vault:home")
    return render(request, "vault/passphrase.html", {"form": form})


# ── import / template / portals / log ───────────────────────────────────────

@never_cache
def template(request):
    _need_partner(request.user, "download the vault template")
    data = importer.template(request.user)
    _record(request, VaultAccess.Action.IMPORT, reason="template downloaded (no passwords)")
    resp = HttpResponse(data, content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="vault-template-{date.today()}.xlsx"'
    return resp


@never_cache
def import_file(request):
    _need_partner(request.user, "import portal logins")
    form, result = ImportForm(), None
    if request.method == "POST" and request.POST.get("token"):
        try:
            added, changed = importer.commit(request.POST["token"], request.user)
        except (importer.ImportError_, VaultError) as e:
            messages.error(request, str(e))
        else:
            _record(request, VaultAccess.Action.IMPORT, reason=f"{added} added, {changed} changed")
            audit.log(request.user, ActivityLog.Action.IMPORT, model="Portal login",
                      note=f"Vault import: {added} added, {changed} changed")
            messages.success(request, f"Imported: {added} new logins, {changed} changed. Now delete the Excel file "
                                      "and empty the Recycle Bin.")
            return redirect("vault:home")
    elif request.method == "POST":
        form = ImportForm(request.POST, request.FILES)
        if form.is_valid():
            if not is_safe_channel(request):
                messages.error(request, "Import passwords only over the office HTTPS address or on the server PC.")
                return redirect("vault:import")
            try:
                result = importer.preview(form.cleaned_data["file"].read(), request.user)
            except (importer.ImportError_, VaultError) as e:
                form.add_error("file", str(e))
    return render(request, "vault/import.html", {"form": form, "result": result, "vault": keyring.status()})


def portals(request):
    _need_partner(request.user, "change the portal list")
    form = PortalForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        p = form.save()
        audit.log(request.user, ActivityLog.Action.CREATE, p, model="Portal")
        messages.success(request, f"Portal {p.name} added.")
        return redirect("vault:portals")
    rows = Portal.objects.annotate(n=Count("credentials"))
    return render(request, "vault/portals.html", {"form": form, "rows": rows})


@never_cache
def access_log(request):
    _need_partner(request.user, "see who viewed passwords")
    from apps.accounts.models import User

    qs = VaultAccess.objects.select_related("user", "client", "credential")
    uid = request.GET.get("user", "")
    if uid.isdigit():
        qs = qs.filter(user_id=uid)
    cid = request.GET.get("client", "")
    if cid.isdigit():
        qs = qs.filter(client_id=cid)
    try:
        day = date.fromisoformat(request.GET["day"])
        qs = qs.filter(at__date=day)
    except (KeyError, ValueError):
        day = None
    viewed = None
    if uid.isdigit():  # staff exit: which passwords this person has seen, to change them
        viewed = (Credential.objects.filter(accesses__user_id=uid, accesses__action__in=["VIEW", "COPY"])
                  .select_related("client", "portal").distinct())
    page = Paginator(qs, 100).get_page(request.GET.get("page"))
    return render(request, "vault/log.html", {"page": page, "users": User.objects.order_by("first_name", "username"),
                                              "uid": uid, "day": day, "viewed": viewed,
                                              "events": VaultEvent.objects.select_related("user")[:20]})
