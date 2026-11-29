"""Cross-feature edge cases on the Order line: enquiry, habit reminder, the
shop's own words, schemes, payments, returns and dispatch all read the same
message. One feature must never steal or misread another's message.

Every test ends with check_invariants() (tests/edge_support.py), which now
also covers payments, returns, credit notes, free scheme lines and POs."""
import pytest

from app import db
from app.orders import service
from tests.edge_support import (OWNER, boss, current, edge_world, live_lines,  # noqa: F401
                                orders_of, say, texts, yes_button)


# ---------- helpers ----------

def bill_order(pid, text, pick="pehla"):
    say(pid, text)
    if current(pid)["state"] == "clarifying":
        say(pid, pick)
    r = say(pid, "haan")
    o = current(pid)
    assert o["state"] == "billed", (o["state"], texts(r))
    return o


def payments(pid=None):
    if pid:
        return db.q("SELECT * FROM payment WHERE party_id = ? ORDER BY id", pid)
    return db.q("SELECT * FROM payment ORDER BY id")


def returns_of(pid):
    return db.q("SELECT * FROM return_req WHERE party_id = ? ORDER BY id", pid)


def to_owner(replies):
    return [r for r in replies if r.line == "owner"]


def nothing_new(pid):
    assert not orders_of(pid), orders_of(pid)
    assert not payments(pid)
    assert not returns_of(pid)


# ---------- enquiry vs dispatch vs order ----------

@pytest.mark.parametrize("text", ["Maggi kab aayega", "maggi kab ayega",
                                  "मैगी कब आएगा", "Maggi kab tak aayega"])
def test_item_arrival_is_an_enquiry_not_an_order(text):
    r = say("gupta", text)
    assert "Maggi" in texts(r) and "stock" in texts(r)
    nothing_new("gupta")


@pytest.mark.parametrize("text", ["maal kab aayega", "mal kab ayega", "माल कब आएगा",
                                  "order kahan hai", "maal abhi tak nahi aaya"])
def test_goods_arrival_without_an_item_is_the_dispatch_answer(text):
    r = say("verma", text)
    assert "koi order nahi" in texts(r).lower()
    assert "hamare paas nahi milta" not in texts(r)
    nothing_new("verma")


@pytest.mark.parametrize("text", ["maal kab aayega", "mal kab ayega", "माल कब आएगा"])
def test_goods_arrival_after_a_bill_names_that_bill(text):
    o = bill_order("gupta", "Surf 1kg 2 peti")
    r = say("gupta", text)
    assert str(o["bill_no"]) in texts(r)
    assert len(orders_of("gupta")) == 1 and not payments("gupta")


@pytest.mark.parametrize("text", ["Maggi 2 peti bhejo", "मैगी दो पेटी भेजो"])
def test_item_with_quantity_is_an_order(text):
    say("gupta", text)
    o = current("gupta")
    assert o["state"] in ("clarifying", "awaiting_confirm")
    assert not payments("gupta") and not returns_of("gupta")


def test_goods_arrival_with_an_order_open_tells_it_is_not_confirmed():
    say("gupta", "Maggi 12 wala 2 peti")
    r = say("gupta", "maal kab aayega")
    assert "pakka nahi" in texts(r)
    assert current("gupta")["state"] == "awaiting_confirm"


# ---------- a return is never a payment ----------

@pytest.mark.parametrize("text", ["500 ka maal wapas lena hai", "2 peti wapas karni hai",
                                  "Surf ki ek peti wapas leni hai", "500 ka maal kharab nikla",
                                  "माल वापस लेना है", "do packet phate nikle"])
def test_return_words_never_make_a_payment(text):
    bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", text)
    assert not payments("gupta")
    assert returns_of("gupta"), text


def test_return_and_payment_in_one_message_makes_both():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    r = say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}, aur 500 bhej diye")
    rt = returns_of("gupta")
    assert len(rt) == 1 and rt[0]["state"] == "requested" and rt[0]["base_qty"] == 20
    pay = payments("gupta")
    assert len(pay) == 1 and pay[0]["amount"] == 500 and pay[0]["state"] == "pending"
    assert any("Rs 500" in x.text for x in to_owner(r))


def test_payment_first_then_return_in_one_message():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"500 bhej diye, aur Surf 1kg 1 peti wapas bill {o['bill_no']}")
    assert [p["amount"] for p in payments("gupta")] == [500]
    assert returns_of("gupta")[0]["state"] == "requested"


def test_return_and_spoken_amount_claim():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas bill {o['bill_no']} aur paanch sau UPI kar diya")
    pay = payments("gupta")
    assert len(pay) == 1 and pay[0]["amount"] == 500 and pay[0]["mode"] == "upi"
    assert returns_of("gupta")[0]["base_qty"] == 20      # the 500 is not a quantity


# ---------- an order and a payment in one message ----------

def test_order_and_payment_in_one_message():
    r = say("gupta", "Maggi 12 wala 2 peti bhejo aur 500 bhej diye")
    ls = live_lines("gupta")
    assert [(l["item_id"], l["qty"]) for l in ls] == [("maggi-12pk", 2)]
    assert "hamare paas nahi" not in texts(r)
    assert [p["amount"] for p in payments("gupta")] == [500]


def test_order_quantity_is_not_the_payment_amount():
    say("gupta", "Maggi 12 wala 2 peti, 1500 UPI kar diya")
    assert [p["amount"] for p in payments("gupta")] == [1500]
    assert [l["qty"] for l in live_lines("gupta")] == [2]


def test_yes_and_payment_together_bill_and_claim():
    say("gupta", "Maggi 12 wala 1 peti")
    say("gupta", "haan, aur 500 bhej diye")
    assert current("gupta")["state"] == "billed"
    pay = payments("gupta")
    assert len(pay) == 1 and pay[0]["state"] == "pending"   # still only a claim


def test_enquiry_and_payment_together():
    r = say("gupta", "Maggi ka rate kya hai, aur 500 UPI kar diya")
    assert "MRP" in texts(r)
    assert [p["amount"] for p in payments("gupta")] == [500]
    assert not orders_of("gupta")


def test_single_claim_with_filler_is_one_claim():
    say("gupta", "500 bhej diye, bhaiya")
    assert [p["amount"] for p in payments("gupta")] == [500]


def test_order_with_amountless_past_payment_stays_only_an_order():
    say("gupta", "Parle-G bees wala ek peti, paise kal de diye the")
    assert service.open_order("gupta") and not payments("gupta")


def test_order_with_future_payment_is_no_claim():
    say("gupta", "Maggi 12 wala 2 peti bhejo, paise kal dunga")
    assert not payments("gupta") and current("gupta")


# ---------- enquiry and schemes ----------

def test_rate_question_with_bare_quantity_never_orders():
    r = say("gupta", "Parle-G das wala ka rate kya hai, 10 peti bhejo")
    assert "MRP 10" in texts(r) and "poora boliye" in texts(r)
    assert not orders_of("gupta")


def test_scheme_order_bills_free_line_at_zero_and_takes_its_stock():
    boss("Parle-G 10 wala 20 peti aayi, 380 rupaye peti")
    boss("haan")
    r = say("gupta", "Parle-G das wala 10 peti")
    assert "free" in texts(r)
    say("gupta", "haan")
    o = current("gupta")
    if o["state"] == "needs_attention":               # big quantity: owner bills
        boss(button=f"bill:{o['id']}")
    o = current("gupta")
    assert o["state"] == "billed"
    free = [l for l in service.lines_of(o["id"]) if l["rate"] == 0]
    assert len(free) == 1 and free[0]["base_qty"] == 72


# ---------- habit reminder against payments and returns ----------

def test_payment_claim_while_habit_suggestion_is_open():
    r = say("gupta", "Maggi 12 wala 1 peti")
    assert any(b["id"].startswith("sugg:") for x in r for b in x.buttons)
    say("gupta", "500 bhej diye")
    assert current("gupta")["state"] == "awaiting_confirm"
    say("gupta", "haan")
    o = current("gupta")
    assert o["state"] == "billed"
    assert [l["item_id"] for l in service.lines_of(o["id"])] == ["maggi-12pk"]
    assert payments("gupta")[0]["state"] == "pending"


def test_return_of_the_suggested_item_is_not_an_add():
    o1 = bill_order("gupta", "Surf 1kg 1 peti")
    db.run("UPDATE orders SET billed_at = '2026-01-01T10:00:00' WHERE id = ?", o1["id"])
    r = say("gupta", "Maggi 12 wala 1 peti")
    if not any(b["id"].startswith("sugg:") for x in r for b in x.buttons):
        pytest.skip("no habit suggestion today")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o1['bill_no']}")
    assert [l["item_id"] for l in live_lines("gupta")] == ["maggi-12pk"]
    assert returns_of("gupta")[0]["state"] == "requested"


def test_habit_suggestion_declined_by_words():
    r = say("gupta", "Maggi 12 wala 1 peti")
    assert any(b["id"].startswith("suggno:") for x in r for b in x.buttons)
    say("gupta", "Surf nahi")
    assert [l["item_id"] for l in live_lines("gupta")] == ["maggi-12pk"]


def test_surf_nahi_when_nothing_is_offered_never_adds_surf():
    bill_order("gupta", "Surf 1kg 2 peti")             # bought today: no reminder
    say("gupta", "Maggi 12 wala 1 peti")
    say("gupta", "Surf nahi, 500 bhej diye")
    assert [l["item_id"] for l in live_lines("gupta")] == ["maggi-12pk"]
    assert [p["amount"] for p in payments("gupta")] == [500]


@pytest.mark.parametrize("text", ["Surf nahi", "Surf Excel nahi", "Colgate nahi"])
def test_item_nahi_alone_is_not_an_order(text):
    say("verma", text)
    assert not service.open_order("verma")


# ---------- the shop's own words ----------

def trust(pid="gupta", phrase="maggi bada", item="maggi-12pk"):
    db.run("INSERT INTO party_word(party_id, phrase, item_id, family, state, confirms, "
           "created_at, updated_at, trusted_at) VALUES(?,?,?,?, 'trusted', 3, 'x', 'x', 'x')",
           pid, phrase, item, item.split("-")[0])


def test_learned_word_in_an_enquiry_answers_that_item_only():
    trust()
    r = say("gupta", "maggi bada ka rate kya hai")
    assert "Maggi 12 wala" in texts(r)
    assert not orders_of("gupta")


def test_learned_word_in_a_return_resolves_the_item():
    trust()
    o = bill_order("gupta", "Maggi 12 wala 1 peti")
    say("gupta", f"maggi bada 2 packet phate nikle, bill {o['bill_no']}")
    rt = returns_of("gupta")[0]
    assert rt["item_id"] == "maggi-12pk" and rt["state"] == "requested"


def test_return_while_a_learned_word_line_waits_is_not_a_correction():
    trust()
    o = bill_order("gupta", "Maggi 12 wala 1 peti")
    say("gupta", "maggi bada 2 peti")
    before = [(l["item_id"], l["qty"]) for l in live_lines("gupta")]
    say("gupta", f"maggi bada 2 packet phate nikle, bill {o['bill_no']}")
    assert [(l["item_id"], l["qty"]) for l in live_lines("gupta")] == before
    w = db.one("SELECT state FROM party_word WHERE party_id = 'gupta' AND phrase = 'maggi bada'")
    assert w["state"] == "trusted"


# ---------- "order bana do" said by a retailer ----------

def test_retailer_order_bana_do_never_makes_a_po():
    say("gupta", "order bana do")
    assert not db.q("SELECT 1 FROM po") and not orders_of("gupta")


def test_retailer_order_bana_do_confirms_his_read_back():
    say("gupta", "Maggi 12 wala 1 peti")
    say("gupta", "order bana do")
    assert current("gupta")["state"] == "billed"
    assert not db.q("SELECT 1 FROM po")


def test_retailer_item_order_bana_do_is_an_order():
    say("gupta", "Maggi ka order bana do")
    assert current("gupta")["state"] == "clarifying" and not db.q("SELECT 1 FROM po")


# ---------- owner buttons on the Order line ----------

@pytest.mark.parametrize("btn", ["pay_ok:1:50000", "pay_no:1", "rok:1:stock", "rno:1",
                                 "po_yes:1", "disp:17", "bill:17", "remind_ok:abc"])
def test_retailer_tapping_owner_buttons_changes_nothing(btn):
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    say("gupta", "500 bhej diye")
    out = db.one("SELECT outstanding FROM party WHERE id = 'gupta'")["outstanding"]
    say("gupta", button=btn)
    assert returns_of("gupta")[0]["state"] == "requested"
    assert payments("gupta")[0]["state"] == "pending"
    assert db.one("SELECT outstanding FROM party WHERE id = 'gupta'")["outstanding"] == out
    assert not db.q("SELECT 1 FROM dispatch WHERE state != 'pending'")


@pytest.mark.parametrize("btn", ["udup:abc:new", "udup::same", "ret:abc:bill:1", "ret:1"])
def test_malformed_retailer_buttons_are_refused(btn):
    r = say("gupta", button=btn)
    assert r and "purana" in texts(r).lower()


# ---------- Devanagari and speech-mangled ----------

def test_devanagari_payment_claim_amount():
    say("gupta", "पाँच सौ भेज दिए")
    assert [p["amount"] for p in payments("gupta")] == [500]


def test_sau_heard_as_so_is_still_hundreds():
    say("gupta", "panch so bhej diye upi se")
    assert [p["amount"] for p in payments("gupta")] == [500]


def test_devanagari_balance_question_mid_order():
    say("gupta", "Maggi kab aayega")             # nothing opened
    say("gupta", "Maggi 2 peti")                  # pack question open
    r = say("gupta", "मेरा कितना बाकी है")
    assert "baaki" in texts(r) and "Samajh nahi" not in texts(r)
    assert current("gupta")["state"] == "clarifying"


def test_devanagari_return_mid_order():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", "Maggi 2 peti")
    say("gupta", f"सर्फ एक किलो एक पेटी वापस, बिल {o['bill_no']}")
    assert returns_of("gupta")[0]["state"] == "requested"
    assert not any(l["family"] == "surf" for l in live_lines("gupta"))


def test_devanagari_return_words_alone():
    bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", "दो पैकेट फटे निकले")
    assert returns_of("gupta") and returns_of("gupta")[0]["kind"] == "damaged"


# ---------- two open questions on the Order line ----------

def test_return_filed_while_an_order_question_is_open():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", "Maggi 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    assert current("gupta")["state"] == "clarifying"
    assert returns_of("gupta")[0]["state"] == "requested"


def test_payment_claim_while_return_asks_for_quantity():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg wapas karna hai, bill {o['bill_no']}")
    assert returns_of("gupta")[0]["need"] == "qty"
    say("gupta", "500 bhej diye")
    assert [p["amount"] for p in payments("gupta")] == [500]
    assert returns_of("gupta")[0]["qty"] in (None, 1)   # the 500 is not a quantity
    assert returns_of("gupta")[0]["state"] == "asking"


def test_enquiry_while_return_asks_keeps_the_return():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg wapas karna hai, bill {o['bill_no']}")
    say("gupta", "Maggi ka rate kya hai")
    assert returns_of("gupta")[0]["state"] == "asking"
    say("gupta", "1 peti")
    assert returns_of("gupta")[0]["state"] == "requested"
