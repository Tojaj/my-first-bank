"""The common form of all changes of the bank (TIM-018, OPR-028, OPR-029, spec section 5).

A direct form saves at once. A confirmed form first shows a summary: the answer to `review`, whose
buttons send `confirm` or `edit`. Both live on one path with a GET page, because unlocking returns
to it. The server stores nothing between the steps: a summary carries the normalized values and, in
fields named `seen_...`, what the parent saw.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, time
from functools import cache, wraps
from typing import Any, ClassVar, cast
from zoneinfo import available_timezones

from django import forms
from django.contrib import messages
from django.core.exceptions import BadRequest
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.http.response import HttpResponseBase
from django.shortcuts import render
from django.utils.choices import CallableChoiceIterator
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from domain.errors import (
    AllocationExceedsTotal,
    AmountOutOfRangeError,
    BalanceNotZero,
    BankAlreadyActivated,
    BankNotActivated,
    BankNotReady,
    BudgetBelowDrawdown,
    CoefficientOutOfRange,
    ControlCharacterError,
    DefaultEnvelopeProtected,
    DomainError,
    EndNotInFuture,
    EnvelopeArchived,
    EnvelopeOfAnotherProfile,
    InsufficientFunds,
    InvalidDate,
    InvalidLocalTime,
    InvalidNumberError,
    InvalidRequestToken,
    InvalidTransfer,
    MatchingAlreadyActive,
    MatchingEnded,
    MoneyLimitExceeded,
    NotArchived,
    NumberTooLongError,
    ProfileArchived,
    RateOutOfRange,
    ReferenceToAnotherEnvelope,
    SummaryChanged,
    TextLengthError,
    UnknownId,
    UnknownZone,
    ZeroAmountError,
)
from domain.gateway import Change, WriteContext, WriteGateway
from domain.money import MAX_MONEY_HALERS, parse_hundredths
from domain.requests import FormKind
from domain.schedule import parse_date, parse_local_time, require_zone
from domain.text import clean_name, clean_note
from mfb import services
from persistence.request_tokens import issue_token
from web import session
from web.decorators import settles_due_interest
from web.templatetags.bank import money, parse_typed_amount, plain_number, rate

SEEN = "seen_"

# Whole sentences, because Czech needs the operation in another case.
_NOT_ENOUGH_MONEY = {
    FormKind.WITHDRAWAL: _(
        "Cannot perform withdrawal of %(requested)s: available balance %(available)s, requested "
        "%(requested)s. Nothing was saved. Reduce the amount or select another envelope."
    ),
    FormKind.TRANSFER: _(
        "Cannot perform transfer of %(requested)s: available balance %(available)s, requested "
        "%(requested)s. Nothing was saved. Reduce the amount or select another envelope."
    ),
    FormKind.CORRECTION: _(
        "Cannot perform correction of %(requested)s: available balance %(available)s, requested "
        "%(requested)s. Nothing was saved. Reduce the amount or select another envelope."
    ),
}


def refusal_text(error: DomainError, kind: FormKind | None = None) -> str:
    """Why the change was refused, that nothing was saved, and what to do (section 5 point 7).

    `kind` is that of the form; the check of a single field has none. An error without a text here
    is raised again: it means a mistake in the code or damaged data, which belong into the log.
    """
    match error:
        case InsufficientFunds() if kind is not None and kind in _NOT_ENOUGH_MONEY:
            return _NOT_ENOUGH_MONEY[kind] % {
                "requested": money(error.requested_halers),
                "available": money(error.available_halers),
            }
        case MoneyLimitExceeded():
            return gettext(
                "Cannot perform the operation: it would exceed the limit %(limit)s (envelope "
                "balance). Nothing was saved. Reduce the amount or select another envelope."
            ) % {"limit": money(MAX_MONEY_HALERS)}
        case AllocationExceedsTotal():
            return gettext(
                "The parts add up to %(excess)s more than the whole deposit. Nothing was saved. "
                "Reduce the parts or raise the whole deposit."
            ) % {"excess": money(error.excess_halers)}
        case AmountOutOfRangeError():
            return gettext(
                "The amount must be from %(minimum)s to %(maximum)s. Nothing was saved. Correct "
                "the amount."
            ) % {"minimum": money(error.minimum), "maximum": money(error.maximum)}
        case ZeroAmountError():
            return gettext("The amount cannot be zero. Nothing was saved. Correct the amount.")
        case RateOutOfRange():
            return gettext(
                "The rate must be from %(minimum)s to %(maximum)s. Nothing was saved. Correct the "
                "rate."
            ) % {"minimum": rate(0), "maximum": rate(error.maximum)}
        case CoefficientOutOfRange():
            return gettext(
                "The parent can add from %(minimum)s to %(maximum)s for every 1 Kč of the child. "
                "Nothing was saved. Correct the amount."
            ) % {"minimum": money(error.minimum), "maximum": money(error.maximum)}
        case InvalidNumberError():
            return gettext(
                "This is not a number with at most two decimal places. Nothing was saved. Enter "
                "it, for example, as %(example)s."
            ) % {"example": plain_number(1250)}
        case NumberTooLongError():
            return gettext("The number is too long. Nothing was saved. Enter a smaller number.")
        case ControlCharacterError():
            return gettext(
                "The text contains a tab, line break or other control character. Nothing was "
                "saved. Remove it."
            )
        case TextLengthError(minimum=0):
            return gettext(
                "The text is too long. Nothing was saved. Use at most %(maximum)d characters."
            ) % {"maximum": error.maximum}
        case TextLengthError():
            return gettext(
                "The text is empty or too long. Nothing was saved. Use %(minimum)d to %(maximum)d "
                "characters."
            ) % {"minimum": error.minimum, "maximum": error.maximum}
        case InvalidDate():
            return gettext(
                "This is not a date from the year 2000 to 2100. Nothing was saved. Correct the "
                "date."
            )
        case InvalidLocalTime():
            return gettext(
                "This is not a time from 00:00 to 23:59. Nothing was saved. Correct the time."
            )
        case UnknownZone():
            return gettext(
                "The server does not know this time zone. Nothing was saved. Choose another one, "
                "for example Europe/Prague."
            )
        case InvalidTransfer():
            return gettext(
                "Money can only be transferred between two different envelopes of one child. "
                "Nothing was saved. Select another envelope."
            )
        case EnvelopeOfAnotherProfile():
            return gettext(
                "The envelope belongs to another child. Nothing was saved. Select an envelope of "
                "this child."
            )
        case ReferenceToAnotherEnvelope():
            return gettext(
                "The corrected movement belongs to another envelope. Nothing was saved. Select a "
                "movement of this envelope."
            )
        case EnvelopeArchived():
            return gettext(
                "This envelope is archived, so it can only be viewed. Nothing was saved. Restore "
                "the envelope first."
            )
        case ProfileArchived():
            return gettext(
                "This child is archived, so it can only be viewed. Nothing was saved. Restore the "
                "child first."
            )
        case NotArchived():
            return gettext(
                "It is not archived any more. Nothing was saved. There is nothing left to do."
            )
        case DefaultEnvelopeProtected():
            return gettext(
                "The default envelope of a child cannot be archived. Nothing was saved. You can "
                "rename it, or archive the whole child."
            )
        case BalanceNotZero():
            return gettext(
                "Only an envelope or a child without money can be archived. Nothing was saved. "
                "Transfer or withdraw the money first."
            )
        case MatchingAlreadyActive():
            return gettext(
                "The parent already adds to deposits into this envelope. Nothing was saved. "
                "Change or end the current rule first."
            )
        case MatchingEnded():
            return gettext(
                "This rule for adding to deposits has already ended. Nothing was saved. Create a "
                "new one."
            )
        case EndNotInFuture():
            return gettext("The end must be in the future. Nothing was saved. Choose a later day.")
        case BudgetBelowDrawdown():
            return gettext(
                "The parent has already added %(drawn)s, so the limit cannot be lower. Nothing was "
                "saved. Raise the limit."
            ) % {"drawn": money(error.drawn_halers)}
        case BankNotReady():
            return gettext(
                "Nothing was saved, because the data of the bank have not been verified. The bank "
                "can only be viewed now. Whoever runs the server can find the reason in its log."
            )
        case BankNotActivated():
            return gettext("The bank is not set up yet. Nothing was saved. Set up the bank first.")
        case BankAlreadyActivated():
            return gettext(
                "The bank is already set up. Nothing was saved. Change its settings one by one."
            )
        case _:
            raise error


# Fields


class _CheckedField(forms.CharField):
    """A text that the domain checks as it was typed, with the reason of a refusal at the field.

    Django's own checks do not run: they would trim the text or name another reason.
    """

    def __init__(self, **options: Any) -> None:
        super().__init__(strip=False, **options)

    def clean(self, value: Any) -> Any:
        text = self.to_python(value) or ""
        if self.required and self.is_empty(text):
            message = gettext("This field is empty. Nothing was saved. Fill it in.")
            raise forms.ValidationError(message, code="required")
        try:
            return self.checked(text)
        except DomainError as error:
            raise forms.ValidationError(refusal_text(error)) from None

    def is_empty(self, text: str) -> bool:
        return not text

    def checked(self, text: str) -> Any:
        raise NotImplementedError


class NameField(_CheckedField):
    def checked(self, text: str) -> str:
        return clean_name(text)


class NoteField(_CheckedField):
    """A note or a caption. Usually `required=False`, which gives an empty text."""

    def checked(self, text: str) -> str:
        return clean_note(text)


class HundredthsField(_CheckedField):
    """A rate or a coefficient, typed with at most two decimal places; for money `AmountField`.

    `check` returns the hundredths or raises a `DomainError`. An empty field gives None if it is
    not required, and is never 0 (section 5 point 2).
    """

    widget = forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"})

    def __init__(self, *, check: Callable[[int], int], **options: Any) -> None:
        super().__init__(**options)
        self.check = check

    def parse(self, text: str) -> int:
        return parse_hundredths(text)

    def is_empty(self, text: str) -> bool:
        return not text.strip()

    def checked(self, text: str) -> int | None:
        return None if self.is_empty(text) else self.check(self.parse(text))

    def prepare_value(self, value: Any) -> Any:
        """Hundredths as a parent would type them; what was typed stays as it is."""
        return plain_number(value) if isinstance(value, int) else value


class AmountField(HundredthsField):
    """Money, which on an English page may have commas between thousands."""

    def parse(self, text: str) -> int:
        return parse_typed_amount(text)


class LocalTimeField(_CheckedField):
    """A time of the day as `HH:mm`."""

    widget = forms.TextInput(attrs={"type": "time"})

    def checked(self, text: str) -> time:
        return parse_local_time(text)

    def prepare_value(self, value: Any) -> Any:
        return f"{value:%H:%M}" if isinstance(value, time) else value


class SelectField(_CheckedField):
    """A list in which nothing is chosen before the parent does it.

    `choice` turns a value into its result, and raises a `ValueError` for one that is not offered.
    """

    def __init__(
        self,
        *,
        choice: Callable[[str], Any] = str,
        choices: Sequence[tuple[str, Any]] = (),
        widget: forms.Select | forms.RadioSelect | None = None,
        **options: Any,
    ) -> None:
        super().__init__(widget=widget or forms.Select(), **options)
        self.choice = choice
        self.offer(choices)

    def offer(self, choices: Sequence[tuple[str, Any]]) -> None:
        """Set the choices, for a list that depends on the bank."""
        if isinstance(self.widget, forms.RadioSelect):
            self.widget.choices = list(choices)
            return
        assert isinstance(self.widget, forms.Select)  # noqa: S101 - set above
        self.widget.choices = [("", _("Choose")), *choices]

    def checked(self, text: str) -> Any:
        try:
            return self.choice(text)
        except ValueError:
            # No page of the app could send it.
            raise BadRequest from None


class DateField(_CheckedField):
    """A calendar day. An empty field gives None if it is not required."""

    widget = forms.TextInput(attrs={"type": "date"})

    def checked(self, text: str) -> date | None:
        return parse_date(text) if text else None

    def prepare_value(self, value: Any) -> Any:
        return value.isoformat() if isinstance(value, date) else value


@cache
def _zones() -> list[tuple[str, str]]:
    return [(zone, zone) for zone in sorted(available_timezones()) if "/" in zone]


def _zone_choices() -> Iterator[tuple[str, str]]:
    yield from _zones()


class ZoneField(_CheckedField):
    """Every `Area/Location` zone of the system, in an ordinary list (TIM-026 point 4)."""

    def __init__(self, **options: Any) -> None:
        # Read only when a page shows the list, because it is slow.
        super().__init__(
            widget=forms.Select(choices=CallableChoiceIterator(_zone_choices)), **options
        )

    def checked(self, text: str) -> str:
        return require_zone(text)


# Forms


class ChangeForm(forms.Form):
    """What the parent types, and hidden fields `seen_...` with what they saw meanwhile."""

    # The field at which an error of the service is shown; any other error concerns the whole form.
    error_fields: ClassVar[Mapping[type[DomainError], str]] = {}

    @classmethod
    def typed_values(cls, data: QueryDict) -> dict[str, list[str]]:
        """The values that may wait in the session until the parent unlocks (section 6 point 4).

        Only the fields of the form, so neither tokens nor anything unknown. A form with fields
        that depend on the bank must add them here. Nothing if the form has only hidden fields:
        then its page shows a new summary, and nothing was typed.
        """
        if all(field.widget.is_hidden for field in cls.base_fields.values()):
            return {}
        return {
            name: data.getlist(name)
            for name, field in cls.base_fields.items()
            if name in data and not isinstance(field.widget, forms.PasswordInput)
        }

    @classmethod
    def initial_from(cls, typed: Mapping[str, list[str]]) -> dict[str, Any]:
        """`typed_values` as initial values, which are shown without being checked."""
        data = QueryDict(mutable=True)
        for name, values in typed.items():
            data.setlist(name, values)
        return {
            name: field.widget.value_from_datadict(data, {}, name)
            for name, field in cls.base_fields.items()
            if name in typed
        }

    def refuse(self, error: DomainError, kind: FormKind) -> None:
        text = refusal_text(error, kind)
        self.add_error(self.error_fields.get(type(error)), text)

    def require_hidden_values(self, *, seen: bool) -> None:
        """Raise `BadRequest` for hidden values that no page of the app could send.

        `seen`: also if one of the values that the parent saw is missing.
        """
        for bound in self.hidden_fields():
            missing = bound.name.startswith(SEEN) and bound.html_name not in self.data
            if self.has_error(bound.name) or (seen and missing):
                raise BadRequest


# Summaries


class _Rehearsal:
    """Performs a change inside `gateway.preview`, which then takes it back."""

    def __init__(self, context: WriteContext) -> None:
        self._context = context

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        return change(self._context)


def rehearsal(context: WriteContext) -> WriteGateway:
    """A gateway for a service that only calls `execute_change`, to use in `gateway.preview`.

    So a summary shows what the service itself would store, and is refused for the same reasons.
    """
    return cast(WriteGateway, _Rehearsal(context))


# Pages


@dataclass(frozen=True)
class Changed:
    """What another parent changed since this one opened the form or saw the summary."""

    text: str
    # New values for the `seen_...` fields. Only for a direct form; a review brings its own.
    seen: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChangePage:
    """What differs between the pages of the changes."""

    kind: FormKind
    title: str
    # The button that saves.
    button: str
    # Said after the change was saved.
    done: str
    # Address of the page to return to without saving.
    back: str
    # What the parent must know before filling in the form.
    note: str = ""
    # Explains `SummaryChanged.current`; needed if the service can raise that error.
    changed: Callable[[Any], Changed] | None = None
    # More arguments of the form, for one whose fields depend on the bank.
    form_options: Mapping[str, Any] = field(default_factory=dict)
    # Texts and addresses of links that help after this refusal (section 5 point 7).
    ways_out: Callable[[DomainError], Sequence[tuple[str, str]]] = lambda _error: ()
    # The color of the envelope that the page is about, see web/looks.py.
    look: str = ""
    # The icon of `button`.
    icon: str = "check"
    # Whether `note` introduces the form; otherwise it stands below the fields.
    note_first: bool = False


@dataclass(frozen=True)
class ReviewPart:
    """What one envelope gets from a deposit."""

    name: str
    # The color of the envelope, see web/looks.py.
    look: str
    amount_halers: int
    # Whole sentences: the automatic rest, what the parent adds and by which rule.
    rest: str
    matching: Sequence[str]
    old_balance_halers: int
    new_balance_halers: int


@dataclass(frozen=True)
class Review:
    """The summary that the parent confirms."""

    # Names and normalized values.
    facts: Sequence[tuple[str, str]]
    # Whole sentences below them that do not warn.
    notes: Sequence[str] = ()
    # Values of the `seen_...` fields, to be compared when the change is saved.
    seen: Mapping[str, Any] = field(default_factory=dict)
    warnings: Sequence[str] = ()
    # Only for a deposit: the whole amount and what each envelope gets, shown above the facts.
    total_halers: int | None = None
    parts: Sequence[ReviewPart] = ()


@dataclass(frozen=True)
class NoChange:
    """Instead of a summary: the entered values are those that the bank already has."""

    # Whole sentences: that nothing was saved, and what applies.
    text: str


@dataclass(frozen=True)
class Saved:
    """Where to go after a change was saved, and what to say beside `ChangePage.done`.

    `more` must come from the result of the service, so that a repeated request says the same.
    `done` replaces `ChangePage.done`; the same rule holds for the saved values.
    """

    url: str
    more: str = ""
    done: str = ""


# Saves the values under the token and returns the address of the next page.
type Save = Callable[[str, dict[str, Any]], str | Saved]

type View = Callable[..., HttpResponseBase]


def change_form(form: type[ChangeForm]) -> Callable[[View], View]:
    """Mark a view as the page of this form, which `direct_form` or `confirmed_form` answers.

    The page asks for the password before anything is typed. If write mode ends meanwhile, the
    guard keeps the typed values. An unknown ID is a page that does not exist.
    """

    def mark(view: View) -> View:
        settling = settles_due_interest(view)

        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
            if not session.has_write_mode(request):
                return session.ask_for_password(request)
            try:
                return settling(request, *args, **kwargs)
            except UnknownId:
                raise Http404 from None

        wrapper.change_form = form  # type: ignore[attr-defined] - read here and by the guard
        return wrapper

    return mark


def direct_form(
    request: HttpRequest,
    page: ChangePage,
    *,
    initial: Mapping[str, Any] | None = None,
    save: Save,
) -> HttpResponse:
    """Answer a form that saves at once: names, goals and captions."""
    if request.method != "POST":
        return _open_form(request, page, initial, button=page.button)
    form = _form(request, page, request.POST)
    form.require_hidden_values(seen=True)
    warning = ""
    if form.is_valid():
        try:
            return _saved(request, page, save(_token(request), form.cleaned_data))
        except SummaryChanged as error:
            changed = _explained(page, error)
            advice = gettext(
                "Nothing was saved. What you entered is still in the form. Save it again if it "
                "should replace this change."
            )
            warning = f"{changed.text} {advice}"
            data = request.POST.copy()
            for name, value in changed.seen.items():
                data[name] = _hidden(value)
            form = _form(request, page, data)
        except InvalidRequestToken:
            warning = gettext(
                "The form has expired. Nothing was saved. Check what you entered and save it again."
            )
        except DomainError as error:
            form.refuse(error, page.kind)
    return _form_page(request, page, form, button=page.button, warning=warning)


def confirmed_form(
    request: HttpRequest,
    page: ChangePage,
    *,
    initial: Mapping[str, Any] | None = None,
    review: Callable[[dict[str, Any]], Review | NoChange],
    save: Save,
) -> HttpResponse:
    """Answer a form with a summary: whatever moves money or changes a rule.

    `review` checks the values like the change itself, so it reads the bank in `gateway.preview`.
    If it finds nothing to confirm, the form stays open and says so.
    A form with only hidden fields has nothing to fill in, so its page is already the summary.
    """
    data, action = request.POST, request.POST.get("action")
    if request.method != "POST":
        if _form(request, page).visible_fields():
            return _open_form(request, page, initial)
        data, action = QueryDict(mutable=True), "review"
        data.update({name: _hidden(value) for name, value in (initial or {}).items()})
    if action not in ("review", "confirm", "edit"):
        raise BadRequest
    form = _form(request, page, data)
    form.require_hidden_values(seen=action == "confirm")
    ways_out: Sequence[tuple[str, str]] = ()
    warning = ""
    if action != "edit" and form.is_valid():
        meanwhile = advice = ""
        try:
            if action == "confirm":
                try:
                    return _saved(request, page, save(_token(request), form.cleaned_data))
                except SummaryChanged as error:
                    meanwhile = _explained(page, error).text
                    advice = gettext("Nothing was saved. Check the summary and confirm it again.")
                except InvalidRequestToken:
                    advice = gettext(
                        "The form has expired. Nothing was saved. Check the summary and confirm "
                        "it again."
                    )
            result = review(form.cleaned_data)
            if isinstance(result, Review):
                warning = f"{meanwhile} {advice}".strip()
                return _summary_page(request, page, form, result, warning)
            warning = f"{meanwhile} {result.text}".strip()
        except DomainError as error:
            form.refuse(error, page.kind)
            ways_out = page.ways_out(error)
    return _form_page(request, page, form, warning=warning, ways_out=ways_out)


def _form_class(request: HttpRequest) -> type[ChangeForm]:
    """The form of `change_form`, so that a page and the guard cannot use different ones."""
    assert request.resolver_match is not None  # noqa: S101 - every view was resolved
    return request.resolver_match.func.change_form  # type: ignore[attr-defined] - set above


def _form(
    request: HttpRequest,
    page: ChangePage,
    data: QueryDict | None = None,
    initial: dict[str, Any] | None = None,
) -> ChangeForm:
    return _form_class(request)(data, initial=initial, **page.form_options)


def _token(request: HttpRequest) -> str:
    return request.POST.get("token", "")


def _explained(page: ChangePage, error: SummaryChanged) -> Changed:
    if page.changed is None:
        raise error
    return page.changed(error.current)


def _saved(request: HttpRequest, page: ChangePage, saved: str | Saved) -> HttpResponse:
    if isinstance(saved, str):
        saved = Saved(saved)
    messages.success(request, f"{saved.done or page.done} {saved.more}".rstrip())
    return session.saved(request, saved.url)


def _open_form(
    request: HttpRequest,
    page: ChangePage,
    initial: Mapping[str, Any] | None,
    *,
    button: str = "",
) -> HttpResponse:
    values = dict(initial or {})
    warning = ""
    # A HEAD request shows nothing.
    if request.method == "GET" and (typed := session.take_typed_values(request)) is not None:
        # Also what the parent saw then, so that a change made meanwhile is noticed.
        values |= _form_class(request).initial_from(typed)
        warning = session.entries_kept_message()
    form = _form(request, page, initial=values)
    return _form_page(request, page, form, button=button, warning=warning)


def _form_page(
    request: HttpRequest,
    page: ChangePage,
    form: ChangeForm,
    *,
    button: str = "",
    warning: str = "",
    ways_out: Sequence[tuple[str, str]] = (),
) -> HttpResponse:
    context = {
        "page": page,
        "form": form,
        "has_field_errors": any(bound.errors for bound in form.visible_fields()),
        # A confirmed form gets its token with the summary.
        "button": button,
        "token": issue_token(page.kind, services.clock) if button else None,
        "warning": warning,
        "ways_out": ways_out,
    }
    return render(request, "web/change.html", context)


def _summary_page(
    request: HttpRequest, page: ChangePage, form: ChangeForm, review: Review, warning: str
) -> HttpResponse:
    context = {
        "page": page,
        "review": review,
        # Not the submitted form: this one carries the normalized values.
        "form": _form(request, page, initial={**form.cleaned_data, **review.seen}),
        "token": issue_token(page.kind, services.clock),
        "warning": warning,
    }
    return render(request, "web/change_summary.html", context)


def _hidden(value: Any) -> str:
    return "" if value is None else str(value)
