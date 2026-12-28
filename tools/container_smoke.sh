#!/usr/bin/env bash
# Start deploy/compose.yaml under Podman or Docker and check /healthz, the UID, the
# healthcheck, the migrated database, the locks of the container, a restart and a new container on
# the same volume, and the copy of the database that backup.sh writes.
# It builds the image; with MFB_SMOKE_IMAGE set it runs that image and builds nothing.
# Usage: make container-smoke [CONTAINER=podman|docker] [COMPOSE="podman-compose"]
set -euo pipefail

engine=${CONTAINER:-podman}
read -r -a compose <<<"${COMPOSE:-$engine compose}"
project=mfb-smoke

cd "$(dirname "$0")/.."
env_file=$(mktemp)
copy=$(mktemp)
printf 'MFB_SECRET_KEY=smoke-only-throwaway\n' >"$env_file"
# A volume of its own: "down -v" below must never delete the real bank.
export MFB_ENV_FILE=$env_file MFB_VOLUME=mfb-smoke-data MFB_PORT=18000 MFB_BIND=127.0.0.1

files=(-f compose.yaml)
build=()
if [ -n "${MFB_SMOKE_IMAGE:-}" ]; then
  export MFB_IMAGE=$MFB_SMOKE_IMAGE
else
  export MFB_IMAGE=mfb:smoke
  files+=(-f compose.build.yaml)
  build=(--build)
fi

# Run from deploy/, as documented: podman-compose 1.3.0 fails with a relative -f path.
# --env-file keeps deploy/.env out: podman-compose 1.0.6 lets it override the environment.
run_compose() {
  (cd deploy && "${compose[@]}" -p "$project" --env-file "$env_file" "${files[@]}" "$@")
}

cleanup() {
  run_compose down -v >/dev/null 2>&1 || true
  rm -f "$env_file" "$copy"
}
trap cleanup EXIT

fail() {
  echo "container-smoke ($engine): $1"
  run_compose logs || true
  exit 1
}

start() {
  run_compose up -d "$@"
  container=$("$engine" ps -aq --filter "label=com.docker.compose.project=$project")
  [ -n "$container" ] || fail "no container was started"
}

# The guarded form of "${build[@]}" also works when it is empty in bash before 4.4.
start ${build[@]+"${build[@]}"}

# Podman schedules healthchecks with systemd timers, which CI and some hosts lack,
# so run the check directly there.
healthy() {
  if [ "$engine" = podman ]; then
    "$engine" healthcheck run "$container" >/dev/null 2>&1
  else
    [ "$("$engine" inspect -f '{{.State.Health.Status}}' "$container")" = healthy ]
  fi
}

wait_healthy() {
  for _ in $(seq 1 30); do
    if healthy; then
      return 0
    fi
    sleep 2
  done
  fail "container not healthy $1"
}

# Fails when the entrypoint did not migrate /data/db.sqlite3.
# mode=rw: never create the file by checking it.
has_app_state() {
  "$engine" exec "$container" python -c "import sqlite3; sqlite3.connect('file:/data/db.sqlite3?mode=rw', uri=True).execute('SELECT * FROM app_state')"
}

wait_healthy "after the first start"

# Error reports need the build. Only the start of the server writes this line.
logs=$(run_compose logs 2>&1)
[[ "$logs" =~ "My First Bank "[0-9.]+" ("[^\)]+") starts" ]] ||
  fail "the log does not name the version"
# An error in the log of a healthy server would mislead whoever reads it.
[[ "$logs" != *"[ERROR]"* ]] || fail "the server logs an error at its start"

body=$(curl -fsS "http://127.0.0.1:$MFB_PORT/healthz")
[ "$body" = ok ] || fail "/healthz returned '$body', expected 'ok'"
# The fresh database has no account, so this is the setup page. Czech needs the compiled catalog.
setup_page() {
  curl -fsS -H 'Host: localhost' -H "Accept-Language: $1" "http://127.0.0.1:$MFB_PORT/setup"
}
page=$(setup_page cs)
[[ "$page" == *'Vytvoření prvního rodičovského účtu'* ]] || fail "/setup is not in Czech"
page=$(setup_page en)
[[ "$page" == *'Create the first parent account'* ]] || fail "/setup is not in English"
# Static files need collectstatic in the image; the compressed copy proves that it ran.
encoding=$(curl -fsS -o /dev/null -w '%header{content-encoding}' -H 'Host: localhost' -H 'Accept-Encoding: gzip' "http://127.0.0.1:$MFB_PORT/static/web/app.css") ||
  fail "/static/web/app.css is missing"
[ "$encoding" = gzip ] || fail "/static/web/app.css is not compressed"
uid=$("$engine" exec "$container" id -u)
[ "$uid" != 0 ] || fail "process runs as root"
has_app_state || fail "/data/db.sqlite3 has no app_state table"
# Whoever breaks into the app gets no rights and can write only to the volume and /tmp.
"$engine" exec -i "$container" python - <<'PYTHON' || fail "the container is not locked down"
import os, sys, tempfile
from pathlib import Path

problems = []
# PID 1 is the server. An exec has the same limits, but only PID 1 proves it for the server.
status = dict(line.split(":\t", 1) for line in Path("/proc/1/status").read_text().splitlines())
for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
    if int(status[name], 16):
        problems.append(f"the server has capabilities: {name} {status[name]}")
if status["NoNewPrivs"] != "1":
    problems.append("the server may gain new privileges")

mounts = {}
for line in Path("/proc/mounts").read_text().splitlines():
    _, path, kind, options, *_ = line.split()
    mounts[path] = (kind, options.split(","))
if "ro" not in mounts["/"][1]:
    problems.append("the root file system is not read-only")
kind, options = mounts.get("/tmp", ("nothing", []))
if kind != "tmpfs" or "noexec" not in options or not any(o.startswith("size=") for o in options):
    problems.append("/tmp is not a tmpfs with noexec and a size limit")

def writable(directory):
    try:
        with tempfile.TemporaryFile(dir=directory):
            return True
    except OSError:
        return False

for directory in ("/data", "/tmp"):
    if not writable(directory):
        problems.append(f"{directory} is not writable")
# Every directory, because the engines add mounts of their own, such as /dev/shm. In /proc and
# /sys no files can be made, and /dev/mqueue takes only message queues.
for directory, names, _ in os.walk("/"):
    names[:] = [
        name for name in names
        if os.path.join(directory, name) not in ("/data", "/tmp", "/proc", "/sys", "/dev/mqueue")
    ]
    if writable(directory):
        problems.append(f"{directory} is writable")

print(*problems, sep="\n", file=sys.stderr)
sys.exit(bool(problems))
PYTHON
"$engine" exec "$container" python -c "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Prague')" ||
  fail "the image has no time zone database"
# Argon2 is a native library; hashing proves that it loads on this architecture.
"$engine" exec "$container" env DJANGO_SETTINGS_MODULE=mfb.settings python -c "from django.contrib.auth.hashers import make_password; assert make_password('smoke-only').startswith('argon2\$argon2id\$')" ||
  fail "the image cannot hash a password with Argon2id"

# Leave a mark in the database to prove that the restart keeps it.
"$engine" exec "$container" python -c "import sqlite3; db = sqlite3.connect('/data/db.sqlite3'); db.execute('CREATE TABLE smoke_mark (x)'); db.commit()"
"$engine" restart "$container" >/dev/null
wait_healthy "after a restart"
has_app_state || fail "app_state is gone after a restart"
has_mark() {
  "$engine" exec "$container" python -c "import sqlite3; sqlite3.connect('file:/data/db.sqlite3?mode=rw', uri=True).execute('SELECT * FROM smoke_mark')"
}
has_mark || fail "the restart did not keep the database"
# An update removes the container and makes a new one; the volume must stay.
run_compose down
start
wait_healthy "after down and up"
has_mark || fail "down and up did not keep the database"
# The command of README.md: only the database may reach standard output, also through compose.
run_compose exec -T web /srv/backup.sh >"$copy" || fail "backup.sh failed"
python3 -I - "$copy" <<'PYTHON' || fail "the output of backup.sh is not the database"
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
db.execute("SELECT * FROM smoke_mark")
PYTHON
echo "container-smoke ($engine): ok (uid $uid)"
