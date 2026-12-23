"""Marks for views that differ from the default protection of writes (spec section 6 point 4)."""

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.http import HttpRequest
from django.http.response import HttpResponseBase

from web.session import ask_for_password, has_fresh_password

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
