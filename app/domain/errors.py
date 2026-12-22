"""Errors raised by domain rules. They carry data only; the UI turns them into text."""


class DomainError(Exception):
    """An input or operation refused by a domain rule."""


class InvalidNumberError(DomainError):
    """The text is not a number with at most two decimal places."""


class NumberTooLongError(DomainError):
    """The number has more digits than any accepted value could need."""

    def __init__(self, *, digits: int, maximum: int) -> None:
        super().__init__(digits, maximum)
        self.digits = digits
        self.maximum = maximum


class AmountOutOfRangeError(DomainError):
    """The amount in halers is outside the inclusive range."""

    def __init__(self, *, amount: int, minimum: int, maximum: int) -> None:
        super().__init__(amount, minimum, maximum)
        self.amount = amount
        self.minimum = minimum
        self.maximum = maximum


class ZeroAmountError(DomainError):
    """The amount may have either sign but not be zero."""


class ControlCharacterError(DomainError):
    """The text contains a control character U+0000-U+001F at `position` (from 0)."""

    def __init__(self, *, position: int) -> None:
        super().__init__(position)
        self.position = position


class TextLengthError(DomainError):
    """The trimmed text has a length outside the inclusive range."""

    def __init__(self, *, length: int, minimum: int, maximum: int) -> None:
        super().__init__(length, minimum, maximum)
        self.length = length
        self.minimum = minimum
        self.maximum = maximum


class InvalidRequestToken(DomainError):
    """The request token does not verify; the reason is deliberately not given (TIM-018)."""
