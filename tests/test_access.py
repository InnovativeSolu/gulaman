"""Who may do what, and what must never work.

1. ACCESS lists every route and what each kind of visitor gets. The tests compare it with the
   app's real route list, so a new route without a line here FAILS: decide who may use it first.
2. Abuse cases: things a curious or hostile person would try, each with the answer we want.
"""
import flask
import pytest
from conftest import ORDER
from markupsafe import escape

# ---------- 1. access table (edit this when routes change) ----------
# ok = allowed | login = sent to the login page | deny = 403
#  method  route                      logged out  viewer   admin
ACCESS = {
    ("GET",  "/static/<path:filename>"): ("ok",    "ok",   "ok"),
    ("GET",  "/login"):                  ("ok",    "ok",   "ok"),
    ("POST", "/login"):                  ("ok",    "ok",   "ok"),
    ("POST", "/logout"):                 ("ok",    "ok",   "ok"),
    ("GET",  "/"):                       ("login", "ok",   "ok"),
    ("GET",  "/calendar"):               ("login", "ok",   "ok"),
    ("GET",  "/orders"):                 ("login", "ok",   "ok"),
    ("GET",  "/orders/<int:oid>"):       ("login", "ok",   "ok"),
    ("GET",  "/orders/new"):             ("login", "deny", "ok"),
    ("POST", "/orders/new"):             ("login", "deny", "ok"),
    ("GET",  "/orders/<int:oid>/edit"):  ("login", "deny", "ok"),
    ("POST", "/orders/<int:oid>/edit"):  ("login", "deny", "ok"),
    ("POST", "/orders/<int:oid>/restore"): ("login", "deny", "ok"),
    ("POST", "/orders/<int:oid>/status"): ("login", "ok",  "ok"),
    ("GET",  "/analytics"):              ("login", "deny", "ok"),
    ("GET",  "/products"):               ("login", "deny", "ok"),
    ("POST", "/products"):               ("login", "deny", "ok"),
    ("POST", "/products/save"):          ("login", "deny", "ok"),
    ("POST", "/products/<int:pid>/delete"): ("login", "deny", "ok"),
    ("POST", "/products/<int:pid>/restore"): ("login", "deny", "ok"),
    ("GET",  "/accounts"):               ("login", "deny", "ok"),
    ("POST", "/accounts"):               ("login", "deny", "ok"),
    ("POST", "/accounts/<int:aid>/password"): ("login", "deny", "ok"),
    ("POST", "/accounts/<int:aid>/active"): ("login", "deny", "ok"),
    ("GET",  "/activity"):               ("login", "deny", "ok"),
}
TABLES = ("orders", "products", "accounts", "activity")
ROLES = ("logged out", "viewer", "admin")
PUBLIC_REDIRECTS = {("POST", "/logout")}      # allowed for all, and goes to /login by design
# Valid form data, so a "deny" can only come from the permission check, never from validation.
FORMS = {"/orders/new": ORDER, "/orders/<int:oid>/edit": {**ORDER, "customer_name": "Changed"},
         "/orders/<int:oid>/status": {"to": "confirmed"},
         "/products": {"name": "Sago", "price": "50"},
         "/accounts": {"username": "newbie", "password": "long-enough-1", "role": "admin"},
         "/accounts/<int:aid>/password": {"password": "long-enough-2"},
         "/accounts/<int:aid>/active": {"to": "off"},
         "/products/save": {"id": "1", "name": "Changed", "price": "1"}}
CASES = [(m, r, role, want) for (m, r), wants in ACCESS.items()
         for role, want in zip(ROLES, wants, strict=True)]


def rows(app, table="orders"):
    with app.connect() as con:
        return con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()


@pytest.fixture
def order_id(app, admin):
    assert admin.post("/orders/new", data=ORDER).status_code == 302
    assert admin.post("/accounts", data={"username": "ana.cruz", "password": "long-enough-0", "role": "viewer"}).status_code == 302
    return rows(app)[0]["id"]


@pytest.fixture
def clients(app, admin, viewer):
    return {"logged out": app.app.test_client(), "viewer": viewer, "admin": admin}


def test_every_route_is_in_the_access_table(app):
    real = {(m, r.rule) for r in app.app.url_map.iter_rules() for m in r.methods - {"HEAD", "OPTIONS"}}
    assert real - set(ACCESS) == set(), "new route: add it to ACCESS and decide who may use it"
    assert set(ACCESS) - real == set(), "route no longer exists: remove it from ACCESS"


@pytest.mark.parametrize("method,rule,role,want", CASES)
def test_access(app, clients, order_id, method, rule, role, want):
    url = rule.replace("<int:oid>", str(order_id)).replace("<int:pid>", "1").replace("<int:aid>", "1").replace("<path:filename>", "style.css")
    before = [rows(app, t) for t in TABLES]
    r = clients[role].open(url, method=method, data=FORMS.get(rule))
    to_login = r.status_code == 302 and r.location.endswith("/login")
    if want == "login":
        assert to_login, r.status_code
    elif want == "deny":
        assert r.status_code == 403
    else:
        assert r.status_code in (200, 302)
        assert not to_login or (method, rule) in PUBLIC_REDIRECTS
    if want != "ok":
        assert [rows(app, t) for t in TABLES] == before, "refused, but the data changed anyway"
        assert b"Ana" not in r.data, "refused, but the page leaks order data"


# ---------- 2. abuse cases ----------

def _cookie_signed_with(key, data):
    other = flask.Flask("other")
    other.secret_key = key
    return other.session_interface.get_signing_serializer(other).dumps(data)


def test_forged_admin_cookie_is_ignored(app, viewer):
    """A session cookie signed with a guessed key, or edited by hand, is not a login."""
    real = viewer.get_cookie("session").value
    forged = [_cookie_signed_with(k, {"user": "admin", "role": "admin"})
              for k in ("change-me-please", "secret", "dev")]
    forged.append(forged[0].split(".")[0] + "." + real.split(".", 1)[1])   # new contents, old signature
    for value in forged:
        c = app.app.test_client()
        c.set_cookie("session", value)
        assert c.get("/orders").location.endswith("/login")


def test_role_cannot_be_sent_as_a_form_field(app, viewer):
    viewer.post("/login", data={"username": "viewer", "password": "viewer-pass-1", "role": "admin"})
    assert viewer.get("/orders/new").status_code == 403


def test_copied_cookie_stops_working_after_logout(app, admin):
    """Someone who copied the cookie (shared or stolen phone) is out once the owner logs out."""
    copied = admin.get_cookie("session").value
    admin.post("/logout")
    thief = app.app.test_client()
    thief.set_cookie("session", copied)
    assert thief.get("/orders").status_code == 302


@pytest.mark.parametrize("name", ["GULAMAN_SECRET", "GULAMAN_ADMIN_PW"])
def test_changing_a_secret_ends_old_sessions(app, admin, monkeypatch, name):
    """After a lost phone, changing the password or the secret must lock that phone out."""
    import importlib
    old = admin.get_cookie("session").value
    monkeypatch.setenv(name, "a-brand-new-value-" + "x" * 32)
    mod = importlib.reload(app)
    c = mod.app.test_client()
    c.set_cookie("session", old)
    assert c.get("/orders").status_code == 302


def test_changing_one_password_keeps_the_other_role_logged_in(app, viewer, monkeypatch):
    import importlib
    old = viewer.get_cookie("session").value
    monkeypatch.setenv("GULAMAN_ADMIN_PW", "a-brand-new-password")
    c = importlib.reload(app).app.test_client()
    c.set_cookie("session", old)
    assert c.get("/orders").status_code == 200


HOSTILE = ["<script>alert(1)</script>", "\"><img src=x onerror=alert(1)>", "Ana {{7*7}}", "'; DROP TABLE orders; --"]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_is_stored_and_shown_as_plain_text(app, admin, text):
    admin.post("/products/save", data={"id": "1", "name": text, "price": "300"})
    admin.post("/orders/new", data={**ORDER, "customer_name": text, "address": text, "note": text})
    (o,) = rows(app)
    assert (o["customer_name"], o["address"], o["note"], o["items"]) == (text, text, text, f"2 × {text}")
    for url in ("/orders", f"/orders/{o['id']}", f"/orders/{o['id']}/edit", "/products"):
        html = admin.get(url).get_data(as_text=True)
        assert str(escape(text)) in html, url
        if "<" in text:
            assert text not in html


@pytest.fixture
def real_errors(app):
    """Show crashes as a 500 page, like production, instead of raising into the test."""
    app.app.config["PROPAGATE_EXCEPTIONS"] = False
    return app


ODD = ["\x00", "a\x00b", "😀" * 50, "٣", "%", "\\", "1e309", "9" * 40]


@pytest.mark.parametrize("value", ODD)
def test_odd_input_never_crashes(real_errors, clients, order_id, value):
    admin, anon = clients["admin"], clients["logged out"]
    got = {"login username": anon.post("/login", data={"username": value, "password": "x"}),
           "login password": anon.post("/login", data={"username": "admin", "password": value})}
    for k in ("q", "from", "to", "status", "product", "page"):
        got[f"orders ?{k}"] = admin.get("/orders", query_string={k: value})
    for k in ("year", "month"):
        got[f"calendar ?{k}"] = admin.get("/calendar", query_string={k: value})
    for k in ("year", "month", "from", "to", "top", "free", "days"):
        got[f"analytics ?{k}"] = admin.get("/analytics", query_string={k: value})
        got[f"analytics dates and ?{k}"] = admin.get("/analytics", query_string={"from": "2026-12-01", "to": "2026-12-31", k: value})
    got["products ?page"] = admin.get("/products", query_string={"page": value})
    got["new ?date"] = admin.get("/orders/new", query_string={"date": value})
    for k in ORDER:
        got[f"form {k}"] = admin.post("/orders/new", data={**ORDER, k: value})
        got[f"form second {k}"] = admin.post("/orders/new", data={**ORDER, k: [ORDER[k], value]})
    for k in ("cancel_reason", "seen", "status_was"):
        got[f"cancel {k}"] = admin.post(f"/orders/{order_id}/edit", data={**ORDER, "status": "cancelled", "cancel_reason": "x", k: value})
    got["status"] = admin.post(f"/orders/{order_id}/status", data={"to": value})
    for k in ("name", "price"):
        got[f"product {k}"] = admin.post("/products", data={"name": "Sago", "price": "50", k: value})
    for k in ("id", "name", "price", "free"):
        got[f"save {k}"] = admin.post("/products/save", data={"id": "1", "name": "Sago", "price": "50", k: value})
    for k in ("username", "password", "role"):
        got[f"account {k}"] = admin.post("/accounts", data={"username": "ben", "password": "long-enough-1", "role": "viewer", k: value})
    got["account password"] = admin.post("/accounts/1/password", data={"password": value})
    got["account active"] = admin.post("/accounts/1/active", data={"to": value})
    for k in ("page", "order"):
        got[f"activity ?{k}"] = admin.get("/activity", query_string={k: value})
    got["accounts ?page"] = admin.get("/accounts", query_string={"page": value})
    assert {k: r.status_code for k, r in got.items() if r.status_code >= 500} == {}


@pytest.mark.parametrize("oid", ["0", "-1", "9" * 30, "1.5", "abc", "1%00"])
def test_odd_order_ids_are_404(real_errors, clients, oid):
    for url in (f"/orders/{oid}", f"/orders/{oid}/edit"):
        assert clients["admin"].get(url).status_code == 404
    for url in (f"/orders/{oid}/restore", f"/products/{oid}/delete", f"/products/{oid}/restore",
                f"/accounts/{oid}/password", f"/accounts/{oid}/active"):
        assert clients["admin"].post(url).status_code == 404


def test_viewer_can_only_move_an_order_one_step_forward(app, viewer, order_id):
    before = rows(app)[0]
    go = lambda to: viewer.post(f"/orders/{order_id}/status", data={"to": to, "total": "1", "customer_name": "X"})
    status = lambda: rows(app)[0]["status"]
    for bad in ("cancelled", "pending", "hacked", ""):
        assert go(bad).status_code == 400
    r = go("delivered")                                      # skipping a step
    assert r.status_code == 409 and b"already pending" in r.data and status() == "pending"
    assert go("confirmed").status_code == 302 and status() == "confirmed"
    r = go("confirmed")                                      # double tap, or an old screen
    assert r.status_code == 409 and b"already processing" in r.data and status() == "confirmed"
    assert go("delivered").status_code == 302 and status() == "delivered"
    assert go("confirmed").status_code == 409 and status() == "delivered"
    assert rows(app)[0] == {**before, "status": "delivered"}  # nothing else can change this way
    assert viewer.post("/orders/999/status", data={"to": "confirmed"}).status_code == 404


def test_viewer_cannot_bring_back_a_cancelled_order(app, admin, viewer, order_id):
    admin.post(f"/orders/{order_id}/edit", data={**ORDER, "status": "cancelled", "cancel_reason": "They backed out"})
    assert b"Mark as" not in viewer.get(f"/orders/{order_id}").data
    for to in ("confirmed", "delivered"):
        assert viewer.post(f"/orders/{order_id}/status", data={"to": to}).status_code == 409
    assert rows(app)[0]["status"] == "cancelled"


def test_error_pages_do_not_leak_internals(real_errors, clients, monkeypatch):
    def broken():
        raise RuntimeError("secret-detail")
    monkeypatch.setattr(real_errors, "db", broken)
    r = clients["admin"].get("/orders")
    assert r.status_code == 500
    assert b"secret-detail" not in r.data and b"Traceback" not in r.data


def test_static_does_not_serve_files_outside_its_folder(app):
    c = app.app.test_client()
    for p in ("../../app.py", "..%2f..%2fapp.py", "%2e%2e/%2e%2e/.env.local", "/etc/passwd"):
        assert c.get("/static/" + p, follow_redirects=True).status_code in (400, 404), p
