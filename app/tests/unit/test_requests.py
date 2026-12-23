"""Kinds of write forms (issue #37)."""

from domain.requests import FormKind


def test_tim_018_one_form_kind_per_write_form():
    assert {str(kind) for kind in FormKind} == {
        "deposit",
        "bonus",
        "withdrawal",
        "transfer",
        "correction",
        "create_profile",
        "rename_profile",
        "create_envelope",
        "edit_envelope",
        "change_envelope_rate",
        "archive_envelope",
        "restore_envelope",
        "archive_profile",
        "restore_profile",
        "create_matching",
        "edit_matching",
        "end_matching",
        "activate",
        "change_schedule",
        "change_global_rate",
        "import_bank",
        "delete_bank",
    }
