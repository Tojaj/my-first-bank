"""Requests that change data (TIM-018)."""

from enum import StrEnum


class FormKind(StrEnum):
    """Kind of a write form. A request token is valid only for the kind it was issued for."""

    DEPOSIT = "deposit"
    BONUS = "bonus"
    WITHDRAWAL = "withdrawal"
    TRANSFER = "transfer"
    CORRECTION = "correction"
    CREATE_PROFILE = "create_profile"
    RENAME_PROFILE = "rename_profile"
    CREATE_ENVELOPE = "create_envelope"
    EDIT_ENVELOPE = "edit_envelope"
    CHANGE_ENVELOPE_RATE = "change_envelope_rate"
    ARCHIVE_ENVELOPE = "archive_envelope"
    RESTORE_ENVELOPE = "restore_envelope"
    ARCHIVE_PROFILE = "archive_profile"
    RESTORE_PROFILE = "restore_profile"
    CREATE_MATCHING = "create_matching"
    EDIT_MATCHING = "edit_matching"
    END_MATCHING = "end_matching"
    ACTIVATE = "activate"
    CHANGE_SCHEDULE = "change_schedule"
    CHANGE_GLOBAL_RATE = "change_global_rate"
    IMPORT_BANK = "import_bank"
    DELETE_BANK = "delete_bank"
