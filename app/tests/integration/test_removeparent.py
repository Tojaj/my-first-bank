"""The operator's command that removes the account of a parent (spec section 6 point 8)."""

from typing import Any

import pytest
from django.core.management import CommandError, call_command
from django.test import Client

from domain.clock import FakeClock
from persistence.accounts import ParentAccounts
from persistence.app_state import ensure_app_state
from persistence.models import AppState, ParentAccount
from tests.integration.test_models import make_configuration, make_envelope, make_profile
from tests.integration.test_parent_accounts import PASSWORD, T, everything_but_accounts

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def parents() -> None:
    accounts = ParentAccounts(FakeClock(T))
    for name in ("eva", "petr"):
        accounts.create(name, name.title(), PASSWORD, PASSWORD)


def names() -> list[str]:
    return sorted(ParentAccount.objects.values_list("sign_in_name", flat=True))


def test_section_6_8_operator_removes_a_parent(capsys: pytest.CaptureFixture[str]):
    ensure_app_state()
    make_configuration()
    make_envelope(make_profile())
    before = everything_but_accounts()
    call_command("removeparent", " PETR ")
    assert "can no longer sign in" in capsys.readouterr().out
    assert names() == ["eva"]
    assert everything_but_accounts() == before
    assert not AppState.objects.get().is_ready  # the startup check did not run


def test_section_6_8_removed_parent_is_signed_out_everywhere():
    browser = Client()
    browser.force_login(ParentAccount.objects.get(sign_in_name="petr"))
    call_command("removeparent", "petr")
    response: Any = browser.get("/settings")
    assert response["Location"] == "/sign-in?next=/settings"


def test_section_6_8_only_account_stays():
    """Without any account, the setup page would be open to whoever comes first."""
    call_command("removeparent", "petr")
    with pytest.raises(CommandError, match="only account"):
        call_command("removeparent", "eva")
    assert names() == ["eva"]


def test_section_6_8_unknown_name_lists_the_accounts():
    with pytest.raises(CommandError, match="Existing: eva, petr"):
        call_command("removeparent", "tom")
    assert names() == ["eva", "petr"]


def test_section_6_8_name_that_is_not_utf_8():
    """As the shell hands over bytes that are not UTF-8."""
    with pytest.raises(CommandError, match="not valid UTF-8"):
        call_command("removeparent", "petr\udcff")
    assert names() == ["eva", "petr"]
