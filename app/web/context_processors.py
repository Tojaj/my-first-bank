"""Values available in every template."""

import logging
from functools import cache
from typing import Any

from django.http import HttpRequest

from mfb import services
from persistence.overview import BankState, BankUnreadable
from web.session import has_write_mode, write_mode_minutes, write_mode_seconds

logger = logging.getLogger(__name__)


def write_mode(request: HttpRequest) -> dict[str, Any]:
    return {
        "write_mode": has_write_mode(request),
        "write_mode_minutes": write_mode_minutes(request),
        "write_mode_seconds": write_mode_seconds(request),
    }


def bank_state(request: HttpRequest) -> dict[str, Any]:
    """The state for the banner, and whether the page may offer changes of the bank.

    Templates call both, so a page without them reads nothing.
    """

    @cache
    def state() -> BankState | None:
        # A request that was refused early, such as one for another host, has no user.
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return None
        try:
            return services.overview.state()
        except BankUnreadable:
            # Not on the page of the import, which must open. A page of the bank fails by itself.
            logger.exception("The state of the bank cannot be read")
            return None

    def can_change_bank() -> bool:
        found = state()
        return has_write_mode(request) and not (found is not None and found.is_unverified)

    return {"bank_state": state, "can_change_bank": can_change_bank}
