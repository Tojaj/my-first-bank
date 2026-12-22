"""Errors raised by domain rules. They carry data only; the UI turns them into text."""


class DomainError(Exception):
    """An input or operation refused by a domain rule."""


class InvalidRequestToken(DomainError):
    """The request token does not verify; the reason is deliberately not given (TIM-018)."""
