"""Regression tests for the review findings (29 Nov)."""
import asyncio
import shutil

import pytest

from app import catalog, config, db
from app.orders import owner, service, state
from app.stock import book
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


def boss(text=None, button=None, image=None, phone="+910000000001"):
    return asyncio.run(owner.on_message(phone, text or "", button, image))


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


def held_order():
    say("sharma", "Aashirvaad atta das kilo das katta")
    say("sharma", "haan")
    o = current("sharma")
    assert o["state"] == "needs_attention"
    return o


def test_owner_approval_reaches_the_retailer():
    o = held_order()
    out = boss(button=f"bill:{o['id']}")
    to_shop = [r for r in out if r.to == "sharma"]
    assert to_shop and to_shop[0].line == "order" and "Bill ban gaya" in to_shop[0].text
    assert any(r.line == "owner" and "dukaan ko bata diya" in r.text for r in out)


def test_owner_haan_bills_the_order_just_announced():
    o = held_order()
    out = boss("haan bana do")
    assert current("sharma")["state"] == "billed", [r.text for r in out]


def test_cannot_bill_a_cancelled_or_open_order():
    say("gupta", "Parle-G das wala ek peti")
    o = current("gupta")
    out = boss(button=f"bill:{o['id']}")
    assert current("gupta")["state"] == "awaiting_confirm"
    say("gupta", "cancel")
    boss(button=f"bill:{o['id']}")
    assert current("gupta")["state"] == "cancelled"


def test_stale_button_does_not_confirm_a_newer_order():
    r = say("verma", "Parle-G bees wala ek peti")
    old_yes = r[0].buttons[0]["id"]
    say("verma", "cancel")
    say("verma", "Surf Excel ek kilo ek peti")
    out = say("verma", button=old_yes)
    assert current("verma")["state"] == "awaiting_confirm"
    assert "purana" in out[0].text.lower()


def test_clarify_gives_up_after_three_misses():
    say("gupta", "Maggi teen packet")
    for _ in range(3):
        r = say("gupta", "kuch bhi blah")
    assert current("gupta")["state"] == "needs_attention", r[0].text


def test_only_unknown_items_do_not_open_an_order():
    r = say("verma", "Nutella do peti")
    assert "hamare paas nahi" in r[0].text
    assert current("verma")["state"] == "not_an_order"


def test_needs_attention_order_can_be_cancelled_by_retailer():
    held_order()
    say("sharma", "cancel")
    o = current("sharma")
    assert o["state"] == "cancelled"
    assert book.reserved("aashirvaad-10") == 0


def test_last_pick_out_of_stock_is_not_offered_first():
    book.move("maggi-12pk", -book.on_hand("maggi-12pk"), "adjust", "count", None, "t")
    r = say("gupta", "Maggi teen packet")
    assert "Pichhli baar" not in r[0].text
    assert "12 wala" not in r[0].buttons[0]["label"]


def test_bill_number_spoken_in_full():
    say("verma", "Parle-G bees wala ek peti")
    out = say("verma", "haan")
    bill = next(r for r in out if "Bill ban gaya" in r.text)
    no = current("verma")["bill_no"]
    from app.speech import say as sp
    assert sp.num_hi(no) in bill.hi


def test_owner_haan_after_count_applies_the_count_not_a_purchase():
    boss("Aaj Maggi baarah wala paanch peti aayi")       # leaves a purchase open
    boss("Maggi 12 wala asal mein 4 peti hai")
    boss("haan")
    assert book.on_hand("maggi-12pk") == 32


def _upload(name):
    src = config.SAMPLES / "bills" / f"{name}.png"
    dst = config.UPLOAD_DIR / f"t-{name}.png"
    shutil.copy(src, dst)
    return (dst.name, str(dst))


def test_vaseline_can_be_set_aside_not_forced_onto_an_item():
    r = boss(image=_upload("bill3_hul"))
    for _ in range(5):
        none = [b for b in r[0].buttons if b["id"].endswith(":none")]
        if not none:
            break
        r = boss(button=none[0]["id"])
    assert "Stock chadha doon" in r[0].text, r[0].text
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    boss(button=f"pconfirm:{p['id']}")
    assert db.one("SELECT COUNT(*) n FROM supplier_alias WHERE item_id = 'monaco-10'")["n"] == 0


def test_second_upload_of_same_bill_keeps_case_units():
    for _ in range(2):
        r = boss(image=_upload("bill1_nestle"))
        p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
        for _ in range(4):
            if "Stock chadha doon" in r[0].text:
                break
            r = boss(button=r[0].buttons[0]["id"])
        lines = owner.plines(p["id"])
        boss(button=f"pconfirm:{p['id']}")
    fam = [l for l in lines if l["item_id"] == "maggi-12pk" and (l["unit_raw"] or "").upper() in ("CS", "CTN")]
    assert all(l["base_qty"] >= 8 for l in fam)


def test_purchase_total_matches_tally_amount():
    boss("Parle-G bees wala das peti aayi, 700 rupaye peti")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    boss(button=f"pconfirm:{p['id']}")
    v = db.one("SELECT xml FROM tally_outbox WHERE kind = 'purchase' ORDER BY id DESC LIMIT 1")
    import re
    party = re.search(r"<LEDGERNAME>Mahalaxmi Traders</LEDGERNAME>.*?<AMOUNT>([\d.]+)</AMOUNT>", v["xml"])
    p = db.one("SELECT * FROM purchase WHERE id = ?", p["id"])
    assert party and abs(float(party.group(1)) - p["total"]) < 0.01


def test_short_stock_plain_haan_sends_what_is_there():
    say("verma", "Coca-Cola do litre paanch peti")
    r = say("verma", "haan bhej do")
    assert current("verma")["state"] == "awaiting_confirm", r[0].text


def test_new_item_during_short_question_is_added_not_taken_as_answer():
    say("verma", "Coca-Cola do litre paanch peti")
    say("verma", "Thums Up ek peti")
    ls = service.lines_of(current("verma")["id"])
    fams = {l["family"] for l in ls if l["status"] != "removed"}
    assert "thumsup" in fams and "coke" in fams


def test_swap_x_nahi_y():
    say("verma", "Parle-G bees wala do peti")
    say("verma", "Parle-G nahi Monaco do peti")
    ls = [l for l in service.lines_of(current("verma")["id"]) if l["status"] != "removed"]
    assert [l["family"] for l in ls] == ["monaco"]


def test_remove_item_by_voice():
    say("verma", "Parle-G bees wala ek peti, Surf Excel aadha kilo do peti")
    say("verma", "Surf nahi chahiye")
    o = current("verma")
    ls = [l for l in service.lines_of(o["id"]) if l["status"] != "removed"]
    assert [l["family"] for l in ls] == ["parleg"] and o["state"] == "awaiting_confirm"


def test_owner_spoken_thousands_rate():
    r = boss("Aaj Maggi baarah wala paanch peti aayi, ek hazaar teen sau rupaye peti")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    assert p["total"] > 6000, r[0].text


def test_implausible_quantity_never_bills_itself():
    say("verma", "Parle-G bees wala do peti")
    say("verma", "haan")                          # history: 2 peti
    book.move("parleg-20", 5000, "purchase", "purchase", None, "t")
    say("verma", "Parle-G bees wala pachaas peti")
    say("verma", "haan")
    assert current("verma")["state"] == "needs_attention"
