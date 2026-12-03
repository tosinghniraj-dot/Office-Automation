from django import forms

from apps.core.models import FirmProfile


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None):
        super().__init__(attrs=attrs, format="%Y-%m-%d")


class StyledFormMixin:
    """Gives every widget the theme's Bootstrap classes and turns date fields into date pickers."""

    UPPER_FIELDS = ("pan", "gstin", "tan", "cin", "llpin", "file_no", "holder_pan", "period_key", "code")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            w = field.widget
            if isinstance(field, forms.DateField) and not isinstance(w, DateInput):
                field.widget = w = DateInput()
            if isinstance(w, (forms.CheckboxInput,)):
                w.attrs.setdefault("class", "form-check-input")
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs.setdefault("class", "form-select")
            elif isinstance(w, forms.Textarea):
                w.attrs.setdefault("class", "form-control")
                w.attrs.setdefault("rows", 3)
            elif not isinstance(w, (forms.RadioSelect, forms.CheckboxSelectMultiple, forms.FileInput)):
                w.attrs.setdefault("class", "form-control")
            if name in self.UPPER_FIELDS:
                w.attrs.setdefault("style", "text-transform: uppercase")
                w.attrs.setdefault("autocomplete", "off")
                w.attrs.setdefault("spellcheck", "false")

    def _upper(self, name):
        return (self.cleaned_data.get(name) or "").replace(" ", "").upper()


class FirmProfileForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = FirmProfile
        fields = ["name", "description", "app_name", "frn", "pan", "gstin", "address", "state", "email", "phone"]

    def clean_pan(self):
        return self._upper("pan")

    def clean_gstin(self):
        return self._upper("gstin")
