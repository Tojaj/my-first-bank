"""SQLite connection settings and migrations (issue #33)."""

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

pytestmark = pytest.mark.django_db


def _pragma(name: str) -> object:
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA {name}")
        return cursor.fetchone()[0]


def test_dat_016_foreign_keys_and_wal():
    assert _pragma("foreign_keys") == 1
    assert _pragma("journal_mode") == "wal"


@pytest.mark.django_db(transaction=True)
def test_dat_016_transactions_take_the_write_lock_at_start():
    with CaptureQueriesContext(connection) as queries, transaction.atomic():
        pass
    assert queries.captured_queries[0]["sql"] == "BEGIN IMMEDIATE"


def test_spr_031_no_missing_migrations():
    # Exits with status 1 (SystemExit) when a model change has no migration.
    call_command("makemigrations", check=True, dry_run=True, verbosity=0)


def test_accounts_tables_wait_for_the_m3_user_model():
    tables = set(connection.introspection.table_names())
    assert {"app_state", "request_results", "django_session"} <= tables
    assert not {t for t in tables if t.startswith(("auth_", "django_content_type"))}
