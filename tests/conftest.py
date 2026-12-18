import datetime, importlib, os, sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Fresh app module on a throwaway DB — never touches gulaman.db."""
    monkeypatch.setenv("GULAMAN_DB", str(tmp_path / "test.db"))
    monkeypatch.delenv("GULAMAN_PROXY", raising=False)
    monkeypatch.setenv("GULAMAN_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("GULAMAN_SECRET", "t" * 40)
    monkeypatch.setenv("GULAMAN_ADMIN_PW", "admin-pass-1")
    monkeypatch.setenv("GULAMAN_VIEWER_PW", "viewer-pass-1")
    import app as mod
    mod = importlib.reload(mod)
    mod.init_db()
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


ORDER = {"customer_name": "Ana", "contact": "0917", "order_date": datetime.date.today().isoformat(),
         "order_time": "10:00", "items": "2 gallons", "total": "600",
         "delivery_fee": "50", "down_payment": "200", "note": "", "status": "pending"}
