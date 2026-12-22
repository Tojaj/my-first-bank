"""Clean-up of names and notes (spec section 5)."""

import re

from domain.errors import ControlCharacterError, TextLengthError

NAME_MAX_LENGTH = 30
NOTE_MAX_LENGTH = 200

_CONTROL = re.compile(r"[\x00-\x1f]")


def clean_name(text: str) -> str:
    """Trimmed profile or envelope name of 1 to 30 code points."""
    return _clean(text, 1, NAME_MAX_LENGTH)


def clean_note(text: str) -> str:
    """Trimmed note or envelope description of 0 to 200 code points."""
    return _clean(text, 0, NOTE_MAX_LENGTH)


def _clean(text: str, minimum: int, maximum: int) -> str:
    # Before trimming: strip() would silently remove a line break or tab at the ends.
    control = _CONTROL.search(text)
    if control is not None:
        raise ControlCharacterError(position=control.start())
    cleaned = text.strip()
    if not minimum <= len(cleaned) <= maximum:
        raise TextLengthError(length=len(cleaned), minimum=minimum, maximum=maximum)
    return cleaned
