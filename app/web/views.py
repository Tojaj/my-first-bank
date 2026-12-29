"""HTTP views. Thin: parse, call services, render."""

from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import BadRequest
from django.http import Http404, HttpRequest, HttpResponse, StreamingHttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import redirect, render
from django.template.defaultfilters import filesizeformat
from django.urls import reverse
from django.utils.dates import WEEKDAYS
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language, gettext, ngettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST, require_safe

from domain.backup import BackupLimit
from domain.bank_store import BankConfiguration, EnvelopeSettings
from domain.clock import utc_ms_to_datetime
from domain.configuration import (
    DEFAULT_RATE_UNITS,
    DEFAULT_SCHEDULE_DAY,
    DEFAULT_SCHEDULE_TIME,
    NewBank,
    require_configuration,
    schedule_boundary,
)
from domain.errors import (
    AccountsExist,
    BackupDamaged,
    BackupRefused,
    BackupTooLarge,
    BankAlreadyActivated,
    BankNotActivated,
    BankNotReady,
    DeletionNotConfirmed,
    DomainError,
    InconsistentBackup,
    InvalidBackupData,
    SignInLocked,
    UnknownId,
    UnsupportedBackupVersion,
    WrongCredentials,
)
from domain.gateway import WriteContext
from domain.interest import RatePeriod
from domain.requests import FormKind
from domain.schedule import (
    NextCycle,
    Schedule,
    first_cycle_after,
    next_cycle_after_change,
)
from mfb import services, version
from mfb.deletion import DELETION_JOB, DeletionProblem
from mfb.exports import EXPORT_JOB, ExportNotSent, ExportProblem, UnknownExport
from mfb.imports import IMPORT_JOB, ImportProblem, UnknownCandidate
from mfb.jobs import JobRunning
from mfb.time_zone import FALLBACK
from mfb.uploads import MAX_ZIP_BYTES, StoredUpload, UploadProblem, upload_problem
from web import session
from web.changes import (
    SEEN,
    Changed,
    ChangePage,
    Review,
    Saved,
    change_form,
    confirmed_form,
    direct_form,
    refusal_text,
)
from web.charts import balance_chart
from web.decorators import allowed_in_child_view, fresh_password_required, settles_due_interest
from web.forms import (
    AnotherParentForm,
    BankSetupForm,
    ChangePasswordForm,
    DeleteBankForm,
    EditEnvelopeForm,
    HistoryForm,
    InterestSeenForm,
    NewAccountForm,
    NewChildForm,
    NewEnvelopeForm,
    RenameChildForm,
    ScheduleForm,
    SetupCodeForm,
    SignInForm,
    UnlockForm,
    envelope_settings,
    envelope_values,
)
from web.looks import look_of
from web.rates import (
    EXAMPLE_HALERS,
    PERIOD_LABELS,
    full_first_interest,
    rate_warnings,
    year_table,
    year_text,
)
from web.templatetags.bank import crowns, local_time, money, old_and_new, rate_per

# For the pages about signing in, which show no data of the bank; also with a session.
_NO_BANNER = {"bank_state": None}

# The guide for parents on the project website; the app only links to it (tools/build_site.py).
_GUIDES = {
    "en": "https://tojaj.github.io/my-first-bank/en/parents-guide/",
    "cs": "https://tojaj.github.io/my-first-bank/cs/pruvodce/",
}


@login_not_required
def healthz(request: HttpRequest) -> HttpResponse:
    """Liveness probe: no DB access, no auth."""
    return HttpResponse(b"ok", content_type="text/plain")


@require_safe
@settles_due_interest
def home(request: HttpRequest) -> HttpResponse:
    context = {
        "bank": services.overview.settings(),
        "children": services.overview.children(),
        "new_interest": services.overview.new_interest(),
    }
    return render(request, "web/home.html", context)


@require_safe
@settles_due_interest
def child(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    try:
        found = services.overview.child(str(profile_id))
    except UnknownId:
        raise Http404 from None
    context = {
        "bank": _bank_settings(),
        "child": found,
        "new_interest": services.overview.new_interest(found.id),
    }
    return render(request, "web/child.html", context)


@require_safe
@settles_due_interest
def envelope(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    try:
        found = services.overview.envelope(str(envelope_id))
    except UnknownId:
        raise Http404 from None
    bank = _bank_settings()
    history = _history(request, HistoryForm(request.GET), envelope_id=str(envelope_id))
    history["can_correct"] = not (found.envelope.archived or found.child_archived)
    if _wants_only_history(request):
        return render(request, "web/parts/history.html", {"bank": bank, **history})
    context = {
        **history,
        "chart": _balance_chart(str(envelope_id)),
        "bank": bank,
        "page": found,
        "envelope": found.envelope,
        "look": look_of(found),
        "new_interest": services.overview.new_interest(found.child_id),
    }
    return render(request, "web/envelope.html", context)


@require_safe
@settles_due_interest
def child_history(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    """The history of all envelopes of a child."""
    try:
        found = services.overview.child(str(profile_id))
    except UnknownId:
        raise Http404 from None
    form = HistoryForm(request.GET, (*found.envelopes, *found.archived_envelopes))
    context = {
        "bank": _bank_settings(),
        "child": found,
        **_history(request, form, child_id=found.id),
        "can_correct": not found.archived,
        "new_interest": services.overview.new_interest(found.id),
    }
    only_history = _wants_only_history(request)
    template = "web/parts/history.html" if only_history else "web/child_history.html"
    return render(request, template, context)


@require_POST
@allowed_in_child_view
def interest_seen(request: HttpRequest) -> HttpResponse:
    """Close the banner about new interest for everyone (section 7 point 3)."""
    form = InterestSeenForm(request.POST)
    if not form.is_valid():
        raise BadRequest
    try:
        services.gateway.close_interest_banner(form.cleaned_data["cycle"])
    except BankNotReady as error:
        messages.warning(request, refusal_text(error))
    except UnknownId:
        # The bank was replaced or deleted meanwhile; the next page shows what is true now.
        pass
    return redirect(_page_or_home(form.cleaned_data["next"]))


def _history(
    request: HttpRequest,
    form: HistoryForm,
    *,
    child_id: str | None = None,
    envelope_id: str | None = None,
) -> dict[str, Any]:
    """What `parts/history.html` needs besides the bank."""
    if not form.is_valid():
        raise Http404
    chosen = form.cleaned_data
    page = chosen["page"] or 1
    history = services.overview.history(
        child_id=child_id,
        envelope_id=envelope_id or chosen.get("envelope") or None,
        item_type=chosen["type"],
        text=chosen["text"],
        page=page,
    )
    if page > 1 and not history.items:
        raise Http404
    return {
        "history": history,
        "history_form": form,
        "is_filtered": any(chosen.get(name) for name in ("type", "envelope", "text")),
        # None leaves the page out of the address.
        "newer_page": page - 1 if page > 2 else None,
        "has_newer": page > 1,
        "older_page": page + 1,
    }


def _wants_only_history(request: HttpRequest) -> bool:
    """Whether HTMX will replace only the history on the page."""
    return request.headers.get("HX-Target") == "history"


def _balance_chart(envelope_id: str) -> dict[str, Any] | None:
    points = services.overview.balance_points(envelope_id)
    if len(points) < 2:
        return None
    first, last = points[0], points[-1]
    if last.balance_halers > first.balance_halers:
        text = gettext("Chart: growth from %(first)s to %(last)s.")
    else:
        text = gettext("Chart: change from %(first)s to %(last)s.")
    return {
        "drawing": balance_chart([(point.at_utc_ms, point.balance_halers) for point in points]),
        "text": text % {"first": crowns(first.balance_halers), "last": money(last.balance_halers)},
        "first_utc_ms": first.at_utc_ms,
        "last_utc_ms": last.at_utc_ms,
    }


def _bank_settings() -> BankConfiguration:
    bank = services.overview.settings()
    if bank is None:
        # The bank was deleted after its child or envelope was read.
        raise Http404
    return bank


@change_form(BankSetupForm)
def bank_setup(request: HttpRequest) -> HttpResponse:
    """The first settings of the bank (SPR-030): the period, the other values, the summary."""
    if request.method != "POST":
        if services.overview.settings() is not None:
            return redirect("home")
        if request.GET.get("period") not in list(RatePeriod):
            context = {
                "periods": PERIOD_LABELS.items(),
                "preset": RatePeriod.WEEK,
                "example": EXAMPLE_HALERS,
                "rows": year_table(),
            }
            return render(request, "web/bank_setup.html", context)

    def review(values: dict[str, Any]) -> Review:
        new = _new_bank(values)
        schedule = new.schedule

        def first_cycle(context: WriteContext) -> NextCycle:
            if context.bank.is_activated():
                raise BankAlreadyActivated
            return first_cycle_after(schedule, context.now_utc_ms)

        first_utc_ms = services.gateway.preview(first_cycle).scheduled_for_utc_ms
        return Review(
            facts=[
                (gettext("Interest"), rate_per(new.global_rate_units, new.rate_period)),
                (gettext("Day when interest is added"), str(WEEKDAYS[schedule.day - 1])),
                (gettext("Time when interest is added"), f"{schedule.local_time:%H:%M}"),
                (gettext("First interest"), local_time(first_utc_ms, schedule.zone_id)),
            ],
            notes=[
                gettext("The bank will use the time zone %(zone)s.") % {"zone": schedule.zone_id},
                full_first_interest(),
                year_text(new.global_rate_units, new.rate_period),
                gettext("You cannot change later whether rates are per week, month or year."),
            ],
            seen={"seen_first_cycle": first_utc_ms},
            warnings=rate_warnings(new.global_rate_units, new.rate_period),
        )

    def save(token: str, values: dict[str, Any]) -> str:
        services.configuration.activate(token, _new_bank(values), values["seen_first_cycle"])
        return reverse("new-child")

    def changed(cycle: NextCycle) -> Changed:
        text = gettext("The first interest will be later than shown: %(time)s.")
        return Changed(text % {"time": local_time(cycle.scheduled_for_utc_ms, cycle.zone_id)})

    note = gettext("Choose the interest for the whole bank and when it is added every week.")
    if settings.DETECTED_ZONE == FALLBACK:
        advice = gettext(
            "Check the time zone: the server does not know which one your family is in."
        )
        note = f"{note} {advice}"
    page = ChangePage(
        kind=FormKind.ACTIVATE,
        title=gettext("Set up the bank"),
        button=gettext("Start the bank"),
        done=gettext("The bank is set up. Now add the first child."),
        back=reverse("bank-setup"),
        note=note,
        note_first=True,
        changed=changed,
    )
    initial = {}
    if request.method != "POST":
        period = RatePeriod(request.GET["period"])
        initial = {
            "period": period.value,
            "rate": DEFAULT_RATE_UNITS.get(period),
            "day": DEFAULT_SCHEDULE_DAY,
            "time": DEFAULT_SCHEDULE_TIME,
            "zone": settings.DETECTED_ZONE,
        }
    return confirmed_form(request, page, initial=initial, review=review, save=save)


def _new_bank(values: dict[str, Any]) -> NewBank:
    return NewBank(
        schedule=Schedule(values["zone"], values["day"], values["time"]),
        rate_period=values["period"],
        global_rate_units=values["rate"],
    )


@change_form(NewChildForm)
def new_child(request: HttpRequest) -> HttpResponse:
    if request.method != "POST" and services.overview.settings() is None:
        # The home page says that the bank must be set up first (SPR-029).
        return redirect("home")

    def save(token: str, values: dict[str, Any]) -> str:
        created = services.bank.create_profile(
            token, values["name"], default_envelope_name=gettext("Savings")
        )
        return reverse("child", args=[created.profile_id])

    page = ChangePage(
        kind=FormKind.CREATE_PROFILE,
        title=gettext("Add a child"),
        button=gettext("Add the child"),
        done=gettext("The child was added."),
        back=reverse("home"),
    )
    return direct_form(request, page, save=save)


@change_form(RenameChildForm)
def rename_child(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    found = services.overview.child(str(profile_id))
    url = reverse("child", args=[profile_id])
    if request.method != "POST" and found.archived:
        # Its page says so. A POST gets the answer of the service, which may be a repeated one.
        return redirect(url)

    def save(token: str, values: dict[str, Any]) -> str:
        services.bank.rename_profile(
            token, found.id, seen_name=values["seen_name"], name=values["name"]
        )
        return url

    def changed(name: str) -> Changed:
        text = gettext("The name has changed in the meantime. It is now: %(name)s.")
        text %= {"name": name}
        return Changed(text, seen={"seen_name": name})

    page = ChangePage(
        kind=FormKind.RENAME_PROFILE,
        title=gettext("Change the name of the child"),
        button=gettext("Save the name"),
        done=gettext("The name was changed."),
        back=url,
        changed=changed,
    )
    initial = {"name": found.name, "seen_name": found.name}
    return direct_form(request, page, initial=initial, save=save)


@change_form(NewEnvelopeForm)
def new_envelope(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    found = services.overview.child(str(profile_id))
    url = reverse("child", args=[profile_id])
    if request.method != "POST" and found.archived:
        return redirect(url)

    def save(token: str, values: dict[str, Any]) -> str:
        envelope_id = services.bank.create_envelope(token, found.id, envelope_settings(values))
        return reverse("envelope", args=[envelope_id])

    page = ChangePage(
        kind=FormKind.CREATE_ENVELOPE,
        title=gettext("Add an envelope (child: %(name)s)") % {"name": found.name},
        button=gettext("Add the envelope"),
        done=gettext("The envelope was added."),
        back=url,
        note=full_first_interest(),
    )
    return direct_form(request, page, save=save)


@change_form(EditEnvelopeForm)
def edit_envelope(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    url = reverse("envelope", args=[envelope_id])
    if request.method != "POST" and (found.envelope.archived or found.child_archived):
        return redirect(url)

    def save(token: str, values: dict[str, Any]) -> str:
        services.bank.edit_envelope(
            token,
            found.envelope.id,
            seen=envelope_settings(values, SEEN),
            settings=envelope_settings(values),
        )
        return url

    def changed(current: EnvelopeSettings) -> Changed:
        none = gettext("none")
        text = gettext(
            "The envelope has changed in the meantime. Name: %(name)s. Goal: %(goal)s. "
            "Caption: %(caption)s."
        ) % {
            "name": current.name,
            "goal": none if current.goal_halers is None else money(current.goal_halers),
            "caption": current.description or none,
        }
        return Changed(text, seen=envelope_values(current, SEEN))

    page = ChangePage(
        kind=FormKind.EDIT_ENVELOPE,
        title=gettext("Edit the envelope"),
        button=gettext("Save the envelope"),
        done=gettext("The envelope was changed."),
        back=url,
        look=look_of(found),
        changed=changed,
    )
    stored = EnvelopeSettings(found.envelope.name, found.description, found.envelope.goal_halers)
    initial = envelope_values(stored) | envelope_values(stored, SEEN)
    return direct_form(request, page, initial=initial, save=save)


def settings_page(request: HttpRequest) -> HttpResponse:
    context = {
        "bank": services.overview.settings(),
        "parents": services.accounts.all(),
        "version": version.version_text(gettext("local build")),
        "guide_url": _GUIDES["cs" if get_language() == "cs" else "en"],
    }
    return render(request, "web/settings.html", context)


@change_form(ScheduleForm)
def change_schedule(request: HttpRequest) -> HttpResponse:
    """The day, time and zone of the interest (TIM-008, TIM-009)."""
    initial = {}
    if request.method != "POST":
        bank = services.overview.settings()
        if bank is None:
            return redirect("home")
        schedule = bank.schedule
        initial = {"day": schedule.day, "time": schedule.local_time, "zone": schedule.zone_id}

    def review(values: dict[str, Any]) -> Review:
        new = _schedule(values)

        def read(context: WriteContext) -> tuple[BankConfiguration, bool, int, NextCycle]:
            configuration = require_configuration(context)
            is_first = context.bank.latest_completed_cycle_utc_ms() is None
            boundary = schedule_boundary(context, configuration)
            next_cycle = next_cycle_after_change(new, context.now_utc_ms, boundary)
            return configuration, is_first, boundary, next_cycle

        configuration, is_first, boundary, next_cycle = services.gateway.preview(read)
        old = configuration.schedule
        seen = {"seen_day": old.day, "seen_time": old.local_time, "seen_zone": old.zone_id}
        planned = configuration.next_cycle.scheduled_for_utc_ms
        if new == old:
            return Review(
                facts=[
                    (gettext("Interest is added"), _schedule_text(old)),
                    (gettext("Next interest"), _instant_text(planned, old.zone_id)),
                ],
                notes=[
                    gettext("The day, time and time zone are the same as now. Nothing will change.")
                ],
                seen={**seen, "seen_next_cycle": planned},
            )

        upcoming = next_cycle.scheduled_for_utc_ms
        days, elapsed = _gap(boundary, upcoming, new.zone_id)
        if is_first:
            text = ngettext(
                "From the setup of the bank to the first interest: %(days)d day.",
                "From the setup of the bank to the first interest: %(days)d days.",
                days,
            )
        else:
            text = ngettext(
                "From the last interest to the next one: %(days)d day.",
                "From the last interest to the next one: %(days)d days.",
                days,
            )
        warnings = []
        if elapsed < timedelta(weeks=1):
            warnings.append(gettext("This is shorter than a week."))
        elif elapsed > timedelta(weeks=1):
            warnings.append(
                gettext("This is longer than a week. No interest is added for the extra time.")
            )
        return Review(
            facts=[
                (
                    gettext("Interest is added"),
                    old_and_new(_schedule_text(old), _schedule_text(new)),
                ),
                (gettext("Next interest before the change"), _instant_text(planned, old.zone_id)),
                (gettext("Next interest after the change"), _instant_text(upcoming, new.zone_id)),
            ],
            notes=[text % {"days": days}, full_first_interest()],
            seen={**seen, "seen_next_cycle": upcoming},
            warnings=warnings,
        )

    def save(token: str, values: dict[str, Any]) -> str | Saved:
        if values["seen_day"] is None or values["seen_time"] is None:
            raise BadRequest
        if not values["seen_zone"] or values["seen_next_cycle"] is None:
            raise BadRequest
        services.configuration.change_schedule(
            token, _schedule(values, SEEN), _schedule(values), values["seen_next_cycle"]
        )
        url = reverse("settings")
        if _schedule(values) == _schedule(values, SEEN):
            return Saved(url, done=gettext("Nothing changed."))
        return url

    def changed(current: Schedule | NextCycle) -> Changed:
        if isinstance(current, Schedule):
            text = gettext("The schedule has changed in the meantime. It is now: %(schedule)s.")
            return Changed(text % {"schedule": _schedule_text(current)})
        text = gettext(
            "With this change, the next interest will come at a different time than shown: "
            "%(time)s."
        )
        return Changed(
            text % {"time": _instant_text(current.scheduled_for_utc_ms, current.zone_id)}
        )

    page = ChangePage(
        kind=FormKind.CHANGE_SCHEDULE,
        title=gettext("Change when the interest is added"),
        button=gettext("Save the schedule"),
        done=gettext("The day and time of the interest were changed."),
        back=reverse("settings"),
        changed=changed,
    )
    return confirmed_form(request, page, initial=initial, review=review, save=save)


def _schedule(values: dict[str, Any], prefix: str = "") -> Schedule:
    return Schedule(values[f"{prefix}zone"], values[f"{prefix}day"], values[f"{prefix}time"])


def _schedule_text(schedule: Schedule) -> str:
    return f"{WEEKDAYS[schedule.day - 1]} {schedule.local_time:%H:%M} {schedule.zone_id}"


def _instant_text(utc_ms: int, zone_id: str) -> str:
    return f"{local_time(utc_ms, zone_id)} {zone_id}"


def _gap(since_utc_ms: int, until_utc_ms: int, zone_id: str) -> tuple[int, timedelta]:
    """Calendar days between two instants in this zone, and the time on its wall clock.

    A wall clock, so that a week in which the clocks are moved is still a week.
    """
    zone = ZoneInfo(zone_id)
    since, until = (
        utc_ms_to_datetime(utc_ms).astimezone(zone).replace(tzinfo=None)
        for utc_ms in (since_utc_ms, until_utc_ms)
    )
    return (until.date() - since.date()).days, until - since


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
            return redirect("bank-setup")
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
    return render(request, "web/sign_in.html", {"form": form, "error": error, **_NO_BANNER})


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


@login_not_required
@require_POST
@allowed_in_child_view
def choose_language(request: HttpRequest) -> HttpResponse:
    """Remember the language on this device (LOC-003). It is not a change of the bank."""
    language = request.POST.get("language", "")
    if language not in dict(settings.LANGUAGES):
        raise BadRequest
    response = redirect(_page_or_home(request.POST.get("next", "")))
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        language,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        httponly=settings.LANGUAGE_COOKIE_HTTPONLY,
        samesite=settings.LANGUAGE_COOKIE_SAMESITE,
    )
    return response


@login_not_required
@require_safe
def header(request: HttpRequest) -> HttpResponse:
    """The header alone, for a page left open, see parts/unlocked_header.html.

    Open to all: a redirect to the sign-in page would throw away what is typed in the page.
    """
    name = "unlocked_header" if session.has_write_mode(request) else "header"
    response = render(request, f"web/parts/{name}.html")
    # The browser asks by itself, so this must not renew the session as every other request does.
    del request.session
    return response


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
    # Only a refused request brings `next`; the button in the header does not.
    context = {
        "form": form,
        "error": error,
        "refused": "next" in request.GET,
        **_NO_BANNER,
    }
    return render(request, "web/unlock.html", context)


def new_account(request: HttpRequest) -> HttpResponse:
    """An account lasts, so write mode alone is not enough: the parent also enters the password."""
    form = AnotherParentForm(request.POST or None)
    error = None
    if form.is_valid():
        try:
            own_account = services.accounts.verify_password(
                request.user.get_username(), form.cleaned_data["own_password"]
            )
            account = services.accounts.create(*form.values())
        except WrongCredentials:
            form.add_error("own_password", gettext("Your own password is wrong."))
        except SignInLocked as locked:
            error = _locked_message(locked)
        except DomainError as refused:
            form.refuse(refused)
        else:
            session.unlock(request, own_account)
            message = gettext("%(name)s can sign in now.") % {"name": account.display_name}
            messages.success(request, message)
            return session.saved(request, reverse("home"))
    return render(request, "web/new_account.html", {"form": form, "error": error})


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


_EXPORT_PROBLEMS = {
    ExportProblem.NOT_READY: _(
        "The bank cannot be backed up now, because its data have not been verified. Whoever runs "
        "the server can find the reason in its log."
    ),
    ExportProblem.NOT_ACTIVATED: _(
        "The bank is not set up yet, so there is nothing to back up yet."
    ),
    ExportProblem.TOO_LARGE: _(
        "No backup was created: the bank is too large for a backup file. Your bank did not change. "
        "Whoever runs the server can copy its database instead."
    ),
    ExportProblem.CHECK_FAILED: _(
        "No backup was created: the file did not pass the check. Your bank did not change. Try "
        "again. If it happens again, whoever runs the server can find the reason in its log."
    ),
    ExportProblem.NOT_STORED: _(
        "No backup was created: the server could not store the file, perhaps because its disk is "
        "full. Your bank did not change. Free some space on the server and try again."
    ),
    ExportProblem.UNEXPECTED: _(
        "No backup was created because of an unexpected error. Your bank did not change. Try "
        "again. If it happens again, whoever runs the server can find the reason in its log."
    ),
}


@fresh_password_required
def export(request: HttpRequest) -> HttpResponse:
    """Everything about a backup but its file; one path, because unlocking returns to it."""
    if request.method != "POST":
        return _export_page(request)
    # No `saved()` after either action: neither changes the bank, so write mode is not extended.
    match request.POST.get("action"):
        case "start":
            try:
                services.exports.start()
            except JobRunning as running:
                # The button was pressed twice if it is an export.
                if running.kind != EXPORT_JOB:
                    error = gettext(
                        "No backup was started, because the server was busy with other work. "
                        "Your bank did not change. Try again in a while."
                    )
                    return _export_page(request, error)
        case "saved":
            try:
                services.exports.confirm_saved(request.POST.get("id", ""))
            except UnknownExport:
                return _export_page(request, _file_gone())
            except ExportNotSent:
                error = gettext(
                    "The file was not downloaded completely yet. Your bank did not change. "
                    "Download the file again."
                )
                return _export_page(request, error)
        case _:
            raise BadRequest
    return redirect("export")


@require_safe
@fresh_password_required
def export_file(request: HttpRequest) -> HttpResponseBase:
    export_id = request.GET.get("id", "")
    try:
        found = services.exports.find_file(export_id)
        # Read by Python and not by FileResponse, whose sendfile would hide where it ended. A HEAD
        # request must not read at all, or the file would count as downloaded.
        content = () if request.method == "HEAD" else services.exports.open(export_id)
    except UnknownExport:
        return _export_page(request, _file_gone(), status=404)
    captured_at = utc_ms_to_datetime(found.captured_at_utc_ms).astimezone(ZoneInfo(found.zone_id))
    return StreamingHttpResponse(
        content,
        content_type="application/zip",
        headers={
            "Content-Length": str(found.size),
            "Content-Disposition": (
                f'attachment; filename="my-first-bank-{captured_at:%Y-%m-%d-%H%M}.zip"'
            ),
        },
    )


def _export_page(
    request: HttpRequest, error: str | None = None, *, status: int = 200
) -> HttpResponse:
    state = services.exports.status()
    context = {
        "error": error,
        "state": state,
        "is_exporting": state.running_job == EXPORT_JOB,
        # The outcome of the last export is outdated while the next one runs.
        "problem": None
        if state.running_job or not state.problem
        else _EXPORT_PROBLEMS[state.problem],
    }
    return render(request, "web/export.html", context, status=status)


def _file_gone() -> str:
    return gettext(
        "This backup file is no longer on the server. Your bank did not change. "
        "Create a new backup."
    )


_DELETION_PROBLEMS = {
    DeletionProblem.NOT_READY: _(
        "The bank cannot be deleted now, because its data have not been verified. You can still "
        "replace it with a backup. Whoever runs the server can find the reason in its log."
    ),
    DeletionProblem.NOT_ACTIVATED: _("The bank is not set up, so there is nothing to delete."),
    DeletionProblem.OUTDATED: _(
        "Nothing was deleted: the bank changed after the backup, perhaps because interest was "
        "added. Create and save a new backup first."
    ),
    DeletionProblem.CHANGED: _(
        "Nothing was deleted: there is a new operation since you opened the page. Look at the "
        "current numbers below and confirm again."
    ),
    DeletionProblem.OLD_FORM: _(
        "Nothing was deleted: the page was out of date. Look at it again and confirm again."
    ),
    DeletionProblem.FILES_LEFT: _(
        "The bank was not deleted, because the server could not delete its copies of the bank. "
        "Some of the copies may be gone. Whoever runs the server can find the reason in its log. "
        "Then try again."
    ),
    DeletionProblem.UNEXPECTED: _(
        "The bank was not deleted because of an unexpected error. Try again. If it happens again, "
        "whoever runs the server can find the reason in its log."
    ),
}


@fresh_password_required
def delete_bank(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        return _delete_bank_page(request)
    form = DeleteBankForm(request.POST)
    action = request.POST.get("action")
    if not form.is_valid() or action not in ("with-backup", "without-backup"):
        raise BadRequest
    with_backup = action == "with-backup"
    try:
        services.deletion.start(
            form.cleaned_data["token"],
            backup_id=request.POST.get("id", "") if with_backup else None,
            without_backup=not with_backup and form.cleaned_data["understood"],
            seen_sequence=form.cleaned_data["seen_sequence"],
        )
    except JobRunning as running:
        # The button was pressed twice if it is a deletion.
        if running.kind != DELETION_JOB:
            error = gettext(
                "Nothing was deleted, because the server was busy with other work. "
                "Try again in a while."
            )
            return _delete_bank_page(request, error)
    except DeletionNotConfirmed:
        error = gettext(
            "Nothing was deleted. First save a backup of the bank as it is now, or confirm that "
            "you do not want one."
        )
        return _delete_bank_page(request, error)
    except (BankNotReady, BankNotActivated):
        # The page says so.
        pass
    # No `saved()`: the deletion only starts here, so write mode is not extended.
    return redirect("delete-bank")


def _delete_bank_page(request: HttpRequest, error: str | None = None) -> HttpResponse:
    state = services.deletion.status()
    context = {
        "error": error,
        "state": state,
        "is_deleting": state.running_job == DELETION_JOB,
        "problem": state.problem and _DELETION_PROBLEMS[state.problem],
    }
    return render(request, "web/delete_bank.html", context)


_IMPORT_PROBLEMS = {
    ImportProblem.SUMMARY_CHANGED: _(
        "Nothing was replaced, because the bank changed after the summary was shown. This import "
        "did not change your bank. Check the new summary below and confirm it again."
    ),
    ImportProblem.FORM_EXPIRED: _(
        "Nothing was replaced, because the form has expired. Your bank did not change. Check the "
        "summary below and confirm it again."
    ),
    ImportProblem.NOT_STORED: _(
        "The import did not succeed: the server could not read or store the data, perhaps because "
        "its disk is full. Your bank did not change. Free some space on the server and try again."
    ),
    ImportProblem.UNEXPECTED: _(
        "The import did not succeed because of an unexpected error. Your bank did not change. Try "
        "again. If it happens again, whoever runs the server can find the reason in its log."
    ),
}


@fresh_password_required
def import_bank(request: HttpRequest) -> HttpResponse:
    """The whole import on one path, because unlocking returns to it."""
    if request.method != "POST":
        return _import_page(request)
    match upload_problem(request):
        case UploadProblem.TOO_LARGE:
            # Before `action` is read: a form in another order would have lost it.
            too_large = BackupTooLarge(limit=BackupLimit.FILE_BYTES, maximum=MAX_ZIP_BYTES)
            return _import_page(request, _refused_file(too_large))
        case UploadProblem.NOT_STORED:
            return _import_page(request, str(_IMPORT_PROBLEMS[ImportProblem.NOT_STORED]))
        case None:
            pass
    # No `saved()`: the job replaces the bank only after this response.
    try:
        match request.POST.get("action"):
            case "check":
                upload = request.FILES.get("file")
                if not isinstance(upload, StoredUpload):
                    return _import_page(request, gettext("Choose a backup file first."))
                services.imports.check(upload.path)
            case "confirm":
                return _confirm_import(request)
            case "cancel":
                services.imports.cancel(request.POST.get("id", ""))
            case _:
                raise BadRequest
    except JobRunning as running:
        # The button was pressed twice if it is an import.
        if running.kind != IMPORT_JOB:
            error = gettext(
                "Nothing was started, because the server was busy with other work. Your bank did "
                "not change. Try again in a while."
            )
            return _import_page(request, error)
    except FileNotFoundError:
        # A deletion of the bank empties the directory that the upload was in.
        return _import_page(request, str(_IMPORT_PROBLEMS[ImportProblem.NOT_STORED]))
    return redirect("import")


def _confirm_import(request: HttpRequest) -> HttpResponse:
    try:
        seen_sequence = int(request.POST.get("seen_sequence", ""))
    except ValueError:
        raise BadRequest from None
    if request.POST.get("confirmed") != "on":
        error = gettext(
            "Nothing was replaced. Your bank did not change. Tick the box if you want to replace "
            "the whole bank."
        )
        return _import_page(request, error)
    try:
        services.imports.confirm(
            request.POST.get("token", ""), request.POST.get("id", ""), seen_sequence
        )
    except UnknownCandidate:
        # Most likely sent twice, if an import has just ended; the page shows how.
        if services.imports.status().imported is None:
            error = gettext(
                "This file is no longer on the server, so nothing was replaced. Your bank did not "
                "change. Continue with what this page shows now."
            )
            return _import_page(request, error)
    return redirect("import")


def _import_page(request: HttpRequest, error: str | None = None) -> HttpResponse:
    state = services.imports.status()
    problem = place = None
    # The outcome of the last job is outdated while the next one runs.
    if state.running_job is None:
        match state.problem:
            case ImportProblem():
                problem = _IMPORT_PROBLEMS[state.problem]
            case BackupRefused():
                problem = _refused_file(state.problem)
                if isinstance(state.problem, InvalidBackupData):
                    place = state.problem.path
            case None:
                pass
    candidate = state.candidate
    banks = []
    if candidate is not None:
        current = candidate.current
        banks = [
            {
                "title": gettext("The current bank"),
                "summary": current.summary,
                "balance": current.summary and money(current.summary.balance_halers),
                "unverified": not current.verified,
                "unreadable": not current.readable,
            },
            {
                "title": gettext("The backup"),
                "summary": candidate.summary,
                "balance": money(candidate.summary.balance_halers),
            },
        ]
    context = {
        "error": error,
        "state": state,
        "is_importing": state.running_job == IMPORT_JOB,
        "problem": problem,
        "place": place,
        "banks": banks,
        "can_export": services.exports.status().can_start,
        "token": services.imports.issue_token() if candidate is not None else None,
    }
    return render(request, "web/import.html", context)


def _refused_file(error: BackupRefused) -> str:
    match error:
        case UnsupportedBackupVersion():
            return gettext(
                "The backup was made by a newer version of the app, which this one cannot read. "
                "Your bank did not change. Update the app on this server, then upload the file "
                "again."
            )
        case BackupTooLarge(limit=BackupLimit.FILE_BYTES):
            return gettext(
                "The file is too large: a backup, or a part of it, can have at most %(maximum)s. "
                "Your bank did not change. Check that you chose the right file."
            ) % {"maximum": filesizeformat(error.maximum)}
        case BackupTooLarge(limit=BackupLimit.STRING_BYTES):
            return gettext(
                "A text in the file is too long: at most %(maximum)s is allowed. Your bank "
                "did not change. Check that you chose the right file."
            ) % {"maximum": filesizeformat(error.maximum)}
        case BackupTooLarge():
            return gettext(
                "The data in the file are nested too deeply: at most %(maximum)d levels are "
                "allowed. Your bank did not change. Check that you chose the right file."
            ) % {"maximum": error.maximum}
        case BackupDamaged():
            return gettext(
                "The file is damaged: its contents do not match its checksums. Your bank did not "
                "change. Copy the file from its original place again, or use another backup."
            )
        case InvalidBackupData():
            return gettext(
                "The data in the file do not look like a backup. Your bank did not change. "
                "Use a file exactly as this app made it."
            )
        case InconsistentBackup():
            return gettext(
                "The records in the file contradict each other, so it cannot be used. Your bank "
                "did not change. Use another backup. Whoever runs the server can find the "
                "reason in its log."
            )
        case _:
            return gettext(
                "This file is not a backup made by this app. Your bank did not change. Choose the "
                "ZIP file exactly as it was downloaded, not unpacked or packed again."
            )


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
        # All but the last only accept POST. Unlocking right after a sign-in would ask twice.
        and urlsplit(url).path
        not in map(reverse, ("sign-out", "lock", "interest-seen", "language", "unlock"))
    ):
        if urlsplit(url).path == reverse("export-file"):
            # After a download the browser would stay on the page that asked for the password.
            return reverse("export")
        return url
    return reverse("home")


def _locked_message(locked: SignInLocked) -> str:
    minutes = session.minutes_until(locked.until_utc_ms)
    return ngettext(
        "Too many failed attempts. Try again in %(minutes)d minute.",
        "Too many failed attempts. Try again in %(minutes)d minutes.",
        minutes,
    ) % {"minutes": minutes}
