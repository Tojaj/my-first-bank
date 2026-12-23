"""The complete-catalog gate (LOC-005): run by `make messages-check`.

Fails if `makemessages` would change the catalog, `msgfmt --check` fails, or a translation is
empty or fuzzy. Needs GNU gettext.
"""

import re
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "app"
CATALOG = APP_DIR / "locale/cs/LC_MESSAGES/django.po"
# Also in the Makefile's `messages` target (test_translations.py keeps them equal).
MAKEMESSAGES = [
    "makemessages",
    "--locale=cs",
    "--no-location",
    "--no-obsolete",
    "--ignore=tests",
    "--ignore=mutants",
    "--ignore=var",
]


def _run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - fixed tools


def _output(*command: str) -> str:
    result = _run(*command)
    result.check_returncode()
    return result.stdout


def _empty(catalog: Path) -> list[str]:
    """Entries with an empty translation, of any plural form (`msgattrib` sees only the first)."""
    # One string per line, unless it has line breaks; then an empty "" is followed by more lines.
    entries = _output("msgcat", "--no-wrap", str(catalog)).split("\n\n")
    return [e.strip() for e in entries if re.search(r'^msgstr(\[\d\])? ""$(?!\n")', e, re.M)]


def problems(catalog: Path) -> list[str]:
    """What is wrong with the translations in this catalog."""
    found = []
    check = _run("msgfmt", "--check", "--output-file=/dev/null", str(catalog))
    if check.returncode:
        found.append(f"msgfmt --check failed:\n{check.stderr.strip()}")
    if empty := _empty(catalog):
        found.append("untranslated entries:\n" + "\n\n".join(empty))
    fuzzy = _output("msgattrib", "--only-fuzzy", "--no-obsolete", "--no-wrap", str(catalog))
    # Without the header entry; nothing at all is printed if there is no fuzzy entry.
    if entries := fuzzy.partition("\n\n")[2].strip():
        found.append(f"fuzzy entries:\n{entries}")
    return found


def outdated(catalog: Path) -> bool:
    """Whether `makemessages` changes the catalog; the file is left as it was."""
    before = catalog.read_bytes()
    try:
        result = subprocess.run(  # noqa: S603 - fixed command
            [sys.executable, "manage.py", *MAKEMESSAGES], cwd=APP_DIR, check=False
        )
        result.check_returncode()
        return catalog.read_bytes() != before
    finally:
        catalog.write_bytes(before)


def main() -> int:
    found = problems(CATALOG)
    if outdated(CATALOG):
        found.append("The catalog does not match the texts in the code: run `make messages`.")
    for problem in found:
        print(problem, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
