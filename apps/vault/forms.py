from django import forms

from apps.core.forms import StyledFormMixin
from apps.vault.models import Credential, Portal


class PasswordInput(forms.PasswordInput):
    def __init__(self):
        super().__init__(attrs={"autocomplete": "new-password", "spellcheck": "false"}, render_value=False)


class CredentialForm(StyledFormMixin, forms.ModelForm):
    password = forms.CharField(
        label="Password", required=False, max_length=256, widget=PasswordInput(), strip=False,
        help_text="Write-only: nobody sees it here. Leave blank to keep the saved password.")

    class Meta:
        model = Credential
        fields = ["client", "portal", "label", "login_id", "registered_mobile", "registered_email", "notes"]

    def __init__(self, *a, clients=None, **kw):
        super().__init__(*a, **kw)
        self.fields["client"].queryset = clients.order_by("name")
        self.fields["portal"].queryset = Portal.objects.filter(is_active=True)
        if self.instance.pk:  # client and portal of a saved login do not change (the encryption is bound to them)
            for f in ("client", "portal", "label"):
                self.fields[f].disabled = True
        else:
            self.fields["password"].required = True
            self.fields["password"].help_text = "Write-only: stored encrypted; shown later only with a reason."

    def clean_notes(self):
        notes = self.cleaned_data.get("notes", "")
        if any(w in notes.lower() for w in ("password", "pwd", "otp", "pin ", "passcode")):
            raise forms.ValidationError("Do not write passwords, OTPs or PINs in the notes.")
        return notes


class RevealForm(forms.Form):
    reason = forms.CharField(min_length=3, max_length=200)
    action = forms.ChoiceField(choices=[("VIEW", "View"), ("COPY", "Copy")], required=False)


class SetupForm(StyledFormMixin, forms.Form):
    passphrase = forms.CharField(label="Recovery passphrase", widget=PasswordInput(), strip=False,
                                 help_text="At least 12 characters — a short sentence. Write it on paper and keep it "
                                           "in the office safe. Without it, a PC failure loses every saved password.")
    confirm = forms.CharField(label="Type it again", widget=PasswordInput(), strip=False)

    def clean(self):
        d = super().clean()
        if d.get("passphrase") and d.get("passphrase") != d.get("confirm"):
            self.add_error("confirm", "The two do not match.")
        return d


class UnlockForm(StyledFormMixin, forms.Form):
    password = forms.CharField(label="Your sign-in password", widget=PasswordInput(), strip=False, required=False)
    passphrase = forms.CharField(label="…or the recovery passphrase", widget=PasswordInput(), strip=False,
                                 required=False, help_text="Needed on a new PC or after Windows is reinstalled.")


class ChangePassphraseForm(SetupForm):
    current = forms.CharField(label="Current recovery passphrase", widget=PasswordInput(), strip=False)
    field_order = ["current", "passphrase", "confirm"]


class ImportForm(forms.Form):
    file = forms.FileField(label="Completed template (.xlsx)")


class PortalForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Portal
        fields = ["name", "code", "url", "login_hint", "order", "is_active"]
