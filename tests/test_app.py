import datetime, os
import pytest
from conftest import ORDER


def rows(app):
    import sqlite3
    con = sqlite3.connect(app.DB)
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM orders").fetchall()
    con.close()
    return r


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
    ("down_payment", "1000"), ("order_time", "25:99"), ("status", "hacked"),
    ("customer_name", "x" * 101)])
def test_rejects_bad_order(app, admin, field, value):
    r = admin.post("/orders/new", data={**ORDER, field: value})
    assert r.status_code == 400 and rows(app) == []
    assert value[:20].encode() in r.data or field == "status"   # typed value kept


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
                      ("GULAMAN_ADMIN_PW", "admin123"), ("GULAMAN_VIEWER_PW", "short")]:
        monkeypatch.setenv(name, bad)
        with pytest.raises(SystemExit):
            importlib.reload(app)
        monkeypatch.setenv(name, "x" * 40)


def test_login_throttle(app):
    c = app.app.test_client()
    for _ in range(5):
        c.post("/login", data={"username": "admin", "password": "bad"})
    r = c.post("/login", data={"username": "admin", "password": "admin-pass-1"})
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
    assert c.get("/static/style.css").headers.get("Cache-Control") != "no-store"


# ---------- REVIEW.md #11: daily backup ----------

def test_daily_backup(app, admin, tmp_path):
    import os, sqlite3
    admin.post("/orders/new", data=ORDER)
    for i in range(35):                                  # old backups get pruned to 30
        open(os.path.join(app.BACKUP_DIR, f"gulaman-2000-01-{i:02d}.db"), "w").close()
    app._backup_day = None
    admin.get("/orders")
    files = sorted(os.listdir(app.BACKUP_DIR))
    assert len(files) == 30
    today = f"gulaman-{datetime.date.today().isoformat()}.db"
    assert files[-1] == today
    con = sqlite3.connect(os.path.join(app.BACKUP_DIR, today))
    assert con.execute("SELECT count(*) FROM orders").fetchone()[0] >= 0
    con.close()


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


# ---------- serve.py config ----------

def test_serve_config_roundtrip(tmp_path, monkeypatch):
    import serve
    pw = iter(["a=b c'd\"e$1", "a=b c'd\"e$1", "viewer-pass-1", "viewer-pass-1"])
    monkeypatch.setattr(serve.getpass, "getpass", lambda prompt="": next(pw))
    path = tmp_path / "gulaman" / "config.env"
    serve.setup(str(path))
    cfg = serve.read_config(str(path))
    assert cfg["GULAMAN_ADMIN_PW"] == "a=b c'd\"e$1"
    assert cfg["GULAMAN_VIEWER_PW"] == "viewer-pass-1" and len(cfg["GULAMAN_SECRET"]) == 64
    if os.name != "nt":
        assert (path.stat().st_mode & 0o777) == 0o600
