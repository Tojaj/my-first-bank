"""HTTP views. Thin: parse, call services, render."""

from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_not_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_POST

from domain.errors import AccountsExist, DomainError, SignInLocked, WrongCredentials
from mfb import services
from web import session
from web.decorators import allowed_in_child_view
from web.forms import (
    ChangePasswordForm,
    NewAccountForm,
    SetupCodeForm,
    SignInForm,
    UnlockForm,
)


@login_not_required
def healthz(request: HttpRequest) -> HttpResponse:
    """Liveness probe: no DB access, no auth."""
    return HttpResponse(b"ok", content_type="text/plain")


def home(request: HttpRequest) -> HttpResponse:
    return render(request, "web/home.html")


@login_not_required
@allowed_in_child_view
def setup(request: HttpRequest) -> HttpResponse:
    """Create the first parent account; closed for good once there is one."""
    if services.accounts.has_accounts():
        return redirect("sign-in")
    form = NewAccountForm(request.POST or None)
    code_form = SetupCodeForm(request.POST or None) if settings.SETUP_CODE else None
    if code_form is not None and not code_form.is_valid():
        # Keeps the names, but says nothing about them without the right code.
        form = NewAccountForm(initial=request.POST.dict())
    elif form.is_valid():
        try:
            account = services.accounts.create_first(*form.values())
        except AccountsExist:
            return redirect("sign-in")
        except DomainError as error:
            form.refuse(error)
        else:
            session.start_session(request, account)
            return redirect("home")
    return render(request, "web/setup.html", {"form": form, "code_form": code_form})


@login_not_required
@allowed_in_child_view
def sign_in(request: HttpRequest) -> HttpResponse:
    if not services.accounts.has_accounts():
        return redirect("setup")
    form = SignInForm(request.POST or None)
    error = None
    if form.is_valid():
        try:
            account = services.accounts.verify_password(
                form.cleaned_data["sign_in_name"], form.cleaned_data["password"]
            )
        except WrongCredentials:
            error = gettext("The sign-in name or the password is wrong.")
        except SignInLocked as locked:
            error = _locked_message(locked)
        else:
            session.start_session(request, account)
            return redirect(_page_or_home(request.GET.get("next", "")))
    return render(request, "web/sign_in.html", {"form": form, "error": error})


@require_POST
@allowed_in_child_view
def sign_out(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect("sign-in")


@require_POST
@allowed_in_child_view
def lock(request: HttpRequest) -> HttpResponse:
    session.lock(request)
    return redirect("home")


@allowed_in_child_view
def unlock(request: HttpRequest) -> HttpResponse:
    form = UnlockForm(request.POST or None)
    error = None
    if form.is_valid():
        try:
            account = services.accounts.verify_password(
                request.user.get_username(), form.cleaned_data["password"]
            )
        except WrongCredentials:
            error = gettext("The password is wrong.")
        except SignInLocked as locked:
            error = _locked_message(locked)
        else:
            session.unlock(request, account)
            return redirect(_page_or_home(request.GET.get("next", "")))
    # Only a refused request brings `next`; the button on the home page does not.
    context = {"form": form, "error": error, "refused": "next" in request.GET}
    return render(request, "web/unlock.html", context)


def new_account(request: HttpRequest) -> HttpResponse:
    form = NewAccountForm(request.POST or None)
    if form.is_valid():
        try:
            account = services.accounts.create(*form.values())
        except DomainError as error:
            form.refuse(error)
        else:
            message = gettext("%(name)s can sign in now.") % {"name": account.display_name}
            messages.success(request, message)
            return session.saved(request, reverse("home"))
    return render(request, "web/new_account.html", {"form": form})


def change_password(request: HttpRequest) -> HttpResponse:
    """Only for the account of the signed-in parent."""
    form = ChangePasswordForm(request.POST or None)
    error = None
    if form.is_valid():
        try:
            account = services.accounts.change_password(
                request.user.pk,  # pyright: ignore[reportArgumentType] - a stored account
                form.cleaned_data["current_password"],
                form.cleaned_data["new_password"],
                form.cleaned_data["confirmation"],
            )
        except WrongCredentials:
            form.add_error("current_password", gettext("The current password is wrong."))
        except SignInLocked as locked:
            error = _locked_message(locked)
        except DomainError as refused:
            form.refuse(refused)
        else:
            # The current password was just verified. This also keeps the session valid, which
            # Django ties to the password hash; every other session of the account ends.
            session.unlock(request, account)
            messages.success(request, gettext("The password was changed."))
            return session.saved(request, reverse("home"))
    return render(request, "web/change_password.html", {"form": form, "error": error})


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """Shown for example when the form was opened before signing in in another tab."""
    page = _page_or_home(request.get_full_path())
    return render(request, "web/csrf_failure.html", {"page": page}, status=403)


def _page_or_home(url: str) -> str:
    """`url` if it is the path of a page on this server, otherwise the home page."""
    # One plain condition, so that CodeQL recognizes the check.
    if (
        url_has_allowed_host_and_scheme(url, allowed_hosts=None)
        and url.startswith("/")
        # The first two only accept POST. Unlocking right after a sign-in would ask twice.
        and urlsplit(url).path not in (reverse("sign-out"), reverse("lock"), reverse("unlock"))
    ):
        return url
    return reverse("home")


def _locked_message(locked: SignInLocked) -> str:
    minutes = session.minutes_until(locked.until_utc_ms)
    return ngettext(
        "Too many failed attempts. Try again in %(minutes)d minute.",
        "Too many failed attempts. Try again in %(minutes)d minutes.",
        minutes,
    ) % {"minutes": minutes}
