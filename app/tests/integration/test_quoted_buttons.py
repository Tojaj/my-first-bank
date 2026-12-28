"""The installer and the runbook name buttons as the app does, in both languages (issue #243).

A button is written as its English text with the Czech one in brackets after it.
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.docs

REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG = REPO_ROOT / "app/locale/cs/LC_MESSAGES/django.po"
CZECH_LETTER = re.compile("[áčďéěíňóřšťúůýž]", re.IGNORECASE)

# The file, how it writes a button, and the buttons that it has to quote.
QUOTING = [
    (
        "deploy/install.sh",
        r"In the app: ([^().]+?) \(([^()]+)\)\.",
        {"Back up the bank"},
    ),
    (
        "docs/runbook.md",
        r"\*\*([^*]+)\*\* \(([^()]+)\)",
        {
            "Settings",
            "Add another parent",
            "Back up the bank",
            "Restore the bank from a backup",
            "Delete the entire bank",
        },
    ),
]


def translations() -> dict[str, str]:
    """The Czech text of every English one; long ones are in the catalog on several lines."""
    joined = CATALOG.read_text(encoding="utf-8").replace('"\n"', "")
    return dict(re.findall(r'^msgid "(.+)"\nmsgstr "(.+)"$', joined, re.M))


@pytest.mark.parametrize(("name", "pattern", "expected"), QUOTING, ids=["installer", "runbook"])
def test_loc_003_quoted_buttons_are_texts_of_the_app(name: str, pattern: str, expected: set[str]):
    text = " ".join((REPO_ROOT / name).read_text(encoding="utf-8").split())
    quoted = re.findall(pattern, text)
    assert {english for english, _ in quoted} == expected
    catalog = translations()
    assert [(english, czech) for english, czech in quoted if catalog.get(english) != czech] == []
    # No button is quoted in Czech alone.
    rest = re.sub(pattern, "", text)
    assert [word for word in rest.split() if CZECH_LETTER.search(word)] == []
