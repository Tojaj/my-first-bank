"""The pages as parents see them (issue #148)."""

import html
from typing import Any

import pytest
from django.test import Client

from persistence.models import ParentAccount
from tests.e2e.test_import import backup, upload

__all__ = ["backup"]

pytestmark = pytest.mark.usefixtures("czech")

WARNING = (
    "Tuto zálohu neprovozujte souběžně ve dvou instalacích serveru — vzniknou dvě různé "
    "historie bez sloučení. Import přepíše cíl celý. Sloučení dvou divergentních bank není "
    "podporováno."
)
CONSENT = "Rozumím, že bez zálohy data nenávratně ztratím"


def text(response: Any) -> str:
    assert response.status_code == 200
    return html.unescape(response.text)


def test_loc_003_pages_are_czech(client: Client, eva: ParentAccount):
    page = text(client.get("/sign-in", headers={"accept-language": "en"}))
    assert '<html lang="cs">' in page
    assert "Heslo" in page
    assert "Dětská Rodičovská Banka" in page
    assert "Password" not in page


@pytest.mark.django_db(transaction=True)
def test_spr_001_warning_in_czech(parent: Client, backup: bytes):
    page = text(upload(parent, backup))
    assert WARNING in page
    assert "19. července 2026" in page


@pytest.mark.django_db(transaction=True)
def test_spr_032_consent_in_czech(parent: Client):
    assert CONSENT in text(parent.get("/delete-bank"))


def test_section_5_5_help_text_follows_the_language(client: Client, db: None, settings: Any):
    assert "Alespoň 10 znaků." in text(client.get("/setup"))
    settings.LANGUAGE_CODE = "en"
    assert "At least 10 characters." in text(client.get("/setup"))
    settings.LANGUAGE_CODE = "cs"
    assert "Alespoň 10 znaků." in text(client.get("/setup"))
