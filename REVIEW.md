# gulaman review — 2026-12-18

Flask + SQLite order-booking app: admin (CRUD) and viewer (read-only), calendar + order list.
Code is small, readable, SQL is parameterised, Jinja autoescapes. Issues below, worst first.
Items marked "tested" were reproduced with Flask's test client on a copy of the DB.

## Update — 2026-12-21: moved to Vercel + Neon Postgres
See `~/sweng/decisions/0001-gulaman-hosting-vercel-neon.md` and `DEPLOY.md`. The Windows/Tailscale
setup below is superseded: login throttle now lives in Postgres (5/IP + 30/username per 15 min),
backups are `backup.py` exports (JSON) from tofu's laptop, business day = Asia/Manila.
Now public on the internet. Open: no 2FA, no audit log, backups depend on running `backup.py`.

## Status — 2026-12-18 (branch `tests-and-reqs`)
All items below are **fixed**, each covered by `tests/` (37 tests, temp DB):
#1–2 secrets required, no defaults, passwords ≥10 chars (`serve.py --setup` writes
`config.env` outside the repo, mode 600) · #3 deployment changed: runs on the brother's Windows
PC, bound to 127.0.0.1, reached only through Tailscale (`tailscale serve` = HTTPS, private
tailnet); app trusts its X-Forwarded-* headers, Secure cookies, HSTS ·
#4 calendar clamp · #5 server-side validation (real date within −5/+2 years, time, status,
0 ≤ amounts ≤ 10M, finite, down payment ≤ total + fee, length caps) · #6 `init_db()` at import ·
#7 SameSite=Lax + same-origin check on POSTs · #8 `hmac.compare_digest` + 5 failed logins per
IP per 15 min · #9 static files cacheable · #10 404 on missing delete · #11 daily backup to
`~/Backups/gulaman/` (keeps 30) · served by waitress, not the Flask dev server.
Second-pass UX fixes: line breaks kept in details/notes, phone card layout for the order list,
upcoming-first list with Past tab, customer/contact search, Today button, "+ New order this day"
prefill, AA contrast (checked), focus rings, 44px tap targets, dark mode.
Remote-use hardening: CSP (no inline JS), X-Frame-Options, nosniff, Referrer-Policy, logout is
POST; DB/config/log live in the data dir (`%APPDATA%\gulaman`), not the app folder.
Still open: Windows scripts (`windows/*.bat`) untested on real Windows; no `next=` redirect
after login; no audit log of who changed what; backups stay on the same PC (copy them off).

## Must fix before anyone else uses it
1. **Default secret key = anyone can be admin** (app.py:20). `GULAMAN_SECRET` is not set, so the
   key is `change-me-please`. Flask sessions are signed cookies; with a known key anyone can forge
   `role=admin`. Tested: forged cookie got 200 on /orders/new. Fix: refuse to start without it.
2. **Default passwords** admin123 / view123 (app.py:12-13), and it listens on 0.0.0.0:5000
   (every device on the Wi-Fi). Fix: require env vars, no fallback.
3. **Plain HTTP** — passwords and cookies cross the LAN unencrypted. OK on trusted home Wi-Fi only.

## Bugs
4. **/calendar 500s on bad input** (app.py:136-152). Tested: `month=13`, `year=0`, `year=10000`.
   Fix: clamp `1<=month<=12`, `1<=year<=9998`, else fall back to today.
5. **No server-side validation** (form_order, app.py:106). Tested: stored `order_date="garbage"`,
   `down_payment=-500`, `status="hacked"`. HTML `required`/`min` only bind honest browsers.
   Fix: parse date with `date.fromisoformat`, reject negatives/nan, `status in STATUSES`.
6. **Table only created under `__main__`** (app.py:235). Run via `flask run`/gunicorn → 500
   "no such table". Fix: call `init_db()` at import time.

## Worth doing
7. No CSRF tokens on POST (new/edit/delete). Cheap mitigation: `SESSION_COOKIE_SAMESITE="Lax"`.
8. No login rate limit; password compare not constant-time (use `hmac.compare_digest`).
9. Uncommitted diff (Cache-Control: no-store on every response) is fine — stops the back button
   showing pages after logout — but it also disables caching of style.css. Could skip `/static/`.
10. Delete of a missing id still says "Order deleted." Minor.
11. `gulaman.db` is git-ignored and not backed up anywhere — it is the only copy of the orders.

## Nice-to-have
- "+ New" from a calendar day could prefill the date (`/orders/new?date=…`).
- Login could redirect back to the page you were going to (`next=`).
