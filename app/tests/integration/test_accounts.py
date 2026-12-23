"""Parent accounts: what the database itself refuses (issue #106)."""

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import PBKDF2PasswordHasher, make_password

from persistence.models import ParentAccount
from tests.integration.test_models import refused

pytestmark = pytest.mark.django_db

PASSWORD = "correct horse battery"  # noqa: S105 - test data


@pytest.fixture(scope="module")
def password_hash() -> str:
    """One valid hash for tests that need any; hashing is slow on purpose."""
    return make_password(PASSWORD)


def make_account(**fields: Any) -> ParentAccount:
    return ParentAccount.objects.create(**({"sign_in_name": "eva", "display_name": "Eva"} | fields))


def test_section_6_1_parent_account_is_the_user_model():
    assert get_user_model() is ParentAccount
    assert {field.name for field in ParentAccount._meta.get_fields()} == {
        "id",
        "sign_in_name",
        "display_name",
        "password",
        "failed_attempts",
        "locked_until_utc_ms",
    }


def test_section_6_2_only_argon2id_is_stored():
    for name in ("eva", "petr"):
        account = ParentAccount(sign_in_name=name, display_name=name)
        account.set_password(PASSWORD)
        account.save()
    hashes = list(ParentAccount.objects.values_list("password", flat=True))
    assert len(set(hashes)) == 2
    assert all(stored.startswith("argon2$argon2id$") for stored in hashes)
    assert all(PASSWORD not in stored for stored in hashes)


def test_section_6_2_database_refuses_plain_text(password_hash: str):
    hasher = PBKDF2PasswordHasher()
    pbkdf2 = hasher.encode(PASSWORD, hasher.salt(), iterations=1)
    assert pbkdf2.startswith("pbkdf2_sha256$")
    # The last one: LIKE in SQLite ignores case, the constraint must not.
    for password in ("", PASSWORD, pbkdf2, password_hash.upper()):
        with refused("parent_account_password_argon2id"):
            make_account(password=password)


def test_section_6_1_sign_in_name_is_unique(password_hash: str):
    make_account(password=password_hash)
    with refused("parent_accounts.sign_in_name"):
        make_account(password=password_hash, display_name="Another Eva")
    make_account(password=password_hash, sign_in_name="petr")  # display names may repeat


@pytest.mark.parametrize("field", ["sign_in_name", "display_name"])
def test_section_6_1_names_have_1_to_30_characters(field: str, password_hash: str):
    for name in ("", "ž" * 31):
        with refused(f"parent_account_{field}_length"):
            make_account(password=password_hash, **{field: name})
    make_account(password=password_hash, **{field: "ž" * 30})


def test_section_6_6_new_account_is_not_locked(password_hash: str):
    account = make_account(password=password_hash)
    account.refresh_from_db()
    assert (account.failed_attempts, account.locked_until_utc_ms) == (0, None)
