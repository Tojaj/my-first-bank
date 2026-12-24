"""Marks for views: other protection of writes than the default one (spec section 6 point 4), and
pages that first settle interest (TIM-002).
"""

import logging
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.http import HttpRequest
from django.http.response import HttpResponseBase

from domain.errors import BankNotActivated, BankNotReady
from mfb import services
from web.session import ask_for_password, has_fresh_password

logger = logging.getLogger(__name__)

type View = Callable[..., HttpResponseBase]


def allowed_in_child_view(view: View) -> View:
    """Exempt a view from the write-mode guard. Only for views that never change the bank."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        return view(request, *args, **kwargs)

    wrapper.allowed_in_child_view = True  # type: ignore[attr-defined] - read by the guard
    return wrapper


def fresh_password_required(view: View) -> View:
    """Require a password entered at most 5 minutes ago, for reading as well.

    Checks by itself, because a mark could get lost under another decorator.
    """

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        if not has_fresh_password(request):
            return ask_for_password(request)
        return view(request, *args, **kwargs)

    return wrapper


def settles_due_interest(view: View) -> View:
    """Settle interest that is due before a page of the bank is shown (TIM-002 point 2).

    This is the only change of data that opening a page may cause. If it fails, the page shows the
    bank without the interest; the tick and every write try again.
    """

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        bank = services.overview.settings()
        # Checked here first, because settling waits for the write lock.
        if bank is not None and bank.next_cycle.scheduled_for_utc_ms <= services.clock.now_utc_ms():
            try:
                # First, because it does not wait for the lock, which a running check holds.
                services.gateway.require_bank()
                services.gateway.settle_due_cycles()
            except (BankNotReady, BankNotActivated):
                # Nothing may be written now; reading is allowed (DAT-014).
                pass
            except Exception:
                logger.exception("Due interest was not settled when a page was opened")
        return view(request, *args, **kwargs)

    return wrapper
