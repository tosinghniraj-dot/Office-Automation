from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.comms import sender
from apps.comms.forms import MailSettingsForm, TemplateForm, TestEmailForm
from apps.comms.models import MailSettings, MessageTemplate
from apps.comms.render import DEFAULTS, KIND_LABELS, PLACEHOLDERS, fill, firm_context
from apps.core import audit
from apps.core.models import ActivityLog
from apps.work.models import OutgoingMessage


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
    return render(request, "comms/settings.html", {
        "form": form, "cfg": cfg, "ready": ok, "why": why, "has_password": bool(cfg.password()),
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
                     "custom": tpl is not None, "subject": tpl.subject if tpl else subj})
    return render(request, "comms/template_list.html", {"rows": rows})


SAMPLE = {
    "client_name": "Demo Steel Traders", "file_no": "D1", "service": "GSTR-3B (monthly)", "period": "Nov 2026",
    "due_date": "20-12-2026", "days_left": "3 days left",
    "documents": "  • Sales register / sales invoices\n  • Purchase register / purchase invoices",
    "document": "Sales register / sales invoices", "received_on": "04-12-2026 11:30 (WhatsApp)",
    "work_list": "  • GSTR-1 (monthly) – Nov 2026\n  • GSTR-3B (monthly) – Nov 2026",
    "staff_name": "Rahul", "stage": "Waiting for client data",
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
    form = TemplateForm(request.POST or None, instance=instance)
    previewing = request.method == "POST" and request.GET.get("preview")
    if previewing:
        form.is_valid()  # show placeholder errors, save nothing
    elif request.method == "POST" and form.is_valid():
        changes = audit.form_changes(form)
        obj = form.save()
        audit.log(request.user, ActivityLog.Action.UPDATE if tpl else ActivityLog.Action.CREATE, obj, changes)
        messages.success(request, "Template saved. New messages use it from now on.")
        return redirect("comms:templates")
    ctx = {**firm_context(), **SAMPLE}
    preview_subject = fill(form["subject"].value() or "", ctx)
    preview_body = fill(form["body"].value() or "", ctx)
    return render(request, "comms/template_form.html", {
        "form": form, "kind": kind, "channel": channel, "label": KIND_LABELS.get(kind, kind),
        "placeholders": PLACEHOLDERS, "preview_subject": preview_subject, "preview_body": preview_body,
        "is_email": channel == "EMAIL",
    })
