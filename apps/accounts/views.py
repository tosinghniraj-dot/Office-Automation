from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordChangeForm
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import DetailView, ListView

from apps.accounts.forms import LoginForm, StaffCreateForm, StaffUpdateForm, StyledSetPasswordForm
from apps.accounts.models import Role, User
from apps.core import audit
from apps.core.forms import StyledFormMixin
from apps.core.models import ActivityLog
from apps.core.permissions import PartnerRequired
from apps.core.views_base import AuditCreateView, AuditUpdateView


MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15


class LoginView(auth_views.LoginView):
    """Sign-in with lock-out: 5 wrong passwords in a row lock the account for 15 minutes."""

    template_name = "registration/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def _account(self):
        name = (self.request.POST.get("username") or "").strip()
        return User.objects.filter(username__iexact=name).first() if name else None

    def post(self, request, *args, **kwargs):
        acct = self._account()
        if acct and acct.locked_until and acct.locked_until > timezone.now():
            mins = max(1, int((acct.locked_until - timezone.now()).total_seconds() // 60) + 1)
            form = self.authentication_form(request, data=None)
            form.lock_message = (f"Too many wrong passwords. This account is locked for {mins} more minute"
                                 f"{'s' if mins != 1 else ''}. Ask the Partner if you have forgotten the password.")
            return self.render_to_response(self.get_context_data(form=form))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        acct = self._account()
        if acct:
            acct.failed_logins += 1
            fields = ["failed_logins"]
            if acct.failed_logins >= MAX_FAILED_LOGINS:
                acct.locked_until = timezone.now() + timedelta(minutes=LOCK_MINUTES)
                acct.failed_logins = 0
                fields.append("locked_until")
                audit.log(None, ActivityLog.Action.OTHER, acct, model="Staff Member",
                          note=f"Account locked for {LOCK_MINUTES} minutes after {MAX_FAILED_LOGINS} wrong passwords")
            acct.save(update_fields=fields)
        return super().form_invalid(form)

    def form_valid(self, form):
        user = form.get_user()
        if user.failed_logins or user.locked_until:
            user.failed_logins, user.locked_until = 0, None
            user.save(update_fields=["failed_logins", "locked_until"])
        response = super().form_valid(form)
        if form.cleaned_data.get("remember"):
            self.request.session.set_expiry(60 * 60 * 24 * 14)  # two weeks on this computer
        audit.log(self.request.user, ActivityLog.Action.LOGIN, self.request.user, model="Staff Member")
        return response


class StyledPasswordChangeForm(StyledFormMixin, PasswordChangeForm):
    pass


def password_change(request):
    form = StyledPasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        audit.log(user, ActivityLog.Action.UPDATE, user, {"password": ["•••", "•••"]}, note="Changed own password")
        messages.success(request, "Your password has been changed.")
        return redirect("dashboard")
    return render(request, "accounts/password_change.html", {"form": form})


class StaffList(ListView):
    model = User
    template_name = "accounts/staff_list.html"
    context_object_name = "staff"

    def get_queryset(self):
        qs = User.objects.annotate(
            n_clients=Count("assigned_services__client", distinct=True,
                            filter=Q(assigned_services__effective_to__isnull=True)),
        ).select_related("reports_to")
        show = self.request.GET.get("show", "active")
        if show == "active":
            qs = qs.filter(is_active=True)
        elif show == "left":
            qs = qs.filter(is_active=False)
        return qs

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["show"] = self.request.GET.get("show", "active")
        ctx["roles"] = Role
        ctx["n_active"] = User.objects.filter(is_active=True).count()
        return ctx


class StaffDetail(DetailView):
    model = User
    template_name = "accounts/staff_detail.html"
    context_object_name = "member"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["services"] = (
            self.object.assigned_services.filter(effective_to__isnull=True)
            .select_related("client", "service", "gst_registration")
        )
        ctx["review_services"] = self.object.review_services.filter(effective_to__isnull=True).count()
        return ctx


class StaffCreate(PartnerRequired, AuditCreateView):
    model = User
    form_class = StaffCreateForm
    template_name = "accounts/staff_form.html"
    success_message = "Staff member {obj} added. They can now sign in."

    def get_success_url(self):
        return reverse("accounts:detail", args=[self.object.pk])


class StaffUpdate(PartnerRequired, AuditUpdateView):
    model = User
    form_class = StaffUpdateForm
    template_name = "accounts/staff_form.html"
    success_message = "Details of {obj} saved."

    def get_success_url(self):
        return reverse("accounts:detail", args=[self.object.pk])

    def form_valid(self, form):
        if form.instance.pk == self.request.user.pk and not form.cleaned_data.get("is_active"):
            form.add_error("is_active", "You cannot switch off your own access.")
            return self.form_invalid(form)
        if form.instance.pk == self.request.user.pk and form.cleaned_data.get("role") != Role.PARTNER \
                and not self.request.user.is_superuser:
            form.add_error("role", "You cannot remove your own Partner role.")
            return self.form_invalid(form)
        return super().form_valid(form)


def staff_set_password(request, pk):
    if not request.user.can_manage_staff:
        messages.error(request, "Only a Partner can reset passwords.")
        return redirect("accounts:list")
    member = get_object_or_404(User, pk=pk)
    form = StyledSetPasswordForm(member, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        User.objects.filter(pk=member.pk).update(failed_logins=0, locked_until=None)  # also unlocks
        audit.log(request.user, ActivityLog.Action.UPDATE, member, {"password": ["•••", "•••"]},
                  note="Password reset by Partner")
        messages.success(request, f"New password set for {member}. Ask them to change it after signing in.")
        return redirect("accounts:detail", pk=member.pk)
    return render(request, "accounts/set_password.html", {"form": form, "member": member})


staff_create = StaffCreate.as_view()
staff_update = StaffUpdate.as_view()
login_view = LoginView.as_view()
logout_view = auth_views.LogoutView.as_view(next_page=reverse_lazy("login"))
