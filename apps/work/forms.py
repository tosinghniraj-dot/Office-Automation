from django import forms
from django.utils import timezone

from apps.accounts.models import StaffLeave, User
from apps.clients.models import Client
from apps.compliance.models import ClientService
from apps.core.forms import StyledFormMixin
from apps.core.models import OfficeSettings
from apps.work.models import DocumentType, InOutEntry, Task, TimeEntry


class InOutForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = InOutEntry
        fields = ["client", "direction", "mode", "document_type", "period_key", "description"]
        labels = {"period_key": "For period (optional)", "document_type": "Document"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Client.objects.filter(status=Client.Status.ACTIVE)
        self.fields["document_type"].queryset = DocumentType.objects.filter(is_active=True)

    def clean_period_key(self):
        key = self._upper("period_key")
        if key:
            from apps.compliance.engine import parse_period_key

            try:
                parse_period_key(key)
            except ValueError as exc:
                raise forms.ValidationError(str(exc))
        return key


class OverrideAllocationForm(StyledFormMixin, forms.Form):
    assigned_to = forms.ModelChoiceField(User.objects.filter(is_active=True), label="Allocate to")
    reason = forms.CharField(max_length=150, help_text="Why this person (recorded and locks the allocation).")


class TimeEntryForm(StyledFormMixin, forms.ModelForm):
    hours = forms.IntegerField(min_value=0, max_value=16, initial=0)
    mins = forms.IntegerField(label="Minutes", min_value=0, max_value=59, initial=0)

    class Meta:
        model = TimeEntry
        fields = ["date", "client", "task", "hours", "mins", "description", "billable"]
        labels = {"task": "Task (optional)", "client": "Client (blank = office / internal work)"}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Client.objects.filter(status=Client.Status.ACTIVE)
        self.fields["client"].required = False
        tasks = Task.objects.select_related("client", "service").order_by("-due_date")
        if user is not None:
            tasks = tasks.filter(assigned_to=user)
        self.fields["task"].queryset = tasks[:300] if not self.is_bound else tasks
        self.fields["task"].required = False
        if self.instance.pk:
            self.initial["hours"], self.initial["mins"] = divmod(self.instance.minutes, 60)

    def clean_date(self):
        d = self.cleaned_data["date"]
        if d > timezone.localdate():
            raise forms.ValidationError("Time cannot be logged for a future date.")
        return d

    def clean(self):
        data = super().clean()
        minutes = (data.get("hours") or 0) * 60 + (data.get("mins") or 0)
        if minutes <= 0:
            raise forms.ValidationError("Enter the time spent.")
        self.instance.minutes = minutes
        task = data.get("task")
        if task and not data.get("client"):
            data["client"] = task.client
            self.instance.client = task.client
        if task and data.get("client") and task.client_id != data["client"].pk:
            self.add_error("task", "This task belongs to another client.")
        return data


class LeaveForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = StaffLeave
        fields = ["user", "start", "end", "reason"]
        labels = {"user": "Staff member"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.objects.filter(is_active=True)


class DocumentTypeForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = DocumentType
        fields = ["name", "keywords", "services", "order", "is_active"]
        widgets = {"services": forms.CheckboxSelectMultiple}


class ManualTaskForm(StyledFormMixin, forms.Form):
    """A task outside the periodic calendar, e.g. CMA data, a certificate, a notice reply."""
    client_service = forms.ModelChoiceField(ClientService.objects.none(), label="Client · service")
    title = forms.CharField(max_length=60, help_text="e.g. 'CMA for SBI renewal', 'Net worth certificate'")
    due_date = forms.DateField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client_service"].queryset = ClientService.objects.filter(
            client__status="ACTIVE").select_related("client", "service").order_by("client__name", "service__name")
        self.fields["client_service"].label_from_instance = lambda cs: f"{cs.client.name} · {cs}"


class OfficeSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = OfficeSettings
        fields = ["automation_enabled", "task_start_date", "task_horizon_days", "weight_skill",
                  "weight_availability", "weight_affinity", "weight_cost", "server_port"]

    def clean(self):
        data = super().clean()
        if sum(data.get(k) or 0 for k in ("weight_skill", "weight_availability", "weight_affinity", "weight_cost")) == 0:
            raise forms.ValidationError("At least one allocation weight must be more than zero.")
        return data
