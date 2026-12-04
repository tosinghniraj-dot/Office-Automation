from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied


class _RoleRequired(AccessMixin):
    def has_role(self, user):  # pragma: no cover - overridden
        return False

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not self.has_role(request.user):
            raise PermissionDenied("Your role does not allow this action.")
        return super().dispatch(request, *args, **kwargs)


class MasterEditorRequired(_RoleRequired):
    """Partner or Manager."""

    def has_role(self, user):
        return user.can_edit_masters


class PartnerRequired(_RoleRequired):
    def has_role(self, user):
        return user.is_partner
