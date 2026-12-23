#!/usr/bin/env bash
# Starts gulaman for the browser tests: a fresh throwaway Postgres (never Neon) + flask on $E2E_PORT.
# Test-only secrets below; they exist only for this throwaway run.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${E2E_PORT:-5055}"
D="$(mktemp -d -t gulaman-e2e.XXXXXX)"
cleanup() { kill "${APP:-}" 2>/dev/null || true; pg_ctl -D "$D/data" -m fast stop >/dev/null 2>&1 || true; rm -rf "$D" "e2e/.db-$PORT"; }
trap cleanup EXIT INT TERM
initdb -D "$D/data" -U test --auth=trust -E UTF8 >/dev/null
pg_ctl -D "$D/data" -w -l "$D/log" -o "-k $D -p 54331 -c listen_addresses=''" start >/dev/null
echo "$D" > "e2e/.db-$PORT"          # lets the tests tidy up, see sql() in helpers.ts
export DATABASE_URL="postgresql://test@/postgres?host=$D&port=54331"
export GULAMAN_SECRET="e2e-only-secret-0123456789abcdef0123456789abcdef"
export GULAMAN_ADMIN_PW="e2e-admin-pass" GULAMAN_VIEWER_PW="e2e-viewer-pass"
.venv/bin/flask --app app run --host 127.0.0.1 --port "$PORT" &
APP=$!
wait "$APP"
