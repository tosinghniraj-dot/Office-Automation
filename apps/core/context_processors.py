import logging

from django.conf import settings
from django.utils import timezone

from apps.core.india import fy_label, fy_start_year

log = logging.getLogger(__name__)


def shell(request):
    """Brand and navigation data for the app frame. Must never break a page, so errors are swallowed."""
    data = {"app_version": settings.APP_VERSION}
    try:
        from apps.core.models import FirmProfile

        firm = FirmProfile.get()
        data["brand"] = {"name": firm.app_name, "firm": f"{firm.name}, {firm.description}", "firm_short": firm.name}
    except Exception:  # pragma: no cover - only on a broken / unmigrated database
        log.exception("Could not load firm profile")
        data["brand"] = {"name": "Office Automation", "firm": "", "firm_short": ""}

    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        nav = {
            "initials": user.initials,
            "role": "Administrator" if user.is_superuser and not user.role else user.get_role_display(),
            "period": fy_label(fy_start_year(timezone.localdate())),
            "dsc_alerts": 0,
        }
        try:
            from apps.clients.models import DigitalSignature

            nav["dsc_alerts"] = DigitalSignature.expiring(30).count()
        except Exception:  # pragma: no cover
            log.exception("Could not count DSC alerts")
        try:
            from apps.work.models import OPEN_STAGES, OutgoingMessage, Task, TimeEntry

            nav["my_open"] = Task.objects.filter(assigned_to=user, stage__in=OPEN_STAGES[1:]).count()
            if user.can_edit_masters:
                nav["held"] = OutgoingMessage.objects.filter(status=OutgoingMessage.Status.HELD).count()
                from apps.comms.models import WhatsAppInbound

                nav["wa_replies"] = WhatsAppInbound.objects.filter(handled=False).count()
                from apps.comms.models import InboundEmail

                nav["client_mail"] = InboundEmail.objects.filter(status=InboundEmail.Status.NEW).count()
                from apps.billing.models import Invoice

                nav["drafts"] = Invoice.objects.filter(status=Invoice.Status.DRAFT).count()
            from apps.notices.actions import upcoming

            nav["notices_due"] = len(upcoming(user, days=3))
            from apps.vault.access import clients_for
            from apps.vault.models import Credential

            nav["vault_rejected"] = Credential.objects.filter(status="REJECTED", client__in=clients_for(user)).count()
            if user.is_partner:
                nav["unapproved"] = TimeEntry.objects.filter(approved=False).count()
        except Exception:  # pragma: no cover
            log.exception("Could not count work items")
        data["nav"] = nav
    return data
