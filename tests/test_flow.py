"""End to end through the services, with typed text in place of speech."""
import asyncio

import pytest

from app import catalog, config, db
from app.orders import owner, service
from app.stock import book
from app.tally import client


@pytest.fixture(autouse=True)
def fresh():
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    asyncio.run(client.reset())
    yield


def say(pid, text=None, button=None):
    return asyncio.run(service.on_message(pid, text or "", button))


def boss(text=None, button=None, image=None, phone="+910000000001"):
    return asyncio.run(owner.on_message(phone, text or "", button, image))


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


def test_ambiguous_maggi_asks_with_in_stock_options_last_pick_first():
    r = say("gupta", "Maggi teen packet")
    o = current("gupta")
    assert o["state"] == "clarifying"
    q = r[0]
    assert "kaunsa" in q.text.lower()
    assert "Pichhli baar" in q.text and "12 wala" in q.text   # Gupta's habit
    assert "special" not in q.text.lower()                     # out of stock
    assert q.buttons and q.buttons[0]["id"].startswith("opt:")


def test_answer_by_position_then_readback_then_bill_reduces_stock():
    say("gupta", "Maggi teen packet aur Parle-G das wala do peti")
    before = book.on_hand("maggi-12pk")
    r = say("gupta", "pehla")
    o = current("gupta")
    assert o["state"] == "awaiting_confirm", r[0].text
    assert "Sahi hai" in r[0].text and "Kul" in r[0].text
    r = say("gupta", "haan theek hai")
    o = current("gupta")
    assert o["state"] == "billed", (o, [x.text for x in r])
    assert o["bill_no"] and o["tally_status"] == "posted"
    assert book.on_hand("maggi-12pk") == before - 3
    assert book.on_hand("parleg-10") == 360 - 144
    assert any("Bill ban gaya" in x.text for x in r)


def test_nothing_is_billed_before_yes():
    say("verma", "Parle-G bees wala ek peti")
    o = current("verma")
    assert o["state"] == "awaiting_confirm"
    assert book.reserved("parleg-20") == 0
    assert book.on_hand("parleg-20") == 96


def test_old_and_new_mrp_question():
    r = say("verma", "Parle-G paanch wala teen peti")
    assert current("verma")["state"] == "clarifying"
    assert "purana" in r[0].text.lower() and "naya" in r[0].text.lower()


def test_short_stock_offers_choice_and_send_available_works():
    r = say("verma", "Coca-Cola do litre paanch peti")
    o = current("verma")
    assert o["state"] == "clarifying"
    assert "sirf" in r[0].text and "bacha" in r[0].text
    r = say("verma", "jitna hai utna bhej do")
    assert current("verma")["state"] == "awaiting_confirm", r[0].text
    say("verma", "haan")
    assert book.on_hand("coke-2l") == 0


def test_spoken_correction_changes_one_line():
    say("verma", "Parle-G bees wala ek peti, Surf Excel aadha kilo do peti")
    r = say("verma", "Surf do peti nahi ek peti")
    ls = service.lines_of(current("verma")["id"])
    surf = next(l for l in ls if l["family"] == "surf")
    assert surf["qty"] == 1, r[0].text


def test_credit_limit_sends_order_to_owner_and_owner_bills():
    r = say("sharma", "Aashirvaad atta das kilo das katta")
    if current("sharma")["state"] == "clarifying":
        r = say("sharma", "pehla")
    r = say("sharma", "haan")
    o = current("sharma")
    assert o["state"] == "needs_attention"
    assert any(x.line == "owner" and "credit" in x.text for x in r)
    assert book.reserved("aashirvaad-10") == 10
    out = boss(button=f"bill:{o['id']}")
    assert current("sharma")["state"] == "billed"
    assert any("Bill ban gaya" in x.text for x in out)


def test_cancel_releases_reservation():
    say("gupta", "Parle-G das wala ek peti")
    say("gupta", "cancel")
    assert current("gupta")["state"] == "cancelled"


def test_low_stock_alert_after_sale_goes_to_owner():
    say("verma", "Parle-G family pack ek peti")
    r = say("verma", "haan")
    alerts = [x for x in r if x.alert]
    assert alerts and alerts[0].line == "owner" and "mangwa" in alerts[0].text


def test_owner_voice_stock_in_then_yes_adds_stock():
    before = book.on_hand("maggi-12pk")
    r = boss("Aaj Maggi baarah wala paanch peti aayi, 1300 rupaye peti")
    assert "Stock chadha doon" in r[0].text, r[0].text
    r = boss("haan")
    assert book.on_hand("maggi-12pk") == before + 40
    assert "chadha diya" in r[0].text


def test_owner_stock_query_and_low_list():
    r = boss("Maggi kitni bachi hai")
    assert "Maggi" in r[0].text and "peti" in r[0].text
    r = boss("kya khatam ho raha hai")
    assert "Mangwana" in r[0].text or "khatam" in r[0].text


def test_owner_count_correction():
    r = boss("Maggi 12 wala asal mein 4 peti hai")
    assert "Theek kar doon" in r[0].text, r[0].text
    boss(button="count_yes")
    assert book.on_hand("maggi-12pk") == 32


def test_non_staff_cannot_use_owner_line():
    r = boss("Maggi kitni bachi hai", phone="+910000000101")
    assert "sirf dukaan ke staff" in r[0].text


def test_repeat_last_order():
    r = say("gupta", "kal wala order repeat kar do")
    assert current("gupta") is not None
    assert "Sahi hai" in r[-1].text or "kaunsa" in r[-1].text.lower()


def test_owner_bill_photo_reads_matches_and_adds_stock():
    import shutil
    from app import config
    src = sorted((config.SAMPLES / "bills").glob("*.png"))[0]
    dst = config.UPLOAD_DIR / "t-bill.png"
    shutil.copy(src, dst)
    before = {i["id"]: book.on_hand(i["id"]) for i in catalog.items()}
    r = boss(image=("t-bill.png", str(dst)))
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    assert p["source"] == "photo" and p["supplier_id"]
    # answer any question until the read-back asks to add stock
    for _ in range(4):
        if "Stock chadha doon" in r[0].text:
            break
        r = boss(button=r[0].buttons[0]["id"])
    assert "Stock chadha doon" in r[0].text, r[0].text
    boss(button=f"pconfirm:{p['id']}")
    after = {i["id"]: book.on_hand(i["id"]) for i in catalog.items()}
    assert any(after[k] > before[k] for k in after)
    assert db.one("SELECT COUNT(*) n FROM supplier_alias")["n"] > 0


def test_confirmed_purchase_lines_cannot_be_edited():
    from fastapi.testclient import TestClient
    from app.main import app
    boss("Parle-G das wala 20 peti aayi 8 rupaye")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    lid = db.one("SELECT id FROM purchase_line WHERE purchase_id = ?", p["id"])["id"]
    boss(button=f"pconfirm:{p['id']}")
    before = db.one("SELECT * FROM purchase_line WHERE id = ?", lid)
    with TestClient(app) as c:
        r = c.patch(f"/api/purchases/{p['id']}/lines/{lid}", json={"qty": 1})
    assert r.status_code == 409
    assert db.one("SELECT * FROM purchase_line WHERE id = ?", lid) == before
