"""Edge cases: updates must be done correctly (stock book, reservations,
races, purchases by voice and photo, counts, supplier aliases)."""
import asyncio
import shutil

import pytest

from app import catalog, config, db
from app.orders import owner, service
from app.stock import book
from tests.edge_support import (MUNSHI, OWNER, boss, current, edge_world,  # noqa: F401
                                held_order, live_lines, orders_of, say, texts)


def stock(iid):
    return book.on_hand(iid), book.reserved(iid), book.available(iid)


def photo(name, phone=OWNER):
    src = config.SAMPLES / "bills" / name
    dst = config.UPLOAD_DIR / f"t-{name}"
    shutil.copy(src, dst)
    r = boss(image=(dst.name, str(dst)), phone=phone)
    return db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1"), r


# ---------- reservations follow the order through every path ----------

def test_clarify_and_readback_reserve_nothing():
    say("gupta", "Maggi teen packet")
    assert book.reserved("maggi-12pk") == 0
    say("gupta", "pehla")
    assert current("gupta")["state"] == "awaiting_confirm"
    assert book.reserved("maggi-12pk") == 0


def test_confirm_to_owner_reserves_and_owner_bill_turns_it_into_a_sale():
    before = book.on_hand("aashirvaad-10")
    o = held_order()
    assert stock("aashirvaad-10") == (before, 10, before - 10)
    boss(button=f"bill:{o['id']}")
    assert stock("aashirvaad-10") == (before - 10, 0, before - 10)


def test_desk_cancel_of_a_held_order_releases():
    from app import main
    o = held_order()
    asyncio.run(main.cancel_order(o["id"]))
    assert current("sharma")["state"] == "cancelled"
    assert book.reserved("aashirvaad-10") == 0


def test_desk_cannot_cancel_a_billed_order():
    from fastapi import HTTPException
    from app import main
    say("verma", "Monaco ek peti")
    say("verma", "haan")
    o = current("verma")
    with pytest.raises(HTTPException):
        asyncio.run(main.cancel_order(o["id"]))
    assert current("verma")["state"] == "billed"


def test_reopened_order_releases_then_reserves_the_new_amount():
    o = held_order()
    say("sharma", "Aashirvaad atta 3 katta")
    assert book.reserved("aashirvaad-10") == 0
    before = book.on_hand("aashirvaad-10")
    say("sharma", "haan")                          # 3 katta fit the credit limit
    assert current("sharma")["state"] == "billed"
    assert stock("aashirvaad-10") == (before - 3, 0, before - 3)


def test_short_stock_send_available_bills_exactly_what_is_there():
    say("verma", "Coca-Cola do litre paanch peti")
    say("verma", "jitna hai utna bhej do")
    say("verma", "haan")
    assert current("verma")["state"] == "billed"
    assert stock("coke-2l") == (0, 0, 0)


def test_short_stock_swap_takes_the_other_pack_and_leaves_the_first():
    r = say("verma", "Coca-Cola do litre paanch peti")
    swap = next(b["id"] for b in r[0].buttons if b["id"].endswith(":swap"))
    say("verma", button=swap)
    ls = live_lines("verma")
    assert ls[0]["item_id"] != "coke-2l"
    say("verma", "haan")
    assert book.on_hand("coke-2l") == 18


def test_short_stock_pending_bills_nothing_for_that_line():
    say("verma", "Coca-Cola do litre paanch peti aur Monaco ek peti")
    say("verma", "baad mein")
    say("verma", "haan")
    o = current("verma")
    assert o["state"] == "billed"
    assert book.on_hand("coke-2l") == 18 and book.on_hand("monaco-10") == 72


def test_stale_send_available_answer_uses_the_stock_now():
    say("verma", "Coca-Cola do litre paanch peti")            # offered 2 peti
    say("gupta", "Coca-Cola do litre ek peti")
    say("gupta", "haan")                                       # 1 peti gone
    say("verma", "jitna hai utna bhej do")
    l = live_lines("verma")[0]
    assert l["base_qty"] == 9, l
    say("verma", "haan")
    assert book.on_hand("coke-2l") == 0


def test_send_available_after_it_sold_out_asks_again():
    say("verma", "Coca-Cola do litre paanch peti")
    say("gupta", "Coca-Cola do litre do peti")
    say("gupta", "haan")                                       # all gone
    r = say("verma", "jitna hai utna bhej do")
    assert current("verma")["state"] == "clarifying", texts(r)
    assert "khatam" in r[0].text


def test_two_shops_race_for_the_last_cases():
    say("gupta", "Coca-Cola do litre do peti")
    say("verma", "Coca-Cola do litre do peti")
    say("gupta", "haan")
    r = say("verma", "haan")
    assert current("gupta")["state"] == "billed"
    v = current("verma")
    assert v["state"] == "clarifying", texts(r)       # asked again, nothing reserved
    assert "stock badla" in r[0].text
    assert stock("coke-2l") == (0, 0, 0)


def test_race_loser_takes_the_swap_and_bills():
    say("gupta", "Coca-Cola do litre do peti")
    say("verma", "Coca-Cola do litre do peti")
    say("gupta", "haan")
    r = say("verma", "haan")
    swap = next(b["id"] for b in r[0].buttons if b["id"].endswith(":swap"))
    say("verma", button=swap)
    say("verma", "haan")
    assert current("verma")["state"] == "billed"


def test_race_against_a_held_order_cannot_oversell():
    # Sharma's 10 katta wait for the owner; Verma wants the other 10 plus one
    held_order()
    r = say("verma", "Aashirvaad atta das kilo gyarah katta")
    assert current("verma")["state"] == "clarifying", texts(r)
    assert "sirf" in r[0].text


def test_owner_bill_refuses_when_stock_went_away():
    o = held_order()
    boss("Aashirvaad atta das kilo asal mein 5 katta hai")
    out = boss(button="count_yes")
    # 5 on hand, 10 reserved: the count is the truth, the bill must not oversell
    out = boss(button=f"bill:{o['id']}")
    assert current("sharma")["state"] == "needs_attention", texts(out)
    assert "Stock kam" in texts(out)
    say("sharma", "cancel")


def test_no_negative_stock_after_selling_everything():
    say("verma", "Parle-G bees wala do peti")
    say("verma", "haan")
    assert stock("parleg-20") == (0, 0, 0)
    r = say("verma", "Parle-G bees wala ek peti")
    assert current("verma")["state"] == "clarifying" and "khatam" in r[0].text


def test_clarify_give_up_sends_to_owner_without_reserving():
    say("gupta", "Maggi teen packet")
    for _ in range(3):
        say("gupta", "pata nahi")
    o = current("gupta")
    assert o["state"] == "needs_attention"
    assert not o["confirmed_at"]
    assert book.reserved("maggi-12pk") == 0


# ---------- purchases ----------

def test_voice_stock_in_confirm_twice_adds_once():
    before = book.on_hand("maggi-12pk")
    boss("Aaj Maggi baarah wala paanch peti aayi, 1300 rupaye peti")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    boss(button=f"pconfirm:{p['id']}")
    boss(button=f"pconfirm:{p['id']}")
    boss("haan")
    assert book.on_hand("maggi-12pk") == before + 40


def test_voice_stock_in_haan_then_desk_confirm_adds_once():
    from fastapi import HTTPException
    from app import main
    before = book.on_hand("maggi-12pk")
    boss("Aaj Maggi baarah wala paanch peti aayi")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    boss("haan")
    with pytest.raises(HTTPException):
        asyncio.run(main.confirm_purchase(p["id"]))
    assert book.on_hand("maggi-12pk") == before + 40


def test_concurrent_purchase_confirms_add_once(monkeypatch):
    from app import main
    from app.speech import tts
    monkeypatch.setattr(tts, "speak", lambda hi: None)
    main.LOCKS.clear()
    before = book.on_hand("maggi-12pk")
    boss("Aaj Maggi baarah wala paanch peti aayi")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    m1 = main.store("owner", OWNER, "in", "button", "Haan")
    m2 = main.store("owner", OWNER, "in", "button", "Haan")

    async def both():
        await asyncio.gather(main.process(m1, "button", "", f"pconfirm:{p['id']}"),
                             main.process(m2, "button", "", f"pconfirm:{p['id']}"),
                             owner.confirm_purchase(p["id"], OWNER))
    asyncio.run(both())
    assert book.on_hand("maggi-12pk") == before + 40


def test_voice_purchase_cancel_leaves_stock_unchanged():
    before = book.on_hand("maggi-12pk")
    boss("Aaj Maggi baarah wala paanch peti aayi")
    boss("cancel")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    assert p["state"] == "cancelled"
    assert book.on_hand("maggi-12pk") == before
    boss(button=f"pconfirm:{p['id']}")               # a late tap does nothing
    assert book.on_hand("maggi-12pk") == before


def test_cancel_button_after_confirm_does_not_undo_stock():
    before = book.on_hand("maggi-12pk")
    boss("Aaj Maggi baarah wala paanch peti aayi")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    boss("haan")
    boss(button=f"pcancel:{p['id']}")
    assert db.one("SELECT state FROM purchase WHERE id=?", p["id"])["state"] == "confirmed"
    assert book.on_hand("maggi-12pk") == before + 40


def test_two_staff_each_have_their_own_purchase():
    boss("Aaj Maggi baarah wala paanch peti aayi", phone=OWNER)
    boss("Aaj Monaco do peti aayi", phone=MUNSHI)
    boss("haan", phone=MUNSHI)
    ps = db.q("SELECT created_by, state FROM purchase ORDER BY id")
    assert ps == [{"created_by": OWNER, "state": "reviewing"},
                  {"created_by": MUNSHI, "state": "confirmed"}]


def test_voice_stock_in_rate_is_per_base_unit():
    boss("Aaj Maggi baarah wala paanch peti aayi, 1300 rupaye peti")
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    l = owner.plines(p["id"])[0]
    assert l["base_qty"] == 40 and l["rate"] == 162.5 and l["amount"] == 6500


def test_photo_purchase_confirm_twice_adds_once():
    before = book.on_hand("maggi-70")
    p, r = photo("bill1_nestle.png")
    boss(button=f"pconfirm:{p['id']}")
    boss(button=f"pconfirm:{p['id']}")
    assert book.on_hand("maggi-70") == before + 480
    assert book.on_hand("maggi-12pk") == 40 + 16 + 6     # 2 CTN + 6 PCS


def test_photo_purchase_cancel_leaves_stock_unchanged():
    before = {i["id"]: book.on_hand(i["id"]) for i in catalog.items()}
    p, r = photo("bill1_nestle.png")
    boss(button=f"pcancel:{p['id']}")
    after = {i["id"]: book.on_hand(i["id"]) for i in catalog.items()}
    assert before == after


def test_photo_unknown_row_is_left_out_not_guessed():
    p, r = photo("bill3_hul.png")
    q = r[0].buttons[-1]["id"]
    assert q.endswith(":none")
    r = boss(button=q)                          # "Ye hamara item nahi"
    assert "Stock chadha doon" in r[0].text
    boss("haan")
    for iid in ("monaco-10", "parleg-10"):      # the wrong options were not stocked
        assert db.q("SELECT 1 FROM stock_move WHERE item_id=? AND kind='purchase'", iid) == []


def test_alias_learning_maps_only_that_row_and_keeps_pieces_as_pieces():
    p, r = photo("bill2_parle.png")
    r = boss(button=r[0].buttons[0]["id"])       # PARLE-G 5/- 144N is the old pack
    boss("haan")
    al = {a["raw_norm"]: a for a in db.q("SELECT * FROM supplier_alias")}
    assert al["parleg5144n"]["item_id"] == "parleg-5-old"
    assert al["parleg5144n"]["base_qty"] == 144
    # the PCS row of the 20 wala never became a case alias
    assert all(not k.startswith("parleg2048n") or a["base_qty"] == 48 for k, a in al.items())
    # the same bill again: the learned row is sure now and pieces stay pieces
    before5, before20 = book.on_hand("parleg-5-old"), book.on_hand("parleg-20")
    p2, r2 = photo("bill2_parle.png")
    ls = {l["raw_text"]: l for l in owner.plines(p2["id"])}
    learned = next(l for k, l in ls.items() if k.startswith("PARLE-G 5/- 144N"))
    assert learned["item_id"] == "parleg-5-old" and learned["confidence"] == "sure"
    boss("haan")
    assert book.on_hand("parleg-5-old") == before5 + 288
    assert book.on_hand("parleg-20") == before20 + 192 + 24


def test_alias_from_one_supplier_does_not_leak_to_another():
    p, r = photo("bill2_parle.png")
    boss(button=r[0].buttons[0]["id"])
    boss("haan")
    assert {a["supplier_id"] for a in db.q("SELECT supplier_id FROM supplier_alias")} == {"mahalaxmi"}


def test_desk_fix_of_a_photo_row_learns_and_keeps_other_rows():
    import asyncio as aio
    from app import main
    p, r = photo("bill2_parle.png")
    ask = next(l for l in owner.plines(p["id"]) if l["options"])
    other = {l["id"]: (l["item_id"], l["base_qty"]) for l in owner.plines(p["id"])
             if l["id"] != ask["id"]}
    aio.run(main.patch_purchase_line(p["id"], ask["id"], {"item_id": "parleg-5-new"}))
    after = {l["id"]: (l["item_id"], l["base_qty"]) for l in owner.plines(p["id"])
             if l["id"] != ask["id"]}
    assert other == after
    aio.run(main.confirm_purchase(p["id"]))
    al = db.one("SELECT * FROM supplier_alias WHERE raw_norm = 'parleg5144n'")
    assert al["item_id"] == "parleg-5-new" and al["base_qty"] == 144


# ---------- counts ----------

def test_count_correction_sets_the_book():
    boss("Maggi 12 wala asal mein 4 peti hai")
    boss(button="count_yes")
    assert book.on_hand("maggi-12pk") == 32


def test_count_said_twice_applies_once():
    boss("Maggi 12 wala asal mein 4 peti hai")
    boss(button="count_yes")
    r = boss(button="count_yes")
    assert book.on_hand("maggi-12pk") == 32
    assert "baaki nahi" in texts(r)


def test_count_no_changes_nothing():
    boss("Maggi 12 wala asal mein 4 peti hai")
    boss(button="count_no")
    assert book.on_hand("maggi-12pk") == 40


def test_count_matching_the_book_moves_nothing():
    r = boss("Maggi 12 wala asal mein 5 peti hai")
    assert "Sab theek" in texts(r)
    assert not db.q("SELECT 1 FROM stock_move WHERE kind='adjust'")


def test_count_then_a_sale_keeps_the_sale():
    boss("Maggi 12 wala asal mein 4 peti hai")          # counted at this moment
    say("gupta", "Maggi 12 wala ek peti")
    say("gupta", "haan")                                # one peti leaves after the count
    boss(button="count_yes")
    assert book.on_hand("maggi-12pk") == 24             # 4 counted, 1 sold since


def test_stock_answer_shows_reserved_separately():
    held_order()
    r = boss("Aashirvaad kitna bacha hai")
    assert "order mein" in texts(r)
