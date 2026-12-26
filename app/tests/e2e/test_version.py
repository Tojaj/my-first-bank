"""The version on the pages (issue #202)."""

from typing import Any

import pytest
from django.test import Client

from mfb import version
from tests.e2e.conftest import SignIn

COMMIT = "3f2a9c1b7d04"


@pytest.fixture
def released(monkeypatch: pytest.MonkeyPatch) -> str:
    """A server built from a commit. Returns what names that build."""
    monkeypatch.setattr(version, "COMMIT", COMMIT)
    return f"{version.VERSION} ({COMMIT})"


@pytest.mark.parametrize("write_mode", [True, False])
def test_settings_show_the_version(
    client: Client, sign_in: SignIn, released: str, write_mode: bool
):
    sign_in()
    if not write_mode:
        client.post("/lock")
    page: Any = client.get("/settings")
    assert f"Version {released}" in page.text
    # The very last thing of the page.
    assert page.text.index(f"Version {released}") > page.text.rindex("</section>")


def test_settings_show_a_local_build(client: Client, sign_in: SignIn):
    sign_in()
    page: Any = client.get("/settings")
    assert f"Version {version.VERSION} (local build)" in page.text


@pytest.mark.usefixtures("czech")
def test_settings_show_the_version_in_czech(
    client: Client, sign_in: SignIn, released: str, monkeypatch: pytest.MonkeyPatch
):
    sign_in()
    page: Any = client.get("/settings")
    assert f"Verze {released}" in page.text
    monkeypatch.setattr(version, "COMMIT", "")
    page = client.get("/settings")
    assert f"Verze {version.VERSION} (místní sestavení)" in page.text


@pytest.mark.parametrize("url", ["/sign-in", "/setup", "/healthz", "/settings"])
@pytest.mark.parametrize("account", [True, False])
def test_version_is_not_shown_without_a_session(
    client: Client, released: str, url: str, account: bool, request: pytest.FixtureRequest
):
    request.getfixturevalue("eva" if account else "db")
    answer: Any = client.get(url, follow=True)
    for text in (version.VERSION + " (", COMMIT, "Version "):
        assert text not in answer.text
        assert all(text not in value for value in answer.headers.values())
