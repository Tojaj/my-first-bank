"""The Czech catalog is used, complete and compiled where it is needed (issue #148)."""

import importlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

from mfb import settings

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

check_messages = importlib.import_module("check_messages")
problems = check_messages.problems

HEADER = """msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=4; plural=(n==1 && n%1==0) ? 0 : (n>=2 && n<=4 && "
"n%1==0) ? 1 : (n%1 != 0 ) ? 2 : 3;\\n"

"""
PLURAL = """msgid "%(n)d day"
msgid_plural "%(n)d days"
msgstr[0] "%(n)d den"
msgstr[1] "%(n)d dny"
msgstr[2] "{third}"
msgstr[3] "%(n)d dní"
"""


def catalog(tmp_path: Path, entries: str) -> Path:
    path = tmp_path / "django.po"
    path.write_text(HEADER + entries, encoding="utf-8")
    return path


def test_loc_003_czech_and_english_with_english_for_everyone_else() -> None:
    assert settings.LANGUAGES == [("cs", "Čeština"), ("en", "English")]
    assert settings.LANGUAGE_CODE == "en"
    assert settings.LOCALE_PATHS == [settings.APP_DIR / "locale"]
    assert not getattr(settings, "USE_THOUSAND_SEPARATOR", False)


def test_loc_005_a_complete_catalog_passes(tmp_path: Path) -> None:
    entries = 'msgid "Cancel"\nmsgstr "Zrušit"\n\n' + PLURAL.format(third="%(n)d dne")
    assert problems(catalog(tmp_path, entries)) == []


@pytest.mark.parametrize(
    ("entries", "found"),
    [
        ('msgid "Cancel"\nmsgstr ""\n', "Cancel"),
        ('#, fuzzy\nmsgid "Cancel"\nmsgstr "Zrušit"\n', "Cancel"),
        (PLURAL.format(third=""), "%(n)d day"),
        (
            '#, python-format\nmsgid "%(n)d left"\nmsgstr "zbývá"\n\nmsgid "a"\n"b"\nmsgstr ""\n',
            "ab",
        ),
    ],
)
def test_loc_005_an_empty_or_fuzzy_translation_fails(
    tmp_path: Path, entries: str, found: str
) -> None:
    assert found in "\n".join(problems(catalog(tmp_path, entries)))


def test_loc_005_a_catalog_behind_the_code_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = catalog(tmp_path, 'msgid "Cancel"\nmsgstr "Zrušit"\n')
    before = path.read_bytes()

    def makemessages(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        path.write_bytes(before + b'\nmsgid "New"\nmsgstr ""\n')
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(check_messages, "CATALOG", path)
    monkeypatch.setattr(check_messages, "problems", lambda _: [])
    monkeypatch.setattr(check_messages.subprocess, "run", makemessages)

    assert check_messages.main() == 1
    assert "run `make messages`" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_loc_005_compiled_catalogs_are_not_committed() -> None:
    assert "*.mo" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_loc_005_make_check_and_ci_run_the_gate() -> None:
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert re.search(r"^check:.*\bmessages-check\b", makefile, re.M)
    assert re.search(r"^test:.*\$\(MO\)", makefile, re.M)
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yaml").read_text(encoding="utf-8")
    assert "make messages-check" in ci


def test_loc_005_the_gate_and_make_messages_extract_the_same_way() -> None:
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    command = " ".join(importlib.import_module("check_messages").MAKEMESSAGES)
    assert f"$(MANAGE) {command}\n" in makefile


def test_loc_005_ci_jobs_that_need_gettext_install_it() -> None:
    """The runner images come without it."""
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yaml").read_text(encoding="utf-8")
    jobs = re.split(r"^  (?=\S)", ci, flags=re.M)
    needing = [job for job in jobs if re.search(r"run: make (test|messages-check)$", job, re.M)]
    assert len(needing) == 2
    for job in needing:
        assert re.search(r"apt-get install -y gettext\n(.*\n)*.*run: make ", job)


def test_loc_005_only_the_builder_stage_has_gettext() -> None:
    dockerfile = (REPO_ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    builder, _, runtime = dockerfile.partition("AS runtime")
    assert "gettext" in builder
    assert "msgfmt" in builder
    assert "gettext" not in runtime
    assert "msgfmt" not in runtime
