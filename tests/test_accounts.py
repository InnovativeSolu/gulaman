"""Accounts made by an admin, and the activity log (who changed what)."""
import re

import pytest
from conftest import ORDER, _login

PW = "sunny-day-2026"


def rows(app, table):
    with app.connect() as con:
        return con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()


def make(admin, username="ana", role="viewer", password=PW):
    return admin.post("/accounts", data={"username": username, "role": role, "password": password})


def as_user(app, username, password=PW):
    c = app.app.test_client()
    _login(c, username, password)
    return c


def inside(c):
    return c.get("/orders").status_code == 200


def log(app):
    return [(r["who"], r["action"], r["kind"], r["name"], r["changes"]) for r in rows(app, "activity")]


# ---------- accounts ----------

def test_each_role_can_do_what_it_should(app, admin):
    assert make(admin, "ana", "viewer").status_code == 302 and make(admin, "ben", "admin").status_code == 302
    ana, ben = as_user(app, "ana"), as_user(app, "ben")
    assert inside(ana) and b"ana (viewer)" in ana.get("/orders").data
    for url in ("/orders/new", "/products", "/accounts", "/activity", "/analytics"):
        assert ana.get(url).status_code == 403 and ben.get(url).status_code == 200, url
    assert ben.post("/orders/new", data=ORDER).status_code == 302
    assert ana.post("/orders/1/status", data={"to": "confirmed"}).status_code == 302


def test_password_is_stored_hashed_and_shown_nowhere(app, admin):
    make(admin)
    make(admin, "ben")
    a, b = rows(app, "accounts")
    assert PW not in repr(a) and a["pw_hash"].startswith("scrypt:") and a["pw_hash"] != b["pw_hash"]
    admin.post("/accounts/1/password", data={"password": "another-one-77"})
    pages = [admin.get(u).get_data(as_text=True) for u in ("/accounts", "/accounts", "/activity")]
    r = make(admin, "x", password="secret-typed-1")                                   # refused: not shown again either
    for text in [*pages, r.get_data(as_text=True), repr(rows(app, "activity"))]:
        assert not any(s in text for s in (PW, "another-one-77", "secret-typed-1", "scrypt", a["mark"]))


@pytest.mark.parametrize("change,says", [
    ({"username": ""}, "username must be"), ({"username": "ab"}, "username must be"), ({"username": "a" * 31}, "username must be"),
    ({"username": "ana cruz"}, "username must be"), ({"username": "<b>ana"}, "username must be"), ({"username": "аna"}, "username must be"),
    ({"username": "admin"}, "already an account"), ({"username": "Viewer"}, "already an account"), ({"username": "TAKEN"}, "already an account"),
    ({"role": "owner"}, "Pick viewer or admin"), ({"role": ""}, "Pick viewer or admin"),
    ({"password": ""}, "at least 10"), ({"password": "short-123"}, "at least 10"), ({"password": "a1b2c" * 41}, "at least 10"),
    ({"password": "1234567890"}, "too easy"), ({"password": "aaaaaaaaaaaa"}, "too easy"), ({"password": " sunny-day-1"}, "space")])
def test_refuses_bad_accounts(app, admin, change, says):
    make(admin, "taken")
    before = rows(app, "accounts"), rows(app, "activity")
    r = admin.post("/accounts", data={"username": "ana", "role": "viewer", "password": PW, **change})
    assert r.status_code == 400 and says in r.get_data(as_text=True)
    assert (rows(app, "accounts"), rows(app, "activity")) == before


def test_username_is_not_case_sensitive(app, admin):
    make(admin, " Ana ")
    assert rows(app, "accounts")[0]["username"] == "ana"
    assert inside(as_user(app, "ANA")) and inside(as_user(app, "Admin", "admin-pass-1"))


def test_wrong_password_and_unknown_name_look_the_same(app, admin):
    make(admin)
    make(admin, "off"); admin.post("/accounts/2/active", data={"to": "off"})
    c = app.app.test_client()
    pages = [_login(c, u, p) for u, p in (("ana", "wrong"), ("nobody", "wrong"), ("off", PW))]
    assert len({r.data for r in pages}) == 1 and b"Wrong username or password" in pages[0].data


def test_unknown_name_is_checked_as_slowly_as_a_real_one(app, monkeypatch):
    checked = []
    monkeypatch.setattr(app, "check_password_hash", lambda h, p: checked.append(h) or True)
    assert app.password_ok(None, "x") is False and checked[0].startswith("scrypt:")


def test_throttle_counts_a_name_however_it_is_typed(app, admin, monkeypatch):
    make(admin)
    monkeypatch.setattr(app, "MAX_FAILS_IP", 1000)
    monkeypatch.setattr(app, "MAX_FAILS_USER", 3)
    c = app.app.test_client()
    assert [_login(c, u, "wrong").status_code for u in ("ana", "ANA", " Ana", "aNa")] == [200, 200, 200, 429]
    assert _login(c, "ana", PW).status_code == 429


def test_turning_off_works_at_once_and_ends_old_logins_for_good(app, admin):
    make(admin, "ben", "admin")
    ben = as_user(app, "ben")
    assert admin.post("/accounts/1/active", data={"to": "off"}).status_code == 302
    assert not inside(ben) and ben.post("/orders/new", data=ORDER).location.endswith("/login") and rows(app, "orders") == []
    assert not inside(as_user(app, "ben"))
    admin.post("/accounts/1/active", data={"to": "on"})
    cookie = as_user(app, "ben").get_cookie("session").value
    admin.post("/accounts/1/active", data={"to": "off"}); admin.post("/accounts/1/active", data={"to": "on"})
    old = app.app.test_client(); old.set_cookie("session", cookie)
    assert not inside(old) and inside(as_user(app, "ben"))


def test_new_password_ends_the_old_logins(app, admin):
    make(admin)
    ana = as_user(app, "ana")
    r = admin.post("/accounts/1/password", data={"password": "short"})
    assert r.status_code == 400 and b"Password of ana not changed" in r.data and inside(ana)
    admin.post("/accounts/1/password", data={"password": "a-brand-new-one"})
    assert not inside(ana) and not inside(as_user(app, "ana")) and inside(as_user(app, "ana", "a-brand-new-one"))


def test_own_account_cannot_be_turned_off_and_stays_in_after_a_new_password(app, admin):
    make(admin, "ben", "admin")
    ben, other = as_user(app, "ben"), as_user(app, "ben")
    r = ben.post("/accounts/1/active", data={"to": "off"})
    assert r.status_code == 400 and b"can&#39;t turn off the account you are using" in r.data and rows(app, "accounts")[0]["active"]
    ben.post("/accounts/1/password", data={"password": "a-brand-new-one"})
    assert inside(ben) and not inside(other)


def test_a_viewer_cannot_become_admin(app, admin):
    make(admin)
    ana = as_user(app, "ana")
    assert make(ana, "evil", "admin").status_code == 403
    ana.post("/login", data={"username": "ana", "password": PW, "role": "admin"})
    assert ana.get("/accounts").status_code == 403
    with ana.session_transaction() as s:                       # even with a role the server did not give out
        s["role"] = "admin"
    assert ana.get("/accounts").status_code == 302 and len(rows(app, "accounts")) == 1


def test_accounts_have_pages(app, admin):
    with app.connect() as con:
        con.execute("INSERT INTO accounts (username, role, pw_hash, mark) SELECT 'user' || n, 'viewer', 'x', 'x' FROM generate_series(1, 21) n")
    assert [len(re.findall(r'<section class="card account', admin.get(f"/accounts?page={n}").get_data(as_text=True))) for n in (1, 2)] == [20, 1]


# ---------- activity log ----------

def test_log_says_who_did_what_to_an_order(app, admin):
    make(admin, "ana", "viewer"); make(admin, "ben", "admin")
    ana, ben = as_user(app, "ana"), as_user(app, "ben")
    ben.post("/orders/new", data={**ORDER, "order_date": "2026-12-24", "customer_name": "Zed", "delivery_fee": "0"})
    ana.post("/orders/1/status", data={"to": "confirmed"})
    edit = {**ORDER, "order_date": "2026-12-24", "customer_name": "Zed", "status": "confirmed", "qty": "3",
            "address": "", "note": "a\r\nStatus: b", "delivery_fee": "50"}
    admin.post("/orders/1/edit", data=edit)
    admin.post("/orders/1/edit", data=edit)                                          # nothing changed: nothing to note
    ben.post("/orders/1/delete")
    admin.post("/orders/1/restore"); admin.post("/orders/1/restore")
    assert log(app)[2:] == [
        ("ben", "created", "order", "Zed", ("Customer: Zed\nContact: 0917 123 4567\nDelivery address: 12 Mabini St\nDate: 12/24/2026\n"
         "Time: 10:00 AM\nProducts: 2 × Gulaman\nPrice: ₱600.00\nDown payment: ₱200.00")),
        ("ana", "changed", "order", "Zed", "Status: pending → confirmed"),
        ("admin", "changed", "order", "Zed", ("Delivery address: 12 Mabini St → empty\nProducts: 2 × Gulaman → 3 × Gulaman\n"
         "Note: empty → a / Status: b\nPrice: ₱600.00 → ₱900.00\nDelivery fee: ₱0.00 → ₱50.00")),
        ("ben", "deleted", "order", "Zed", ""), ("admin", "restored", "order", "Zed", "")]
    html = ana.get("/orders/1").get_data(as_text=True)
    assert "by ben" in html and "by admin" in html and "/activity" not in html
    assert "/activity?order=1" in admin.get("/orders/1").get_data(as_text=True)


def test_refused_changes_are_not_in_the_log(app, admin, viewer):
    admin.post("/orders/new", data={**ORDER, "form_id": "c" * 32})
    before = log(app)
    admin.post("/orders/new", data={**ORDER, "form_id": "c" * 32})                   # the same form again
    admin.post("/orders/new", data={**ORDER, "price": "x"})
    admin.post("/orders/1/edit", data={**ORDER, "note": "x", "seen": "old"})         # someone else changed it
    viewer.post("/orders/1/status", data={"to": "delivered"})
    admin.post("/products", data={"name": "Gulaman", "price": "5"})
    admin.post("/products/save", data={"id": ["1", "99"], "name": ["New", "X"], "price": ["1", "1"]})
    assert log(app) == before


def test_log_of_products_and_accounts(app, admin):
    admin.post("/products", data={"name": "Sago", "price": "50"})
    admin.post("/products/save", data={"id": ["1", "2"], "name": ["Gulaman", "Sago XL"], "price": ["300", "60"], "active": ["1"]})
    admin.post("/products/2/delete"); admin.post("/products/2/restore")
    make(admin, "ben", "admin")
    for url, data in (("password", {"password": "a-brand-new-one"}), ("active", {"to": "off"}), ("active", {"to": "off"}), ("active", {"to": "on"})):
        admin.post(f"/accounts/1/{url}", data=data)
    assert [r[1:] for r in log(app)] == [
        ("created", "product", "Sago", "Price: ₱50.00"),
        ("changed", "product", "Sago XL", "Name: Sago → Sago XL\nPrice: ₱50.00 → ₱60.00\nCan be ordered: yes → no"),
        ("deleted", "product", "Sago XL", ""), ("restored", "product", "Sago XL", ""),
        ("created", "account", "ben", "Role: admin"), ("reset the password of", "account", "ben", ""),
        ("turned off", "account", "ben", ""), ("turned on", "account", "ben", "")]
    assert b"by admin" in admin.get("/accounts").data


def test_activity_page_newest_first_with_pages_and_per_order(app, admin):
    for n in range(21):
        admin.post("/orders/new", data={**ORDER, "customer_name": f"<i>C{n}</i>"})
    first, second = (admin.get(f"/activity?page={n}").get_data(as_text=True) for n in (1, 2))
    refs = lambda html: re.findall(r'href="/orders/(\d+)"', html)
    assert refs(first) == [str(n) for n in range(21, 1, -1)] and refs(second) == ["1"]
    assert "&lt;i&gt;C20&lt;/i&gt;" in first and "<i>" not in first
    one = admin.get("/activity?order=3").get_data(as_text=True)
    assert refs(one) == ["3"] and "order #3 only" in one
    assert "No changes recorded" in admin.get("/activity?order=999").get_data(as_text=True)


def test_a_change_that_cannot_be_logged_is_not_made(app, admin, monkeypatch):
    admin.post("/orders/new", data=ORDER)
    before = rows(app, "orders")
    app.app.config["PROPAGATE_EXCEPTIONS"], app.app.testing = False, False
    monkeypatch.setattr(app, "log", lambda *a: 1 / 0)
    for url, data in (("/orders/1/edit", {**ORDER, "note": "x"}), ("/orders/1/delete", {}), ("/orders/1/status", {"to": "confirmed"}), ("/orders/new", ORDER)):
        assert admin.post(url, data=data).status_code == 500
    assert rows(app, "orders") == before


def test_nothing_in_the_app_changes_or_removes_the_log(app):
    import pathlib
    source = pathlib.Path(app.__file__).read_text(encoding="utf-8")
    assert not re.search(r"(UPDATE|DELETE FROM|TRUNCATE)\s+activity", source)
