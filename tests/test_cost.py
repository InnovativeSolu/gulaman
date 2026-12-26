"""Product cost: gross sales minus the cost of the products = net."""
import re
from decimal import Decimal

import pytest
from conftest import ORDER, cancel
from test_app import _stats, add_product, rows


def cost_of(app, name="Gulaman"):
    return next(p["cost"] for p in rows(app, "products") if p["name"] == name)


def line_costs(app):
    return [ln["unit_cost"] for ln in sorted(rows(app, "order_items"), key=lambda ln: ln["id"])]


def was(html):
    return re.findall(r'name="was" value="([^"]*)"', html)


def save(admin, cost, pid="1", name="Gulaman", price="300", seen=None, **more):
    """The Products page with one product on it; seen = its code when the page was opened (now, if left out)."""
    if seen is None:
        html = admin.get("/products").text
        seen = dict(zip(re.findall(r'name="id" value="(\d+)"', html), was(html), strict=True))[pid]
    return admin.post("/products/save", data={"id": pid, "name": name, "price": price, "cost": cost, "was": seen, **more})


def order(admin, **kw):
    r = admin.post("/orders/new", data={**ORDER, "order_date": "2026-12-05", **kw})
    assert r.status_code == 302, r.text


def deliver(app):
    with app.connect() as con:
        con.execute("UPDATE orders SET status = 'delivered' WHERE status IN ('pending', 'confirmed')")


def tiles(admin, qs="year=2026&month=12", part="period"):
    """The amounts of the asked days (or part="overall") by name, and the page."""
    html = admin.get("/analytics?" + qs).text
    section = re.search(rf'<section[^>]* id="{part}".*?</section>', html, re.DOTALL)[0]
    return dict(re.findall(r'<dt>(.*?)</dt><dd>(.*?)</dd>', section)), html


def last_log(app):
    a = max(rows(app, "activity"), key=lambda a: a["id"])
    return a["action"], a["name"], a["changes"]


def test_net_is_gross_minus_cost(app, admin):
    add_product(admin, "Leche flan", "120")
    save(admin, "180.50"); save(admin, "70", pid="2", name="Leche flan", price="120")
    order(admin, product_id=["1", "2"], qty=["2", "3"], price=["300", "120"], delivery_fee="50")       # 960, cost 571
    order(admin, qty="1", down_payment="0")                                                            # 300, cost 180.50
    order(admin, order_date="2026-11-30", qty="1", down_payment="0")                                   # last month
    deliver(app)
    order(admin, customer_name="Not delivered yet", qty="5")
    t, html = tiles(admin)
    assert t == {"Gross": "₱1,260", "Net": "₱508.50", "Cost": "₱751.50", "Orders": "2", "Delivery fee": "₱100"}      # only shown
    assert _stats(html)["Day by day"] == [["12/05/2026", "2", "₱1,260.00", "₱508.50"]]
    t, html = tiles(admin, "from=2026-01-01&to=2026-12-31")
    assert t == {"Gross": "₱1,560", "Net": "₱628", "Cost": "₱932", "Orders": "3", "Delivery fee": "₱150"}
    assert _stats(html)["Month by month"][10:] == [["Nov 2026", "1", "₱300.00", "₱119.50"], ["Dec 2026", "2", "₱1,260.00", "₱508.50"]]
    assert 'id="no-cost"' not in html


def test_an_order_keeps_the_cost_of_when_it_was_made(app, admin):
    save(admin, "100"); order(admin)
    save(admin, "150"); order(admin)
    assert line_costs(app) == [100, 150]
    assert admin.post("/orders/1/edit", data={**ORDER, "order_date": "2026-12-05", "qty": "9", "note": "more"}).status_code == 302
    assert sorted(line_costs(app)) == [100, 150]                              # editing the first one does not make it 150
    add_product(admin, "Sago", "50"); save(admin, "20", pid="2", name="Sago", price="50")
    admin.post("/orders/1/edit", data={**ORDER, "order_date": "2026-12-05", "product_id": ["1", "2"], "qty": ["9", "1"], "price": ["300", "50"], "gift": ["", ""]})
    assert sorted(line_costs(app)) == [20, 100, 150]                          # a product added now has the cost of now


def test_the_first_cost_also_counts_for_orders_already_made(app, admin):
    order(admin); order(admin); deliver(app)
    t, html = tiles(admin)
    assert (t["Cost"], t["Net"]) == ("₱0", "₱1,200")
    note = re.search(r'id="no-cost">(.*?)</p>', html, re.DOTALL)[1]
    assert "The net, overall and for December 2026, is too high." in note and "Gulaman" in note
    before = [{**o} for o in rows(app)]
    save(admin, "100")
    assert last_log(app) == ("changed", "Gulaman", "Cost: empty → ₱100.00\nCost in 2 orders already made: empty → ₱100.00")
    t, html = tiles(admin)
    assert (t["Cost"], t["Net"]) == ("₱400", "₱800") and 'id="no-cost"' not in html
    assert rows(app) == before                                                # the orders themselves are as they were


@pytest.mark.parametrize("more", [{}, {"past": "1"}])
def test_a_new_cost_never_changes_an_order_already_made(app, admin, more):
    """past = the tick "Use this cost in orders already made too", which there was until 2026-12-26: an old page can still send it."""
    save(admin, "100"); order(admin); order(admin); deliver(app)
    order(admin, customer_name="Not delivered yet")
    def analytics():
        return admin.get("/analytics?year=2026&month=12").text.split("<h1>Analytics</h1>")[1]          # without the messages above it
    lines, orders, page = rows(app, "order_items"), rows(app), analytics()
    assert line_costs(app) == [100, 100, 100] and tiles(admin)[0]["Cost"] == "₱400"
    for cost in ("250", "0", "99.50"):
        assert save(admin, cost, **more).status_code == 302 and cost_of(app) == Decimal(cost)
        assert rows(app, "order_items") == lines and rows(app) == orders
        assert analytics() == page
    assert last_log(app) == ("changed", "Gulaman", "Cost: ₱0.00 → ₱99.50")
    n = len(rows(app, "activity"))
    save(admin, "99.50", **more)                                              # the same cost again
    assert rows(app, "order_items") == lines and len(rows(app, "activity")) == n
    assert 'name="past"' not in admin.get("/products").text


def test_cost_may_be_empty_until_it_is_known_and_0_is_known(app, admin):
    assert admin.post("/products", data={"name": "Cups", "price": "5", "cost": ""}).status_code == 302 and cost_of(app, "Cups") is None
    assert admin.post("/products", data={"name": "Ice", "price": "5", "cost": "2.50"}).status_code == 302 and str(cost_of(app, "Ice")) == "2.50"
    assert last_log(app) == ("created", "Ice", "Price: ₱5.00\nCost: ₱2.50")
    save(admin, "0")
    assert cost_of(app) == 0 and last_log(app)[2] == "Cost: empty → ₱0.00"
    order(admin); deliver(app)
    assert 'id="no-cost"' not in tiles(admin)[1]
    r = save(admin, "")
    assert r.status_code == 400 and "Type the cost of Gulaman, or 0 if it costs nothing." in r.text and cost_of(app) == 0


@pytest.mark.parametrize("cost", ["-1", "abc", "1.234", "10000001", "1e3", "٣", "NaN"])
def test_refuses_a_wrong_cost(app, admin, cost):
    before = rows(app, "products")
    r = save(admin, cost)
    assert r.status_code == 400 and "Cost of Gulaman must be a number" in r.text and f'name="cost" value="{cost}"' in r.text
    assert admin.post("/products", data={"name": "Sago", "price": "50", "cost": cost}).status_code == 400
    assert rows(app, "products") == before


def test_a_products_page_from_before_costs_never_wipes_one(app, admin):
    """Someone may have the page open during the update. It sends no cost, and codes from before there were any."""
    old = {"id": "1", "name": "Gulaman", "price": "300", "was": was(admin.get("/products").text)[0]}
    assert admin.post("/products/save", data={**old, "price": "310"}).status_code == 302 and cost_of(app) is None
    old = {**old, "price": "310", "was": was(admin.get("/products").text)[0]}
    save(admin, "100", price="310")
    assert admin.post("/products/save", data=old).status_code == 302 and cost_of(app) == 100            # nothing typed there
    r = admin.post("/products/save", data={**old, "price": "320"})
    assert r.status_code == 409 and "It is now ₱310.00, cost ₱100.00." in r.text and 'name="cost" value="100.00"' in r.text
    assert cost_of(app) == 100 and rows(app, "products")[0]["price"] == 310


def test_two_admins_change_the_cost(app, admin):
    seen = was(admin.get("/products").text)[0]
    save(admin, "100")
    r = save(admin, "120", seen=seen)
    assert r.status_code == 409 and "cost ₱100.00" in r.text and cost_of(app) == 100
    assert save(admin, "120", seen=was(r.text)[0]).status_code == 302 and cost_of(app) == 120
    assert save(admin, "120", seen=seen).status_code == 302                   # sent twice


def test_one_wrong_product_saves_no_cost_at_all(app, admin):
    add_product(admin, "Sago", "50"); order(admin)
    r = admin.post("/products/save", data={"id": ["1", "2"], "name": ["Gulaman", "Sago"], "price": ["300", "0"], "cost": ["100", "20"],
                                           "was": was(admin.get("/products").text)})
    assert r.status_code == 400 and cost_of(app) is None and line_costs(app) == [None]
    assert 'value="100"' in r.text                                            # what was typed is kept


def test_a_free_product_costs_something_and_the_net_can_be_a_loss(app, admin):
    save(admin, "100")
    order(admin, product_id=["1", "1"], qty=["1", "4"], price=["300", "0"], gift=["", "1"], down_payment="0", delivery_fee="0"); deliver(app)
    t, _ = tiles(admin)
    assert (t["Gross"], t["Cost"], t["Net"]) == ("₱300", "₱500", "−₱200")


def test_cancelled_orders_cost_nothing(app, admin):
    save(admin, "100"); order(admin); cancel(admin, 1)
    assert set(tiles(admin)[0].values()) == {"₱0", "0"}


def test_the_note_names_what_has_no_cost(app, admin):
    order(admin, order_date="2026-11-30"); deliver(app)
    admin.post("/products/1/delete")
    with app.connect() as con:
        con.execute("INSERT INTO orders (customer_name, order_date, items, total, status) VALUES ('Old', '2026-11-05', 'x', 900, 'delivered')")
    note = re.sub(r"\s+", " ", re.search(r'id="no-cost">(.*?)</p>', tiles(admin)[1], re.DOTALL)[1])
    assert "The overall net is too high." in note
    assert "Gulaman (deleted: restore it to type its cost), orders from before products were added." in note
    with app.connect() as con:
        for n in range(6):
            con.execute("INSERT INTO products (name, price) VALUES (%s, 1)", (f"A{n}",))
            con.execute("INSERT INTO order_items (order_id, product_id, product_name, unit_price, qty) VALUES (1, %s, 'x', 1, 1)", (n + 2,))
    assert "A4 and 3 more." in re.sub(r"\s+", " ", tiles(admin)[1])


def test_only_admins_see_costs(app, admin, viewer):
    save(admin, "123.45"); order(admin)
    for path in ("/calendar?day=2026-12-05", "/orders", "/orders/1"):
        assert "123.45" not in viewer.get(path).text, path
    for path in ("/products", "/analytics", "/activity"):
        assert viewer.get(path).status_code == 403
    assert viewer.post("/products/save", data={"id": "1", "name": "Gulaman", "price": "300", "cost": "1"}).status_code == 403
    assert cost_of(app) is not None and "123.45" not in admin.get("/orders/1/edit").text


def test_the_live_database_gets_the_new_columns(app, admin):
    """It has products and orders without them: they are added empty, and nothing else changes."""
    import importlib
    order(admin)
    with app.connect() as con:
        con.execute("ALTER TABLE products DROP COLUMN cost"); con.execute("ALTER TABLE order_items DROP COLUMN unit_cost")
        con.execute("DELETE FROM schema_done")
    before = {t: rows(app, t) for t in ("orders", "products", "order_items", "activity")}
    mod = importlib.reload(app)
    assert rows(mod, "orders") == before["orders"] and rows(mod, "activity") == before["activity"]
    assert rows(mod, "products") == [{**p, "cost": None} for p in before["products"]]
    assert rows(mod, "order_items") == [{**ln, "unit_cost": None} for ln in before["order_items"]]


def _while_a_cost_is_being_saved(app, send, sql):
    """Sends an order while someone else holds the product with a new cost, not finished yet. Returns the answer."""
    import threading
    import time
    got = []
    with app.connect() as con:
        con.execute("SELECT * FROM products WHERE id = 1 FOR UPDATE")
        t = threading.Thread(target=lambda: got.append(send().status_code)); t.start()
        with app.connect() as look:
            for _ in range(100):                                              # until the order really waits
                if look.execute("SELECT 1 FROM pg_locks WHERE NOT granted").fetchone():
                    break
                time.sleep(.05)
            else:
                pytest.fail("the order did not wait for the cost")
        for q in sql:
            con.execute(q)
    t.join(20)
    return got


def test_an_order_saved_during_a_cost_change_gets_the_new_cost(app, admin):
    sent = _while_a_cost_is_being_saved(app, lambda: admin.post("/orders/new", data=ORDER), ["UPDATE products SET cost = 100"])
    assert sent == [302] and line_costs(app) == [100]


def test_an_edit_while_the_first_cost_is_saved_neither_fails_nor_loses_it(app, admin):
    order(admin)
    sent = _while_a_cost_is_being_saved(app, lambda: admin.post("/orders/1/edit", data={**ORDER, "note": "x"}),
                                        ["UPDATE products SET cost = 100", "UPDATE order_items SET unit_cost = 100"])
    assert sent == [302] and line_costs(app) == [100] and rows(app)[0]["note"] == "x"


def test_orders_saved_by_an_older_version_have_the_cost_of_the_product(app, admin):
    """After going back to the version before costs and forward again: that one leaves the cost of a line empty."""
    save(admin, "100"); order(admin); deliver(app)
    with app.connect() as con:
        con.execute("UPDATE order_items SET unit_cost = NULL")
    t, html = tiles(admin)
    assert t["Cost"] == "₱200" and 'id="no-cost"' not in html
    save(admin, "150")                                                        # the new cost is not for that order
    assert line_costs(app) == [100] and tiles(admin)[0]["Cost"] == "₱200"


def test_costs_are_in_the_backup(app, admin, tmp_path):
    import json

    import backup
    save(admin, "100"); order(admin)
    saved = {t: rows(app, t) for t in backup.TABLES}
    path = backup.export(str(tmp_path))
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    with app.connect() as con:
        con.execute("TRUNCATE orders, order_items, products, accounts, activity RESTART IDENTITY")
    backup.load(data, path)
    assert {t: rows(app, t) for t in backup.TABLES} == saved and cost_of(app) == 100 and line_costs(app) == [100]
