import datetime
import os
import re

import pytest
from conftest import ORDER, cancel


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


def test_viewer_cannot_add_edit_or_cancel(viewer):
    assert viewer.get("/orders").status_code == 200
    assert viewer.get("/orders/new").status_code == 403
    assert viewer.post("/orders/new", data=ORDER).status_code == 403
    assert viewer.post("/orders/1/edit", data={**ORDER, "status": "cancelled", "cancel_reason": "x"}).status_code == 403


def test_admin_crud(app, admin):
    assert admin.post("/orders/new", data=ORDER).status_code == 302
    (o,) = rows(app)
    assert o["customer_name"] == "Ana" and o["total"] == 600
    r = admin.get(f"/orders/{o['id']}")
    assert "₱450.00".encode() in r.data          # 600 + 50 - 200
    admin.post(f"/orders/{o['id']}/edit", data={**ORDER, "status": "confirmed"})
    assert rows(app)[0]["status"] == "confirmed"
    cancel(admin, o["id"])
    assert rows(app)[0]["status"] == "cancelled"


def test_required_fields(app, admin):
    admin.post("/orders/new", data={**ORDER, "customer_name": ""})
    assert rows(app) == []


def test_calendar_counts(app, admin):
    admin.post("/orders/new", data=ORDER)
    t = datetime.date.today()
    r = admin.get(f"/calendar?year={t.year}&month={t.month}")
    assert r.status_code == 200 and b'orders">1</span>' in r.data


def test_calendar_shows_days_that_are_done(app, admin):
    """Every order delivered. A cancelled one doesn't count, and a day with only cancelled orders is an empty day."""
    for day, states in {"05": ["delivered", "delivered"], "06": ["delivered", "pending"], "07": ["delivered", "cancelled"],
                        "08": ["cancelled"], "09": ["confirmed"]}.items():
        for state in states:
            _add(admin, order_date=f"2026-12-{day}")
            with app.connect() as con:
                con.execute("UPDATE orders SET status=%s WHERE id=(SELECT max(id) FROM orders)", (state,))
    html = admin.get("/calendar?year=2026&month=12").text
    days = {d: (c.split(), said, text) for c, d, said, text in re.findall(
        r'class="daycell ([^"]*)" href="[^"]*day=2026-12-(\d\d)"[^>]*>\s*<span class="dnum">\d+</span>\s*<span class="badge" aria-label="([^"]*)">([^<]*)<', html)}
    assert days == {"05": (["has", "done"], "2 orders, all delivered", "✓ 2"), "06": (["has"], "2 orders", "2"),
                    "07": (["has", "done"], "1 orders, all delivered", "✓ 1"), "09": (["has"], "1 orders", "1")}


def test_messages_say_whose_order_and_look_like_the_status(app, admin):
    """Name and status, in the colours of that status; escaped; also when the status was changed in the edit form."""
    said = lambda r: re.findall(r'<div class="flash (\w+)" role="status"><p>([^<]*)</p>', r.text)
    who = {"customer_name": "Ana <b>O'Neil</b>"}
    name = "Ana &lt;b&gt;O&#39;Neil&lt;/b&gt;&#39;s order marked as "
    post = lambda url, **data: said(admin.post(url, data=data, follow_redirects=True))
    for _ in range(3):
        _add(admin, **who)
    admin.get("/orders")                                                                   # "Order added." is said
    assert post("/orders/1/status", to="confirmed") == [("processing", name + "processing.")]
    assert post("/orders/1/status", to="delivered") == [("delivered", name + "delivered.")]
    assert post("/orders/1/status", to="delivered") == [("bad", "Not changed: this order is already delivered.")]
    assert said(cancel(admin, 2, follow_redirects=True)) == [("cancelled", name + "cancelled.")]
    assert post("/orders/2/restore") == [("good", "Order restored.")]
    edit = {**ORDER, **who, "status": "confirmed"}
    assert post("/orders/3/edit", **edit) == [("processing", name + "processing.")]
    assert post("/orders/3/edit", **{**edit, "address": "Somewhere else"}) == [("good", "Order updated.")]
    assert post("/orders/3/edit", **{**edit, "status": "pending"}) == [("pending", name + "pending.")]


def test_missing_order_404(admin):
    assert admin.get("/orders/999").status_code == 404


# ---------- REVIEW.md #4, #5, #10 ----------

@pytest.mark.parametrize("qs", ["month=13", "year=0", "year=10000", "year=1&month=1", "year=9998&month=12"])
def test_calendar_bad_input(admin, qs):
    assert admin.get(f"/analytics?{qs}").status_code == 200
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


def test_admin_save_keeps_a_status_a_viewer_moved_meanwhile(app, admin, viewer):
    admin.post("/orders/new", data=ORDER)
    assert b'name="status_was" value="pending"' in admin.get("/orders/1/edit").data
    viewer.post("/orders/1/status", data={"to": "confirmed"})
    old_screen = {**ORDER, "status": "pending", "status_was": "pending", "note": "call first"}
    r = admin.post("/orders/1/edit", data={**old_screen, "price": "x"})         # shown again with the new status
    assert r.status_code == 400 and _hidden(r, "status_was") == "confirmed"
    assert b'value="confirmed" selected' in r.data
    admin.post("/orders/1/edit", data=old_screen)
    assert (rows(app)[0]["status"], rows(app)[0]["note"]) == ("confirmed", "call first")
    r = admin.post("/orders/1/edit", data={**old_screen, "status": "cancelled", "price": "x"})
    assert _hidden(r, "status_was") == "pending"                                 # a chosen status stays chosen
    admin.post("/orders/1/edit", data={**old_screen, "status": "cancelled", "cancel_reason": "x"})    # a real change still counts
    assert rows(app)[0]["status"] == "cancelled"


def test_status_set_at_the_same_moment_is_kept(app, admin, viewer, monkeypatch):
    """The viewer's tap lands while the admin's save is being worked out."""
    import threading
    admin.post("/orders/new", data=ORDER)
    real, taps = app.form_order, []
    def slow(*a):
        t = threading.Thread(target=lambda: viewer.post("/orders/1/status", data={"to": "confirmed"}))
        t.start(); taps.append(t); t.join(.5)
        return real(*a)
    monkeypatch.setattr(app, "form_order", slow)
    admin.post("/orders/1/edit", data={**ORDER, "note": "x", "status_was": "pending"})
    taps[0].join()
    assert (rows(app)[0]["status"], rows(app)[0]["note"]) == ("confirmed", "x")


def _hidden(resp, name):
    return re.search(rf'name="{name}" value="([^"]*)"', resp.get_data(as_text=True))[1]


def test_second_editor_is_told_the_order_changed(app, admin):
    admin.post("/orders/new", data=ORDER)
    seen = _hidden(admin.get("/orders/1/edit"), "seen")
    first = {**ORDER, "address": "New street", "qty": "9", "seen": seen}
    assert admin.post("/orders/1/edit", data=first).status_code == 302
    second = {**ORDER, "note": "call first", "seen": seen}
    r = admin.post("/orders/1/edit", data={**second, "price": "x"})              # a mistake does not hide it
    assert r.status_code == 400 and _hidden(r, "seen") == seen
    r = admin.post("/orders/1/edit", data=second)
    html = r.get_data(as_text=True)
    assert r.status_code == 409 and "someone else changed this order" in html
    assert "call first" in html and "Delivery address: New street" in html and "9 × Gulaman" in html
    assert (rows(app)[0]["address"], rows(app)[0]["note"]) == ("New street", "")
    r = admin.post("/orders/1/edit", data={**second, "seen": _hidden(r, "seen")})   # saving again is a choice
    assert r.status_code == 302 and rows(app)[0]["note"] == "call first"


def test_edit_sent_twice_is_not_a_conflict(app, admin, viewer):
    admin.post("/orders/new", data=ORDER)
    data = {**ORDER, "qty": "5", "note": "a\r\nb", "seen": _hidden(admin.get("/orders/1/edit"), "seen")}
    for _ in range(2):          # the first answer got lost, so the person tries again
        assert admin.post("/orders/1/edit", data=data).status_code == 302
    seen = _hidden(admin.get("/orders/1/edit"), "seen")
    viewer.post("/orders/1/status", data={"to": "confirmed"})                    # a status step is not a conflict
    assert admin.post("/orders/1/edit", data={**data, "note": "c", "seen": seen}).status_code == 302


def test_new_order_sent_twice_is_added_once(app, admin):
    form = {**ORDER, "form_id": _hidden(admin.get("/orders/new"), "form_id")}
    assert form["form_id"] != _hidden(admin.get("/orders/new"), "form_id")
    for _ in range(3):
        assert admin.post("/orders/new", data=form).status_code == 302
    assert len(rows(app)) == 1 and len(rows(app, "order_items")) == 1
    assert "already added" in admin.get("/orders").get_data(as_text=True)
    r = admin.post("/orders/new", data={**form, "customer_name": "Ben", "price": "x"})
    assert _hidden(r, "form_id") == form["form_id"]                              # a mistake keeps the code
    r = admin.post("/orders/new", data={**form, "customer_name": "Ben"})          # Back, then another order
    assert r.status_code == 409 and b"already added an order for Ana" in r.data and b'value="Ben"' in r.data
    admin.post("/orders/new", data={**form, "customer_name": "Ben", "form_id": _hidden(r, "form_id")})
    assert [o["customer_name"] for o in rows(app)] == ["Ana", "Ben"]
    for bad in ("", "x", "A" * 32, "0" * 33):                                     # odd codes: an ordinary order
        assert admin.post("/orders/new", data={**ORDER, "form_id": bad}).status_code == 302
    assert len(rows(app)) == 6


def test_new_order_sent_twice_at_once_is_added_once(app, admin):
    import threading
    form = {**ORDER, "form_id": "a" * 32}
    with admin.session_transaction() as s:
        saved = dict(s)
    codes = []
    def send():
        c = app.app.test_client()
        with c.session_transaction() as s:
            s.update(saved)
        codes.append(c.post("/orders/new", data=form).status_code)
    ts = [threading.Thread(target=send) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert codes == [302] * 8 and len(rows(app)) == 1


@pytest.mark.parametrize("what", ["edit", "new", "cost"])
def test_saving_while_the_app_starts_elsewhere(app, admin, what):
    """A cold start runs SCHEMA (once per version); it must never block an edit for good (it did: a deadlock)."""
    import threading
    admin.post("/orders/new", data=ORDER)
    errors, stop = [], threading.Event()
    def starts():
        try:
            while not stop.is_set():
                with app.connect() as con:
                    con.execute("DELETE FROM schema_done")
                app.init_db()
        except app.psycopg.Error as e:
            errors.append(repr(e))
    app.app.config["PROPAGATE_EXCEPTIONS"], app.app.testing = False, False
    t = threading.Thread(target=starts); t.start()
    try:
        def cost(n):
            with app.connect() as con:                  # a line without a cost: saving writes to order_items too
                con.execute("UPDATE order_items SET unit_cost = NULL")
            return admin.post("/products/save", data={"id": "1", "name": "Gulaman", "price": "300", "cost": str(n)})
        send = {"edit": lambda n: admin.post("/orders/1/edit", data=ORDER), "new": lambda n: admin.post("/orders/new", data=ORDER),
                "cost": cost}[what]
        codes = {send(n).status_code for n in range(200)}
    finally:
        stop.set(); t.join()
    assert codes == {302} and errors == []


def test_forms_sent_by_script_learn_where_to_go(app, admin):
    r = admin.post("/orders/new", data=ORDER, headers={"X-Form": "1"})
    assert (r.status_code, r.headers["X-Location"], r.data) == (204, "/calendar?day=" + ORDER["order_date"], b"") and "Location" not in r.headers
    assert b"Order added." in admin.get("/calendar").data                        # the message is still to come
    r = app.app.test_client().post("/orders/new", data=ORDER, headers={"X-Form": "1"})
    assert (r.status_code, r.headers["X-Location"]) == (204, "/login") and len(rows(app)) == 1


def test_edit_rejects_unknown_status(app, admin):
    admin.post("/orders/new", data=ORDER)
    for bad in ("hacked", ""):
        assert admin.post("/orders/1/edit", data={**ORDER, "status": bad}).status_code == 400
    assert rows(app)[0]["status"] == "pending"


# ---------- products and order lines ----------

def add_product(admin, name, price):
    assert admin.post("/products", data={"name": name, "price": price}).status_code == 302


THREE = {**ORDER, "product_id": ["1", "2", "1"], "qty": ["2", "3", "1"], "price": ["300", "99.99", "300.00"]}


def test_order_with_several_products(app, admin, viewer):
    add_product(admin, "Leche flan", "120")
    _add(admin, **THREE)
    (o,) = rows(app)
    assert o["items"] == "3 × Gulaman, 3 × Leche flan"            # the same product twice becomes one row
    assert str(o["total"]) == "1199.97"                      # full price; fee and down payment kept apart
    assert [(r["product_id"], r["qty"], str(r["unit_price"])) for r in rows(app, "order_items")] == [
        (1, 3, "300.00"), (2, 3, "99.99")]
    html = viewer.get("/orders/1").get_data(as_text=True)
    assert "3 × Leche flan" in html and "₱1,049.97" in html     # 1,199.97 + 50 - 200
    assert "₱900.00</dd>" in html and "₱299.97</dd>" in html                      # each product's own amount
    # editing replaces the lines, cancelling the order keeps them
    admin.post("/orders/1/edit", data=ORDER)
    assert [r["qty"] for r in rows(app, "order_items")] == [2] and rows(app)[0]["total"] == 600
    cancel(admin, 1)
    assert len(rows(app, "order_items")) == 1


def test_same_product_twice_with_different_prices_is_refused(app, admin):
    r = admin.post("/orders/new", data={**ORDER, "product_id": ["1", "1"], "qty": ["1", "1"], "price": ["300", "299"]})
    assert r.status_code == 400 and b"Gulaman is there twice with different prices" in r.data and rows(app) == []
    r = admin.post("/orders/new", data={**ORDER, "product_id": ["1", "1"], "qty": ["6000", "6000"], "price": ["1", "1"]})
    assert r.status_code == 400 and b"Quantity of Gulaman" in r.data


def test_prices_are_fixed_once_the_order_is_made(app, admin):
    add_product(admin, "Leche flan", "120")
    _add(admin, price="250")                                                      # a special price, then the list price goes up
    admin.post("/products/save", data={"id": ["1", "2"], "name": ["Gulaman", "Leche flan"], "price": ["400", "150"]})
    html = admin.get("/orders/1/edit").get_data(as_text=True)
    assert html.count("readonly") == 2 and 'value="1" data-price="250.00"' in html and 'data-price="150.00"' in html
    both = {**ORDER, "product_id": ["1", "2"], "qty": ["2", "1"]}
    for prices in (["1", "150"], ["250", "1"], ["400", "150"], ["abc", "150"]):
        r = admin.post("/orders/1/edit", data={**both, "price": prices})
        assert r.status_code == 400 and b"can&#39;t be changed here" in r.data and rows(app)[0]["total"] == 500, prices
        assert b'name="price" value="250.00"' in r.data and b'name="price" value="150.00"' in r.data      # put right
    assert admin.post("/orders/1/edit", data={**both, "price": ["250", "150.00"]}).status_code == 302
    assert rows(app)[0]["total"] == 650
    admin.post("/orders/1/edit", data={**both, "price": ["", ""]})                 # not sent: the same prices
    assert rows(app)[0]["total"] == 650


def test_editing_an_older_order_with_one_product_at_two_prices(app, admin):
    _add(admin, qty="1")
    with app.connect() as con:
        con.execute("INSERT INTO order_items (order_id, product_id, product_name, unit_price, qty) VALUES (1, 1, 'Gulaman', 0, 1)")
    r = admin.post("/orders/1/edit", data={**ORDER, "product_id": ["1"] * 3, "qty": ["1", "1", "2"], "price": ["300", "0", "300"]})
    assert r.status_code == 302 and rows(app)[0]["total"] == 900
    assert [(ln["qty"], ln["unit_price"]) for ln in rows(app, "order_items")] == [(3, 300), (1, 0)]


# ---------- cancelled orders, deleted products ----------

def _hide(app, oid):
    """As versions before "cancel" deleted an order."""
    with app.connect() as con:
        con.execute("UPDATE orders SET deleted_at='2026-12-22T10:00' WHERE id=%s", (oid,))


def test_cancelled_order_leaves_the_calendar_and_the_sales_but_not_the_list(app, admin, viewer):
    _add(admin, order_date="2026-12-10", customer_name="Zed", note="call first")
    _add(admin, order_date="2026-12-10", customer_name="Ben", qty="1")
    assert cancel(admin, 1).location.endswith("/orders/1")
    o = rows(app)[0]
    assert (o["status"], o["note"], o["cancel_reason"], o["deleted_at"], o["total"]) == ("cancelled", "call first", "They backed out", None, 600)
    assert "Zed&#39;s order marked as cancelled." in admin.get("/orders/1").text         # said once, not on the calendar below
    for c in (admin, viewer):
        for url in ("/calendar?day=2026-12-10", "/calendar?year=2026&month=12"):
            assert b"Zed" not in c.get(url).data, url
        assert sorted(_names(c.get("/orders"))) == ["Ben", "Zed"] and _names(c.get("/orders?status=cancelled")) == ["Zed"]
        html = c.get("/orders/1").text
        assert "<dt>Note</dt><dd>call first</dd>" in html and "<dt>Reason</dt><dd>They backed out</dd>" in html
        assert "This order is cancelled" in html and "Mark as" not in html
    assert b'orders">1</span>' in admin.get("/calendar?year=2026&month=12").data
    assert b"<dt>Gulaman</dt><dd>1</dd>" in admin.get("/orders?product=1").data
    assert "Restore order" in admin.get("/orders/1").text
    assert "Restore order" not in viewer.get("/orders/1").text
    before = rows(app), rows(app, "activity")
    cancel(admin, 1)                                                                # twice does no harm
    assert (rows(app), rows(app, "activity")) == before
    for _ in range(2):
        assert admin.post("/orders/1/restore").location.endswith("/orders/1")
    assert rows(app)[0]["status"] == "pending" and b"Zed" in admin.get("/calendar?day=2026-12-10").data
    assert (rows(app)[0]["note"], rows(app)[0]["cancel_reason"]) == ("call first", None)      # the log below keeps the reason
    assert "<dt>Reason</dt>" not in admin.get("/orders/1").text
    assert "Reason: empty → They backed out" in [a["changes"].split("\n")[0] for a in rows(app, "activity") if a["action"] == "cancelled"]
    assert admin.post("/orders/99/restore").status_code == cancel(admin, 99).status_code == 404


def test_the_reason_box_starts_empty_and_the_note_is_left_alone(app, admin):
    """It was filled with the order's note, and saving wrote over that note (Pogi, 2026-12-24)."""
    _add(admin, note="Gate code 1234")
    box = re.search(r'<textarea name="cancel_reason"[^>]*>(.*?)</textarea>', admin.get("/orders/1/edit").text)
    assert box[1] == ""
    assert cancel(admin, 1, reason="").status_code == 400 and rows(app)[0]["note"] == "Gate code 1234"
    cancel(admin, 1, reason="Wrong day\r\nand time")
    assert (rows(app)[0]["note"], rows(app)[0]["cancel_reason"]) == ("Gate code 1234", "Wrong day\nand time")
    assert rows(app)[0]["items"] == "2 × Gulaman" and rows(app)[0]["total"] == 600


def test_an_order_is_cancelled_in_the_edit_form_only(app, admin):
    """The Cancel order button beside Edit did the same (Pogi, 2026-12-24). The log still says cancelled."""
    _add(admin)
    html = admin.get("/orders/1").text
    assert "/orders/1/edit" in html and "Cancel order" not in html and "cancel_reason" not in html
    assert admin.post("/orders/1/cancel", data={"cancel_reason": "x"}).status_code == 404      # a page that was still open
    assert rows(app)[0]["status"] == "pending"
    cancel(admin, 1)
    cancel(admin, 1, reason="Wrong day")                                                       # only the reason: a change
    assert [a["action"] for a in rows(app, "activity")] == ["created", "cancelled", "changed"]


def test_the_reason_goes_with_the_status_in_the_edit_form(app, admin):
    _add(admin, note="Gate code 1234")
    form = {**ORDER, "note": "Gate code 1234"}
    save = lambda **more: admin.post("/orders/1/edit", data={**form, "status": "pending", "status_was": rows(app)[0]["status"], **more})
    assert save(cancel_reason="left over").status_code == 302 and rows(app)[0]["cancel_reason"] is None      # not cancelled
    assert len(rows(app, "activity")) == 1
    save(status="cancelled", cancel_reason="No show")
    assert (rows(app)[0]["status"], rows(app)[0]["note"], rows(app)[0]["cancel_reason"]) == ("cancelled", "Gate code 1234", "No show")
    assert ">No show</textarea>" in admin.get("/orders/1/edit").text
    assert save(status="cancelled", cancel_reason="").status_code == 400                       # can't be emptied
    save(status="cancelled", cancel_reason="Wrong day")
    assert rows(app, "activity")[-1]["changes"] == "Reason: No show → Wrong day"
    save(status="pending", cancel_reason="Wrong day")
    assert (rows(app)[0]["status"], rows(app)[0]["cancel_reason"]) == ("pending", None)
    assert rows(app, "activity")[-1]["changes"] == "Reason: Wrong day → empty\nStatus: cancelled → pending"
    assert save(status="cancelled", cancel_reason="x" * 2001).status_code == 400


def test_an_order_restored_meanwhile_does_not_get_a_reason(app, admin):
    """The edit form was opened while the order was cancelled; its status is left alone, so the current one counts."""
    _add(admin); cancel(admin, 1)
    for had in (None, "They backed out"):            # None: cancelled before there were reasons
        with app.connect() as con:
            con.execute("UPDATE orders SET status='cancelled', cancel_reason=%s", (had,))
        form = {**ORDER, "status": "cancelled", "status_was": "cancelled", "cancel_reason": "Wrong day",
                "seen": _hidden(admin.get("/orders/1/edit"), "seen")}
        admin.post("/orders/1/restore")
        r = admin.post("/orders/1/edit", data=form)
        assert r.status_code == 302 and (rows(app)[0]["status"], rows(app)[0]["cancel_reason"]) == ("pending", None)


def test_two_people_and_the_reason(app, admin):
    """A form opened before the other person changed the reason must not write over it unasked."""
    _add(admin); cancel(admin, 1)
    form = {**ORDER, "status": "cancelled", "status_was": "cancelled", "seen": _hidden(admin.get("/orders/1/edit"), "seen")}
    admin.post("/orders/1/edit", data={**form, "cancel_reason": "Wrong day"})
    r = admin.post("/orders/1/edit", data={**form, "cancel_reason": "They backed out"})
    assert r.status_code == 409 and "Reason: Wrong day" in r.text and rows(app)[0]["cancel_reason"] == "Wrong day"


def test_the_update_adds_the_reason_and_leaves_every_order_as_it_was(app, admin):
    _add(admin, note="call first"); _add(admin, customer_name="Ben")
    with app.connect() as con:                       # the live database before this version
        con.execute("ALTER TABLE orders DROP COLUMN cancel_reason")
        con.execute("DELETE FROM schema_done")
    before = rows(app), rows(app, "order_items"), rows(app, "activity")
    app.init_db()
    after = rows(app)
    assert [o.pop("cancel_reason") for o in after] == [None, None]
    assert (after, rows(app, "order_items"), rows(app, "activity")) == before
    assert cancel(admin, 1).status_code == 302


@pytest.mark.parametrize("reason", ["", "   ", "\r\n", None])
def test_cancelling_needs_a_reason(app, admin, reason):
    _add(admin)
    before = rows(app), rows(app, "activity")
    r = admin.post("/orders/1/edit", data={**ORDER, "status": "cancelled", "note": "x", **({} if reason is None else {"cancel_reason": reason})})
    assert r.status_code == 400 and "Type the reason why this order is cancelled." in r.text
    assert (rows(app), rows(app, "activity")) == before
    assert admin.post("/orders/1/edit", data={**ORDER, "status": "cancelled", "cancel_reason": "No show"}).status_code == 302
    assert (rows(app)[0]["status"], rows(app)[0]["cancel_reason"]) == ("cancelled", "No show")


def test_edit_keeps_the_reason_of_an_order_cancelled_meanwhile(app, admin):
    """The form was opened as pending; someone else cancelled the order since, and the form keeps that status."""
    _add(admin)
    form = {**ORDER, "status_was": "pending", "seen": _hidden(admin.get("/orders/1/edit"), "seen")}
    cancel(admin, 1)
    r = admin.post("/orders/1/edit", data={**form, "note": "ring twice"})
    assert r.status_code == 409 and ">They backed out</textarea>" in r.text                    # told, and nothing lost
    assert "someone else cancelled this order" in r.text and ">ring twice</textarea>" in r.text
    assert admin.post("/orders/1/edit", data=form).status_code == 409                          # also with nothing typed
    assert (rows(app)[0]["status"], rows(app)[0]["cancel_reason"], rows(app)[0]["note"]) == ("cancelled", "They backed out", "")
    form.update({k: _hidden(r, k) for k in ("seen", "status_was")}, status="cancelled", cancel_reason="They backed out")
    assert admin.post("/orders/1/edit", data={**form, "note": "ring twice"}).status_code == 302
    assert (rows(app)[0]["status"], rows(app)[0]["cancel_reason"], rows(app)[0]["note"]) == ("cancelled", "They backed out", "ring twice")


def test_cancel_does_not_overwrite_what_someone_else_changed(app, admin):
    _add(admin)
    form = {**ORDER, "status": "cancelled", "status_was": "pending", "cancel_reason": "They backed out",
            "seen": _hidden(admin.get("/orders/1/edit"), "seen")}
    admin.post("/orders/1/edit", data={**ORDER, "note": "Deliver to the back door"})
    r = admin.post("/orders/1/edit", data=form)
    assert r.status_code == 409 and "Not saved: someone else changed" in r.text
    assert "Deliver to the back door" in r.text and "They backed out</textarea>" in r.text
    assert (rows(app)[0]["status"], rows(app)[0]["note"]) == ("pending", "Deliver to the back door")


def test_orders_deleted_in_an_older_version_count_as_cancelled(app, admin, viewer):
    _add(admin, order_date="2026-12-10", customer_name="Zed")
    _add(admin, order_date="2026-12-10", customer_name="Ben", status="cancelled")
    cancel(admin, 2)
    before = rows(app)[0]
    _hide(app, 1)
    for c in (admin, viewer):
        for url in ("/calendar?day=2026-12-10", "/orders", "/orders?q=zed", "/orders?product=1", "/orders?status=pending"):
            assert b"Zed" not in c.get(url).data, url
    r = admin.get("/orders?status=cancelled")
    assert sorted(_names(r)) == ["Ben", "Zed"] and r.text.count('<span class="pill cancelled">cancelled</span>') == 2
    assert _names(admin.get("/orders?status=cancelled&q=zed")) == ["Zed"] and _names(admin.get("/orders?status=cancelled&q=x")) == []
    assert _names(viewer.get("/orders?status=cancelled")) == ["Ben"] and viewer.get("/orders/1").status_code == 404
    assert viewer.post("/orders/1/status", data={"to": "confirmed"}).status_code == 404
    html = admin.get("/orders/1").text
    assert "This order is cancelled" in html and "Restore order" in html and "/edit" not in html
    assert admin.get("/orders/1/edit").status_code == 404
    assert admin.post("/orders/1/edit", data={**ORDER, "status": "cancelled", "cancel_reason": "x"}).status_code == 404
    for _ in range(2):
        assert admin.post("/orders/1/restore").status_code == 302
    assert rows(app)[0] == before


def test_new_order_form_sent_again_after_its_order_was_cancelled(app, admin):
    form = {**ORDER, "form_id": "b" * 32}
    admin.post("/orders/new", data=form); cancel(admin, 1)
    r = admin.post("/orders/new", data=form)
    assert r.status_code == 409 and b"cancelled since" in r.data
    assert admin.post("/orders/new", data={**form, "form_id": _hidden(r, "form_id")}).status_code == 302
    assert len(rows(app)) == 2


def test_the_pages_say_processing_not_confirmed(app, admin, viewer):
    """The stored word stays "confirmed", so an older version still understands the orders."""
    _add(admin, order_date="2026-12-10")
    assert "Mark as processing" in viewer.get("/orders/1").text
    r = viewer.post("/orders/1/status", data={"to": "confirmed"}, follow_redirects=True)
    assert "Ana&#39;s order marked as processing." in r.text and rows(app)[0]["status"] == "confirmed"
    for url in ("/orders", "/orders?status=confirmed", "/orders/1", "/orders/1/edit", "/calendar?day=2026-12-10", "/activity"):
        html = re.sub(r"<[^>]+>", " ", admin.get(url).text)
        assert "rocessing" in html and "onfirmed" not in html, url
    assert "onfirmed" not in admin.get("/accounts").text


# ---------- the special discount is gone ----------

def test_there_is_no_special_discount(app, admin):
    """A form that was open during the update may still send one: say so, never save another total than it showed."""
    form = admin.get("/orders/new").text                                             # what the old app.js can't do without
    assert '<input type="hidden" name="discount">' in form and '<dd id="sum-discount" hidden></dd>' in form
    r = admin.post("/orders/new", data={**ORDER, "discount": "50.50"})
    assert r.status_code == 400 and "there is no special discount any more" in r.text and rows(app) == []
    _add(admin, discount="0.00", order_date="2026-12-10")
    o = rows(app)[0]
    assert (o["total"], o["discount"]) == (600, 0)
    seen = _hidden(admin.get("/orders/1/edit"), "seen")
    assert admin.post("/orders/1/edit", data={**ORDER, "discount": "20", "note": "x", "seen": seen}).status_code == 400
    assert admin.post("/orders/1/edit", data={**ORDER, "discount": "", "note": "x", "order_date": "2026-12-10", "seen": seen}).status_code == 302
    assert (rows(app)[0]["discount"], rows(app)[0]["note"]) == (0, "x")
    for path in ("/orders/new", "/orders/1", "/orders/1/edit", "/orders", "/activity", "/analytics?year=2026&month=12"):
        assert "special discount" not in admin.get(path).text.lower(), path
    assert '<dd class="bal">₱450.00</dd>' in admin.get("/orders/1").text and "₱450.00" in admin.get("/orders").text


def test_order_forms_open_during_the_update_can_still_be_saved(app, admin):
    """An order has the same code whether its old discount column is empty or 0."""
    _add(admin)
    seen = []
    for old in ("NULL", "0"):
        with app.connect() as con:
            con.execute(f"UPDATE orders SET discount = {old} WHERE id = 1")
        seen.append(_hidden(admin.get("/orders/1/edit"), "seen"))
    assert seen[0] == seen[1]


@pytest.mark.parametrize("down,status", [("650", 302), ("650.01", 400)])
def test_the_highest_down_payment(app, admin, down, status):
    r = admin.post("/orders/new", data={**ORDER, "down_payment": down})
    assert r.status_code == status and ("Down payment is more than price + delivery fee." in r.text) == (status == 400)


# ---------- colours of the messages ----------

def _box(html):
    return re.findall(r'<div class="flash ([\w ]+)"', html)


def test_good_news_is_green_and_mistakes_are_red(app, admin):
    assert _box(admin.post("/orders/new", data=ORDER, follow_redirects=True).text) == ["good"]
    assert _box(admin.post("/orders/new", data={**ORDER, "price": "x"}).text) == ["bad"]
    assert _box(cancel(admin, 1, reason="").text) == ["bad"]
    assert _box(cancel(admin, 1, follow_redirects=True).text) == ["cancelled"]
    assert _box(admin.post("/products", data={"name": "", "price": "1"}).text) == ["bad"]
    assert _box(admin.get("/orders?from=2026-02-30").text) == ["bad"]
    assert _box(app.app.test_client().post("/login", data={"username": "admin", "password": "no"}).text) == ["bad brief"]    # floats
    admin.post("/products", data={"name": "Sago", "price": "50"})                   # a message not seen yet, and a mistake
    assert _box(admin.post("/products", data={"name": "Sago", "price": "50"}).text) == ["bad", "good"]


def test_deleted_product_leaves_the_order_form_but_not_the_past(app, admin):
    add_product(admin, "Leche flan", "120")
    _add(admin, order_date="2026-12-10")
    r = admin.post("/products/1/delete")
    assert r.status_code == 302
    assert "Gulaman</option>" not in admin.get("/orders/new").get_data(as_text=True)
    assert admin.post("/orders/new", data=ORDER).status_code == 400
    assert b'data-name="Gulaman"' not in admin.get("/orders").data                   # nor in the filter
    page = admin.get("/products").get_data(as_text=True)
    assert 'name="name" maxlength="60" value="Gulaman"' not in page and 'aria-label="Restore Gulaman"' in page
    # the past stays: the order, editing it, and the sales
    assert "2 × Gulaman" in admin.get("/orders/1").get_data(as_text=True)
    assert "Gulaman (deleted)</option>" in admin.get("/orders/1/edit").get_data(as_text=True)
    assert admin.post("/orders/1/edit", data={**ORDER, "order_date": "2026-12-10", "qty": "3", "status": "delivered"}).status_code == 302
    assert _stats(admin.get("/analytics?year=2026&month=12").get_data(as_text=True))["Most ordered products"] == [["Gulaman", "3"]]
    # its name is still taken, and says where to find it
    r = admin.post("/products", data={"name": "gulaman", "price": "5"})
    assert r.status_code == 400 and b"Restore it below instead" in r.data
    assert admin.post("/products/save", data={"id": "1", "name": "Gulaman", "price": "5"}).status_code == 404
    admin.post("/products/1/restore")
    assert "Gulaman</option>" in admin.get("/orders/new").get_data(as_text=True) and rows(app, "products")[0]["price"] == 300
    for what in ("delete", "restore"):
        assert admin.post(f"/products/99/{what}").status_code == 404


def test_deleted_products_have_pages(app, admin):
    with app.connect() as con:
        con.execute("INSERT INTO products (name, price, deleted_at) SELECT 'Gone ' || n, 5, '2026-12-22T10:00' FROM generate_series(1, 21) n")
    first, second = (admin.get(f"/products?deleted={n}").get_data(as_text=True) for n in (1, 2))
    assert first.count("Restore Gone") == 20 and second.count("Restore Gone") == 1 and "Page 2 of 2" in second
    assert 'aria-label="Delete Gulaman"' in second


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


def test_delivered_order_is_final(app, admin, viewer):
    """No Edit on the page, and the server refuses to change or cancel it, also from a page that was still open."""
    _add(admin)
    form = {**ORDER, "status": "confirmed", "status_was": "confirmed", "note": "changed"}
    for step in ("confirmed", "delivered"):
        html = admin.get("/orders/1").text
        assert "/orders/1/edit" in html
        viewer.post("/orders/1/status", data={"to": step})
    before = rows(app), rows(app, "order_items"), rows(app, "activity")
    html = admin.get("/orders/1").text
    assert "/orders/1/edit" not in html
    assert "Delivered orders can't be edited or cancelled." in html.replace("&#39;", "'")
    tries = [lambda: admin.get("/orders/1/edit")]
    for data in (form, {**form, "status": "cancelled", "cancel_reason": "x"}, {**form, "status": "pending", "status_was": "delivered"}, {**form, "price": "x"}):
        tries.append(lambda data=data: admin.post("/orders/1/edit", data=data))
    for send in tries:
        r = send()
        assert r.status_code == 302 and r.location.endswith("/orders/1")
        assert "this order is delivered" in admin.get("/orders/1").text
    assert (rows(app), rows(app, "order_items"), rows(app, "activity")) == before


def test_admin_marks_as_delivered_and_a_double_send_is_no_mistake(app, admin):
    _add(admin)
    done = {**ORDER, "status": "delivered", "status_was": "pending"}
    for says in ("order marked as delivered.", "Order updated."):
        assert admin.post("/orders/1/edit", data=done).status_code == 302
        html = admin.get("/orders/1").text
        assert says in html and "Nothing changed" not in html
    assert rows(app)[0]["status"] == "delivered"


def test_deleted_delivered_order_can_still_be_restored(app, admin):
    """Deleted before delivered orders became final."""
    _add(admin)
    _hide(app, 1)
    with app.connect() as con:
        con.execute("UPDATE orders SET status = 'delivered'")
    assert admin.post("/orders/1/restore").status_code == 302
    assert (rows(app)[0]["deleted_at"], rows(app)[0]["status"]) == (None, "delivered")


def test_new_order_is_always_pending(app, admin):
    _add(admin, status="delivered")
    assert rows(app)[0]["status"] == "pending"


def test_price_change_and_rename_leave_old_orders_alone(app, admin):
    _add(admin)
    admin.post("/products/save", data={"id": "1", "name": "Gulaman XL", "price": "500"})
    assert "2 × Gulaman <" in admin.get("/orders/1").get_data(as_text=True)
    assert 'name="price" value="300.00"' in admin.get("/orders/1/edit").get_data(as_text=True)
    admin.post("/orders/1/edit", data={**ORDER, "status": "confirmed"})
    assert rows(app)[0]["items"] == "2 × Gulaman" and rows(app)[0]["total"] == 600


def test_every_product_can_be_ordered(app, admin):
    """The "Can be ordered" tick is gone: a product hidden with it in an older version is back."""
    with app.connect() as con:
        con.execute("UPDATE products SET active = FALSE")
    assert "Gulaman</option>" in admin.get("/orders/new").text and "Can be ordered" not in admin.get("/products").text
    assert admin.post("/orders/new", data=ORDER).status_code == 302


@pytest.mark.parametrize("change", [{"name": ""}, {"name": "x" * 61}, {"name": " gulaman "}, {"price": ""},
                                    {"price": "0"}, {"price": "-1"}, {"price": "abc"}, {"price": "10000001"}])
def test_rejects_bad_product(app, admin, change):
    before = rows(app, "products")
    assert admin.post("/products", data={"name": "Sago", "price": "50", **change}).status_code == 400
    assert rows(app, "products") == before


def always_free(app, name):
    """A product that costs nothing, as the Products page could make them until 2026-12-24."""
    with app.connect() as con:
        con.execute("INSERT INTO products (name, price) VALUES (%s, 0)", (name,))


def test_a_product_needs_a_price(app, admin):
    """Free is ticked in the order now, not here. An old page that still sends its tick gets no free product either."""
    assert 'type="checkbox"' not in admin.get("/products").text
    for price in ("0", "0.00", ""):
        r = admin.post("/products", data={"name": "Cups", "price": price, "free": "1"})
        assert r.status_code == 400 and len(rows(app, "products")) == 1
    assert "Price of Cups must be more than 0." in admin.post("/products", data={"name": "Cups", "price": "0"}).text
    r = admin.post("/products/save", data={"id": "1", "name": "Gulaman", "price": "0", "free": "1"})
    assert r.status_code == 400 and "Price of Gulaman must be more than 0." in r.text
    assert rows(app, "products")[0]["price"] == 300


def test_a_product_that_was_free_does_not_block_the_page(app, admin):
    """There is one in the live data. It stays free until it gets a price; then there is no way back."""
    always_free(app, "Cups")
    html = admin.get("/products").text
    page = {k: re.findall(rf'name="{k}"[^>]* value="([^"]*)" ?(?:data-was-free )?(?:required)?>', html[html.index('class="products"'):]) for k in ("id", "was", "name", "price")}
    assert page["name"] == ["Cups", "Gulaman"] and page["price"] == ["0.00", "300.00"]
    save = lambda **kw: admin.post("/products/save", data={**page, **kw})
    price = lambda: {p["name"]: p["price"] for p in rows(app, "products")}
    assert save(price=["0.00", "310"]).status_code == 302 and price() == {"Cups": 0, "Gulaman": 310}      # the other one
    assert save(name=["Big cups", "Gulaman"], price=["0.00", "310"]).status_code == 302                    # its name
    assert price() == {"Big cups": 0, "Gulaman": 310}
    r = save(name=["", "Gulaman"], price=["5", "0"])                    # refused: the page still knows which one is free
    assert r.status_code == 400 and re.findall(r'value="([^"]*)" data-was-free', r.text) == ["5"]
    page = {"id": "2", "name": "Big cups"}
    assert save(price="5").status_code == 302 and price()["Big cups"] == 5
    assert save(price="0").status_code == 400 and price()["Big cups"] == 5


def test_order_with_a_free_product(app, admin):
    always_free(app, "Cups")
    _add(admin, product_id=["1", "2"], qty=["2", "20"], price=["300", "0"])
    assert rows(app)[0]["total"] == 600
    html = admin.get("/orders/1").text
    assert "20 × Cups</dt><dd>FREE</dd>" in re.sub(r"\s+</dt>", "</dt>", html)
    # editing keeps it free, also when the product has a price by now
    admin.post("/products/save", data={"id": "2", "name": "Cups", "price": "5"})
    edit = {**ORDER, "product_id": ["1", "2"], "qty": ["2", "10"], "price": ["300", "0"]}
    assert admin.post("/orders/1/edit", data=edit).status_code == 302
    assert rows(app)[0]["total"] == 600 and rows(app, "order_items")[-1]["unit_price"] == 0


def _lines(app):
    return [(ln["product_name"], ln["qty"], str(ln["unit_price"])) for ln in rows(app, "order_items")]


def test_some_paid_and_one_free_of_the_same_product(app, admin, viewer):
    both = {**ORDER, "product_id": ["1", "1", "1"], "qty": ["10", "1", "2"], "price": ["300", "0", "0.00"], "gift": ["", "1", "1"]}
    _add(admin, **both)
    (o,) = rows(app)
    assert o["items"] == "10 × Gulaman, 3 × Gulaman (free)" and o["total"] == 3000
    assert _lines(app) == [("Gulaman", 10, "300.00"), ("Gulaman", 3, "0.00")]
    html = re.sub(r"\s+", " ", viewer.get("/orders/1").text)
    assert "10 × Gulaman <span class=\"muted\">at ₱300.00</span></dt><dd>₱3,000.00</dd>" in html
    assert "3 × Gulaman </dt><dd>FREE</dd>" in html
    assert "Products: 10 × Gulaman, 3 × Gulaman (free)" in admin.get("/activity").text
    # opened and saved again: nothing changes
    form = admin.get("/orders/1/edit")
    assert re.findall(r'name="price" value="([^"]*)"', form.text)[:2] == ["300.00", "0.00"]
    assert admin.post("/orders/1/edit", data={**both, "seen": _hidden(form, "seen")}).status_code == 302
    assert rows(app)[0]["total"] == 3000 and len(rows(app, "activity")) == 1


def test_a_product_in_an_order_can_be_made_free_and_paid_again(app, admin):
    _add(admin, down_payment="0")
    free, paid = {**ORDER, "down_payment": "0", "price": "0", "gift": "1"}, {**ORDER, "down_payment": "0"}
    r = admin.post("/orders/1/edit", data={**free, "gift": ""})                             # 0, but Free is not ticked
    assert r.status_code == 400 and "The price of Gulaman is ₱300.00" in r.text and rows(app)[0]["total"] == 600
    assert admin.post("/orders/1/edit", data=free).status_code == 302
    assert rows(app)[0]["total"] == 0 and rows(app)[0]["items"] == "2 × Gulaman (free)"
    log = rows(app, "activity")[-1]["changes"]
    assert "Products: 2 × Gulaman → 2 × Gulaman (free)" in log and "Price: ₱600.00 → ₱0.00" in log
    # not free any more: at the product's own price of now, and no other
    admin.post("/products/save", data={"id": "1", "name": "Gulaman", "price": "400"})
    assert 'value="1" data-price="400.00"' in admin.get("/orders/1/edit").text
    for price in ("300", "0.01", "399.99", "-1", "x"):
        r = admin.post("/orders/1/edit", data={**paid, "price": price})
        assert r.status_code == 400 and "The price of Gulaman is ₱400.00 and can&#39;t be changed here" in r.text, price
        assert 'name="price" value="400.00"' in r.text and rows(app)[0]["total"] == 0
    assert admin.post("/orders/1/edit", data={**paid, "price": ""}).status_code == 302       # not sent: stays free
    assert rows(app)[0]["total"] == 0
    assert admin.post("/orders/1/edit", data={**paid, "price": "400"}).status_code == 302
    assert rows(app)[0]["total"] == 800 and rows(app)[0]["items"] == "2 × Gulaman"
    r = admin.post("/orders/1/edit", data={**paid, "price": "300"})                         # now it was sold at 400
    assert r.status_code == 400 and rows(app)[0]["total"] == 800


def test_free_products_still_need_a_total_that_makes_sense(app, admin):
    r = admin.post("/orders/new", data={**ORDER, "price": "0", "down_payment": "51"})
    assert r.status_code == 400 and "Down payment is more than price + delivery fee" in r.text and rows(app) == []
    _add(admin)                                                                             # 200 paid already
    r = admin.post("/orders/1/edit", data={**ORDER, "price": "0", "gift": "1"})
    assert r.status_code == 400 and "Down payment is more than price" in r.text and rows(app)[0]["total"] == 600
    _deliver(app)                                                                           # final: not even for free
    assert admin.post("/orders/1/edit", data={**ORDER, "price": "0", "gift": "1", "down_payment": "0"}).status_code == 302
    assert rows(app)[0]["total"] == 600


def test_without_scripts_another_product_on_a_free_row_is_not_free(app, admin):
    always_free(app, "Cups")
    _add(admin, product_id="2", price="0", down_payment="0")
    edit = {**ORDER, "price": "0.00", "gift": "", "down_payment": "0"}                       # what the form sends then
    r = admin.post("/orders/1/edit", data={**edit, "product_id": "1"})
    assert r.status_code == 400 and "The price of Gulaman is ₱300.00" in r.text and rows(app)[0]["total"] == 0
    assert admin.post("/orders/1/edit", data={**edit, "product_id": "2", "qty": "3"}).status_code == 302


@pytest.mark.parametrize("name, says", [("Sugar-free Gulaman", "1 × Sugar-free Gulaman (free)"), ("Freeze pop", "1 × Freeze pop (free)"),
                                        ("Plastic Cups FREE", "1 × Plastic Cups FREE")])
def test_a_free_product_is_always_marked_in_the_lists(app, admin, name, says):
    add_product(admin, name, "50")
    _add(admin, product_id="2", qty="1", price="0", down_payment="0")
    assert rows(app)[0]["items"] == says


def test_a_deleted_product_stays_on_an_order_that_has_it_for_free(app, admin):
    _add(admin, price="0", down_payment="0")
    admin.post("/products/1/delete")
    assert "Gulaman (deleted)" in admin.get("/orders/1/edit").text
    assert admin.post("/orders/1/edit", data={**ORDER, "price": "0", "down_payment": "0", "note": "x"}).status_code == 302
    assert rows(app)[0]["note"] == "x"


@pytest.mark.parametrize("name", ["123", "...", "0917 123 4567", "-", "٣٤"])
def test_names_need_a_letter(app, admin, name):
    assert admin.post("/orders/new", data={**ORDER, "customer_name": name}).status_code == 400
    assert admin.post("/products", data={"name": name, "price": "50"}).status_code == 400
    assert rows(app) == [] and len(rows(app, "products")) == 1


@pytest.mark.parametrize("name", ["Ñ", "7-Eleven", "José 2", "李"])
def test_names_with_a_letter_are_fine(app, admin, name):
    assert admin.post("/orders/new", data={**ORDER, "customer_name": name}).status_code == 302
    assert admin.post("/products", data={"name": name, "price": "50"}).status_code == 302


def test_form_and_server_agree_on_the_dates(app, admin):
    """The first and last day the date box allows are the first and last day the server takes."""
    first, last = re.search(r'name="order_date" min="([\d-]+)" max="([\d-]+)"', admin.get("/orders/new").text).groups()
    day = datetime.timedelta(days=1)
    for date, ok in ((first, True), (last, True), (datetime.date.fromisoformat(first) - day, False),
                     (datetime.date.fromisoformat(last) + day, False)):
        assert admin.post("/orders/new", data={**ORDER, "order_date": str(date)}).status_code == (302 if ok else 400), date


def test_product_rename_to_taken_name_and_missing_product(app, admin):
    add_product(admin, "Leche flan", "120")
    r = admin.post("/products/save", data={"id": "2", "name": "GULAMAN", "price": "1"})
    assert r.status_code == 400 and rows(app, "products")[1]["name"] == "Leche flan"
    assert admin.post("/products/save", data={"id": "99", "name": "Sago", "price": "1"}).status_code == 404
    assert admin.post("/products/save", data={}).status_code == 400


def test_one_save_changes_every_product_or_none(app, admin):
    add_product(admin, "Leche flan", "120")
    both = {"id": ["1", "2"], "name": ["Gulaman XL", "Flan"], "price": ["350", "130"]}
    before = rows(app, "products")
    r = admin.post("/products/save", data={**both, "price": ["350", "abc"]})
    assert r.status_code == 400 and rows(app, "products") == before
    assert b'value="Gulaman XL"' in r.data and b'value="abc"' in r.data         # typed values kept
    assert admin.post("/products/save", data={**both, "id": ["1", "99"]}).status_code == 404
    assert rows(app, "products") == before                                       # not half saved
    assert admin.post("/products/save", data=both).status_code == 302
    assert [(p["name"], p["price"]) for p in rows(app, "products")] == [("Gulaman XL", 350), ("Flan", 130)]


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
        con.execute("DROP TABLE order_items, products, accounts, activity, logins, schema_done")
        con.execute("ALTER TABLE orders DROP COLUMN address, DROP COLUMN form_id, DROP COLUMN deleted_at, DROP COLUMN discount")
        con.execute("INSERT INTO orders (customer_name, order_date, items, total) VALUES ('Old', '2026-12-22', 'x', 5)")
    mod = importlib.reload(app)
    mod.init_db()                                             # and again: every cold start runs it
    assert rows(mod)[0]["form_id"] is None
    assert rows(mod)[0]["customer_name"] == "Old" and rows(mod)[0]["address"] is None
    assert rows(mod, "products") == [] and rows(mod, "accounts") == [] and rows(mod, "activity") == []
    c = mod.app.test_client()
    c.post("/login", data={"username": "admin", "password": "admin-pass-1"})
    assert b"by (not recorded)" in c.get("/orders/1").data and b"Last change" not in c.get("/orders/1").data
    assert c.post("/orders/1/status", data={"to": "confirmed"}).status_code == 302           # an old order goes on as usual
    assert b"by admin" in c.get("/orders/1").data


def test_edit_missing_is_404(admin):
    assert admin.post("/orders/999/edit", data=ORDER).status_code == 404


def test_errors_are_normal_pages(app, admin, viewer, monkeypatch):
    """Same status code as before, but with the menu and a way back."""
    out = app.app.test_client()
    for c, url, code, text in [(admin, "/orders/999", 404, "may have been deleted"), (admin, "/nope", 404, "Not found"),
                               (viewer, "/orders/new", 403, "not allowed"), (admin, "/orders?q=%00", 400, "Something is wrong"),
                               (admin, "/logout", 405, "Something is wrong"), (out, "/nope", 404, "Not found")]:
        r = c.get(url)
        html = r.get_data(as_text=True)
        assert r.status_code == code and text in html and 'alt="Gulaman Express"></a>' in html, url
        assert ("Logout" in html) == (c is not out) and 'class="card' not in html      # app.js: a card is an order
        assert r.headers["Cache-Control"] == "no-store"
    assert "Allow" in admin.get("/logout").headers
    app.app.config["PROPAGATE_EXCEPTIONS"], app.app.testing = False, False
    monkeypatch.setattr(app, "db", lambda: 1 / 0)                                    # as when the database is away
    r = admin.get("/orders")
    assert r.status_code == 500 and b"Something went wrong" in r.data and b"ZeroDivision" not in r.data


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
    empty = "TRUNCATE orders, order_items, products, accounts, activity RESTART IDENTITY"
    admin.post("/accounts", data={"username": "ana.cruz", "password": "long-enough-0", "role": "viewer"})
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


def _names(html):
    """Customer names in the list, top to bottom."""
    return re.findall(r'class="name"><a [^>]*>([^<]*)</a>', html.get_data(as_text=True))


def _list(client, **filters):
    """Names on /orders. from_ = the "from" filter (from is a Python word)."""
    r = client.get("/orders", query_string={k.rstrip("_"): v for k, v in filters.items()})
    assert r.status_code == 200
    return _names(r)


def test_orders_are_newest_first_and_one_day_is_by_time(app, admin):
    for name, day, time in [("Untimed", "2026-12-10", ""), ("Blank", "2026-12-10", ""), ("Early", "2026-12-10", "08:00"),
                            ("Late", "2026-12-10", "17:00"),
                            ("Past", "2026-12-01", "09:00"), ("Next", "2027-01-05", "09:00"), ("Late 2", "2026-12-10", "17:00")]:
        _add(admin, customer_name=name, order_date=day, order_time=time)
    with app.connect() as con:                                # no time at all, as on very old rows
        con.execute("UPDATE orders SET order_time = NULL WHERE customer_name = 'Untimed'")
    assert _list(admin) == ["Next", "Late 2", "Late", "Early", "Blank", "Untimed", "Past"]
    assert _list(admin, from_="2026-12-10", to="2026-12-10") == ["Early", "Late", "Late 2", "Untimed", "Blank"]


def test_search(app, admin):
    _add(admin, customer_name="Future Fe")
    _add(admin, customer_name="Old Olga")
    assert _list(admin, q="olg") == ["Old Olga"]
    assert _list(admin, q="%") == _list(admin, q="_") == []      # literal, not wildcards


def test_date_range_and_status_filters(app, admin):
    for i, day in enumerate(["2026-12-01", "2026-12-15", "2026-12-31"], 1):
        _add(admin, customer_name=f"D{i}", order_date=day)
    admin.post("/orders/2/edit", data={**ORDER, "customer_name": "D2", "order_date": "2026-12-15", "status": "confirmed"})
    assert _list(admin, from_="2026-12-15") == ["D3", "D2"]
    assert _list(admin, to="2026-12-15") == ["D2", "D1"]
    assert _list(admin, from_="2026-12-02", to="2026-12-30") == ["D2"]
    assert _list(admin, status="confirmed") == ["D2"]
    assert _list(admin, status="nonsense") == ["D3", "D2", "D1"]
    assert _list(admin, from_="2026-12-15", status="pending", q="d") == ["D3"]


def test_wrong_dates_are_explained(app, admin):
    _add(admin, order_date="2026-12-15")
    bad = admin.get("/orders?from=2026-02-30&to=junk").get_data(as_text=True)
    assert "“From” is not a real date" in bad and "“To” is not a real date" in bad and "Ana" in bad
    swapped = admin.get("/orders?from=2026-12-31&to=2026-12-01").get_data(as_text=True)
    assert "“From” is after “To”" in swapped and "No orders match" in swapped
    assert "is after" not in admin.get("/orders?from=2026-12-15&to=2026-12-15").get_data(as_text=True)


def _quantities(html):
    """The box under the filters: {product: quantity}, or None when there is no box."""
    box = re.search(r'<section class="card totals".*?</section>', html, re.DOTALL)
    return box and dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", box[0]))


def test_product_filter_and_quantity_box(app, admin):
    add_product(admin, "Leche flan", "120")
    add_product(admin, "Sago", "50")
    _add(admin, customer_name="Both", product_id=["1", "2", "1"], qty=["2", "3", "4"], price=["300", "120", "300"])
    _add(admin, customer_name="Flan", product_id="2", qty="1500")
    _add(admin, customer_name="Sago", product_id="3", qty="7")
    _add(admin, customer_name="Gone", product_id="1", qty="100")
    admin.post("/orders/4/edit", data={**ORDER, "customer_name": "Gone", "qty": "100", "status": "cancelled", "cancel_reason": "x"})
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, items) VALUES ('Older', '2026-12-01', '3 trays')")

    def show(qs):
        r = admin.get("/orders?" + qs)
        return sorted(_names(r)), _quantities(r.get_data(as_text=True))
    everyone = ["Both", "Flan", "Gone", "Older", "Sago"]
    assert show("") == (everyone, None)                                      # no product chosen, no box
    assert show("status=pending&q=o") == (["Both", "Older", "Sago"], None)
    assert show("product=1") == (["Both", "Gone"], {"Gulaman": "6"})         # both lines, not the cancelled order
    assert show("product=1&product=2") == (["Both", "Flan", "Gone"], {"Gulaman": "6", "Leche flan": "1,503"})
    assert show("product=1&status=cancelled") == (["Gone"], {"Gulaman": "100"})
    assert show("product=3&q=both") == ([], {"Sago": "0"})
    assert show("product=1&product=2&q=both") == (["Both"], {"Gulaman": "6", "Leche flan": "3"})
    assert show("product=99&product=abc") == (everyone, None)
    html = admin.get("/orders?product=1").get_data(as_text=True)
    assert "Cancelled orders are not counted." in html
    assert "Cancelled orders only." in admin.get("/orders?product=1&status=cancelled").get_data(as_text=True)


def test_orders_pages(app, admin):
    with app.connect() as con:                                # 45 on one day and hour: only the id tells them apart
        for i in range(1, 46):
            oid = con.execute("INSERT INTO orders (customer_name, order_date, order_time, items, status) VALUES "
                              "(%s, '2026-12-10', '10:00', 'x', 'pending') RETURNING id", (f"N{i}",)).fetchone()["id"]
            con.execute("INSERT INTO order_items (order_id, product_id, product_name, unit_price, qty) "
                        "VALUES (%s, 1, 'Gulaman', 1, 2)", (oid,))
    pages = [_list(admin, page=n) for n in (1, 2, 3)]
    assert [len(p) for p in pages] == [20, 20, 5]
    assert [*pages[0], *pages[1], *pages[2]] == [f"N{i}" for i in range(45, 0, -1)]       # every order once, in order
    for junk in ("0", "-1", "abc", "", "1.5", "٢"):
        assert _list(admin, page=junk) == pages[0], junk
    for far in ("4", "999999999"):
        assert _list(admin, page=far) == pages[2], far
    html = admin.get("/orders?q=N&product=1&status=pending&from=2026-12-01&page=2").get_data(as_text=True)
    assert _quantities(html) == {"Gulaman": "90"}                      # all 45 orders, not the 20 shown
    links = [h.replace("&amp;", "&") for h in re.findall(r'<a class="btn" href="([^"]*page=[^"]*)"', html)]
    assert len(links) == 2 and "page=1" in links[0] and "page=3" in links[1]
    assert all(x in links[1] for x in ("q=N", "product=1", "status=pending", "from=2026-12-01"))
    assert len(_names(admin.get(links[1]))) == 5
    assert "Page 1 of" not in admin.get("/orders?q=N44").get_data(as_text=True)


def test_page_links_cannot_be_steered_by_extra_words_in_the_address(app, admin):
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, items) SELECT 'A', '2026-12-10', 'x' FROM generate_series(1, 21)")
    html = admin.get("/orders?_scheme=javascript&_external=1&_anchor=x&endpoint=logout").get_data(as_text=True)
    assert 'href="/orders?page=2"' in html


def test_dates_and_times_are_shown_the_local_way(app, admin, viewer):
    _add(admin, order_date="2026-12-05", order_time="17:00")
    _add(admin, order_date="2026-12-05", order_time="00:30")
    with app.connect() as con:
        con.execute("UPDATE orders SET created_at = '2026-12-01T09:05'")
    day = admin.get("/orders?from=2026-12-05&to=2026-12-05").get_data(as_text=True)
    assert "Orders &mdash; 12/05/2026" in day and "5:00 PM" in day and "12:30 AM" in day
    page = viewer.get("/orders/1").get_data(as_text=True)
    assert "<dt>Delivery date</dt><dd>12/05/2026</dd>" in page and "<dt>Delivery time</dt><dd>5:00 PM</dd>" in page
    assert "12/01/2026 9:05 AM" in page
    assert "2026-12-05" not in page and "17:00" not in page
    _add(admin, order_time="")
    assert "<dt>Delivery time</dt><dd>—</dd>" in viewer.get("/orders/3").text
    empty = admin.get("/orders?from=2026-12-06&to=2026-12-06").text
    assert "No orders yet." in empty and empty.split("<h1>")[1].count("12/06/2026") == 2             # heading, "Showing"
    r = admin.post("/orders/new", data={**ORDER, "order_date": "2323-12-31"})
    assert "Date 12/31/2323 looks wrong" in r.get_data(as_text=True)


def test_odd_old_dates_are_shown_as_they_are(app, viewer):
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, order_time, items, created_at) "
                    "VALUES ('Old', 'next week', 'noon', 'x', NULL)")
    for url in ("/orders", "/orders/1"):
        html = viewer.get(url).get_data(as_text=True)
        assert "next week" in html and "noon" in html


# ---------- analytics ----------

def _stats(html):
    """The page's tables as {heading: [[cell, ...], ...]}, bars left out."""
    import re
    out = {}
    for s in re.findall(r'<details class="stats"[^>]*>(.*?)</details>', html, re.DOTALL):
        body = s.split("<tbody>")[1] if "<tbody>" in s else ""
        out[re.search(r"<h2>(.*?)</h2>", s)[1]] = [
            [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.DOTALL)
             if "<svg" not in c] for r in re.findall(r"<tr.*?</tr>", body, re.DOTALL)]
    return out


def _deliver(app):
    with app.connect() as con:
        con.execute("UPDATE orders SET status='delivered' WHERE status='pending'")


def test_analytics_adds_up(app, admin):
    add_product(admin, "Leche flan", "120")
    dec = {"down_payment": "0", "delivery_fee": "75"}                      # neither is in the gross or the net
    _add(admin, **dec, order_date="2026-12-05", qty="3", price="0.10")
    _add(admin, **dec, order_date="2026-12-05", product_id=["1", "2"], qty=["1", "9"], price=["300", "99.99"])
    _add(admin, **{**dec, "down_payment": "100"}, order_date="2026-12-31", qty="1", price="1000")
    _add(admin, **dec, order_date="2026-11-30", qty="50", price="1")
    _add(admin, **dec, order_date="2027-12-05", qty="1", price="7")        # another year
    _deliver(app)
    for status in ("pending", "confirmed", "cancelled", "delivered"):      # none of these four: the last one is deleted
        _add(admin, **dec, order_date="2026-12-05", qty="99", price="1")
        with app.connect() as con:
            con.execute("UPDATE orders SET status=%s WHERE id=(SELECT max(id) FROM orders)", (status,))
    _hide(app, 9)
    html = admin.get("/analytics?year=2026&month=12").get_data(as_text=True)
    t = _stats(html)
    assert t["Most ordered products"] == [["Leche flan", "9"], ["Gulaman", "5"]]
    assert t["Day by day"] == [["12/05/2026", "2", "₱1,200.21", "₱1,200.21"], ["12/31/2026", "1", "₱1,000.00", "₱1,000.00"]]     # no costs yet: net = gross
    assert _sums(html, "period") == ["₱2,200.21", "₱2,200.21", "₱0", "3", "₱225"]
    assert _sums(html, "overall") == ["₱2,257.21", "₱2,257.21", "₱0", "5", "₱375"]      # every year
    html = admin.get("/analytics?from=2026-01-01&to=2026-12-31").text
    months = {r[0]: r[1:] for r in _stats(html)["Month by month"]}
    assert len(months) == 12 and months["Dec 2026"] == ["3", "₱2,200.21", "₱2,200.21"]
    assert months["Nov 2026"] == ["1", "₱50.00", "₱50.00"] and months["Jan 2026"] == ["0", "₱0.00", "₱0.00"]
    assert _sums(html, "period") == ["₱2,250.21", "₱2,250.21", "₱0", "4", "₱300"]


def _sums(html, part):
    """The numbers of a part of the page: gross, net, cost, orders, delivery fee."""
    return re.findall(r"<dd>(.*?)</dd>", re.search(rf'<section[^>]* id="{part}".*?</section>', html, re.DOTALL)[0])


def _period(admin, start, end):
    """(name, {choice: (first day, last day)}, the marked choices) of the analytics for these days."""
    html = admin.get("/analytics", query_string={"from": start, "to": end}).text
    links, marked = {}, []
    for first, last, rest, text in re.findall(r'<a [^>]*?href="/analytics\?from=([^&]*)&amp;to=([^"]*)"([^>]*)>([^<]*)</a>', html.split('id="period"')[0]):
        label = re.search(r'aria-label="([^"]*)"', rest)
        text = label[1] if label else f"{text} {first[:4]}" if len(text) == 3 else text        # Jan 2026
        links[text] = (first, last)
        if "aria-current" in rest:
            marked.append(text)
    return re.search(r'id="period-name">([^<]*)<', html)[1], links, marked


def test_analytics_by_day_month_year_or_dates(app, admin, monkeypatch):
    monkeypatch.setattr(app, "local_today", lambda: datetime.date(2026, 12, 25))
    name, links, marked = _period(admin, "2028-02-01", "2028-02-29")           # a leap year
    assert (name, marked) == ("February 2028", ["Feb 2028"])
    assert links["Previous month"] == ("2028-01-01", "2028-01-31") and links["Next month"] == ("2028-03-01", "2028-03-31")
    assert links["Feb 2027"] == ("2027-02-01", "2027-02-28") and links["Dec 2026"] == ("2026-12-01", "2026-12-31")
    assert [links[q] for q in ("Today", "Yesterday", "Last 7 days", "This month", "Last month", "This year")] == [
        ("2026-12-25",) * 2, ("2026-12-24",) * 2, ("2026-12-19", "2026-12-25"), ("2026-12-01", "2026-12-31"),
        ("2026-11-01", "2026-11-30"), ("2026-01-01", "2026-12-31")]
    name, links, marked = _period(admin, "2026-12-31", "2026-12-31")
    assert (name, marked) == ("12/31/2026", [])
    assert links["Previous day"] == ("2026-12-30",) * 2 and links["Next day"] == ("2027-01-01",) * 2
    assert _period(admin, "2026-12-25", "2026-12-25")[::2] == ("Today, 12/25/2026", ["Today"])
    name, links, marked = _period(admin, "2026-01-01", "2026-12-31")
    assert (name, marked) == ("2026", ["This year", "All of 2026"])
    assert links["Previous year"] == ("2025-01-01", "2025-12-31") and links["Next year"] == ("2027-01-01", "2027-12-31")
    name, links, marked = _period(admin, "2026-12-05", "2027-01-10")
    assert (name, marked) == ("12/05/2026 – 01/10/2027", []) and not [k for k in links if "Previous" in k or "Next" in k]
    assert "Previous year" not in _period(admin, "2021-01-01", "2021-12-31")[1]                          # no orders before it
    assert "Next month" not in _period(admin, "2028-12-01", "2028-12-31")[1]


def test_shortcuts_at_the_start_of_a_year(app, admin, monkeypatch):
    monkeypatch.setattr(app, "local_today", lambda: datetime.date(2027, 1, 1))
    links = _period(admin, "2027-01-01", "2027-01-31")[1]
    assert links["Yesterday"] == ("2026-12-31",) * 2 and links["Last 7 days"] == ("2026-12-26", "2027-01-01")
    assert links["Last month"] == ("2026-12-01", "2026-12-31") and links["This year"] == ("2027-01-01", "2027-12-31")


def test_only_years_that_matter_are_offered(app, admin, monkeypatch):
    monkeypatch.setattr(app, "local_today", lambda: datetime.date(2026, 12, 25))
    years = lambda *days: [k[7:] for k in _period(admin, *days)[1] if k.startswith("All of")]
    december = ("2026-12-01", "2026-12-31")
    assert years(*december) == ["2026"]
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, items, status) VALUES ('A', '2024-05-01', 'x', 'delivered'), "
                    "('B', '2027-01-05', 'x', 'delivered'), ('C', '2022-05-01', 'x', 'cancelled'), ('D', 'next week', 'x', 'delivered')")
    assert years(*december) == ["2024", "2025", "2026", "2027"]                # not the cancelled one, nor a date that is none
    assert years("2028-01-01", "2028-01-31")[-1] == "2028"                     # and always the one that is shown


def test_a_list_in_the_address_is_open(app, admin):
    opened = lambda qs: re.findall(r'id="(\w+)" open', admin.get("/analytics?" + qs).text)
    assert opened("") == ["top"] and opened("days=1") == ["top", "days"] and opened("free=2") == ["top", "free"]


def test_analytics_open_on_this_month(app, admin, monkeypatch):
    monkeypatch.setattr(app, "local_today", lambda: datetime.date(2027, 2, 10))
    for url in ("/analytics", "/analytics?from=&to=", "/analytics?year=2050&month=1", "/analytics?year=1&month=1", "/analytics?month=13"):
        html = admin.get(url).text
        assert 'id="period-name">February 2027<' in html and 'class="flash' not in html, url


@pytest.mark.parametrize("start,end,says", [
    ("2026-12-31", "2026-12-01", "“From” is after “To”. Swap the two dates."),
    ("2026-12-01", "", "Choose both dates"), ("", "2026-12-01", "Choose both dates"),
    ("2026-02-30", "2026-12-01", "“From” is not a real date"), ("2026-12-01", "soon", "“To” is not a real date"),
    ("0001-01-01", "9999-12-31", "Choose dates from 01/01/2021 to 12/31/2028."), ("2020-12-31", "2021-01-01", "Choose dates from")])
def test_analytics_refuse_wrong_dates(app, admin, monkeypatch, start, end, says):
    monkeypatch.setattr(app, "local_today", lambda: datetime.date(2026, 12, 25))
    html = admin.get("/analytics", query_string={"from": start, "to": end}).text
    assert says in html and html.count('class="flash bad') == 1 and 'id="period-name">December 2026<' in html


def test_everything_in_the_analytics_follows_the_dates(app, admin):
    plain = {"down_payment": "0", "delivery_fee": "0"}
    for date, qty in (("2026-12-04", "1"), ("2026-12-05", "2"), ("2027-01-10", "3"), ("2027-01-11", "4")):
        _add(admin, **plain, order_date=date, customer_name="On " + date, product_id=["1", "1"], qty=[qty, "1"], price=["300", "0"])
    _deliver(app)
    html = admin.get("/analytics?from=2026-12-05&to=2027-01-10").text          # both of these days are in it
    t = _stats(html)
    assert _sums(html, "period") == ["₱1,500", "₱1,500", "₱0", "2", "₱0"] and _sums(html, "overall")[3] == "4"
    assert t["Most ordered products"] == [["Gulaman", "7"]]
    assert [r[1] for r in t["Orders with free products"]] == ["On 2026-12-05", "On 2027-01-10"]
    assert [r[0] for r in t["Day by day"]] == ["12/05/2026", "01/10/2027"]
    assert len(re.findall(r'data-says="[0-9/]+: ', html)) == 37
    html = admin.get("/analytics?from=2026-12-05&to=2026-12-05").text          # one day: a plot of one bar says nothing
    assert _sums(html, "period") == ["₱600", "₱600", "₱0", "1", "₱0"] and 'class="plot"' not in html
    html = admin.get("/analytics?from=2026-12-05&to=2027-02-05").text          # 63 days: by month
    assert _stats(html)["Month by month"] == [
        ["Dec 2026", "1", "₱600.00", "₱600.00"], ["Jan 2027", "2", "₱2,100.00", "₱2,100.00"], ["Feb 2027", "0", "₱0.00", "₱0.00"]]
    assert "Of the first and last month, only the chosen days count." in html
    assert '<th scope="row"><a href="/analytics?from=2026-12-01&amp;to=2026-12-31">' in html       # a month opens that month


def test_analytics_long_ranges_have_pages(app, admin):
    _add(admin, order_date="2027-01-05")
    _deliver(app)
    html = admin.get("/analytics?from=2026-01-01&to=2027-12-31&days=2").text
    assert [r[0] for r in _stats(html)["Month by month"]][::11] == ["Jan 2027", "Dec 2027"]
    assert "Page 2 of 2" in html and re.findall(r"<text[^>]*>(20[0-9]+)<", html) == ["2026", "2027"]     # years under the bars


def test_analytics_lists_orders_with_free_products(app, admin):
    url = "/analytics?year=2026&month=12"
    assert "No free products delivered." in admin.get(url).text
    always_free(app, "Cups FREE")
    plain = {"down_payment": "0", "delivery_fee": "0"}
    _add(admin, **plain, customer_name="Zoe", order_date="2026-12-09", product_id=["1", "1", "2"], qty=["10", "1", "1200"], price=["300", "0", "0"])
    _add(admin, **plain, customer_name="Ana", order_date="2026-12-05", price="0")
    _add(admin, **plain, customer_name="Paid", order_date="2026-12-05", qty="1")
    _add(admin, **plain, customer_name="January", order_date="2027-01-05", price="0")
    _deliver(app)
    for status in ("pending", "confirmed", "cancelled", "delivered"):      # none of these four: the last one is deleted
        _add(admin, **plain, customer_name="Not this", order_date="2026-12-05", price="0")
        with app.connect() as con:
            con.execute("UPDATE orders SET status=%s WHERE id=(SELECT max(id) FROM orders)", (status,))
    _hide(app, 8)
    html = admin.get(url).text
    t = _stats(html)
    assert t["Orders with free products"] == [["12/05/2026", "Ana", "2 × Gulaman"],
                                                        ["12/09/2026", "Zoe", "1 × Gulaman, 1,200 × Cups FREE"]]
    assert '<a href="/orders/1">Zoe</a>' in html
    assert t["Day by day"] == [["12/05/2026", "2", "₱300.00", "₱300.00"], ["12/09/2026", "1", "₱3,000.00", "₱3,000.00"]]
    # its own pages, and the other lists keep theirs
    for n in range(11):
        _add(admin, **plain, customer_name=f"C{n:02}", order_date="2026-12-20", price="0")
    _deliver(app)
    html = admin.get(url + "&top=1&days=1").text
    assert len(_stats(html)["Orders with free products"]) == 10
    (link,) = [h.replace("&amp;", "&") for h in re.findall(r'href="(/analytics\?[^"]*#free)"', html)]
    assert "free=2" in link and "top=" not in link and "days=" not in link      # only pages past the first
    assert [r[1] for r in _stats(admin.get(link).text)["Orders with free products"]][-1] == "C10"
    for junk in ("&free=99", "&free=0", "&free=x"):
        assert _stats(admin.get(url + junk).text)["Orders with free products"]


def test_the_delivery_fee_is_shown_but_not_in_the_sales(app, admin):
    for _ in range(3):
        _add(admin, order_date="2026-12-05")
    _deliver(app)
    html = admin.get("/analytics?year=2026&month=12").text
    assert _stats(html)["Day by day"] == [["12/05/2026", "3", "₱1,800.00", "₱1,800.00"]] and html.count("<dd>₱1,800</dd>") == 4
    assert html.count("<dt>Delivery fee</dt><dd>₱150</dd>") == 2          # overall and the chosen dates
    assert re.findall("<dt>(.*?)</dt>", html) == ["Gross", "Net", "Cost", "Orders", "Delivery fee"] * 2
    assert "12/05/2026: ₱1,800.00, 3 orders" in html
    assert "/orders?from=2026-12-05&amp;to=2026-12-05&amp;status=delivered" in html      # the day opens what was counted


def test_analytics_empty_month_and_orders_from_before_products(app, admin):
    html = admin.get("/analytics?year=2026&month=12").get_data(as_text=True)
    assert "No sales." in html and "No products delivered." in html
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, items, total, status) VALUES "
                    "('Old', '2026-12-05', 'x', 900, 'delivered'), ('No price', '2026-12-06', 'x', NULL, 'delivered'), "
                    "('No status', '2026-12-07', 'x', 5, NULL)")
    t = _stats(admin.get("/analytics?year=2026&month=12").get_data(as_text=True))
    assert t["Day by day"] == [["12/05/2026", "1", "₱900.00", "₱900.00"], ["12/06/2026", "1", "₱0.00", "₱0.00"]]


def test_analytics_lists_have_pages(app, admin):
    with app.connect() as con:
        for n in range(1, 24):                                  # 23 products and 23 days; product n was ordered n times
            pid = con.execute("INSERT INTO products (name, price) VALUES (%s, 1) RETURNING id", (f"P{n:02}",)).fetchone()["id"]
            oid = con.execute("INSERT INTO orders (customer_name, order_date, items, total, status) VALUES ('A', %s, 'x', %s, 'delivered') "
                              "RETURNING id", (f"2026-12-{n:02}", n)).fetchone()["id"]
            con.execute("INSERT INTO order_items (order_id, product_id, product_name, unit_price, qty) "
                        "VALUES (%s, %s, 'x', 1, %s)", (oid, pid, n))
    def page(qs):
        html = admin.get("/analytics?year=2026&month=12" + qs).get_data(as_text=True)
        t = _stats(html)
        return html, [r[0] for r in t["Most ordered products"]], [r[0] for r in t["Day by day"]]
    html, top, days = page("")
    assert top == [f"P{n:02}" for n in range(23, 13, -1)] and days == [f"12/{n:02}/2026" for n in range(1, 11)]
    assert html.count("Page 1 of 3") == 2 and "<dd>₱276</dd>" in html              # the totals still count every page
    html, top, days = page("&top=3&days=2")
    assert top == ["P03", "P02", "P01"] and days == [f"12/{n:02}/2026" for n in range(11, 21)]
    links = [h.replace("&amp;", "&") for h in re.findall(r'href="(/analytics\?[^"]*#(?:top|free|days))"', html)]
    assert len(links) == 3                                                    # each list keeps the other one's page
    for href in links:
        assert "from=2026-12-01" in href and "to=2026-12-31" in href and ("days=2" in href) == href.endswith("#top")
        assert ("top=3" in href) == href.endswith("#days") and admin.get(href).status_code == 200
    assert [float(w) for w in re.findall(r'<rect width="([^"]*)"', html)] == [13.04, 8.7, 4.35]   # against the best, not the page
    for junk in ("&top=99&days=99", "&top=0&days=-1", "&top=x&days="):
        assert page(junk)[1] and page(junk)[2]
    assert page("&top=99")[1] == ["P03", "P02", "P01"]


def test_plots_match_the_amounts(app, admin):
    for date, price in (("2028-02-01", "1000"), ("2028-02-29", "4000"), ("2028-02-29", "500"), ("2028-05-10", "0.10")):
        _add(admin, order_date=date, qty="1", price=price, down_payment="0", delivery_fee="0")
    with app.connect() as con:                                                 # older than the form accepts is fine here
        con.execute("UPDATE orders SET status=CASE WHEN total=500 THEN 'cancelled' ELSE 'delivered' END")
    html = admin.get("/analytics?year=2028&month=2").get_data(as_text=True)
    daily = html.split('<div class="plot">')[1].split("</section>")[0]
    says = re.findall(r'data-says="([^"]*)"', daily)
    assert len(says) == 29 and says[0] == "02/01/2028: ₱1,000.00, 1 order"          # every day, leap year included
    assert says[28] == "02/29/2028: ₱4,000.00, 1 order" and says[1] == "02/02/2028: ₱0.00, 0 orders"
    high = [float(h) - 4 for h in re.findall(r'class="mark"[^>]* height="([^"]*)"', daily)]
    assert high == [44.0, 176.0]                                                   # 1,000 is a quarter of 4,000
    assert re.findall(r"<text[^>]*>(₱[^<]*)<", daily) == ["₱0", "₱1k", "₱2k", "₱3k", "₱4k"]
    assert re.findall(r'y="206">([^<]*)<', daily) == ["1", "5", "10", "15", "20", "25"]
    monthly = admin.get("/analytics?from=2028-01-01&to=2028-12-31").text.split('<div class="plot">')[1]
    says = re.findall(r'data-says="([^"]*)"', monthly.split("</section>")[0])
    assert len(says) == 12 and says[1] == "February 2028: ₱5,000.00, 2 orders"
    high = [float(h) - 4 for h in re.findall(r'class="mark"[^>]* height="([^"]*)"', monthly.split("</section>")[0])]
    assert high == [176.0, 2.0]                                                    # ten centavos can still be seen
    empty = admin.get("/analytics?year=2027&month=5").get_data(as_text=True)
    assert 'class="plot"' not in empty


@pytest.mark.parametrize("most", ["0.01", "1", "4", "5", "5.01", "12", "99.99", "100", "10800", "123456.78", "99999999.99"])
def test_plot_side_covers_the_highest_bar(app, most):
    from decimal import Decimal
    p = app.plot([("1", "x", Decimal(0)), ("2", "y", Decimal(most))], .7)
    assert 2 <= len(p["lines"]) <= 6 and p["lines"][0] == (188, "₱0") and p["lines"][-1][0] == 12
    assert not any(text.endswith(".0k") or len(text) > 7 for _, text in p["lines"])
    assert p["bars"][0]["high"] == 0 and 2 <= p["bars"][1]["high"] <= 176


def test_can_be_installed_on_a_phone(app):
    """The manifest and every icon it names exist, at the size it says, without logging in."""
    import json
    import struct
    c = app.app.test_client()
    page = c.get("/login").get_data(as_text=True)
    assert 'rel="manifest" href="/static/manifest.json"' in page
    icons = [(i["src"], i["sizes"]) for i in json.loads(c.get("/static/manifest.json").data)["icons"]]
    for src, size in [*icons, ("/static/icon-180.png", "180x180")]:
        png = c.get(src).data
        assert "{}x{}".format(*struct.unpack(">II", png[16:24])) == size
    assert 'rel="apple-touch-icon" href="/static/icon-180.png"' in page


def test_calendar_day_opens_that_day(app, admin):
    _add(admin, customer_name="Ana", order_date="2026-12-10")
    _add(admin, customer_name="Ben", order_date="2026-12-11")
    assert b'href="/calendar?day=2026-12-10"' in admin.get("/calendar?year=2026&month=12").data
    assert b"See all" not in admin.get("/calendar?day=2026-12-10").data          # one order: the card has it already
    for n in range(5):
        _add(admin, customer_name=f"More {n}", order_date="2026-12-11")
    assert b'href="/orders?from=2026-12-11&amp;to=2026-12-11"' in admin.get("/calendar?day=2026-12-11").data
    html = admin.get("/orders?from=2026-12-10&to=2026-12-10")
    assert _names(html) == ["Ana"]


def test_products_filter_says_what_is_ticked(app, admin):
    def said(qs=""):
        return re.search(r'<span id="picked">(.*?)</span>', admin.get("/orders" + qs).get_data(as_text=True))[1]
    with app.connect() as con:
        pid = con.execute("INSERT INTO products (name, price) VALUES ('Sago & <b>', 1) RETURNING id").fetchone()["id"]
    assert said() == "All products" and said("?product=999") == "All products"
    assert said(f"?product={pid}") == "Sago &amp; &lt;b&gt;"
    assert said(f"?product={pid}&product=1") == "Gulaman, Sago &amp; &lt;b&gt;"


def _card(resp):
    """The orders card under the calendar: (heading, names, all of its text)."""
    html = resp.get_data(as_text=True).split('<section class="card dayorders"')[1].split("</section>")[0]
    names = re.findall(r'<a href="/orders/\d+(?:/edit)?">(.*?)</a>', html)
    return re.search(r"<h2>(.*?)</h2>", html)[1], names, " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_calendar_card_shows_the_day_tapped(app, admin, viewer):
    for n in range(7):
        _add(admin, customer_name=f"C{n}", order_date="2026-12-10", order_time=f"{17 - n:02}:00")
    _add(admin, customer_name="No time", order_date="2026-12-11", order_time="")
    _add(admin, customer_name="Early", order_date="2026-12-11", order_time="08:00")
    r = admin.get("/calendar?day=2026-12-10")
    title, names, text = _card(r)
    assert title == "Orders on 12/10/2026" and names == ["C6", "C5", "C4", "C3", "C2"]          # by time, five at most
    assert "11:00 AM" in text and "See all 7 orders" in text and "2 × Gulaman" in text
    html = r.get_data(as_text=True)
    assert "December 2026</h1>" in html and html.count('aria-current="date"') == 1
    assert 'href="/orders/new?date=2026-12-10"' in html and 'href="/orders/1"' not in html
    assert 'href="/orders/7"' in html and "/edit" not in html                                 # details first, for admins too
    title, names, text = _card(viewer.get("/calendar?day=2026-12-11"))
    assert names == ["Early", "No time"] and "See all" not in text and "/orders/new" not in viewer.get("/calendar?day=2026-12-11").text
    assert b'href="/orders/9"' in viewer.get("/calendar?day=2026-12-11").data                  # to read, not to edit
    title, names, text = _card(admin.get("/calendar?day=2026-12-12"))
    assert (title, names) == ("Orders on 12/12/2026", []) and "No orders yet." in text and text.count("12/12/2026") <= 1


def test_calendar_card_starts_with_upcoming_orders(app, admin):
    import datetime
    assert "No upcoming orders" in _card(admin.get("/calendar"))[2]
    today = app.local_today()
    def on(days):
        return (today + datetime.timedelta(days=days)).isoformat()
    for name, days, time, status in [("Past", -1, "10:00", "pending"), ("Later", 3, "09:00", "pending"),
                                     ("Tomorrow", 1, "", "confirmed"), ("Done", 0, "09:00", "delivered"),
                                     ("Off", 0, "09:00", "cancelled"), ("Tonight", 0, "19:00", "pending"),
                                     ("Noon", 0, "12:00", "pending"), ("Next", 40, "", "pending"), ("Last", 41, "", "pending")]:
        _add(admin, customer_name=name, order_date=on(days), order_time=time)
        with app.connect() as con:
            con.execute("UPDATE orders SET status=%s WHERE customer_name=%s", (status, name))
    title, names, text = _card(admin.get("/calendar"))
    assert title == "Upcoming orders" and names == ["Noon", "Tonight", "Tomorrow", "Later", "Next"]
    assert app.mdy(on(0)) in text and app.mdy(on(40)) in text
    assert _card(admin.get("/calendar?year=2027&month=5"))[1] == names          # also while looking at another month
    for junk in ("x", "2026-02-30", "0001-01-01", "9999-12-31", "2026-12-10' OR 1=1"):
        assert admin.get("/calendar", query_string={"day": junk}).status_code == 200, junk


def test_products_pages_save_only_the_page_shown(app, admin):
    with app.connect() as con:
        con.execute("INSERT INTO products (name, price) SELECT 'P' || lpad(n::text, 2, '0'), 10 FROM generate_series(1, 24) n")
    html = admin.get("/products?page=2").get_data(as_text=True)
    ids = re.findall(r'name="id" value="(\d+)"', html)
    assert len(ids) == 5 and 'action="/products/save?page=2"' in html and "Page 2 of 2" in html
    data = {"id": ids, "name": [f"New {i}" for i in ids], "price": ["99"] * 5}
    r = admin.post("/products/save?page=2", data={**data, "price": ["99", "0", "99", "99", "99"]})
    assert r.status_code == 400 and b"Page 2 of 2" in r.data and b'value="New ' in r.data
    r = admin.post("/products/save?page=2", data=data)
    assert r.status_code == 302 and r.location.endswith("/products?page=2")
    assert sum(p["price"] == 99 for p in rows(app, "products")) == 5
    for junk in ("0", "abc", "99"):
        assert admin.get("/products", query_string={"page": junk}).status_code == 200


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
    assert 'name="delivery_fee" value="0"' in html and 'name="down_payment" value="0"' in html
    assert "placeholder" not in html


def test_new_orders_start_from_the_calendar_only(app, admin):
    assert b"/orders/new" in admin.get("/calendar").data
    for url in ("/orders", "/orders?from=2026-12-22&to=2026-12-22", "/products", "/analytics"):
        assert b"/orders/new" not in admin.get(url).data, url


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


def test_every_icon_and_picture_exists(app):
    """The tab icon, phone icons and logos a page asks for are really there."""
    client = app.app.test_client()
    html = client.get("/login").text
    files = set(re.findall(r'(?:href|src)="(/static/[^"]+)"', html)) | {i["src"] for i in client.get("/static/manifest.json").get_json(force=True)["icons"]}
    assert {"/static/favicon.svg", "/static/favicon.png", "/static/icon-180.png", "/static/logo.webp"} <= files
    for f in files:
        r = client.get(f)
        assert r.status_code == 200 and r.data, f


def test_menu_marks_the_page_that_is_open(app, admin, viewer):
    _add(admin)
    oid = rows(app)[0]["id"]
    for url, word in (("/calendar", "Calendar"), ("/orders", "Orders"), (f"/orders/{oid}", "Orders"), (f"/orders/{oid}/edit", "Orders"),
                      ("/orders/new", "Orders"), ("/products", "Products"), ("/analytics", "Analytics"), ("/accounts", "Accounts"),
                      ("/activity", "Activity")):
        assert re.findall(r'aria-current="page">(\w+)</a>', admin.get(url).text) == [word], url
    assert re.findall(r'aria-current="page">(\w+)</a>', viewer.get("/orders").text) == ["Orders"]


def test_every_question_says_what_yes_does(app, admin, viewer):
    """The question box shows data-confirm, data-more and names its button after data-yes."""
    _add(admin)
    admin.post("/accounts", data={"username": "ana", "password": "long-enough-1", "role": "viewer"})
    detail = f"/orders/{rows(app)[0]['id']}"
    for who, url, yes in ((viewer, detail, "Mark as processing"), (admin, "/products", "Delete"), (admin, "/accounts", "Turn off")):
        forms = re.findall(r"<form[^>]*data-confirm=[^>]*>", who.get(url).text)
        assert forms, url
        for f in forms:
            assert f'data-yes="{yes}"' in f and re.search(r'data-confirm="[^"]+\?"', f) and re.search(r'data-more="[^"]+\."', f), f


def test_detail_has_no_inline_js(app, admin):
    _add(admin)
    html = admin.get(f"/orders/{rows(app)[0]['id']}").data
    assert b"onsubmit" not in html and b"onclick" not in html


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
