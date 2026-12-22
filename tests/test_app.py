import datetime
import os

import pytest
from conftest import ORDER


def rows(app):
    with app.connect() as con:
        return con.execute("SELECT * FROM orders ORDER BY id").fetchall()


# ---------- current behaviour that must keep working ----------

def test_login_required(app):
    r = app.app.test_client().get("/orders")
    assert r.status_code == 302 and "/login" in r.location


def test_wrong_password_rejected(app):
    c = app.app.test_client()
    r = c.post("/login", data={"username": "admin", "password": "nope"})
    assert r.status_code == 200 and b"Wrong username or password" in r.data
    assert c.get("/orders").status_code == 302


def test_viewer_is_read_only(viewer):
    assert viewer.get("/orders").status_code == 200
    assert viewer.get("/orders/new").status_code == 403
    assert viewer.post("/orders/new", data=ORDER).status_code == 403
    assert viewer.post("/orders/1/delete").status_code == 403


def test_admin_crud(app, admin):
    assert admin.post("/orders/new", data=ORDER).status_code == 302
    (o,) = rows(app)
    assert o["customer_name"] == "Ana" and o["total"] == 600
    r = admin.get(f"/orders/{o['id']}")
    assert "₱450.00".encode() in r.data          # 600 + 50 - 200
    admin.post(f"/orders/{o['id']}/edit", data={**ORDER, "status": "confirmed"})
    assert rows(app)[0]["status"] == "confirmed"
    admin.post(f"/orders/{o['id']}/delete")
    assert rows(app) == []


def test_required_fields(app, admin):
    admin.post("/orders/new", data={**ORDER, "customer_name": ""})
    assert rows(app) == []


def test_calendar_counts(app, admin):
    admin.post("/orders/new", data=ORDER)
    t = datetime.date.today()
    r = admin.get(f"/calendar?year={t.year}&month={t.month}")
    assert r.status_code == 200 and b'orders">1</span>' in r.data


def test_missing_order_404(admin):
    assert admin.get("/orders/999").status_code == 404


# ---------- REVIEW.md #4, #5, #10 ----------

@pytest.mark.parametrize("qs", ["month=13", "year=0", "year=10000"])
def test_calendar_bad_input(admin, qs):
    assert admin.get(f"/calendar?{qs}").status_code == 200


@pytest.mark.parametrize("field,value", [
    ("order_date", "garbage"), ("order_date", "2323-12-31"),
    ("down_payment", "-500"), ("total", "inf"), ("total", "nan"), ("total", "abc"),
    ("total", "1e5"), ("total", "1_000"), ("delivery_fee", "+50"), ("total", "٣٠٠"), ("total", "1.505"),
    ("down_payment", "1000"), ("order_time", "25:99"), ("status", "hacked"),
    ("customer_name", "x" * 101),
    ("contact", "call me"), ("contact", "0917abc4567"), ("contact", "12345"),
    ("contact", "0" * 16)])
def test_rejects_bad_order(app, admin, field, value):
    r = admin.post("/orders/new", data={**ORDER, field: value})
    assert r.status_code == 400 and rows(app) == []
    assert value[:20].encode() in r.data or field == "status"   # typed value kept


@pytest.mark.parametrize("value", ["", "09171234567", "0917 123 4567", "+63 917-123-4567",
                                   "(02) 8123 4567"])
def test_accepts_phone_formats(app, admin, value):
    r = admin.post("/orders/new", data={**ORDER, "contact": value})
    assert r.status_code == 302 and rows(app)[0]["contact"] == value


@pytest.mark.parametrize("value,saved", [("", 0), ("600", 600), ("1500.5", 1500.5), ("1500.50", 1500.5), ("600.", 600)])
def test_accepts_plain_amounts(app, admin, value, saved):
    r = admin.post("/orders/new", data={**ORDER, "total": value, "down_payment": ""})
    assert r.status_code == 302 and rows(app)[0]["total"] == saved


def test_edit_rejects_bad_order(app, admin):
    admin.post("/orders/new", data=ORDER)
    oid = rows(app)[0]["id"]
    r = admin.post(f"/orders/{oid}/edit", data={**ORDER, "order_date": "2323-12-31"})
    assert r.status_code == 400 and rows(app)[0]["order_date"] == ORDER["order_date"]


def test_delete_missing_is_404(admin):
    assert admin.post("/orders/999/delete").status_code == 404


# ---------- security ----------

def test_refuses_default_or_missing_secrets(app, monkeypatch):
    import importlib
    for name, bad in [("GULAMAN_SECRET", ""), ("GULAMAN_SECRET", "change-me-please"),
                      ("GULAMAN_ADMIN_PW", "admin123"), ("GULAMAN_VIEWER_PW", "short"),
                      ("DATABASE_URL", ""), ("DATABASE_URL", "sqlite:///x.db")]:
        good = os.environ[name]
        monkeypatch.setenv(name, bad)
        with pytest.raises(SystemExit):
            importlib.reload(app)
        monkeypatch.setenv(name, good)
    importlib.reload(app)


def test_login_throttle_per_username(app):
    """30 failures for one username from many IPs lock that username, not others."""
    c = app.app.test_client()
    for i in range(30):
        c.post("/login", data={"username": "admin", "password": "bad"},
               environ_overrides={"REMOTE_ADDR": f"10.0.0.{i}"})
    ok = {"username": "admin", "password": "admin-pass-1"}
    assert c.post("/login", data=ok, environ_overrides={"REMOTE_ADDR": "10.9.9.9"}).status_code == 429
    v = {"username": "viewer", "password": "viewer-pass-1"}
    assert c.post("/login", data=v, environ_overrides={"REMOTE_ADDR": "10.9.9.9"}).status_code == 302


def test_login_throttle(app):
    c = app.app.test_client()
    for _ in range(5):
        c.post("/login", data={"username": "admin", "password": "bad"})
    r = c.post("/login", data={"username": "admin", "password": "admin-pass-1"})
    assert r.status_code == 429


def test_login_throttle_holds_under_parallel_requests(app):
    """Simultaneous guesses (separate serverless instances) must not all slip past the limit."""
    import threading
    barrier, codes = threading.Barrier(20), []

    def guess():
        c = app.app.test_client()
        barrier.wait()
        codes.append(c.post("/login", data={"username": "admin", "password": "bad"}).status_code)

    ts = [threading.Thread(target=guess) for _ in range(20)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert codes.count(200) <= 5      # at most 5 passwords actually checked
    assert codes.count(429) >= 15


def test_login_throttle_long_username(app):
    """Usernames are stored truncated; the per-username count must still match them."""
    c = app.app.test_client()
    long = "x" * 80
    for i in range(30):
        c.post("/login", data={"username": long, "password": "bad"},
               environ_overrides={"REMOTE_ADDR": f"10.1.0.{i}"})
    r = c.post("/login", data={"username": long, "password": "bad"},
               environ_overrides={"REMOTE_ADDR": "10.9.9.8"})
    assert r.status_code == 429


def test_cross_site_post_blocked(app, admin):
    from conftest import ORDER
    r = admin.post("/orders/new", data=ORDER, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and rows(app) == []
    r = admin.post("/orders/new", data=ORDER, headers={"Origin": "http://localhost"})
    assert r.status_code == 302


def test_cookie_samesite_and_cache(app):
    c = app.app.test_client()
    r = c.post("/login", data={"username": "viewer", "password": "viewer-pass-1"})
    assert "SameSite=Lax" in r.headers["Set-Cookie"]
    assert c.get("/orders").headers["Cache-Control"] == "no-store"
    r = c.get("/static/style.css")
    assert r.status_code == 200 and b"--accent" in r.data and r.headers.get("Cache-Control") != "no-store"


# ---------- backup.py ----------

def test_backup_export_restore_and_sqlite_import(app, admin, tmp_path, monkeypatch):
    import json
    import sqlite3

    import backup
    _add(admin, customer_name="Ana", items="1 gallon\nñ")
    _add(admin, customer_name="Ben", total="99.95", down_payment="0")
    path = backup.export(str(tmp_path))
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    assert [o["customer_name"] for o in data["orders"]] == ["Ana", "Ben"]
    with pytest.raises(SystemExit):                       # refuses to load on top of data
        backup.load(data["orders"], path)
    with app.connect() as con:
        con.execute("TRUNCATE orders RESTART IDENTITY")
    backup.load(data["orders"], path)
    assert [str(o["total"]) for o in rows(app)] == ["600.00", "99.95"]
    _add(admin, customer_name="Cy")                       # new ids continue after restored ones
    assert rows(app)[-1]["id"] == 3
    # old SQLite version -> Postgres
    with app.connect() as con:
        con.execute("TRUNCATE orders RESTART IDENTITY")
    db = tmp_path / "old.db"
    s = sqlite3.connect(db)
    s.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_name, contact, order_date, "
              "order_time, items, total, delivery_fee, down_payment, note, status, created_at)")
    s.execute("INSERT INTO orders VALUES (7,'Old','', '2026-12-19','', 'x', 10.5, 0, 0, '', "
              "'pending', '2026-12-19T10:00')")
    s.commit(); s.close()
    backup.load([dict(r) for r in _sqlite_rows(db)], str(db))
    assert rows(app)[0]["id"] == 7 and rows(app)[0]["customer_name"] == "Old"


def _sqlite_rows(path):
    import sqlite3
    con = sqlite3.connect(path); con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM orders").fetchall(); con.close()
    return r


def test_vercel_env_enables_proxy_mode(app, monkeypatch):
    import importlib
    monkeypatch.setenv("VERCEL", "1")
    assert importlib.reload(app).BEHIND_PROXY is True


def test_business_day_is_manila(app):
    assert str(app.TZ) == "Asia/Manila"


# ---------- orders views ----------

def _add(admin, **kw):
    assert admin.post("/orders/new", data={**ORDER, **kw}).status_code == 302


def test_upcoming_past_and_search(app, admin):
    today = datetime.date.today()
    _add(admin, customer_name="Future Fe", order_date=(today + datetime.timedelta(days=3)).isoformat())
    _add(admin, customer_name="Old Olga", order_date=(today - datetime.timedelta(days=3)).isoformat())
    up = admin.get("/orders").data
    assert b"Future Fe" in up and b"Old Olga" not in up
    past = admin.get("/orders?when=past").data
    assert b"Old Olga" in past and b"Future Fe" not in past
    found = admin.get("/orders?q=olg").data
    assert b"Old Olga" in found and b"Future Fe" not in found
    assert b"Old Olga" not in admin.get("/orders?q=%25").data      # % is literal, not wildcard


def test_new_order_prefills_date(admin):
    assert b'value="2026-01-05"' in admin.get("/orders/new?date=2026-01-05").data
    assert admin.get("/orders/new?date=junk").status_code == 200


def test_new_order_prefill_leaves_other_fields_empty(admin):
    """Prefilling only the date must not leak Python objects into other fields
    (a dict without 'items' made Jinja show the dict.items method in Order details)."""
    html = admin.get("/orders/new?date=2026-01-05").data.decode()
    assert "built-in method" not in html and "object at 0x" not in html
    assert '<textarea name="items" rows="3" required></textarea>' in html


def test_detail_keeps_line_breaks_escaped(app, admin):
    _add(admin, items="1 gallon\n<b>2 cups</b>")
    r = admin.get(f"/orders/{rows(app)[0]['id']}")
    assert b"1 gallon\n&lt;b&gt;2 cups&lt;/b&gt;" in r.data


# ---------- remote use (behind tailscale serve) ----------

def test_logout_is_post_only(app, admin):
    assert admin.get("/logout").status_code == 405
    admin.post("/logout")
    assert admin.get("/orders").status_code == 302


def test_security_headers(admin):
    h = admin.get("/orders").headers
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"


def test_detail_has_no_inline_js(app, admin):
    _add(admin)
    html = admin.get(f"/orders/{rows(app)[0]['id']}").data
    assert b"onsubmit" not in html and b"data-confirm" in html


@pytest.fixture
def proxied(app, monkeypatch):
    import importlib
    monkeypatch.setenv("GULAMAN_PROXY", "1")
    return importlib.reload(app)


PROXY_HDRS = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "pc.tail1234.ts.net"}


def test_proxy_secure_cookie_and_hsts(proxied):
    c = proxied.app.test_client()
    r = c.post("/login", data={"username": "admin", "password": "admin-pass-1"},
               headers=PROXY_HDRS, base_url="http://127.0.0.1:5000")
    assert "Secure" in r.headers["Set-Cookie"]
    assert "Strict-Transport-Security" in r.headers


def test_proxy_throttle_uses_forwarded_ip(proxied):
    c = proxied.app.test_client()
    bad = {"username": "admin", "password": "wrong"}
    for _ in range(5):
        c.post("/login", data=bad, headers={**PROXY_HDRS, "X-Forwarded-For": "100.64.0.9"})
    ok = {"username": "admin", "password": "admin-pass-1"}
    assert c.post("/login", data=ok, headers={**PROXY_HDRS, "X-Forwarded-For": "100.64.0.9"}).status_code == 429
    assert c.post("/login", data=ok, headers={**PROXY_HDRS, "X-Forwarded-For": "100.64.0.7"}).status_code == 302


def test_proxy_origin_check(proxied):
    c = proxied.app.test_client()
    good = {**PROXY_HDRS, "Origin": "https://pc.tail1234.ts.net"}
    c.post("/login", data={"username": "admin", "password": "admin-pass-1"}, headers=good)
    assert c.post("/orders/new", data=ORDER, headers=good).status_code == 302
    evil = {**PROXY_HDRS, "Origin": "https://evil.example"}
    assert c.post("/orders/new", data=ORDER, headers=evil).status_code == 403
    # proxy that rewrites Host to loopback and sends no X-Forwarded-Host: falls back to SameSite
    loop = {"Origin": "https://pc.tail1234.ts.net"}
    assert c.post("/orders/new", data=ORDER, headers=loop,
                  base_url="http://127.0.0.1:5000").status_code == 302
