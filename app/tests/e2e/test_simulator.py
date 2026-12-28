"""The two savings simulators (issue #153, US2.5, US2.6, FR6.5, TIM-025)."""

import re
from typing import Any

import pytest
from django.test import Client

from persistence.models import BankConfiguration, Envelope, Profile
from tests.e2e.test_access import stored_rows
from tests.e2e.test_bank_pages import child_url, envelope_url, main, words

pytestmark = pytest.mark.django_db

ESTIMATE = "This is an estimate. It does not include what the parent adds to deposits."
HTMX = {"HX-Request": "true"}


def ask(browser: Client, url: str = "/simulator", **typed: str) -> str:
    """The page after the form was sent; by default 0 Kč, 10 Kč each week, no interest."""
    if url.endswith("/simulator") and not url.startswith("/envelopes/"):
        typed = {"question": "goal", "balance": "0", "deposit": "10", "rate": "0"} | typed
    return main(browser.get(url, typed))


def result(page: str) -> str:
    """The text of the part where the answer is."""
    [found] = re.findall(r'<div id="result" role="status">(.*?)</div>', page, re.S)
    return words(found)


def field_errors(page: str) -> dict[str, str]:
    """The message at each field that has one."""
    slots = re.findall(r'<div id="id_(\w+)_errors">(.*?)</div>', page, re.S)
    return {name: words(text) for name, text in slots if words(text)}


@pytest.mark.parametrize(
    ("typed", "text"),
    [
        ({"balance": "100", "goal": "50"}, "You already have enough."),
        ({"goal": "10"}, "You will have it in 1 week, with 10 Kč."),
        ({"goal": "510"}, "You will have it in 51 weeks, with 510 Kč."),
        ({"goal": "520"}, "You will have it in 52 weeks (about 1.0 years), with 520 Kč."),
        ({"goal": "1000"}, "You will have it in 100 weeks (about 1.9 years), with 1,000 Kč."),
        (
            {"deposit": "0", "rate": "1", "goal": "5"},
            "Without deposits and interest the money will not grow, "
            "so this amount cannot be reached.",
        ),
        (
            {"deposit": "0,01", "goal": "1000"},
            "Not even in 5,200 weeks (100 years). By then you would have 52 Kč.",
        ),
        (
            {"balance": "99999999", "goal": "99999999,99"},
            "In week 1 the amount would be higher than the app can count (99,999,999.99 Kč). "
            "A week before that, you would have 99,999,999 Kč.",
        ),
        ({"question": "weeks", "weeks": "5"}, "After 5 weeks you will have 50 Kč."),
        ({"question": "weeks", "weeks": "1"}, "After 1 week you will have 10 Kč."),
        ({"question": "weeks", "weeks": "0", "balance": "7"}, "After 0 weeks you will have 7 Kč."),
        (
            {"question": "weeks", "weeks": "3", "balance": "99999999"},
            "In week 1 the amount would be higher than the app can count (99,999,999.99 Kč). "
            "A week before that, you would have 99,999,999 Kč.",
        ),
    ],
)
def test_tim_025_every_result_has_its_text(parent: Client, typed: dict[str, str], text: str):
    page = ask(parent, **typed)
    assert result(page) == f"{text} {ESTIMATE}"
    assert not field_errors(page)


def test_tim_025_5200_and_5201_weeks(parent: Client):
    page = ask(parent, question="weeks", weeks="5200")
    assert result(page) == f"After 5,200 weeks you will have 52,000 Kč. {ESTIMATE}"
    for typed in ("5201", "9" * 5000):
        page = ask(parent, question="weeks", weeks=typed)
        assert result(page) == ""
        assert field_errors(page) == {"weeks": "Enter a whole number of weeks from 0 to 5,200."}


@pytest.mark.parametrize("typed", ["12,5", "12.0", "-1", "a", "١٢"])
def test_tim_025_weeks_are_whole(parent: Client, typed: str):
    page = ask(parent, question="weeks", weeks=typed)
    assert field_errors(page) == {"weeks": "Enter a whole number of weeks from 0 to 5,200."}


def test_section_5_2_comma_and_spaces(parent: Client):
    page = ask(parent, question="weeks", balance=" 1\u00a0000,50 ", weeks="1 0")
    assert result(page) == f"After 10 weeks you will have 1,100.50 Kč. {ESTIMATE}"
    page = ask(parent, balance="1,00,000", goal="5")
    assert result(page) == ""
    assert field_errors(page) == {
        "balance": "Enter a number with at most 2 decimal places, for example 50 or 12.50."
    }


@pytest.mark.parametrize("name", ["balance", "deposit", "goal"])
def test_section_5_2_commas_between_thousands(parent: Client, settings: Any, name: str):
    typed = {"goal": "5,000", name: "1,000"}
    assert not field_errors(ask(parent, **typed))
    # In Czech the comma is only a decimal one.
    settings.LANGUAGE_CODE = "cs"
    page = ask(parent, **{"goal": "5000", name: "1,000"})
    assert list(field_errors(page)) == [name]
    assert result(page) == ""


def test_section_5_2_a_rate_has_no_commas_between_thousands(parent: Client):
    page = ask(parent, rate="1,000", goal="5")
    # Not "out of range", which would mean that it was read as a thousand.
    assert field_errors(page) == {
        "rate": "Enter a number with at most 2 decimal places, for example 50 or 12.50."
    }


@pytest.mark.parametrize("name", ["balance", "deposit", "goal"])
@pytest.mark.parametrize("typed", ["-1", "100000000", "9" * 100])
def test_tim_025_amounts_outside_the_range(parent: Client, name: str, typed: str):
    page = ask(parent, **{"goal": "5", name: typed})
    assert field_errors(page) == {name: "Enter an amount from 0 to 99,999,999.99 Kč."}
    assert result(page) == ""


@pytest.mark.parametrize("typed", ["-1", "100,01", "9" * 100])
def test_tim_025_rate_outside_the_range(parent: Client, typed: str):
    page = ask(parent, rate=typed, goal="5")
    assert field_errors(page) == {"rate": "Enter a rate from 0% to 100%."}
    assert result(page) == ""


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("goal", ["balance", "deposit", "rate", "goal"]),
        ("weeks", ["balance", "deposit", "rate", "weeks"]),
    ],
)
def test_section_5_2_an_empty_field_is_an_error(parent: Client, question: str, names: list[str]):
    empty = dict.fromkeys(["balance", "deposit", "rate", "goal", "weeks"], " ")
    page = ask(parent, question=question, **empty)
    assert field_errors(page) == dict.fromkeys(names, "This field is required.")
    assert result(page) == ""


def test_us_2_6_only_the_asked_field_counts(parent: Client):
    assert not field_errors(ask(parent, goal="10", weeks="x"))
    assert not field_errors(ask(parent, question="weeks", weeks="1", goal="x"))


@pytest.mark.parametrize("period", ["week", "month", "year"])
def test_us_2_6_starts_with_the_global_rate(parent: Client, period: str):
    BankConfiguration.objects.update(rate_period=period, global_rate_units=125)
    page = main(parent.get("/simulator"))
    assert re.search(r'<input[^>]* name="rate" value="1\.25"', page)
    assert f"Interest in % per {period}" in words(page)
    assert result(page) == ""
    assert not field_errors(page)


def test_us_2_6_the_typed_rate_is_used(parent: Client):
    BankConfiguration.objects.update(rate_period="year")
    page = ask(parent, question="weeks", balance="100", deposit="0", rate="5200", weeks="1")
    assert result(page) == f"After 1 week you will have 200 Kč. {ESTIMATE}"


# One envelope


def set_envelope(name: str, **values: Any) -> None:
    Envelope.objects.filter(name=name).update(**values)


def simulator_url(name: str) -> str:
    return f"{envelope_url(name)}/simulator"


def test_us_2_5_uses_the_own_rate(parent: Client):
    # 10 Kč at 100 % per week doubles twice.
    set_envelope("Kolo", custom_rate_units=10_000, target_amount_halers=4_000)
    url = simulator_url("Kolo")
    page = main(parent.get(url))
    text = words(page)
    for value in ("Balance 10 Kč", "Goal 40 Kč", "Interest 100% per week"):
        assert value in text
    assert re.findall(r'<input[^>]* name="(\w+)"', page) == ["deposit"]
    assert result(page) == ""
    page = ask(parent, url, deposit="0")
    assert result(page) == f"You will have it in 2 weeks, with 40 Kč. {ESTIMATE}"
    # What the address says cannot change what the envelope has.
    page = ask(parent, url, deposit="0", balance="40", goal="10", rate="0")
    assert result(page) == f"You will have it in 2 weeks, with 40 Kč. {ESTIMATE}"


def test_us_2_5_uses_the_global_rate_without_an_own_one(parent: Client):
    set_envelope("Hrad", target_amount_halers=1_331)
    page = ask(parent, simulator_url("Hrad"), deposit="0")
    # 13.18 Kč and 1 % make 13.31 Kč.
    assert result(page) == f"You will have it in 1 week, with 13.31 Kč. {ESTIMATE}"


def test_us_2_5_without_a_goal_it_asks_for_the_amount(parent: Client):
    set_envelope("Kolo", target_amount_halers=None)
    url = simulator_url("Kolo")
    page = main(parent.get(url))
    assert re.findall(r'<input[^>]* name="(\w+)"', page) == ["goal", "deposit"]
    assert "Goal " not in words(page)
    page = ask(parent, url, goal="30", deposit="10")
    assert result(page) == f"You will have it in 2 weeks, with 30 Kč. {ESTIMATE}"
    assert field_errors(ask(parent, url, deposit="10")) == {"goal": "This field is required."}


def test_us_2_5_archived_has_no_simulator(parent: Client):
    jan = f"/envelopes/{Envelope.objects.get(profile__name='Jan').id}"
    for url, text in (
        (envelope_url("Staré"), "This envelope is archived, so there is nothing to simulate."),
        (jan, "This child is archived, so there is nothing to simulate."),
    ):
        assert f"{url}/simulator" not in main(parent.get(url))
        page = main(parent.get(f"{url}/simulator", {"deposit": "1"}))
        assert text in page
        assert "<form" not in page


def test_us_2_5_links_and_child_view(parent: Client):
    parent.post("/lock")
    url = envelope_url("Hrad")
    assert f'href="{url}/simulator"' in main(parent.get(url))
    eva = main(parent.get(child_url("Eva")))
    of_eva = f"{child_url('Eva')}/simulator"
    assert f'href="{of_eva}"' in eva
    for address in ("/simulator", of_eva, f"{url}/simulator"):
        page = main(parent.get(address))
        assert '<button type="submit">Calculate</button>' in page
        assert "disabled" not in page
    assert f'href="{url}"' in main(parent.get(f"{url}/simulator"))


def back_link(page: str) -> tuple[str, str]:
    """Where the link above the heading leads, and what it says."""
    [(url, text)] = re.findall(r'<a href="([^"]*)">((?:(?!</a>).)*)</a>\s*<h1', page, re.S)
    return url, words(text)


def test_us_2_6_the_simulator_leads_back_to_the_child(parent: Client):
    eva = child_url("Eva")
    url = f"{eva}/simulator"
    for page in (
        main(parent.get(url)),
        # Without a script the form is sent to the same address, which a reload asks again.
        ask(parent, url, goal="10"),
        main(parent.get(url, {"goal": "10"}, headers=HTMX)),
    ):
        assert back_link(page) == (eva, "All envelopes: Eva")
        assert f'action="{url}"' in page
        assert f'hx-get="{url}"' in page


def test_us_2_6_the_simulator_of_a_child_works_as_the_one_without(parent: Client):
    url = f"{child_url('Eva')}/simulator"
    page = main(parent.get(url))
    assert not field_errors(page)
    assert result(page) == ""
    assert re.search(r'<input[^>]* name="rate" value="1"', page)
    assert (
        result(ask(parent, url, goal="10")) == f"You will have it in 1 week, with 10 Kč. {ESTIMATE}"
    )


def test_us_2_6_without_a_child_it_leads_to_the_home_page(parent: Client):
    assert back_link(main(parent.get("/simulator"))) == ("/", "Back to the home page")


def test_us_2_6_an_archived_child_has_the_simulator(parent: Client):
    Profile.objects.filter(name="Eva").update(archived=True)
    eva = child_url("Eva")
    assert f'href="{eva}/simulator"' in main(parent.get(eva))
    page = ask(parent, f"{eva}/simulator", goal="10")
    assert back_link(page) == (eva, "All envelopes: Eva")
    assert result(page).startswith("You will have it in 1 week")


def test_us_2_6_unknown_child(parent: Client):
    url = "/children/00000000-0000-4000-8000-000000000000/simulator"
    assert parent.get(url).status_code == 404


def test_us_2_5_unknown_envelope(parent: Client):
    url = "/envelopes/00000000-0000-4000-8000-000000000000/simulator"
    assert parent.get(url).status_code == 404


def test_section_6_9_nothing_is_saved(parent: Client):
    before = stored_rows()
    ask(parent, goal="100")
    ask(parent, f"{child_url('Eva')}/simulator", goal="100")
    ask(parent, simulator_url("Hrad"), deposit="5", goal="100")
    assert stored_rows() == before


# HTMX


def test_nfr_1_1_the_result_follows_each_change(parent: Client):
    for url in ("/simulator", simulator_url("Hrad")):
        page = main(parent.get(url))
        [form] = re.findall(r'<form (?:[^<>"]|"[^"]*")*hx-get(?:[^<>"]|"[^"]*")*>', page)
        for attribute in (
            f'action="{url}"',
            f'hx-get="{url}"',
            'hx-trigger="change"',
            'hx-target="#result"',
            'hx-select="#result > *"',
        ):
            assert attribute in form, attribute
        names = re.findall(r'<input type="text" name="(\w+)"', page)
        # An empty part of this list would make HTMX fail to show anything.
        assert f'hx-select-oob="{",".join(f"#id_{name}_errors" for name in names)}"' in form
        for name in names:
            assert f'aria-describedby="id_{name}_errors"' in page
    page = main(parent.get("/simulator"))
    modes = dict(re.findall(r'<input type="text" name="(\w+)"[^>]*inputmode="(\w+)"', page))
    assert modes == {
        "balance": "decimal",
        "deposit": "decimal",
        "rate": "decimal",
        "goal": "decimal",
        "weeks": "numeric",
    }


def test_nfr_1_1_a_field_not_filled_in_yet_is_no_error_while_typing(parent: Client):
    typed = {"question": "goal", "balance": "x", "deposit": "", "rate": "1", "goal": ""}
    page = main(parent.get("/simulator", typed, headers=HTMX))
    assert list(field_errors(page)) == ["balance"]
    assert result(page) == ""


def test_loc_007_the_simulator_has_the_name_of_the_glossary(parent: Client, czech: None):
    assert "<h1>Simulátor budoucnosti</h1>" in main(parent.get("/simulator"))


def test_loc_003_simulator_in_czech(parent: Client, czech: None):
    page = ask(parent, goal="520")
    assert result(page).startswith("Naspořeno bude za 52 týdnů (asi za 1,0 roku): 520 Kč.")
    for weeks, text in (
        ("1", "Po 1 týdnu bude naspořeno 10 Kč."),
        ("2", "Po 2 týdnech bude naspořeno 20 Kč."),
    ):
        assert result(ask(parent, question="weeks", weeks=weeks)).startswith(text)
    assert "Za kolik týdnů bude cíl splněn?" in words(main(parent.get(simulator_url("Hrad"))))
