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
    r = admin.get("/calendar?year=2026&month=12")
    assert r.status_code == 200 and b'class="badge">1<' in r.data


def test_missing_order_404(admin):
    assert admin.get("/orders/999").status_code == 404


# ---------- known bugs from REVIEW.md: flip to passing as they get fixed ----------

@pytest.mark.xfail(strict=True, reason="REVIEW #4: bad month/year -> 500")
@pytest.mark.parametrize("qs", ["month=13", "year=0", "year=10000"])
def test_calendar_bad_input(admin, qs):
    assert admin.get(f"/calendar?{qs}").status_code == 200


@pytest.mark.xfail(strict=True, reason="REVIEW #5: no server-side validation")
@pytest.mark.parametrize("field,value", [
    ("order_date", "garbage"), ("order_date", "2323-12-31"),
    ("down_payment", "-500"), ("total", "inf"), ("status", "hacked")])
def test_rejects_bad_order(app, admin, field, value):
    admin.post("/orders/new", data={**ORDER, field: value})
    assert rows(app) == []
