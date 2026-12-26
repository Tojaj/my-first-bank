"""Make the database ready for this version of the app, or refuse the start (SPR-031).

`deploy/entrypoint.sh` runs it before the server. It ends with 0 only if the database is ready.
"""

import logging
import sqlite3
from typing import Any

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

from domain.clock import SystemClock
from persistence.snapshots import keep_latest_update_copies, take_update_copy

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Copy the database if this version of the app changes its tables, then migrate it."
    # `migrate` runs its own.
    requires_system_checks = ()

    def handle(self, *args: Any, verbosity: int, **options: Any) -> None:
        # Read directly, because the loader adds to its own list what a squashed one replaces.
        applied = set(MigrationRecorder(connection).applied_migrations())
        executor = MigrationExecutor(connection)
        _refuse_unknown(executor, applied)
        if applied and executor.migration_plan(executor.loader.graph.leaf_nodes()):
            self._copy(applied)
        call_command("migrate", interactive=False, verbosity=verbosity, skip_checks=False)
        # Also without a new copy: the last start may have died before it came to this.
        if settings.SNAPSHOT_DIR.exists():
            try:
                keep_latest_update_copies(settings.SNAPSHOT_DIR)
            except OSError:
                logger.exception("Could not delete old copies of the database")

    def _copy(self, applied: set[tuple[str, str]]) -> None:
        # The numbers at the start of the names give their order.
        last = max((name for app, name in applied if app == "persistence"), default="zero")
        try:
            path = take_update_copy(settings.SNAPSHOT_DIR, last, SystemClock().now_utc_ms())
        except (OSError, sqlite3.Error) as error:
            raise CommandError(
                "The database could not be copied before the update, so nothing was changed: "
                f"{error}"
            ) from error
        self.stdout.write(f"The database from before the update is in {path}")


def _refuse_unknown(executor: MigrationExecutor, applied: set[tuple[str, str]]) -> None:
    loader = executor.loader
    known = set(loader.disk_migrations)
    for migration in loader.disk_migrations.values():
        known.update(migration.replaces)
    apps = loader.migrated_apps | loader.unmigrated_apps
    unknown = sorted(f"{app}.{name}" for app, name in applied - known if app in apps)
    if unknown:
        raise CommandError(
            f"This version of the app does not know these changes of the database: "
            f"{', '.join(unknown)}. A newer version made them. Nothing was changed. Start that "
            "version again, or put back a copy of the database from before the update."
        )
