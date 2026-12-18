import datetime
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
    assert r.status_code == 200 and b'class="badge">1<' in r.data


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
    r = c.post("/login", data={"username": "admin", "password": "admin-pw"})
    assert r.status_code == 429


def test_cross_site_post_blocked(app, admin):
    from conftest import ORDER
    r = admin.post("/orders/new", data=ORDER, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and rows(app) == []
    r = admin.post("/orders/new", data=ORDER, headers={"Origin": "http://localhost"})
    assert r.status_code == 302


def test_cookie_samesite_and_cache(app):
    c = app.app.test_client()
    r = c.post("/login", data={"username": "viewer", "password": "viewer-pw"})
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
