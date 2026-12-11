from django import forms
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password

from apps.accounts.models import User
from apps.core.forms import StyledFormMixin

STAFF_FIELDS = [
    "first_name", "last_name", "username", "email", "mobile", "alert_channel", "role", "designation", "employee_code",
    "reports_to", "date_of_joining", "level", "skills", "min_daily_hours", "cost_rate_per_hour",
]


class LoginForm(AuthenticationForm):
    remember = forms.BooleanField(required=False)


class AlertChannelDefault:
    def clean_alert_channel(self):
        return self.cleaned_data.get("alert_channel") or "EMAIL"


class StaffCreateForm(AlertChannelDefault, StyledFormMixin, forms.ModelForm):
    password1 = forms.CharField(label="Password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Repeat password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    class Meta:
        model = User
        fields = STAFF_FIELDS
        widgets = {"skills": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["alert_channel"].required = False
        self.fields["reports_to"].queryset = User.objects.filter(is_active=True)
        self.fields["employee_code"].required = False

    def clean_employee_code(self):
        return (self.cleaned_data.get("employee_code") or "").strip().upper() or None

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two passwords do not match.")
        elif p1:
            user = User(username=data.get("username", ""), first_name=data.get("first_name", ""),
                        last_name=data.get("last_name", ""), email=data.get("email", ""))
            try:
                validate_password(p1, user)
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user


class StaffUpdateForm(AlertChannelDefault, StyledFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = STAFF_FIELDS + ["is_active", "date_of_leaving"]
        widgets = {"skills": forms.CheckboxSelectMultiple}
        labels = {"is_active": "Can sign in (active)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["alert_channel"].required = False
        self.fields["reports_to"].queryset = User.objects.filter(is_active=True).exclude(pk=self.instance.pk)

    def clean_employee_code(self):
        return (self.cleaned_data.get("employee_code") or "").strip().upper() or None

    def clean(self):
        data = super().clean()
        if data.get("date_of_leaving") and data.get("is_active"):
            self.add_error("is_active", "A staff member with a leaving date should not be able to sign in.")
        return data


class StyledSetPasswordForm(StyledFormMixin, SetPasswordForm):
    pass
