from django import forms

from apps.comms.models import MailSettings, MessageTemplate, StaffAlertSettings, WhatsAppSettings
from apps.core.forms import StyledFormMixin


class MailSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = MailSettings
        fields = ["enabled", "test_mode", "test_address", "provider", "smtp_host", "smtp_port", "username",
                  "from_name", "reply_to", "bcc_office", "send_from_hour", "send_until_hour", "daily_limit",
                  "daily_report_enabled", "daily_report_hour", "daily_report_to",
                  "read_enabled", "imap_host", "imap_folder", "read_every_minutes", "save_attachments",
                  "attachment_limit_mb"]


class TemplateForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = MessageTemplate
        fields = ["subject", "body", "wa_template_name", "wa_language", "dlt_template_id"]
        widgets = {"body": forms.Textarea(attrs={"rows": 12})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.channel != "SMS":
            del self.fields["dlt_template_id"]
        if self.instance.channel != "WHATSAPP":
            del self.fields["wa_template_name"], self.fields["wa_language"]
        else:
            self.fields["wa_template_name"].widget.attrs["placeholder"] = "e.g. data_reminder"
            self.fields["wa_language"].required = False

    def clean_wa_template_name(self):
        return (self.cleaned_data.get("wa_template_name") or "").strip()

    def clean_wa_language(self):
        return (self.cleaned_data.get("wa_language") or "").strip() or "en"


class WhatsAppSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = WhatsAppSettings
        fields = ["enabled", "test_mode", "test_number", "phone_number_id", "business_account_id", "api_version",
                  "send_from_hour", "send_until_hour", "daily_limit"]


class TestWhatsAppForm(StyledFormMixin, forms.Form):
    to = forms.CharField(label="Send a test WhatsApp to (10-digit mobile)", max_length=15)


class TestEmailForm(StyledFormMixin, forms.Form):
    to = forms.EmailField(label="Send a test email to")


class RecordEmailForm(StyledFormMixin, forms.Form):
    """Client mail → In-Out register."""

    client = forms.ModelChoiceField(queryset=None, label="Client")
    document_type = forms.ModelChoiceField(queryset=None, label="Document")
    period_key = forms.CharField(label="For period (optional)", required=False, max_length=10,
                                 widget=forms.TextInput(attrs={"placeholder": "e.g. 2026-11"}))

    def __init__(self, *args, **kwargs):
        from apps.clients.models import Client
        from apps.work.models import DocumentType

        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Client.objects.filter(status=Client.Status.ACTIVE)
        self.fields["document_type"].queryset = DocumentType.objects.filter(is_active=True)

    def clean_period_key(self):
        key = (self.cleaned_data.get("period_key") or "").strip().upper()
        if key:
            from apps.compliance.engine import parse_period_key

            try:
                parse_period_key(key)
            except ValueError as exc:
                raise forms.ValidationError(str(exc))
        return key


class StaffAlertSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = StaffAlertSettings
        fields = ["work_ready", "review_request", "returned", "morning_list", "morning_hour",
                  "sms_enabled", "sms_test_mode", "sms_test_mobile", "dlt_entity_id", "sender_id",
                  "gateway_url", "gateway_method", "gateway_params", "gateway_key_header", "success_text",
                  "send_from_hour", "send_until_hour", "daily_limit"]
        widgets = {"gateway_params": forms.Textarea(attrs={"rows": 6, "class": "form-control mono"})}


class TestSmsForm(StyledFormMixin, forms.Form):
    to = forms.CharField(label="Send a test SMS to (10-digit mobile)", max_length=15)
