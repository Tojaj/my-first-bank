"""The pages on which a parent changes the interest rates (issue #158)."""

import re
from typing import Any

import pytest
from django.test import Client

from domain.clock import FakeClock
from mfb import services
from persistence.models import BankConfiguration, Envelope, Operation
from tests.e2e.conftest import SignIn
from tests.e2e.test_bank_pages import UNKNOWN_ID, child_url, envelope_url, main, words
from tests.e2e.test_changes import ENTRIES_KEPT, inputs, post, unlock
from tests.integration.test_settlement import SUNDAY, WEEK, Bank, balance

pytestmark = pytest.mark.django_db

SHARED = "/settings/rate"
# The tests begin five milliseconds after an interest cycle.
NEXT_CYCLE = SUNDAY + 2 * WEEK
LATE = (
    "The increase will, after subsequent settlement, be applied in full even to a shorter period."
)


def own_url(name: str = "Hrad") -> str:
    return f"{envelope_url(name)}/rate"


def shared_rate() -> int:
    return BankConfiguration.objects.get().global_rate_units


def own_rate(name: str = "Hrad") -> int | None:
    return Envelope.objects.get(name=name).custom_rate_units


def set_own_rate(name: str, units: int | None) -> None:
    Envelope.objects.filter(name=name).update(custom_rate_units=units)


def own(rate: str) -> dict[str, str]:
    return {"source": "own", "rate": rate}


SAME = {"source": "shared", "rate": ""}


def review(browser: Client, url: str, typed: dict[str, str]) -> str:
    page = main(post(browser, url, typed, "review"))
    assert is_summary(page), words(page)
    return page


def is_summary(page: str) -> bool:
    # In every language.
    return 'name="action" value="confirm"' in page


def selected(page: str) -> str:
    """Whose rate is selected on the page of an envelope."""
    [source] = re.findall(r'name="source" value="(\w+)"[^>]* checked', page)
    return source


def confirm(browser: Client, url: str, summary: str) -> Any:
    return post(browser, url, inputs(summary), "confirm")


def change(browser: Client, url: str, typed: dict[str, str]) -> str:
    """Change a rate and return the page that opens afterwards."""
    response = confirm(browser, url, review(browser, url, typed))
    assert response.status_code == 302, words(response.text)
    return words(main(browser.get(response["Location"])))


# The rate of the whole bank


def test_fr_4_5_shared_rate_reaches_only_envelopes_without_their_own(parent: Client, bank: Bank):
    assert f'href="{SHARED}"' in main(parent.get("/settings"))
    page = main(parent.get(SHARED))
    assert "Interest in % per week" in page
    assert inputs(page)["rate"] == "1"
    assert (
        "These envelopes have a rate of their own, which stays as it is: Eva: Kolo (0% per week)."
        in words(page)
    )

    summary = review(parent, SHARED, {"rate": " 2,00 "})
    text = words(summary)
    assert "Interest for the whole bank 1% per week → 2% per week" in text
    assert "First interest with the new rate 26 July 2026, 18:00" in text
    assert "will be at the full weekly amount even for a shorter period." in text
    assert (
        "With the current rate 1,000 Kč becomes 1,677.68 Kč in one year. You add 677.68 Kč. "
        "With this rate 1,000 Kč becomes 2,800.32 Kč in one year. You add 1,800.32 Kč."
    ) in text
    assert shared_rate() == 100

    response = confirm(parent, SHARED, summary)
    assert response["Location"] == "/settings"
    text = words(main(parent.get("/settings")))
    assert "The rate was saved. It is the same as before" not in text
    assert "The rate was saved." in text
    assert shared_rate() == 200
    child = words(main(parent.get(child_url("Eva"))))
    assert "Interest: 2% per week (same as the whole bank)" in child
    assert "Interest: 0% per week (only this envelope)" in child

    savings = balance(bank.savings)
    bike = Envelope.objects.get(name="Kolo").id
    bank.settle(NEXT_CYCLE)
    # 2 % of 910.94 Kč, with what the last interest left below 1 haléř.
    assert (savings, balance(bank.savings)) == (91_094, 91_094 + 1_822)
    assert balance(bike) == 1_000


def test_fr_4_5_no_envelope_with_its_own_rate(parent: Client):
    # An archived envelope gets no interest.
    set_own_rate("Kolo", None)
    set_own_rate("Staré", 300)
    assert "a rate of their own, which stays" not in words(main(parent.get(SHARED)))


def test_spr_029_no_rate_before_activation(server: None, client: Client, sign_in: SignIn):
    sign_in()
    assert SHARED not in main(client.get("/settings"))
    assert client.get(SHARED)["Location"] == "/"
    assert post(client, SHARED, {"rate": "1"}, "review")["Location"] == "/"


# The rate of one envelope


def test_fr_4_3_envelope_gets_its_own_rate_and_loses_it(parent: Client):
    url = own_url()
    page = main(parent.get(envelope_url("Hrad")))
    assert f'href="{url}"' in page
    page = main(parent.get(url))
    assert "Same as the whole bank (1% per week)" in words(page)
    assert "Only this envelope" in page
    # Whoever types a rate means it for this envelope (issue #254).
    assert selected(page) == "own"
    assert 'name="rate" value' not in page
    # The browser must accept an empty rate beside the first choice.
    assert " required" not in page

    summary = review(parent, url, own("2"))
    text = words(summary)
    assert "Envelope Hrad" in text
    assert (
        "Interest 1% per week (same as the whole bank) → 2% per week (only this envelope)" in text
    )
    assert "First interest with the new rate 26 July 2026, 18:00" in text
    assert "will be at the full weekly amount even for a shorter period." in text
    assert confirm(parent, url, summary)["Location"] == envelope_url("Hrad")
    text = words(main(parent.get(envelope_url("Hrad"))))
    assert "The rate was saved." in text
    assert "Interest: 2% per week Only this envelope" in text
    assert own_rate() == 200

    page = main(parent.get(url))
    assert selected(page) == "own"
    assert 'name="rate" value="2"' in page
    # What is left in the field has no meaning beside the first choice.
    summary = review(parent, url, SAME | {"rate": "abc"})
    assert (
        "Interest 2% per week (only this envelope) → 1% per week (same as the whole bank)"
        in words(summary)
    )
    confirm(parent, url, summary)
    assert own_rate() is None


def test_tim_022_own_zero_is_not_inherited(parent: Client):
    url = own_url()
    text = words(main(parent.get(url)))
    assert "A rate of 0% per week only for this envelope means no interest" in text
    summary = review(parent, url, own("0"))
    text = words(summary)
    assert "→ 0% per week (only this envelope)" in text
    assert "With this rate 1,000 Kč becomes 1,000 Kč in one year. You add 0 Kč." in text
    assert confirm(parent, url, summary).status_code == 302
    text = words(main(parent.get(envelope_url("Hrad"))))
    assert "Interest: 0% per week Only this envelope" in text
    assert own_rate() == 0
    change(parent, SHARED, {"rate": "3"})
    assert own_rate() == 0
    page = main(parent.get(url))
    assert 'name="rate" value="0"' in page
    assert "Interest: 3% per week Same as the whole bank" in change(parent, url, SAME)
    assert own_rate() is None


def test_tim_022_year_of_the_balance(parent: Client, bank: Bank):
    bank.create_envelope("Lego", 200_000)
    text = words(review(parent, own_url("Lego"), own("2")))
    assert (
        "With the current rate 1,000 Kč becomes 1,677.68 Kč in one year. You add 677.68 Kč. "
        "With this rate 1,000 Kč becomes 2,800.32 Kč in one year. You add 1,800.32 Kč. "
        "With the current rate 2,000 Kč in this envelope becomes 3,355.37 Kč in one year. "
        "You add 1,355.37 Kč. "
        "With this rate 2,000 Kč in this envelope becomes 5,600.64 Kč in one year. "
        "You add 3,600.64 Kč."
    ) in text
    bank.create_envelope("Vlak")
    assert "in this envelope becomes" not in words(review(parent, own_url("Vlak"), own("2")))


def test_tim_022_year_beyond_the_limit(parent: Client, bank: Bank):
    bank.create_envelope("Lego", 200_000, rate_units=10_000)
    text = words(review(parent, own_url("Lego"), SAME))
    assert "With the current rate 1,000 Kč becomes more than 99,999,999.99 Kč" in text
    assert "With the current rate 2,000 Kč in this envelope becomes more than" in text


# Warnings


def test_tim_022_warning_from_1_to_10_percent(parent: Client, czech: None):
    summary = review(parent, SHARED, {"rate": "10"})
    text = words(summary)
    assert "Úrok pro celou banku 1 % týdně → 10 % týdně" in text
    assert (
        "Pozor: 10 % týdně ≈ 14 000 % ročně (1 % týdně ≈ 68 % ročně; banky dávají ~2 % ročně)."
        in text
    )
    assert "Zvýšení se po doúčtování použije v plné výši i na kratší období." in text
    assert "První úrok po této změně bude v plné týdenní výši i za kratší období." in text
    assert "První úrok s novou sazbou 26. července 2026 18:00" in text
    assert confirm(parent, SHARED, summary).status_code == 302
    assert shared_rate() == 1_000

    text = words(review(parent, own_url(), own("1")))
    assert "10 % týdně (jako celá banka) → 1 % týdně (jen tato obálka)" in text
    assert "Pozor" not in text


@pytest.mark.parametrize(("before_ms", "late"), [(WEEK, True), (WEEK + 1, False)])
def test_tim_022_late_increase(parent: Client, clock: FakeClock, before_ms: int, late: bool):
    BankConfiguration.objects.update(next_cycle_scheduled_for=clock.now_utc_ms() + before_ms)
    assert (LATE in words(review(parent, SHARED, {"rate": "1.01"}))) is late
    assert LATE not in words(review(parent, SHARED, {"rate": "0.99"}))


@pytest.mark.parametrize(
    ("stored", "typed", "late"),
    [
        (None, own("2"), True),
        (None, own("1"), False),
        (None, own("0.5"), False),
        (50, SAME, True),
        (200, SAME, False),
    ],
)
def test_tim_022_increase_between_rates_that_apply(
    parent: Client, stored: int | None, typed: dict[str, str], late: bool
):
    set_own_rate("Hrad", stored)
    assert (LATE in words(review(parent, own_url(), typed))) is late


# What was typed


@pytest.mark.parametrize(
    ("period", "highest", "over", "shown"),
    [
        ("week", "100", "100,01", "100%"),
        ("month", "400", "400,01", "400%"),
        ("year", "5 200", "5200,01", "5,200%"),
    ],
)
def test_tim_022_limits_for_each_period(
    parent: Client, bank: Bank, period: str, highest: str, over: str, shown: str
):
    bank.configure(rate_period=period)
    for url, typed in ((SHARED, {}), (own_url(), {"source": "own"})):
        page = main(parent.get(url))
        assert f"Interest in % per {period}" in page
        assert f'hx-get="/rate-in-a-year?period={period}"' in page
        page = main(post(parent, url, typed | {"rate": over}, "review"))
        assert f"The rate must be from 0% to {shown}. Nothing was saved." in words(page)
        assert 'id="id_rate_error"' in page
        assert f"→ {shown} per {period}" in words(review(parent, url, typed | {"rate": highest}))


@pytest.mark.parametrize(
    ("typed", "reason"),
    [
        ("1,234", "This is not a number with at most two decimal places."),
        ("", "This field is empty."),
        ("-1", "The rate must be from 0% to 100%."),
    ],
)
def test_section_5_2_imprecise_rate_is_refused(parent: Client, typed: str, reason: str):
    for url, fields in ((SHARED, {"rate": typed}), (own_url(), own(typed))):
        page = main(post(parent, url, fields, "review"))
        assert f"{reason} Nothing was saved." in words(page)
        assert 'id="id_rate_error"' in page
        assert inputs(page)["rate"] == typed
    assert (shared_rate(), own_rate()) == (100, None)


NOTHING = "Nothing was saved, because nothing would change."


@pytest.mark.parametrize(
    ("name", "typed", "reason"),
    [
        (None, {"rate": "1,00"}, "The rate of the whole bank is already 1% per week."),
        (
            "Hrad",
            {"source": "shared", "rate": "12"},
            "This envelope already has the same rate as the whole bank: 1% per week.",
        ),
        ("Kolo", own("2.0"), "This envelope already has a rate of its own: 2% per week."),
    ],
)
def test_opr_029_no_summary_if_nothing_would_change(
    parent: Client, name: str | None, typed: dict[str, str], reason: str
):
    set_own_rate("Kolo", 200)
    url = own_url(name) if name else SHARED
    page = main(post(parent, url, typed, "review"))
    assert not is_summary(page)
    assert f"{NOTHING} {reason}" in words(page)
    # What was entered stays, also in the field that is not visible now.
    assert inputs(page)["rate"] == typed["rate"]
    if name:
        assert selected(page) == typed["source"]
    assert (shared_rate(), own_rate(), own_rate("Kolo")) == (100, None, 200)


def test_fr_4_3_own_rate_equal_to_the_shared_one_is_a_change(parent: Client):
    change(parent, own_url(), own("1"))
    assert own_rate() == 100
    # It does not follow the bank any more, and may again.
    change(parent, own_url(), SAME)
    assert own_rate() is None


@pytest.mark.parametrize("name", [None, "Hrad"])
def test_opr_028_repeated_confirmation_gives_the_same_answer(parent: Client, name: str | None):
    url = own_url(name) if name else SHARED
    summary = review(parent, url, own("2") if name else {"rate": "2"})
    for _ in range(2):
        response = confirm(parent, url, summary)
        assert response.status_code == 302
        text = words(main(parent.get(response["Location"])))
        assert "The rate was saved." in text
        assert "nothing" not in text


def test_opr_029_other_parent_made_the_same_change(parent: Client):
    url = own_url()
    summary = review(parent, url, own("5"))
    set_own_rate("Hrad", 500)
    page = main(confirm(parent, url, summary))
    assert not is_summary(page)
    assert (
        "The rate of this envelope has changed in the meantime. It is now: 5% per week. "
        f"{NOTHING} This envelope already has a rate of its own: 5% per week."
    ) in words(page)
    # The form continues from the new state.
    assert "5% per week (only this envelope) → 6% per week" in words(
        review(parent, url, inputs(page) | own("6"))
    )


@pytest.mark.parametrize("typed", ["7", "abc"])
def test_fr_4_3_rate_beside_the_shared_one_is_ignored_but_kept(parent: Client, typed: str):
    url = own_url()
    set_own_rate("Hrad", 200)
    summary = review(parent, url, {"source": "shared", "rate": typed})
    page = main(post(parent, url, inputs(summary), "edit"))
    assert selected(page) == "shared"
    assert inputs(page)["rate"] == typed
    assert "field-error" not in page
    assert confirm(parent, url, summary).status_code == 302
    assert own_rate() is None


def test_section_6_4_entries_survive_unlocking(parent: Client):
    url = own_url()
    parent.post("/lock")
    assert url not in main(parent.get(envelope_url("Hrad")))
    refused = post(parent, url, own("7"), "review")
    assert unlock(parent, refused["Location"])["Location"] == url
    page = main(parent.get(url))
    assert ENTRIES_KEPT in page
    assert 'name="rate" value="7"' in page
    assert selected(page) == "own"


# Changes made meanwhile


def test_opr_029_rate_changed_by_the_other_parent(parent: Client):
    summary = review(parent, SHARED, {"rate": "2"})
    BankConfiguration.objects.update(global_rate_units=300)
    page = main(confirm(parent, SHARED, summary))
    text = words(page)
    assert "The rate of the whole bank has changed in the meantime. It is now: 3% per week." in text
    assert "Nothing was saved. Check the summary and confirm it again." in text
    assert "Interest for the whole bank 3% per week → 2% per week" in text
    assert shared_rate() == 300
    assert confirm(parent, SHARED, page).status_code == 302
    assert shared_rate() == 200

    url = own_url()
    page = review(parent, url, own("5"))
    set_own_rate("Hrad", 400)
    page = main(confirm(parent, url, page))
    assert (
        "The rate of this envelope has changed in the meantime. It is now: 4% per week."
        in words(page)
    )
    assert "4% per week (only this envelope) → 5% per week" in words(page)
    set_own_rate("Hrad", None)
    page = main(confirm(parent, url, page))
    assert "This envelope has changed in the meantime. It now has the same rate" in page
    assert own_rate() is None
    assert confirm(parent, url, page).status_code == 302
    assert own_rate() == 500


def test_opr_029_shared_rate_changed_meanwhile(parent: Client):
    url = own_url()
    summary = review(parent, url, own("2"))
    BankConfiguration.objects.update(global_rate_units=300)
    page = main(confirm(parent, url, summary))
    assert (
        "The rate of the whole bank has changed in the meantime. It is now: 3% per week."
        in words(page)
    )
    assert "3% per week (same as the whole bank) → 2% per week" in words(page)
    assert own_rate() is None
    assert confirm(parent, url, page).status_code == 302

    # Between two own rates the shared one has no effect.
    summary = review(parent, url, own("4"))
    BankConfiguration.objects.update(global_rate_units=100)
    assert confirm(parent, url, summary).status_code == 302
    assert own_rate() == 400


def test_tim_002_due_interest_uses_the_old_rate(parent: Client, bank: Bank):
    savings = balance(bank.savings)
    summaries = {
        SHARED: review(parent, SHARED, {"rate": "2"}),
        own_url(): review(parent, own_url(), own("2")),
    }
    count = Operation.objects.count()
    bank.clock.set(NEXT_CYCLE)
    unlock(parent, "/unlock")
    for url, summary in summaries.items():
        page = main(confirm(parent, url, summary))
        text = words(page)
        assert "The next interest is now planned for 2 August 2026, 18:00" in text
        assert "First interest with the new rate 2 August 2026, 18:00" in text
        assert (shared_rate(), own_rate()) == (100, None)
        assert Operation.objects.count() == count + 1
        # 1 % of 910.94 Kč, with what the last interest left below 1 haléř.
        assert (savings, balance(bank.savings)) == (91_094, 91_094 + 911)
        summaries[url] = page
    for url, summary in summaries.items():
        confirm(parent, url, summary)
        if url == SHARED:
            # The other summary showed the earlier shared rate.
            assert shared_rate() == 200
            BankConfiguration.objects.update(global_rate_units=100)
    assert own_rate() == 200


# Archived and unknown ones


def test_opr_024_archived_envelope_keeps_its_rate(parent: Client):
    url = own_url("Staré")
    assert url not in main(parent.get(envelope_url("Staré")))
    assert parent.get(url)["Location"] == envelope_url("Staré")
    page = main(post(parent, url, own("2"), "review"))
    assert "This envelope is archived, so it can only be viewed. Nothing was saved." in page
    summary = review(parent, own_url(), own("2"))
    Envelope.objects.filter(name="Hrad").update(archived=True)
    page = main(confirm(parent, own_url(), summary))
    assert "This envelope is archived, so it can only be viewed. Nothing was saved." in page
    assert (own_rate(), own_rate("Staré")) == (None, None)


def test_section_7_8_rate_of_an_unknown_envelope(parent: Client):
    url = f"/envelopes/{UNKNOWN_ID}/rate"
    assert parent.get(url).status_code == 404
    assert post(parent, url, own("2"), "review").status_code == 404


def test_opr_029_incomplete_request_is_refused(parent: Client):
    summary = inputs(review(parent, SHARED, {"rate": "2"}))
    del summary["seen_rate"]
    assert post(parent, SHARED, summary, "confirm").status_code == 400
    summary = inputs(review(parent, own_url(), own("2")))
    del summary["seen_shared_rate"]
    assert post(parent, own_url(), summary, "confirm").status_code == 400
    assert services.overview.settings() is not None
    assert (shared_rate(), own_rate()) == (100, None)
