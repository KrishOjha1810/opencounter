"""Restock reminder sent without an order (app/orders/nudge.py)."""
import asyncio

import pytest

from app import catalog, db
from app.orders import habits, nudge, owner, service, state
from app.tally import client


@pytest.fixture(autouse=True)
def fresh():
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    state.ASKED.clear()
    asyncio.run(client.reset())
    yield


def say(pid, text=None, button=None):
    return asyncio.run(service.on_message(pid, text or "", button))


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


def test_due_item_found_and_sent():
    due = [d for d in nudge.due_nudges() if d["party_id"] == "gupta"]
    assert due and due[0]["item_id"] == "surf-1kg"
    r = nudge.send("gupta")
    assert r.text.startswith("Namaste Gupta ji! Surf Excel ek kilo aap har hafte lete ho, 9 din")
    assert "bhej doon, ya abhi stock hai?" in r.text
    assert "नमस्ते" in r.hi and r.to == "gupta" and r.line == "order"
    assert [b["label"] for b in r.buttons] == ["Haan, bhejo", "Abhi stock hai"]
    # sent once: not again within the quiet days
    assert nudge.send("gupta") is None


def test_nothing_when_an_order_is_open():
    say("gupta", "Parle-G das wala ek peti")
    assert current("gupta")["state"] in service.OPEN
    assert not [d for d in nudge.due_nudges() if d["party_id"] == "gupta"]
    assert nudge.send("gupta") is None


def test_abhi_stock_hai_mutes():
    r = nudge.send("gupta")
    out = say("gupta", button=r.buttons[1]["id"])
    assert out[-1].text == "Theek hai Gupta ji, jab chahiye bol dena."
    assert habits.quiet("gupta", "surf-1kg")
    assert current("gupta") is None
    db.run("DELETE FROM nudge")
    assert nudge.send("gupta") is None          # muted, not just "already sent"


def test_stock_hai_text_mutes():
    nudge.send("gupta")
    out = say("gupta", "abhi stock hai")
    assert "jab chahiye bol dena" in out[-1].text
    assert habits.quiet("gupta", "surf-1kg")


def test_haan_bhejo_reads_back_never_bills():
    r = nudge.send("gupta")
    out = say("gupta", button=r.buttons[0]["id"])
    o = current("gupta")
    assert o["state"] == "awaiting_confirm", out[-1].text
    items = [l["item_id"] for l in service.lines_of(o["id"]) if l["status"] == "ok"]
    assert items == ["surf-1kg"]
    assert db.one("SELECT state FROM nudge")["state"] == "yes"
    say("gupta", "haan")
    assert current("gupta")["state"] == "billed"


def test_haan_bhej_do_text_starts_order():
    nudge.send("gupta")
    say("gupta", "haan bhej do")
    assert current("gupta")["state"] == "awaiting_confirm"


def test_other_order_after_nudge_is_a_normal_order():
    nudge.send("gupta")
    say("gupta", "Parle-G das wala ek peti")
    o = current("gupta")
    items = [l["item_id"] for l in service.lines_of(o["id"]) if l["status"] == "ok"]
    assert items == ["parleg-10"]


def test_run_endpoint():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        res = c.post("/api/nudges/run").json()
    assert any(s["to"] == "gupta" for s in res["sent"])
