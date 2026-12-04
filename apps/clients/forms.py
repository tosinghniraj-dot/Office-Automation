from django import forms

from apps.accounts.models import Role, User
from apps.clients.models import Client, ClientContact, ClientGroup, CustomField, DigitalSignature, GSTRegistration
from apps.core.forms import StyledFormMixin


def partners_qs():
    return User.objects.filter(is_active=True, role=Role.PARTNER) | User.objects.filter(is_active=True, is_superuser=True)


def managers_qs():
    return User.objects.filter(is_active=True, role__in=[Role.PARTNER, Role.MANAGER, Role.SENIOR])


class ClientForm(StyledFormMixin, forms.ModelForm):
    new_group = forms.CharField(
        required=False, label="…or new group", help_text="Type a name to create a new group.",
    )

    class Meta:
        model = Client
        fields = [
            "file_no", "name", "trade_name", "constitution", "status", "group", "new_group",
            "pan", "tan", "cin", "llpin", "date_of_incorporation",
            "address", "city", "state", "pincode", "email", "mobile",
            "tax_audit_applicable", "statutory_audit_applicable",
            "partner_in_charge", "manager", "primary_staff", "onboarded_on",
            "billing_basis", "monthly_fee", "hourly_rate", "reminders_enabled",
            "whatsapp_opt_in", "whatsapp_opt_in_source", "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["partner_in_charge"].queryset = partners_qs().distinct()
        self.fields["manager"].queryset = managers_qs()
        self.fields["primary_staff"].queryset = User.objects.filter(is_active=True)
        for f in ("group", "partner_in_charge", "manager", "primary_staff"):
            self.fields[f].empty_label = "— none —"
        # office-defined extra fields (Masters → Custom client fields)
        self.custom_fields = list(CustomField.objects.filter(is_active=True))
        for cf in self.custom_fields:
            self.fields[cf.key] = cf.form_field()
            self.initial.setdefault(cf.key, (self.instance.custom_data or {}).get(cf.key))
        self._style_custom()

    def _style_custom(self):
        from apps.core.forms import DateInput

        for cf in self.custom_fields:
            f = self.fields[cf.key]
            w = f.widget
            if isinstance(f, forms.DateField):
                f.widget = w = DateInput()
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "form-check-input")
            elif isinstance(w, forms.Select):
                w.attrs.setdefault("class", "form-select")
            else:
                w.attrs.setdefault("class", "form-control")

    def clean_file_no(self):
        return self._upper("file_no")

    def clean_pan(self):
        return self._upper("pan")

    def clean_tan(self):
        return self._upper("tan")

    def clean_cin(self):
        return self._upper("cin")

    def clean_llpin(self):
        return self._upper("llpin")

    def clean(self):
        data = super().clean()
        name = (data.get("new_group") or "").strip()
        if name:
            data["group"] = ClientGroup.objects.get_or_create(name=name)[0]
            self.instance.group = data["group"]
        custom = dict(self.instance.custom_data or {})
        for cf in self.custom_fields:
            value = data.get(cf.key)
            custom[cf.key] = value.isoformat() if hasattr(value, "isoformat") else (
                float(value) if value is not None and cf.kind == CustomField.Kind.NUMBER else value)
        self.instance.custom_data = custom
        return data


class CustomFieldForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CustomField
        fields = ["label", "kind", "choices", "help_text", "required", "order", "is_active"]


class GSTRegistrationForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = GSTRegistration
        fields = ["gstin", "scheme", "trade_name", "registered_on", "is_active", "cancelled_on", "notes"]

    def clean_gstin(self):
        return self._upper("gstin")


class ContactForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = ClientContact
        fields = ["name", "designation", "mobile", "email", "is_primary"]


class DSCForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = DigitalSignature
        fields = [
            "holder_name", "holder_pan", "dsc_class", "purpose", "issued_by", "valid_from", "valid_until",
            "custody", "token_location", "notes",
        ]

    def clean_holder_pan(self):
        return self._upper("holder_pan")


class ClientImportForm(forms.Form):
    file = forms.FileField(
        label="Client list (Excel .xlsx or .csv)",
        widget=forms.ClearableFileInput(attrs={"accept": ".xlsx,.csv"}),
    )
    check_only = forms.BooleanField(
        required=False, initial=True, label="Check only — show what would be imported, save nothing",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def clean_file(self):
        f = self.cleaned_data["file"]
        name = f.name.lower()
        if not (name.endswith(".xlsx") or name.endswith(".csv")):
            raise forms.ValidationError("Upload an Excel (.xlsx) or CSV file.")
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError("File is larger than 5 MB.")
        return f
