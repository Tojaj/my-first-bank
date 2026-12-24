"""The format of the server's log. Names, notes and amounts must not get into it."""

import logging
import traceback
from collections.abc import Iterator

from django.db import Error as DatabaseError

from domain.errors import LedgerInconsistent

# Errors whose text says what broke and holds no data of the bank: SQLite names only tables and
# columns, and LedgerInconsistent only IDs. The text of any other error may quote what a parent
# typed.
_SAFE_TO_SHOW = (DatabaseError, OSError, LedgerInconsistent)


class LogFormatter(logging.Formatter):
    """Tracebacks in which most errors have only their type; the lines of code are always there."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def formatException(self, ei: object) -> str:
        error = ei[1] if isinstance(ei, tuple) else None
        return "".join(_lines(error, set())).rstrip() if isinstance(error, BaseException) else ""


def _lines(error: BaseException, seen: set[int]) -> Iterator[str]:
    seen.add(id(error))
    earlier = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    if earlier is not None and id(earlier) not in seen:
        yield from _lines(earlier, seen)
        yield "\nThen, because of the error above or while handling it:\n\n"
    yield "Traceback (most recent call last):\n"
    yield from traceback.format_tb(error.__traceback__)
    name = f"{type(error).__module__}.{type(error).__qualname__}"
    yield f"{name}: {error}\n" if isinstance(error, _SAFE_TO_SHOW) else f"{name}\n"
