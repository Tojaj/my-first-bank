"""Which fields accept commas between thousands on an English page (spec section 5 point 2)."""

import pytest
from django import forms
from django.utils.translation import override

from web.deposit import DepositForm
from web.forms import BankSetupForm, NewEnvelopeForm
from web.matching import NewRuleForm
from web.operations import AmountForm, CorrectionForm, TransferForm
from web.rate_changes import SharedRateForm


@pytest.mark.parametrize(
    ("form", "name"),
    [
        (DepositForm, "total"),
        (NewEnvelopeForm, "goal"),
        (NewRuleForm, "minimum"),
        (NewRuleForm, "budget"),
        (AmountForm, "amount"),
        (TransferForm, "amount"),
        (CorrectionForm, "amount"),
    ],
)
def test_section_5_2_amounts(form: type[forms.Form], name: str) -> None:
    field = form.base_fields[name]
    with override("en"):
        assert field.clean("1,234.50") == 123_450
    with override("cs"), pytest.raises(forms.ValidationError):
        field.clean("1,000")


@pytest.mark.parametrize(
    ("form", "name"),
    [(NewRuleForm, "coefficient"), (SharedRateForm, "rate"), (BankSetupForm, "rate")],
)
def test_section_5_2_rates_and_coefficients(form: type[forms.Form], name: str) -> None:
    field = form.base_fields[name]
    for language in ("en", "cs"):
        with override(language), pytest.raises(forms.ValidationError) as caught:
            field.clean("1,000")
        # Not a number, rather than one that is out of range.
        assert "0" not in caught.value.messages[0].split(".")[0]
