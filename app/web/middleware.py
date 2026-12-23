"""Rules that hold for every request."""

from collections.abc import Callable
from typing import Any

from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse
from django.urls import reverse

from domain.access import is_session_over
from mfb import services
from web.session import SIGNED_IN_AT, ask_for_password, has_write_mode

_READING_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def session_limits(
    get_response: Callable[[HttpRequest], HttpResponse],
) -> Callable[[HttpRequest], HttpResponse]:
    """End sessions at their absolute maximum and keep pages out of the browser's cache.

    Must come right after Django's session middleware.
    """

    def middleware(request: HttpRequest) -> HttpResponse:
        if request.path_info == reverse("healthz"):
            response = get_response(request)
            # Django would otherwise renew the session of a cookie, and so use the database.
            del request.session
            return response

        # Reading the session here also drops an unknown cookie. If nothing read it, Django would
        # store a new empty session for each one.
        signed_in_at = request.session.get(SIGNED_IN_AT)
        has_session = request.session.session_key is not None
        if has_session and is_session_over(signed_in_at, services.clock.now_utc_ms()):
            logout(request)
        response = get_response(request)
        if has_session:
            # The Back button must show nothing after sign-out.
            response["Cache-Control"] = "no-store"
        return response

    return middleware


class WriteModeGuard:
    """Refuse every write outside write mode, unless its view is `allowed_in_child_view`.

    Must come after Django's LoginRequiredMiddleware, so that an anonymous browser is sent to
    sign in and not to unlock.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self._get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self._get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view: Callable[..., HttpResponse],
        view_args: tuple[Any, ...],
        view_kwargs: dict[str, Any],
    ) -> HttpResponse | None:
        if (
            request.method in _READING_METHODS
            or getattr(view, "allowed_in_child_view", False)
            or has_write_mode(request)
        ):
            return None
        return ask_for_password(request)
