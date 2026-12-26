#!/bin/sh
# Prepare the database, then run the container command. A database from a newer version, a copy
# that cannot be made or a failed migration stops the start with the error in the log; the database
# is never deleted or recreated here (SPR-031).
set -eu

python manage.py prepare_database
exec "$@"
