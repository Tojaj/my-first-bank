"""Every page of the app, one after another, as the browser shows it in its language.

The addresses are read from `mfb.urls` (see tests/e2e/test_access.py), so that a new page is
covered without a change here. What no address alone shows is opened by hand below.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from domain.backup_json import write_bank
from domain.ledger import CorrectionCategory
from mfb import services
from persistence import startup
from persistence.backup_zip import pack
from persistence.models import CompletedCycleRow, Envelope, Item, ParentAccount, Profile
from persistence.overview import BankUnreadable
from tests.browser.conftest import LONG_NAME, press, sign_in
from tests.e2e.test_access import every_path
from tests.integration.test_bank_data import fixture
from tests.integration.test_settlement import WEEK, Bank

# No page of their own: text, a file, parts that HTMX puts into a page, and POST only.
NOT_A_PAGE = {
    "/healthz",
    "/header",
    "/export/file",
    "/rate-in-a-year",
    "/matching-example",
    "/sign-out",
    "/lock",
    "/interest-seen",
    "/language",
}


def ids_of(bank: Bank) -> dict[str, str]:
    castle = Envelope.objects.get(name="Hrad").id
    item = Item.objects.filter(envelope_id=castle)[0].item_id
    return {"profile_id": bank.eva.profile_id, "envelope_id": castle, "item_id": item}


def addresses(bank: Bank) -> list[str]:
    """Every page of the address list, with real IDs; restoring needs something archived."""
    found = [url for url in every_path("mfb.urls", ids_of(bank)) if url not in NOT_A_PAGE]
    archived_child = Profile.objects.get(name="Jan").id
    archived_envelope = Envelope.objects.get(name="Staré").id
    restore = {
        f"/children/{bank.eva.profile_id}/restore": f"/children/{archived_child}/restore",
        f"/envelopes/{ids_of(bank)['envelope_id']}/restore": (
            f"/envelopes/{archived_envelope}/restore"
        ),
    }
    long = Profile.objects.get(name=LONG_NAME).id
    long_envelope = Envelope.objects.get(profile_id=long, name=LONG_NAME).id
    exceeded = Envelope.objects.exclude(name=LONG_NAME).get(profile_id=long).id
    return [restore.get(url, url) for url in found] + [
        f"/children/{long}",
        f"/children/{long}/history",
        f"/children/{long}/deposit",
        f"/children/{long}/simulator",
        f"/envelopes/{long_envelope}",
        f"/envelopes/{exceeded}",
        f"/envelopes/{long_envelope}/withdrawal",
        f"/children/{archived_child}",
        f"/envelopes/{archived_envelope}",
    ]


def show(page: Page, url: str, status: int = 200) -> str:
    response = page.goto(url)
    assert response is not None
    assert response.status == status, url
    return url


def summary(page: Page, url: str, typed: dict[str, str]) -> str:
    """Fill in a form of a change and ask for its summary."""
    show(page, url)
    for name, value in typed.items():
        field = page.locator(f"main [name={name}]")
        if field.first.get_attribute("type") == "radio":
            page.locator(f"main [name={name}][value='{value}']").check()
        elif field.evaluate("element => element.tagName") == "SELECT":
            field.select_option(value)
        else:
            field.fill(value)
    press(page, "main button[value=review]")
    assert page.locator("main button[value=confirm]").count() == 1, f"no summary of {url}"
    return f"summary of {url}"


def summaries(page: Page, bank: Bank) -> Iterator[str]:
    ids = ids_of(bank)
    child = f"/children/{ids['profile_id']}"
    castle = f"/envelopes/{ids['envelope_id']}"
    bike = Envelope.objects.get(name="Kolo").id
    savings = f"/envelopes/{bank.savings}"
    show(page, f"{child}/deposit")
    page.check("main [name=into][value=parts]")
    yield "a deposit split by amounts"
    part = f"part_{ids['envelope_id']}"
    yield summary(page, f"{child}/deposit", {"total": "1000", "into": "parts", part: "600,50"})
    yield summary(page, f"{castle}/bonus", {"amount": "1000000", "note": LONG_NAME})
    yield summary(page, f"{savings}/withdrawal", {"amount": "1"})
    yield summary(page, f"{savings}/transfer", {"amount": "1", "target": bike})
    yield summary(
        page,
        f"{castle}/correction",
        {
            "direction": "add",
            "amount": "1",
            "category": CorrectionCategory.NONE.value,
            "note": LONG_NAME,
        },
    )
    yield summary(page, "/settings/rate", {"rate": "9"})
    yield summary(page, f"{castle}/rate", {"source": "own", "rate": "9"})
    yield summary(page, "/settings/schedule", {"day": "3", "time": "07:30"})
    yield summary(page, f"/envelopes/{bike}/matching", {"coefficient": "2"})
    yield summary(page, f"{castle}/matching/edit", {"coefficient": "2"})


def refusals(page: Page) -> Iterator[str]:
    """Not enough money: the page then offers the other envelopes, here with long names.

    Also a change that would change nothing.
    """
    long = Profile.objects.get(name=LONG_NAME).id
    target = Envelope.objects.get(profile_id=long, name=LONG_NAME).id
    source = Envelope.objects.exclude(name=LONG_NAME).get(profile_id=long).id
    for kind, typed in (("withdrawal", {}), ("transfer", {"target": target})):
        show(page, f"/envelopes/{source}/{kind}")
        for name, value in typed.items():
            page.select_option(f"main [name={name}]", value)
        page.fill("main [name=amount]", "99999999,99")
        press(page, "main button[value=review]")
        assert page.locator(f"main a.btn[href*='{target}']").count() == 1, f"no way out: {kind}"
        yield f"a refused {kind}"
    show(page, f"/envelopes/{target}/rate")
    page.check("main [name=source][value=shared]")
    press(page, "main button[value=review]")
    assert page.locator("main .banner").count() == 1
    yield "a rate that changes nothing"


def jobs_of_backups(page: Page, tmp_path: Path) -> Iterator[str]:
    """The pages of the export, of a checked file and of the deletion with a backup."""

    def finish() -> None:
        job = services.jobs.current
        assert job is not None
        assert job.wait(10)

    show(page, "/export")
    press(page, "main button.primary")
    finish()
    yield show(page, "/export")
    with page.expect_download():
        page.click("main a[href^='/export/file']")
    show(page, "/export")
    yield "a sent backup"
    press(page, "main form:has([value=saved]) button")
    yield "a saved backup"
    yield show(page, "/delete-bank")
    candidate = tmp_path / "candidate.zip"
    pack(candidate, write_bank(fixture("valid-active-full")))
    show(page, "/import")
    page.set_input_files("#id_file", candidate)
    press(page, "main button.primary")
    finish()
    show(page, "/import")
    assert page.locator("main [value=confirm]").count() == 1
    yield "a checked backup"


def states_of_the_bank(page: Page, bank: Bank, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Every banner about the state of the bank, and the pages for failures."""
    child = f"/children/{bank.eva.profile_id}"
    passed = startup.last_startup_result()

    with monkeypatch.context() as patch:
        patch.setattr(startup, "_last_result", None)
        show(page, "/")
        yield "the running check"
        finding = startup.Finding("balanceMismatch", ("envelope",))
        damaged = startup.StartupResult(startup.StartupStatus.INCONSISTENT, (finding,))
        patch.setattr(startup, "_last_result", damaged)
        show(page, child)
        yield "damaged data"
        unfinished = startup.StartupResult(startup.StartupStatus.INCOMPLETE)
        patch.setattr(startup, "_last_result", unfinished)
        show(page, child)
        yield "an unfinished check"
    assert startup.last_startup_result() is passed

    now = bank.clock.now_utc_ms()
    bank.clock.set(now - 10 * WEEK)
    show(page, "/")
    yield "a clock that is behind"
    bank.clock.set(now)

    CompletedCycleRow.objects.filter(envelope_id=ids_of(bank)["envelope_id"]).update(capped=True)
    show(page, "/")
    yield "limited interest"

    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("for the page of this error")

    with monkeypatch.context() as patch:
        patch.setattr(services.overview, "children", fail)
        show(page, "/", 500)
        yield "a server error"

    def cannot_read(*_args: object, **_kwargs: object) -> None:
        raise BankUnreadable

    with monkeypatch.context() as patch:
        patch.setattr(services.overview, "child", cannot_read)
        show(page, child, 503)
        yield "an unreadable bank"


def tour(page: Page, bank: Bank, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    """Show one page after another, and say which one is shown."""
    yield show(page, "/sign-in")
    page.fill("#id_sign_in_name", "eva")
    page.fill("#id_password", "wrong password")
    press(page, "main button.primary")
    yield "a refused sign-in"
    sign_in(page)
    for url in addresses(bank):
        if url in {"/setup", "/bank/setup"}:
            continue  # shown below, before there is an account or a bank
        yield show(page, url)
    yield show(page, "/nowhere", 404)
    yield from summaries(page, bank)
    yield from refusals(page)
    for url in ("/children/new", f"/children/{bank.eva.profile_id}/envelopes/new"):
        show(page, url)
        # The browser itself would not send an empty name.
        page.fill("main [name=name]", " ")
        press(page, "main button.primary")
        yield f"refused: {url}"
    show(page, f"/children/{bank.eva.profile_id}/history?text=nothing")
    yield "an empty filter"
    show(page, "/simulator?question=goal&balance=1&deposit=100&rate=1&goal=50000000")
    assert page.locator("#result strong").count() == 1
    yield "an answer of the simulator"
    yield from jobs_of_backups(page, tmp_path)

    show(page, "/")
    press(page, "form[action='/lock'] button")
    for url in ("/", f"/children/{bank.eva.profile_id}"):
        show(page, url)
        yield f"child view of {url}"
    yield show(page, "/unlock?next=/")
    yield from states_of_the_bank(page, bank, monkeypatch)


def first_screens(page: Page) -> Iterator[str]:
    """What is shown before there is an account and a bank. Needs `server` without both."""
    yield show(page, "/setup")
    page.fill("#id_sign_in_name", "eva")
    page.fill("#id_display_name", "Eva Nová")
    for field in page.locator("main input[type=password]").all():
        field.fill("correct horse battery")
    press(page, "main button.primary")
    assert page.url.endswith("/bank/setup")
    yield "the rate period of a new bank, with the table of rates"
    show(page, "/")
    yield "the home page before there is a bank"
    show(page, "/bank/setup?period=week")
    yield "the values of a new bank"
    page.fill("main [name=rate]", "1")
    page.select_option("main [name=day]", "7")
    page.fill("main [name=time]", "18:00")
    page.select_option("main [name=zone]", "Europe/Prague")
    press(page, "main button[value=review]")
    yield "the summary of a new bank"
    ParentAccount.objects.get()
