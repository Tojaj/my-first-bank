"""Exact parsing of typed amounts and the money range (DAT-015, spec section 5)."""

import re

from domain.errors import (
    AmountOutOfRangeError,
    InvalidNumberError,
    NumberTooLongError,
    ZeroAmountError,
)

MAX_MONEY_HALERS = 9_999_999_999

# Far above every accepted value, and below the length at which int() raises ValueError.
_MAX_WHOLE_DIGITS = 30

# [0-9] and not \d, which also matches non-ASCII digits.
_NUMBER = re.compile(r"(-?)([0-9]+)(?:[.,]([0-9]{1,2}))?")
# `1,000` or `12,345.50`: every comma stands before exactly three digits.
_WITH_THOUSANDS_COMMAS = re.compile(r"-?[1-9][0-9]{0,2}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?")


def parse_hundredths(text: str) -> int:
    """Exact hundredths of a typed decimal number; the caller checks sign and range.

    All whitespace, including NBSP, is ignored as a thousands separator.
    """
    match = _NUMBER.fullmatch("".join(text.split()))
    if match is None:
        raise InvalidNumberError
    sign, whole, fraction = match.groups(default="")
    if len(whole) > _MAX_WHOLE_DIGITS:
        raise NumberTooLongError(digits=len(whole), maximum=_MAX_WHOLE_DIGITS)
    hundredths = int(whole + fraction.ljust(2, "0"))
    return -hundredths if sign else hundredths


def parse_amount(text: str, *, thousands_commas: bool) -> int:
    """Exact halers of a typed amount of money; the caller checks sign and range.

    `thousands_commas`: whether the page writes `1,000` for one thousand. Then such commas are
    ignored; any other comma stays a decimal one. Otherwise `1,000` is refused, so that it is
    never taken for another amount than the one meant.
    """
    compact = "".join(text.split())
    if thousands_commas and _WITH_THOUSANDS_COMMAS.fullmatch(compact):
        compact = compact.replace(",", "")
    return parse_hundredths(compact)


def require_positive_amount(halers: int) -> int:
    """Return the amount if it is from 1 haler to the maximum (DAT-015, OPR-005)."""
    return _require_range(halers, 1)


def require_non_negative_amount(halers: int) -> int:
    """Return the amount if it is from 0 to the maximum (DAT-015, OPR-005)."""
    return _require_range(halers, 0)


def require_signed_amount(halers: int) -> int:
    """Return the amount if it is non-zero and its size is within the maximum (DAT-015)."""
    if halers == 0:
        raise ZeroAmountError
    return _require_range(halers, -MAX_MONEY_HALERS)


def _require_range(halers: int, minimum: int) -> int:
    if not minimum <= halers <= MAX_MONEY_HALERS:
        raise AmountOutOfRangeError(amount=halers, minimum=minimum, maximum=MAX_MONEY_HALERS)
    return halers
