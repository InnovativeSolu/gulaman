#!/usr/bin/env python3
"""Gulaman order-booking — internal Flask app (admin + view-only)."""
import os, sys, sqlite3, calendar, datetime, hmac, math, threading, time
from functools import wraps
from urllib.parse import urlparse
from flask import (Flask, g, render_template, request, redirect, url_for,
                   session, flash, abort)
from werkzeug.middleware.proxy_fix import ProxyFix

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("GULAMAN_DB", os.path.join(BASE, "gulaman.db"))

# Secrets come only from the environment (serve.py loads them from its config file). No fallbacks:
# a default key lets anyone forge an admin session.
def _required(name, min_len):
    v = os.environ.get(name, "")
    if len(v) < min_len or v in ("admin123", "view123", "change-me-please"):
        sys.exit(f"gulaman: set {name} (at least {min_len} characters, not a default). "
                 "Run:  python serve.py --setup")
    return v

SECRET_KEY = _required("GULAMAN_SECRET", 32)
USERS = {
    "admin":  {"pw": _required("GULAMAN_ADMIN_PW", 10),  "role": "admin"},
    "viewer": {"pw": _required("GULAMAN_VIEWER_PW", 10), "role": "viewer"},
}

# GULAMAN_PROXY=1 (serve.py default): behind `tailscale serve`, which terminates HTTPS and
# forwards to 127.0.0.1. Trust its X-Forwarded-* headers and mark cookies Secure.
BEHIND_PROXY = os.environ.get("GULAMAN_PROXY") == "1"

app = Flask(__name__)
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
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(exc):
    d = g.pop("db", None)
    if d is not None:
        d.close()

def init_db():
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_name TEXT NOT NULL,
        contact TEXT,
        order_date TEXT NOT NULL,
        order_time TEXT,
        items TEXT NOT NULL,
        total REAL DEFAULT 0,
        delivery_fee REAL DEFAULT 0,
        down_payment REAL DEFAULT 0,
        note TEXT,
        status TEXT DEFAULT 'pending',
        created_at TEXT
    )""")
    con.commit(); con.close()

# ---------- backups ----------
# First request each day copies the DB (sqlite backup API, safe while in use)
# to ~/Backups/gulaman/gulaman-YYYY-MM-DD.db; the newest KEEP_BACKUPS are kept.
BACKUP_DIR = os.environ.get("GULAMAN_BACKUP_DIR",
                            os.path.join(os.path.expanduser("~"), "Backups", "gulaman"))
KEEP_BACKUPS = 30
_backup_day, _backup_lock = None, threading.Lock()

def daily_backup():
    global _backup_day
    today = datetime.date.today().isoformat()
    if _backup_day == today:
        return
    with _backup_lock:
        if _backup_day == today:
            return
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            dest = os.path.join(BACKUP_DIR, f"gulaman-{today}.db")
            if not os.path.exists(dest):
                src, out = sqlite3.connect(DB), sqlite3.connect(dest + ".tmp")
                with out:
                    src.backup(out)
                src.close(); out.close()
                os.replace(dest + ".tmp", dest)
            old = sorted(n for n in os.listdir(BACKUP_DIR)
                         if n.startswith("gulaman-") and n.endswith(".db"))
            for n in old[:-KEEP_BACKUPS]:
                os.remove(os.path.join(BACKUP_DIR, n))
            _backup_day = today
        except Exception:
            app.logger.exception("gulaman: daily backup to %s FAILED", BACKUP_DIR)

@app.before_request
def _backup_once_a_day():
    daily_backup()

init_db()   # at import, so it also works under waitress / flask run

# ---------- auth ----------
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

# Login throttle: 5 failures per IP per 15 minutes.
MAX_FAILS, WINDOW = 5, 15 * 60
_fails, _fails_lock = {}, threading.Lock()

def _recent_fails(ip):
    now = time.monotonic()
    with _fails_lock:
        _fails[ip] = [t for t in _fails.get(ip, []) if now - t < WINDOW]
        return _fails[ip]

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr or "?"
        if len(_recent_fails(ip)) >= MAX_FAILS:
            flash("Too many failed logins. Try again in 15 minutes.")
            return render_template("login.html"), 429
        u = request.form.get("username", "").strip()
        p = request.form.get("password", "")
        acct = USERS.get(u)
        if acct and hmac.compare_digest(p.encode(), acct["pw"].encode()):
            session.clear()
            session["user"] = u
            session["role"] = acct["role"]
            return redirect(url_for("calendar_view"))
        with _fails_lock:
            _fails.setdefault(ip, []).append(time.monotonic())
        flash("Wrong username or password.")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------- helpers ----------
def peso(v):
    try:
        return "₱{:,.2f}".format(float(v or 0))
    except Exception:
        return "₱0.00"
app.jinja_env.filters["peso"] = peso

def order_balance(o):
    return (o["total"] or 0) + (o["delivery_fee"] or 0) - (o["down_payment"] or 0)
app.jinja_env.globals["balance"] = order_balance

LIMITS = {"customer_name": 100, "contact": 50, "items": 2000, "note": 2000}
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
    if d["order_date"]:
        this_year = datetime.date.today().year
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
    today = datetime.date.today()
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
        "SELECT order_date, COUNT(*) c FROM orders WHERE order_date LIKE ? GROUP BY order_date",
        (prefix + "%",)).fetchall()
    counts = {}
    for r in rows:
        try:
            counts[int(r["order_date"][8:10])] = r["c"]
        except Exception:
            pass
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
    today = datetime.date.today().isoformat()
    q = "SELECT * FROM orders WHERE 1=1"
    args = []
    date = request.args.get("date", "").strip()
    status = request.args.get("status", "")
    search = request.args.get("q", "").strip()[:100]
    when = "past" if request.args.get("when") == "past" else "upcoming"
    if date:
        q += " AND order_date = ?"; args.append(date)
    elif not search:
        q += " AND order_date >= ?" if when == "upcoming" else " AND order_date < ?"
        args.append(today)
    if status in STATUSES:
        q += " AND status = ?"; args.append(status)
    if search:
        q += " AND (customer_name LIKE ? ESCAPE '\\' OR contact LIKE ? ESCAPE '\\')"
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
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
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
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (d["customer_name"], d["contact"], d["order_date"], d["order_time"], d["items"],
             d["total"], d["delivery_fee"], d["down_payment"], d["note"], d["status"],
             datetime.datetime.now().isoformat(timespec="minutes")))
        db().commit()
        flash("Order added.")
        return redirect(url_for("orders"))
    pre = request.args.get("date", "")
    try:
        pre = datetime.date.fromisoformat(pre).isoformat()
    except ValueError:
        pre = ""
    return render_template("order_form.html", o={"order_date": pre} if pre else None,
                           statuses=STATUSES, new=True)

@app.route("/orders/<int:oid>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def order_edit(oid):
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not o:
        abort(404)
    if request.method == "POST":
        d, errors = form_order()
        if errors:
            for e in errors:
                flash(e)
            return render_template("order_form.html", o=d, statuses=STATUSES, new=False), 400
        db().execute("""UPDATE orders SET customer_name=?,contact=?,order_date=?,order_time=?,
            items=?,total=?,delivery_fee=?,down_payment=?,note=?,status=? WHERE id=?""",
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
    if db().execute("DELETE FROM orders WHERE id=?", (oid,)).rowcount == 0:
        abort(404)
    db().commit()
    flash("Order deleted.")
    return redirect(url_for("orders"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
