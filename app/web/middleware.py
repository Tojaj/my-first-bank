"""Rules that hold for every request."""

import logging
from collections.abc import Callable
from typing import Any

from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.middleware.locale import LocaleMiddleware
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import patch_vary_headers

from domain.access import is_session_over
from mfb import services
from persistence.overview import BankUnreadable
from web.session import READING_METHODS, SIGNED_IN_AT, ask_for_password, has_write_mode

logger = logging.getLogger(__name__)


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


class LanguageMiddleware(LocaleMiddleware):
    """Django's choice of the language (LOC-003), which leaves the cookie out of `Vary`."""

    def process_response(
        self, request: HttpRequest, response: HttpResponseBase
    ) -> HttpResponseBase:
        response = super().process_response(request, response)
        patch_vary_headers(response, ("Cookie",))
        return response


def htmx_redirects(
    get_response: Callable[[HttpRequest], HttpResponse],
) -> Callable[[HttpRequest], HttpResponse]:
    """Make the whole page follow the redirect of an HTMX request.

    The browser would follow it by itself, and HTMX would then put, for example, the sign-in page
    into a part of the page.
    """

    def middleware(request: HttpRequest) -> HttpResponse:
        response = get_response(request)
        if request.headers.get("HX-Request") == "true" and "Location" in response:
            # The same response, because it may carry cookies.
            response["HX-Redirect"] = response["Location"]
            response.status_code = 204
            response.content = b""
            for header in ("Location", "Content-Type", "Content-Length"):
                del response[header]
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
            request.method in READING_METHODS
            or getattr(view, "allowed_in_child_view", False)
            or has_write_mode(request)
        ):
            return None
        # Only the forms of `web.changes` have it.
        form = getattr(view, "change_form", None)
        return ask_for_password(request, (form and form.typed_values(request.POST)) or None)


class UnreadableBank:
    """Show what can be done if a page could not read the stored data (DAT-014 point 6)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self._get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self._get_response(request)

    def process_exception(self, request: HttpRequest, error: Exception) -> HttpResponse | None:
        if not isinstance(error, BankUnreadable):
            return None
        # The log format leaves out the texts of errors that may quote data.
        logger.error("The stored data of the bank cannot be read", exc_info=error)
        response = render(request, "web/unreadable.html", status=503)
        # HTMX does not show an answer with an error; this makes it load the whole page.
        response["HX-Refresh"] = "true"
        return response
