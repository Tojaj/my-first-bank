import re
from collections.abc import Mapping, Sequence
from typing import Any

from django import forms
from django.conf import settings
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.utils.dates import WEEKDAYS
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from domain.access import PASSWORD_MIN_LENGTH, clean_sign_in_name
from domain.bank_store import EnvelopeSettings
from domain.errors import (
    CommonPassword,
    ControlCharacterError,
    DomainError,
    PasswordMismatch,
    PasswordTooShort,
    SignInNameTaken,
    TextLengthError,
)
from domain.interest import RatePeriod, require_rate_units
from domain.ledger import ItemType
from domain.money import require_positive_amount
from domain.text import NAME_MAX_LENGTH, NOTE_MAX_LENGTH, clean_name
from persistence.overview import EnvelopeRow
from web.changes import (
    AmountField,
    ChangeForm,
    HundredthsField,
    LocalTimeField,
    NameField,
    NoteField,
    ZoneField,
)
from web.rates import PERIOD_LABELS, RATE_LABELS, typed_year_text
from web.templatetags.ledger import ITEM_TYPES

_CONTROL_CHARACTER = _("Remove the tab, line break or other control character.")


def _sign_in_name(*, strip: bool = True) -> forms.CharField:
    return forms.CharField(
        label=_("Sign-in name"),
        strip=strip,
        widget=forms.TextInput(
            attrs={"autocomplete": "username", "autocapitalize": "none", "autofocus": True}
        ),
    )


def _password(autocomplete: str, *, autofocus: bool = False, **options: Any) -> forms.CharField:
    return forms.CharField(
        strip=False,
        # Never renders the submitted value.
        widget=forms.PasswordInput(attrs={"autocomplete": autocomplete, "autofocus": autofocus}),
        **options,
    )


class SignInForm(forms.Form):
    sign_in_name = _sign_in_name()
    password = _password("current-password", label=_("Password"))


class UnlockForm(forms.Form):
    password = _password("current-password", label=_("Password"), autofocus=True)


def _plain_code(code: str) -> str:
    """Without what a phone or its user changes: capitals, spaces and dashes.

    A code of nothing else stays as it is, or every such code would equal it.
    """
    return re.sub(r"[\s\-\u2010-\u2015]", "", code).lower() or code


class SetupCodeForm(forms.Form):
    """The code that the operator set for creating the first account (section 6 point 10)."""

    setup_code = forms.CharField(
        label=_("Setup code"),
        help_text=_(
            "The installer showed it at the end. On the server it is in MFB_SETUP_CODE. "
            "Capital letters and the dash do not matter."
        ),
        # Visible and kept after an error: it is typed once, often on a phone, and is worth
        # nothing after that.
        widget=forms.TextInput(
            attrs={
                "autocomplete": "off",
                "autocapitalize": "none",
                "autocorrect": "off",
                "spellcheck": "false",
            }
        ),
    )

    def clean_setup_code(self) -> str:
        code = self.cleaned_data["setup_code"]
        if not constant_time_compare(_plain_code(code), _plain_code(settings.SETUP_CODE)):
            raise forms.ValidationError(_("The setup code is wrong."))
        return code


class _NewPasswordForm(forms.Form):
    new_password = _password(
        "new-password",
        label=_("New password"),
        # format_lazy, because `%` would translate when this module is imported.
        help_text=format_lazy(_("At least {minimum} characters."), minimum=PASSWORD_MIN_LENGTH),
    )
    confirmation = _password("new-password", label=_("New password again"))

    def refuse(self, error: DomainError) -> None:
        """Show why the service refused the submitted values, at the field to correct."""
        match error:
            case PasswordMismatch():
                self.add_error("confirmation", _("The two passwords differ. Enter both again."))
            case PasswordTooShort():
                message = _("The password is too short. Use at least %(minimum)d characters.")
                self.add_error("new_password", message % {"minimum": error.minimum})
            case CommonPassword():
                message = _("This password is too common and easy to guess. Choose another one.")
                self.add_error("new_password", message)
            case ControlCharacterError():
                # Names cannot cause it here: their fields were checked before.
                self.add_error("new_password", _CONTROL_CHARACTER)
            case _:
                raise error


class NewAccountForm(_NewPasswordForm):
    field_order = ("sign_in_name", "display_name", "new_password", "confirmation")

    # Not stripped, so that the domain rules see what was typed.
    sign_in_name = _sign_in_name(strip=False)
    display_name = forms.CharField(
        label=_("Display name"),
        strip=False,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )

    def values(self) -> tuple[str, str, str, str]:
        """The arguments of `ParentAccounts.create` and `create_first`."""
        data = self.cleaned_data
        return (
            data["sign_in_name"],
            data["display_name"],
            data["new_password"],
            data["confirmation"],
        )

    def clean_sign_in_name(self) -> str:
        name = self.cleaned_data["sign_in_name"]
        try:
            return clean_sign_in_name(name)
        except (ControlCharacterError, TextLengthError) as error:
            raise _name_error(error) from None

    def clean_display_name(self) -> str:
        name = self.cleaned_data["display_name"]
        try:
            return clean_name(name)
        except (ControlCharacterError, TextLengthError) as error:
            raise _name_error(error) from None

    def refuse(self, error: DomainError) -> None:
        if isinstance(error, SignInNameTaken):
            message = _("An account with this sign-in name already exists. Choose another name.")
            self.add_error("sign_in_name", message)
        else:
            super().refuse(error)


class AnotherParentForm(NewAccountForm):
    """Filled in by a parent, who confirms it with their own password."""

    field_order = ("sign_in_name", "display_name", "new_password", "confirmation", "own_password")

    own_password = _password(
        "current-password",
        label=_("Your own password"),
        help_text=_("So that nobody can add a parent on a device you left unlocked."),
    )


class ChangePasswordForm(_NewPasswordForm):
    field_order = ("current_password", "new_password", "confirmation")

    current_password = _password("current-password", label=_("Current password"), autofocus=True)


class DeleteBankForm(forms.Form):
    """What the page itself fills in, and the consent, which only one of its two forms has."""

    token = forms.CharField()
    seen_sequence = forms.IntegerField(min_value=0)
    understood = forms.BooleanField(required=False)


def _seen_text() -> forms.CharField:
    return forms.CharField(required=False, strip=False, widget=forms.HiddenInput)


class NewChildForm(ChangeForm):
    name = NameField(label=_("Name of the child"))


class RenameChildForm(NewChildForm):
    seen_name = _seen_text()


class NewEnvelopeForm(ChangeForm):
    name = NameField(label=_("Name of the envelope"))
    goal = AmountField(
        label=_("Goal in Kč (optional)"), required=False, check=require_positive_amount
    )
    description = NoteField(
        label=_("Caption (optional)"),
        required=False,
        help_text=_("For example, a link to it in an online shop."),
    )


class EditEnvelopeForm(NewEnvelopeForm):
    seen_name = _seen_text()
    seen_goal = forms.IntegerField(required=False, widget=forms.HiddenInput)
    seen_description = _seen_text()


def envelope_settings(values: Mapping[str, Any], prefix: str = "") -> EnvelopeSettings:
    """The settings of an envelope from the values of its form, or with `seen_` the seen ones."""
    return EnvelopeSettings(
        name=values[f"{prefix}name"],
        description=values[f"{prefix}description"],
        goal_halers=values[f"{prefix}goal"],
    )


def envelope_values(settings: EnvelopeSettings, prefix: str = "") -> dict[str, Any]:
    """The opposite of `envelope_settings`."""
    return {
        f"{prefix}name": settings.name,
        f"{prefix}description": settings.description,
        f"{prefix}goal": settings.goal_halers,
    }


def _name_error(error: ControlCharacterError | TextLengthError) -> forms.ValidationError:
    if isinstance(error, ControlCharacterError):
        return forms.ValidationError(_CONTROL_CHARACTER)
    return forms.ValidationError(
        _("Use 1 to %(maximum)d characters.") % {"maximum": NAME_MAX_LENGTH}
    )


class InterestSeenForm(forms.Form):
    """The hidden fields of the banner about interest."""

    # The largest number that SQLite can compare.
    cycle = forms.IntegerField(min_value=1, max_value=2**63 - 1)
    next = forms.CharField(required=False)


class HistoryForm(forms.Form):
    """The filter of a history, sent with GET. With wrong values there is no such page."""

    type = forms.TypedChoiceField(
        label=_("Type of movement"),
        choices=[("", _("All")), *ITEM_TYPES.items()],
        coerce=ItemType,
        empty_value=None,
        required=False,
    )
    envelope = forms.ChoiceField(label=_("Envelope"), required=False)
    text = forms.CharField(label=_("Text in the note"), max_length=NOTE_MAX_LENGTH, required=False)
    # Not shown: a new filter starts again from the newest item.
    page = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)

    def __init__(self, data: Any, envelopes: Sequence[EnvelopeRow] | None = None) -> None:
        """`envelopes` are those to choose from; None: the history of one envelope."""
        super().__init__(data, auto_id="history_%s")
        if envelopes is None:
            del self.fields["envelope"]
            return
        choices: list[Any] = [("", _("All"))]
        for row in envelopes:
            name = _("%(name)s (archived)") % {"name": row.name} if row.archived else row.name
            choices.append((row.id, name))
        self.fields["envelope"].choices = choices  # type: ignore[attr-defined] - a ChoiceField


def _day_field() -> forms.TypedChoiceField:
    return forms.TypedChoiceField(
        label=_("Day when interest is added"),
        # Django counts from 0 (Monday), the bank from 1.
        choices=[(number + 1, name) for number, name in WEEKDAYS.items()],
        coerce=int,
    )


def _time_field() -> LocalTimeField:
    return LocalTimeField(label=_("Time when interest is added"))


def _zone_field() -> ZoneField:
    return ZoneField(label=_("Time zone"))


class ScheduleForm(ChangeForm):
    """The day, time and zone of the interest; `seen_...` is the schedule in the summary."""

    day = _day_field()
    time = _time_field()
    zone = _zone_field()
    # Empty before the first summary.
    seen_day = forms.IntegerField(
        required=False, min_value=1, max_value=7, widget=forms.HiddenInput
    )
    seen_time = forms.TimeField(required=False, widget=forms.HiddenInput)
    seen_zone = _seen_text()
    seen_next_cycle = forms.IntegerField(required=False, widget=forms.HiddenInput)


class BankSetupForm(ChangeForm):
    """The first settings of the bank, except for the period, which the address brings."""

    period = forms.TypedChoiceField(
        choices=list(PERIOD_LABELS.items()), coerce=RatePeriod, widget=forms.HiddenInput
    )
    # `__init__` replaces the check, because the range depends on the period.
    rate = HundredthsField(check=lambda units: units)
    day = _day_field()
    time = _time_field()
    zone = _zone_field()
    seen_first_cycle = forms.IntegerField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__(*args, **options)
        values = self.data if self.is_bound else self.initial
        try:
            period = RatePeriod(values.get("period", ""))
        except ValueError:
            # `require_hidden_values` refuses the request.
            period = RatePeriod.WEEK
        prepare_rate_field(self.fields["rate"], period, values.get("rate"))


def prepare_rate_field(field: forms.Field, period: RatePeriod, typed: str | int | None) -> None:
    """Fit the field `rate` of a form to the period of the bank.

    It gets the label, the range, and a sentence about `typed` that follows what the parent types.
    """
    assert isinstance(field, HundredthsField)  # noqa: S101 - declared by the form
    field.check = lambda units: require_rate_units(units, period)
    field.label = RATE_LABELS[period]
    field.help_text = typed_year_text(typed, period)
    field.widget.attrs |= {
        "hx-get": f"{reverse('rate-in-a-year')}?period={period.value}",
        "hx-trigger": "input changed delay:300ms",
        "hx-sync": "this:replace",
        "hx-target": "#id_rate_helptext",
    }
