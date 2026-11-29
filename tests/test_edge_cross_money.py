"""Cross-feature edge cases where two features change the same numbers: a
bill, a payment, a return credit and free scheme goods all move one khata
and one stock book; every one goes to Tally exactly once, also when Tally
is down; a demo reset clears every table the features added."""
import asyncio

import pytest

from app import db
from app.ops import tallyops
from app.orders import owner, service, state
from app.stock import book
from app.tally import client
from mocktally import server as mocktally
from tests.edge_support import (OWNER, boss, check_invariants, current, edge_world,  # noqa: F401
                                held_order, say, texts)


def bill_order(pid, text, pick="pehla"):
    say(pid, text)
    if current(pid)["state"] == "clarifying":
        say(pid, pick)
    say(pid, "haan")
    o = current(pid)
    if o["state"] == "needs_attention":
        boss(button=f"bill:{o['id']}")
        o = current(pid)
    assert o["state"] == "billed", o
    return o


def out(pid):
    return db.one("SELECT outstanding FROM party WHERE id = ?", pid)["outstanding"]


def ret(rid=1):
    return db.one("SELECT * FROM return_req WHERE id = ?", rid)


def stock_parle():
    boss("Parle-G 10 wala 20 peti aayi, 380 rupaye peti")
    boss("haan")


# ---------- payments, returns and bills on one khata ----------

def test_return_after_full_payment_leaves_an_advance():
    o = bill_order("verma", "Surf 1kg 1 peti")
    boss(f"Verma ne {int(o['total'])} cash diye")
    boss("haan")
    assert out("verma") == 0
    say("verma", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rok:1:stock")
    assert out("verma") == -o["total"]
    r = say("verma", "mera kitna baaki hai")
    assert "jama" in texts(r)


def test_payment_confirmed_mid_order_lets_the_order_auto_bill():
    say("sharma", "Aashirvaad atta das kilo das katta")
    say("sharma", "5000 bhej diye")
    boss(button="pay_ok:1:500000")
    say("sharma", "haan")
    o = current("sharma")
    assert o["state"] == "billed" and o["confirmed_at"]
    assert out("sharma") == 27500 - 5000 + o["total"]


def test_pending_claim_does_not_open_credit_room():
    say("sharma", "Aashirvaad atta das kilo das katta")
    say("sharma", "5000 bhej diye")                 # only a claim
    say("sharma", "haan")
    assert current("sharma")["state"] == "needs_attention"


def test_approved_return_opens_credit_room_for_the_next_order():
    db.run("UPDATE party SET credit_limit = 16000 WHERE id = 'gupta'")
    o = bill_order("gupta", "Surf 1kg 1 peti")          # 12000 + 2903
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rok:1:stock")
    say("gupta", "Maggi 12 wala 2 peti")               # 2335 fits only after the credit
    say("gupta", "haan")
    assert current("gupta")["state"] == "billed"


def test_rejected_return_changes_nothing():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    on_hand = book.on_hand("surf-1kg")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rno:1")
    assert ret()["state"] == "rejected" and book.on_hand("surf-1kg") == on_hand
    assert out("gupta") == 12000 + o["total"]


def test_damaged_return_credits_but_never_restocks():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    on_hand = book.on_hand("surf-1kg")
    say("gupta", f"Surf 1kg ke 2 packet phate nikle, bill {o['bill_no']}")
    boss(button="rok:1:damaged")
    assert book.on_hand("surf-1kg") == on_hand
    assert out("gupta") == 12000 + o["total"] - ret()["credit_total"]


def test_two_returns_never_exceed_the_bill():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rok:1:stock")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rok:2:stock")
    r = say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    assert "pehle hi wapas" in texts(r) or "zyada" in texts(r)
    assert db.one("SELECT COUNT(*) n FROM return_req WHERE state = 'approved'")["n"] == 2


def test_return_and_payment_claim_then_both_decided():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}, aur 1000 bhej diye")
    boss(button="rok:1:stock")
    boss(button="pay_ok:1:100000")
    assert out("gupta") == 12000 + o["total"] - ret()["credit_total"] - 1000


# ---------- free scheme goods ----------

def test_paid_return_from_a_scheme_bill_is_credited_at_the_paid_rate():
    stock_parle()
    o = bill_order("gupta", "Parle-G das wala 10 peti")
    say("gupta", f"Parle-G das wala 1 peti wapas, bill {o['bill_no']}")
    r = ret()
    assert r["state"] == "requested" and r["rate"] > 0 and r["credit_total"] == 627


def test_return_more_than_paid_goods_is_refused():
    stock_parle()
    o = bill_order("gupta", "Parle-G das wala 10 peti")
    r = say("gupta", f"Parle-G das wala 11 peti wapas, bill {o['bill_no']}")
    assert "zyada" in texts(r) and ret()["state"] == "asking"


def test_free_goods_come_back_at_zero_credit():
    o = bill_order("gupta", "Coke 250 ml 2 peti")
    assert any(l["item_id"] == "thumsup-250" and l["rate"] == 0
               for l in service.lines_of(o["id"]))
    before = out("gupta")
    say("gupta", f"Thums Up 2 botal phate nikle, bill {o['bill_no']}")
    assert ret()["credit_total"] == 0
    boss("haan")
    assert ret()["state"] == "approved" and out("gupta") == before
    assert any(v["remote_id"] == "OC-CN-RT-0001" for v in mocktally.STATE["vouchers"])


def test_free_goods_return_capped_at_what_came_free():
    o = bill_order("gupta", "Coke 250 ml 2 peti")
    r = say("gupta", f"Thums Up 5 botal wapas, bill {o['bill_no']}")
    assert "zyada" in texts(r) and ret()["state"] == "asking"


def test_scheme_free_line_stock_comes_off_at_billing():
    stock_parle()
    on_hand = book.on_hand("parleg-10")
    bill_order("gupta", "Parle-G das wala 10 peti")
    assert book.on_hand("parleg-10") == on_hand - 11 * 72


# ---------- Tally down during each kind of voucher ----------

def make_sale():
    bill_order("gupta", "Surf 1kg 2 peti")


def make_receipt():
    boss("Gupta ne 1000 cash diye")
    boss("haan")


def make_credit_note():
    asyncio.run(client.set_mode("ok"))
    o = bill_order("gupta", "Surf 1kg 2 peti")
    asyncio.run(client.set_mode("off"))
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rok:1:stock")
    boss(button="rok:1:stock")                       # a second tap while down


def make_po():
    boss("order bana do")
    boss(button="po_yes:1")
    boss(button="po_yes:1")


KINDS = {"sale": make_sale, "receipt": make_receipt, "credit_note": make_credit_note,
         "po": make_po}


@pytest.mark.parametrize("kind", list(KINDS))
def test_tally_down_queues_once_and_posts_once(kind):
    asyncio.run(client.set_mode("off"))
    KINDS[kind]()
    rows = db.q("SELECT * FROM tally_outbox WHERE kind = ?", kind)
    assert len(rows) == 1 and rows[0]["status"] == "queued"
    check_invariants()
    asyncio.run(client.set_mode("ok"))
    for _ in range(2):                                # the retry loop, twice
        for row in db.q("SELECT id FROM tally_outbox WHERE status = 'queued'"):
            asyncio.run(client.deliver(row["id"]))
    asyncio.run(tallyops.retry_queued())
    rid = rows[0]["remote_id"]
    assert [v["remote_id"] for v in mocktally.STATE["vouchers"]].count(rid) == 1
    assert db.one("SELECT status FROM tally_outbox WHERE remote_id = ?", rid)["status"] == "posted"


def test_tally_down_payment_still_moves_the_khata_once():
    asyncio.run(client.set_mode("off"))
    make_receipt()
    boss(button="pay_ok:1:100000")
    assert out("gupta") == 11000


# ---------- demo reset clears every table the features added ----------

def busy_world():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    boss(button="rok:1:stock")
    say("jaiambe", "700 UPI kar diya")
    boss("order bana do")
    boss(button="po_yes:1")
    boss("Gupta ka maal nikal gaya")
    say("gupta", "Maggi 12 wala 1 peti")             # a habit suggestion
    from app.channels import whatsapp
    whatsapp.first_time("wamid.TEST1")
    whatsapp._touch_contact("+919999999999", "Test")
    db.run("INSERT OR REPLACE INTO wa_unknown(phone, name, first_at, last_at, count, "
           "last_type) VALUES('+918888888888', 'x', 'x', 'x', 1, 'text')")
    db.run("INSERT INTO party_word(party_id, phrase, item_id, family, state) VALUES("
           "'gupta', 'maggi bada', 'maggi-12pk', 'maggi', 'trusted')")


TABLES = ["payment", "return_req", "damaged_move", "po", "po_line", "dispatch",
          "suggestion", "party_word", "wa_seen", "wa_contact", "wa_unknown"]


def demo_reset():
    from app import main
    asyncio.run(main.demo_reset())


@pytest.mark.parametrize("table", TABLES)
def test_demo_reset_clears(table):
    busy_world()
    demo_reset()
    try:
        n = db.one(f"SELECT COUNT(*) n FROM {table}")["n"]
    except Exception:                                 # dropped, made again on use
        n = 0
    assert n == 0, table


def test_demo_reset_forgets_open_owner_questions():
    boss("Gupta ne 3000 cash diye")                   # read-back for payment 1
    assert state.last(OWNER).get("kind") == "pay"
    demo_reset()
    say("gupta", "500 bhej diye")                     # a new payment 1
    boss("haan")
    assert db.one("SELECT state FROM payment WHERE id = 1")["state"] == "pending"
    assert out("gupta") == 12000


def test_demo_reset_forgets_a_return_question():
    o = bill_order("gupta", "Surf 1kg 2 peti")
    say("gupta", f"Surf 1kg 1 peti wapas, bill {o['bill_no']}")
    demo_reset()
    o = bill_order("verma", "Surf 1kg 1 peti")
    db.run("INSERT INTO return_req(ref, party_id, kind, state, order_id, bill_no, item_id, "
           "qty, unit, base_qty, rate, gst_rate, amount, credit_total, created_at) VALUES("
           "'RT-0001', 'verma', 'return', 'requested', ?, ?, 'surf-1kg', 1, 'peti', 20, "
           "123, 18, 2460, 2903, 'x')", o["id"], o["bill_no"])
    boss("haan")                                      # the old question is gone
    assert ret()["state"] == "requested"
    assert not owner.PENDING
