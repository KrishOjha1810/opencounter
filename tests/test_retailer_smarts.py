"""Smarter Order line without guessing: habit reminders, the shop's own
words, enquiries and trade schemes (app/orders/habits.py, vocab.py,
enquiry.py, schemes.py)."""
import asyncio
from datetime import datetime, timedelta

import pytest

from app import catalog, db
from app.orders import habits, owner, schemes, service, state, vocab
from app.stock import book
from app.tally import client, xml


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


def boss(text=None, button=None, phone="+910000000001"):
    return asyncio.run(owner.on_message(phone, text or "", button, None))


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


def orders_of(pid):
    return db.q("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                "'OC-SEED%' ORDER BY id", pid)


def items_in(o):
    return [l["item_id"] for l in service.lines_of(o["id"])
            if l["status"] == "ok" and l["item_id"]]


def btn(reply, prefix):
    return next(b["id"] for b in reply.buttons if b["id"].startswith(prefix))


def add_stock(item_id, qty):
    book.move(item_id, qty, "adjust", "test", None, "test")


def texts(rs):
    return " | ".join(r.text for r in rs)


# ====================================================================== habits

def test_cycle_found_from_billed_history():
    c = habits.cycles("gupta")
    assert c and c[0]["item_id"] == "surf-1kg"
    assert c[0]["gap"] == 7 and c[0]["since"] == 9
    assert habits.cycles("verma") == []          # one past buy is no cycle


def test_readback_offers_one_suggestion_with_separate_buttons():
    r = say("gupta", "Parle-G das wala ek peti")
    rb = r[-1]
    assert current("gupta")["state"] == "awaiting_confirm"
    assert "Surf Excel ek kilo har hafte lete ho, 9 din ho gaye" in rb.text
    assert rb.text.rstrip().endswith("Itna order sahi hai?")   # the read-back's question is last
    labels = [b["label"] for b in rb.buttons]
    assert labels[0] == "Haan, bill banao" and "Surf bhi jodo" in labels and "Surf nahi" in labels
    assert "सही है" in rb.hi
    assert "surf-1kg" not in items_in(current("gupta"))


def test_plain_haan_never_adds_the_suggestion():
    say("gupta", "Parle-G das wala ek peti")
    before = book.on_hand("surf-1kg")
    r = say("gupta", "haan")
    o = current("gupta")
    assert o["state"] == "billed", texts(r)
    assert items_in(o) == ["parleg-10"]
    assert book.on_hand("surf-1kg") == before
    assert db.one("SELECT state FROM suggestion")["state"] == "ignored"


def test_haan_button_while_suggestion_pending_bills_exact_lines():
    r = say("gupta", "Parle-G das wala ek peti")
    say("gupta", button=btn(r[-1], "yes:"))
    o = current("gupta")
    assert o["state"] == "billed" and items_in(o) == ["parleg-10"]


def test_suggestion_button_adds_then_needs_a_fresh_yes():
    r = say("gupta", "Parle-G das wala ek peti")
    old_yes = btn(r[-1], "yes:")
    r = say("gupta", button=btn(r[-1], "sugg:"))
    o = current("gupta")
    assert o["state"] == "awaiting_confirm", texts(r)
    assert "surf-1kg" in items_in(o)
    assert "1 peti Surf Excel ek kilo" in r[-1].text and "Sahi hai?" in r[-1].text
    assert book.reserved("surf-1kg") == 0                    # nothing yet
    # the "Haan" of the first read-back (without Surf) is stale now
    r = say("gupta", button=old_yes)
    assert current("gupta")["state"] == "awaiting_confirm"
    assert "badal chuka" in r[0].text
    r = say("gupta", button=btn(r[0], "yes:"))
    o = current("gupta")
    assert o["state"] == "billed", texts(r)
    assert sorted(items_in(o)) == ["parleg-10", "surf-1kg"]


def test_saying_the_item_adds_it_and_nahi_declines():
    say("gupta", "Parle-G das wala ek peti")
    r = say("gupta", "haan Surf bhi bhej do")
    assert "surf-1kg" in items_in(current("gupta")), texts(r)
    say("gupta", "cancel")
    say("gupta", "Parle-G das wala ek peti")
    say("gupta", "cancel")    # the suggestion was ignored today: quiet for the day
    db.run("DELETE FROM suggestion")
    say("gupta", "Parle-G das wala ek peti")
    r = say("gupta", "Surf nahi chahiye")
    o = current("gupta")
    assert o["state"] == "awaiting_confirm" and "surf-1kg" not in items_in(o), texts(r)
    assert "har hafte" not in r[-1].text
    assert db.one("SELECT state FROM suggestion ORDER BY id DESC")["state"] == "declined"


def test_nahi_suppresses_for_seven_days_then_it_comes_back():
    r = say("gupta", "Parle-G das wala ek peti")
    say("gupta", button=btn(r[-1], "suggno:"))
    say("gupta", "haan")
    r = say("gupta", "Parle-G das wala ek peti")
    assert "har hafte" not in r[-1].text
    say("gupta", "cancel")
    eight = (datetime.now() - timedelta(days=8)).isoformat(timespec="seconds")
    db.run("UPDATE suggestion SET decided_at = ? WHERE state = 'declined'", eight)
    db.run("DELETE FROM suggestion WHERE state != 'declined'")
    r = say("gupta", "Parle-G das wala ek peti")
    assert "har hafte" in r[-1].text


def test_no_suggestion_when_the_order_was_clarified_or_short():
    r = say("gupta", "Maggi teen packet")
    r = say("gupta", "pehla")
    assert "Sahi hai" in r[-1].text and "har hafte" not in r[-1].text
    say("gupta", "cancel")
    r = say("gupta", "Coca-Cola do litre paanch peti")       # short: a question
    r = say("gupta", "jitna hai utna bhej do")
    assert "har hafte" not in r[-1].text


def test_suggestion_never_for_an_item_already_in_the_order():
    r = say("gupta", "Surf Excel aadha kilo ek peti")
    assert "har hafte" not in r[-1].text


def test_suggestion_item_gone_between_offer_and_yes():
    r = say("gupta", "Parle-G das wala ek peti")
    sugg = btn(r[-1], "sugg:")
    book.move("surf-1kg", -book.on_hand("surf-1kg"), "adjust", "test", None, "t")
    r = say("gupta", button=sugg)
    o = current("gupta")
    assert "surf-1kg" not in items_in(o)
    assert "stock mein nahi" in r[0].text
    assert "Sahi hai?" in r[-1].text
    say("gupta", "haan")
    assert current("gupta")["state"] == "billed"


def test_stale_suggestion_button_after_bill():
    r = say("gupta", "Parle-G das wala ek peti")
    sugg = btn(r[-1], "sugg:")
    say("gupta", "haan")
    r = say("gupta", button=sugg)
    assert "purana" in r[0].text.lower()
    assert items_in(current("gupta")) == ["parleg-10"]


def test_at_most_one_suggestion_per_order():
    r = say("gupta", "Parle-G das wala ek peti")
    say("gupta", button=btn(r[-1], "suggno:"))
    r = say("gupta", "Parle-G das wala do peti")              # a correction
    assert "har hafte" not in r[-1].text
    assert db.one("SELECT COUNT(*) n FROM suggestion")["n"] == 1


# ====================================================================== words

def learn_surf_bada(pid="gupta", pick="ek kilo wala", times=3):
    for _ in range(times):
        r = say(pid, "Surf bada wala ek peti")
        assert "kaunsa" in r[-1].text.lower(), texts(r)
        r = say(pid, pick)
        assert "Sahi hai" in r[-1].text, texts(r)
        r = say(pid, "haan")
        assert current(pid)["state"] == "billed", texts(r)


@pytest.fixture
def stocked():
    for i in ("surf-1kg", "surf-500"):
        add_stock(i, 400)


def test_key_of_drops_numbers_units_and_generic_words():
    assert vocab.key_of("Surf bada wala 2 peti bhej do") == "surf bada"
    assert vocab.key_of("2 peti wala de do") is None
    assert vocab.key_of("das packet") is None


def test_never_learnable_phrases():
    assert not vocab.learnable("surf", "surf-1kg")               # brand only
    assert not vocab.learnable("surf excel", "surf-1kg")         # brand only
    assert not vocab.learnable("bada", "surf-1kg")               # no brand: leaks
    assert not vocab.learnable(None, "surf-1kg")
    assert not vocab.learnable("maggi family", "maggi-70")       # catalogue says 12-pack
    assert vocab.learnable("surf bada", "surf-1kg")


def test_word_becomes_trusted_after_two_more_billed_confirmations(stocked):
    learn_surf_bada(times=1)
    w = vocab.word("gupta", "surf bada")
    assert w["state"] == "candidate" and w["confirms"] == 0
    # a candidate never answers alone; it is offered first
    r = say("gupta", "Surf bada wala ek peti")
    assert "kaunsa" in r[-1].text.lower()
    assert r[-1].buttons[0]["label"] == "Surf Excel ek kilo"
    say("gupta", "pehla")
    say("gupta", "haan")
    assert vocab.word("gupta", "surf bada")["confirms"] == 1
    learn_surf_bada(times=1)
    w = vocab.word("gupta", "surf bada")
    assert w["state"] == "trusted" and w["trusted_at"]


def test_trusted_word_is_check_first_time_and_named_in_readback(stocked):
    learn_surf_bada()
    r = say("gupta", "Surf bada wala ek peti")
    o = current("gupta")
    l = service.lines_of(o["id"])[0]
    assert o["state"] == "awaiting_confirm", texts(r)
    assert l["item_id"] == "surf-1kg" and l["confidence"] == "check"
    assert "Surf Excel ek kilo, jo aap 'surf bada' bolte ho" in r[-1].text
    say("gupta", "haan")
    assert current("gupta")["state"] == "billed"
    assert vocab.word("gupta", "surf bada")["alone"] == 1
    r = say("gupta", "Surf bada wala ek peti")
    l = service.lines_of(current("gupta")["id"])[0]
    assert l["confidence"] == "sure" and "'surf bada'" in r[-1].text


def test_cancelled_or_unconfirmed_orders_teach_nothing(stocked):
    say("gupta", "Surf bada wala ek peti")
    say("gupta", "ek kilo wala")
    say("gupta", "cancel")
    say("gupta", "Surf bada wala ek peti")
    say("gupta", "ek kilo wala")                    # read back, never confirmed
    assert vocab.word("gupta", "surf bada") is None


def test_changed_answer_teaches_nothing(stocked):
    say("gupta", "Surf bada wala ek peti")
    say("gupta", "ek kilo wala")
    say("gupta", "Surf aadha kilo ek peti")          # he changed the line
    r = say("gupta", "haan")
    assert current("gupta")["state"] == "billed", texts(r)
    assert vocab.word("gupta", "surf bada") is None


def test_learned_words_are_per_party(stocked):
    learn_surf_bada("gupta", "ek kilo wala")
    learn_surf_bada("verma", "aadha kilo wala")
    assert vocab.word("gupta", "surf bada")["item_id"] == "surf-1kg"
    assert vocab.word("verma", "surf bada")["item_id"] == "surf-500"
    say("gupta", "Surf bada wala ek peti")
    say("verma", "Surf bada wala ek peti")
    assert items_in(current("gupta")) == ["surf-1kg"]
    assert items_in(current("verma")) == ["surf-500"]
    say("jaiambe", "Surf bada wala ek peti")        # nobody taught Jai Ambe
    assert current("jaiambe")["state"] == "clarifying"


def test_poisoned_word_is_demoted_by_one_correction(stocked):
    learn_surf_bada(pick="aadha kilo wala")          # three mistaken answers
    assert vocab.word("gupta", "surf bada")["state"] == "trusted"
    r = say("gupta", "Surf bada wala ek peti")
    assert items_in(current("gupta")) == ["surf-500"]
    r = say("gupta", "nahi, ek kilo wala")
    w = vocab.word("gupta", "surf bada")
    assert w["state"] == "candidate" and w["confirms"] == 0
    assert items_in(current("gupta")) == ["surf-1kg"], texts(r)
    assert "Sahi hai" in r[-1].text and "bolte ho" not in r[-1].text
    say("gupta", "cancel")
    r = say("gupta", "Surf bada wala ek peti")       # asked again now
    assert current("gupta")["state"] == "clarifying"


def test_unclear_correction_demotes_and_asks(stocked):
    learn_surf_bada()
    say("gupta", "Surf bada wala ek peti")
    r = say("gupta", "nahi chhota wala")
    assert vocab.word("gupta", "surf bada")["state"] == "candidate"
    assert current("gupta")["state"] == "clarifying"
    assert r[-1].buttons[0]["label"] == "Surf Excel aadha kilo"


def test_bare_nahi_does_not_demote(stocked):
    learn_surf_bada()
    say("gupta", "Surf bada wala ek peti")
    r = say("gupta", "nahi")
    assert "Kya badalna hai" in r[0].text
    assert vocab.word("gupta", "surf bada")["state"] == "trusted"


def test_correction_naming_the_item_demotes(stocked):
    learn_surf_bada()
    say("gupta", "Surf bada wala ek peti")
    say("gupta", "Surf aadha kilo ek peti")
    assert vocab.word("gupta", "surf bada")["state"] == "candidate"


def test_owner_lists_and_forgets_a_word(stocked):
    learn_surf_bada()
    r = boss("Gupta ke shabd kya seekhe")
    assert "'surf bada' = Surf Excel ek kilo (seekh liya)" in r[0].text
    r = boss("Gupta ka bada wala bhool jao")
    assert "Bhool gaye" in r[0].text
    assert vocab.word("gupta", "surf bada") is None
    r = say("gupta", "Surf bada wala ek peti")
    assert current("gupta")["state"] == "clarifying"
    r = boss("Sharma ka bada wala bhool jao")
    assert "koi seekha hua shabd nahi" in r[0].text


def test_words_api_lists_and_deletes(stocked):
    from fastapi.testclient import TestClient
    from app.main import app
    learn_surf_bada()
    with TestClient(app) as c:
        ws = c.get("/api/words").json()
        assert ws[0]["phrase"] == "surf bada" and ws[0]["state"] == "trusted"
        assert c.delete("/api/words/gupta/surf bada").json() == {"ok": True}
        assert c.get("/api/words").json() == []
        assert c.delete("/api/words/gupta/surf bada").status_code == 404


# ====================================================================== enquiries

@pytest.mark.parametrize("text", [
    "Maggi ka rate kya hai", "maggi raet kya hai", "Maggi kitna ka hai",
    "मैगी का रेट क्या है", "Maggi ka bhav batao"])
def test_rate_enquiry_answers_and_opens_no_order(text):
    r = say("gupta", text)
    assert "MRP 15" in r[0].text and "MRP 168" in r[0].text, texts(r)
    assert "stock mein" in r[0].text and r[0].hi
    assert orders_of("gupta") == []


def test_parle_kitne_ka_with_price_point_is_one_item():
    r = say("gupta", "Parle-G 10 wala kitne ka hai")
    assert r[0].text.count("MRP") == 1 and "Parle-G 10 wala" in r[0].text
    assert orders_of("gupta") == []


def test_stock_enquiry():
    r = say("gupta", "Surf hai kya")
    assert "Surf Excel ek kilo: haan" in r[0].text
    r = say("gupta", "Maggi special milega?")
    assert "abhi khatam" in r[0].text
    assert orders_of("gupta") == []


def test_arrival_enquiry_tells_the_owner_when_out():
    r = say("gupta", "coke 2 litre kab aayega")
    assert "stock mein hai" in r[0].text
    r = say("gupta", "Maggi special kab aayega")
    assert "khatam" in r[0].text
    assert any(x.line == "owner" and "kab aayega" in x.text for x in r)
    assert orders_of("gupta") == []


def test_unknown_item_enquiry():
    r = say("gupta", "Tide ka rate kya hai")
    assert "hamare paas nahi" in r[0].text
    assert orders_of("gupta") == []


def test_enquiry_mixed_with_order_answers_and_orders():
    r = say("gupta", "Maggi ka rate kya hai, aur 2 peti Surf Excel ek kilo bhejo")
    assert "MRP 15" in r[0].text
    o = current("gupta")
    assert o and items_in(o) == ["surf-1kg"], texts(r)
    l = service.lines_of(o["id"])[0]
    assert l["qty"] == 2 and l["unit"] == "peti"
    assert all(i.split("-")[0] != "maggi" for i in items_in(o))


def test_enquiry_phrased_like_an_order_never_takes_the_number():
    r = say("gupta", "Maggi hai kya, 2 peti")
    assert orders_of("gupta") == [], texts(r)
    assert "poora boliye" in r[-1].text
    r = say("gupta", "Parle-G 10 wala 5 peti ka rate kya hai")
    assert orders_of("gupta") == []


def test_enquiry_never_changes_an_open_order():
    say("gupta", "Parle-G das wala ek peti")
    o = current("gupta")
    before = [(l["item_id"], l["qty"]) for l in service.lines_of(o["id"])]
    r = say("gupta", "Surf ka rate kya hai")
    o2 = current("gupta")
    assert o2["id"] == o["id"] and o2["state"] == "awaiting_confirm"
    assert [(l["item_id"], l["qty"]) for l in service.lines_of(o["id"])] == before
    assert "MRP 152" in r[0].text and "sahi hai" in r[-1].text.lower()


def test_enquiry_during_a_question_is_about_that_family_and_answers_nothing():
    say("gupta", "Maggi teen packet")
    o = current("gupta")
    r = say("gupta", "12 wala kitne ka hai")
    o2 = current("gupta")
    assert o2["state"] == "clarifying" and o2["pending_line"] == o["pending_line"]
    assert "Maggi 12 wala family pack: MRP 168" in r[0].text, texts(r)
    assert "kaunsa" in r[-1].text.lower()
    assert service.lines_of(o["id"])[0]["item_id"] is None


def test_balance_question_still_goes_to_balance():
    r = say("gupta", "mera hisaab kitna hai")
    assert "baaki" in r[0].text


# ====================================================================== schemes

def test_scheme_free_line_reduces_stock_and_reaches_tally():
    add_stock("parleg-10", 72 * 10)              # 15 peti now
    r = say("verma", "Parle-G das wala das peti")
    o = current("verma")
    rb = r[-1].text
    assert "1 peti Parle-G 10 wala free (scheme)" in rb, rb
    assert "10 peti par 1 peti free" in rb
    free = [l for l in service.lines_of(o["id"]) if schemes.is_free(l["id"])]
    assert len(free) == 1 and free[0]["rate"] == 0 and free[0]["base_qty"] == 72
    total = o["total"]
    before = book.on_hand("parleg-10")
    r = say("verma", "haan")
    o = current("verma")
    assert o["state"] == "billed" and o["tally_status"] == "posted", texts(r)
    assert o["total"] == total                       # free goods cost nothing
    assert book.on_hand("parleg-10") == before - 11 * 72
    v = db.one("SELECT * FROM tally_outbox WHERE kind = 'sale' ORDER BY id DESC")
    assert v["status"] == "posted" and "<AMOUNT>0.00</AMOUNT>" in v["xml"]


def test_zero_amount_line_balances_in_xml():
    lines = [{"item_name": "Parle-G 10", "unit_tally": "Pcs", "base_qty": 720,
              "rate": 8.3, "amount": 5976.0, "gst_rate": 5},
             {"item_name": "Parle-G 10", "unit_tally": "Pcs", "base_qty": 72,
              "rate": 0, "amount": 0, "gst_rate": 5}]
    x = xml.sales("Demo Wholesale Traders", "20261129", "1", "R1",
                  "Gupta Kirana Store", lines, "t")
    assert "<RATE>0.00/Pcs</RATE>" in x
    from mocktally.server import check
    import xml.etree.ElementTree as ET
    assert check(ET.fromstring(x).find(".//VOUCHER")) == ""


def test_just_below_threshold_is_mentioned_once_and_never_added():
    add_stock("parleg-10", 72 * 10)
    r = say("verma", "Parle-G das wala nau peti")
    rb = r[-1].text
    assert "1 peti aur lo to 1 peti free" in rb, rb
    o = current("verma")
    assert not any(schemes.is_free(l["id"]) for l in service.lines_of(o["id"]))
    r = say("verma", "Parle-G das wala nau peti")    # read back again
    assert "aur lo to" not in r[-1].text
    say("verma", "haan")
    assert book.on_hand("parleg-10") == 15 * 72 - 9 * 72


def test_free_goods_short_when_stock_covers_paid_only():
    add_stock("parleg-10", 72 * 5 + 30)              # 10 peti and 30 packets
    r = say("verma", "Parle-G das wala das peti")
    o = current("verma")
    rb = r[-1].text
    assert "free maal poora stock mein nahi" in rb, rb
    free = [l for l in service.lines_of(o["id"]) if schemes.is_free(l["id"])]
    assert free and free[0]["base_qty"] == 30
    r = say("verma", "haan")
    o = current("verma")
    assert o["state"] == "needs_attention"
    assert schemes.SHORT_REASON in o["attention"]
    boss(button=f"bill:{o['id']}")
    assert current("verma")["state"] == "billed"
    assert book.on_hand("parleg-10") == 0


def test_scheme_with_short_stock_choice():
    r = say("verma", "Parle-G das wala das peti")    # only 5 peti in stock
    assert "sirf 5 peti" in r[-1].text
    r = say("verma", "jitna hai utna bhej do")
    o = current("verma")
    assert not any(schemes.is_free(l["id"]) for l in service.lines_of(o["id"]))
    assert "free (scheme)" not in r[-1].text
    say("verma", "haan")
    assert book.on_hand("parleg-10") == 0


def test_scheme_free_goods_of_another_item():
    r = say("verma", "Coca-Cola 250 ml do peti")
    o = current("verma")
    rb = r[-1].text
    assert "2 botal Thums Up 250 ml free (scheme)" in rb, rb
    before = book.on_hand("thumsup-250")
    say("verma", "haan")
    assert book.on_hand("thumsup-250") == before - 2


def test_correction_below_threshold_drops_free_line():
    add_stock("parleg-10", 72 * 10)
    say("verma", "Parle-G das wala das peti")
    r = say("verma", "Parle-G das wala 4 peti")
    o = current("verma")
    assert not any(schemes.is_free(l["id"]) for l in service.lines_of(o["id"]))
    assert "free (scheme)" not in r[-1].text


def test_repeat_never_copies_free_goods():
    add_stock("parleg-10", 72 * 10)
    say("verma", "Parle-G das wala das peti")
    say("verma", "haan")
    r = say("verma", "kal wala order repeat kar do")
    o = current("verma")
    paid = [l for l in service.lines_of(o["id"]) if not schemes.is_free(l["id"])]
    assert len(paid) == 1 and paid[0]["qty"] == 10


def test_quantity_change_does_not_demote_a_word(stocked):
    learn_surf_bada()
    say("gupta", "Surf bada wala ek peti")
    say("gupta", "Surf do peti")
    assert vocab.word("gupta", "surf bada")["state"] == "trusted"
    r = say("gupta", "nahi, 2 peti")
    assert vocab.word("gupta", "surf bada")["state"] == "trusted", texts(r)


def test_bill_and_order_status_questions_are_not_item_enquiries():
    r = say("gupta", "mera order kab aayega")
    assert "hamare paas nahi" not in r[0].text
    r = say("gupta", "bill bhej do")
    assert "hamare paas nahi" not in r[0].text and "MRP" not in r[0].text


def test_enquiry_with_order_words_is_answered_not_ordered():
    r = say("gupta", "Maggi kitne ka hai 2 peti bhej do")
    assert orders_of("gupta") == []
    assert "MRP" in r[0].text and "poora boliye" in r[-1].text


# ---- from the review: each case once broke an invariant

def test_one_order_with_repeated_lines_counts_once(stocked):
    say("verma", "surf bada 1 packet, surf bada 2 packet, surf bada 3 packet")
    for _ in range(3):
        if current("verma")["state"] != "clarifying":
            break
        say("verma", "ek kilo wala")
    say("verma", "haan")
    assert current("verma")["state"] == "billed"
    w = vocab.word("verma", "surf bada")
    assert w["state"] == "candidate" and w["confirms"] == 0


def test_enquiry_with_bill_words_never_changes_the_order():
    say("verma", "Parle-G bees wala ek peti")
    o = current("verma")
    r = say("verma", "Surf Excel ek kilo ka rate kya hai, phir bill bhej do")
    assert "MRP 152" in r[0].text
    assert items_in(current("verma")) == ["parleg-20"]
    r = say("verma", "Coke 2 litre hai kya, ho to bill mein do peti daal dena")
    assert items_in(current("verma")) == ["parleg-20"] and current("verma")["id"] == o["id"]


@pytest.mark.parametrize("text", ["Surf hai?", "Surf milta hai?", "Maggi kitne rupaye",
                                  "Maggi 2 peti ka kya lagega"])
def test_more_enquiry_wordings_open_no_order(text):
    r = say("gupta", text)
    assert orders_of("gupta") == [], texts(r)


def test_short_stock_answer_is_not_an_enquiry():
    say("verma", "Coca-Cola do litre paanch peti")
    r = say("verma", "jitna milega utna bhej do")
    assert current("verma")["state"] == "awaiting_confirm", texts(r)


def test_rejecting_a_learned_pack_while_naming_the_brand(stocked):
    learn_surf_bada()
    say("gupta", "Surf bada wala 2 peti")
    r = say("gupta", "Surf aadha kilo wala")
    assert vocab.word("gupta", "surf bada")["state"] == "candidate"
    assert items_in(current("gupta")) == ["surf-500"], texts(r)
    say("gupta", "cancel")
    learn_surf_bada(times=2)                       # trusted again
    say("gupta", "Surf bada wala 2 peti")
    r = say("gupta", "Surf dusra wala")
    assert vocab.word("gupta", "surf bada")["state"] == "candidate", texts(r)
    assert current("gupta")["state"] in ("clarifying", "awaiting_confirm")
    assert "bolte ho" not in r[-1].text


def test_mat_bhulna_is_not_a_no():
    say("gupta", "Parle-G das wala ek peti")
    r = say("gupta", "Surf mat bhulna")
    assert "surf-1kg" in items_in(current("gupta")), texts(r)
    assert db.one("SELECT state FROM suggestion")["state"] == "added"


def test_enquiry_does_not_swallow_a_cancel():
    say("verma", "Parle-G bees wala ek peti")
    say("verma", "cancel karo, Surf hai kya")
    assert current("verma")["state"] == "cancelled"


def test_filler_words_are_not_pack_words():
    assert not vocab.learnable(vocab.key_of("maggi roz wala"), "maggi-70")
    assert not vocab.learnable(vocab.key_of("surf same"), "surf-1kg")


def test_owner_bhool_without_a_shop_is_not_a_word_command():
    assert vocab.owner_command("isko bhool jao") is None
