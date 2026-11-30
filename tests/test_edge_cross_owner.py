"""Cross-feature edge cases on the Owner line: udhaar, purchase orders,
dispatch, returns, held orders and the shop's words share one chat. A bare
"haan" answers only the last thing actually asked, a proactive notice that
arrives over another open question needs its own button, and a new request
("order bana do") is never a yes to something else."""
import pytest

from app import db
from app.ops import dispatch
from app.orders import state
from tests.edge_support import (MUNSHI, OWNER, boss, current, edge_world,  # noqa: F401
                                held_order, say, texts)


def bill_order(pid, text, pick="pehla"):
    say(pid, text)
    if current(pid)["state"] == "clarifying":
        say(pid, pick)
    say(pid, "haan")
    o = current(pid)
    assert o["state"] == "billed", o
    return o


def ret_state(rid=1):
    return db.one("SELECT state FROM return_req WHERE id = ?", rid)["state"]


def pay_state(pid=1):
    return db.one("SELECT state FROM payment WHERE id = ?", pid)["state"]


def po_states():
    return [r["state"] for r in db.q("SELECT state FROM po ORDER BY id")]


def file_return(pid="gupta"):
    o = bill_order(pid, "Surf 1kg 2 peti")
    say(pid, f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    rid = db.one("SELECT id FROM return_req ORDER BY id DESC LIMIT 1")["id"]
    assert ret_state(rid) == "requested"
    return rid


def out(pid):
    return db.one("SELECT outstanding FROM party WHERE id = ?", pid)["outstanding"]


# ---------- a new request is never a yes to the open question ----------

@pytest.mark.parametrize("text", ["order bana do", "PO bana do", "Nestle ka order bana do",
                                  "aaj kya pack karna hai", "Gupta ka maal nikal gaya",
                                  "ऑर्डर बना दो"])
def test_new_request_while_a_return_waits_leaves_the_return(text):
    rid = file_return()
    boss(text)
    assert ret_state(rid) == "requested"
    assert db.one("SELECT COUNT(*) n FROM stock_move WHERE kind = 'return'")["n"] == 0


def test_order_bana_do_after_a_return_notice_makes_the_po():
    file_return()
    r = boss("order bana do")
    assert "Bhej doon?" in texts(r) and po_states()[0] == "draft"


@pytest.mark.parametrize("text", ["order bana do", "bill bana do", "haan order bana do"])
def test_po_or_bill_request_never_confirms_a_payment_read_back(text):
    boss("Gupta ne 3000 cash diye")
    boss(text)
    assert pay_state() == "pending"
    assert out("gupta") == 12000


def test_po_edit_words_are_not_money():
    boss("order bana do")
    boss("Maggi single 5 peti kar do")
    assert not db.q("SELECT 1 FROM payment")
    r = boss("haan")
    assert po_states()[0] == "open", texts(r)


def test_payment_read_back_after_a_po_draft_takes_the_haan():
    boss("order bana do")
    boss("Gupta ne 3000 diye")
    boss("haan")
    assert pay_state() == "confirmed" and po_states()[0] == "draft"


# ---------- proactive notices never inherit a bare haan ----------

def test_payment_notice_after_a_return_notice_needs_buttons():
    rid = file_return()
    r = say("jaiambe", "700 UPI kar diya")
    assert "button" in [x for x in r if x.line == "owner"][0].text
    boss("haan")
    assert ret_state(rid) == "requested" and pay_state() == "pending"
    boss(button=f"rok:{rid}:stock")
    assert ret_state(rid) == "approved" and pay_state() == "pending"


def test_return_notice_over_the_owners_own_payment_read_back():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    boss("Verma ne 2000 cash diye")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss("haan")
    assert ret_state() == "requested" and pay_state() == "pending"
    boss(button="pay_ok:1:200000")
    assert pay_state() == "confirmed" and ret_state() == "requested"


def test_held_order_notice_over_a_purchase_review():
    boss("Maggi 12 wala 5 peti aaya")
    o = held_order("sharma")
    boss("haan")
    assert db.one("SELECT state FROM purchase")["state"] == "reviewing"
    assert current("sharma")["state"] == "needs_attention"
    boss(button=f"bill:{o['id']}")
    assert current("sharma")["state"] == "billed"


def test_return_notice_over_a_po_draft():
    boss("order bana do")
    file_return()
    boss("haan")
    assert ret_state() == "requested" and po_states()[0] == "draft"


def everything_waiting():
    rid = file_return("gupta")
    o = held_order("sharma")
    boss("order bana do")
    say("jaiambe", "700 UPI kar diya")
    return rid, o


def test_haan_with_claim_return_po_and_held_order_waiting_changes_nothing():
    rid, o = everything_waiting()
    snap = (out("gupta"), out("sharma"), out("jaiambe"))
    boss("haan")
    assert ret_state(rid) == "requested" and pay_state() == "pending"
    assert po_states()[0] == "draft" and current("sharma")["state"] == "needs_attention"
    assert (out("gupta"), out("sharma"), out("jaiambe")) == snap


@pytest.mark.parametrize("which", ["return", "payment", "po", "bill"])
def test_each_button_decides_only_its_own_thing(which):
    rid, o = everything_waiting()
    btn = {"return": f"rok:{rid}:stock", "payment": "pay_ok:1:70000",
           "po": "po_yes:1", "bill": f"bill:{o['id']}"}[which]
    boss(button=btn)
    assert (ret_state(rid) == "approved") == (which == "return")
    assert (pay_state() == "confirmed") == (which == "payment")
    assert (po_states()[0] == "open") == (which == "po")
    assert (current("sharma")["state"] == "billed") == (which == "bill")


# ---------- the plain cases still work by a bare haan ----------

def test_return_alone_is_approved_by_haan():
    rid = file_return()
    boss("haan")
    assert ret_state(rid) == "approved"


def test_return_alone_haan_kharab_mein_goes_to_damaged():
    rid = file_return()
    boss("haan kharab mein")
    r = db.one("SELECT * FROM return_req WHERE id = ?", rid)
    assert r["state"] == "approved" and r["bucket"] == "damaged"


def test_held_order_alone_is_billed_by_haan():
    held_order("sharma")
    boss("haan")
    assert current("sharma")["state"] == "billed"


def test_owner_payment_read_back_alone_is_confirmed_by_haan():
    boss("Gupta ne 3000 cash diye")
    boss("haan")
    assert pay_state() == "confirmed" and out("gupta") == 9000


def test_po_draft_alone_is_sent_by_haan():
    boss("order bana do")
    boss("haan")
    assert po_states()[0] == "open"


# ---------- "Gupta ka ..." phrases ----------

def test_gupta_ka_order_bana_do_never_bills_another_shop():
    held_order("sharma")
    state.ASKED.clear()
    r = boss("Gupta ka order bana do")
    assert current("sharma")["state"] == "needs_attention", texts(r)
    assert "Gupta" in texts(r)


def test_gupta_ka_order_bana_do_over_sharmas_bill_question():
    held_order("sharma")                         # the owner was asked about Sharma
    boss("Gupta ka order bana do")
    assert current("sharma")["state"] == "needs_attention"


def test_gupta_ka_order_bana_do_bills_guptas_held_order():
    held_order("sharma")
    db.run("UPDATE party SET credit_limit = 13000 WHERE id = 'gupta'")
    g = held_order("gupta")
    state.ASKED.clear()
    boss("Gupta ka order bana do")
    assert current("gupta")["state"] == "billed"
    assert current("sharma")["state"] == "needs_attention"
    assert g["id"] == current("gupta")["id"]


@pytest.mark.parametrize("text", ["Gupta ka kitna baaki", "Gupta ka hisaab",
                                  "गुप्ता का कितना बाकी"])
def test_gupta_balance_counts_payments_and_returns(text):
    rid = file_return()
    boss(button=f"rok:{rid}:stock")
    boss("Gupta ne 1000 cash diye")
    boss("haan")
    r = boss(text)
    assert "Rs 13,903" in texts(r), texts(r)          # 12000 + 5806 - 2903 - 1000


@pytest.mark.parametrize("text", ["Gupta ka maal nikal gaya", "गुप्ता का माल निकल गया"])
def test_gupta_dispatch_is_not_money(text):
    o = bill_order("gupta", "Surf 1kg 2 peti")
    r = boss(text)
    assert db.one("SELECT state FROM dispatch WHERE order_id = ?", o["id"])["state"] == \
        "dispatched", texts(r)
    assert not db.q("SELECT 1 FROM payment")


def test_gupta_ka_bada_wala_bhool_jao_forgets_only_the_word():
    db.run("INSERT INTO party_word(party_id, phrase, item_id, family, state, confirms, "
           "created_at, updated_at, trusted_at) VALUES('gupta', 'maggi bada', "
           "'maggi-12pk', 'maggi', 'trusted', 3, 'x', 'x', 'x')")
    o = bill_order("gupta", "Surf 1kg 2 peti")
    r = boss("Gupta ka bada wala bhool jao")
    assert "Bhool gaye" in texts(r)
    assert not db.q("SELECT 1 FROM payment") and not db.q("SELECT 1 FROM po")
    assert dispatch.state_of(o["id"])["state"] == "pending"


def test_gupta_ke_shabd_lists_words_not_balance():
    r = boss("Gupta ke shabd kya seekhe")
    assert "shabd" in texts(r) and "baaki" not in texts(r)


def test_gupta_ka_maal_pahunch_gaya_after_dispatch():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    boss("Gupta ka maal nikal gaya")
    boss("Gupta ka maal pahunch gaya")
    assert db.one("SELECT state FROM dispatch WHERE order_id = ?", o["id"])["state"] == "delivered"
    assert not db.q("SELECT 1 FROM payment")


# ---------- a shop's return said by the owner is not a stock-in ----------

@pytest.mark.parametrize("text", ["Verma se 1 peti Surf 1kg return aaya",
                                  "Verma ka 1 peti Surf wapas aaya"])
def test_owner_saying_a_shop_return_never_books_a_purchase(text):
    bill_order("verma", "Surf 1kg 1 peti")
    r = boss(text)
    assert not db.q("SELECT 1 FROM purchase"), texts(r)
    boss("haan")
    assert not db.q("SELECT 1 FROM purchase WHERE state = 'confirmed'")


def test_supplier_stock_in_still_works():
    boss("Surf 1kg 5 peti aaya")
    boss("haan")
    assert db.one("SELECT state FROM purchase")["state"] == "confirmed"


# ---------- money decisions are the owner's ----------

def test_munshi_cannot_approve_a_return_by_button():
    rid = file_return()
    boss(button=f"rok:{rid}:stock", phone=MUNSHI)
    boss(button=f"rno:{rid}", phone=MUNSHI)
    assert ret_state(rid) == "requested"


def test_munshi_haan_does_not_approve_a_return():
    rid = file_return()
    state.ask(MUNSHI, "return", return_id=rid, bucket="stock")
    boss("haan", phone=MUNSHI)
    assert ret_state(rid) == "requested"


def test_munshi_cannot_confirm_a_payment():
    say("gupta", "500 bhej diye")
    boss(button="pay_ok:1:50000", phone=MUNSHI)
    assert pay_state() == "pending"


# ---------- stale, malformed and foreign buttons ----------

@pytest.mark.parametrize("btn", ["pay_ok:abc", "pay_no:x", "pay_alt:", "rok:abc",
                                 "po_yes:x", "rno:", "disp:abc"])
def test_malformed_owner_buttons_are_refused(btn):
    r = boss(button=btn)
    assert r
    assert not db.q("SELECT 1 FROM payment WHERE state = 'confirmed'")


@pytest.mark.parametrize("btn", ["yes:17", "opt:17:0", "sugg:1", "ret:1:bill:17", "udup:1:new"])
def test_order_line_buttons_on_the_owner_line_do_nothing(btn):
    rid = file_return()
    boss(button=btn)
    assert ret_state(rid) == "requested"


# ---------- double taps: one change, one voucher ----------

def vouchers(kind):
    return db.q("SELECT * FROM tally_outbox WHERE kind = ?", kind)


def test_return_double_tap_and_reject_after():
    rid = file_return()
    for b in (f"rok:{rid}:stock", f"rok:{rid}:stock", f"rok:{rid}:damaged", f"rno:{rid}"):
        boss(button=b)
    assert ret_state(rid) == "approved" and len(vouchers("credit_note")) == 1
    assert out("gupta") == 12000 + 5806 - 2903


def test_payment_double_tap_and_no_after():
    say("gupta", "1000 bhej diye")
    for b in ("pay_ok:1:100000", "pay_ok:1:100000", "pay_no:1"):
        boss(button=b)
    assert pay_state() == "confirmed" and len(vouchers("receipt")) == 1
    assert out("gupta") == 11000


def test_po_double_tap_and_cancel_after():
    boss("order bana do")
    for b in ("po_yes:1", "po_yes:1", "po_cancel:1"):
        boss(button=b)
    assert po_states()[0] == "open" and len(vouchers("po")) == 1


def test_dispatch_double_tap_tells_the_shop_once():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    r1 = boss(button=f"disp:{o['id']}")
    r2 = boss(button=f"disp:{o['id']}")
    assert any(x.to == "gupta" for x in r1) and not any(x.to == "gupta" for x in r2)


@pytest.mark.parametrize("bad", ["bill:x", "pconfirm:x", "popt:x", "popt:1:x", "hold:"])
def test_malformed_owner_buttons_are_treated_as_old(bad):
    r = boss(button=bad)
    assert r and "purana" in r[0].text


def test_purchase_option_on_a_cancelled_purchase_does_nothing():
    r = boss("Maggi 12 wala 5 peti aayi, 1300 rupaye peti")
    pid = r[-1].purchase_id
    lid = db.one("SELECT id FROM purchase_line WHERE purchase_id = ?", pid)["id"]
    boss(button=f"pcancel:{pid}")
    r = boss(button=f"popt:{lid}:0")
    assert "purana" in r[0].text
    assert db.one("SELECT state FROM purchase WHERE id = ?", pid)["state"] == "cancelled"
