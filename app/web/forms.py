from django import forms
from django.utils.translation import gettext_lazy as _


class SignInForm(forms.Form):
    sign_in_name = forms.CharField(
        label=_("Sign-in name"),
        widget=forms.TextInput(
            attrs={"autocomplete": "username", "autocapitalize": "none", "autofocus": True}
        ),
    )
    password = forms.CharField(
        label=_("Password"),
        strip=False,
        # Never renders the submitted value.
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
