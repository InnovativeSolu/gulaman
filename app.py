"""Gulaman order-booking — internal Flask app (admin + view-only)."""
import calendar
import contextlib
import datetime
import hmac
import math
import os
import re
import sys
from functools import wraps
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
from werkzeug.middleware.proxy_fix import ProxyFix

BASE = os.path.dirname(os.path.abspath(__file__))
# Business day follows the shop's clock, not the server's (Vercel runs on UTC).
TZ = ZoneInfo(os.environ.get("GULAMAN_TZ", "Asia/Manila"))

def local_now():
    return datetime.datetime.now(TZ)

def local_today():
    return local_now().date()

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
    if any("\0" in v for d in (request.args, request.form) for v in d.values()):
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
    return resp

# ---------- db ----------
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
    items         TEXT NOT NULL,
    total         NUMERIC(12,2) DEFAULT 0,
    delivery_fee  NUMERIC(12,2) DEFAULT 0,
    down_payment  NUMERIC(12,2) DEFAULT 0,
    note          TEXT,
    status        TEXT DEFAULT 'pending',
    created_at    TEXT
);
CREATE INDEX IF NOT EXISTS orders_date_idx ON orders (order_date);
CREATE TABLE IF NOT EXISTS login_failures (
    id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ip       TEXT NOT NULL,
    username TEXT NOT NULL,
    at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS login_failures_at_idx ON login_failures (at);
"""

def init_db():
    with connect() as con:          # commits on success
        con.execute(SCHEMA)

init_db()   # once per cold start; CREATE ... IF NOT EXISTS is cheap

# ---------- auth ----------
@app.before_request
def _drop_old_sessions():
    if "user" in session:
        acct = USERS.get(session["user"])
        if not acct or session.get("mark") != acct["mark"]:
            session.clear()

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

# Login throttle, stored in the DB because serverless instances share no memory:
# 5 failures per IP, and 30 per username from all IPs (slows distributed guessing;
# under such an attack the real user is locked out too, for at most 15 minutes).
MAX_FAILS_IP, MAX_FAILS_USER, WINDOW_MIN = 5, 30, 15

def _begin_attempt(ip, username):
    """Record this attempt *before* counting, so parallel requests see each other.
    Committed rows are visible to every later count, so at most MAX_FAILS_IP of any
    burst get through. Returns (attempt id, allowed)."""
    con = db()
    aid = con.execute("INSERT INTO login_failures (ip, username) VALUES (%s, %s) RETURNING id",
                      (ip, username)).fetchone()["id"]
    con.commit()
    r = con.execute(
        "SELECT count(*) FILTER (WHERE ip = %s) AS by_ip, "
        "       count(*) FILTER (WHERE username = %s) AS by_user "
        "FROM login_failures WHERE at > now() - make_interval(mins => %s)",
        (ip, username, WINDOW_MIN)).fetchone()
    return aid, r["by_ip"] <= MAX_FAILS_IP and r["by_user"] <= MAX_FAILS_USER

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
        u = request.form.get("username", "").strip()[:50]
        aid, allowed = _begin_attempt(ip, u)
        if not allowed:
            _end_attempt(aid, failed=False)
            flash("Too many failed logins. Try again in 15 minutes.")
            return render_template("login.html"), 429
        p = request.form.get("password", "")
        acct = USERS.get(u)
        if acct and hmac.compare_digest(p.encode(), acct["pw"].encode()):
            _end_attempt(aid, failed=False)
            session.clear()
            session["user"] = u
            session["role"] = acct["role"]
            session["mark"] = acct["mark"]
            return redirect(url_for("calendar_view"))
        _end_attempt(aid, failed=True)
        flash("Wrong username or password.")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------- helpers ----------
def peso(v):
    try:
        return f"₱{float(v or 0):,.2f}"
    except (TypeError, ValueError):
        return "₱0.00"
app.jinja_env.filters["peso"] = peso

def order_balance(o):
    return (o["total"] or 0) + (o["delivery_fee"] or 0) - (o["down_payment"] or 0)
app.jinja_env.globals["balance"] = order_balance

PHONE_CHARS = re.compile(r"[0-9+()\- ]+")
# Plain amounts only: float() alone would also read "1e5" as 100,000.
AMOUNT = re.compile(r"[0-9]+(\.[0-9]{0,2})?|\.[0-9]{1,2}")
LIMITS = {"customer_name": 100, "contact": 30, "items": 2000, "note": 2000}
MAX_AMOUNT = 10_000_000

def form_order():
    """Read and validate the order form. Returns (data, errors).
    On errors, data keeps what was typed so the form can show it again."""
    f = request.form
    d = {k: f.get(k, "").strip() for k in
         ("customer_name", "contact", "order_date", "order_time", "items", "note")}
    d["status"] = f.get("status", "pending")
    errors = []
    if not (d["customer_name"] and d["order_date"] and d["items"]):
        errors.append("Customer, date, and order details are required.")
    for k, n in LIMITS.items():
        if len(d[k]) > n:
            errors.append(f"{k.replace('_', ' ').capitalize()} is too long (max {n} characters).")
    # Contact is optional; if given it must be a phone number: digits with the usual
    # separators (+, space, -, parentheses), 7-15 digits (15 = longest international number).
    c = d["contact"]
    if c and (not PHONE_CHARS.fullmatch(c) or not 7 <= sum(ch.isdigit() for ch in c) <= 15):
        errors.append("Contact number must be a phone number, e.g. 0917 123 4567 or +63 917 123 4567.")
    if d["order_date"]:
        this_year = local_today().year
        try:
            day = datetime.date.fromisoformat(d["order_date"])
            if not (this_year - 5 <= day.year <= this_year + 2):
                errors.append(f"Date {d['order_date']} looks wrong — check the year.")
            d["order_date"] = day.isoformat()
        except ValueError:
            errors.append("Date must be a real date (YYYY-MM-DD).")
    if d["order_time"]:
        try:
            d["order_time"] = datetime.time.fromisoformat(d["order_time"]).strftime("%H:%M")
        except ValueError:
            errors.append("Time must look like 14:30.")
    if d["status"] not in STATUSES:
        errors.append("Pick a status from the list.")
    labels = {"total": "Total", "delivery_fee": "Delivery fee", "down_payment": "Down payment"}
    money_ok = True
    for k, label in labels.items():
        raw = f.get(k, "").strip()
        try:
            if raw and not AMOUNT.fullmatch(raw):
                raise ValueError
            v = float(raw or 0)
            if not math.isfinite(v) or v < 0 or v > MAX_AMOUNT:
                raise ValueError
            d[k] = round(v, 2)
        except ValueError:
            d[k], money_ok = raw, False
            errors.append(f"{label} must be a number from 0 to {MAX_AMOUNT:,}.")
    if money_ok and d["down_payment"] > d["total"] + d["delivery_fee"]:
        errors.append("Down payment is more than total + delivery fee.")
    return d, errors

# ---------- calendar ----------
@app.route("/")
@login_required
def home():
    return redirect(url_for("calendar_view"))

@app.route("/calendar")
@login_required
def calendar_view():
    today = local_today()
    try:
        year = int(request.args.get("year", today.year))
        month = int(request.args.get("month", today.month))
    except ValueError:
        year, month = today.year, today.month
    if not (1 <= month <= 12 and 1 <= year <= 9998):
        year, month = today.year, today.month
    weeks = calendar.Calendar(firstweekday=6).monthdayscalendar(year, month)  # Sunday first
    prefix = f"{year:04d}-{month:02d}-"
    rows = db().execute(
        "SELECT order_date, COUNT(*) c FROM orders WHERE order_date LIKE %s GROUP BY order_date",
        (prefix + "%",)).fetchall()
    counts = {}
    for r in rows:
        # order_date is validated ISO; skip anything malformed rather than break the calendar
        with contextlib.suppress(ValueError, TypeError):
            counts[int(r["order_date"][8:10])] = r["c"]
    prev = datetime.date(year, month, 1) - datetime.timedelta(days=1)
    nxt = (datetime.date(year, month, 28) + datetime.timedelta(days=10)).replace(day=1)
    return render_template("calendar.html", year=year, month=month,
                           month_name=calendar.month_name[month], weeks=weeks,
                           counts=counts, prefix=prefix, today=today.isoformat(),
                           prev=prev, nxt=nxt)

# ---------- orders ----------
@app.route("/orders")
@login_required
def orders():
    """Default: upcoming orders (today onward), soonest first.
    ?when=past -> older orders, newest first. ?date= one day. ?q= customer/contact search."""
    today = local_today().isoformat()
    q = "SELECT * FROM orders WHERE 1=1"
    args = []
    date = request.args.get("date", "").strip()
    status = request.args.get("status", "")
    search = request.args.get("q", "").strip()[:100]
    when = "past" if request.args.get("when") == "past" else "upcoming"
    if date:
        q += " AND order_date = %s"; args.append(date)
    elif not search:
        q += " AND order_date >= %s" if when == "upcoming" else " AND order_date < %s"
        args.append(today)
    if status in STATUSES:
        q += " AND status = %s"; args.append(status)
    if search:
        q += " AND (customer_name ILIKE %s ESCAPE '\\' OR contact ILIKE %s ESCAPE '\\')"
        like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [like, like]
    desc = (when == "past" and not date) or bool(search)
    q += " ORDER BY order_date {0}, order_time {0}".format("DESC" if desc else "ASC")
    rows = db().execute(q, args).fetchall()
    return render_template("orders.html", orders=rows, statuses=STATUSES, date=date,
                           status=status if status in STATUSES else "", q=search, when=when)

@app.route("/orders/<int:oid>")
@login_required
def order_detail(oid):
    o = db().execute("SELECT * FROM orders WHERE id=%s", (oid,)).fetchone()
    if not o:
        abort(404)
    return render_template("order_detail.html", o=o)

@app.route("/orders/new", methods=["GET", "POST"])
@login_required
@admin_required
def order_new():
    if request.method == "POST":
        d, errors = form_order()
        if errors:
            for e in errors:
                flash(e)
            return render_template("order_form.html", o=d, statuses=STATUSES, new=True), 400
        db().execute("""INSERT INTO orders
            (customer_name,contact,order_date,order_time,items,total,delivery_fee,
             down_payment,note,status,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (d["customer_name"], d["contact"], d["order_date"], d["order_time"], d["items"],
             d["total"], d["delivery_fee"], d["down_payment"], d["note"], d["status"],
             local_now().strftime("%Y-%m-%dT%H:%M")))
        db().commit()
        flash("Order added.")
        return redirect(url_for("orders"))
    pre = request.args.get("date", "")
    try:
        pre = datetime.date.fromisoformat(pre).isoformat()
    except ValueError:
        pre = ""
    # Every form field present (empty): a dict missing "items" makes Jinja fall back to dict.items.
    blank = dict.fromkeys(("customer_name", "contact", "order_time", "items", "total",
                           "delivery_fee", "down_payment", "note"), "") | {"status": "pending"}
    return render_template("order_form.html", o=blank | {"order_date": pre} if pre else None,
                           statuses=STATUSES, new=True)

@app.route("/orders/<int:oid>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def order_edit(oid):
    o = db().execute("SELECT * FROM orders WHERE id=%s", (oid,)).fetchone()
    if not o:
        abort(404)
    if request.method == "POST":
        d, errors = form_order()
        if errors:
            for e in errors:
                flash(e)
            return render_template("order_form.html", o=d, statuses=STATUSES, new=False), 400
        db().execute("""UPDATE orders SET customer_name=%s,contact=%s,order_date=%s,order_time=%s,
            items=%s,total=%s,delivery_fee=%s,down_payment=%s,note=%s,status=%s WHERE id=%s""",
            (d["customer_name"], d["contact"], d["order_date"], d["order_time"], d["items"],
             d["total"], d["delivery_fee"], d["down_payment"], d["note"], d["status"], oid))
        db().commit()
        flash("Order updated.")
        return redirect(url_for("order_detail", oid=oid))
    return render_template("order_form.html", o=o, statuses=STATUSES, new=False)

@app.route("/orders/<int:oid>/delete", methods=["POST"])
@login_required
@admin_required
def order_delete(oid):
    if db().execute("DELETE FROM orders WHERE id=%s", (oid,)).rowcount == 0:
        abort(404)
    db().commit()
    flash("Order deleted.")
    return redirect(url_for("orders"))

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)   # local dev only
