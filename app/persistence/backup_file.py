"""Reading a backup file with every check (SPR-003, DAT-013 point 7)."""

from pathlib import Path

from domain.backup import BankData
from domain.backup_check import check_bank
from domain.backup_json import read_bank
from persistence.backup_zip import unpack


def read_backup(path: Path) -> BankData:
    """Return the bank in the file, or raise a `BackupRefused`.

    An export and an import both use this function, so that every exported file can be imported.
    """
    bank = read_bank(unpack(path))
    check_bank(bank)
    return bank
