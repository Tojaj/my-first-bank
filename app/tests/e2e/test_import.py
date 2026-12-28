"""Replacing the whole bank by a backup (issue #133)."""

import hashlib
import json
import logging
import re
import threading
import zipfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError, connection
from django.db.models import Sum
from django.test import Client

from domain.backup_json import write_bank
from domain.clock import FakeClock
from mfb import imports as imports_module
from mfb import services, uploads
from persistence import startup
from persistence.backup_zip import pack
from persistence.bank_data import load_bank
from persistence.models import AppState, Item, ParentAccount
from tests.e2e.conftest import PASSWORD, SignIn, current_job, work_files
from tests.integration.test_bank_data import bank_rows, fixture
from tests.integration.test_settlement import SUNDAY, WEEK, Bank

# transaction=True: a job has a connection of its own, and a snapshot needs committed data.
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("server")]

MINUTE = 60_000
CANDIDATE = fixture("valid-active-full")
UNCHANGED = "Your bank did not change"
CONFIRM_BUTTON = 'name="action" value="confirm"'
UPLOAD_BUTTON = 'name="action" value="check"'
REFRESH = '<meta http-equiv="refresh" content="2;url=/import">'
REPLACED = "The bank from the backup is now in use"
WARNING = (
    "Do not run this backup concurrently in two server installations — two different histories "
    "without merging will arise. Import overwrites the whole target. Merging two divergent banks "
    "is not supported."
)


@pytest.fixture
def backup(tmp_path: Path) -> bytes:
    path = tmp_path / "candidate.zip"
    pack(path, write_bank(CANDIDATE))
    return path.read_bytes()


@pytest.fixture
def hold(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Stop the next job that reads a backup file until the returned event is set."""
    release = threading.Event()
    reading = threading.Event()
    read_backup = imports_module.read_backup

    def wait(path: Path) -> Any:
        reading.set()
        assert release.wait(10)
        return read_backup(path)

    def hold() -> tuple[threading.Event, threading.Event]:
        monkeypatch.setattr(imports_module, "read_backup", wait)
        return reading, release

    yield hold
    release.set()


def send(browser: Client, content: bytes, name: str = "backup.zip", url: str = "/import") -> Any:
    return browser.post(url, {"action": "check", "file": SimpleUploadedFile(name, content)})


def finish(browser: Client, response: Any) -> Any:
    """Wait for the job that the request started; return the page that the browser then shows."""
    assert (response.status_code, response.headers["Location"]) == (302, "/import")
    assert current_job().wait(10)
    return browser.get("/import")


def upload(browser: Client, content: bytes) -> Any:
    return finish(browser, send(browser, content))


def form(page: Any, **changed: str) -> dict[str, str]:
    """What the browser sends for the confirmation on this page."""
    start = page.text.index("<form", page.text.index(WARNING))
    fields = dict(
        re.findall(r'name="(\w+)" value="([^"]*)"', page.text[start:].partition("</form>")[0])
    )
    assert fields["action"] == "confirm"
    return fields | {"confirmed": "on"} | changed


def confirm(browser: Client, page: Any) -> Any:
    return finish(browser, browser.post("/import", form(page)))


def snapshots() -> list[Path]:
    return list(settings.SNAPSHOT_DIR.iterdir()) if settings.SNAPSHOT_DIR.exists() else []


def archive(data: bytes, *, version: int = 1, checksum: str | None = None) -> bytes:
    file = BytesIO()
    manifest = {
        "format": "mfb-backup",
        "formatVersion": version,
        "dataSha256": checksum or hashlib.sha256(data).hexdigest(),
    }
    with zipfile.ZipFile(file, "w") as target:
        target.writestr("manifest.json", json.dumps(manifest))
        target.writestr("data.json", data)
    return file.getvalue()


def damage() -> None:
    """Remove one side of a transfer, so that the startup check finds the ledger inconsistent."""
    half = Item.objects.filter(type="TRANSFER", balance_delta_halers__gt=0).get()
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM items WHERE item_id = %s", [half.item_id])
    assert startup.run_startup_check().status is startup.StartupStatus.INCONSISTENT


# The way of a parent


def test_spr_001_import_into_a_new_installation(client: Client, backup: bytes):
    client.post(
        "/setup",
        {
            "sign_in_name": "eva",
            "display_name": "Eva",
            "new_password": PASSWORD,
            "confirmation": PASSWORD,
        },
    )
    page: Any = client.get("/import")
    assert UPLOAD_BUTTON in page.text
    # There is nothing to export.
    assert "/export" not in page.text

    page = upload(client, backup)
    assert "No bank yet" in page.text
    assert load_bank() is None
    page = confirm(client, page)
    assert REPLACED in page.text
    assert load_bank() == CANDIDATE
    assert services.gateway.capture_bank() == CANDIDATE
    settings_page: Any = client.get("/settings")
    assert "Signed in as Eva" in settings_page.text
    assert work_files() == []


def test_spr_001_replaces_the_current_bank(parent: Client, backup: bytes, clock: FakeClock):
    before = bank_rows()
    page: Any = parent.get("/import")
    assert 'href="/export"' in page.text
    assert WARNING not in page.text

    page = upload(parent, backup)
    assert bank_rows() == before
    assert WARNING in page.text
    assert 'href="/export"' in page.text
    assert UPLOAD_BUTTON not in page.text
    current, _, candidate = page.text.partition("The backup</h2>")
    # The current bank of `fill`, after its second week.
    assert "Eva, Jan (archived)" in " ".join(current.split())
    balance = Item.objects.aggregate(total=Sum("balance_delta_halers"))["total"]
    assert f"{balance / 100:,.2f}".replace(",", "\u00a0") + "\u00a0Kč" in current
    assert "19 July 2026" in current
    for profile in CANDIDATE.profiles:
        assert profile.name in candidate
        assert profile.name not in current
    assert "Unverified data" not in page.text
    [kept] = work_files()
    assert kept.stat().st_mode & 0o777 == 0o600

    clock.set(SUNDAY + WEEK + 5)
    parent.post("/unlock", {"password": PASSWORD})
    page = confirm(parent, page)
    assert REPLACED in page.text
    after = load_bank()
    assert after is not None
    assert after.profiles == CANDIDATE.profiles
    # The week that fell due since the backup.
    assert len(after.completed_cycles) == len(CANDIDATE.completed_cycles) + 1
    assert work_files() == []
    assert len(snapshots()) == 1
    # The result stays, with a form for another import.
    assert UPLOAD_BUTTON in page.text


def test_spr_001_cancel(parent: Client, backup: bytes):
    before = bank_rows()
    page = upload(parent, backup)
    fields = form(page, action="cancel")
    del fields["confirmed"]
    # An old page of another file.
    parent.post("/import", fields | {"id": "other"})
    assert CONFIRM_BUTTON in parent.get("/import").content.decode()
    for _ in range(2):  # pressed twice
        response = parent.post("/import", fields)
        assert (response.status_code, response.headers["Location"]) == (302, "/import")
    assert work_files() == []
    page = parent.get("/import")
    assert UPLOAD_BUTTON in page.text
    assert CONFIRM_BUTTON not in page.text
    refused: Any = parent.post("/import", form(page_with(fields)))
    assert "no longer on the server" in refused.text
    assert UNCHANGED in refused.text
    assert bank_rows() == before


def page_with(fields: dict[str, str]) -> Any:
    """An old page with these values in its form."""

    class Page:
        text = f"{WARNING}<form>" + "".join(
            f'name="{name}" value="{value}"'
            for name, value in (fields | {"action": "confirm"}).items()
        )

    return Page()


def test_spr_001_a_new_upload_replaces_the_file(parent: Client, backup: bytes):
    old = upload(parent, backup)
    [first] = work_files()
    page = upload(parent, backup)
    [second] = work_files()
    assert first != second
    refused: Any = parent.post("/import", form(old))
    assert "no longer on the server" in refused.text
    assert CONFIRM_BUTTON in refused.text
    # Also a refused one: the summary of the earlier file would be misleading.
    page = upload(parent, b"x")
    assert CONFIRM_BUTTON not in page.text
    assert work_files() == []


def test_spr_001_changed_bank_shows_a_new_summary(parent: Client, bank: Bank, backup: bytes):
    page = upload(parent, backup)
    bank.bonus(bank.savings, 100_000)
    before = bank_rows()
    shown = form(page)
    page = confirm(parent, page)
    assert "changed after the summary was shown" in page.text
    assert bank_rows() == before
    assert snapshots() == []
    fresh = form(page)
    assert int(fresh["seen_sequence"]) == int(shown["seen_sequence"]) + 1
    # The old page once more, for example from another tab.
    page = confirm(parent, page_with(shown))
    assert "changed after the summary was shown" in page.text
    assert bank_rows() == before

    assert REPLACED in confirm(parent, page).text
    assert "changed after" not in parent.get("/import").content.decode()


def test_spr_001_new_child_shows_a_new_summary(parent: Client, bank: Bank, backup: bytes):
    # No operation, so the last sequence stays; but the parent has not seen what would go.
    page = upload(parent, backup)
    bank.create_profile("Klára")
    page = confirm(parent, page)
    assert "changed after the summary was shown" in page.text
    assert "Klára" in page.text
    assert REPLACED in confirm(parent, page).text


def test_spr_001_operation_during_the_confirmation(
    parent: Client, bank: Bank, backup: bytes, hold: Callable[[], Any]
):
    page = upload(parent, backup)
    reading, release = hold()
    response = parent.post("/import", form(page))
    assert reading.wait(10)
    bank.bonus(bank.savings, 100_000)
    before = bank_rows()
    release.set()
    page = finish(parent, response)
    assert "changed after the summary was shown" in page.text
    assert bank_rows() == before


def test_spr_001_confirm_twice(parent: Client, backup: bytes, hold: Callable[[], Any]):
    page = upload(parent, backup)
    reading, release = hold()
    response = parent.post("/import", form(page))
    assert reading.wait(10)
    job = current_job()
    again = parent.post("/import", form(page))
    assert again.status_code == 302
    cancelled = parent.post("/import", form(page, action="cancel"))
    assert cancelled.status_code == 302
    assert services.jobs.current is job
    running: Any = parent.get("/import")
    assert "Checking data" in running.text
    assert REFRESH in running.text
    assert UPLOAD_BUTTON not in running.text
    assert CONFIRM_BUTTON not in running.text
    release.set()
    assert REPLACED in finish(parent, response).text
    after = bank_rows()

    late: Any = parent.post("/import", form(page), follow=True)
    assert services.jobs.current is job
    assert REPLACED in late.text
    assert "no longer on the server" not in late.text
    assert REFRESH not in late.text
    assert bank_rows() == after
    assert len(snapshots()) == 1


@pytest.mark.parametrize("value", [None, "", "off"])
def test_spr_001_confirm_without_the_checkbox(parent: Client, backup: bytes, value: str | None):
    before = bank_rows()
    page = upload(parent, backup)
    job = current_job()
    fields = form(page)
    del fields["confirmed"]
    if value is not None:
        fields["confirmed"] = value
    response: Any = parent.post("/import", fields)
    assert "Tick the box" in response.text
    assert UNCHANGED in response.text
    assert CONFIRM_BUTTON in response.text
    assert services.jobs.current is job
    assert bank_rows() == before


def test_spr_001_old_form_after_import(parent: Client, backup: bytes):
    old = upload(parent, backup)
    confirm(parent, old)
    page = upload(parent, backup)
    after = bank_rows()
    refused: Any = parent.post("/import", form(old))
    assert "no longer on the server" in refused.text
    # Its token with the ID of the new file.
    page = confirm(parent, page_with(form(page, token=form(old)["token"])))
    assert "expired" in page.text
    assert UNCHANGED in page.text
    assert bank_rows() == after
    assert len(snapshots()) == 1
    # The page has a new form that works.
    assert REPLACED in confirm(parent, page).text


def test_spr_001_restart_forgets_the_file(parent: Client, backup: bytes, clock: FakeClock):
    page = upload(parent, backup)
    before = bank_rows()
    services.imports = imports_module.BankImports(clock, services.gateway, services.jobs)
    refused: Any = parent.post("/import", form(page))
    assert "no longer on the server" in refused.text
    assert UPLOAD_BUTTON in refused.text
    assert bank_rows() == before


def delete_bank(browser: Client) -> None:
    page: Any = browser.get("/delete-bank")
    fields = {
        name: re.findall(f'name="{name}" value="([^"]*)"', page.text)[-1]
        for name in ("token", "seen_sequence")
    }
    browser.post("/delete-bank", fields | {"action": "without-backup", "understood": "on"})
    assert current_job().wait(10)
    assert load_bank() is None


def test_spr_032_deletion_forgets_the_checked_file(parent: Client, backup: bytes):
    page = upload(parent, backup)
    delete_bank(parent)
    shown: Any = parent.get("/import")
    assert CONFIRM_BUTTON not in shown.text
    assert UPLOAD_BUTTON in shown.text
    assert services.imports.status().candidate is None
    refused: Any = parent.post("/import", form(page))
    assert "no longer on the server" in refused.text
    assert load_bank() is None


def test_spr_032_deletion_forgets_the_last_import(parent: Client, backup: bytes):
    assert REPLACED in confirm(parent, upload(parent, backup)).text
    delete_bank(parent)
    assert REPLACED not in parent.get("/import").content.decode()


def test_spr_032_upload_during_a_deletion(
    parent: Client, backup: bytes, monkeypatch: pytest.MonkeyPatch
):
    check = services.imports.check

    def check_late(path: Path) -> Any:
        path.unlink()  # as the deletion does with everything in the directory
        return check(path)

    monkeypatch.setattr(services.imports, "check", check_late)
    response: Any = send(parent, backup)
    assert response.status_code == 200
    assert UNCHANGED in response.text
    assert services.jobs.current is None


# Files that are refused


def _changed(old: str, new: str) -> bytes:
    data = write_bank(CANDIDATE)
    assert data.count(old.encode()) >= 1
    return data.replace(old.encode(), new.encode(), 1)


def _refused_files() -> dict[str, tuple[bytes, str]]:
    good = write_bank(CANDIDATE)
    child = CANDIDATE.profiles[0].id
    operation = CANDIDATE.operations[0].sequence
    return {
        "not a ZIP": (b"a photo", "not a backup"),
        "empty": (b"", "not a backup"),
        "checksum": (archive(good, checksum="0" * 64), "damaged"),
        "newer version": (archive(good, version=2), "newer"),
        "format": (
            archive(_changed(f'"operationSequence":{operation}', '"operationSequence":"1"')),
            "operations[0]",
        ),
        "manifest": (archive(good, version=0), "manifest.formatVersion"),
        "depth": (archive(b'{"a":' + b"[" * 100 + b"]" * 100 + b"}"), "nested"),
        "string": (archive(json.dumps({"a": "x" * 2_000_000}).encode()), "text"),
        "consistency": (
            archive(_changed(f'"profileId":"{child}"', f'"profileId":"{"9" * 8}-{child[9:]}"')),
            "contradict",
        ),
    }


@pytest.mark.parametrize("name", list(_refused_files()))
def test_spr_001_invalid_candidate_changes_nothing(
    parent: Client, bank: Bank, name: str, caplog: pytest.LogCaptureFixture
):
    content, text = _refused_files()[name]
    before = bank_rows()
    page = upload(parent, content)
    assert text in page.text
    assert UNCHANGED in page.text
    assert UPLOAD_BUTTON in page.text
    assert CONFIRM_BUTTON not in page.text
    assert "unexpected" not in page.text
    assert bank_rows() == before
    assert work_files() == []
    assert snapshots() == []
    # The reason for the operator, without names and notes.
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    bank.bonus(bank.savings, 100)


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (MemoryError(), "unexpected"),
        (OSError(28, "No space left on device"), "disk"),
    ],
)
def test_spr_026_lack_of_resources_changes_nothing(
    parent: Client,
    bank: Bank,
    backup: bytes,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    text: str,
):
    before = bank_rows()

    def fail(path: Path) -> None:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(imports_module, "read_backup", fail)
        page = upload(parent, backup)
    assert text in page.text
    assert UNCHANGED in page.text
    assert "too large" not in page.text
    assert (bank_rows(), work_files()) == (before, [])
    bank.bonus(bank.savings, 100)
    assert CONFIRM_BUTTON in upload(parent, backup).text


def test_spr_001_failed_replacement_keeps_the_summary(
    parent: Client, backup: bytes, monkeypatch: pytest.MonkeyPatch
):
    before = bank_rows()
    page = upload(parent, backup)
    for error, text in (
        (OSError(28, "No space left on device"), "disk"),
        (OperationalError("database or disk is full"), "disk"),
        (RuntimeError(), "unexpected"),
    ):

        def fail(*args: Any, error: Exception = error, **options: Any) -> None:
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(services.gateway, "replace_bank", fail)
            page = confirm(parent, page)
        assert text in page.text
        assert UNCHANGED in page.text
        assert bank_rows() == before
    assert REPLACED in confirm(parent, page).text


def test_spr_001_kept_file_is_checked_again(parent: Client, backup: bytes, tmp_path: Path):
    before = bank_rows()
    other = tmp_path / "other.zip"
    pack(other, write_bank(fixture("valid-active-min")))
    # Another valid backup, a damaged one, and none.
    for content, text in ((other.read_bytes(), "damaged"), (b"x", "damaged"), (None, "disk")):
        page = upload(parent, backup)
        [kept] = work_files()
        if content is None:
            kept.unlink()
        else:
            kept.write_bytes(content)
        page = confirm(parent, page)
        assert text in page.text
        assert UNCHANGED in page.text
        assert work_files() == []
        assert bank_rows() == before


def test_spr_001_leftover_file_is_no_failure(
    parent: Client, backup: bytes, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    page = upload(parent, backup)
    [kept] = work_files()
    unlink = Path.unlink

    def refuse(path: Path, **options: Any) -> None:
        if path == kept:
            raise PermissionError("read-only")
        unlink(path, **options)

    monkeypatch.setattr(Path, "unlink", refuse)
    assert REPLACED in confirm(parent, page).text
    assert "could not be deleted" in caplog.text


# The upload


@pytest.fixture
def small_limit(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(uploads, "MAX_ZIP_BYTES", 200_000)
    return 200_000


def test_spr_026_upload_above_the_limit(
    parent: Client, small_limit: int, monkeypatch: pytest.MonkeyPatch
):
    before = bank_rows()
    page = upload(parent, b"x" * small_limit)
    assert "not a backup" in page.text
    job = current_job()

    response: Any = send(parent, b"x" * (small_limit + 1))
    assert response.status_code == 200
    assert "too large" in response.text
    assert UNCHANGED in response.text
    assert UPLOAD_BUTTON in response.text
    assert services.jobs.current is job
    assert (bank_rows(), work_files()) == (before, [])

    # Several files count together, or a request could fill the disk with small ones.
    half = b"x" * (small_limit // 2 + 1)
    files = [SimpleUploadedFile(name, half) for name in ("a", "b")]
    response = parent.post("/import", {"action": "check", "file": files})
    assert "too large" in response.text
    assert work_files() == []


def test_spr_026_anonymous_upload_above_the_limit(eva: ParentAccount, small_limit: int):
    browser = Client(enforce_csrf_checks=True)
    browser.get("/sign-in")
    token = browser.cookies["csrftoken"].value
    largest: list[int] = []
    receive = uploads.UploadHandler.receive_data_chunk

    def watch(handler: Any, raw_data: bytes, start: int) -> None:
        try:
            receive(handler, raw_data, start)
        finally:
            largest.extend(path.stat().st_size for path in work_files())

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(uploads.UploadHandler, "receive_data_chunk", watch)
        response: Any = browser.post(
            "/sign-in",
            {
                "csrfmiddlewaretoken": token,
                "file": SimpleUploadedFile("big.zip", b"x" * small_limit * 3),
            },
        )
    assert response.status_code == 200
    assert largest
    assert max(largest) <= small_limit
    assert work_files() == []
    # A small one is not kept either, and other addresses need a session.
    file = SimpleUploadedFile("small.zip", b"x")
    browser.post("/sign-in", {"csrfmiddlewaretoken": token, "file": file})
    assert browser.post("/import", {"csrfmiddlewaretoken": token, "file": file}).status_code == 302
    assert work_files() == []


def test_spr_025_file_name_is_ignored(
    parent: Client, backup: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    before = bank_rows()
    seen: set[str] = set()
    receive = uploads.UploadHandler.receive_data_chunk

    def watch(handler: Any, raw_data: bytes, start: int) -> None:
        receive(handler, raw_data, start)
        seen.update(path.name for path in work_files())

    monkeypatch.setattr(uploads.UploadHandler, "receive_data_chunk", watch)
    for name in ("../../db.sqlite3", "..\\db.sqlite3", "x." + "sqlite3" * 100):
        page = finish(parent, send(parent, backup, name))
        assert CONFIRM_BUTTON in page.text
        assert "sqlite3" not in page.text
        [kept] = work_files()
        assert re.fullmatch(r"import-[0-9a-f-]{36}\.zip", kept.name)
    assert seen
    assert not [name for name in seen if "sqlite3" in name]
    assert bank_rows() == before


def test_spr_001_upload_without_a_file(parent: Client):
    response: Any = parent.post("/import", {"action": "check"})
    assert response.status_code == 200
    assert "Choose a backup file" in response.text
    assert services.jobs.current is None


@pytest.mark.parametrize(
    ("owner", "name"), [(uploads, "NamedTemporaryFile"), (uploads.StoredUpload, "write")]
)
def test_spr_026_disk_full_during_the_upload(
    parent: Client, backup: bytes, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str
):
    def fail(*args: Any, **options: Any) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(owner, name, fail, raising=False)
        response: Any = send(parent, backup)
    assert "disk" in response.text
    assert work_files() == []
    assert UNCHANGED in response.text
    assert CONFIRM_BUTTON in upload(parent, backup).text


def test_spr_026_interrupted_upload_leaves_no_file(eva: ParentAccount):
    browser = Client(enforce_csrf_checks=True)
    browser.get("/sign-in")
    head = (
        b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.zip"\r\n'
        b"Content-Type: application/zip\r\n\r\n"
    )
    during: list[Path] = []

    class Broken(BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:
            if block := super().read(size):
                return block
            during.extend(work_files())
            raise OSError("the browser went away")

    request: dict[str, Any] = {
        "CONTENT_TYPE": "multipart/form-data; boundary=b",
        "CONTENT_LENGTH": "1000000",
        "wsgi.input": Broken(head + b"x" * 300_000),
    }
    # Through the middleware of the settings, and without a session.
    assert browser.generic("POST", "/sign-in", **request).status_code == 403
    assert len(during) == 1
    assert work_files() == []


# Access and states


def test_section_6_4_import_needs_a_fresh_password(parent: Client, backup: bytes, clock: FakeClock):
    before = bank_rows()
    clock.advance(6 * MINUTE)
    refused = parent.get("/import")
    assert (refused.status_code, refused.headers["Location"]) == (303, "/unlock?next=/import")
    refused = send(parent, backup)
    assert (refused.status_code, refused.headers["Location"]) == (303, "/unlock?next=/import")
    assert services.jobs.current is None
    assert work_files() == []

    parent.post("/unlock", {"password": PASSWORD})
    page = upload(parent, backup)
    job = current_job()
    clock.advance(6 * MINUTE)
    refused = parent.post("/import", form(page))
    assert (refused.status_code, refused.headers["Location"]) == (303, "/unlock?next=/import")
    assert services.jobs.current is job
    assert bank_rows() == before
    unlocked: Any = parent.post("/unlock?next=/import", {"password": PASSWORD}, follow=True)
    assert unlocked.redirect_chain == [("/import", 302)]
    assert CONFIRM_BUTTON in unlocked.text
    assert REPLACED in confirm(parent, unlocked).text


def at_the_time_of_the_backup(browser: Client, clock: FakeClock) -> None:
    """So that no cycle is due after the import and the bank equals the file."""
    clock.set(SUNDAY + 5)
    browser.post("/unlock", {"password": PASSWORD})


def test_dat_014_import_repairs_an_inconsistent_bank(
    parent: Client, backup: bytes, clock: FakeClock
):
    at_the_time_of_the_backup(parent, clock)
    damage()
    page: Any = parent.get("/import")
    assert "/export" not in page.text
    page = upload(parent, backup)
    current, _, candidate = page.text.partition("The backup</h2>")
    assert "Unverified data" in current
    assert "Eva" in current
    assert "Unverified data" not in candidate
    assert REPLACED in confirm(parent, page).text
    assert load_bank() == CANDIDATE
    assert AppState.objects.get().is_ready


def test_dat_014_import_over_an_unreadable_bank(parent: Client, backup: bytes, clock: FakeClock):
    at_the_time_of_the_backup(parent, clock)
    with connection.constraint_checks_disabled(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM envelopes")
    startup.run_startup_check()
    page = upload(parent, backup)
    assert "cannot be read" in page.text
    assert REPLACED in confirm(parent, page).text
    assert load_bank() == CANDIDATE


def test_spr_001_failed_check_after_the_import(
    parent: Client, backup: bytes, monkeypatch: pytest.MonkeyPatch
):
    page = upload(parent, backup)
    monkeypatch.setattr(startup, "_CHECKS", (("envelope_balance", lambda: ["x"]),))
    page = confirm(parent, page)
    assert "Unverified data" in page.text
    assert "snapshots" in page.text
    assert "Interest that was due" not in page.text
    assert UNCHANGED not in page.text


def test_spr_011_accounts_are_unchanged(parent: Client, eva: ParentAccount, backup: bytes):
    accounts = list(ParentAccount.objects.values())
    sessions = set(Session.objects.values_list("session_key", flat=True))
    confirm(parent, upload(parent, backup))
    assert list(ParentAccount.objects.values()) == accounts
    assert set(Session.objects.values_list("session_key", flat=True)) == sessions
    browser = Client()
    browser.post("/sign-in", {"sign_in_name": "eva", "password": PASSWORD})
    assert browser.get("/").status_code == 200


def test_spr_001_export_running(parent: Client, backup: bytes):
    page = upload(parent, backup)
    release = threading.Event()
    services.jobs.start("export", lambda: release.wait(10))
    kept = work_files()
    running: Any = parent.get("/import")
    assert "busy" in running.text
    assert REFRESH in running.text
    for response in (send(parent, backup), parent.post("/import", form(page))):
        assert response.status_code == 200
        assert "busy" in response.text
        assert UNCHANGED in response.text
    assert work_files() == kept
    release.set()
    assert current_job().wait(10)
    # The summary is still there.
    assert REPLACED in confirm(parent, parent.get("/import")).text


def test_spr_001_reading_the_page_changes_nothing(parent: Client, bank: Bank, backup: bytes):
    upload(parent, backup)
    job, before, kept = current_job(), bank_rows(), work_files()
    fields = form(parent.get("/import"))
    for action in ("check", "confirm", "cancel"):
        parent.get("/import", fields | {"action": action})
    assert (services.jobs.current, bank_rows(), work_files()) == (job, before, kept)


@pytest.mark.parametrize(
    "fields", [{}, {"action": "other"}, {"action": "confirm", "seen_sequence": "x"}]
)
def test_spr_001_malformed_form(parent: Client, fields: dict[str, str]):
    assert parent.post("/import", fields | {"confirmed": "on"}).status_code == 400


def test_spr_001_settings_link_to_the_import(client: Client, sign_in: SignIn):
    sign_in()
    assert 'href="/import"' in client.get("/settings").content.decode()
