"""The pages on which a parent sets what they add to deposits (issue #160)."""

from datetime import date
from typing import Any

import pytest
from django.test import Client

from domain.matching import MatchingTerms, TerminationReason
from domain.matching_rules import MatchingService
from domain.requests import FormKind
from domain.schedule import end_of_day
from mfb import services
from persistence.bank import BankStore
from persistence.models import BankConfiguration, MatchingRule, Profile
from tests.e2e.conftest import PASSWORD
from tests.e2e.test_bank_pages import envelope_url, main, words
from tests.e2e.test_changes import ENTRIES_KEPT, inputs
from tests.e2e.test_deposit import TODAY, Anna
from tests.integration.test_settlement import MINUTE, Bank, balance

pytestmark = pytest.mark.django_db

PRAGUE = "Europe/Prague"
ONLY_DEPOSITS = "the parent adds nothing to a bonus, a transfer or a correction."


class Lego:
    """The pages of one envelope of Anna, and the browser of the parent."""

    def __init__(self, anna: Anna) -> None:
        self.anna = anna
        self.browser = anna.browser
        self.id = anna.lego
        self.page = f"/envelopes/{self.id}"
        self.url = f"{self.page}/matching"
        self.edit_url = f"{self.url}/edit"
        self.end_url = f"{self.url}/end"

    def add_rule(self, coefficient: int = 100, **terms: Any) -> str:
        return self.anna.add_rule(self.id, coefficient, **terms)

    def end_rule(self, rule: str) -> None:
        """What the other parent does meanwhile."""
        MatchingService(services.gateway).end(self.anna.bank.token(FormKind.END_MATCHING), rule)

    def answer(self, url: str, fields: dict[str, str], action: str = "confirm") -> Any:
        return self.browser.post(url, {**fields, "action": action})

    def review(
        self, coefficient: str, *, minimum: str = "", budget: str = "", last_day: str = ""
    ) -> str:
        """The summary of a new rule."""
        fields = typed(coefficient, minimum=minimum, budget=budget, last_day=last_day)
        return main(self.answer(self.url, fields, "review"))

    def review_edit(self, **changes: str) -> str:
        fields = inputs(main(self.browser.get(self.edit_url)))
        return main(self.answer(self.edit_url, {**fields, **changes}, "review"))

    def saved(self, url: str, fields: dict[str, str]) -> str:
        """Confirm, and return the text of the page that opens."""
        response = self.answer(url, fields)
        assert (response.status_code, response["Location"]) == (302, self.page)
        return words(main(self.browser.get(self.page)))


def typed(
    coefficient: str, *, minimum: str = "", budget: str = "", last_day: str = ""
) -> dict[str, str]:
    return {
        "coefficient": coefficient,
        "minimum": minimum,
        "budget": budget,
        "last_day": last_day,
    }


def rules(envelope_id: str) -> list[Any]:
    """The rules of the envelope, oldest first."""
    found = MatchingRule.objects.filter(envelope_id=envelope_id).order_by("created_at_utc_ms")
    return [BankStore().matching_rule(row.matching_id) for row in found]


def facts(page: str) -> str:
    return words(page.split('<dl class="review">')[1].split("</dl>")[0])


@pytest.fixture
def lego(parent: Client, bank: Bank) -> Lego:
    return Lego(Anna(parent, bank))


# A new rule


def test_us_1_7_new_rule(lego: Lego):
    assert f'href="{lego.url}"' in main(lego.browser.get(lego.page))
    page = main(lego.browser.get(lego.url))
    assert inputs(page).keys() - {"csrfmiddlewaretoken"} == typed("").keys()
    text = words(page)
    assert "What the parent adds to deposits (envelope: Lego)" in text
    assert ONLY_DEPOSITS in text

    page = lego.review("1,00", minimum="50", budget="1 000", last_day="2027-06-30")
    assert facts(page) == (
        "Envelope Lego "
        "For every 1 Kč of the child the parent adds 1 Kč "
        "Smallest deposit 50 Kč "
        "Valid until the end of 30 June 2027 "
        "Parent adds at most 1,000 Kč"
    )
    assert rules(lego.id) == []
    text = lego.saved(lego.url, inputs(page))
    assert "The rule was saved." in text
    assert "Parent adds 1 Kč for every 1 Kč of the child" in text
    [rule] = rules(lego.id)
    assert rule.terms == MatchingTerms(100, 5_000, 100_000, date(2027, 6, 30))
    assert rule.expires_at_utc_ms == end_of_day(date(2027, 6, 30), PRAGUE)


@pytest.mark.parametrize(
    ("coefficient", "shown", "added"),
    [("1", "1 Kč", "100 Kč"), ("0,5", "0.50 Kč", "50 Kč"), ("2", "2 Kč", "200 Kč")],
)
def test_opr_011_text_names_both_sides(lego: Lego, coefficient: str, shown: str, added: str):
    example = f"For a deposit of 100 Kč the parent adds {added}."
    page = main(lego.answer(lego.url, typed(coefficient), "edit"))
    assert "For every 1 Kč of the child the parent adds" in words(page)
    assert example in words(page)
    answer: Any = lego.browser.get("/matching-example", {"coefficient": coefficient})
    assert words(answer.text) == example
    page = lego.review(coefficient)
    assert f"For every 1 Kč of the child the parent adds {shown}" in words(page)
    text = lego.saved(lego.url, inputs(page))
    assert f"Parent adds {shown} for every 1 Kč of the child" in text
    for text in (page, main(lego.browser.get(lego.url)), main(lego.browser.get(lego.edit_url))):
        assert "\u00d7" not in text


def test_opr_011_example_starts_with_the_same_amount_and_follows_the_field(lego: Lego):
    page = main(lego.browser.get(lego.url))
    assert inputs(page)["coefficient"] == "1"
    assert "For a deposit of 100 Kč the parent adds 100 Kč." in words(page)
    assert 'hx-get="/matching-example"' in page
    assert 'hx-target="#id_coefficient_helptext"' in page
    assert 'id="id_coefficient_helptext"' in page
    for wrong in ("", "x", "0", "10,01"):
        answer: Any = lego.browser.get("/matching-example", {"coefficient": wrong})
        assert words(answer.text) == (
            "Enter the amount to see what the parent adds to a deposit of 100 Kč."
        )


def test_opr_012_limits(lego: Lego):
    for good in ("0,01", "10"):
        assert 'value="confirm"' in lego.review(good)
    for bad, reason in (
        ("0", "The parent can add from 0.01 Kč to 10 Kč for every 1 Kč of the child."),
        ("10,01", "The parent can add from 0.01 Kč to 10 Kč for every 1 Kč of the child."),
        ("1,234", "This is not a number with at most two decimal places."),
        ("", "This field is empty."),
    ):
        page = lego.review(bad)
        assert reason in words(page)
        assert 'id="id_coefficient_error"' in page
        assert inputs(page)["coefficient"] == bad


def test_opr_014_no_budget_is_not_zero(lego: Lego):
    page = lego.review("1", budget="0")
    assert "Leave the field empty for no limit." in words(page)
    assert 'id="id_budget_error"' in page
    page = lego.review("1")
    assert "Smallest deposit any Valid no end Parent adds at most no limit" in facts(page)
    lego.saved(lego.url, inputs(page))
    [rule] = rules(lego.id)
    assert rule.terms == MatchingTerms(100)
    text = words(main(lego.browser.get(lego.url)))
    assert "Parent adds at most no limit" in text
    assert "Parent can still add no limit" in text
    fields = inputs(main(lego.browser.get(lego.edit_url)))
    assert (fields["minimum"], fields["budget"], fields["last_day"]) == ("", "", "")


def test_opr_014_wrong_values_name_their_fields(lego: Lego):
    page = lego.review("1", minimum="-1", budget="-1", last_day="2027-02-29")
    for name in ("minimum", "budget", "last_day"):
        assert f'id="id_{name}_error"' in page
    assert "This is not a date from the year 2000 to 2100." in page
    # An explicit zero is the same as no smallest deposit.
    assert "Smallest deposit any" in facts(lego.review("1", minimum="0"))


def test_opr_020_today_is_allowed_and_yesterday_is_not(lego: Lego):
    # Half past midnight in Prague, so still 20 July in UTC.
    lego.anna.later(end_of_day(date(2026, 7, 20), PRAGUE) + 30 * MINUTE)
    page = lego.review("1", last_day="2026-07-20")
    assert "The end must be in the future. Nothing was saved. Choose a later day." in page
    assert 'id="id_last_day_error"' in page
    page = lego.review("1", last_day="2026-07-21")
    assert "Valid until the end of 21 July 2026" in facts(page)
    lego.saved(lego.url, inputs(page))


def test_opr_020_day_that_ends_during_the_confirmation(lego: Lego):
    fields = inputs(lego.review("1", last_day=str(TODAY)))
    lego.anna.later(end_of_day(TODAY, PRAGUE))
    page = main(lego.answer(lego.url, fields))
    assert "The end must be in the future." in page
    assert rules(lego.id) == []


def test_opr_021_second_rule_is_refused(lego: Lego):
    fields = inputs(lego.review("2"))
    lego.add_rule()
    for action in ("review", "confirm"):
        page = main(lego.answer(lego.url, fields, action))
        assert "The parent already adds to deposits into this envelope." in page
    assert [rule.terms.coefficient_hundredths for rule in rules(lego.id)] == [100]


def test_opr_021_after_an_expired_rule(lego: Lego):
    lego.add_rule(expires_date=TODAY)
    lego.anna.later(end_of_day(TODAY, PRAGUE))
    page = lego.review("2")
    # The summary itself records nothing.
    assert [rule.termination_reason for rule in rules(lego.id)] == [None]
    text = lego.saved(lego.url, inputs(page))
    assert "Parent adds 2 Kč for every 1 Kč of the child" in text
    reasons = [rule.termination_reason for rule in rules(lego.id)]
    assert reasons == [TerminationReason.EXPIRED, None]


# The current rule


def test_us_1_7_current_rule(lego: Lego):
    lego.add_rule(50, min_deposit_halers=2_000, budget_halers=10_000, expires_date=TODAY)
    lego.anna.deposit(lego.id, 6_000)
    page = main(lego.browser.get(lego.url))
    assert "coefficient" not in inputs(page)
    assert f'href="{lego.edit_url}"' in page
    assert f'href="{lego.end_url}"' in page
    text = words(page)
    for value in (
        "Parent adds 0.50 Kč for every 1 Kč of the child",
        "Smallest deposit 20 Kč",
        "Last day 19 July 2026",
        "Parent adds at most 100 Kč",
        "Added so far 30 Kč",
        "Parent can still add 70 Kč",
        ONLY_DEPOSITS,
    ):
        assert value in text


def test_opr_018_edit_keeps_what_was_paid(lego: Lego):
    rule_id = lego.add_rule(min_deposit_halers=1_000, budget_halers=50_000)
    lego.anna.deposit(lego.id, 12_000)
    page = lego.review_edit(coefficient="2", budget="400", last_day="2026-10-31")
    assert facts(page) == (
        "Envelope Lego "
        "For every 1 Kč of the child the parent adds 1 Kč → 2 Kč "
        "Smallest deposit 10 Kč (no change) "
        "Valid no end → until the end of 31 October 2026 "
        "Parent adds at most 500 Kč → 400 Kč "
        "Added so far 120 Kč "
        "Parent can still add 280 Kč"
    )
    assert "Earlier deposits do not change." in words(page)
    assert 'role="alert"' not in page
    text = lego.saved(lego.edit_url, inputs(page))
    assert "The rule was saved." in text
    assert "Parent can still add 280 Kč" in text
    [rule] = rules(lego.id)
    assert (rule.id, rule.drawn_halers) == (rule_id, 12_000)
    assert rule.terms == MatchingTerms(200, 1_000, 40_000, date(2026, 10, 31))
    assert balance(lego.id) == 24_000


def test_opr_018_budget_removed(lego: Lego):
    lego.add_rule(budget_halers=50_000)
    lego.anna.deposit(lego.id, 12_000)
    page = lego.review_edit(budget="")
    assert 'role="alert"' not in page
    text = facts(page)
    assert "Parent adds at most 500 Kč → no limit" in text
    assert "Parent can still add no limit" in text


def test_opr_018_budget_equal_to_the_paid_amount(lego: Lego):
    lego.add_rule()
    lego.anna.deposit(lego.id, 12_000)
    page = lego.review_edit(budget="120")
    warning = "The parent has already added the whole new limit, so the rule ends at once."
    assert warning in words(page)
    assert "Parent can still add 0 Kč" in facts(page)
    text = lego.saved(lego.edit_url, inputs(page))
    assert "The parent adds nothing to deposits now." in text
    [rule] = rules(lego.id)
    assert rule.termination_reason is TerminationReason.EXHAUSTED


def test_opr_018_budget_below_it(lego: Lego):
    lego.add_rule()
    lego.anna.deposit(lego.id, 12_000)
    page = lego.review_edit(budget="119,99")
    assert "The parent has already added 120 Kč, so the limit cannot be lower." in words(page)
    assert 'id="id_budget_error"' in page
    [rule] = rules(lego.id)
    assert rule.terms.budget_halers is None


def test_opr_018_deposit_during_the_edit(lego: Lego):
    lego.add_rule(budget_halers=50_000)
    first = inputs(lego.review_edit(coefficient="2"))
    lego.anna.deposit(lego.id, 12_000)
    page = main(lego.answer(lego.edit_url, first))
    assert (
        "The rule was changed or used in the meantime. Added so far: 120 Kč. "
        "Nothing was saved. Check the summary and confirm it again." in words(page)
    )
    assert "Parent can still add 380 Kč" in facts(page)
    assert rules(lego.id)[0].terms.coefficient_hundredths == 100
    lego.saved(lego.edit_url, inputs(page))
    assert rules(lego.id)[0].terms.coefficient_hundredths == 200


def test_opr_029_another_edit_during_the_edit(lego: Lego):
    lego.add_rule()
    first = inputs(lego.review_edit(coefficient="2"))
    lego.saved(lego.edit_url, inputs(lego.review_edit(coefficient="3", minimum="5")))
    page = main(lego.answer(lego.edit_url, first))
    assert "The rule was changed or used in the meantime." in words(page)
    assert "the parent adds 3 Kč → 2 Kč Smallest deposit 5 Kč → any" in facts(page)


def test_opr_018_date_kept_after_a_change_of_zone(lego: Lego):
    lego.add_rule(expires_date=date(2027, 6, 30))
    end = end_of_day(date(2027, 6, 30), PRAGUE)
    BankConfiguration.objects.update(bank_zone_id="America/New_York")
    page = lego.review_edit(coefficient="2")
    assert "Valid until the end of 30 June 2027 (no change)" in facts(page)
    otherwise = (
        "The time zone of the bank has changed since the last day was chosen, "
        "so the rule ends on 30 June 2027, 18:00"
    )
    assert otherwise in words(page)
    assert otherwise in words(main(lego.browser.get(lego.url)))
    lego.saved(lego.edit_url, inputs(page))
    assert rules(lego.id)[0].expires_at_utc_ms == end

    page = lego.review_edit(last_day="2027-07-01")
    assert "The time zone of the bank has changed" not in page
    lego.saved(lego.edit_url, inputs(page))
    assert rules(lego.id)[0].expires_at_utc_ms == end_of_day(date(2027, 7, 1), "America/New_York")


# The end


def test_opr_019_end_is_final(lego: Lego):
    rule_id = lego.add_rule(budget_halers=50_000)
    lego.anna.deposit(lego.id, 12_000)
    # There is nothing to fill in, so the page is already the summary.
    page = main(lego.browser.get(lego.end_url))
    text = words(page)
    assert "This is final: the rule cannot be started again." in text
    assert "You can only create a new one" in text
    assert "the parent adds 1 Kč" in facts(page)
    assert "Added so far 120 Kč" in facts(page)
    assert 'value="edit"' not in page
    assert rules(lego.id)[0].termination_reason is None

    fields = inputs(page)
    assert fields["rule"] == rule_id
    for _ in range(2):
        assert "The rule was ended." in lego.saved(lego.end_url, fields)
    [rule] = rules(lego.id)
    assert rule.termination_reason is TerminationReason.DISABLED_BY_PARENT
    page = main(lego.answer(lego.end_url, {**fields, "token": ""}))
    assert "This rule for adding to deposits has already ended." in page
    assert "<button" not in page


def test_opr_019_old_page_does_not_touch_a_new_rule(lego: Lego):
    old = lego.add_rule()
    edit, end = (
        inputs(lego.review_edit(coefficient="3")),
        inputs(main(lego.browser.get(lego.end_url))),
    )
    lego.end_rule(old)
    new = lego.add_rule(200)
    for url, fields in ((lego.edit_url, edit), (lego.end_url, end)):
        for action in ("review", "confirm"):
            page = main(lego.answer(url, fields, action))
            assert "This rule for adding to deposits has already ended." in page
    current = BankStore().matching_rule(new)
    assert (current.termination_reason, current.terms) == (None, MatchingTerms(200))


def test_opr_019_every_reason_has_a_text(lego: Lego):
    lego.add_rule(50, min_deposit_halers=300, budget_halers=900, expires_date=TODAY)
    lego.anna.deposit(lego.id, 1_000)
    texts = {
        TerminationReason.DISABLED_BY_PARENT: "The parent ended the rule.",
        TerminationReason.ARCHIVED_ENVELOPE: "The rule ended when the envelope was archived.",
        TerminationReason.ARCHIVED_PROFILE: "The rule ended when the child was archived.",
        TerminationReason.EXPIRED: "The last day of the rule has passed.",
        TerminationReason.EXHAUSTED: "The parent has added everything up to the limit.",
    }
    assert texts.keys() == set(TerminationReason)
    for reason, text in texts.items():
        MatchingRule.objects.filter(envelope_id=lego.id).update(
            termination_reason=reason.value, recognized_at_utc_ms=lego.anna.bank.clock.now_utc_ms()
        )
        page = main(lego.browser.get(lego.page))
        assert reason.value not in page
        earlier = words(page).split("Ended rules")[1]
        for value in (
            text,
            "Parent added 0.50 Kč for every 1 Kč of the child",
            "Smallest deposit 3 Kč",
            "Last day 19 July 2026",
            "Parent adds at most 9 Kč",
            "Added in total 5 Kč",
        ):
            assert value in earlier


def test_opr_019_expired_rule_is_listed_before_it_is_recorded(lego: Lego):
    lego.add_rule(expires_date=TODAY)
    assert "Ended rules" not in main(lego.browser.get(lego.page))
    lego.anna.later(end_of_day(TODAY, PRAGUE))
    assert "The last day of the rule has passed." in main(lego.browser.get(lego.page))
    assert "coefficient" in inputs(main(lego.browser.get(lego.url)))


# Access and typed values


def test_section_6_4_no_link_in_child_view_or_the_archive(lego: Lego):
    lego.browser.post("/lock")
    assert "/matching" not in main(lego.browser.get(lego.page))
    lego.browser.post("/unlock", {"password": PASSWORD})
    # Without a rule there is nothing to change or end.
    for url in (lego.edit_url, lego.end_url):
        response: Any = lego.browser.get(url)
        assert (response.status_code, response["Location"]) == (302, lego.url)
    Profile.objects.filter(id=lego.anna.id).update(archived=True)
    assert "/matching" not in main(lego.browser.get(lego.page))
    for url in (lego.url, lego.edit_url, lego.end_url):
        response = lego.browser.get(url, follow=True)
        assert response.redirect_chain[-1] == (lego.page, 302)
    assert "This child is archived" in lego.review("1")


def test_opr_029_rule_of_another_envelope_is_unknown(lego: Lego):
    lego.add_rule()
    other = lego.anna.add_rule(lego.anna.bike)
    edit = inputs(lego.review_edit(coefficient="2"))
    end = inputs(main(lego.browser.get(lego.end_url)))
    for url, fields in ((lego.edit_url, edit), (lego.end_url, end)):
        for action in ("review", "confirm"):
            assert lego.answer(url, {**fields, "rule": other}, action).status_code == 404
        assert lego.answer(url, {**fields, "rule": "x"}).status_code == 400
        assert lego.answer(url, {**fields, "rule": ""}).status_code == 400
    assert BankStore().matching_rule(other).termination_reason is None


def test_section_6_4_typed_values_survive_unlocking(lego: Lego):
    lego.add_rule()
    fields = inputs(lego.review_edit(coefficient="2", budget="70", last_day="2027-06-30"))
    lego.browser.post("/lock")
    refused: Any = lego.answer(lego.edit_url, fields)
    lego.browser.post(refused["Location"], {"password": PASSWORD})
    page = main(lego.browser.get(lego.edit_url))
    assert ENTRIES_KEPT in page
    kept = inputs(page)
    assert {name: kept[name] for name in typed("")} == typed(
        "2", budget="70", last_day="2027-06-30"
    )
    assert "For a deposit of 100 Kč the parent adds 200 Kč." in words(page)


def test_section_6_4_end_without_the_password_is_to_be_repeated(lego: Lego):
    """Nothing was typed, so nothing is said to be kept."""
    lego.add_rule()
    fields = inputs(main(lego.browser.get(lego.end_url)))
    lego.browser.post("/lock")
    refused: Any = lego.answer(lego.end_url, fields)
    page = main(lego.browser.get(refused["Location"]))
    assert ENTRIES_KEPT not in page
    assert "Nothing was saved. Unlock, then repeat the step." in page
    lego.browser.post(refused["Location"], {"password": PASSWORD})
    assert "This is final" in main(lego.browser.get(lego.end_url))


def test_section_5_5_czech(lego: Lego, czech: None):
    page = main(lego.browser.get(lego.url))
    assert "Za každou 1 Kč dítěte rodič přidá" in words(page)
    assert "K vkladu 100 Kč rodič přidá 100 Kč." in words(page)
    page = lego.review("1,00", budget="1 000", last_day="2026-10-31")
    assert "do 31. října 2026 včetně" in facts(page)
    text = lego.saved(lego.url, inputs(page))
    assert "Rodič přidá 1 Kč za každou 1 Kč dítěte" in text


def test_us_1_7_rules_of_a_filled_bank(parent: Client):
    """One used up, one ended by the parent, and one that still holds."""
    text = words(main(parent.get(envelope_url("Hrad"))))
    parent.post("/lock")
    assert "Ended rules" in main(parent.get(envelope_url("Hrad"))), "also in child view"
    assert text.count("Added in total") == 2
    assert "Added in total 5 Kč" in text
    assert "The parent has added everything up to the limit." in text
    assert "The parent ended the rule." in text
