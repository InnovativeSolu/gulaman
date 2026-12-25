"""Gulaman order-booking — internal Flask app (admin; viewer reads and moves orders forward)."""
import calendar
import contextlib
import datetime
import hashlib
import hmac
import math
import os
import re
import secrets
import sys
from decimal import Decimal
from functools import cache, wraps
from itertools import zip_longest
from typing import NamedTuple
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import psycopg
from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from psycopg.rows import dict_row
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
# Business day follows the shop's clock, not the server's (Vercel runs on UTC).
TZ = ZoneInfo(os.environ.get("GULAMAN_TZ", "Asia/Manila"))

def local_now():
    return datetime.datetime.now(TZ)

def local_today():
    return local_now().date()

def now_text():
    """The time of a change, as saved."""
    return local_now().strftime("%Y-%m-%dT%H:%M")

# Postgres (Neon in production). Use Neon's *pooled* connection string on Vercel.
DATABASE_URL = os.environ.get("DATABASE_URL", "")
if not DATABASE_URL.startswith(("postgres://", "postgresql://")):
    sys.exit("gulaman: set DATABASE_URL to a postgresql:// connection string.")

# Secrets come only from the environment (Vercel project settings, or .env.local via run.sh). No fallbacks:
# a default key lets anyone forge an admin session.
def _required(name, min_len):
    v = os.environ.get(name, "")
    if len(v) < min_len or v in ("admin123", "view123", "change-me-please"):
        sys.exit(f"gulaman: set {name} (at least {min_len} characters, not a default). "
                 "Set it in Vercel > Settings > Environment Variables (or .env.local).")
    return v

SECRET_KEY = _required("GULAMAN_SECRET", 32)
# The two shared logins. Everyone else has a row in accounts, made by an admin on the Accounts page.
USERS = {
    "admin":  {"pw": _required("GULAMAN_ADMIN_PW", 10),  "role": "admin"},
    "viewer": {"pw": _required("GULAMAN_VIEWER_PW", 10), "role": "viewer"},
}

# Stored in each session: changing a password changes it, which ends that user's old logins.
# Keyed with the secret because session contents are readable by the browser.
def _pw_mark(pw):
    return hmac.new(SECRET_KEY.encode(), pw.encode(), "sha256").hexdigest()[:32]

for _u in USERS.values():
    _u["mark"] = _pw_mark(_u["pw"])

# On Vercel (VERCEL=1, set by the platform) HTTPS ends at Vercel's edge, which overwrites
# X-Forwarded-For/-Proto, so trusting one proxy hop is safe. Cookies become Secure.
BEHIND_PROXY = os.environ.get("VERCEL") == "1" or os.environ.get("GULAMAN_PROXY") == "1"

# Static files live in public/static so Vercel can serve them from its CDN.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")
app.secret_key = SECRET_KEY
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SECURE=BEHIND_PROXY)
if BEHIND_PROXY:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
STATUSES = ["pending", "confirmed", "delivered", "cancelled"]
CANCELLED = "cancelled"
# What the pages call a status, where that is not the stored word.
STATUS_NAMES = {"confirmed": "processing"}
NEXT_STATUS = {"pending": "confirmed", "confirmed": "delivered"}    # the only steps a viewer may take

@app.before_request
def _same_origin_posts():
    # CSRF defence on top of SameSite: refuse POSTs sent from another site.
    if request.method == "POST":
        # If a proxy rewrote Host to loopback we can't compare; SameSite=Lax still applies.
        origin = request.headers.get("Origin")
        host_rewritten = BEHIND_PROXY and request.host.rsplit(":", 1)[0] in LOOPBACK
        if origin and not host_rewritten and urlparse(origin).netloc != request.host:
            abort(403)

@app.before_request
def _no_null_bytes():
    # Postgres text can't hold them (it raises, so a 500) and no real input contains them.
    if any("\0" in v for d in (request.args, request.form) for _, v in d.items(multi=True)):
        abort(400)

CSP = ("default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
       "form-action 'self'; base-uri 'none'; object-src 'none'")

@app.after_request
def _headers(resp):
    # Pages: never cached (back button after logout). Static files may be cached.
    if not request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    if request.is_secure:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    # Forms sent by app.js: a script can't see where a redirect goes, so name the page in a header.
    if "X-Form" in request.headers and "Location" in resp.headers:
        resp.headers["X-Location"] = resp.headers.pop("Location")
        resp.status_code = 204
        resp.set_data(b"")
    return resp

# ---------- db ----------
ERRORS = {403: ("Not allowed", "Your login is not allowed to do this."),
          404: ("Not found", "This page does not exist. If it was an order, it may have been deleted.")}

@app.errorhandler(HTTPException)
def error_page(e):
    """Errors as a normal page with the menu. Uses no database: that may be what failed."""
    if e.code is None or e.code < 400:
        return e
    title, text = ERRORS.get(e.code) or (
        ("Something went wrong", "Please try again in a moment. If you were saving, check first whether it was saved.")
        if e.code >= 500 else ("Something is wrong with this request", "Go back and try again."))
    keep = [(k, v) for k, v in e.get_headers() if k.lower() != "content-type"]       # e.g. Allow
    return render_template("error.html", title=title, text=text), e.code, keep

def connect():
    # prepare_threshold=None: Neon's pooler (PgBouncer, transaction mode) can't keep
    # prepared statements between transactions.
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, prepare_threshold=None,
                           connect_timeout=10)

def db():
    if "db" not in g:
        g.db = connect()
    return g.db

@app.teardown_appcontext
def close_db(exc):
    d = g.pop("db", None)
    if d is not None:
        d.close()   # uncommitted work is rolled back

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_name TEXT NOT NULL,
    contact       TEXT,
    order_date    TEXT NOT NULL,          -- ISO YYYY-MM-DD (calendar matches on prefix)
    order_time    TEXT,
    items         TEXT NOT NULL,          -- summary of order_items; free text on orders from before products
    total         NUMERIC(12,2) DEFAULT 0, -- full price of the products (shown as "Price")
    delivery_fee  NUMERIC(12,2) DEFAULT 0,
    down_payment  NUMERIC(12,2) DEFAULT 0,
    note          TEXT,
    status        TEXT DEFAULT 'pending',
    created_at    TEXT
);
-- ALTER before the indexes: the other way round, a start and an edit can each wait for the other (deadlock).
ALTER TABLE orders ADD COLUMN IF NOT EXISTS address TEXT,
                   ADD COLUMN IF NOT EXISTS form_id TEXT,      -- one-time code of the "New order" form
                   ADD COLUMN IF NOT EXISTS deleted_at TEXT,   -- set = deleted, before orders were cancelled instead: only admins see it
                   ADD COLUMN IF NOT EXISTS discount NUMERIC(12,2) DEFAULT 0,   -- special discount in pesos, for the whole order
                   ADD COLUMN IF NOT EXISTS cancel_reason TEXT;                 -- only on a cancelled order; the note stays as it was
CREATE INDEX IF NOT EXISTS orders_date_idx ON orders (order_date);
CREATE UNIQUE INDEX IF NOT EXISTS orders_form_id_idx ON orders (form_id);
CREATE TABLE IF NOT EXISTS products (
    id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name   TEXT NOT NULL,
    price  NUMERIC(12,2) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE     -- not used any more: every product can be ordered
);
ALTER TABLE products ADD COLUMN IF NOT EXISTS deleted_at TEXT,   -- as in orders; the row stays, old orders point here
                     ADD COLUMN IF NOT EXISTS cost NUMERIC(12,2);   -- what one costs to make or buy; empty = not known yet
CREATE UNIQUE INDEX IF NOT EXISTS products_name_idx ON products (lower(name));
CREATE TABLE IF NOT EXISTS order_items (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id     BIGINT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    product_id   BIGINT NOT NULL REFERENCES products (id),
    product_name TEXT NOT NULL,              -- name and price as sold: later product edits
    unit_price   NUMERIC(12,2) NOT NULL,     -- must not change past orders
    qty          INTEGER NOT NULL
);
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS unit_cost NUMERIC(12,2);   -- cost when ordered, for the net; empty = not known yet
CREATE INDEX IF NOT EXISTS order_items_order_idx ON order_items (order_id);
CREATE TABLE IF NOT EXISTS accounts (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username   TEXT NOT NULL UNIQUE,         -- always lower case; never "admin" or "viewer" (see USERS)
    role       TEXT NOT NULL,
    pw_hash    TEXT NOT NULL,
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    mark       TEXT NOT NULL,                -- random, stored in each session: a new one ends this account's logins
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS activity (        -- the audit log: the app only ever adds to it
    id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at      TEXT NOT NULL,
    who     TEXT NOT NULL,
    action  TEXT NOT NULL,
    kind    TEXT NOT NULL,                   -- order, product or account
    ref     BIGINT NOT NULL,                 -- its id
    name    TEXT NOT NULL,                   -- customer, product or username at that time
    changes TEXT NOT NULL                    -- one line per field
);
CREATE INDEX IF NOT EXISTS activity_ref_idx ON activity (kind, ref);
CREATE TABLE IF NOT EXISTS logins (          -- one row per login, so logging out really ends it, also for a copied cookie
    sid      TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS login_failures (
    id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ip       TEXT NOT NULL,
    username TEXT NOT NULL,
    at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS login_failures_at_idx ON login_failures (at);
"""

def init_db():
    version = hashlib.sha256(SCHEMA.encode()).hexdigest()
    with connect() as con:          # commits on success
        # One cold start at a time: parallel ones would race to create the same table.
        con.execute("SELECT pg_advisory_xact_lock(4852)")
        # Only once per version: ALTER TABLE locks the tables even when there is nothing to add,
        # which could deadlock with an order being saved.
        con.execute("CREATE TABLE IF NOT EXISTS schema_done (version TEXT PRIMARY KEY)")
        if not con.execute("SELECT 1 FROM schema_done WHERE version = %s", (version,)).fetchone():
            con.execute(SCHEMA)
            con.execute("INSERT INTO schema_done VALUES (%s)", (version,))

init_db()   # once per cold start

# ---------- auth ----------
def find_account(username):
    """The shared login or the account with this name, unless it is turned off."""
    return USERS.get(username) or db().execute(
        "SELECT * FROM accounts WHERE username = %s AND active", (username,)).fetchone()

@app.before_request
def _drop_old_sessions():
    """Checked on every request, so a new password, turning an account off or logging out works at once."""
    if "user" in session and request.endpoint != "static":
        acct = find_account(session["user"])
        if (not acct or (session.get("mark"), session.get("role")) != (acct["mark"], acct["role"]) or not db().execute(
                "SELECT 1 FROM logins WHERE sid = %s AND username = %s", (session.get("sid"), session["user"])).fetchone()):
            session.clear()
            flash("Your login has ended. Please log in again. If that does not work, ask an admin: "
                  "your password may have been changed, or your account turned off.", "bad")

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if "user" not in session:
            return redirect(url_for("login"))
        return f(*a, **k)
    return w

def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        if session.get("role") != "admin":
            abort(403)
        return f(*a, **k)
    return w

@cache
def _no_hash():
    return generate_password_hash(secrets.token_hex(16))

def password_ok(acct, pw):
    """An unknown name takes as long as a wrong password, so the time does not tell which names exist."""
    if acct and "pw" in acct:
        return hmac.compare_digest(pw.encode(), acct["pw"].encode())
    return check_password_hash(acct["pw_hash"] if acct else _no_hash(), pw) and acct is not None

# Login throttle, stored in the DB because serverless instances share no memory:
# 5 failures per username and IP (so one person's typos don't lock out others on the same connection),
# 30 per IP over all usernames, and 30 per username from all IPs (slows distributed guessing;
# under such an attack the real user is locked out too, for at most 15 minutes).
MAX_FAILS_BOTH, MAX_FAILS_IP, MAX_FAILS_USER, WINDOW_MIN = 5, 30, 30, 15

def _begin_attempt(ip, username):
    """Record this attempt *before* counting, so parallel requests see each other.
    Committed rows are visible to every later count, so at most MAX_FAILS_BOTH of any
    burst get through. Returns (attempt id, allowed)."""
    con = db()
    aid = con.execute("INSERT INTO login_failures (ip, username) VALUES (%s, %s) RETURNING id",
                      (ip, username)).fetchone()["id"]
    con.commit()
    r = con.execute(
        "SELECT count(*) FILTER (WHERE ip = %s) AS by_ip, "
        "       count(*) FILTER (WHERE username = %s) AS by_user, "
        "       count(*) FILTER (WHERE ip = %s AND username = %s) AS by_both "
        "FROM login_failures WHERE at > now() - make_interval(mins => %s)",
        (ip, username, ip, username, WINDOW_MIN)).fetchone()
    return aid, (r["by_both"] <= MAX_FAILS_BOTH and r["by_ip"] <= MAX_FAILS_IP and r["by_user"] <= MAX_FAILS_USER)

def _end_attempt(aid, failed):
    """A failed attempt keeps its row; a success or a blocked request removes it
    (blocked ones would otherwise let a flood grow the table and extend the lockout)."""
    con = db()
    if not failed:
        con.execute("DELETE FROM login_failures WHERE id = %s", (aid,))
    con.execute("DELETE FROM login_failures WHERE at < now() - interval '1 day'")
    con.commit()

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr or "?"
        u = request.form.get("username", "").strip().lower()[:50]
        aid, allowed = _begin_attempt(ip, u)
        if not allowed:
            _end_attempt(aid, failed=False)
            flash("Too many failed logins. Try again in 15 minutes.", "login")
            return render_template("login.html"), 429
        p = request.form.get("password", "")
        acct = find_account(u)
        if password_ok(acct, p):
            _end_attempt(aid, failed=False)
            sid = secrets.token_hex(16)
            db().execute("INSERT INTO logins (sid, username) VALUES (%s, %s)", (sid, u))
            db().execute("DELETE FROM logins WHERE at < now() - interval '1 year'")
            db().commit()
            session.clear()
            session["sid"] = sid
            session["user"] = u
            session["role"] = acct["role"]
            session["mark"] = acct["mark"]
            return redirect(url_for("calendar_view"))
        _end_attempt(aid, failed=True)
        flash("Wrong username or password.", "login")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    if "sid" in session:
        db().execute("DELETE FROM logins WHERE sid = %s", (session["sid"],))
        db().commit()
    session.clear()
    return redirect(url_for("login"))

# ---------- activity log ----------
def log(action, kind, ref, name, changes=()):
    """Notes who did what. Call it before the commit of the change itself, so there is never one without the other."""
    db().execute("INSERT INTO activity (at, who, action, kind, ref, name, changes) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                 (now_text(), session["user"], action, kind, ref, name, "\n".join(changes)))

def differences(old, new, fields):
    """[(label, before, after)] of the fields that differ, as text. fields = [(key, label, how to show it)].
    Empty, missing and 0 are the same."""
    def text(show, v):
        return " / ".join(show(v).splitlines())       # one line per field in the log
    def value(v):
        return v.replace("\r\n", "\n") if isinstance(v, str) else v or ""     # older versions stored both kinds
    return [(label, text(show, old.get(k)), text(show, new.get(k))) for k, label, show in fields
            if value(old.get(k)) != value(new.get(k))]

def plain(v):
    return str(v or "")

def before_after(old, new, fields):
    return [f"{label}: {was or 'empty'} → {now or 'empty'}" for label, was, now in differences(old, new, fields)]

def filled_in(new, fields):
    return [f"{label}: {now}" for label, _, now in differences({}, new, fields)]

@app.route("/activity")
@login_required
@admin_required
def activity():
    """Every change, newest first. ?order= = only those of one order."""
    raw = request.args.get("order", "")
    oid = int(raw) if re.fullmatch(r"[0-9]{1,18}", raw) else None
    where, args = ("kind = 'order' AND ref = %s", [oid]) if oid is not None else ("TRUE", [])     # fixed text only
    count = db().execute("SELECT count(*) AS n FROM activity WHERE " + where, args).fetchone()["n"]  # nosec B608
    page, last = page_of(count)
    rows = db().execute("SELECT * FROM activity WHERE " + where + " ORDER BY id DESC LIMIT %s OFFSET %s",  # nosec B608
                        [*args, PER_PAGE, (page - 1) * PER_PAGE]).fetchall()
    return render_template("activity.html", rows=rows, page=page, last=last, oid=oid)

# ---------- accounts ----------
ROLES = ("viewer", "admin")
USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,29}")

def check_new_password(pw, errors):
    if not 6 <= len(pw) <= 200:           # 200: no real limit, only stops someone sending a whole book
        errors.append("The password must have at least 6 characters (200 at most).")
    elif pw != pw.strip():
        errors.append("The password can't start or end with a space.")
    elif pw.isdigit() or len(set(pw)) < 4:
        errors.append("This password is too easy to guess. Mix letters and numbers.")

def accounts_page(errors=(), new=None):
    """new = what was typed, shown again after an error (never the password)."""
    for e in errors:
        flash(e, "bad")
    page, last = page_of(db().execute("SELECT count(*) AS n FROM accounts").fetchone()["n"])
    rows = db().execute(
        "SELECT id, username, role, active, created_at, (SELECT who FROM activity WHERE kind = 'account' AND ref = accounts.id "
        "AND action = 'created') AS made_by FROM accounts ORDER BY username LIMIT %s OFFSET %s",
        (PER_PAGE, (page - 1) * PER_PAGE)).fetchall()
    return render_template("accounts.html", accounts=rows, new=new or {}, page=page, last=last), 400 if errors else 200

def get_account(aid):
    return db().execute("SELECT * FROM accounts WHERE id=%s FOR UPDATE", (aid,)).fetchone() or abort(404)

@app.route("/accounts", methods=["GET", "POST"])
@login_required
@admin_required
def accounts():
    if request.method == "GET":
        return accounts_page()
    name, role, pw = request.form.get("username", "").strip().lower(), request.form.get("role", ""), request.form.get("password", "")
    errors = []
    if not USERNAME.fullmatch(name):
        errors.append("The username must be 3 to 30 letters or numbers. Dots, dashes and underscores are fine too, no spaces.")
    if role not in ROLES:
        errors.append("Pick viewer or admin.")
    check_new_password(pw, errors)
    if not errors:
        row = None if name in USERS else db().execute(
            "INSERT INTO accounts (username, role, pw_hash, mark, created_at) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (username) DO NOTHING RETURNING id",
            (name, role, generate_password_hash(pw), secrets.token_hex(16), now_text())).fetchone()
        if row:
            log("created", "account", row["id"], name, [f"Role: {role}"])
            db().commit()
            flash(f"Account {name} created. Tell them the username and the password: it is not shown again.")
            return redirect(url_for("accounts"))
        errors.append(f"There is already an account called {name}.")
    return accounts_page(errors, new={"username": name[:30], "role": role})

@app.route("/accounts/<int:aid>/password", methods=["POST"])
@login_required
@admin_required
def account_password(aid):
    a, pw, errors = get_account(aid), request.form.get("password", ""), []
    check_new_password(pw, errors)
    if errors:
        return accounts_page([f"Password of {a['username']} not changed.", *errors])
    mark = secrets.token_hex(16)
    db().execute("UPDATE accounts SET pw_hash=%s, mark=%s WHERE id=%s", (generate_password_hash(pw), mark, aid))
    log("reset the password of", "account", aid, a["username"])
    db().commit()
    if a["username"] == session["user"]:
        session["mark"] = mark              # stay logged in here; every other login of this account ends
    flash(f"New password set for {a['username']}. Their old logins have ended."
          + ("" if a["active"] else " The account is still turned off."))
    return redirect(url_for("accounts", page=request.args.get("page")))

@app.route("/accounts/<int:aid>/active", methods=["POST"])
@login_required
@admin_required
def account_active(aid):
    a, to = get_account(aid), request.form.get("to")
    if to not in ("on", "off"):
        abort(400)
    if a["username"] == session["user"]:
        return accounts_page(["You can't turn off the account you are using."])
    if a["active"] != (to == "on"):
        # A new mark both ways: logins from before stay ended when the account is turned on again.
        db().execute("UPDATE accounts SET active=%s, mark=%s WHERE id=%s", (to == "on", secrets.token_hex(16), aid))
        log(f"turned {to}", "account", aid, a["username"])
        db().commit()
    flash(f"Account {a['username']} is turned {to}.")
    return redirect(url_for("accounts", page=request.args.get("page")))

# ---------- helpers ----------
def peso(v):
    try:
        return f"−₱{-v:,.2f}" if v and v < 0 else f"₱{v or 0:,.2f}"
    except (TypeError, ValueError):
        return "₱0.00"
app.jinja_env.filters["peso"] = peso
app.jinja_env.filters["short_peso"] = lambda v: peso(v).removesuffix(".00")       # for big numbers side by side

def price_word(v):
    """A product's price. 0 = given away."""
    return peso(v) if v else "FREE"
app.jinja_env.filters["price"] = price_word

# Stored as ISO text, shown as 12/22/2026 and 5:00 PM. Old or odd values are shown as they are.
def _shown(parse, fmt):
    def show(v):
        try:
            return parse(v).strftime(fmt) if v else ""
        except (TypeError, ValueError):
            return v
    return show
mdy = app.jinja_env.filters["mdy"] = _shown(datetime.date.fromisoformat, "%m/%d/%Y")
ampm = app.jinja_env.filters["ampm"] = _shown(datetime.time.fromisoformat, "%-I:%M %p")
app.jinja_env.filters["stamp"] = _shown(datetime.datetime.fromisoformat, "%m/%d/%Y %-I:%M %p")

def order_balance(o):
    return (o["total"] or 0) + (o["delivery_fee"] or 0) - (o["down_payment"] or 0)
app.jinja_env.globals["balance"] = order_balance

def status_name(status):
    return STATUS_NAMES.get(status, status or "")
app.jinja_env.filters["status"] = status_name
def say_status(customer, status):
    """The message after a new status, in the colours of that status (base.html and style.css know its name)."""
    flash(f"{customer}'s order marked as {status_name(status)}.", status_name(status))
# An order deleted in an older version counts as cancelled.
app.jinja_env.filters["state"] = lambda o: CANCELLED if o["deleted_at"] else status_name(o["status"])

PHONE_CHARS = re.compile(r"[0-9+()\- ]+")
# Plain amounts only: Decimal() alone would also read "1e5" as 100,000.
AMOUNT = re.compile(r"[0-9]+(\.[0-9]{0,2})?|\.[0-9]{1,2}")
LIMITS = {"customer_name": 100, "address": 300, "note": 2000, "cancel_reason": 2000}
LIMIT_NAMES = {"customer_name": "Customer name", "address": "Delivery address", "note": "Note", "cancel_reason": "Reason"}
MAX_AMOUNT = 10_000_000
MAX_QTY = 10_000
MAX_LINES = 50

def parse_amount(raw, label, errors):
    if AMOUNT.fullmatch(raw) and Decimal(raw) <= MAX_AMOUNT:
        return Decimal(raw)
    errors.append(f"{label} must be a number from 0 to {MAX_AMOUNT:,}, with at most 2 decimals.")
    return None

def has_letter(name):
    """A name of only digits or signs is a slip: a number typed in the wrong box."""
    return any(c.isalpha() for c in name)

def day_limits():
    """First and last delivery date that make sense. Outside them the year is a typing mistake."""
    year = local_today().year
    return f"{year - 5}-01-01", f"{year + 2}-12-31"

def parse_mobile(raw):
    """'+63 917-434-9999' or '09174349999' -> '0917 434 9999'. None if not an 11-digit mobile number."""
    if not PHONE_CHARS.fullmatch(raw):
        return None
    n = re.sub(r"[^0-9]", "", raw)
    if n.startswith("63"):
        n = "0" + n[2:]
    return f"{n[:4]} {n[4:7]} {n[7:]}" if re.fullmatch(r"09[0-9]{9}", n) else None

def form_lines(editing, old_lines, errors):
    """Product rows of the order form. Returns (rows as typed, valid rows ready to save, one per product)."""
    f = request.form
    typed = [{"product_id": p.strip(), "qty": q.strip(), "unit_price": u.strip(), "gift": g} for p, q, u, g in
             zip_longest(f.getlist("product_id"), f.getlist("qty"), f.getlist("price"), f.getlist("gift"), fillvalue="")]
    typed = [t for t in typed if t["product_id"] or t["unit_price"]]      # skip rows left empty
    if len(typed) > MAX_LINES:
        errors.append(f"An order can have at most {MAX_LINES} products.")
        return typed[:MAX_LINES], []
    # A deleted product stays allowed on an order that already has it.
    was_named = {ln["product_id"]: ln["product_name"] for ln in old_lines}
    products = {str(p["id"]): p for p in db().execute("SELECT * FROM products").fetchall()
                if not p["deleted_at"] or p["id"] in was_named}
    cost_then = {ln["product_id"]: ln["unit_cost"] for ln in old_lines}
    lines = {}          # one row per product; (product, price) because older orders can have one at two prices
    for t in typed:
        p = products.get(t["product_id"])
        if not p:
            errors.append("Choose a product from the list on every row.")
            continue
        qty = int(t["qty"]) if re.fullmatch(r"[0-9]{1,5}", t["qty"]) else 0
        if not 1 <= qty <= MAX_QTY:
            errors.append(f"Quantity of {p['name']} must be a whole number from 1 to {MAX_QTY:,}.")
        if editing:     # the price can't be changed any more: as sold, or the product's own for one added now ...
            allowed = [ln["unit_price"] for ln in old_lines if ln["product_id"] == p["id"]] or [p["price"]]
            if not any(allowed):
                allowed.append(p["price"])      # given away until now, and not any more
            if t["gift"] == "1":                # ... but it can be given away. Only if Free is ticked: without
                allowed.append(Decimal(0))      # app.js, a row keeps its old price when another product is chosen
            price = next((a for a in allowed if AMOUNT.fullmatch(t["unit_price"])
                          and Decimal(t["unit_price"]) == a), None)
            if price is None:
                price = allowed[0]
                if t["unit_price"]:
                    price = next((a for a in allowed if a), price)
                    errors.append(f"The price of {p['name']} is {price_word(price)} and can't be changed here. "
                                  "Check the total, then save again.")
            t["unit_price"] = f"{price:.2f}"
        else:
            price = parse_amount(t["unit_price"], f"Price of {p['name']}", errors)
        line = {"product_id": p["id"], "product_name": was_named.get(p["id"], p["name"]), "unit_price": price, "qty": qty,
                "unit_cost": p["cost"] if cost_then.get(p["id"]) is None else cost_then[p["id"]]}     # as it was when ordered
        same = lines.setdefault((p["id"], price), line)
        if same is not line:
            same["qty"] += qty
            if same["qty"] > MAX_QTY:
                errors.append(f"Quantity of {p['name']} must be a whole number from 1 to {MAX_QTY:,}.")
        elif not editing and price and any(i == p["id"] and other and other != price for i, other in lines):    # paid and free is fine
            errors.append(f"{p['name']} is there twice with different prices. Put it in one row.")
    return typed, list(lines.values())

def said_line(ln):
    """One product in an order's summary. "(free)" for one given away, unless its name ends in FREE already."""
    free = not ln["unit_price"] and not ln["product_name"].endswith(" FREE")
    return f"{ln['qty']} × {ln['product_name']}{' (free)' if free else ''}"

def form_order(old=None, old_lines=()):
    """Read and validate the order form (old = the saved order when editing). Returns (data, errors).
    On errors, data keeps what was typed so the form can show it again."""
    f = request.form
    d = {k: f.get(k, "").strip().replace("\r\n", "\n") for k in
         ("customer_name", "contact", "address", "order_date", "order_time", "note", "cancel_reason")}
    d["status"] = f.get("status", "") if old else "pending"      # every new booking starts pending
    if d["status"] != CANCELLED:
        d["cancel_reason"] = ""
    errors = []
    if not (d["customer_name"] and d["order_date"]):
        errors.append("Customer and date are required.")
    if d["customer_name"] and not has_letter(d["customer_name"]):
        errors.append("Customer name must have at least one letter.")
    for k, n in LIMITS.items():
        if len(d[k]) > n:
            errors.append(f"{LIMIT_NAMES[k]} is too long (max {n} characters).")
    mobile = parse_mobile(d["contact"])
    if mobile:
        d["contact"] = mobile
    else:
        errors.append("Contact number must be an 11-digit mobile number, e.g. 0917 434 9999.")
    if d["order_date"]:
        first, last = day_limits()
        try:
            day = datetime.date.fromisoformat(d["order_date"])
            if not first <= day.isoformat() <= last:
                errors.append(f"Date {mdy(day.isoformat())} looks wrong — check the year.")
            d["order_date"] = day.isoformat()
        except ValueError:
            errors.append("Date must be a real date (mm/dd/yyyy).")
    if d["order_time"]:
        try:
            d["order_time"] = datetime.time.fromisoformat(d["order_time"]).strftime("%H:%M")
        except ValueError:
            errors.append("Delivery time must look like 5:00 PM.")
    if d["status"] not in STATUSES:
        errors.append("Pick a status from the list.")

    before = len(errors)
    d["typed_lines"], d["lines"] = form_lines(old is not None, old_lines, errors)
    d["items"], d["total"] = "", Decimal(0)
    if len(errors) == before:
        if d["lines"]:
            d["items"] = ", ".join(said_line(ln) for ln in d["lines"])
            d["total"] = sum(ln["qty"] * ln["unit_price"] for ln in d["lines"])
            if d["total"] > MAX_AMOUNT:
                errors.append(f"The order's price is over {MAX_AMOUNT:,}. Check the quantities.")
        elif old and not old_lines:      # order from before products: keep its text and price
            d["items"], d["total"] = old["items"], old["total"] or Decimal(0)
        else:
            errors.append("Add at least one product.")
    products_ok = len(errors) == before

    # A form opened before the special discount was removed (12/24/2026) may still send one.
    if f.get("discount", "").strip(" 0."):
        errors.append("Not saved yet: there is no special discount any more. Check the total, then save again.")
    money = {}
    for k, label in (("delivery_fee", "Delivery fee"), ("down_payment", "Down payment")):
        d[k] = f.get(k, "").strip()
        money[k] = parse_amount(d[k], label, errors)
    fee, down = money["delivery_fee"], money["down_payment"]
    if products_ok and None not in (fee, down) and down > d["total"] + fee:
        errors.append("Down payment is more than price + delivery fee.")
    if not errors:
        d.update(money)
    return d, errors

# ---------- calendar ----------
@app.route("/")
@login_required
def home():
    return redirect(url_for("calendar_view"))

def asked_month(day=None):
    """?year= &month= as (year, month, a day in the previous month, a day in the next). Junk is this month.
    day = a date whose month to use instead."""
    if day:
        year, month = day.year, day.month
        return year, month, day.replace(day=1) - datetime.timedelta(days=1), \
            (day.replace(day=28) + datetime.timedelta(days=10)).replace(day=1)
    today = local_today()
    try:
        year = int(request.args.get("year", today.year))
        month = int(request.args.get("month", today.month))
    except ValueError:
        year, month = today.year, today.month
    if not (1 <= month <= 12 and 1 <= year <= 9998):
        year, month = today.year, today.month
    prev = datetime.date(year, month, 1) - datetime.timedelta(days=1) if (year, month) != (1, 1) else today
    nxt = (datetime.date(year, month, 28) + datetime.timedelta(days=10)).replace(day=1)
    return year, month, prev, nxt

@app.route("/calendar")
@login_required
def calendar_view():
    """The month, and under it a card with orders: those of ?day=, or without one the next few still to deliver.
    Cancelled orders are only in the orders list."""
    today = local_today().isoformat()
    try:
        day = datetime.date.fromisoformat(request.args.get("day", ""))
    except ValueError:
        day = None
    if day and not 1 < day.year < 9999:      # the months beside it would not exist
        day = None
    year, month, prev, nxt = asked_month(day)
    weeks = calendar.Calendar(firstweekday=6).monthdayscalendar(year, month)  # Sunday first
    prefix = f"{year:04d}-{month:02d}-"
    rows = db().execute(
        "SELECT order_date, COUNT(*) c, COUNT(*) FILTER (WHERE status = 'delivered') done "
        "FROM orders WHERE order_date LIKE %s AND deleted_at IS NULL "
        "AND status IS DISTINCT FROM 'cancelled' GROUP BY order_date",
        (prefix + "%",)).fetchall()
    counts, done = {}, set()            # done = the days with every order delivered
    for r in rows:
        # order_date is validated ISO; skip anything malformed rather than break the calendar
        with contextlib.suppress(ValueError, TypeError):
            counts[int(r["order_date"][8:10])] = r["c"]
            if r["done"] == r["c"]:
                done.add(int(r["order_date"][8:10]))
    # Fixed text only; the date goes in as a value.
    where, order = ("deleted_at IS NULL AND status IS DISTINCT FROM 'cancelled' AND order_date = %s", "") if day else (
        "deleted_at IS NULL AND order_date >= %s AND (status IS NULL OR status NOT IN ('delivered', 'cancelled'))", "order_date, ")
    on = day.isoformat() if day else today
    # bandit B608 is a false positive below: where and order are the fixed texts above
    count = db().execute("SELECT count(*) AS n FROM orders WHERE " + where, (on,)).fetchone()["n"]  # nosec B608
    some = db().execute("SELECT * FROM orders WHERE " + where + " ORDER BY " + order  # nosec B608
                        + "NULLIF(order_time, '') NULLS LAST, id LIMIT 5", (on,)).fetchall()
    return render_template("calendar.html", year=year, month=month,
                           month_name=calendar.month_name[month], weeks=weeks,
                           counts=counts, done=done, prefix=prefix, today=today,
                           day=day.isoformat() if day else "", orders=some, count=count,
                           prev=prev, nxt=nxt)

# ---------- orders ----------
PER_PAGE = 20

def page_of(total, key="page", size=PER_PAGE):
    """(page to show, last page) for ?page= (or another key). Junk is page 1; too far is the last page."""
    last = max(1, -(-total // size))
    raw = request.args.get(key, "")
    return (min(max(int(raw), 1), last) if re.fullmatch(r"[0-9]{1,9}", raw) else 1), last

def filter_date(key, label):
    """A date filter as ISO text; "" when empty, or when it is not a date (and says so)."""
    raw = request.args.get(key, "").strip()
    try:
        return datetime.date.fromisoformat(raw).isoformat() if raw else ""
    except ValueError:
        flash(f"“{label}” is not a real date, so it was not used.", "bad")
        return ""

@app.route("/orders")
@login_required
def orders():
    """Every order, newest delivery date first. Filters: ?q= customer/contact, ?from= &to= dates,
    ?status=, and ?product= (repeatable: an order matches if it has any of them).
    For admins, ?status=cancelled also has the orders deleted in older versions."""
    search = request.args.get("q", "").strip()[:100]
    start, end = filter_date("from", "From"), filter_date("to", "To")
    if start and end and start > end:
        flash("“From” is after “To”, so no orders match. Swap the two dates.", "bad")
    status = request.args.get("status", "")
    status = status if status in STATUSES else ""
    products = db().execute("SELECT * FROM products WHERE deleted_at IS NULL ORDER BY lower(name)").fetchall()
    asked = request.args.getlist("product")
    chosen = [p for p in products if str(p["id"]) in asked]
    ids = [p["id"] for p in chosen]
    products.sort(key=lambda p: p["id"] not in ids)     # ticked ones first: a long list scrolls

    where, args = "deleted_at IS NULL", []       # fixed text only; values go in args
    if status == CANCELLED and session["role"] == "admin":
        where = "(deleted_at IS NOT NULL OR status = 'cancelled')"
    elif status:
        where += " AND status = %s"; args.append(status)
    if start:
        where += " AND order_date >= %s"; args.append(start)
    if end:
        where += " AND order_date <= %s"; args.append(end)
    if search:
        # Contacts are stored as 0917 434 9999; also find them typed without spaces.
        where += (" AND (customer_name ILIKE %s ESCAPE '\\' OR contact ILIKE %s ESCAPE '\\'"
                  " OR replace(contact, ' ', '') LIKE %s ESCAPE '\\')")
        like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [like, like, like.replace(" ", "")]
    if ids:
        where += (" AND EXISTS (SELECT 1 FROM order_items i"
                  " WHERE i.order_id = orders.id AND i.product_id = ANY(%s))")
        args.append(ids)

    # bandit B608 is a false positive below: where and order are built from fixed text only
    count = db().execute("SELECT count(*) AS n FROM orders WHERE " + where, args).fetchone()["n"]  # nosec B608
    page, last = page_of(count)
    day = start if start == end else ""
    order = ("NULLIF(order_time, '') NULLS LAST, id" if day else     # one day: in delivery order
             "order_date DESC, NULLIF(order_time, '') DESC NULLS LAST, id DESC")
    rows = db().execute("SELECT * FROM orders WHERE " + where + " ORDER BY " + order  # nosec B608
                        + " LIMIT %s OFFSET %s", [*args, PER_PAGE, (page - 1) * PER_PAGE]).fetchall()
    totals = []
    if chosen:
        live = "" if status == CANCELLED else " AND status IS DISTINCT FROM 'cancelled'"
        sums = {r["product_id"]: r["n"] for r in db().execute(
            "SELECT product_id, SUM(qty) AS n FROM order_items JOIN orders ON orders.id = order_id "  # nosec B608
            "WHERE product_id = ANY(%s) AND " + where + live + " GROUP BY product_id", [ids, *args])}
        totals = [(p["name"], sums.get(p["id"], 0)) for p in chosen]
    shown = []          # what the Filters button has on, in words
    if start or end:
        shown.append(mdy(start) if day else f"{mdy(start)} – {mdy(end)}" if start and end
                     else f"From {mdy(start)}" if start else f"Until {mdy(end)}")
    if status:
        shown.append(status_name(status).capitalize())
    if chosen:
        shown.append(", ".join(p["name"] for p in chosen))
    filters = {k: v for k, v in (("q", search), ("from", start), ("to", end), ("status", status),
                                 ("product", ids)) if v}
    return render_template("orders.html", orders=rows, statuses=STATUSES, products=products, ids=ids,
                           q=search, start=start, end=end, status=status, totals=totals, filters=filters, day=day, count=count,
                           shown=shown, today=local_today().isoformat(), page=page, last=last)

def get_order(oid, lock=False, deleted=False):
    """The order and its product lines, or a 404. lock: nobody else can change it until this request ends.
    deleted: also find it when it was deleted."""
    sql = "SELECT * FROM orders WHERE id=%s FOR UPDATE" if lock else "SELECT * FROM orders WHERE id=%s"
    o = db().execute(sql, (oid,)).fetchone()
    if not o or (o["deleted_at"] and not deleted):
        abort(404)
    return o, db().execute("SELECT * FROM order_items WHERE order_id=%s ORDER BY id", (oid,)).fetchall()

def locked(o):
    """A delivered order is final: nobody can edit or cancel it."""
    if o["status"] != "delivered":
        return None
    flash("Nothing changed: this order is delivered, so it can't be edited or cancelled.", "bad")
    return redirect(url_for("order_detail", oid=o["id"]))

def hold_products():
    """Before saving an order: no cost can change until it is saved, or the order could keep the one from before.
    First of all, and always orders, products, order_items, like SCHEMA and products_save(): in another order, two could
    each wait for the other (deadlock)."""
    db().execute("LOCK TABLE orders IN ROW EXCLUSIVE MODE")         # what saving an order takes anyway; stops no other order
    db().execute("SELECT 1 FROM products ORDER BY id FOR KEY SHARE")

def save_lines(oid, lines):
    with db().cursor() as cur:
        cur.executemany(
            "INSERT INTO order_items (order_id, product_id, product_name, unit_price, unit_cost, qty) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            [(oid, ln["product_id"], ln["product_name"], ln["unit_price"], ln["unit_cost"], ln["qty"]) for ln in lines])

def fingerprint(o, lines):
    """Short code for what an order says, to notice that someone else changed it. The status has its own check."""
    def money(v):
        return f"{v or 0:.2f}"
    said = [o[k] or "" for k in ("customer_name", "contact", "address", "order_date", "order_time", "note", "items")]
    said += [money(o[k]) for k in ("total", "delivery_fee", "down_payment")]
    if o["cancel_reason"]:
        said.append(["reason", o["cancel_reason"]])
    said += [[ln["product_id"], money(ln["unit_price"]), ln["qty"]] for ln in lines]
    return hashlib.sha256(repr(said).encode()).hexdigest()[:16]

ORDER_FIELDS = [("customer_name", "Customer", plain), ("contact", "Contact", plain), ("address", "Delivery address", plain),
                ("order_date", "Date", mdy), ("order_time", "Time", ampm), ("items", "Products", plain), ("note", "Note", plain),
                ("cancel_reason", "Reason", plain),
                ("total", "Price", peso), ("delivery_fee", "Delivery fee", peso), ("down_payment", "Down payment", peso)]
STATUS_FIELD = ("status", "Status", status_name)

def saved_now(o, d):
    """What the saved order o has where the typed form d says something else."""
    return "; ".join(f"{label}: {was or 'empty'}" for label, was, _ in differences(o, d, ORDER_FIELDS))

def show_form(o, lines, old=None, old_lines=(), **hidden):
    """The order form. old = the saved order when editing. hidden = form_id, seen, status_was."""
    sold = {ln["product_id"]: ln["unit_price"] for ln in reversed(old_lines) if ln["unit_price"]}
    products = db().execute("SELECT * FROM products WHERE deleted_at IS NULL OR id = ANY(%s) "
                            "ORDER BY lower(name)", ([ln["product_id"] for ln in old_lines],)).fetchall()
    for p in products:
        p["price"] = sold.get(p["id"], p["price"])          # already in the order: the price as sold, unless it was free
    before_products = old if old and not old_lines else None
    if not lines:
        # One product: choose it already. Not on an older order, where it would replace the old text.
        only = products[0] if len(products) == 1 and not old else None
        lines = [{"product_id": only["id"] if only else "", "qty": 1,
                  "unit_price": only["price"] if only else ""}]
    return render_template("order_form.html", o=o, lines=lines, products=products, statuses=STATUSES,
                           new=old is None, before_products=before_products, days=day_limits(), **hidden)

@app.route("/orders/<int:oid>")
@login_required
def order_detail(oid):
    o, lines = get_order(oid, deleted=session["role"] == "admin")
    made = db().execute("SELECT who FROM activity WHERE kind='order' AND ref=%s AND action='created'", (oid,)).fetchone()
    changed = db().execute("SELECT at, who FROM activity WHERE kind='order' AND ref=%s AND action<>'created' "
                           "ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
    return render_template("order_detail.html", o=o, lines=lines, next_status=NEXT_STATUS.get(o["status"]),
                           made_by=made["who"] if made else None, changed=changed)

@app.route("/orders/<int:oid>/status", methods=["POST"])
@login_required
def order_status(oid):
    """One step forward: pending -> confirmed -> delivered. Viewers may do this too, and nothing else."""
    to = request.form.get("to", "")
    before = next((s for s, n in NEXT_STATUS.items() if n == to), None)
    if not before:
        abort(400)
    # Only from the step just before it, so a double tap or an old screen can't skip or undo a step.
    row = db().execute("UPDATE orders SET status=%s WHERE id=%s AND status=%s AND deleted_at IS NULL RETURNING customer_name",
                       (to, oid, before)).fetchone()
    if row:
        log("changed", "order", oid, row["customer_name"], [f"Status: {status_name(before)} → {status_name(to)}"])
    db().commit()
    if not row:
        o = get_order(oid)[0]
        flash(f"Not changed: this order is already {status_name(o['status'])}.", "bad")
        return order_detail(oid), 409
    say_status(row["customer_name"], to)
    return redirect(url_for("order_detail", oid=oid))

@app.route("/orders/new", methods=["GET", "POST"])
@login_required
@admin_required
def order_new():
    if request.method == "POST":
        hold_products()
        d, errors = form_order()
        # Sending the same form again (slow or lost connection) must not add a second order.
        form_id = request.form.get("form_id", "")
        if not re.fullmatch(r"[0-9a-f]{32}", form_id):
            form_id = None
        if errors:
            for e in errors:
                flash(e, "bad")
            return show_form(d, d["typed_lines"], form_id=form_id or secrets.token_hex(16)), 400
        row = db().execute("""INSERT INTO orders
            (customer_name,contact,address,order_date,order_time,items,total,delivery_fee,
             down_payment,note,status,created_at,form_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (form_id) DO NOTHING RETURNING id""",
            (d["customer_name"], d["contact"], d["address"], d["order_date"], d["order_time"], d["items"],
             d["total"], d["delivery_fee"], d["down_payment"], d["note"], d["status"],
             now_text(), form_id)).fetchone()
        if not row:
            first = db().execute("SELECT id FROM orders WHERE form_id=%s", (form_id,)).fetchone()
            o, lines = get_order(first["id"] if first else 0, deleted=True)
            if not o["deleted_at"] and o["status"] != CANCELLED and fingerprint(o, lines) == fingerprint(d, d["lines"]):
                flash("This order was already added.")
                return redirect(url_for("calendar_view", day=o["order_date"]))
            flash(f"Not added yet: this form already added an order for {o['customer_name']}"
                  f"{', cancelled since' if o['deleted_at'] or o['status'] == CANCELLED else ''}. If this is another order, press Add order again.", "bad")
            return show_form(d, d["typed_lines"], form_id=secrets.token_hex(16)), 409
        save_lines(row["id"], d["lines"])
        log("created", "order", row["id"], d["customer_name"], filled_in(d, ORDER_FIELDS))
        db().commit()       # order, lines and log together, or none
        flash("Order added.")
        return redirect(url_for("calendar_view", day=d["order_date"]))
    try:
        pre = datetime.date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        pre = local_today()
    # Every form field present (empty): a dict missing "items" makes Jinja fall back to dict.items.
    blank = dict.fromkeys(("customer_name", "contact", "address", "order_time", "items", "note"), "")
    return show_form(blank | {"status": "pending", "order_date": pre.isoformat(), "delivery_fee": 0, "down_payment": 0},
                     [], form_id=secrets.token_hex(16))

WHY = "Type the reason why this order is cancelled."

@app.route("/orders/<int:oid>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def order_edit(oid):
    if request.method == "GET":
        o, lines = get_order(oid)
        return locked(o) or show_form(o, lines, o, lines, seen=fingerprint(o, lines), status_was=o["status"])
    hold_products()
    o, lines = get_order(oid, lock=True)
    d, errors = form_order(o, lines)
    # The very form that marked it as delivered may come twice: then it is saved already, below.
    if (errors or fingerprint(d, d["lines"]) != fingerprint(o, lines)) and (final := locked(o)):
        return final
    seen, now, status_was = request.form.get("seen"), fingerprint(o, lines), request.form.get("status_was")
    # Status left alone in the form: keep the current one, which a viewer may have moved meanwhile.
    cancelled_since = d["status"] == status_was and o["status"] == CANCELLED != status_was
    if d["status"] == status_was:
        if cancelled_since:                 # the box for the reason was not on their screen
            d["cancel_reason"] = o["cancel_reason"] or ""
        d["status"] = status_was = o["status"]
        if d["status"] != CANCELLED:        # restored meanwhile
            d["cancel_reason"] = ""
    if d["status"] == CANCELLED and not d["cancel_reason"]:
        errors.append(WHY)
    if errors:
        for e in errors:
            flash(e, "bad")
        return show_form(d, d["typed_lines"], o, lines, seen=seen, status_was=status_was), 400
    # Changed since this form was opened, and not by this very form being sent twice.
    if cancelled_since or (seen and seen != now and fingerprint(d, d["lines"]) != now):
        flash("Not saved: someone else cancelled this order while you had it open. What you typed is still here. "
              "Saving again saves it, and the order stays cancelled." if cancelled_since else
              "Not saved: someone else changed this order while you had it open. What you typed is still here. "
              "Saving again replaces their changes.", "bad")
        if other := saved_now(o, d):
            flash(f"The saved order now has: {other}", "bad")
        return show_form(d, d["typed_lines"], o, lines, seen=now, status_was=status_was), 409
    db().execute("""UPDATE orders SET customer_name=%s,contact=%s,address=%s,order_date=%s,
        order_time=%s,items=%s,total=%s,delivery_fee=%s,down_payment=%s,note=%s,cancel_reason=%s,status=%s WHERE id=%s""",
        (d["customer_name"], d["contact"], d["address"], d["order_date"], d["order_time"], d["items"],
         d["total"], d["delivery_fee"], d["down_payment"], d["note"], d["cancel_reason"] or None, d["status"], oid))
    db().execute("DELETE FROM order_items WHERE order_id=%s", (oid,))
    save_lines(oid, d["lines"])
    changes = before_after(o, d, [*ORDER_FIELDS, STATUS_FIELD])
    if o["items"] == d["items"]:         # reads the same, but may be another product with the same name
        had = {ln["product_id"] for ln in lines}
        changes += [f"Products: {ln['product_name']} → another product called {ln['product_name']}"
                    for ln in d["lines"] if had and ln["product_id"] not in had]
    if changes:
        now_cancelled = d["status"] == CANCELLED != o["status"]
        log("cancelled" if now_cancelled else "changed", "order", oid, d["customer_name"], changes)
    db().commit()
    if d["status"] != o["status"]:
        say_status(d["customer_name"], d["status"])
    else:
        flash("Order updated.")
    return redirect(url_for("order_detail", oid=oid))

@app.route("/orders/<int:oid>/restore", methods=["POST"])
@login_required
@admin_required
def order_restore(oid):
    """A cancelled order starts again as pending, without its reason (the activity log keeps it);
    one deleted in an older version gets its own status back."""
    o, _ = get_order(oid, lock=True, deleted=True)
    if o["deleted_at"] or o["status"] == CANCELLED:
        db().execute("UPDATE orders SET deleted_at=NULL, cancel_reason=NULL, status=%s WHERE id=%s",
                     ("pending" if o["status"] == CANCELLED else o["status"], oid))
        log("restored", "order", oid, o["customer_name"],
            [] if o["deleted_at"] else [f"Status: {CANCELLED} → pending"])
        db().commit()
    flash("Order restored.")
    return redirect(url_for("order_detail", oid=oid))

# ---------- products ----------
PRODUCT_FIELDS = [("name", "Name", plain), ("price", "Price", price_word), ("cost", "Cost", plain)]

def cost_said(p):
    """The product with its cost as text: for the log, empty (not known) and 0 are not the same."""
    return {**p, "cost": "" if p["cost"] is None else peso(p["cost"])}

def no_zero(name):
    """Giving something away is said in the order. A product that was free before that stays free until it gets a price."""
    return f"Price of {name} must be more than 0. To give it away, tick Free in the order."

def clean_product(name, raw_price, raw_cost, errors):
    """(name, price, cost). A cost may be left empty: None, not known yet."""
    name = " ".join(name.split())
    if not 1 <= len(name) <= 60:
        errors.append("Product name is required (max 60 characters).")
    elif not has_letter(name):
        errors.append(f"Product name {name} must have at least one letter.")
    label, raw_cost = name[:60] or "the product", raw_cost.strip()
    return (name, parse_amount(raw_price.strip(), f"Price of {label}", errors),
            parse_amount(raw_cost, f"Cost of {label}", errors) if raw_cost else None)

def product_code(p):
    """Short code for what a product says, to notice that someone else changed it (as fingerprint() for orders)."""
    said = (p["name"], f"{p['price']:.2f}")
    if p["cost"] is not None:           # without one: the same code as before there were costs
        said += (f"{p['cost']:.2f}",)
    return hashlib.sha256(repr(said).encode()).hexdigest()[:16]

def cost_of_past_orders(pid, before, cost, correct):
    """Notes the cost on lines of orders already made: those without one, or all of them to correct a mistake.
    before = the product's cost until now: what a line without one had, if there was any.
    Returns what to say about it in the log."""
    if before is not None and not correct:
        cost = before
    had = db().execute("SELECT DISTINCT order_id, unit_cost FROM order_items WHERE product_id = %s "
                       "AND unit_cost IS DISTINCT FROM %s AND (unit_cost IS NULL OR %s)", (pid, cost, correct)).fetchall()
    if not had:
        return []
    db().execute("UPDATE order_items SET unit_cost = %s WHERE product_id = %s AND (unit_cost IS NULL OR %s)", (cost, pid, correct))
    n, was = len({r["order_id"] for r in had}), sorted({r["unit_cost"] for r in had if r["unit_cost"] is not None})
    return [f"Cost in {n:,} order{'' if n == 1 else 's'} already made: {', '.join(map(peso, was)) or 'empty'} → {peso(cost)}"]

def products_page(errors=(), new=None, rows=None, status=400):
    """new / rows = what was typed, shown again after an error."""
    for e in errors:
        flash(e, "bad")
    n = db().execute("SELECT count(*) FILTER (WHERE deleted_at IS NULL) AS live, count(deleted_at) AS gone "
                     "FROM products").fetchone()
    page, last = page_of(n["live"])
    gone_page, gone_last = page_of(n["gone"], "deleted")
    gone = db().execute("SELECT * FROM products WHERE deleted_at IS NOT NULL ORDER BY lower(name) LIMIT %s OFFSET %s",
                        (PER_PAGE, (gone_page - 1) * PER_PAGE)).fetchall()
    typed = rows is not None
    if not typed:
        rows = db().execute("SELECT * FROM products WHERE deleted_at IS NULL "
                            "ORDER BY lower(name) LIMIT %s OFFSET %s",
                            (PER_PAGE, (page - 1) * PER_PAGE)).fetchall()
        rows = [{**p, "was": product_code(p)} for p in rows]
    saved = db().execute("SELECT id, price, cost FROM products").fetchall()                   # saved so, whatever was typed
    free, costed = {str(p["id"]) for p in saved if not p["price"]}, {str(p["id"]) for p in saved if p["cost"] is not None}
    return (render_template("products.html", products=rows, free=free, costed=costed, new=new or {}, unsaved=typed, page=page, last=last,
                            gone=gone, gone_page=gone_page, gone_last=gone_last),
            status if errors else 200)

@app.route("/products", methods=["GET", "POST"])
@login_required
@admin_required
def products():
    if request.method == "GET":
        return products_page()
    errors = []
    name, price, cost = clean_product(*(request.form.get(k, "") for k in ("name", "price", "cost")), errors)
    if price == 0:
        errors.append(no_zero(name[:60] or "the product"))
    if not errors:
        try:
            row = db().execute("INSERT INTO products (name, price, cost) VALUES (%s, %s, %s) RETURNING id", (name, price, cost)).fetchone()
            log("created", "product", row["id"], name, filled_in(cost_said({"price": price, "cost": cost}), PRODUCT_FIELDS))
            db().commit()
        except psycopg.errors.UniqueViolation:
            db().rollback()
            old = db().execute("SELECT deleted_at FROM products WHERE lower(name) = lower(%s)", (name,)).fetchone()
            errors.append(f"There is a deleted product called {name}. Restore it below instead."
                          if old and old["deleted_at"] else f"There is already a product called {name}.")
    if errors:
        return products_page(errors, new=request.form)
    flash(f"{name} added.")
    return redirect(url_for("products"))

@app.route("/products/save", methods=["POST"])
@login_required
@admin_required
def products_save():
    """Save every product on the page at once: all of them, or none if one is wrong."""
    f = request.form
    typed = [{"id": i, "name": n, "price": p, "cost": c, "was": w, "past": i in f.getlist("past")} for i, n, p, c, w in
             zip_longest(*(f.getlist(k) for k in ("id", "name", "price", "cost", "was")), fillvalue="")]
    if not typed or not all(re.fullmatch(r"[0-9]{1,18}", t["id"]) for t in typed):
        abort(400)
    errors, status = [], 400
    clean = [(*clean_product(t["name"], t["price"], t["cost"], errors), int(t["id"])) for t in typed]
    if not errors:
        try:
            saved = {p["id"]: p for p in db().execute(
                "SELECT * FROM products WHERE id = ANY(%s) AND deleted_at IS NULL ORDER BY id FOR UPDATE",
                ([row[3] for row in clean],))}
            for t, (name, price, cost, pid) in zip(typed, clean, strict=True):
                now = {"name": name, "price": price, "cost": cost}
                if t["was"] == product_code(now) and not t["past"]:        # not touched here: keep what others made of it
                    if p := saved.get(pid):
                        t.update(name=p["name"], price=p["price"], cost=p["cost"], was=product_code(p))
                    continue
                if pid not in saved:
                    abort(404)
                p = saved[pid]
                if "cost" not in f:                            # a page opened before there were costs
                    now["cost"] = t["cost"] = p["cost"]
                if t["was"] and product_code(p) not in (t["was"], product_code(now)):
                    t["was"], status = product_code(p), 409
                    errors.append(f"Not saved: someone else changed {p['name']} while you had this page open. It is now "
                                  f"{price_word(p['price'])}{'' if p['cost'] is None else ', cost ' + peso(p['cost'])}. What you typed is "
                                  "still here. Saving again replaces their change.")
                    continue
                if not price and p["price"]:
                    errors.append(no_zero(name))
                    continue
                if now["cost"] is None and p["cost"] is not None:
                    errors.append(f"Type the cost of {name}, or 0 if it costs nothing.")
                    continue
                changes = before_after(cost_said(p), cost_said(now), PRODUCT_FIELDS)
                if changes:
                    db().execute("UPDATE products SET name=%s, price=%s, cost=%s WHERE id=%s", (name, price, now["cost"], pid))
                if now["cost"] is not None:
                    changes += cost_of_past_orders(pid, p["cost"], now["cost"], t["past"])
                if changes:
                    log("changed", "product", pid, name, changes)
                    saved[pid] = now
            if errors:
                db().rollback()         # all or nothing
            else:
                db().commit()
        except psycopg.errors.UniqueViolation:
            db().rollback()
            errors.append("Two products can't have the same name. A deleted product keeps its name too.")
    if errors:
        return products_page(errors, rows=typed, status=status)
    flash("Products saved.")
    return redirect(url_for("products", page=request.args.get("page")))

def product_deleted(pid, at):
    """Delete (at = now) or restore (at = None). Orders that have the product keep it."""
    p = db().execute("SELECT * FROM products WHERE id=%s FOR UPDATE", (pid,)).fetchone()
    if not p:
        abort(404)
    if bool(p["deleted_at"]) != bool(at):
        db().execute("UPDATE products SET deleted_at=%s WHERE id=%s", (at, pid))
        log("deleted" if at else "restored", "product", pid, p["name"])
        db().commit()
    flash(f"{p['name']} {'deleted. You can restore it at the bottom of this page' if at else 'restored'}.")
    return redirect(url_for("products"))

@app.route("/products/<int:pid>/delete", methods=["POST"])
@login_required
@admin_required
def product_delete(pid):
    return product_deleted(pid, now_text())

@app.route("/products/<int:pid>/restore", methods=["POST"])
@login_required
@admin_required
def product_restore(pid):
    return product_deleted(pid, None)

# ---------- analytics ----------
PLOT_TOP, PLOT_BASE = 12, 188       # px: top and bottom of the bars (see templates/_plot.html)

def plot(points, thick):
    """A bar plot, worked out here so the page only draws it. points = [(label under the bar, what the bar says,
    amount)], thick = share of its column a bar fills. Across is in %, so it fits any screen; heights are in px."""
    most = max(p[2] for p in points)
    # Round steps for the side: 1, 2, 2.5 or 5 times 10, 100, ... giving at most 5 lines.
    step = next(s for n in range(12) for m in ("1", "2", "2.5", "5") if (s := Decimal(m) * 10 ** n) * 5 >= most and s % 1 == 0)
    lines = max(1, math.ceil(most / step))
    px = (PLOT_BASE - PLOT_TOP) / (step * lines)
    def short(v):
        return f"₱{float(v) / 1000000:,g}M" if v >= 1000000 else f"₱{float(v) / 1000:g}k" if v >= 1000 else f"₱{v:.0f}"
    wide = 100 / len(points)
    return {
        "lines": [(round(PLOT_BASE - step * i * px, 1), short(step * i)) for i in range(lines + 1)],
        "bars": [{"x": round(i * wide, 3), "wide": round(wide, 3), "middle": round((i + .5) * wide, 3),
                  "left": round((i + (1 - thick) / 2) * wide, 3), "thick": round(wide * thick, 3),
                  "high": round(max(float(amount * px), 2), 1) if amount else 0, "label": label, "says": says}
                 for i, (label, says, amount) in enumerate(points)]}

FIRST_DAY = datetime.date(2021, 1, 1)       # no order is older: the form never accepted an earlier date

class Period(NamedTuple):
    """The days the analytics are about, the last one included."""
    start: datetime.date
    end: datetime.date

    @classmethod
    def of(cls, unit, day):
        """The whole day, month or year that a date is in."""
        first = day.replace(day=1) if unit == "month" else day.replace(month=1, day=1) if unit == "year" else day
        last = {"day": day, "year": day.replace(month=12, day=31),
                "month": day.replace(day=calendar.monthrange(day.year, day.month)[1])}[unit]
        return cls(first, last)

    @property
    def unit(self):
        """day, month or year when it is exactly one of those; "" for other dates."""
        return next((u for u in ("day", "month", "year") if self.of(u, self.start) == self), "")

    @property
    def name(self):
        first, last = mdy(self.start.isoformat()), mdy(self.end.isoformat())
        return {"day": first, "month": f"{calendar.month_name[self.start.month]} {self.start.year}",
                "year": str(self.start.year)}.get(self.unit, f"{first} – {last}")

    @property
    def args(self):
        """As in the address, and as dates are stored."""
        return {"from": self.start.isoformat(), "to": self.end.isoformat()}

    def allowed(self):
        return FIRST_DAY <= self.start <= self.end <= datetime.date.fromisoformat(day_limits()[1])

def asked_period():
    """(period, what is wrong with the dates): ?from= &to=, or a month as ?year= &month= (older links).
    Without them, or when they are wrong: this month."""
    this_month = Period.of("month", local_today())
    raw = [(label, request.args.get(label.lower(), "").strip()) for label in ("From", "To")]
    if not any(text for _, text in raw):
        year, month = asked_month()[:2]
        asked = Period.of("month", datetime.date(year, month, 1))
        return (asked if asked.allowed() else this_month), ""
    if not all(text for _, text in raw):
        return this_month, "Choose both dates, “From” and “To”."
    dates = []
    for label, text in raw:
        try:
            dates.append(datetime.date.fromisoformat(text))
        except ValueError:
            return this_month, f"“{label}” is not a real date."
    asked = Period(*dates)
    if asked.start > asked.end:
        return this_month, "“From” is after “To”. Swap the two dates."
    if not asked.allowed():
        return this_month, f"Choose dates from {mdy(FIRST_DAY.isoformat())} to {mdy(day_limits()[1])}."
    return asked, ""

@app.route("/analytics")
@login_required
@admin_required
def analytics():
    """Gross = product price, net = gross minus product cost, by delivery date. The delivery fee is in neither: it is only
    shown. Only delivered orders count. First everything so far, then the asked period; all the lists are about that period."""
    (period, wrong), today = asked_period(), local_today()
    days = tuple(period.args.values())
    def sales(width, when="", args=()):
        """One row per day (width 10), per month (7) or for everything (0). when = fixed text only.
        The cost is added up per order first: joining the lines themselves would count an order's total once per line."""
        return db().execute(
            "SELECT left(o.order_date, %s) AS period, COALESCE(SUM(o.total), 0) AS sales, SUM(c.cost) AS cost, "  # nosec B608
            "COALESCE(SUM(o.total), 0) - SUM(c.cost) AS net, count(*) AS orders, COALESCE(SUM(o.delivery_fee), 0) AS fee "
            "FROM orders o CROSS JOIN LATERAL "
            "(SELECT COALESCE(SUM(i.qty * COALESCE(i.unit_cost, p.cost)), 0) AS cost "
            "FROM order_items i JOIN products p ON p.id = i.product_id WHERE i.order_id = o.id) c "
            "WHERE o.deleted_at IS NULL AND o.status = 'delivered'" + when + " GROUP BY 1 ORDER BY 1", (width, *args)).fetchall()
    none = {"sales": Decimal(0), "cost": Decimal(0), "net": Decimal(0), "orders": 0, "fee": Decimal(0)}
    dates = [period.start + datetime.timedelta(days=n) for n in range((period.end - period.start).days + 1)]
    by_day = len(dates) <= 62           # longer: a bar and a row per month
    sold = sales(10 if by_day else 7, " AND o.order_date BETWEEN %s AND %s", days)
    found = {r["period"]: r for r in sold}
    def says(when, r):
        return f"{when}: {peso(r['sales'])}, {r['orders']:,} order{'' if r['orders'] == 1 else 's'}"
    if by_day:
        # Under the bars: every day of a few, else some of them, so the numbers never touch on a phone.
        def label(d):
            return d if len(dates) <= 10 or d in (1, 10, 20) or (len(dates) <= 31 and d % 5 == 0) else ""
        bars = plot([(label(d.day), says(mdy(d.isoformat()), r), r["sales"])
                     for d in dates for r in [found.get(d.isoformat(), none)]], .7)
        rows = [{**r, "name": mdy(r["period"])} for r in sold]
    else:
        months = [Period.of("month", d) for d in dates if d.day == 1 or d == period.start]
        rows = [{**found.get(m.args["from"][:7], none), "name": f"{calendar.month_abbr[m.start.month]} {m.start.year}", "args": m.args} for m in months]
        bars = plot([(calendar.month_abbr[m.start.month] if len(months) <= 12 else str(m.start.year) if m.start.month == 1 else "",
                      says(m.name, r), r["sales"]) for m, r in zip(months, rows, strict=True)], .5)
    products = db().execute(
        "SELECT p.name, SUM(i.qty) AS qty FROM order_items i JOIN orders o ON o.id = i.order_id "
        "JOIN products p ON p.id = i.product_id "
        "WHERE o.order_date BETWEEN %s AND %s AND o.deleted_at IS NULL AND o.status = 'delivered' "
        "GROUP BY p.id, p.name ORDER BY qty DESC, lower(p.name)", days).fetchall()
    free = db().execute(
        "SELECT o.id, o.order_date, o.customer_name, "
        "string_agg(to_char(i.qty, 'FM999,999') || ' × ' || i.product_name, ', ' ORDER BY i.id) AS products "
        "FROM orders o JOIN order_items i ON i.order_id = o.id "
        "WHERE i.unit_price = 0 AND o.order_date BETWEEN %s AND %s AND o.deleted_at IS NULL AND o.status = 'delivered' "
        "GROUP BY o.id ORDER BY o.order_date, o.id", days).fetchall()
    # What makes the net too high: products without a cost, and orders from before there were products (name is empty).
    no_cost = db().execute(
        "SELECT p.name, p.deleted_at, bool_or(o.order_date BETWEEN %s AND %s) AS in_period "
        "FROM orders o LEFT JOIN order_items i ON i.order_id = o.id LEFT JOIN products p ON p.id = i.product_id "
        "WHERE COALESCE(i.unit_cost, p.cost) IS NULL AND o.deleted_at IS NULL AND o.status = 'delivered' "
        "GROUP BY p.id ORDER BY lower(p.name)", days).fetchall()
    size = 10           # three lists on this page, so each has its own page number: ?top=, ?free= and ?days=
    row_size = size if by_day else 12
    top, top_last = page_of(len(products), "top", size)
    given, given_last = page_of(len(free), "free", size)
    row_page, row_last = page_of(len(rows), "days", row_size)
    beside = [Period.of(period.unit, d) for d in (period.start - datetime.timedelta(days=1), period.end + datetime.timedelta(days=1))
              ] if period.unit else []
    week, last_month = today - datetime.timedelta(days=6), today.replace(day=1) - datetime.timedelta(days=1)
    quick = [("Today", Period(today, today)), ("Yesterday", Period.of("day", today - datetime.timedelta(days=1))),
             ("Last 7 days", Period(week, today)), ("This month", Period.of("month", today)),
             ("Last month", Period.of("month", last_month)), ("This year", Period.of("year", today))]
    # The years to choose from: those with something delivered, this year and the one that is shown.
    sold_in = db().execute("SELECT min(order_date) AS first, max(order_date) AS last FROM orders WHERE deleted_at IS NULL "
                           "AND status = 'delivered' AND order_date BETWEEN %s AND %s",
                           (FIRST_DAY.isoformat(), day_limits()[1])).fetchone()
    known = [today.year, period.start.year, period.end.year, *(int(d[:4]) for d in sold_in.values() if d)]
    years = [(Period.of("year", datetime.date(y, 1, 1)), [Period.of("month", datetime.date(y, m, 1)) for m in range(1, 13)])
             for y in range(min(known), max(known) + 1)]
    return render_template("analytics.html", period=period, wrong=wrong, overall=next(iter(sales(0)), none),
                           chosen={k: sum(r[k] for r in sold) for k in none},
                           beside=[p if p.allowed() else None for p in beside], quick=quick, years=years, today=today.isoformat(),
                           by_day=by_day, bars=bars if sold and len(dates) > 1 else None,
                           rows=rows[(row_page - 1) * row_size:row_page * row_size] if sold else [],
                           products=products[(top - 1) * size:top * size], most=products[0]["qty"] if products else 0,
                           free=free[(given - 1) * size:given * size], given=given, given_last=given_last,
                           # Only pages past the first are kept: a list that is named in the address is shown open.
                           pages={**period.args, **{k: n for k, n in (("top", top), ("free", given), ("days", row_page)) if n > 1}},
                           counts={"free": len(free), "days": len(rows) if sold else 0},
                           top=top, top_last=top_last, row_page=row_page, row_last=row_last, no_cost=no_cost)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)   # local dev only
