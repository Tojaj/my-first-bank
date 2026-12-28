"""The page that deletes the whole bank (issue #134)."""

import re
import threading
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.db import connection
from django.test import Client

from domain.clock import FakeClock
from domain.configuration import ConfigurationService, NewBank
from domain.errors import InvalidRequestToken
from domain.interest import RatePeriod
from domain.requests import FormKind
from domain.schedule import first_cycle_after
from mfb import services
from persistence.bank_data import load_bank
from persistence.models import AppState
from persistence.request_tokens import issue_token
from persistence.snapshots import take_snapshot
from tests.e2e.conftest import SignIn
from tests.e2e.test_export import confirm, current_job, download, start
from tests.integration.test_bank_data import bank_rows, fixture
from tests.integration.test_settlement import WEEK, Bank

# transaction=True: the job works through a connection of its own.
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("server")]

MINUTE = 60_000
CONSENT = "I understand that without a backup I will irreversibly lose the data"
WITH_BACKUP = 'value="with-backup"'
WITHOUT_BACKUP = 'value="without-backup"'
KEPT = "Nothing was deleted"
DELETED = "The bank was deleted"


def page(browser: Client) -> str:
    response: Any = browser.get("/delete-bank")
    assert response.status_code == 200
    return response.text


def fields(text: str, action: str) -> dict[str, str]:
    """The hidden fields of the form with this action."""
    [form] = [form for form in re.findall(r"<form.*?</form>", text, re.S) if action in form]
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', form))


def send(browser: Client, form: dict[str, str], **changed: str) -> str:
    """Submit a form, wait for the end, and return the page that the browser then shows."""
    before = services.jobs.current
    response: Any = browser.post("/delete-bank", form | changed)
    if response.status_code == 200:
        assert services.jobs.current is before
        return response.text
    assert (response.status_code, response.headers["Location"]) == (302, "/delete-bank")
    if (job := services.jobs.current) is not None:
        assert job.wait(10)
    return page(browser)


def save_export(browser: Client) -> None:
    exported = start(browser)
    download(browser, exported)
    confirm(browser, browser.get("/export"))


def test_spr_032_page_says_what_will_be_lost(parent: Client):
    text = page(parent)
    assert "<li>Eva</li>" in text
    assert "<li>Jan</li>" in text
    assert f"Operations in the history: {services.gateway.last_sequence()}." in text
    assert "final" in text
    assert "downloaded earlier stay" in text
    assert "archive" in text
    assert CONSENT in text
    assert WITH_BACKUP not in text
    assert 'href="/export"' in text


def test_spr_032_after_a_saved_export(parent: Client):
    save_export(parent)
    text = page(parent)
    assert "Backup from 19 July 2026, 18:00" in text
    assert 'href="/import"' not in text
    text = send(parent, fields(text, WITH_BACKUP))
    assert DELETED in text
    assert "nothing to delete" not in text
    assert load_bank() is None
    # It belongs to the bank that is gone.
    assert services.exports.status().export is None


def test_spr_032_with_the_refusal(parent: Client):
    text = send(parent, fields(page(parent), WITHOUT_BACKUP), understood="on")
    assert DELETED in text
    assert 'action="/delete-bank"' not in text
    assert load_bank() is None


def test_spr_032_needs_one_of_them(parent: Client):
    before = bank_rows()
    form = fields(page(parent), WITHOUT_BACKUP)
    assert KEPT in send(parent, form)

    def with_backup() -> dict[str, str]:
        export = services.exports.status().export
        return form | {"action": "with-backup", "id": export.id if export else ""}

    assert KEPT in send(parent, with_backup())
    exported = start(parent)
    assert WITH_BACKUP not in page(parent)
    assert KEPT in send(parent, with_backup())
    download(parent, exported)
    assert WITH_BACKUP not in page(parent)
    assert KEPT in send(parent, with_backup())
    confirm(parent, exported)
    assert WITH_BACKUP in page(parent)
    # The form of an earlier backup.
    assert KEPT in send(parent, with_backup() | {"id": "other"})
    # The refusal does not count on the form for a backup.
    assert KEPT in send(parent, form | {"action": "with-backup", "understood": "on"})
    assert bank_rows() == before


def test_spr_032_outdated_backup(parent: Client, bank: Bank):
    save_export(parent)
    form = fields(page(parent), WITH_BACKUP)
    bank.bonus(bank.savings, 100)
    before = bank_rows()
    text = send(parent, form)
    assert "changed after the backup" in text
    assert "interest" in text
    assert KEPT in text
    assert 'href="/export"' in text
    assert WITH_BACKUP not in text
    assert bank_rows() == before
    save_export(parent)
    text = page(parent)
    assert "changed after the backup" not in text
    assert DELETED in send(parent, fields(text, WITH_BACKUP))


def test_spr_032_outdated_by_settled_interest(parent: Client, bank: Bank, clock: FakeClock):
    save_export(parent)
    clock.advance(WEEK)
    services.gateway.settle_due_cycles()
    parent.post("/unlock", {"password": "correct horse battery"})
    assert "changed after the backup" in send(parent, fields(page(parent), WITH_BACKUP))
    assert load_bank() is not None


def test_spr_032_changed_bank_without_backup(parent: Client, bank: Bank):
    form = fields(page(parent), WITHOUT_BACKUP)
    bank.bonus(bank.savings, 100)
    text = send(parent, form, understood="on")
    assert KEPT in text
    assert f"Operations in the history: {services.gateway.last_sequence()}." in text
    assert load_bank() is not None
    assert DELETED in send(parent, fields(text, WITHOUT_BACKUP), understood="on")


def import_another_bank(clock: FakeClock) -> None:
    services.gateway.replace_bank(
        issue_token(FormKind.IMPORT_BANK, clock),
        fixture("valid-active-full"),
        seen_sequence=0,
        snapshot_dir=settings.SNAPSHOT_DIR,
    )


def test_spr_032_accounts_stay(parent: Client, clock: FakeClock):
    send(parent, fields(page(parent), WITHOUT_BACKUP), understood="on")
    assert "Signed in as Eva Nová" in parent.get("/settings").content.decode()

    # A new bank can be set up.
    schedule = fixture("valid-active-full").configuration.schedule
    first = first_cycle_after(schedule, clock.now_utc_ms()).scheduled_for_utc_ms
    ConfigurationService(services.gateway).activate(
        issue_token(FormKind.ACTIVATE, clock), NewBank(schedule, RatePeriod.WEEK, 100), first
    )
    text = page(parent)
    assert DELETED not in text
    assert "There are no children yet" in text
    assert DELETED in send(parent, fields(text, WITHOUT_BACKUP), understood="on")

    # And another one imported.
    import_another_bank(clock)
    assert load_bank() is not None
    assert DELETED not in page(parent)


def test_spr_032_old_forms_are_refused(parent: Client, bank: Bank, clock: FakeClock):
    deposit = bank.token(FormKind.BONUS)
    form = fields(page(parent), WITHOUT_BACKUP)
    send(parent, form, understood="on")
    # Pressed twice: nothing starts, and the page still says what happened.
    job = current_job()
    assert DELETED in send(parent, form, understood="on")
    assert services.jobs.current is job

    import_another_bank(clock)
    before = bank_rows()
    with pytest.raises(InvalidRequestToken):
        bank.ledger.bonus(deposit, bank.savings, 100, "")
    text = send(parent, form, understood="on")
    assert "out of date" in text
    assert KEPT in text
    assert bank_rows() == before


def test_spr_032_snapshot_cannot_be_deleted(parent: Client, monkeypatch: pytest.MonkeyPatch):
    take_snapshot(settings.SNAPSHOT_DIR, 1_798_039_550_123)
    form = fields(page(parent), WITHOUT_BACKUP)

    def refuse(_path: Path, **_options: Any) -> None:
        raise PermissionError("read-only")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refuse)
        text = send(parent, form, understood="on")
    assert "could not delete" in text
    assert "The bank was not deleted" in text
    assert AppState.objects.get().is_ready
    assert load_bank() is not None
    assert DELETED in send(parent, form, understood="on")
    assert list(settings.SNAPSHOT_DIR.iterdir()) == []


def test_spr_032_unexpected_error(parent: Client, monkeypatch: pytest.MonkeyPatch):
    def fail(*_args: Any, **_options: Any) -> None:
        raise RuntimeError

    form = fields(page(parent), WITHOUT_BACKUP)
    monkeypatch.setattr(services.gateway, "delete_bank", fail)
    text = send(parent, form, understood="on")
    assert "unexpected error" in text
    assert WITHOUT_BACKUP in text


def test_section_6_4_deletion_needs_a_fresh_password(parent: Client, clock: FakeClock):
    form = fields(page(parent), WITHOUT_BACKUP)
    clock.advance(6 * MINUTE)
    assert parent.get("/delete-bank").status_code == 303
    refused = parent.post("/delete-bank", form | {"understood": "on"})
    assert (refused.status_code, refused.headers["Location"]) == (
        303,
        "/unlock?next=/delete-bank",
    )
    assert services.jobs.current is None
    assert load_bank() is not None


def test_dat_014_inconsistent_bank_is_not_deleted(parent: Client):
    form = fields(page(parent), WITHOUT_BACKUP)
    AppState.objects.update(is_ready=False)
    text = page(parent)
    assert "not been verified" in text
    assert 'href="/import"' in text
    assert 'action="/delete-bank"' not in text
    assert "not been verified" in send(parent, form, understood="on")
    assert load_bank() is not None


def test_spr_032_nothing_to_delete(client: Client, sign_in: SignIn):
    sign_in()
    text = page(client)
    assert "nothing to delete" in text
    assert 'action="/delete-bank"' not in text


def test_section_7_6_page_reloads_while_running(parent: Client, monkeypatch: pytest.MonkeyPatch):
    form = fields(page(parent), WITHOUT_BACKUP) | {"understood": "on"}
    release = threading.Event()
    delete_bank = services.gateway.delete_bank

    def wait(*args: Any, **options: Any) -> Any:
        assert release.wait(10)
        return delete_bank(*args, **options)

    monkeypatch.setattr(services.gateway, "delete_bank", wait)
    try:
        assert parent.post("/delete-bank", form).status_code == 302
        job = current_job()
        text = page(parent)
        assert 'content="2;url=/delete-bank"' in text
        assert "Deleting the bank" in text
        assert 'action="/delete-bank"' not in text
        # Pressed twice: the same deletion goes on.
        assert parent.post("/delete-bank", form).status_code == 302
        assert services.jobs.current is job
    finally:
        release.set()
    assert job.wait(10)
    assert DELETED in page(parent)


def test_spr_032_another_job_is_running(parent: Client):
    form = fields(page(parent), WITHOUT_BACKUP) | {"understood": "on"}
    release = threading.Event()
    services.jobs.start("export", lambda: release.wait(10))
    try:
        text = page(parent)
        assert "busy" in text
        assert 'action="/delete-bank"' not in text
        refused: Any = parent.post("/delete-bank", form)
        assert refused.status_code == 200
        assert "busy" in refused.text
        assert KEPT in refused.text
    finally:
        release.set()
    assert current_job().wait(10)
    assert load_bank() is not None


def _fail() -> None:
    raise RuntimeError


def test_spr_032_failure_of_another_job_is_not_reported(parent: Client):
    assert services.jobs.start("export", _fail).wait(10)
    text = page(parent)
    assert "unexpected error" not in text
    assert WITHOUT_BACKUP in text


def test_spr_032_end_of_another_job_is_no_deletion(client: Client, sign_in: SignIn):
    sign_in()
    assert services.jobs.start("import", lambda: None).wait(10)
    text = page(client)
    assert DELETED not in text
    assert "nothing to delete" in text


def test_spr_032_counts_operations_with_gaps_in_their_numbers(parent: Client):
    count = services.gateway.last_sequence()
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE operations SET operation_sequence = 1000 WHERE operation_sequence = %s",
            [count],
        )
    text = page(parent)
    assert f"Operations in the history: {count}." in text
    # The form still names the last number, which the deletion compares.
    assert DELETED in send(parent, fields(text, WITHOUT_BACKUP), understood="on")


def test_spr_032_reading_changes_nothing(parent: Client):
    before = bank_rows()
    query = "/delete-bank?action=without-backup&understood=on"
    assert parent.get(query).status_code == 200
    assert parent.head(query).status_code == 200
    assert services.jobs.current is None
    assert bank_rows() == before


def test_spr_032_incomplete_requests(parent: Client):
    form = fields(page(parent), WITHOUT_BACKUP) | {"understood": "on"}
    for changed in ({"action": "other"}, {"seen_sequence": "x"}, {"token": ""}):
        assert parent.post("/delete-bank", form | changed).status_code == 400
    assert services.jobs.current is None


def test_spr_032_settings_link_to_the_deletion(parent: Client):
    links = re.findall(r'<li><a href="([^"]*)"', parent.get("/settings").content.decode())
    assert links[-1] == "/delete-bank"


def test_spr_032_child_name_is_escaped(parent: Client, bank: Bank):
    bank.create_profile("<b>Bobek</b>")
    assert "&lt;b&gt;Bobek" in page(parent)
