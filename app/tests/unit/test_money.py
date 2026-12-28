"""Money input tests (DAT-015, OPR-005, spec section 5)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.errors import (
    AmountOutOfRangeError,
    InvalidNumberError,
    NumberTooLongError,
    ZeroAmountError,
)
from domain.money import (
    MAX_MONEY_HALERS,
    parse_amount,
    parse_hundredths,
    require_non_negative_amount,
    require_positive_amount,
    require_signed_amount,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,25", 125),
        ("1.25", 125),
        (" 1,25 ", 125),
        ("\u00a01,25\u00a0", 125),
        ("1 000,50", 100050),
        ("1\u00a0000,50", 100050),
        ("0,01", 1),
        ("1,5", 150),
        ("7", 700),
        ("0", 0),
        ("-200", -20000),
        ("-0,01", -1),
        ("99 999 999,99", 9_999_999_999),
        ("100 000 000", 10_000_000_000),
    ],
)
def test_dat_015_parse_hundredths_is_exact(text: str, expected: int) -> None:
    assert parse_hundredths(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "abc",
        "1,234",
        "1.000,50",
        "1e3",
        "+5",
        ",5",
        "5,",
        "--5",
        "-",
        "1,2,3",
        "1_000",
        "\u0665",  # Arabic-Indic digit five
    ],
)
def test_dat_015_parse_hundredths_refuses(text: str) -> None:
    with pytest.raises(InvalidNumberError):
        parse_hundredths(text)


def test_dat_015_parse_hundredths_refuses_huge_input_as_domain_error() -> None:
    # int() itself raises ValueError above 4300 digits.
    with pytest.raises(NumberTooLongError) as caught:
        parse_hundredths("9" * 5000)
    assert (caught.value.digits, caught.value.maximum) == (5000, 30)
    assert parse_hundredths("9" * 30) == int("9" * 30) * 100


@given(st.integers(min_value=-MAX_MONEY_HALERS, max_value=MAX_MONEY_HALERS))
def test_dat_015_parse_hundredths_roundtrip_property(n: int) -> None:
    whole, cents = divmod(abs(n), 100)
    sign = "-" if n < 0 else ""
    assert parse_hundredths(f"{sign}{whole},{cents:02d}") == n


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,000", 100_000),
        ("1,234.50", 123_450),
        ("1,234.5", 123_450),
        ("12,345,678", 1_234_567_800),
        ("99,999,999.99", 9_999_999_999),
        ("-1,000", -100_000),
        (" 1,\u00a0000 ", 100_000),
        # Anything else is read as everywhere.
        ("1,50", 150),
        ("1,5", 150),
        ("1.50", 150),
        ("1 000,50", 100_050),
        ("1000", 100_000),
    ],
)
def test_section_5_2_commas_between_thousands(text: str, expected: int) -> None:
    assert parse_amount(text, thousands_commas=True) == expected


@pytest.mark.parametrize(
    "text",
    [
        "1,00,000",
        "1000,000",
        "0,500",
        "0,000",
        "01,000",
        ",000",
        "1,000,",
        "1,000,5",
        "1,000.",
        "1,000.500",
        "1.000",
        "1.000,50",
        "1,0000",
        "1,,000",
    ],
)
def test_section_5_2_other_commas_are_refused(text: str) -> None:
    for thousands_commas in (True, False):
        with pytest.raises(InvalidNumberError):
            parse_amount(text, thousands_commas=thousands_commas)


@pytest.mark.parametrize("text", ["1,000", "1,234.50", "12,345,678"])
def test_section_5_2_without_commas_between_thousands(text: str) -> None:
    with pytest.raises(InvalidNumberError):
        parse_amount(text, thousands_commas=False)
    with pytest.raises(InvalidNumberError):
        parse_hundredths(text)
    assert parse_amount("1,50", thousands_commas=False) == 150


def test_dat_015_max_money() -> None:
    assert MAX_MONEY_HALERS == 9_999_999_999


@pytest.mark.parametrize("halers", [1, 9_999_999_999])
def test_opr_005_positive_amount_passes(halers: int) -> None:
    assert require_positive_amount(halers) == halers


@pytest.mark.parametrize("halers", [0, -1, 10_000_000_000])
def test_opr_005_positive_amount_refuses(halers: int) -> None:
    with pytest.raises(AmountOutOfRangeError) as caught:
        require_positive_amount(halers)
    error = caught.value
    assert (error.amount, error.minimum, error.maximum) == (halers, 1, 9_999_999_999)


@pytest.mark.parametrize("halers", [0, 1, 9_999_999_999])
def test_opr_005_non_negative_amount_passes(halers: int) -> None:
    assert require_non_negative_amount(halers) == halers


@pytest.mark.parametrize("halers", [-1, 10_000_000_000])
def test_opr_005_non_negative_amount_refuses(halers: int) -> None:
    with pytest.raises(AmountOutOfRangeError) as caught:
        require_non_negative_amount(halers)
    error = caught.value
    assert (error.amount, error.minimum, error.maximum) == (halers, 0, 9_999_999_999)


@pytest.mark.parametrize("halers", [1, -1, 9_999_999_999, -9_999_999_999])
def test_dat_015_signed_amount_passes(halers: int) -> None:
    assert require_signed_amount(halers) == halers


@pytest.mark.parametrize("halers", [10_000_000_000, -10_000_000_000])
def test_dat_015_signed_amount_refuses_out_of_range(halers: int) -> None:
    with pytest.raises(AmountOutOfRangeError) as caught:
        require_signed_amount(halers)
    error = caught.value
    assert (error.amount, error.minimum, error.maximum) == (
        halers,
        -9_999_999_999,
        9_999_999_999,
    )


def test_dat_015_signed_amount_refuses_zero() -> None:
    with pytest.raises(ZeroAmountError):
        require_signed_amount(0)
