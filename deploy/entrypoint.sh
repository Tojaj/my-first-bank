#!/bin/sh
# Apply migrations, then run the container command. A failed migration stops the start with the
# error in the log; the database is never deleted or recreated here (SPR-031).
set -eu

python manage.py migrate --noinput
exec "$@"
