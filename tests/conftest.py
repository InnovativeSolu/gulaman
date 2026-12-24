"""Tests run against a throwaway local Postgres (initdb + pg_ctl), never Neon.
Set TEST_DATABASE_URL to use an existing empty test database instead."""
import datetime
import importlib
import os
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser

import psycopg
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(scope="session")
def pg_url():
    if os.environ.get("TEST_DATABASE_URL"):
        yield os.environ["TEST_DATABASE_URL"]
        return
    if not shutil.which("initdb"):
        pytest.skip("Postgres binaries (initdb, pg_ctl) not installed")
    d = tempfile.mkdtemp(prefix="gulaman-pg-")
    data, port = os.path.join(d, "data"), "54329"
    run = lambda *a: subprocess.run(a, check=True, capture_output=True)
    run("initdb", "-D", data, "-U", "test", "--auth=trust", "-E", "UTF8")
    run("pg_ctl", "-D", data, "-w", "-l", os.path.join(d, "log"), "-o",
        f"-k {d} -p {port} -c listen_addresses=''", "start")
    try:
        yield f"postgresql://test@/postgres?host={d}&port={port}"
    finally:
        run("pg_ctl", "-D", data, "-m", "immediate", "stop")
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def app(pg_url, monkeypatch):
    """Fresh app module on an emptied test database."""
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("GULAMAN_SECRET", "t" * 40)
    monkeypatch.setenv("GULAMAN_ADMIN_PW", "admin-pass-1")
    monkeypatch.setenv("GULAMAN_VIEWER_PW", "viewer-pass-1")
    for k in ("GULAMAN_PROXY", "VERCEL", "GULAMAN_TZ"):
        monkeypatch.delenv(k, raising=False)
    with psycopg.connect(pg_url) as con:       # an earlier test may have taken the tables apart: build them again
        con.execute("DROP TABLE IF EXISTS schema_done")
    import app as mod
    mod = importlib.reload(mod)            # runs init_db()
    with mod.connect() as con:
        con.execute("TRUNCATE orders, order_items, products, login_failures, logins, accounts, activity RESTART IDENTITY")
        con.execute("INSERT INTO products (name, price) VALUES ('Gulaman', 300)")      # id 1
    mod.app.config["TESTING"] = True
    return mod


def _login(client, user, pw):
    return client.post("/login", data={"username": user, "password": pw})


@pytest.fixture
def admin(app):
    c = app.app.test_client()
    _login(c, "admin", "admin-pass-1")
    return c


@pytest.fixture
def viewer(app):
    c = app.app.test_client()
    _login(c, "viewer", "viewer-pass-1")
    return c


ORDER = {"customer_name": "Ana", "contact": "0917 123 4567", "order_date": datetime.date.today().isoformat(),
         "order_time": "10:00", "address": "12 Mabini St", "product_id": "1", "qty": "2", "price": "300",
         "discount": "", "delivery_fee": "50", "down_payment": "200", "note": "", "status": "pending"}      # price 600, total 450


class _Shown(HTMLParser):
    """What a browser would send for the order form in a page."""
    def __init__(self, html):
        super().__init__()
        self.data, self.inside, self.spare, self.box, self.choice = {}, False, False, None, None
        self.feed(html)

    def add(self, name, value):
        self.data.setdefault(name, []).append(value)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.inside = "order" in (a.get("class") or "").split()
        elif tag == "template":
            self.spare = True
        if not self.inside or self.spare:
            return
        if tag == "input" and a.get("name"):
            self.add(a["name"], a.get("value") or "")
        elif tag == "textarea":
            self.box = a["name"]
            self.add(self.box, "")
        elif tag == "select":
            self.choice = a["name"]
            self.add(self.choice, "")
        elif tag == "option" and "selected" in a:
            self.data[self.choice][-1] = a["value"]

    def handle_endtag(self, tag):
        if tag == "form":
            self.inside = False
        elif tag == "template":
            self.spare = False
        elif tag == "textarea":
            self.box = None

    def handle_data(self, text):
        if self.box:
            self.data[self.box][-1] += text


def cancel(client, oid, reason="They backed out", follow_redirects=False):
    """Cancels an order as a person does: Edit, status Cancelled, a reason, Save. Refused at Edit: that answer."""
    page = client.get(f"/orders/{oid}/edit")
    if page.status_code != 200:
        return page
    return client.post(f"/orders/{oid}/edit", follow_redirects=follow_redirects,
                       data={**_Shown(page.text).data, "status": "cancelled", "cancel_reason": reason})
