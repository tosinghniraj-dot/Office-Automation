from pathlib import Path

from django import forms

from apps.accounts.models import User
from apps.clients.models import Client, GSTRegistration
from apps.core.forms import StyledFormMixin
from apps.notices.models import Hearing, Notice, NoticeDocument

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class NoticeForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Notice
        fields = ["client", "gst_registration", "law", "category", "title", "form_no", "section", "reference_no", "din",
                  "period", "authority", "issued_on", "received_on", "mode", "reply_due", "extended_to",
                  "tax_amount", "interest", "penalty", "risk", "assigned_to", "partner", "summary", "our_view"]
        widgets = {"issued_on": DATE, "received_on": DATE, "reply_due": DATE, "extended_to": DATE,
                   "summary": forms.Textarea(attrs={"rows": 4}), "our_view": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Client.objects.filter(status=Client.Status.ACTIVE) if not self.instance.pk \
            else Client.objects.all()
        self.fields["gst_registration"].queryset = GSTRegistration.objects.select_related("client")
        self.fields["gst_registration"].label_from_instance = lambda r: f"{r.gstin} – {r.client.name}"
        staff = User.objects.filter(is_active=True)
        self.fields["assigned_to"].queryset = staff
        self.fields["partner"].queryset = staff.filter(role__in=["PARTNER", "MANAGER"]) | staff.filter(is_superuser=True)
        for f in ("issued_on", "received_on", "reply_due", "extended_to"):
            self.fields[f].input_formats = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"]


class ReplyForm(StyledFormMixin, forms.Form):
    filed_on = forms.DateField(label="Reply filed on", widget=DATE, input_formats=["%Y-%m-%d"])
    ack = forms.CharField(label="Acknowledgement / reference no.", max_length=80)
    note = forms.CharField(label="Note (optional)", max_length=150, required=False)


class HearingForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Hearing
        fields = ["on", "at_time", "mode", "attended_by", "venue"]
        widgets = {"on": DATE, "at_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["attended_by"].queryset = User.objects.filter(is_active=True)
        self.fields["on"].input_formats = ["%Y-%m-%d"]


class OrderForm(StyledFormMixin, forms.Form):
    on = forms.DateField(label="Order dated", widget=DATE, input_formats=["%Y-%m-%d"])
    ref = forms.CharField(label="Order no. / DIN", max_length=80, required=False)
    amount = forms.DecimalField(label="Demand confirmed (₹)", max_digits=14, decimal_places=2, required=False,
                                min_value=0)
    appeal_due = forms.DateField(label="Appeal to be filed by (blank = default)", widget=DATE, required=False,
                                 input_formats=["%Y-%m-%d"])
    outcome = forms.CharField(label="Outcome in brief", max_length=500, widget=forms.Textarea(attrs={"rows": 2}))


class DocumentForm(StyledFormMixin, forms.Form):
    kind = forms.ChoiceField(choices=NoticeDocument.Kind.choices, label="Document")
    file = forms.FileField(label="File")

    def clean_file(self):
        f = self.cleaned_data["file"]
        if Path(f.name).suffix.lower() not in NoticeDocument.ALLOWED:
            raise forms.ValidationError("Allowed: " + ", ".join(NoticeDocument.ALLOWED))
        if f.size > NoticeDocument.MAX_MB * 1024 * 1024:
            raise forms.ValidationError(f"Larger than {NoticeDocument.MAX_MB} MB.")
        return f
