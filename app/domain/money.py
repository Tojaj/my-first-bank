"""Exact parsing of typed amounts and the money range (DAT-015, spec section 5)."""

MAX_MONEY_HALERS = 9_999_999_999


def parse_hundredths(text: str) -> int:
    raise NotImplementedError


def require_positive_amount(halers: int) -> int:
    raise NotImplementedError


def require_signed_amount(halers: int) -> int:
    raise NotImplementedError
