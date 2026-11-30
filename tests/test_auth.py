"""Login, sessions, roles and first-run setup."""
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth, config, db
from app.bills import invoice
from app.main import app
from app.seed import data

OWNER, STAFF = "+910000000001", "+910000000002"


def wipe():
    for t in ("account", "session", "setting"):
        db.run(f"DELETE FROM {t}")


@pytest.fixture(autouse=True)
def real_auth():
    auth.ASSUME = None             # no free pass: every test logs in for real
    was = config.DEMO_MODE
    config.DEMO_MODE = True
    db.init()
    yield
    config.DEMO_MODE = was
    wipe()
    db.init(reset=True)            # demo accounts, staff and parties back


def client():
    return TestClient(app)         # no lifespan: the db is already set up


def login(c, phone, pin):
    return c.post("/api/auth/login", json={"phone": phone, "pin": pin})


def test_protected_routes_need_a_session():
    c = client()
    assert c.get("/api/orders").status_code == 401
    assert c.get("/api/udhaar").status_code == 401
    assert c.post("/api/messages", data={"line": "order", "sender": "gupta",
                                         "text": "maggi"}).status_code == 401
    assert c.post("/api/demo/reset").status_code == 401
    assert c.get("/api/health").status_code == 200
    boot = c.get("/api/bootstrap").json()
    assert boot["parties"] == [] and boot["staff"] == []
    assert boot["auth"]["user"] is None and boot["auth"]["demo"] is True
    assert c.get("/webhook/whatsapp").status_code != 401     # stays public


def test_demo_login_one_tap():
    c = client()
    me = c.get("/api/auth/me").json()
    assert me["demo"] and not me["needs_onboarding"] and me["user"] is None
    assert me["demo_login"] == {"phone": OWNER, "pin": "1234", "name": "Ramesh"}
    r = c.post("/api/auth/demo")
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert c.get("/api/orders").status_code == 200
    me = c.get("/api/auth/me").json()
    assert me["user"]["role"] == "owner" and me["user"]["phone"] == OWNER
    assert c.get("/api/bootstrap").json()["parties"]


def test_demo_login_off_outside_demo_mode():
    config.DEMO_MODE = False
    assert client().post("/api/auth/demo").status_code == 404


def test_cookie_is_secure_behind_https():
    c = client()
    r = c.post("/api/auth/login", json={"phone": OWNER, "pin": "1234"},
               headers={"x-forwarded-proto": "https"})
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()


def test_login_ok_and_logout():
    c = client()
    r = login(c, "00000 00001", "1234")         # 10 digits, spaces are fine
    assert r.status_code == 200 and r.json()["user"]["role"] == "owner"
    assert c.get("/api/stock").status_code == 200
    row = db.one("SELECT * FROM session")
    assert row["expires_at"] > time.time() + 29 * 86400
    assert row["token"] not in r.headers["set-cookie"]       # only a hash is kept
    assert c.post("/api/auth/logout").status_code == 200
    assert c.get("/api/stock").status_code == 401


def test_wrong_pin():
    c = client()
    r = login(c, OWNER, "9999")
    assert r.status_code == 401 and "4 baar" in r.json()["detail"]
    assert login(c, "+919999999999", "1234").status_code == 401
    assert c.get("/api/orders").status_code == 401


def test_lockout_after_five_wrong_pins():
    c = client()
    for _ in range(4):
        assert login(c, OWNER, "0000").status_code == 401
    assert login(c, OWNER, "0000").status_code == 429
    r = login(c, OWNER, "1234")                 # right PIN, still locked
    assert r.status_code == 429 and "minute" in r.json()["detail"]
    db.run("UPDATE account SET locked_until = ? WHERE phone = ?", time.time() - 1, OWNER)
    assert login(c, OWNER, "1234").status_code == 200


def test_pins_are_hashed_with_a_salt():
    a = db.one("SELECT * FROM account WHERE phone = ?", OWNER)
    b = db.one("SELECT * FROM account WHERE phone = ?", STAFF)
    assert a["pin_hash"] and "1234" not in a["pin_hash"] and len(a["pin_hash"]) == 64
    assert a["salt"] != b["salt"]


def test_staff_cannot_confirm_payments_approve_returns_or_send_pos():
    c = client()
    assert login(c, STAFF, "5678").status_code == 200
    assert c.get("/api/orders").status_code == 200
    assert c.get("/api/auth/me").json()["user"]["role"] == "staff"
    assert c.post("/api/payments/1/confirm", json={"amount_paise": 100}).status_code == 403
    assert c.post("/api/returns/1/approve", json={"bucket": "stock"}).status_code == 403
    assert c.post("/api/pos/1/send").status_code == 403
    assert c.post("/api/onboarding", json={"shop": {"name": "X"}}).status_code == 403
    o = client()
    login(o, OWNER, "1234")
    assert o.post("/api/payments/999999/confirm", json={"amount_paise": 1}).status_code != 403


def test_first_run_onboarding_saves_and_logs_in():
    config.DEMO_MODE = False
    wipe()
    c = client()
    me = c.get("/api/auth/me").json()
    assert me["needs_onboarding"] and not me["demo"] and "demo_login" not in me
    assert c.get("/api/orders").status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws") as ws:
            ws.receive_text()
    body = {"shop": {"name": "Shree Ganesh Traders", "gstin": "27ABCDE1234F1Z5",
                     "state": "Gujarat", "upi": "ganesh@okbank"},
            "owner": {"name": "Mahesh", "phone": "9876500001", "pin": "4321", "pin2": "4321"},
            "staff": [{"name": "Raju", "phone": "9876500002", "pin": "1111", "pin2": "1111"}],
            "parties": [{"name": "Naya Kirana", "phone": "9876500010", "credit_limit": 15000}],
            "tally": {"host": "localhost", "port": 9000}, "demo_parties": False}
    bad = dict(body, shop=dict(body["shop"], gstin="27ABC"))
    assert c.post("/api/onboarding", json=bad).status_code == 400
    bad = dict(body, owner=dict(body["owner"], pin2="4322"))
    assert c.post("/api/onboarding", json=bad).status_code == 400
    bad = dict(body, owner=dict(body["owner"], pin="12"))
    assert c.post("/api/onboarding", json=bad).status_code == 400
    assert auth.needs_onboarding()                  # nothing half saved

    r = c.post("/api/onboarding", json=body)
    assert r.status_code == 200 and r.json()["first_run"]
    me = c.get("/api/auth/me").json()
    assert me["user"]["phone"] == "+919876500001" and me["user"]["role"] == "owner"
    assert not me["needs_onboarding"]
    assert c.get("/api/orders").status_code == 200
    # the rest of the app reads the saved shop
    assert data.COMPANY["name"] == "Shree Ganesh Traders"
    assert data.COMPANY["tally_company"] == "Shree Ganesh Traders"
    assert invoice.gstin_label() == "27ABCDE1234F1Z5"
    assert config.UPI_VPA == "ganesh@okbank"
    assert config.TALLY_URL == "http://localhost:9000"
    assert c.get("/api/bootstrap").json()["company"]["name"] == "Shree Ganesh Traders"
    # owner and staff are the owner line now, the sample names are gone
    staff = {s["phone"]: s["role"] for s in db.q("SELECT * FROM staff")}
    assert staff == {"+919876500001": "owner", "+919876500002": "staff"}
    p = db.one("SELECT * FROM party WHERE phone = ?", "+919876500010")
    assert p["display"] == "Naya Kirana" and p["credit_limit"] == 15000
    # staff logs in with their own PIN
    s = client()
    assert login(s, "9876500002", "1111").json()["user"]["role"] == "staff"
    # after first run, setup needs the owner
    assert client().post("/api/onboarding", json=body).status_code == 401
    edit = c.post("/api/onboarding", json={"shop": {"name": "Ganesh Traders"}})
    assert edit.status_code == 200 and data.COMPANY["name"] == "Ganesh Traders"


def test_staff_added_in_demo_mode_joins_the_owner_line():
    c = client()
    c.post("/api/auth/demo")
    r = c.post("/api/onboarding", json={
        "shop": {"name": data.COMPANY["name"]},
        "staff": [{"name": "Raju", "phone": "9876500003", "pin": "2222", "pin2": "2222"}]})
    assert r.status_code == 200
    roles = {s["phone"]: s["role"] for s in db.q("SELECT * FROM staff")}
    assert roles["+919876500003"] == "staff" and roles[OWNER] == "owner"


def test_tally_test_reports_a_closed_port():
    c = client()
    c.post("/api/auth/demo")
    r = c.post("/api/onboarding/tally-test", json={"host": "127.0.0.1", "port": 1})
    assert r.status_code == 200 and r.json()["ok"] is False
    assert c.post("/api/onboarding/tally-test",
                  json={"host": "bad host!", "port": 9000}).status_code == 400
    assert client().post("/api/onboarding/tally-test",
                         json={"host": "127.0.0.1", "port": 1}).status_code == 401
