from django import forms
from django.utils.translation import gettext_lazy as _


def _current_password(*, autofocus: bool = False) -> forms.CharField:
    return forms.CharField(
        label=_("Password"),
        strip=False,
        # Never renders the submitted value.
        widget=forms.PasswordInput(
            attrs={"autocomplete": "current-password", "autofocus": autofocus}
        ),
    )


class SignInForm(forms.Form):
    sign_in_name = forms.CharField(
        label=_("Sign-in name"),
        widget=forms.TextInput(
            attrs={"autocomplete": "username", "autocapitalize": "none", "autofocus": True}
        ),
    )
    password = _current_password()


class UnlockForm(forms.Form):
    password = _current_password(autofocus=True)
