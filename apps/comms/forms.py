from django import forms

from apps.comms.models import MailSettings, MessageTemplate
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
        fields = ["subject", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 12})}


class TestEmailForm(StyledFormMixin, forms.Form):
    to = forms.EmailField(label="Send a test email to")
