"""Shape checks for the spec-question and bug issue forms (.github/ISSUE_TEMPLATE/)."""

import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[3] / ".github" / "ISSUE_TEMPLATE"


def _read(name: str) -> str:
    path = TEMPLATES / name
    assert path.is_file(), f"missing {path.name}"
    return path.read_text(encoding="utf-8")


def _field(text: str, field_id: str) -> str:
    """Return the YAML block of one body entry, found by its `id:`."""
    blocks = re.split(r"\n\s*- type:", text)
    matches = [b for b in blocks if re.search(rf"\bid: {field_id}\b", b)]
    assert len(matches) == 1, f"expected exactly one field with id {field_id!r}"
    return matches[0]


def _is_required(text: str, field_id: str) -> bool:
    return "validations: {required: true}" in _field(text, field_id)


def test_spec_question_form_applies_its_label():
    assert "labels: [spec-question]" in _read("spec-question.yaml")


def test_spec_question_form_requires_rules_ambiguity_and_readings():
    text = _read("spec-question.yaml")
    for field_id in ("rules", "ambiguous", "readings"):
        assert _is_required(text, field_id), f"{field_id} must be required"


def test_bug_form_applies_its_label():
    assert "labels: [bug]" in _read("bug.yaml")


def test_bug_form_requires_steps_expected_and_actual():
    text = _read("bug.yaml")
    for field_id in ("steps", "expected", "actual"):
        assert _is_required(text, field_id), f"{field_id} must be required"


def test_bug_form_version_and_logs_are_optional():
    text = _read("bug.yaml")
    assert not _is_required(text, "version")
    assert not _is_required(text, "logs")


def test_bug_form_warns_against_secrets_and_child_data():
    text = _read("bug.yaml").lower()
    assert "secret" in text
    assert "password" in text
    assert "child" in text


def test_both_forms_have_name_and_description():
    for name in ("spec-question.yaml", "bug.yaml"):
        text = _read(name)
        assert re.search(r"^name: \S", text, re.MULTILINE), name
        assert re.search(r"^description: \S", text, re.MULTILINE), name
