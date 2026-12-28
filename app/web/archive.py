"""The pages that put away an empty envelope or child and bring them back (FR2.9)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from django import forms
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext

from domain.bank import BankService
from domain.errors import BalanceNotZero, DefaultEnvelopeProtected, DomainError, ProfileArchived
from domain.gateway import WriteContext
from domain.matching import MatchingRule, has_expired
from domain.requests import FormKind
from mfb import services
from persistence.overview import EnvelopeRow
from web.changes import (
    Changed,
    ChangeForm,
    ChangePage,
    Review,
    change_form,
    confirmed_form,
    rehearsal,
)
from web.looks import look_of
from web.templatetags.bank import money


class ArchiveForm(ChangeForm):
    # IDs of the rules that the parent was told will end, separated by spaces (OPR-029).
    seen_rules = forms.CharField(required=False, widget=forms.HiddenInput)


class RestoreForm(ChangeForm):
    """Restoring takes nothing from the parent but the confirmation."""


@change_form(ArchiveForm)
def archive_envelope(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    envelope = found.envelope
    url = reverse("envelope", args=[envelope_id])
    if request.method != "POST" and (envelope.archived or found.child_archived):
        # That page says so.
        return redirect(url)

    def review(values: dict[str, str]) -> Review:
        rules = _rehearse_archiving(
            lambda _context: [envelope.id],
            lambda service, confirmed: service.archive_envelope("", envelope.id, confirmed),
        )
        return _archive_review(
            facts=[
                (gettext("Child"), found.child_name),
                (gettext("Envelope"), envelope.name),
            ],
            stays=gettext(
                "The envelope moves to the archive. Its history, numbers, name, goal and interest "
                "stay, and you can restore it later."
            ),
            rules=rules,
        )

    def save(token: str, values: dict[str, str]) -> str:
        services.bank.archive_envelope(token, envelope.id, _confirmed(values))
        return url

    def ways_out(error: DomainError) -> Sequence[tuple[str, str]]:
        if isinstance(error, DefaultEnvelopeProtected):
            text = gettext("Archive the whole child %(name)s") % {"name": found.child_name}
            return [(text, reverse("archive-child", args=[found.child_id]))]
        return _emptying_links(found.child_id, error)

    page = ChangePage(
        kind=FormKind.ARCHIVE_ENVELOPE,
        title=gettext("Archive the envelope %(name)s") % {"name": envelope.name},
        button=gettext("Archive the envelope"),
        look=look_of(found),
        icon="archive",
        done=gettext("The envelope was archived."),
        back=url,
        changed=_rules_changed,
        ways_out=ways_out,
    )
    return confirmed_form(request, page, review=review, save=save)


@change_form(RestoreForm)
def restore_envelope(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    envelope = found.envelope
    url = reverse("envelope", args=[envelope_id])
    if request.method != "POST" and not (envelope.archived or found.child_archived):
        return redirect(url)

    def review(values: dict[str, str]) -> Review:
        services.gateway.preview(
            lambda context: BankService(rehearsal(context)).restore_envelope("", envelope.id)
        )
        return Review(
            facts=[
                (gettext("Child"), found.child_name),
                (gettext("Envelope"), envelope.name),
            ],
            notes=[gettext("The envelope comes back with its history. Its balance is zero.")],
        )

    def save(token: str, values: dict[str, str]) -> str:
        services.bank.restore_envelope(token, envelope.id)
        return url

    def ways_out(error: DomainError) -> Sequence[tuple[str, str]]:
        if not isinstance(error, ProfileArchived):
            return ()
        text = gettext("Restore the child %(name)s") % {"name": found.child_name}
        return [(text, reverse("restore-child", args=[found.child_id]))]

    page = ChangePage(
        kind=FormKind.RESTORE_ENVELOPE,
        title=gettext("Restore the envelope %(name)s") % {"name": envelope.name},
        button=gettext("Restore the envelope"),
        icon="restore",
        done=gettext(
            "The envelope was restored. A rule that ended when it was archived stays ended."
        ),
        back=url,
        ways_out=ways_out,
    )
    return confirmed_form(request, page, review=review, save=save)


@change_form(ArchiveForm)
def archive_child(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    child = services.overview.child(str(profile_id))
    url = reverse("child", args=[profile_id])
    if request.method != "POST" and child.archived:
        return redirect(url)

    def review(values: dict[str, str]) -> Review:
        rules = _rehearse_archiving(
            lambda context: context.bank.envelope_ids(child.id),
            lambda service, confirmed: service.archive_profile("", child.id, confirmed),
        )
        return _archive_review(
            facts=[(gettext("Child"), child.name)],
            stays=gettext(
                "The child moves to the archive with all envelopes. Their history, numbers, "
                "names, goals and interest stay, and you can restore the child later."
            ),
            rules=rules,
        )

    def save(token: str, values: dict[str, str]) -> str:
        services.bank.archive_profile(token, child.id, _confirmed(values))
        return url

    page = ChangePage(
        kind=FormKind.ARCHIVE_PROFILE,
        title=gettext("Archive the child %(name)s") % {"name": child.name},
        button=gettext("Archive the child"),
        icon="archive",
        done=gettext("The child was archived."),
        back=url,
        changed=_rules_changed,
        ways_out=lambda error: _emptying_links(child.id, error),
    )
    return confirmed_form(request, page, review=review, save=save)


@change_form(RestoreForm)
def restore_child(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    child = services.overview.child(str(profile_id))
    url = reverse("child", args=[profile_id])
    if request.method != "POST" and not child.archived:
        return redirect(url)

    def review(values: dict[str, str]) -> Review:
        services.gateway.preview(
            lambda context: BankService(rehearsal(context)).restore_profile("", child.id)
        )
        return Review(
            facts=[(gettext("Child"), child.name)],
            notes=[gettext("The child comes back with the history of all envelopes.")],
        )

    def save(token: str, values: dict[str, str]) -> str:
        services.bank.restore_profile(token, child.id)
        return url

    page = ChangePage(
        kind=FormKind.RESTORE_PROFILE,
        title=gettext("Restore the child %(name)s") % {"name": child.name},
        button=gettext("Restore the child"),
        icon="restore",
        done=gettext(
            "The child was restored. Envelopes that were archived separately stay archived. "
            "A rule that ended when the child was archived stays ended."
        ),
        back=url,
    )
    return confirmed_form(request, page, review=review, save=save)


# What archiving ends


@dataclass(frozen=True)
class _Ending:
    """A rule that archiving would end."""

    rule: MatchingRule
    envelope_name: str
    # False: it has expired already, so the parent loses nothing.
    holds: bool


def _rehearse_archiving(
    envelope_ids: Callable[[WriteContext], Sequence[str]],
    archive: Callable[[BankService, frozenset[str]], None],
) -> list[_Ending]:
    """The rules without a recorded end, after checking that the archiving would be accepted."""

    def read(context: WriteContext) -> list[_Ending]:
        found = (context.bank.open_rule(each) for each in envelope_ids(context))
        endings = []
        for open_rule in found:
            if open_rule is None:
                continue
            rule = context.bank.matching_rule(open_rule.id)
            name = context.bank.envelope_settings(rule.envelope_id).name
            holds = not has_expired(rule.expires_at_utc_ms, context.now_utc_ms)
            endings.append(_Ending(rule, name, holds))
        archive(BankService(rehearsal(context)), frozenset(each.rule.id for each in endings))
        return endings

    return services.gateway.preview(read)


def _archive_review(*, facts: list[tuple[str, str]], stays: str, rules: list[_Ending]) -> Review:
    warning = gettext(
        "The parent stops adding to deposits into the envelope %(name)s (%(amount)s for every 1 "
        "Kč of the child) for good. Restoring does not bring this back."
    )
    return Review(
        facts=facts,
        notes=[
            stays,
            gettext("A child or an envelope cannot be deleted, only the whole bank can."),
        ],
        seen={"seen_rules": " ".join(sorted(each.rule.id for each in rules))},
        warnings=[
            warning
            % {
                "name": each.envelope_name,
                "amount": money(each.rule.terms.coefficient_hundredths),
            }
            for each in rules
            if each.holds
        ],
    )


def _confirmed(values: dict[str, str]) -> frozenset[str]:
    return frozenset(values["seen_rules"].split())


def _rules_changed(_current: frozenset[str]) -> Changed:
    return Changed(gettext("What the parent adds to deposits has changed in the meantime."))


def _emptying_links(child_id: str, error: DomainError) -> Sequence[tuple[str, str]]:
    """Where to move the money of every envelope that still has some (FR2.9)."""
    if not isinstance(error, BalanceNotZero):
        return ()
    child = services.overview.child(child_id)
    links = []
    for envelope in _with_money(child.envelopes, error.balances_halers):
        values = {"name": envelope.name, "balance": money(error.balances_halers[envelope.id])}
        links.append(
            (
                gettext("Withdraw from %(name)s (%(balance)s)") % values,
                reverse("withdrawal", args=[envelope.id]),
            )
        )
        links.append(
            (
                gettext("Transfer from %(name)s (%(balance)s)") % values,
                reverse("transfer", args=[envelope.id]),
            )
        )
    return links


def _with_money(
    envelopes: Sequence[EnvelopeRow], balances: dict[str, int]
) -> Sequence[EnvelopeRow]:
    """In the order of the child's page."""
    return [envelope for envelope in envelopes if envelope.id in balances]
