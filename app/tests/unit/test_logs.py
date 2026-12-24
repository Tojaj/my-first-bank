"""What the server writes to its log (issue #149)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[2]

# In a process of its own, because pytest adds handlers that hide a missing one.
_FAILING_REQUEST = """
import django
django.setup()
from django.db import OperationalError, connection
from django.test import Client

def broken():
    raise OperationalError("disk I/O error")

connection.ensure_connection = broken
browser = Client(raise_request_exception=False)
browser.cookies["sessionid"] = "x" * 32
print(browser.get("/settings", headers={"host": "localhost"}).status_code)
"""

_LOG_AN_ERROR = """
import logging
import django
django.setup()
from django.db import OperationalError
from domain.errors import InsufficientFunds, LedgerInconsistent

def fail():
    try:
        int("Zuz" + "anka")
    except ValueError as error:
        raise {error} from error

try:
    fail()
except Exception:
    logging.getLogger("{logger}").exception("A step failed")
"""


def log_of(script: str, *, debug: str = "0") -> tuple[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MFB_")}
    env |= {
        "DJANGO_SETTINGS_MODULE": "mfb.settings",
        "MFB_SECRET_KEY": "x",
        "MFB_ALLOWED_HOSTS": "localhost",
        "MFB_DEBUG": debug,
    }
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-W", "ignore", "-c", script],
        cwd=APP_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout, result.stderr


def test_section_7_8_reason_of_a_server_error_is_in_the_log():
    status, log = log_of(_FAILING_REQUEST)
    assert status == "500\n"
    # Twice here, because Django reads the session again for the answer, and that fails too.
    assert "ERROR django.request: Internal Server Error: /settings" in log
    assert "Traceback" in log
    assert "OperationalError: disk I/O error" in log


@pytest.mark.parametrize("debug", ["0", "1"])
@pytest.mark.parametrize("logger", ["django.request", "mfb.jobs"])
def test_dat_014_log_shows_no_data_of_the_bank(logger: str, debug: str):
    error = "InsufficientFunds(available_halers=123_456, requested_halers=654_321)"
    _, log = log_of(_LOG_AN_ERROR.format(error=error, logger=logger), debug=debug)
    assert log.count("A step failed") == 1
    assert "domain.errors.InsufficientFunds\n" in log
    assert "builtins.ValueError\n" in log
    assert "in fail" in log
    # Written in another way in the script, because a traceback quotes the code.
    for data in ("123456", "654321", "Zuzanka"):
        assert data not in log


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        ("OperationalError('no such table: items')", "OperationalError: no such table: items"),
        ("OSError(28, 'No space left')", "OSError: [Errno 28] No space left"),
        ("LedgerInconsistent(cycle_id='2026-07-13')", "2026-07-13"),
    ],
)
def test_dat_014_log_shows_what_broke(error: str, shown: str):
    _, log = log_of(_LOG_AN_ERROR.format(error=error, logger="mfb.tick"))
    assert shown in log
