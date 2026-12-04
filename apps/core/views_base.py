"""Create / update / delete views that write the audit trail and show a toast message."""
from django.contrib import messages
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import CreateView, DeleteView, UpdateView

from apps.core import audit
from apps.core.models import ActivityLog


class AuditCreateView(CreateView):
    success_message = "Saved."

    def form_valid(self, form):
        response = super().form_valid(form)
        audit.log(self.request.user, ActivityLog.Action.CREATE, self.object, audit.form_changes(form))
        messages.success(self.request, self.success_message.format(obj=self.object))
        return response


class AuditUpdateView(UpdateView):
    success_message = "Changes saved."

    def form_valid(self, form):
        changes = audit.form_changes(form)
        response = super().form_valid(form)
        if changes:
            audit.log(self.request.user, ActivityLog.Action.UPDATE, self.object, changes)
            messages.success(self.request, self.success_message.format(obj=self.object))
        else:
            messages.info(self.request, "Nothing was changed.")
        return response


class AuditDeleteView(DeleteView):
    success_message = "Deleted."
    template_name = "core/confirm_delete.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ref = self.request.META.get("HTTP_REFERER", "")
        safe = url_has_allowed_host_and_scheme(ref, allowed_hosts={self.request.get_host()})
        ctx.setdefault("back", ref if ref and safe else reverse("dashboard"))
        return ctx

    def form_valid(self, form):
        obj = self.get_object()
        audit.log(self.request.user, ActivityLog.Action.DELETE, obj)
        messages.success(self.request, self.success_message.format(obj=obj))
        return super().form_valid(form)
