#!/usr/bin/env bash
# Daily backup (run by the systemd user timer gulaman-backup.timer; safe to run by hand).
# 1. orders from the real database -> ~/Backups/gulaman/gulaman-DATE.json (backup.py keeps 30)
# 2. the code, full git history   -> ~/Backups/gulaman/code-DATE.bundle (keeps 30)
#    restore code: git clone ~/Backups/gulaman/code-DATE.bundle gulaman
# Any failure shows a desktop notification, so a broken backup is never silent.
set -uo pipefail
cd "$(dirname "$0")"
DEST="$HOME/Backups/gulaman"
fail() { notify-send -u critical "gulaman backup FAILED" "$1" 2>/dev/null; echo "backup FAILED: $1" >&2; exit 1; }
[[ -f .env.local ]] || fail "no .env.local in $(pwd)"
set -a; source .env.local; set +a
mkdir -p "$DEST" && chmod 700 "$DEST"            # customer names/phones: owner-only
out="$(.venv/bin/python backup.py --dir "$DEST" 2>&1)" || fail "data export: ${out: -300}"
git bundle create "$DEST/code-$(date +%F).bundle" --all 2>/dev/null || fail "git bundle failed"
mapfile -t old < <(ls -1t "$DEST"/code-*.bundle 2>/dev/null | tail -n +31)
[[ ${#old[@]} -gt 0 ]] && rm -- "${old[@]}"
echo "$out"; echo "code bundle: $DEST/code-$(date +%F).bundle"
