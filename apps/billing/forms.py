from django import forms
from django.forms import inlineformset_factory

from apps.billing.models import BillingSettings, Invoice, InvoiceLine, Receipt, ServiceRate, TallySettings
from apps.clients.models import Client
from apps.core.forms import StyledFormMixin


class MonthField(forms.CharField):
    def __init__(self, **kw):
        kw.setdefault("widget", forms.TextInput(attrs={"type": "month"}))
        super().__init__(**kw)

    def clean(self, value):
        value = super().clean(value)
        try:
            y, m = (int(x) for x in value.split("-"))
            assert 2000 <= y <= 2100 and 1 <= m <= 12
        except Exception:
            raise forms.ValidationError("Choose a month.")
        return y, m


class NewInvoiceForm(StyledFormMixin, forms.Form):
    client = forms.ModelChoiceField(queryset=Client.objects.exclude(status="INACTIVE").order_by("name"))
    month = MonthField(label="Fees for the month")
    blank = forms.BooleanField(required=False, label="Start with no lines (I will type them)")


class BulkDraftForm(StyledFormMixin, forms.Form):
    month = MonthField(label="Month")


class InvoiceForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Invoice
        fields = ["date", "gst_registration", "billing_month", "notes"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["gst_registration"].queryset = self.instance.client.gst_registrations.filter(is_active=True)
        self.fields["notes"].widget.attrs["rows"] = 2


class LineForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = InvoiceLine
        fields = ["description", "sac", "quantity", "rate", "gst_rate", "is_reimbursement"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in ("sac", "quantity", "rate", "gst_rate"):
            self.fields[f].widget.attrs["class"] = "form-control form-control-sm"
        self.fields["description"].widget.attrs["class"] = "form-control form-control-sm"

    def clean(self):
        data = super().clean()
        if data.get("quantity") is not None and data["quantity"] <= 0:
            self.add_error("quantity", "Above zero.")
        if data.get("rate") is not None and data["rate"] < 0:
            self.add_error("rate", "Not negative.")
        return data


LineFormSet = inlineformset_factory(Invoice, InvoiceLine, form=LineForm, extra=2, can_delete=True)


class CancelForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(max_length=200, label="Reason for cancelling")


class ReceiptForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Receipt
        fields = ["client", "date", "amount", "tds", "mode", "reference", "notes"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["client"].queryset = Client.objects.order_by("name")
        self.fields["tds"].required = False

    def clean_tds(self):
        return self.cleaned_data.get("tds") or 0


class BillingSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = BillingSettings
        fields = ["invoice_prefix", "receipt_prefix", "number_digits", "gst_rate", "default_sac",
                  "standard_hourly_rate", "payment_days", "signatory", "bank_details", "terms"]


class ServiceRateForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = ServiceRate
        fields = ["sac", "fee"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            f.widget.attrs["class"] = "form-control form-control-sm"


class TallySettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = TallySettings
        exclude = []


class TallyExportForm(StyledFormMixin, forms.Form):
    WHAT = [("vouchers", "Invoices and receipts (vouchers)"), ("invoices", "Invoices only"),
            ("receipts", "Receipts only"), ("ledgers", "Client ledgers (masters)")]
    what = forms.ChoiceField(label="Export", choices=WHAT, initial="vouchers")
    date_from = forms.DateField(label="From", widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="To", widget=forms.DateInput(attrs={"type": "date"}))
    include_earlier = forms.BooleanField(
        label="Include vouchers already exported", required=False,
        help_text="Normally left unticked: Tally would enter a voucher twice if the same file is imported again.")
    firm_ledgers = forms.BooleanField(
        label="With the firm's own ledgers (fees, GST, bank, TDS…)", required=False, initial=True,
        help_text="For ledgers only. Ledgers that already exist in Tally are reported as errors and left unchanged.")

    def clean(self):
        d = super().clean()
        if d.get("date_from") and d.get("date_to"):
            if d["date_from"] > d["date_to"]:
                self.add_error("date_to", "Must be on or after the From date.")
            elif (d["date_to"] - d["date_from"]).days > 400:
                self.add_error("date_to", "At most about one year at a time.")
        return d
