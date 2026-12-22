#!/usr/bin/env bash
# Start deploy/compose.yaml under Podman or Docker and check /healthz, the UID and the healthcheck.
# Usage: make container-smoke [CONTAINER=podman|docker] [COMPOSE="podman-compose"]
set -euo pipefail

engine=${CONTAINER:-podman}
read -r -a compose <<<"${COMPOSE:-$engine compose}"
project=mfb-smoke

cd "$(dirname "$0")/.."
env_file=$(mktemp)
printf 'MFB_SECRET_KEY=smoke-only-throwaway\nMFB_ALLOWED_HOSTS=localhost\n' >"$env_file"
export MFB_ENV_FILE=$env_file MFB_IMAGE=mfb:smoke MFB_PORT=18000 MFB_BIND=127.0.0.1

# Run from deploy/, as documented: podman-compose 1.3.0 fails with a relative -f path.
run_compose() { (cd deploy && "${compose[@]}" -p "$project" "$@"); }

cleanup() {
  run_compose down -v >/dev/null 2>&1 || true
  rm -f "$env_file"
}
trap cleanup EXIT

fail() {
  echo "container-smoke ($engine): $1"
  run_compose logs || true
  exit 1
}

run_compose up -d --build
container=$("$engine" ps -aq --filter "label=com.docker.compose.project=$project")
[ -n "$container" ] || fail "no container was started"

# Podman schedules healthchecks with systemd timers, which CI and some hosts lack,
# so run the check directly there.
healthy() {
  if [ "$engine" = podman ]; then
    "$engine" healthcheck run "$container" >/dev/null 2>&1
  else
    [ "$("$engine" inspect -f '{{.State.Health.Status}}' "$container")" = healthy ]
  fi
}

ok=0
for _ in $(seq 1 30); do
  if healthy; then
    ok=1
    break
  fi
  sleep 2
done
[ "$ok" = 1 ] || fail "container not healthy"

body=$(curl -fsS -H 'Host: localhost' "http://127.0.0.1:$MFB_PORT/healthz")
[ "$body" = ok ] || fail "/healthz returned '$body', expected 'ok'"
uid=$("$engine" exec "$container" id -u)
[ "$uid" != 0 ] || fail "process runs as root"
echo "container-smoke ($engine): ok (uid $uid)"
