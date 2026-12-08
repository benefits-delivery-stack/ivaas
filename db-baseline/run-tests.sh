#!/usr/bin/env bash
# Run the test suite against a throwaway PostgreSQL container.
#
#   scripts/run-tests.sh                        # full suite
#   scripts/run-tests.sh -k extension -x        # arguments are passed to pytest
#   PG_IMAGE=postgres:18 scripts/run-tests.sh   # another server version
#   PG_PORT=55432 scripts/run-tests.sh          # another host port
#
# Starts PostgreSQL in Docker on 127.0.0.1:$PG_PORT (default 5433), waits until it
# accepts TCP connections, runs `uv run pytest`, and removes the container on exit,
# whether the tests pass, fail or are interrupted. Exits with pytest's exit code.

set -euo pipefail

PG_IMAGE="${PG_IMAGE:-postgres:17}"
PG_CONTAINER="${PG_CONTAINER:-db-baseline-test-pg}"
PG_PASSWORD="${PG_PASSWORD:-postgres}"
PG_READY_TIMEOUT="${PG_READY_TIMEOUT:-60}"
PG_PORT="${PG_PORT:-5433}"

case "$PG_PORT" in
    '' | *[!0-9]*) echo "PG_PORT must be a port number, got '$PG_PORT'" >&2; exit 2 ;;
esac

cleanup() {
    docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
}

fail_with_logs() {
    echo "$1" >&2
    docker logs "$PG_CONTAINER" >&2 || true
    exit 1
}

trap cleanup EXIT
trap 'exit 130' INT TERM

# Remove a container left behind by an earlier run that was killed.
cleanup

echo "Starting $PG_IMAGE as $PG_CONTAINER on 127.0.0.1:$PG_PORT..."
docker run -d --name "$PG_CONTAINER" \
    -e POSTGRES_PASSWORD="$PG_PASSWORD" \
    -p "127.0.0.1:${PG_PORT}:5432" \
    "$PG_IMAGE" -c fsync=off -c synchronous_commit=off -c full_page_writes=off >/dev/null

echo "Waiting for PostgreSQL (up to ${PG_READY_TIMEOUT}s)..."
elapsed=0
until docker exec "$PG_CONTAINER" pg_isready -q -h 127.0.0.1 -U postgres; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$PG_CONTAINER" 2>/dev/null)" != "true" ]; then
        fail_with_logs "PostgreSQL container exited during startup:"
    fi
    elapsed=$((elapsed + 1))
    if [ "$elapsed" -ge "$PG_READY_TIMEOUT" ]; then
        fail_with_logs "PostgreSQL not ready after ${PG_READY_TIMEOUT}s:"
    fi
    sleep 1
done

echo "PostgreSQL ready on 127.0.0.1:$PG_PORT"

DB_BASELINE_TEST_ADMIN_DSN="postgresql://postgres:${PG_PASSWORD}@127.0.0.1:${PG_PORT}/postgres" \
    uv run pytest "$@"
