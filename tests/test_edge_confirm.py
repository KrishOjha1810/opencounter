"""Edge cases: never bill without a real yes, for exactly this order."""
import asyncio

import pytest

from app import db
from app.nlu import intent
from app.orders import service
from app.stock import book
from tests.edge_support import (boss, current, edge_world, held_order,  # noqa: F401
                                orders_of, say, texts, yes_button)

ORDER = "Parle-G das wala ek peti"


def readback(pid="gupta", text=ORDER):
    r = say(pid, text)
    o = current(pid)
    assert o["state"] == "awaiting_confirm", texts(r)
    return o, r


# ---------- ambiguous yes words never bill ----------

NOT_YES = [
    "haan... ruko", "haan ruko", "haan nahi", "nahi haan", "theek hai kal bhejna",
    "haan kal bhej dena", "haan lekin", "haan par baad mein", "haan ek minute",
    "haan wait", "theek hai, ek minute", "hmm", "achha", "acha", "haan?",
    "kya?", "ruko", "haan bhai kal", "haan... nahi nahi",
]


@pytest.mark.parametrize("words", NOT_YES)
def test_ambiguous_words_do_not_bill(words):
    o, _ = readback()
    say("gupta", words)
    after = db.one("SELECT * FROM orders WHERE id = ?", o["id"])
    assert after["state"] in ("awaiting_confirm", "clarifying"), words
    assert book.reserved("parleg-10") == 0
    assert not db.q("SELECT 1 FROM stock_move WHERE kind='sale' AND ref_id=?", o["id"])


@pytest.mark.parametrize("words", ["haan... ruko", "hmm", "achha", "haan?", "ruko"])
def test_unclear_reply_to_a_readback_says_the_order_waits(words):
    readback()
    r = say("gupta", words)
    assert "pakka nahi hua" in r[0].text, r[0].text
    assert any(b["id"].startswith("yes:") for b in r[0].buttons)


REAL_YES = ["haan", "haan ji theek hai", "ji bhaiya bhej do", "हाँ", "ठीक है",
            "sahi hai", "ok", "okay done", "haan sab sahi hai bhej do",
            "achha theek hai", "हाँ भेज दो", "bilkul"]


@pytest.mark.parametrize("words", REAL_YES)
def test_real_yes_bills_once(words):
    o, _ = readback()
    r = say("gupta", words)
    assert current("gupta")["state"] == "billed", (words, texts(r))


def test_yes_with_a_change_is_a_correction_not_a_yes():
    readback()
    r = say("gupta", "ok but Parle-G das wala 2 peti kar do")
    o = current("gupta")
    assert o["state"] == "awaiting_confirm", texts(r)
    assert service.lines_of(o["id"])[0]["qty"] == 2
    assert "sahi hai" in r[0].text.lower()


def test_haan_with_a_number_is_a_correction():
    readback()
    say("gupta", "haan 3 peti")
    o = current("gupta")
    assert o["state"] == "awaiting_confirm"
    assert service.lines_of(o["id"])[0]["qty"] == 3


def test_plain_nahi_asks_what_to_change_and_keeps_order():
    o, _ = readback()
    r = say("gupta", "nahi")
    assert "badalna" in r[0].text.lower()
    assert current("gupta")["state"] == "awaiting_confirm"


def test_yes_word_lexicon_question_mark_and_ack():
    assert not intent.is_yes("haan?")
    assert not intent.is_yes("achha")
    assert intent.is_yes("achha theek hai")
    assert intent.is_yes("haan ji")


# ---------- yes in the wrong context ----------

def test_yes_with_no_open_order_creates_nothing():
    r = say("gupta", "haan")
    assert "Koi order khula nahi" in r[0].text
    assert not orders_of("gupta")


def test_yes_during_a_question_does_not_bill():
    say("gupta", "Maggi teen packet")
    assert current("gupta")["state"] == "clarifying"
    r = say("gupta", button=f"yes:{current('gupta')['id']}")
    assert current("gupta")["state"] == "clarifying", texts(r)


def test_yes_from_another_shop_for_my_order_is_refused():
    o, r = readback("gupta")
    btn = yes_button(r)
    out = say("verma", button=btn)
    assert current("gupta")["state"] == "awaiting_confirm"
    assert "purana" in out[0].text.lower() or "khula nahi" in out[0].text.lower()


def test_yes_from_another_shop_with_its_own_open_order_is_refused():
    o, r = readback("gupta")
    readback("verma", "Parle-G bees wala ek peti")
    say("verma", button=yes_button(r))
    assert current("gupta")["state"] == "awaiting_confirm"
    assert current("verma")["state"] == "awaiting_confirm"


def test_old_yes_button_after_the_order_changed_reads_back_again():
    o, r1 = readback()
    old = yes_button(r1)
    r2 = say("gupta", "Parle-G das wala teen peti")
    out = say("gupta", button=old)
    assert current("gupta")["state"] == "awaiting_confirm", texts(out)
    assert "badal" in out[0].text.lower() and "3 peti" in out[0].text
    # the fresh button does bill
    say("gupta", button=yes_button(out))
    assert current("gupta")["state"] == "billed"


def test_yes_button_without_version_still_works():
    o, _ = readback()
    say("gupta", button=f"yes:{o['id']}")
    assert current("gupta")["state"] == "billed"


def test_yes_button_of_a_cancelled_order_does_not_bill_the_next_one():
    o1, r1 = readback()
    say("gupta", "cancel")
    readback("gupta", "Monaco ek peti")
    out = say("gupta", button=yes_button(r1))
    assert current("gupta")["state"] == "awaiting_confirm"
    assert "purana" in out[0].text.lower()


def test_malformed_buttons_never_crash_or_bill():
    o, _ = readback()
    for b in ["yes:abc", "yes:", "opt:x:y", "short:1", "opt:1:abc", "zzz", "yes:99999"]:
        say("gupta", button=b)
    assert current("gupta")["state"] == "awaiting_confirm"


def test_haan_after_owner_cancelled_creates_nothing():
    o, _ = readback()
    service.cancel(o, "desk")
    r = say("gupta", "haan")
    assert current("gupta")["state"] == "cancelled"
    assert "khula nahi" in r[0].text
    assert len(orders_of("gupta")) == 1


def test_yes_tap_after_owner_cancelled_is_refused():
    o, r = readback()
    service.cancel(o, "desk")
    say("gupta", button=yes_button(r))
    assert current("gupta")["state"] == "cancelled"


def test_haan_twice_in_a_row_bills_once():
    readback()
    say("gupta", "haan")
    r = say("gupta", "haan")
    assert len([o for o in orders_of("gupta") if o["state"] == "billed"]) == 1
    assert "khula nahi" in r[0].text


def test_concurrent_yes_through_process_bills_exactly_once(monkeypatch):
    from app import main
    from app.speech import tts
    monkeypatch.setattr(tts, "speak", lambda hi: None)
    main.LOCKS.clear()
    o, r = readback()
    btn = yes_button(r)
    m1 = main.store("order", "gupta", "in", "text", "haan")
    m2 = main.store("order", "gupta", "in", "button", "Haan, sahi hai")

    async def both():
        await asyncio.gather(main.process(m1, "text", "haan"),
                             main.process(m2, "button", "", btn))
    asyncio.run(both())
    assert db.one("SELECT state FROM orders WHERE id = ?", o["id"])["state"] == "billed"
    assert db.one("SELECT COUNT(*) n FROM tally_outbox WHERE kind='sale'")["n"] == 1
    assert len(db.q("SELECT 1 FROM stock_move WHERE kind='sale' AND ref_id=?", o["id"])) == 1


def test_concurrent_owner_voice_and_desk_bill_bill_once(monkeypatch):
    import httpx
    from app import main
    from app.speech import tts
    monkeypatch.setattr(tts, "speak", lambda hi: None)
    main.LOCKS.clear()
    o = held_order()
    m = main.store("owner", "+910000000001", "in", "text", "haan bana do")

    async def both():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                     base_url="http://oc") as c:
            return await asyncio.gather(main.process(m, "text", "haan bana do"),
                                        c.post(f"/api/orders/{o['id']}/bill"))
    asyncio.run(both())
    assert current("sharma")["state"] == "billed"
    assert db.one("SELECT COUNT(*) n FROM tally_outbox WHERE kind='sale'")["n"] == 1


def test_owner_bill_of_an_order_awaiting_the_shops_yes_is_refused():
    o, _ = readback()
    out = boss(button=f"bill:{o['id']}")
    assert current("gupta")["state"] == "awaiting_confirm"
    assert "nahi ho sakta" in texts(out)


def test_owner_bill_of_a_clarifying_order_is_refused():
    say("gupta", "Maggi teen packet")
    o = current("gupta")
    boss(button=f"bill:{o['id']}")
    assert current("gupta")["state"] == "clarifying"


def test_owner_billing_twice_bills_once():
    o = held_order()
    boss(button=f"bill:{o['id']}")
    out = boss(button=f"bill:{o['id']}")
    assert current("sharma")["state"] == "billed"
    assert "nahi ho sakta" in texts(out)


def test_owner_haan_with_two_held_orders_asks_which():
    a = held_order("sharma")
    say("gupta", "Monaco do-teen peti")          # a vague quantity goes to the owner
    say("gupta", "haan")
    b = current("gupta")
    assert b["state"] == "needs_attention"
    from app.orders import state
    state.ASKED.clear()                          # no specific question pending
    out = boss("haan bana do")
    assert current("sharma")["state"] == "needs_attention"
    assert current("gupta")["state"] == "needs_attention"
    ids = [b_["id"] for r in out for b_ in r.buttons]
    assert f"bill:{a['id']}" in ids and f"bill:{b['id']}" in ids, texts(out)
    boss(button=f"bill:{a['id']}")
    assert current("sharma")["state"] == "billed"
    assert current("gupta")["state"] == "needs_attention"


def test_owner_haan_answers_the_latest_question_only():
    o = held_order()
    out = boss("haan")
    assert current("sharma")["state"] == "billed", texts(out)
    out = boss("haan")                            # nothing asked any more
    assert "Kis cheez ke liye haan" in texts(out)


def test_retailer_cancel_after_confirm_releases_and_owner_cannot_bill():
    o = held_order()
    assert book.reserved("aashirvaad-10") == 10
    say("sharma", "cancel")
    assert current("sharma")["state"] == "cancelled"
    assert book.reserved("aashirvaad-10") == 0
    boss(button=f"bill:{o['id']}")
    assert current("sharma")["state"] == "cancelled"


def test_correction_after_confirm_reopens_the_same_order():
    o = held_order()
    r = say("sharma", "Aashirvaad atta 2 katta kar do")
    assert len(orders_of("sharma")) == 1, "a second order was started"
    after = current("sharma")
    assert after["id"] == o["id"] and after["state"] == "awaiting_confirm", texts(r)
    assert book.reserved("aashirvaad-10") == 0
    assert any(x.line == "owner" for x in r)            # owner is told
    out = boss(button=f"bill:{o['id']}")                # the old ask no longer bills
    assert current("sharma")["state"] == "awaiting_confirm", texts(out)
    say("sharma", "haan")
    assert current("sharma")["state"] == "billed"
    assert service.lines_of(o["id"])[0]["qty"] == 2


def test_new_items_after_confirm_start_a_new_order():
    held_order()
    say("sharma", "Monaco ek peti")
    os_ = orders_of("sharma")
    assert len(os_) == 2 and os_[0]["state"] == "needs_attention"


def test_bill_copy_request_sends_the_latest_bill_and_starts_no_order():
    readback()
    say("gupta", "haan")
    o = current("gupta")
    r = say("gupta", "bill bhej do")
    assert f"number {o['bill_no']}" in r[0].text and r[0].document
    assert len(orders_of("gupta")) == 1


def test_auto_bill_off_sends_every_confirmed_order_to_owner(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "AUTO_BILL", False)
    readback()
    r = say("gupta", "haan")
    assert current("gupta")["state"] == "needs_attention"
    assert any("auto-bill band" in x.text for x in r if x.line == "owner")
