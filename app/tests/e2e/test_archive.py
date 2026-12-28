"""The pages that archive and restore envelopes and children (issue #161)."""

from typing import Any

import pytest
from django.test import Client

from domain.matching import TerminationReason
from domain.requests import FormKind
from domain.schedule import end_of_day
from persistence.models import Envelope, Item, Operation, Profile
from persistence.request_tokens import issue_token
from tests.e2e.test_bank_pages import main, words
from tests.e2e.test_changes import inputs
from tests.e2e.test_deposit import NEXT_CYCLE, TODAY, Anna
from tests.e2e.test_matching import rules
from tests.integration.test_settlement import MINUTE, Bank, balance

pytestmark = pytest.mark.django_db

ONLY_THE_BANK = "A child or an envelope cannot be deleted, only the whole bank can."


@pytest.fixture
def anna(parent: Client, bank: Bank) -> Anna:
    return Anna(parent, bank)


def archived(envelope_id: str) -> bool:
    return Envelope.objects.get(id=envelope_id).archived


def child_archived(anna: Anna) -> bool:
    return Profile.objects.get(id=anna.id).archived


def page(anna: Anna, url: str) -> str:
    return main(anna.browser.get(url))


def confirm(anna: Anna, url: str, summary: str) -> Any:
    return anna.browser.post(url, {**inputs(summary), "action": "confirm"})


def saved(anna: Anna, url: str, to: str, summary: str | None = None) -> str:
    """Confirm the summary of `url`, and return the text of the page that opens."""
    response = confirm(anna, url, summary or page(anna, url))
    assert (response.status_code, response["Location"]) == (302, to)
    return words(main(anna.browser.get(to)))


def forged(anna: Anna, url: str, kind: FormKind, **fields: str) -> str:
    token = issue_token(kind, anna.bank.clock)
    return main(anna.browser.post(url, {"token": token, "action": "confirm", **fields}))


def test_opr_024_archive_and_restore(anna: Anna):
    anna.bank.bonus(anna.lego, 500)
    anna.bank.withdraw(anna.lego, 500)
    items = Item.objects.filter(envelope_id=anna.lego).count()
    envelope = f"/envelopes/{anna.lego}"
    url, restore = f"{envelope}/archive", f"{envelope}/restore"
    assert f'href="{url}"' in page(anna, envelope)

    summary = page(anna, url)
    text = words(summary)
    assert "Archive the envelope Lego" in text
    assert "Child Anna Envelope Lego" in text
    assert "history, numbers, name, goal and interest stay" in text
    assert ONLY_THE_BANK in text
    assert "delete" not in summary.lower().replace("cannot be deleted", "")
    assert not archived(anna.lego)

    text = saved(anna, url, envelope, summary)
    assert "The envelope was archived." in text
    assert "This envelope is archived." in text
    assert "Where the money came from" in text
    assert Item.objects.filter(envelope_id=anna.lego).count() == items
    assert f'href="{restore}"' in page(anna, envelope)
    assert f'href="{url}"' not in page(anna, envelope)
    response = anna.browser.get(url)
    assert (response.status_code, response["Location"]) == (302, envelope)

    text = saved(anna, restore, envelope)
    assert "The envelope was restored." in text
    assert "A rule that ended when it was archived stays ended." in text
    assert not archived(anna.lego)
    assert Item.objects.filter(envelope_id=anna.lego).count() == items
    response = anna.browser.get(restore)
    assert (response.status_code, response["Location"]) == (302, envelope)


def test_opr_024_money_left(anna: Anna):
    anna.bank.bonus(anna.lego, 1_250)
    operations = Operation.objects.count()
    url = f"/envelopes/{anna.lego}/archive"
    shown = page(anna, url)
    text = words(shown)
    assert "Transfer or withdraw the money first." in text
    assert "Withdraw from Lego (12.50 Kč)" in text
    assert "Transfer from Lego (12.50 Kč)" in text
    assert f'href="/envelopes/{anna.lego}/withdrawal"' in shown
    assert f'href="/envelopes/{anna.lego}/transfer"' in shown
    assert 'value="confirm"' not in shown

    text = words(forged(anna, url, FormKind.ARCHIVE_ENVELOPE, seen_rules=""))
    assert "Nothing was saved." in text
    assert not archived(anna.lego)
    assert Operation.objects.count() == operations


def test_opr_026_money_left_in_two_envelopes(anna: Anna):
    anna.bank.bonus(anna.savings, 300)
    anna.bank.bonus(anna.lego, 1_250)
    url = f"{anna.page}/archive"
    assert f'href="{url}"' in page(anna, anna.page)
    shown = page(anna, url)
    text = words(shown)
    assert "Withdraw from Savings (3 Kč)" in text
    assert "Withdraw from Lego (12.50 Kč)" in text
    assert "Transfer from Savings (3 Kč)" in text
    assert f'href="/envelopes/{anna.lego}/transfer"' in shown
    assert "Bike (" not in text
    assert 'value="confirm"' not in shown
    forged(anna, url, FormKind.ARCHIVE_PROFILE, seen_rules="")
    assert not child_archived(anna)


def test_opr_025_matching_ends_with_a_warning(anna: Anna):
    anna.add_rule(anna.lego, 50)
    envelope = f"/envelopes/{anna.lego}"
    url = f"{envelope}/archive"
    summary = page(anna, url)
    warning = (
        "The parent stops adding to deposits into the envelope Lego (0.50 Kč for every 1 Kč of "
        "the child) for good. Restoring does not bring this back."
    )
    assert warning in words(summary)

    saved(anna, url, envelope, summary)
    [rule] = rules(anna.lego)
    assert rule.termination_reason == TerminationReason.ARCHIVED_ENVELOPE
    saved(anna, f"{envelope}/restore", envelope)
    assert rules(anna.lego) == [rule]


def test_opr_025_every_rule_of_the_child_is_listed(anna: Anna):
    anna.add_rule(anna.lego, 50)
    anna.add_rule(anna.bike, 200)
    url = f"{anna.page}/archive"
    summary = page(anna, url)
    text = words(summary)
    assert "envelope Lego (0.50 Kč for every" in text
    assert "envelope Bike (2 Kč for every" in text
    saved(anna, url, anna.page, summary)
    ended = [rule.termination_reason for rule in [*rules(anna.lego), *rules(anna.bike)]]
    assert ended == [TerminationReason.ARCHIVED_PROFILE] * 2


@pytest.mark.parametrize("of_child", [False, True])
def test_opr_025_expired_rule_without_a_recorded_end(anna: Anna, of_child: bool):
    anna.add_rule(anna.lego, 50, expires_date=TODAY)
    anna.later(end_of_day(TODAY, "Europe/Prague") + MINUTE)
    assert rules(anna.lego)[0].termination_reason is None
    url = f"{anna.page}/archive" if of_child else f"/envelopes/{anna.lego}/archive"
    summary = page(anna, url)
    assert "for good" not in words(summary)
    assert confirm(anna, url, summary).status_code == 302
    assert rules(anna.lego)[0].termination_reason == TerminationReason.EXPIRED
    assert child_archived(anna) if of_child else archived(anna.lego)


@pytest.mark.parametrize("of_child", [False, True])
def test_tim_018_the_same_summary_confirmed_twice(anna: Anna, of_child: bool):
    anna.add_rule(anna.lego, 50)
    of_what = anna.page if of_child else f"/envelopes/{anna.lego}"
    for url in (f"{of_what}/archive", f"{of_what}/restore"):
        summary = page(anna, url)
        for _ in range(2):
            response = confirm(anna, url, summary)
            assert (response.status_code, response["Location"]) == (302, of_what)
    assert not child_archived(anna)
    assert not archived(anna.lego)
    assert rules(anna.lego)[0].termination_reason is not None


@pytest.mark.parametrize("of_child", [False, True])
def test_opr_029_new_matching_before_the_confirmation(anna: Anna, of_child: bool):
    url = f"{anna.page}/archive" if of_child else f"/envelopes/{anna.lego}/archive"
    summary = page(anna, url)
    assert "for good" not in words(summary)
    anna.add_rule(anna.lego, 50)  # by the other parent

    again = main(confirm(anna, url, summary))
    text = words(again)
    assert "What the parent adds to deposits has changed in the meantime." in text
    assert "Nothing was saved. Check the summary and confirm it again." in text
    assert "for good" in text
    assert not child_archived(anna)
    assert not archived(anna.lego)
    assert rules(anna.lego)[0].termination_reason is None

    assert confirm(anna, url, again).status_code == 302
    assert rules(anna.lego)[0].termination_reason is not None


def test_opr_022_default_envelope(anna: Anna):
    envelope = f"/envelopes/{anna.savings}"
    url = f"{envelope}/archive"
    assert f'href="{url}"' not in page(anna, envelope)
    shown = page(anna, url)
    assert "The default envelope of a child cannot be archived." in words(shown)
    assert f'href="{anna.page}/archive"' in shown
    assert 'value="confirm"' not in shown

    text = words(forged(anna, url, FormKind.ARCHIVE_ENVELOPE, seen_rules=""))
    assert "The default envelope of a child cannot be archived." in text
    assert not archived(anna.savings)


def test_opr_027_child_first(anna: Anna):
    anna.archive(anna.lego)
    saved(anna, f"{anna.page}/archive", anna.page)
    envelope = f"/envelopes/{anna.lego}"
    assert f'href="{envelope}/restore"' in page(anna, envelope)

    shown = page(anna, f"{envelope}/restore")
    assert "Restore the child first." in words(shown)
    assert f'<a href="{anna.page}/restore">Restore the child Anna</a>' in shown
    assert 'value="confirm"' not in shown
    forged(anna, f"{envelope}/restore", FormKind.RESTORE_ENVELOPE)
    assert archived(anna.lego)

    # An envelope that was not archived on its own offers nothing to restore.
    other = page(anna, f"/envelopes/{anna.bike}")
    assert "/restore" not in other
    assert "/archive" not in other


def test_opr_027_envelopes_keep_their_own_state(anna: Anna):
    anna.archive(anna.lego)
    saved(anna, f"{anna.page}/archive", anna.page)
    assert f'href="{anna.page}/restore"' in page(anna, anna.page)
    response = anna.browser.get(f"{anna.page}/archive")
    assert (response.status_code, response["Location"]) == (302, anna.page)

    text = saved(anna, f"{anna.page}/restore", anna.page)
    assert "The child was restored." in text
    assert "Envelopes that were archived separately stay archived." in text
    assert "A rule that ended when the child was archived stays ended." in text
    assert not child_archived(anna)
    assert (archived(anna.lego), archived(anna.bike)) == (True, False)
    response = anna.browser.get(f"{anna.page}/restore")
    assert (response.status_code, response["Location"]) == (302, anna.page)


def test_opr_026_restored_child_gets_no_new_envelope(anna: Anna):
    ids = set(Envelope.objects.values_list("id", flat=True))
    operations = Operation.objects.count()
    saved(anna, f"{anna.page}/archive", anna.page)
    assert "Anna" in words(page(anna, "/")).split("Archive")[1]
    saved(anna, f"{anna.page}/restore", anna.page)
    assert set(Envelope.objects.values_list("id", flat=True)) == ids
    assert Operation.objects.count() == operations


def test_tim_002_due_interest_makes_the_envelope_not_empty(anna: Anna):
    anna.bank.bonus(anna.lego, 100)
    anna.later(NEXT_CYCLE + MINUTE)
    url = f"/envelopes/{anna.lego}/archive"
    assert "Withdraw from Lego (1.01 Kč)" in words(page(anna, url))
    assert balance(anna.lego) == 101
    anna.bank.withdraw(anna.lego, 100)
    assert "Withdraw from Lego (0.01 Kč)" in words(page(anna, url))
    assert not archived(anna.lego)


def test_section_6_4_no_button_in_child_view(anna: Anna):
    anna.archive(anna.lego)
    anna.browser.post("/lock")
    for url in (anna.page, f"/envelopes/{anna.lego}", f"/envelopes/{anna.bike}"):
        shown = page(anna, url)
        assert "/archive" not in shown
        assert "/restore" not in shown
