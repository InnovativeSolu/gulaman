"""Tests run against a throwaway local Postgres (initdb + pg_ctl), never Neon.
Set TEST_DATABASE_URL to use an existing empty test database instead."""
import datetime
import importlib
import os
import shutil
import subprocess
import sys
import tempfile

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
