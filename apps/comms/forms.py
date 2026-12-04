from django import forms

from apps.comms.models import MailSettings, MessageTemplate, WhatsAppSettings
from apps.core.forms import StyledFormMixin


class MailSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = MailSettings
        fields = ["enabled", "test_mode", "test_address", "provider", "smtp_host", "smtp_port", "username",
                  "from_name", "reply_to", "bcc_office", "send_from_hour", "send_until_hour", "daily_limit",
                  "daily_report_enabled", "daily_report_hour", "daily_report_to"]


class TemplateForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = MessageTemplate
        fields = ["subject", "body", "wa_template_name", "wa_language"]
        widgets = {"body": forms.Textarea(attrs={"rows": 12})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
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
