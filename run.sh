#!/usr/bin/env bash
# Start Gulaman Orders on the LAN (port 5000, or $GULAMAN_PORT) with waitress.
# Secrets live outside the repo in ~/.config/gulaman/env (mode 600); first run creates them.
set -euo pipefail
cd "$(dirname "$0")"
ENV_FILE="${GULAMAN_ENV:-$HOME/.config/gulaman/env}"
PORT="${GULAMAN_PORT:-5000}"

if [[ ! -f "$ENV_FILE" ]]; then
    echo "First run: creating $ENV_FILE"
    mkdir -p "$(dirname "$ENV_FILE")"
    ask() {  # $1 = label; prints the password
        local a b
        while true; do
            read -rsp "$1 password (8+ chars): " a; echo >&2
            read -rsp "Again: " b; echo >&2
            if [[ "$a" != "$b" ]]; then echo "Didn't match, try again." >&2
            elif (( ${#a} < 8 )); then echo "Too short." >&2
            elif [[ "$a" == *"'"* ]]; then echo "Please avoid the ' character." >&2
            else printf '%s' "$a"; return; fi
        done
    }
    admin_pw=$(ask "Admin")
    viewer_pw=$(ask "Viewer")
    secret=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')
    umask 077
    printf "GULAMAN_SECRET='%s'\nGULAMAN_ADMIN_PW='%s'\nGULAMAN_VIEWER_PW='%s'\n" \
        "$secret" "$admin_pw" "$viewer_pw" > "$ENV_FILE"
    echo "Saved. To change passwords later: edit $ENV_FILE and restart."
fi

set -a; source "$ENV_FILE"; set +a
ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1 || true)
echo "Gulaman Orders: http://${ip:-<this-laptop-ip>}:${PORT}  (Ctrl+C to stop)"
exec .venv/bin/waitress-serve --listen=0.0.0.0:"$PORT" --threads=4 app:app
