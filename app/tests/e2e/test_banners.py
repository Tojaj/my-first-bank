"""The banner about the state of the bank above every page (issue #162, section 7 point 2)."""

import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.db import OperationalError, connection
from django.test import Client

from domain.deposits import DepositLine, DepositPart
from domain.requests import FormKind
from mfb import services
from persistence import startup
from persistence.models import (
    AppState,
    CompletedCycle,
    CompletedCycleRow,
    Envelope,
    Operation,
)
from persistence.request_tokens import issue_token
from persistence.startup import StartupStatus, run_startup_check
from tests.e2e.conftest import SignIn
from tests.e2e.test_bank_pages import child_url, envelope_url, main, words
from tests.integration.test_bank_data import bank_rows
from tests.integration.test_settlement import MINUTE, SUNDAY, WEEK, Bank

pytestmark = pytest.mark.django_db

RELOAD = '<meta http-equiv="refresh" content="5">'


def banners(response: Any) -> list[str]:
    return re.findall(r'<div class="bank-state.*?</div>', response.text, re.S)


def banner(response: Any) -> str:
    [found] = banners(response)
    return found


def title(response: Any) -> str:
    return words(response.text.partition("</title>")[0].partition("<title>")[2])


def sql(statement: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(statement)


def damage() -> None:
    """Lose one side of a transfer, so that the money of the envelopes does not add up."""
    sql("DELETE FROM items WHERE type = 'TRANSFER' AND balance_delta_halers > 0")
    assert run_startup_check().status is StartupStatus.INCONSISTENT


def not_finished(monkeypatch: pytest.MonkeyPatch) -> None:
    def locked() -> list[str]:
        raise OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(startup, "_CHECKS", (("database_integrity", locked),))
        assert run_startup_check().status is StartupStatus.INCOMPLETE


def bank_urls() -> list[str]:
    kolo = envelope_url("Kolo")
    return ["/", child_url("Eva"), f"{child_url('Eva')}/history", kolo, f"{kolo}/simulator"]


def test_section_7_2_no_banner_over_a_healthy_bank(parent: Client):
    for url in [*bank_urls(), "/settings", "/import"]:
        page: Any = parent.get(url)
        assert not banners(page)
        assert "Unverified data" not in page.text
        assert RELOAD not in page.text


# Damage

# The addresses that change the bank or make a backup.
CHANGE = re.compile(
    r"/(new|matching|deposit|edit|rate|schedule|bonus|withdrawal|transfer|correction|correct|export|delete-bank|archive|restore)\b"
)


def test_dat_014_damaged_bank(parent: Client):
    kolo = envelope_url("Kolo")
    rule = f"{envelope_url('Hrad')}/matching"
    # An archived envelope, which offers to be restored.
    old = envelope_url("Staré")
    urls = ("/", child_url("Eva"), kolo, old, rule, "/settings")
    healthy = {url: main(parent.get(url)) for url in urls}
    assert all(CHANGE.search(page) for page in healthy.values())

    damage()
    for url in healthy:
        page: Any = parent.get(url)
        assert title(page).startswith("Unverified data")
        text = words(banner(page))
        assert "Unverified data" in text
        assert "the amounts may be wrong" in text
        assert "Failed checks (1): transfer_sides" in text
        assert 'role="alert"' in banner(page)
        assert 'href="/import"' in banner(page)
        assert RELOAD not in page.text
        for link in re.findall(r'href="([^"]*)"', main(page)):
            assert link == "/accounts/new" or not CHANGE.search(link), link
    assert "Balance: 3 Kč" in words(main(parent.get(kolo)))

    before = bank_rows()
    token = issue_token(FormKind.CREATE_PROFILE, services.clock)
    response: Any = parent.post("/children/new", {"name": "Nová", "token": token})
    assert "Nothing was saved" in main(response)
    assert bank_rows() == before
    page = parent.get("/export")
    assert "not been verified" in page.text
    assert 'value="start"' not in page.text


def test_dat_014_damaged_bank_in_child_view(parent: Client):
    damage()
    parent.post("/lock")
    assert "Unverified data" in banner(parent.get("/"))


def test_section_7_2_findings_have_no_ids(parent: Client):
    damage()
    text = banner(parent.get("/"))
    assert not re.search(r"[0-9a-f]{8}-", text)


@pytest.mark.usefixtures("czech")
def test_dat_014_czech(parent: Client):
    damage()
    page: Any = parent.get("/")
    assert title(page).startswith("Neověřená data")
    assert "Neověřená data" in banner(page)
    assert "Obnovit ze zálohy" in banner(page)


# Data that cannot be read

UNREADABLE = "The stored data cannot be read"


@pytest.mark.parametrize("passed", [True, False])
def test_dat_014_unreadable_bank(
    parent: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    passed: bool,
):
    urls = [*bank_urls(), f"{envelope_url('Kolo')}/edit"]
    # The test's rollback brings the table back.
    sql("ALTER TABLE envelopes RENAME TO envelopes_elsewhere")
    if not passed:
        not_finished(monkeypatch)
    caplog.clear()
    for url in urls[1:]:
        page: Any = parent.get(url)
        assert page.status_code == 503
        assert UNREADABLE in page.text
        assert "Kč" not in page.text
        assert 'href="/import"' in page.text
        assert len(banners(page)) == (not passed)
        # HTMX would drop the answer, so it is told to load the whole page.
        assert page.headers["HX-Refresh"] == "true"
    assert "no such table" in caplog.text
    for name in ("Eva", "Kolo", "Hrad"):
        assert name not in caplog.text


def test_dat_014_wrong_type_is_unreadable(parent: Client):
    url = envelope_url("Kolo")
    sql("PRAGMA ignore_check_constraints = ON")
    sql("UPDATE items SET type = 'SECRET' WHERE type = 'TRANSFER'")
    sql("PRAGMA ignore_check_constraints = OFF")
    page: Any = parent.get(url)
    assert (page.status_code, UNREADABLE in page.text) == (503, True)
    assert "SECRET" not in page.text


def test_dat_014_the_import_opens_if_the_state_cannot_be_read(parent: Client):
    sql("ALTER TABLE operations RENAME TO operations_elsewhere")
    page: Any = parent.get("/import")
    assert page.status_code == 200
    assert not banners(page)


def test_dat_014_an_error_in_the_code_is_not_damage(
    parent: Client, monkeypatch: pytest.MonkeyPatch
):
    def fail(*_: object) -> None:
        raise AttributeError("a mistake")

    monkeypatch.setattr("persistence.overview._czech_key", fail)
    with pytest.raises(AttributeError):
        parent.get("/")


# A check that runs or did not finish


def test_dat_012_unfinished_check(parent: Client, monkeypatch: pytest.MonkeyPatch):
    not_finished(monkeypatch)
    page: Any = parent.get("/")
    assert title(page).startswith("Unverified data")
    assert "tries again every minute" in words(banner(page))
    assert 'role="status"' in banner(page)
    assert "Kč" in main(page)
    assert "/children/new" not in main(page)


@pytest.mark.django_db(transaction=True)
def test_dat_012_page_during_an_import(parent: Client, bank: Bank, monkeypatch: pytest.MonkeyPatch):
    checking, go_on = threading.Event(), threading.Event()

    def slow() -> Iterator[str]:
        # A read, so that the transaction of the check has really begun.
        assert Operation.objects.exists()
        checking.set()
        assert go_on.wait(30)
        return iter(())

    monkeypatch.setattr(startup, "_CHECKS", (("slow", slow),))
    candidate = services.gateway.capture_bank()
    token = issue_token(FormKind.IMPORT_BANK, bank.clock)
    last = services.gateway.last_sequence()

    def replace() -> None:
        try:
            services.gateway.replace_bank(
                token, candidate, seen_sequence=last, snapshot_dir=Path(settings.SNAPSHOT_DIR)
            )
        finally:
            connection.close()

    # Interest is due too: the page must not wait for the lock to settle it.
    bank.clock.set(SUNDAY + 2 * WEEK)
    parent.post("/unlock", {"password": "correct horse battery"})
    thread = threading.Thread(target=replace)
    thread.start()
    try:
        assert checking.wait(30)
        # Otherwise a page that waits for the check would do so for two minutes.
        sql("PRAGMA busy_timeout = 2000")
        page: Any = parent.get("/")
        form: Any = parent.get("/children/new")
    finally:
        go_on.set()
        thread.join(30)
    assert "Checking data" in words(banner(page))
    assert title(page).startswith("Unverified data")
    assert 'role="status"' in banner(page)
    assert RELOAD in page.text
    assert "/children/new" not in main(page)
    # A form would lose what is typed in it.
    assert RELOAD not in form.text
    assert "Checking data" in banner(form)

    after: Any = parent.get("/")
    assert not banners(after)
    assert CompletedCycle.objects.filter(scheduled_for=SUNDAY + 2 * WEEK).exists()


# Clock


@pytest.mark.parametrize("column", ["posted_at_utc_ms", "actual_processed_at_utc_ms"])
def test_tim_010_clock_behind(parent: Client, bank: Bank, column: str):
    model = Operation if column == "posted_at_utc_ms" else CompletedCycle
    newest = model.objects.order_by(f"-{column}").first()
    assert newest is not None
    now = bank.clock.now_utc_ms()
    model.objects.filter(pk=newest.pk).update(**{column: now + 5 * MINUTE})
    assert not banners(parent.get("/"))

    model.objects.filter(pk=newest.pk).update(**{column: now + 5 * MINUTE + 1})
    page: Any = parent.get("/")
    text = words(banner(page))
    assert "new interest has to wait" in text
    assert "Check the clock" in text
    assert 'role="status"' in banner(page)
    assert "Unverified data" not in page.text
    assert "/children/new" in main(page)

    before = Operation.objects.count()
    token = bank.token(FormKind.DEPOSIT)
    parts = (DepositPart(bank.savings, 100),)
    seen = (DepositLine(bank.savings, 100, 0, 0),)
    services.ledger.deposit(token, bank.eva.profile_id, 100, parts, "", seen)
    assert Operation.objects.count() == before + 1


# Interest at the limit


def test_tim_023_limited_interest(parent: Client, bank: Bank):
    kolo = Envelope.objects.get(name="Kolo")
    last = CompletedCycle.objects.order_by("-scheduled_for").first()
    assert last is not None
    first = CompletedCycle.objects.order_by("scheduled_for").first()
    assert first != last
    # An earlier cycle with a limit is over.
    CompletedCycleRow.objects.filter(cycle=first).update(capped=True)
    assert not banners(parent.get("/"))

    CompletedCycleRow.objects.filter(cycle=last, envelope=kolo).update(capped=True)
    page: Any = parent.get("/")
    text = words(banner(page))
    assert "Eva: Kolo" in text
    assert "Hrad" not in text
    assert 'role="status"' in banner(page)
    assert 'href="/settings/rate"' in banner(page)
    assert "/children/new" in main(page)

    bank.clock.set(SUNDAY + 2 * WEEK)
    assert not banners(parent.get("/"))


# One banner at most, and not everywhere


def test_section_7_2_only_one_banner(parent: Client, bank: Bank, monkeypatch: pytest.MonkeyPatch):
    CompletedCycleRow.objects.update(capped=True)
    assert "reached the largest amount" in words(banner(parent.get("/")))
    Operation.objects.update(posted_at_utc_ms=bank.clock.now_utc_ms() + WEEK)
    assert "Check the clock" in words(banner(parent.get("/")))
    not_finished(monkeypatch)
    assert "every minute" in words(banner(parent.get("/")))
    damage()
    assert "Failed checks" in words(banner(parent.get("/")))


def test_section_7_2_pages_without_bank_data_have_no_banner(parent: Client):
    damage()
    unlock: Any = parent.get("/unlock")
    # Both with a session and without one.
    sign_in_pages: list[Any] = [browser.get("/sign-in") for browser in (parent, Client())]
    for page in (unlock, *sign_in_pages):
        assert page.status_code == 200
        assert not banners(page)
        assert "Unverified data" not in page.text


def test_section_7_2_no_banner_on_the_first_setup(server: None, client: Client):
    AppState.objects.update(is_ready=False)
    page: Any = client.get("/setup")
    assert page.status_code == 200
    assert not banners(page)


def test_dat_014_damage_before_activation(server: None, client: Client, sign_in: SignIn):
    sign_in()
    AppState.objects.update(is_ready=False)
    page: Any = client.get("/")
    assert "Checking data" in words(banner(page))
    assert RELOAD in page.text
    assert "/bank/setup" not in main(page)
    # Its form would lose what is chosen.
    setup: Any = client.get("/bank/setup")
    assert "Checking data" in words(banner(setup))
    assert RELOAD not in setup.text
    assert 'href="/import"' in main(page)
