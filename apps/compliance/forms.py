from django import forms

from apps.accounts.models import User
from apps.compliance.models import ClientService, DueDateOverride, Service
from apps.core.forms import StyledFormMixin


class ServiceForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Service
        fields = [
            "code", "name", "category", "frequency", "level", "gst_schemes", "is_statutory", "form_name",
            "law_reference", "due_month_offset", "due_day", "year_end_month_offset", "year_end_due_day",
            "qrmp_state_day", "description", "standard_minutes", "required_skill", "min_level",
            "data_needed_from_client", "reminder_days", "documents_needed", "is_billable", "sort_order", "is_active",
        ]
        labels = {
            "due_month_offset": "Months after period end",
            "due_day": "Due day",
            "year_end_month_offset": "March period: months after",
            "year_end_due_day": "March period: due day",
            "standard_minutes": "Standard time (minutes)",
            "reminder_days": "Remind client (days before due)",
        }

    def clean_code(self):
        return self._upper("code")

    def clean_gst_schemes(self):
        return ",".join(s.strip().upper() for s in (self.cleaned_data.get("gst_schemes") or "").split(",") if s.strip())


class ClientServiceForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = ClientService
        fields = ["service", "gst_registration", "assigned_to", "reviewer", "effective_from", "effective_to", "notes"]

    def __init__(self, *args, client=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.client = client or self.instance.client
        self.instance.client = self.client
        self.fields["service"].queryset = Service.objects.filter(is_active=True)
        self.fields["gst_registration"].queryset = self.client.gst_registrations.all()
        self.fields["gst_registration"].required = False
        self.fields["gst_registration"].help_text = "Only for GST services."
        staff = User.objects.filter(is_active=True)
        self.fields["assigned_to"].queryset = staff
        self.fields["reviewer"].queryset = staff

    def validate_unique(self):
        # The model's unique constraints include `client`, which is not a form field.
        try:
            self.instance.validate_constraints()
        except forms.ValidationError:
            self.add_error("service", "This service is already set up for this client (and GSTIN).")


class SuggestServicesForm(StyledFormMixin, forms.Form):
    assigned_to = forms.ModelChoiceField(queryset=User.objects.filter(is_active=True), required=False)
    reviewer = forms.ModelChoiceField(queryset=User.objects.filter(is_active=True), required=False)
    effective_from = forms.DateField(help_text="First period the office handles")


class OverrideForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = DueDateOverride
        fields = ["service", "period_key", "state", "due_date", "reference", "notes"]

    def clean_period_key(self):
        return self._upper("period_key")
