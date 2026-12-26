#!/bin/sh
# Write a consistent copy of the database to standard output, also while the app writes:
#   podman compose exec -T web /srv/backup.sh > mfb.sqlite3
# Only the database goes to standard output, everything else to standard error. A failure ends
# with a code other than 0 and writes nothing. The database is not changed (SPR-011 point 6).
set -eu
umask 077

# Not in /data: a copy left there would survive "Delete the whole bank" (SPR-032).
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT PIPE TERM

python -I - "$work/copy.sqlite3" >&2 <<'PYTHON'
import os
import sqlite3
import sys
from pathlib import Path

copy = sys.argv[1]
try:
    # mode=rw: a missing database is an error, not a new empty file.
    uri = Path(os.environ["MFB_DB_PATH"]).absolute().as_uri() + "?mode=rw"
    # As long as the app waits for a lock.
    source = sqlite3.connect(uri, uri=True, timeout=120)
    source.execute("VACUUM INTO ?", (copy,))
    source.close()
    result = sqlite3.connect(copy).execute("PRAGMA integrity_check").fetchall()
    if result != [("ok",)]:
        sys.exit("backup failed: the copy is damaged: " + "; ".join(row[0] for row in result))
except sqlite3.Error as error:
    sys.exit(f"backup failed: {error}")
PYTHON

cat "$work/copy.sqlite3"
