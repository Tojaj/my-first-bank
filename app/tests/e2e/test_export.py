"""Downloading the whole bank as a backup (issue #132)."""

import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client
from jsonschema import Draft202012Validator

from domain.clock import FakeClock
from domain.errors import BackupDamaged, BackupTooLarge
from mfb import exports as exports_module
from mfb import services
from mfb.exports import BankExports, ExportNotSent, UnknownExport
from mfb.jobs import BackgroundJobs, Job
from persistence import startup
from persistence.backup_file import read_backup
from persistence.bank_data import load_bank
from persistence.gateway import DomainWriteGateway
from persistence.models import AppState, Item, ParentAccount
from persistence.settlement import InterestSettler
from tests.conftest import FIXTURES
from tests.e2e.conftest import PASSWORD, SignIn
from tests.integration.test_bank_data import bank_rows, fill
from tests.integration.test_settlement import WEEK, Bank

# transaction=True: the job reads the bank through a connection of its own.
pytestmark = pytest.mark.django_db(transaction=True)

MINUTE = 60_000
START_BUTTON = 'name="action" value="start"'
SAVED_BUTTON = "The file is saved on my device"
CHECKING = "Checking data"
UNCHANGED = "Your bank did not change"


@pytest.fixture(autouse=True)
def server(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> Iterator[None]:
    """The shared objects of a server that has just started, without a bank."""
    shutil.rmtree(settings.WORK_DIR, ignore_errors=True)
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    gateway = DomainWriteGateway(clock, InterestSettler())
    jobs = BackgroundJobs()
    monkeypatch.setattr(services, "gateway", gateway)
    monkeypatch.setattr(services, "jobs", jobs)
    monkeypatch.setattr(services, "exports", BankExports(clock, gateway, jobs))
    yield
    if jobs.current is not None:
        assert jobs.current.wait(10)


@pytest.fixture
def bank(activated_bank: FakeClock, clock: FakeClock) -> Bank:
    """A bank with every kind of row, on the clock of the server."""
    return fill(services.gateway, clock)


@pytest.fixture
def parent(client: Client, bank: Bank, eva: ParentAccount, sign_in: SignIn) -> Client:
    """The browser of a parent who has just entered the password."""
    sign_in()
    return client


@pytest.fixture
def hold(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], threading.Event]]:
    """Stop the next export after its capture until the returned event is set."""
    release = threading.Event()

    def hold() -> threading.Event:
        captured = threading.Event()
        write_bank = exports_module.write_bank

        def wait(bank: Any) -> bytes:
            captured.set()
            assert release.wait(10)
            return write_bank(bank)

        monkeypatch.setattr(exports_module, "write_bank", wait)
        services.exports.start()
        assert captured.wait(10)
        return release

    yield hold
    release.set()


def current_job() -> Job:
    job = services.jobs.current
    assert job is not None
    return job


def start(browser: Client) -> Any:
    """Press the button, wait for the end, and return the page that the browser then shows."""
    response = browser.post("/export", {"action": "start"})
    assert (response.status_code, response.headers["Location"]) == (302, "/export")
    assert current_job().wait(10)
    return browser.get("/export")


def link(page: Any) -> str:
    [url] = re.findall(r'href="(/export/file[^"]*)"', page.text)
    return url


def download(browser: Client, page: Any) -> bytes:
    response: Any = browser.get(link(page))
    assert response.status_code == 200
    return b"".join(response.streaming_content)


def confirm(browser: Client, page: Any) -> Any:
    export_id = link(page).partition("id=")[2]
    return browser.post("/export", {"action": "saved", "id": export_id})


def work_files() -> list[Path]:
    return list(settings.WORK_DIR.iterdir()) if settings.WORK_DIR.exists() else []


# The way of a parent


def test_spr_003_export_and_download(parent: Client, tmp_path: Path):
    before = bank_rows()
    page: Any = parent.get("/export")
    assert "not encrypted" in page.text
    assert START_BUTTON in page.text
    assert "/export/file" not in page.text

    page = start(parent)
    response: Any = parent.get(link(page))
    content = b"".join(response.streaming_content)
    assert response["Content-Type"] == "application/zip"
    assert int(response["Content-Length"]) == len(content)
    # Two weeks after 2026-07-12, 18:00 in Prague.
    assert response["Content-Disposition"] == (
        'attachment; filename="my-first-bank-2026-07-19-1800.zip"'
    )
    assert response["Cache-Control"] == "no-store"
    assert "July 19, 2026, 6 p.m." in page.text

    file = tmp_path / "backup.zip"
    file.write_bytes(content)
    assert read_backup(file) == load_bank()
    data = zipfile.ZipFile(file).read("data.json")
    export = services.exports.status().export
    assert export is not None
    assert export.data_sha256 == hashlib.sha256(data).hexdigest()
    schema = FIXTURES.parent / "mfb-backup.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(json.loads(data))
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "valid-export.json").write_bytes(data)
    validator = FIXTURES.parents[1] / "tools/validate.py"
    result = subprocess.run(  # noqa: S603 - our own tool
        [sys.executable, validator, "--schema", schema, "--dir", documents],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout
    assert bank_rows() == before


def test_spr_003_confirming_deletes_the_file(parent: Client):
    page = start(parent)
    assert SAVED_BUTTON not in page.text
    download(parent, page)
    page = parent.get("/export")
    assert SAVED_BUTTON in page.text
    [file] = work_files()
    assert file.stat().st_mode & 0o777 == 0o600

    before = services.exports.status().export
    response = confirm(parent, page)
    assert (response.status_code, response.headers["Location"]) == (302, "/export")
    assert work_files() == []
    after: Any = parent.get("/export")
    assert "/export/file" not in after.text
    assert START_BUTTON in after.text
    kept = services.exports.status().export
    assert before is not None
    assert kept is not None
    assert (kept.id, kept.data_sha256, kept.saved) == (before.id, before.data_sha256, True)
    # Pressed twice.
    assert confirm(parent, page).status_code == 302
    # The link of an old page.
    assert parent.get(link(page)).status_code == 404


def test_spr_003_not_saved_before_it_was_sent(parent: Client):
    page = start(parent)
    refused = confirm(parent, page)
    assert "not downloaded completely" in refused.text
    parent.head(link(page))
    assert SAVED_BUTTON not in parent.get("/export").content.decode()

    export = services.exports.status().export
    assert export is not None
    for blocks in (0, 1):
        file = services.exports.open(export.id)
        file.block_bytes = export.size // 2
        reader = iter(file)
        for _ in range(blocks):
            next(reader)
        file.close()
    # Everything was read, but the last block may still be on its way.
    file = services.exports.open(export.id)
    reader = iter(file)
    assert len(next(reader)) == export.size
    file.close()
    with pytest.raises(ExportNotSent):
        services.exports.confirm_saved(export.id)
    assert len(work_files()) == 1

    # A file that became shorter on the disk.
    [stored] = work_files()
    whole = stored.read_bytes()
    stored.write_bytes(whole[:-1])
    download(parent, page)
    with pytest.raises(ExportNotSent):
        services.exports.confirm_saved(export.id)
    stored.write_bytes(whole)

    download(parent, page)
    services.exports.confirm_saved(export.id)


def test_spr_003_a_new_export_replaces_the_file(parent: Client):
    old = start(parent)
    response: Any = parent.get(link(old))
    new = start(parent)
    assert link(new) != link(old)
    assert len(work_files()) == 1
    # A download that is still running gets its whole file, but says nothing about the new one.
    assert b"".join(response.streaming_content)
    assert SAVED_BUTTON not in parent.get("/export").content.decode()
    assert "no longer" in confirm(parent, old).text
    missing: Any = parent.get(link(old))
    assert missing.status_code == 404
    assert "no longer" in missing.text


def test_spr_003_unknown_file(parent: Client):
    for url in ("/export/file", "/export/file?id=", "/export/file?id=../db.sqlite3"):
        assert parent.get(url).status_code == 404
        assert parent.head(url).status_code == 404
    start(parent)
    assert parent.get("/export/file?id=x").status_code == 404
    [file] = work_files()
    file.unlink()
    export = services.exports.status().export
    assert export is not None
    with pytest.raises(UnknownExport):
        services.exports.open(export.id)


def test_spr_003_head_sends_only_headers(parent: Client, monkeypatch: pytest.MonkeyPatch):
    page = start(parent)

    def fail(export_id: str) -> None:
        # The test client drops the body of a HEAD response, so only this shows a reading.
        pytest.fail("a HEAD request read the file")

    monkeypatch.setattr(services.exports, "open", fail)
    head: Any = parent.head(link(page))
    assert head.status_code == 200
    assert b"".join(head.streaming_content) == b""
    assert int(head["Content-Length"]) == work_files()[0].stat().st_size
    assert SAVED_BUTTON not in parent.get("/export").content.decode()


# What can go wrong


def test_spr_003_failed_check_offers_nothing(
    parent: Client, bank: Bank, caplog: pytest.LogCaptureFixture
):
    item = Item.objects.filter(type="INTEREST").first()
    assert item is not None
    # One haler more than the row of the cycle says; the startup check does not compare them.
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE items SET balance_delta_halers = balance_delta_halers + 1 WHERE item_id = %s",
            [item.item_id],
        )
    page = start(parent)
    assert "did not pass the check" in page.text
    assert UNCHANGED in page.text
    assert "/export/file" not in page.text
    assert work_files() == []
    [record] = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert str(item.cycle_id) in record.getMessage()
    assert "Eva" not in caplog.text
    assert AppState.objects.get().is_ready


def test_spr_003_file_must_equal_the_bank(parent: Client, monkeypatch: pytest.MonkeyPatch):
    other = FIXTURES / "valid-active-full.json"
    monkeypatch.setattr(exports_module, "write_bank", lambda bank: other.read_bytes())
    assert "did not pass the check" in start(parent).text
    assert work_files() == []


def test_spr_003_full_disk(parent: Client, monkeypatch: pytest.MonkeyPatch):
    before = bank_rows()
    with monkeypatch.context() as patch:

        def fail(path: Path, data: bytes) -> None:
            path.write_bytes(data[:10])
            raise OSError(28, "No space left on device")

        patch.setattr(exports_module, "pack", fail)
        page = start(parent)
        assert "disk" in page.text
        assert UNCHANGED in page.text
        assert START_BUTTON in page.text
        assert work_files() == []
    assert bank_rows() == before
    page = start(parent)
    assert "disk" not in page.text
    assert download(parent, page)


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (BackupTooLarge(limit=Any, maximum=1), "too large"),  # type: ignore[arg-type] - unused
        (BackupDamaged(problem="CRC"), "did not pass the check"),
        (RuntimeError(), "unexpected error"),
    ],
)
def test_spr_027_other_errors(
    parent: Client, monkeypatch: pytest.MonkeyPatch, error: Exception, text: str
):
    def fail(path: Path) -> None:
        raise error

    monkeypatch.setattr(exports_module, "read_backup", fail)
    page = start(parent)
    assert text in page.text
    assert UNCHANGED in page.text
    assert work_files() == []


def test_spr_029_nothing_to_export(client: Client, sign_in: SignIn):
    sign_in()
    page: Any = client.get("/export")
    assert "nothing to back up yet" in page.text
    assert START_BUTTON not in page.text
    # A page opened earlier.
    page = start(client)
    assert "nothing to back up yet" in page.text
    assert work_files() == []


def test_spr_029_after_activation_the_reason_is_gone(client: Client, sign_in: SignIn, request: Any):
    sign_in()
    start(client)
    request.getfixturevalue("activated_bank")
    page: Any = client.get("/export")
    assert "nothing to back up yet" not in page.text
    assert START_BUTTON in page.text


def test_dat_014_no_export_of_unverified_data(parent: Client):
    AppState.objects.update(is_ready=False)
    page: Any = parent.get("/export")
    assert "not been verified" in page.text
    assert START_BUTTON not in page.text
    page = start(parent)
    assert "not been verified" in page.text
    assert work_files() == []


# What the file holds


def test_spr_014_due_cycle_does_not_block_export(parent: Client, bank: Bank, clock: FakeClock):
    clock.advance(WEEK)
    parent.post("/unlock", {"password": PASSWORD})
    before = bank_rows()
    assert download(parent, start(parent))
    assert bank_rows() == before
    captured = services.gateway.capture_bank()
    assert captured.configuration.next_cycle.scheduled_for_utc_ms <= clock.now_utc_ms()


def test_spr_015_deposit_during_the_check(
    parent: Client, bank: Bank, hold: Callable[[], threading.Event], tmp_path: Path
):
    before = load_bank()
    release = hold()
    posted = bank.bonus(bank.savings, 500)
    release.set()
    assert current_job().wait(10)
    file = tmp_path / "backup.zip"
    file.write_bytes(download(parent, parent.get("/export")))
    exported = read_backup(file)
    assert exported == before
    assert posted.operation_id not in {operation.operation_id for operation in exported.operations}
    assert Item.objects.filter(operation_id=posted.operation_id).exists()


def test_spr_011_no_credentials_in_the_file(
    parent: Client, eva: ParentAccount, clock: FakeClock, tmp_path: Path
):
    services.accounts.create("zdenka", "Zdeňka Tajná", PASSWORD, PASSWORD)
    file = tmp_path / "backup.zip"
    file.write_bytes(download(parent, start(parent)))
    with zipfile.ZipFile(file) as archive:
        content = b"".join(archive.read(name) for name in archive.namelist()).decode()
    assert "Kapesné" in content
    secrets = [
        "zdenka",
        "Zdeňka Tajná",
        eva.display_name,
        eva.password,
        "argon2",
        parent.cookies["sessionid"].value,
        *Session.objects.values_list("session_key", flat=True),
        AppState.objects.get().token_key,
        settings.SECRET_KEY,
    ]
    assert [secret for secret in secrets if secret in content] == []


# Access and the page


def test_section_6_4_export_needs_a_fresh_password(parent: Client, clock: FakeClock):
    page = start(parent)
    clock.advance(6 * MINUTE)
    job = current_job()
    for url in ("/export", link(page)):
        refused = parent.get(url)
        assert refused.status_code == 303
        assert refused.headers["Location"].startswith("/unlock?next=/export")
        # The unlock page says nothing about a change: there was none.
        asked: Any = parent.get(refused.headers["Location"])
        assert "Enter your password to continue" in asked.text
        assert "Nothing was saved" not in asked.text
    refused = parent.post("/export", {"action": "start"}, follow=True)
    assert refused.redirect_chain == [("/unlock?next=/export", 303)]
    assert "Nothing was saved" in refused.content.decode()
    assert services.jobs.current is job
    # After a download the browser would stay on the unlock page, so the export page opens.
    unlocked = parent.post("/unlock?next=" + link(page), {"password": PASSWORD})
    assert unlocked.headers["Location"] == "/export"
    assert download(parent, page)


def test_section_6_4_export_does_not_extend_write_mode(parent: Client, clock: FakeClock):
    clock.advance(4 * MINUTE)
    page = start(parent)
    download(parent, page)
    confirm(parent, page)
    assert "11 more minutes" in parent.get("/").content.decode()


def test_section_7_6_page_reloads_while_running(
    parent: Client, hold: Callable[[], threading.Event]
):
    refresh = '<meta http-equiv="refresh" content="2;url=/export">'
    assert refresh not in parent.get("/export").content.decode()
    release = hold()
    page: Any = parent.get("/export")
    assert CHECKING in page.text
    assert refresh in page.text
    assert START_BUTTON not in page.text
    # Pressed twice: the same export goes on.
    job = current_job()
    assert parent.post("/export", {"action": "start"}).status_code == 302
    assert services.jobs.current is job
    release.set()
    assert job.wait(10)
    page = parent.get("/export")
    assert refresh not in page.text
    assert link(page)


def test_spr_003_another_job_is_running(parent: Client):
    release = threading.Event()
    services.jobs.start("import", lambda: release.wait(10))
    page: Any = parent.get("/export")
    assert "busy" in page.text
    assert 'http-equiv="refresh"' in page.text
    assert START_BUTTON not in page.text
    page = parent.post("/export", {"action": "start"})
    assert page.status_code == 200
    assert "busy" in page.text
    release.set()
    assert current_job().wait(10)
    assert START_BUTTON in parent.get("/export").content.decode()


def test_spr_003_home_links_to_the_export(client: Client, parent: Client):
    assert 'href="/export"' in client.get("/").content.decode()
    client.post("/lock")
    assert 'href="/export"' in client.get("/").content.decode()
    assert client.get("/export").status_code == 303


def test_spr_003_the_file_answers_only_to_reading(parent: Client):
    assert parent.post("/export/file").status_code == 405
    assert parent.post("/export", {"action": "other"}).status_code == 400
