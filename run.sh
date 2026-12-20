#!/usr/bin/env bash
# Local development server: http://127.0.0.1:5000
# Reads DATABASE_URL + GULAMAN_* secrets from .env.local (git-ignored).
# Get it from Vercel with:  npx vercel env pull .env.local   (or write it by hand)
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -f .env.local ]]; then
    echo "No .env.local. Create it with DATABASE_URL, GULAMAN_SECRET, GULAMAN_ADMIN_PW, GULAMAN_VIEWER_PW." >&2
    exit 1
fi
set -a; source .env.local; set +a
exec .venv/bin/flask --app app run --host 127.0.0.1 --port "${GULAMAN_PORT:-5000}"
