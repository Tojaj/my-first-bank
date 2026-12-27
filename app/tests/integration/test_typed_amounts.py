"""Amounts are read the way the pages write them, in both languages (spec section 5 point 2)."""

import pytest
from django.utils.translation import override
from hypothesis import given
from hypothesis import strategies as st

from domain.errors import InvalidNumberError
from domain.money import MAX_MONEY_HALERS, parse_hundredths
from web.templatetags.bank import crowns, parse_typed_amount, plain_number


@pytest.mark.parametrize("language", ["cs", "en"])
@given(st.integers(min_value=-MAX_MONEY_HALERS, max_value=MAX_MONEY_HALERS))
def test_section_5_2_a_shown_amount_reads_back(language: str, halers: int) -> None:
    with override(language):
        assert parse_typed_amount(crowns(halers)) == halers
        assert parse_typed_amount(plain_number(halers)) == halers
        # Rates and coefficients are put into fields in the same way.
        assert parse_hundredths(plain_number(halers)) == halers


def test_section_5_2_commas_between_thousands_only_in_english() -> None:
    with override("en"):
        assert parse_typed_amount("1,000") == 100_000
    with override("cs"), pytest.raises(InvalidNumberError):
        parse_typed_amount("1,000")
