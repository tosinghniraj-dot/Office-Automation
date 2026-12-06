"""Who may see a client's portal logins: a Partner always; otherwise the staff assigned to that client."""
from django.conf import settings
from django.db.models import Q

from apps.clients.models import Client


def client_filter(user):
    """Q over Client for the clients whose logins `user` may use."""
    if user.is_partner:
        return Q()
    from apps.work.models import OPEN_STAGES

    return (Q(manager=user) | Q(primary_staff=user) | Q(partner_in_charge=user)
            | Q(services__assigned_to=user) | Q(services__reviewer=user)
            | Q(tasks__assigned_to=user, tasks__stage__in=OPEN_STAGES)
            | Q(tasks__reviewer=user, tasks__stage__in=OPEN_STAGES))


def clients_for(user):
    qs = Client.objects.filter(client_filter(user))
    if not user.is_partner:
        qs = qs.exclude(status=Client.Status.INACTIVE)
    return qs.distinct()


def can_use(user, client):
    return user.is_authenticated and clients_for(user).filter(pk=client.pk).exists()


def is_safe_channel(request):
    """Passwords are shown only over HTTPS, or on the server PC itself (loopback, never on the network)."""
    if request.is_secure():
        return True
    if not getattr(settings, "VAULT_REQUIRE_HTTPS", True):
        return True
    return request.META.get("REMOTE_ADDR") in ("127.0.0.1", "::1")
