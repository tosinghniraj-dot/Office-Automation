import json
import logging
import os

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.comms import alerts, mailreader, sender, sms, whatsapp
from apps.comms.forms import (MailSettingsForm, RecordEmailForm, StaffAlertSettingsForm, TemplateForm, TestEmailForm,
                              TestSmsForm, TestWhatsAppForm, WhatsAppSettingsForm)
from apps.comms.models import (InboundEmail, MailSettings, MessageTemplate, StaffAlertSettings, WhatsAppInbound,
                               WhatsAppSettings)
from apps.comms.render import DEFAULTS, KIND_LABELS, PLACEHOLDERS, fill, firm_context
from apps.core import audit
from apps.core.models import ActivityLog
from apps.work.models import OutgoingMessage

logger = logging.getLogger(__name__)


def _need_partner(user):
    if not user.is_partner:
        raise PermissionDenied("Only a Partner can change the mail settings.")


def mail_settings(request):
    _need_partner(request.user)
    cfg = MailSettings.get()
    form = MailSettingsForm(request.POST or None, instance=cfg)
    if request.method == "POST" and form.is_valid():
        was_enabled = cfg.enabled if cfg.pk else False
        changes = audit.form_changes(form)
        cfg = form.save()
        audit.log(request.user, ActivityLog.Action.UPDATE, cfg, changes)
        messages.success(request, "Mail settings saved.")
        if cfg.enabled and not was_enabled:
            held = OutgoingMessage.objects.filter(channel="EMAIL", status=OutgoingMessage.Status.HELD).exclude(to="").count()
            if held:
                messages.info(request, f"{held} email(s) are waiting in the Outbox from before. "
                                       f"Use 'Queue held emails' if they should go out now.")
        return redirect("comms:settings")
    ok, why = cfg.ready
    read_ok, read_why = cfg.read_ready
    return render(request, "comms/settings.html", {
        "form": form, "cfg": cfg, "ready": ok, "why": why, "has_password": bool(cfg.password()),
        "read_ok": read_ok, "read_why": read_why,
        "test_form": TestEmailForm(initial={"to": cfg.test_address or request.user.email}),
        "held_emails": OutgoingMessage.objects.filter(channel="EMAIL", status=OutgoingMessage.Status.HELD).exclude(to="").count(),
        "failed": OutgoingMessage.objects.filter(status=OutgoingMessage.Status.FAILED).count(),
    })


@require_POST
def send_test(request):
    _need_partner(request.user)
    form = TestEmailForm(request.POST)
    if form.is_valid():
        ok, text = sender.send_test(form.cleaned_data["to"])
        (messages.success if ok else messages.error)(request, text)
        audit.log(request.user, ActivityLog.Action.OTHER, model="Mail settings", note=text)
    else:
        messages.error(request, "Enter a valid email address.")
    return redirect("comms:settings")


@require_POST
def read_now(request):
    _need_partner(request.user)
    result = mailreader.read_mailbox(force=True)
    if result.get("skipped"):
        messages.info(request, f"Not read: {result['skipped']}.")
    elif result.get("error"):
        messages.error(request, result["error"])
    else:
        messages.success(request, f"{result['read']} new email(s) looked at; {result['kept']} from clients "
                                  f"listed under Client mail."
                         + (" (First read: the mailbox was marked as read up to now — older emails are not "
                            "copied.)" if "started_from_uid" in result else ""))
    return redirect("comms:settings")


@require_POST
def release_held(request):
    _need_partner(request.user)
    n = sender.release_held_emails()
    audit.log(request.user, ActivityLog.Action.OTHER, model="Outbox", note=f"Queued {n} held emails for sending")
    messages.success(request, f"{n} email(s) queued. Reminders no longer needed are cancelled just before sending.")
    return redirect("comms:settings")


def template_list(request):
    if not request.user.can_edit_masters:
        raise PermissionDenied
    rows = []
    for (kind, channel), (subj, body) in DEFAULTS.items():
        tpl = MessageTemplate.objects.filter(kind=kind, channel=channel).first()
        rows.append({"kind": kind, "channel": channel, "label": KIND_LABELS.get(kind, kind),
                     "custom": tpl is not None, "subject": tpl.subject if tpl else subj,
                     "wa_name": tpl.wa_template_name if tpl else "", "dlt_id": tpl.dlt_template_id if tpl else ""})
    return render(request, "comms/template_list.html", {"rows": rows})


SAMPLE = {
    "client_name": "Demo Steel Traders", "file_no": "D1", "service": "GSTR-3B (monthly)", "period": "Nov 2026",
    "due_date": "20-12-2026", "days_left": "3 days left",
    "documents": "  • Sales register / sales invoices\n  • Purchase register / purchase invoices",
    "document": "Sales register / sales invoices", "received_on": "04-12-2026 11:30 (WhatsApp)",
    "work_list": "  • GSTR-1 (monthly) – Nov 2026\n  • GSTR-3B (monthly) – Nov 2026",
    "staff_name": "Rahul", "stage": "Waiting for client data", "recipient": "Anita",
    "note": "Reconcile ITC with GSTR-2B before filing", "due_today": "2", "overdue_count": "1", "review_count": "3",
    "open_count": "11", "day_list": "  • 20-12 GSTR-3B (monthly) – Nov 2026 – Demo Steel Traders (In progress)",
    "notice_title": "Excess ITC claimed in GSTR-3B", "notice_ref": "DRC-01 ZD0911260123456 dated 01-12-2026",
    "authority": "State Tax Officer, Ward 12", "deadline": "Reply", "hearing_on": "15-12-2026 11:00 (In person)",
}


def template_edit(request, kind, channel):
    if not request.user.can_edit_masters:
        raise PermissionDenied
    if (kind, channel) not in DEFAULTS:
        raise PermissionDenied("Unknown message type.")
    tpl = MessageTemplate.objects.filter(kind=kind, channel=channel).first()
    default_subject, default_body = DEFAULTS[(kind, channel)]
    if request.method == "POST" and request.POST.get("reset"):
        if tpl:
            audit.log(request.user, ActivityLog.Action.DELETE, tpl, note="Template reset to the default wording")
            tpl.delete()
        messages.success(request, "Back to the default wording.")
        return redirect("comms:templates")
    instance = tpl or MessageTemplate(kind=kind, channel=channel, subject=default_subject, body=default_body)
    # read before the form copies the posted values into the instance
    old_body, old_name, old_dlt = instance.body, instance.wa_template_name, instance.dlt_template_id
    form = TemplateForm(request.POST or None, instance=instance)
    previewing = request.method == "POST" and request.GET.get("preview")
    if previewing:
        form.is_valid()  # show placeholder errors, save nothing
    elif request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        unlinked = (channel == "WHATSAPP" and old_name and obj.wa_template_name == old_name
                    and whatsapp.meta_template(obj.body)[0] != whatsapp.meta_template(old_body)[0])
        if unlinked:
            # the approved Meta template no longer matches this wording: never send a different text than shown
            obj.wa_template_name = ""
        dlt_unlinked = (channel == "SMS" and old_dlt and obj.dlt_template_id == old_dlt
                        and sms.dlt_text(obj.body) != sms.dlt_text(old_body))
        if dlt_unlinked:
            obj.dlt_template_id = ""  # an SMS whose text differs from the registered one would be rejected
            messages.warning(request, f"The wording changed, so it no longer matches DLT template {old_dlt}. This "
                                      f"alert goes by email until the new text is approved and its ID entered.")
        changes = audit.form_changes(form)
        obj.save()
        audit.log(request.user, ActivityLog.Action.UPDATE if tpl else ActivityLog.Action.CREATE, obj, changes)
        messages.success(request, "Template saved. New messages use it from now on.")
        if unlinked:
            messages.warning(request, f"The wording changed, so it no longer matches the Meta template "
                                      f"'{old_name}'. Automatic WhatsApp for this message is paused (click-to-send) "
                                      f"until the new text below is approved by Meta and its name entered here.")
        return redirect("comms:template_edit", kind=kind, channel=channel) if channel in ("WHATSAPP", "SMS") \
            else redirect("comms:templates")
    ctx = {**firm_context(), **SAMPLE}
    if channel == "SMS":
        ctx = {k: (v if k in sms.FIRM_LEVEL else sms.sms_value(v)) for k, v in ctx.items()}
    preview_subject = fill(form["subject"].value() or "", ctx)
    preview_body = fill(form["body"].value() or "", ctx)
    meta_text, meta_params = whatsapp.meta_template(form["body"].value() or "")
    return render(request, "comms/template_form.html", {
        "form": form, "kind": kind, "channel": channel, "label": KIND_LABELS.get(kind, kind),
        "placeholders": PLACEHOLDERS, "preview_subject": preview_subject, "preview_body": preview_body,
        "is_email": channel == "EMAIL", "wa_capable": kind in whatsapp.WA_KINDS,
        "meta_text": meta_text, "meta_params": [(i + 1, n, whatsapp.param_value(SAMPLE.get(n, ""))) for i, n in enumerate(meta_params)],
        "meta_problem": whatsapp.meta_problems(form["body"].value() or ""),
        "linked_name": tpl.wa_template_name if tpl else "",
        "is_sms": channel == "SMS", "channel_label": dict(MessageTemplate.Channel.choices).get(channel, channel),
        "dlt_text": sms.dlt_text(form["body"].value() or "") if channel == "SMS" else "",
        "dlt_problem": sms.dlt_problems(form["body"].value() or "") if channel == "SMS" else "",
        "dlt_id": tpl.dlt_template_id if tpl else "",
    })


# ── WhatsApp (Phase 3.5) ──

def whatsapp_settings(request):
    _need_partner(request.user)
    cfg = WhatsAppSettings.get()
    form = WhatsAppSettingsForm(request.POST or None, instance=cfg)
    if request.method == "POST" and form.is_valid():
        was_enabled = WhatsAppSettings.objects.get(pk=cfg.pk).enabled
        changes = audit.form_changes(form)
        cfg = form.save()
        audit.log(request.user, ActivityLog.Action.UPDATE, cfg, changes)
        messages.success(request, "WhatsApp settings saved.")
        if cfg.enabled and not was_enabled:
            messages.info(request, "Messages already waiting in the Outbox stay click-to-send. Use 'Queue held "
                                   "WhatsApp' if those for agreed clients should go automatically.")
        return redirect("comms:whatsapp")
    ok, why = cfg.ready
    kinds = []
    for kind in whatsapp.WA_KINDS:
        tpl = whatsapp.linked_template(kind)
        kinds.append({"kind": kind, "label": KIND_LABELS.get(kind, kind), "name": tpl.wa_template_name if tpl else "",
                      "language": tpl.wa_language if tpl else ""})
    from apps.clients.models import Client

    active = Client.objects.filter(status=Client.Status.ACTIVE)
    return render(request, "comms/whatsapp_settings.html", {
        "form": form, "cfg": cfg, "ready": ok, "why": why, "has_token": bool(cfg.token()),
        "has_secret": bool(os.environ.get("OFFICE_WHATSAPP_APP_SECRET")),
        "has_verify": bool(whatsapp.verify_token()), "kinds": kinds,
        "opted_in": active.filter(whatsapp_opt_in=True).count(),
        "with_mobile": active.exclude(mobile="").count(),
        "test_form": TestWhatsAppForm(initial={"to": cfg.test_number}),
        "held": OutgoingMessage.objects.filter(channel="WHATSAPP", status=OutgoingMessage.Status.HELD).exclude(to="").count(),
        "webhook_url": request.build_absolute_uri("/messages/whatsapp/webhook/"),
    })


@require_POST
def whatsapp_test(request):
    _need_partner(request.user)
    form = TestWhatsAppForm(request.POST)
    if form.is_valid():
        ok, text = whatsapp.send_test(form.cleaned_data["to"])
        (messages.success if ok else messages.error)(request, text)
        audit.log(request.user, ActivityLog.Action.OTHER, model="WhatsApp settings", note=text)
    return redirect("comms:whatsapp")


@require_POST
def whatsapp_release(request):
    _need_partner(request.user)
    n = whatsapp.release_held()
    audit.log(request.user, ActivityLog.Action.OTHER, model="Outbox", note=f"Queued {n} held WhatsApp messages")
    messages.success(request, f"{n} WhatsApp message(s) queued for automatic sending. The rest stay click-to-send "
                              f"(client has not agreed, or no approved template).")
    return redirect("comms:whatsapp")


def whatsapp_replies(request):
    if not request.user.can_edit_masters:
        raise PermissionDenied
    show = request.GET.get("show", "open")
    rows = WhatsAppInbound.objects.select_related("client", "handled_by")
    if show == "open":
        rows = rows.filter(handled=False)
    page = Paginator(rows, 40).get_page(request.GET.get("page"))
    return render(request, "comms/whatsapp_replies.html", {
        "page": page, "show": show, "open_count": WhatsAppInbound.objects.filter(handled=False).count()})


@require_POST
def whatsapp_reply_handled(request, pk):
    if not request.user.can_edit_masters:
        raise PermissionDenied
    r = get_object_or_404(WhatsAppInbound, pk=pk)
    r.handled, r.handled_by = True, request.user
    r.save(update_fields=["handled", "handled_by"])
    return redirect(f"{reverse('comms:whatsapp_replies')}?show=open")


@csrf_exempt
def whatsapp_webhook(request):
    """Called by Meta, not by a person: no login; every POST must carry Meta's signature."""
    if request.method == "GET":
        if (request.GET.get("hub.mode") == "subscribe" and whatsapp.verify_token()
                and request.GET.get("hub.verify_token") == whatsapp.verify_token()):
            return HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
        return HttpResponseForbidden("Verification failed")
    if request.method != "POST":
        return HttpResponse(status=405)
    if not whatsapp.signature_ok(request.body, request.headers.get("X-Hub-Signature-256", "")):
        logger.warning("WhatsApp webhook: bad or missing signature")
        return HttpResponseForbidden("Bad signature")
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return HttpResponse(status=400)
    result = whatsapp.handle_webhook(payload)
    logger.info("WhatsApp webhook at %s: %s", timezone.localtime(), result)
    return HttpResponse("ok", content_type="text/plain")



# ── Client mail (Phase 3.6) ──

def _need_editor(user):
    if not user.can_edit_masters:
        raise PermissionDenied


def client_mail(request):
    _need_editor(request.user)
    status = request.GET.get("status", "NEW")
    rows = InboundEmail.objects.select_related("client", "task__service", "suggested_document", "inout_entry")
    if status in InboundEmail.Status.values:
        rows = rows.filter(status=status)
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    for r in page:
        r.form = RecordEmailForm(prefix=f"m{r.pk}", initial={
            "client": r.client_id, "document_type": r.suggested_document_id,
            "period_key": r.task.period_key if r.task else ""})
    cfg = MailSettings.get()
    ok, why = cfg.read_ready
    counts = {s: InboundEmail.objects.filter(status=s).count() for s in InboundEmail.Status.values}
    return render(request, "comms/client_mail.html", {
        "page": page, "status": status, "statuses": InboundEmail.Status.choices, "counts": counts,
        "read_ok": ok, "read_why": why, "cfg": cfg})


@require_POST
def client_mail_detail(request, pk):
    """Record in the In-Out register, or ignore."""
    _need_editor(request.user)
    inbound = get_object_or_404(InboundEmail, pk=pk)
    back = f"{reverse('comms:client_mail')}?status=NEW"
    if inbound.status != InboundEmail.Status.NEW:
        messages.info(request, "This email was already dealt with.")
        return redirect(back)
    if request.POST.get("action") == "ignore":
        inbound.status, inbound.handled_by, inbound.handled_at = InboundEmail.Status.IGNORED, request.user, timezone.now()
        inbound.save(update_fields=["status", "handled_by", "handled_at"])
        audit.log(request.user, ActivityLog.Action.UPDATE, inbound, note="Client mail ignored")
        messages.success(request, "Marked as ignored.")
        return redirect(back)
    form = RecordEmailForm(request.POST, prefix=f"m{pk}")
    if not form.is_valid():
        messages.error(request, "Choose the client and the document. " + " ".join(
            f"{form.fields[f].label}: {e[0]}" for f, e in form.errors.items() if f in form.fields))
        return redirect(back)
    entry, moved = mailreader.record(inbound, request.user, form.cleaned_data["client"],
                                     form.cleaned_data["document_type"], form.cleaned_data["period_key"])
    if moved:
        messages.success(request, f"Recorded in the In-Out register. {len(moved)} task(s) moved to 'Data received' "
                                  f"and allocated; reminders stopped; acknowledgement prepared.")
    else:
        messages.info(request, f"Recorded in the In-Out register. {entry.result}")
    return redirect(back)


def client_mail_file(request, pk, index):
    _need_editor(request.user)
    inbound = get_object_or_404(InboundEmail, pk=pk)
    path = mailreader.attachment_path(inbound, index)
    if path is None:
        raise Http404("This attachment was not kept on the server — open the email in the mailbox.")
    audit.log(request.user, ActivityLog.Action.OTHER, inbound, note=f"Opened attachment {path.name}"[:255])
    # always as a download, never shown inside the app's pages
    return FileResponse(path.open("rb"), as_attachment=True, filename=inbound.attachments[index]["name"])


# ── Staff alerts (Phase 3.7) ──

def staff_alerts(request):
    _need_partner(request.user)
    cfg = StaffAlertSettings.get()
    form = StaffAlertSettingsForm(request.POST or None, instance=cfg)
    if request.method == "POST" and form.is_valid():
        changes = audit.form_changes(form)
        form.save()
        audit.log(request.user, ActivityLog.Action.UPDATE, cfg, changes)
        messages.success(request, "Staff alert settings saved.")
        return redirect("comms:staff_alerts")
    from apps.accounts.models import User

    ok, why = cfg.sms_ready
    staff = User.objects.filter(is_active=True)
    kinds = []
    from apps.comms.render import STAFF_KINDS

    for kind in STAFF_KINDS:
        tpl = MessageTemplate.objects.filter(kind=kind, channel="SMS").first()
        kinds.append({"kind": kind, "label": alerts_label(kind), "dlt_id": tpl.dlt_template_id if tpl else ""})
    return render(request, "comms/staff_alerts.html", {
        "form": form, "cfg": cfg, "sms_ok": ok, "sms_why": why, "has_key": bool(cfg.api_key()),
        "mail_on": MailSettings.get().enabled, "kinds": kinds,
        "by_channel": {c: staff.filter(alert_channel=c).count() for c in ("EMAIL", "SMS", "NONE")},
        "no_email": staff.exclude(alert_channel="NONE").filter(email="").count(),
        "sms_no_mobile": staff.filter(alert_channel="SMS", mobile="").count(),
        "test_form": TestSmsForm(initial={"to": cfg.sms_test_mobile}),
    })


def alerts_label(kind):
    return KIND_LABELS.get(kind, kind).replace("Staff alert: ", "").capitalize()


@require_POST
def staff_alerts_test(request):
    _need_partner(request.user)
    form = TestSmsForm(request.POST)
    if form.is_valid():
        ok, text = sms.send_test(form.cleaned_data["to"])
        (messages.success if ok else messages.error)(request, text)
        audit.log(request.user, ActivityLog.Action.OTHER, model="Staff alert settings", note=text[:255])
    return redirect("comms:staff_alerts")
