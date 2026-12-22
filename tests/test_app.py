import datetime
import os

import pytest
from conftest import ORDER


def rows(app, table="orders"):
    with app.connect() as con:
        return con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()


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
    ("down_payment", "-500"), ("price", "inf"), ("price", "nan"), ("price", "abc"),
    ("price", "1e5"), ("price", "1_000"), ("delivery_fee", "+50"), ("price", "٣٠٠"), ("price", "1.505"),
    ("price", ""), ("delivery_fee", ""), ("down_payment", ""),
    ("down_payment", "651"), ("order_time", "25:99"),
    ("qty", "0"), ("qty", "-1"), ("qty", "1.5"), ("qty", ""), ("qty", "10001"), ("qty", "٣"),
    ("product_id", ""), ("product_id", "999"), ("product_id", "abc"),
    ("customer_name", "x" * 101), ("address", "x" * 301),
    ("contact", ""), ("contact", "call me"), ("contact", "0917abc4567"), ("contact", "12345"),
    ("contact", "0917 123 456"), ("contact", "0917 123 45678"), ("contact", "(02) 8123 4567")])
def test_rejects_bad_order(app, admin, field, value):
    r = admin.post("/orders/new", data={**ORDER, field: value})
    assert r.status_code == 400 and rows(app) == []
    assert value[:20].encode() in r.data or field == "product_id"   # typed value kept


@pytest.mark.parametrize("value", ["09171234567", "0917 123 4567", "0917-123-4567", "+63 917-123-4567"])
def test_phone_is_saved_in_one_format(app, admin, value):
    r = admin.post("/orders/new", data={**ORDER, "contact": value})
    assert r.status_code == 302 and rows(app)[0]["contact"] == "0917 123 4567"
    for q in ("09171234567", "0917 123", "1234567"):
        assert b"Ana" in admin.get("/orders", query_string={"q": q}).data


@pytest.mark.parametrize("value,saved", [("0", 0), ("600", 600), ("1500.5", 1500.5), ("1500.50", 1500.5), ("600.", 600)])
def test_accepts_plain_amounts(app, admin, value, saved):
    r = admin.post("/orders/new", data={**ORDER, "qty": "1", "price": value, "down_payment": "0"})
    assert r.status_code == 302 and rows(app)[0]["total"] == saved


def test_edit_rejects_bad_order(app, admin):
    admin.post("/orders/new", data=ORDER)
    oid = rows(app)[0]["id"]
    r = admin.post(f"/orders/{oid}/edit", data={**ORDER, "order_date": "2323-12-31"})
    assert r.status_code == 400 and rows(app)[0]["order_date"] == ORDER["order_date"]


def test_edit_rejects_unknown_status(app, admin):
    admin.post("/orders/new", data=ORDER)
    for bad in ("hacked", ""):
        assert admin.post("/orders/1/edit", data={**ORDER, "status": bad}).status_code == 400
    assert rows(app)[0]["status"] == "pending"


# ---------- products and order lines ----------

def add_product(admin, name, price):
    assert admin.post("/products", data={"name": name, "price": price}).status_code == 302


THREE = {**ORDER, "product_id": ["1", "2", "1"], "qty": ["2", "3", "1"], "price": ["300", "99.99", "0"]}


def test_order_with_several_products(app, admin, viewer):
    add_product(admin, "Leche flan", "120")
    _add(admin, **THREE)
    (o,) = rows(app)
    assert o["items"] == "2 × Gulaman, 3 × Leche flan, 1 × Gulaman"
    assert str(o["total"]) == "899.97"                       # full price; fee and down payment kept apart
    assert [(r["product_id"], r["qty"], str(r["unit_price"])) for r in rows(app, "order_items")] == [
        (1, 2, "300.00"), (2, 3, "99.99"), (1, 1, "0.00")]
    html = viewer.get("/orders/1").get_data(as_text=True)
    assert "3 × Leche flan" in html and "₱749.97" in html     # 899.97 + 50 - 200
    # editing replaces the lines, deleting the order removes them
    admin.post("/orders/1/edit", data=ORDER)
    assert [r["qty"] for r in rows(app, "order_items")] == [2] and rows(app)[0]["total"] == 600
    admin.post("/orders/1/delete")
    assert rows(app, "order_items") == []


def test_bad_line_keeps_everything_typed_and_saves_nothing(app, admin):
    add_product(admin, "Leche flan", "120")
    r = admin.post("/orders/new", data={**THREE, "qty": ["2", "0", "1"]})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and rows(app) == [] and rows(app, "order_items") == []
    assert "Quantity of Leche flan" in html and 'value="99.99"' in html


@pytest.mark.parametrize("change", [
    {"product_id": ["1", ""], "qty": ["1", "1"], "price": ["300", "50"]},     # price but no product
    {"product_id": ["1", "1"], "qty": ["1"], "price": ["300"]},               # lists of different length
    {"product_id": ["1"] * 51, "qty": ["1"] * 51, "price": ["1"] * 51},
    {"qty": "10000", "price": "10000"}])                                      # 100 million
def test_rejects_bad_lines(app, admin, change):
    assert admin.post("/orders/new", data={**ORDER, **change}).status_code == 400
    assert rows(app) == []


def test_only_product_is_already_chosen_on_a_new_order(app, admin):
    html = admin.get("/orders/new").get_data(as_text=True)
    assert "selected>Gulaman" in html and 'name="price" value="300.00"' in html
    add_product(admin, "Leche flan", "120")
    assert "selected>Gulaman" not in admin.get("/orders/new").get_data(as_text=True)


def test_empty_extra_row_is_ignored(app, admin):
    _add(admin, product_id=["1", ""], qty=["1", "1"], price=["300", ""])
    assert len(rows(app, "order_items")) == 1


def test_new_order_is_always_pending(app, admin):
    _add(admin, status="delivered")
    assert rows(app)[0]["status"] == "pending"


def test_price_change_and_rename_leave_old_orders_alone(app, admin):
    _add(admin)
    admin.post("/products/save", data={"id": "1", "name": "Gulaman XL", "price": "500", "active": "1"})
    assert "2 × Gulaman <" in admin.get("/orders/1").get_data(as_text=True)
    assert 'name="price" value="300.00"' in admin.get("/orders/1/edit").get_data(as_text=True)
    admin.post("/orders/1/edit", data={**ORDER, "status": "confirmed"})
    assert rows(app)[0]["items"] == "2 × Gulaman" and rows(app)[0]["total"] == 600


def test_hidden_product_only_on_orders_that_have_it(app, admin):
    _add(admin)
    add_product(admin, "Leche flan", "120")
    admin.post("/products/save", data={"id": "1", "name": "Gulaman", "price": "300"})        # unticked = hidden
    assert "Gulaman</option>" not in admin.get("/orders/new").get_data(as_text=True)
    assert admin.post("/orders/new", data=ORDER).status_code == 400
    assert "Gulaman (hidden)</option>" in admin.get("/orders/1/edit").get_data(as_text=True)
    assert admin.post("/orders/1/edit", data=ORDER).status_code == 302


@pytest.mark.parametrize("change", [{"name": ""}, {"name": "x" * 61}, {"name": " gulaman "}, {"price": ""},
                                    {"price": "0"}, {"price": "-1"}, {"price": "abc"}, {"price": "10000001"}])
def test_rejects_bad_product(app, admin, change):
    before = rows(app, "products")
    assert admin.post("/products", data={"name": "Sago", "price": "50", **change}).status_code == 400
    assert rows(app, "products") == before


def test_product_rename_to_taken_name_and_missing_product(app, admin):
    add_product(admin, "Leche flan", "120")
    r = admin.post("/products/save", data={"id": "2", "name": "GULAMAN", "price": "1", "active": "2"})
    assert r.status_code == 400 and rows(app, "products")[1]["name"] == "Leche flan"
    assert admin.post("/products/save", data={"id": "99", "name": "Sago", "price": "1"}).status_code == 404
    assert admin.post("/products/save", data={}).status_code == 400


def test_one_save_changes_every_product_or_none(app, admin):
    add_product(admin, "Leche flan", "120")
    both = {"id": ["1", "2"], "name": ["Gulaman XL", "Flan"], "price": ["350", "130"], "active": ["2"]}
    before = rows(app, "products")
    r = admin.post("/products/save", data={**both, "price": ["350", "abc"]})
    assert r.status_code == 400 and rows(app, "products") == before
    assert b'value="Gulaman XL"' in r.data and b'value="abc"' in r.data         # typed values kept
    assert admin.post("/products/save", data={**both, "id": ["1", "99"]}).status_code == 404
    assert rows(app, "products") == before                                       # not half saved
    assert admin.post("/products/save", data=both).status_code == 302
    assert [(p["name"], p["price"], p["active"]) for p in rows(app, "products")] == [
        ("Gulaman XL", 350, False), ("Flan", 130, True)]


def test_new_order_without_products_points_to_products_page(app, admin):
    with app.connect() as con:
        con.execute("DELETE FROM products")
    html = admin.get("/orders/new").get_data(as_text=True)
    assert "Add the first product" in html and "<form method=\"post\" class=\"order\"" not in html


def test_order_from_before_products_keeps_its_text(app, admin):
    """Orders saved by the first version have free text, a typed total and no lines."""
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, items, total, delivery_fee, down_payment, status) "
                    "VALUES ('Old', '2026-12-22', '3 trays special', 900, 0, 0, 'pending')")
    assert "3 trays special" in admin.get("/orders/1/edit").get_data(as_text=True)
    keep = {**ORDER, "product_id": "", "price": "", "qty": "1", "status": "confirmed"}
    assert admin.post("/orders/1/edit", data=keep).status_code == 302
    (o,) = rows(app)
    assert (o["items"], o["total"], o["status"]) == ("3 trays special", 900, "confirmed")
    admin.post("/orders/1/edit", data=ORDER)                  # choosing products replaces it
    assert rows(app)[0]["items"] == "2 × Gulaman"


def test_first_version_database_is_upgraded_in_place(app, admin):
    """The live database has the old orders table; starting the new app must add to it, not fail or lose rows."""
    import importlib
    with app.connect() as con:
        con.execute("DROP TABLE order_items, products")
        con.execute("ALTER TABLE orders DROP COLUMN address")
        con.execute("INSERT INTO orders (customer_name, order_date, items, total) VALUES ('Old', '2026-12-22', 'x', 5)")
    mod = importlib.reload(app)
    mod.init_db()                                             # and again: every cold start runs it
    assert rows(mod)[0]["customer_name"] == "Old" and rows(mod)[0]["address"] is None
    assert rows(mod, "products") == []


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
    empty = "TRUNCATE orders, order_items, products RESTART IDENTITY"
    _add(admin, customer_name="Ana", address="Peñafrancia\nñ")
    _add(admin, customer_name="Ben", qty="1", price="99.95", down_payment="0")
    saved = {t: rows(app, t) for t in backup.TABLES}
    path = backup.export(str(tmp_path))
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    assert [o["customer_name"] for o in data["orders"]] == ["Ana", "Ben"]
    with pytest.raises(SystemExit):                       # refuses to load on top of data
        backup.load(data, path)
    with app.connect() as con:
        con.execute(empty)
    backup.load(data, path)
    assert {t: rows(app, t) for t in backup.TABLES} == saved      # everything came back identical
    _add(admin, customer_name="Cy")                       # new ids continue after restored ones
    assert rows(app)[-1]["id"] == 3
    # old SQLite version -> Postgres (same shape as backups made before products existed)
    with app.connect() as con:
        con.execute(empty)
    db = tmp_path / "old.db"
    s = sqlite3.connect(db)
    s.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_name, contact, order_date, "
              "order_time, items, total, delivery_fee, down_payment, note, status, created_at)")
    s.execute("INSERT INTO orders VALUES (7,'Old','', '2026-12-19','', 'x', 10.5, 0, 0, '', "
              "'pending', '2026-12-19T10:00')")
    s.commit(); s.close()
    backup.load({"orders": [dict(r) for r in _sqlite_rows(db)]}, str(db))
    assert rows(app)[0]["id"] == 7 and rows(app)[0]["customer_name"] == "Old"


def test_backup_works_before_the_live_database_is_upgraded(app, admin, tmp_path):
    """backup.py runs daily from this folder, possibly before the new version is deployed."""
    import json

    import backup
    with app.connect() as con:
        con.execute("DROP TABLE order_items, products")
        con.execute("ALTER TABLE orders DROP COLUMN address")
        con.execute("INSERT INTO orders (customer_name, order_date, items) VALUES ('Old', '2026-12-22', 'x')")
    with open(backup.export(str(tmp_path)), encoding="utf-8") as fh:
        data = json.load(fh)
    assert [o["customer_name"] for o in data["orders"]] == ["Old"] and "products" not in data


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
    (a dict without a field can make Jinja show a dict method instead)."""
    html = admin.get("/orders/new?date=2026-01-05").data.decode()
    assert "built-in method" not in html and "object at 0x" not in html
    assert '<textarea name="address" rows="2" maxlength="300"></textarea>' in html
    assert f'value="{datetime.date.today().isoformat()}"' in admin.get("/orders/new").data.decode()


def test_detail_keeps_line_breaks_escaped(app, admin):
    _add(admin, address="1 gallon\n<b>2 cups</b>")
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
