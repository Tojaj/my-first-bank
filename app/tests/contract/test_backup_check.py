"""The fixtures of the specification against the reader and the check of a backup."""

from pathlib import Path

import pytest

from domain.backup_check import BackupCheck, check_bank
from domain.backup_json import read_bank
from domain.errors import BackupRefused, InconsistentBackup
from tests.conftest import FIXTURES


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("valid-*.json")), ids=lambda path: path.stem)
def test_dat_013_valid_fixtures(path: Path) -> None:
    check_bank(read_bank(path.read_bytes()))


@pytest.mark.parametrize(
    "path", sorted(FIXTURES.glob("invalid-*.json")), ids=lambda path: path.stem
)
def test_dat_013_invalid_fixtures(path: Path) -> None:
    with pytest.raises(BackupRefused):
        check_bank(read_bank(path.read_bytes()))


@pytest.mark.parametrize(
    ("name", "check"),
    [
        ("rate-over-period", BackupCheck.RATE),
        ("first-cycle-not-after", BackupCheck.CALENDAR),
        ("carry-mismatch", BackupCheck.CYCLE_ROW),
        ("carry-no-compounding", BackupCheck.CYCLE_ROW),
        ("bonus-no-item", BackupCheck.OPERATION),
    ],
)
def test_dat_013_fixtures_that_only_the_check_refuses(name: str, check: BackupCheck) -> None:
    bank = read_bank((FIXTURES / f"invalid-{name}.json").read_bytes())
    with pytest.raises(InconsistentBackup) as caught:
        check_bank(bank)
    assert caught.value.check is check
