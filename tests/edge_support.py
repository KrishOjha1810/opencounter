"""Shared helpers for the adversarial edge-case tests (tests/test_edge_*.py).

Every edge test runs `check_invariants()` after it, through the autouse
fixture `edge_world`. The invariants are the owner's promise in code:
  - the stock book is the sum of its moves, never negative;
  - reserved stock belongs only to orders waiting for the owner, and never
    exceeds what is on hand;
  - a billed order has exactly its sale moves, one Tally voucher, a total
    equal to its lines plus GST, and was confirmed (by the shop's yes, or
    by the owner billing it himself);
  - an order that is not billed has no sale moves;
  - a confirmed purchase has exactly its purchase moves and one voucher;
    any other purchase has none;
  - every voucher in the outbox would pass Tally's checks (balanced to the
    paisa, known ledgers, items and units), and Tally never holds two
    vouchers for one REMOTEID;
  - party balances moved by exactly the billed totals, minus confirmed
    payments, minus approved return credits;
  - payments, returns (credit notes), free scheme lines and purchase
    orders: changed only after their own yes (by the owner or the desk for
    money), each with exactly one outbox row and one Tally voucher once
    delivered; a return never exceeds what that bill sold.
"""
import asyncio
import xml.etree.ElementTree as ET
from collections import defaultdict

import pytest

from app import catalog, db
from app.orders import owner, service, state
from app.seed import data
from app.stock import book
from app.tally import client, xml
from mocktally import server as mocktally

OWNER = "+910000000001"
MUNSHI = "+910000000002"
SEED_OUTSTANDING = {p[0]: p[6] for p in data.PARTIES}


def reset():
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    state.ASKED.clear()
    asyncio.run(client.reset())


@pytest.fixture(autouse=True)
def edge_world():
    reset()
    yield
    check_invariants()


def say(pid, text=None, button=None):
    return asyncio.run(service.on_message(pid, text or "", button))


def boss(text=None, button=None, image=None, phone=OWNER):
    return asyncio.run(owner.on_message(phone, text or "", button, image))


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


def orders_of(pid):
    return db.q("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                "'OC-SEED%' ORDER BY id", pid)


def live_lines(pid):
    o = current(pid)
    return [l for l in service.lines_of(o["id"]) if l["status"] != "removed"]


def texts(replies):
    return " | ".join(r.text for r in replies)


def yes_button(replies):
    for r in replies:
        for b in r.buttons:
            if b["id"].startswith("yes:"):
                return b["id"]
    raise AssertionError("no yes button in: " + texts(replies))


def sale_moves(order_id):
    return db.q("SELECT * FROM stock_move WHERE kind = 'sale' AND "
                "ref_type = 'order' AND ref_id = ?", order_id)


def billed_lines(order_id):
    return [l for l in service.lines_of(order_id) if l["item_id"] and
            l["status"] == "ok" and not l["options"] and (l["base_qty"] or 0) > 0]


def voucher_balance(xml_text: str) -> float:
    v = ET.fromstring(xml_text).find(".//VOUCHER")
    total = sum(float(le.findtext("AMOUNT")) for le in v.findall("LEDGERENTRIES.LIST"))
    total += sum(float(ie.findtext("AMOUNT")) for ie in v.findall("ALLINVENTORYENTRIES.LIST"))
    return round(total, 2)


def held_order(pid="sharma", text="Aashirvaad atta das kilo das katta"):
    """An order the shop confirmed that waits for the owner (credit limit)."""
    say(pid, text)
    if current(pid)["state"] == "clarifying":
        say(pid, "pehla")
    say(pid, "haan")
    o = current(pid)
    assert o["state"] == "needs_attention", o
    return o


def check_invariants():
    cat = catalog.by_id()
    # stock book
    for iid in cat:
        moves = db.one("SELECT COALESCE(SUM(qty_base), 0) AS n FROM stock_move "
                       "WHERE item_id = ?", iid)["n"]
        res = db.one("SELECT COALESCE(SUM(qty_base), 0) AS n FROM reservation "
                     "WHERE item_id = ? AND status = 'active'", iid)["n"]
        assert abs(book.on_hand(iid) - moves) < 1e-9, iid
        assert abs(book.reserved(iid) - res) < 1e-9, iid
        assert abs(book.available(iid) - (moves - res)) < 1e-9, iid
        assert moves >= -1e-9, f"negative stock for {iid}: {moves}"
        assert res <= moves + 1e-9, f"{iid}: reserved {res} > on hand {moves}"
    # reservations only for orders waiting for the owner
    for r in db.q("SELECT r.order_id, o.state FROM reservation r JOIN orders o "
                  "ON o.id = r.order_id WHERE r.status = 'active'"):
        assert r["state"] == "needs_attention", r
    # orders
    bill_nos = set()
    for o in db.q("SELECT * FROM orders WHERE ref NOT LIKE 'OC-SEED%'"):
        moves = sale_moves(o["id"])
        if o["state"] != "billed":
            assert not moves, f"order {o['id']} ({o['state']}) has sale moves"
            assert not db.q("SELECT 1 FROM tally_outbox WHERE kind = 'sale' AND "
                            "ref_id = ?", o["id"]), o
            continue
        assert o["bill_no"] and o["bill_no"] not in bill_nos, o
        bill_nos.add(o["bill_no"])
        want = defaultdict(float)
        for l in billed_lines(o["id"]):
            want[l["item_id"]] += l["base_qty"]
        got = defaultdict(float)
        for m in moves:
            got[m["item_id"]] -= m["qty_base"]
        assert dict(want) == dict(got), (o["id"], dict(want), dict(got))
        actors = {m["actor"] for m in moves}
        if "auto" in actors:
            assert o["confirmed_at"], f"order {o['id']} auto-billed without a yes"
        assert not db.q("SELECT 1 FROM reservation WHERE order_id = ? AND "
                        "status = 'active'", o["id"])
        t = xml.totals([{"amount": l["amount"], "gst_rate": l["gst_rate"]}
                        for l in billed_lines(o["id"])])
        assert abs(o["total"] - t["grand"]) < 0.005, (o["total"], t)
        ob = db.q("SELECT * FROM tally_outbox WHERE remote_id = ?",
                  f"OC-SALE-{o['ref']}")
        assert len(ob) == 1, o
    # purchases
    for p in db.q("SELECT * FROM purchase"):
        moves = db.q("SELECT * FROM stock_move WHERE kind = 'purchase' AND "
                     "ref_type = 'purchase' AND ref_id = ?", p["id"])
        if p["state"] != "confirmed":
            assert not moves, f"purchase {p['id']} ({p['state']}) moved stock"
            continue
        want = defaultdict(float)
        for l in owner.plines(p["id"]):
            if l["item_id"] and (l["base_qty"] or 0) > 0:
                want[l["item_id"]] += l["base_qty"]
        got = defaultdict(float)
        for m in moves:
            got[m["item_id"]] += m["qty_base"]
        assert dict(want) == dict(got), (p["id"], dict(want), dict(got))
        assert len(db.q("SELECT 1 FROM tally_outbox WHERE remote_id = ?",
                        f"OC-PUR-{p['ref']}")) == 1, p
    # vouchers: valid for Tally and balanced, one Tally voucher per REMOTEID
    for v in db.q("SELECT * FROM tally_outbox"):
        el = ET.fromstring(v["xml"]).find(".//VOUCHER")
        assert mocktally.check(el) == "", (v["remote_id"], mocktally.check(el))
        assert voucher_balance(v["xml"]) == 0, v["remote_id"]
    rids = [r["remote_id"] for r in mocktally.STATE["vouchers"]]
    assert len(rids) == len(set(rids)), rids
    check_money_and_ops()
    # balances: billed totals, minus confirmed payments, minus approved
    # return credits; nothing else ever moves a khata
    for pid, seed in SEED_OUTSTANDING.items():
        billed = db.one("SELECT COALESCE(SUM(total), 0) AS n FROM orders WHERE "
                        "party_id = ? AND state = 'billed' AND ref NOT LIKE "
                        "'OC-SEED%'", pid)["n"]
        paid = db.one("SELECT COALESCE(SUM(amount), 0) AS n FROM payment WHERE "
                      "party_id = ? AND state = 'confirmed'", pid)["n"]
        credit = db.one("SELECT COALESCE(SUM(credit_total), 0) AS n FROM return_req "
                        "WHERE party_id = ? AND state = 'approved'", pid)["n"]
        got = db.one("SELECT outstanding FROM party WHERE id = ?", pid)["outstanding"]
        assert abs(got - (seed + billed - paid - credit)) < 0.005, \
            (pid, got, seed, billed, paid, credit)


def deciders() -> set:
    """Who may say the yes that moves money: owner phones and the desk."""
    return {r["phone"] for r in db.q("SELECT phone FROM staff WHERE role = "
                                     "'owner'")} | {"desk"}


def outbox_rows(kind: str, ref_id: int) -> list:
    return db.q("SELECT * FROM tally_outbox WHERE kind = ? AND ref_id = ?", kind, ref_id)


def check_money_and_ops():
    """Payments, returns and credit notes, free scheme lines and POs: each
    changed only after its own yes, with exactly one outbox row and (once
    delivered) exactly one Tally voucher."""
    ok_by = deciders()
    # payments: only a confirmed one has a receipt; it was the owner's yes
    for pay in db.q("SELECT * FROM payment"):
        rows = outbox_rows("receipt", pay["id"])
        if pay["state"] != "confirmed":
            assert not rows and not pay["receipt_no"], pay
            continue
        assert pay["decided_by"] in ok_by and pay["decided_at"], pay
        assert (pay["amount"] or 0) > 0 and pay["receipt_no"], pay
        assert len(rows) == 1, (pay, rows)
        assert rows[0]["remote_id"].startswith("OC-RCPT-") and \
            rows[0]["remote_id"].endswith(f"-{pay['id']:04d}"), rows[0]
        assert abs(_party_amount(rows[0]["xml"]) - pay["amount"]) < 0.005, pay
    # returns: only an approved one moved stock (or the damaged bucket),
    # cut the khata and has a credit note; never more than was billed
    cat = catalog.by_id()
    back = defaultdict(float)
    for r in db.q("SELECT * FROM return_req"):
        moves = db.q("SELECT * FROM stock_move WHERE ref_type = 'return' AND "
                     "ref_id = ?", r["id"])
        dmg = db.q("SELECT * FROM damaged_move WHERE ref_type = 'return' AND "
                   "ref_id = ?", r["id"])
        rows = outbox_rows("credit_note", r["id"])
        if r["state"] != "approved":
            assert not moves and not dmg and not rows, r
            continue
        assert r["decided_by"] in ok_by and r["decided_at"], r
        if r["bucket"] == "stock":
            assert len(moves) == 1 and not dmg, (r, moves, dmg)
            assert moves[0]["kind"] == "return"
            assert abs(moves[0]["qty_base"] - r["base_qty"]) < 1e-9, r
        else:
            assert r["bucket"] == "damaged" and len(dmg) == 1 and not moves, r
            assert abs(dmg[0]["qty_base"] - r["base_qty"]) < 1e-9, r
        assert len(rows) == 1 and rows[0]["remote_id"] == f"OC-CN-{r['ref']}", (r, rows)
        assert abs(r["amount"] - round(r["base_qty"] * r["rate"], 2)) < 0.005, r
        t = xml.totals([{"amount": r["amount"], "gst_rate": r["gst_rate"] or 0}])
        assert abs(r["credit_total"] - t["grand"]) < 0.005, r
        assert abs(_party_amount(rows[0]["xml"]) - r["credit_total"]) < 0.005, r
        o = db.one("SELECT party_id, bill_no, state FROM orders WHERE id = ?", r["order_id"])
        assert o and o["party_id"] == r["party_id"] and o["state"] == "billed", (r, o)
        assert o["bill_no"] == r["bill_no"], (r, o)
        assert r["item_id"] in cat
        back[(r["order_id"], r["item_id"])] += r["base_qty"]
    for (oid, iid), q in back.items():
        sold = db.one("SELECT COALESCE(SUM(base_qty), 0) AS n FROM order_line WHERE "
                      "order_id = ? AND item_id = ? AND status = 'ok'", oid, iid)["n"]
        assert q <= sold + 1e-9, (oid, iid, q, sold)
    n_ret = db.one("SELECT COUNT(*) AS n FROM stock_move WHERE kind = 'return'")["n"]
    n_ok = db.one("SELECT COUNT(*) AS n FROM return_req WHERE state = 'approved' "
                  "AND bucket = 'stock'")["n"]
    assert n_ret == n_ok, (n_ret, n_ok)
    # free scheme goods: rate 0, amount 0, and billed like any line
    for sl in db.q("SELECT * FROM scheme_line WHERE line_id IS NOT NULL"):
        l = db.one("SELECT * FROM order_line WHERE id = ?", sl["line_id"])
        assert l and (l["rate"] or 0) == 0 and (l["amount"] or 0) == 0, (sl, l)
    # purchase orders: sent only after a yes, then exactly one voucher
    for po in db.q("SELECT * FROM po"):
        rows = outbox_rows("po", po["id"])
        if po["state"] in ("draft", "cancelled"):
            assert not rows and not po["sent_at"], po
            continue
        assert po["state"] in ("open", "partial", "closed") and po["sent_at"], po
        assert len(rows) == 1 and rows[0]["remote_id"] == f"OC-PO-{po['ref']}", (po, rows)
    # the outbox: one row per REMOTEID; each delivered row is in Tally once,
    # and Tally holds nothing the outbox does not
    rids = [r["remote_id"] for r in db.q("SELECT remote_id FROM tally_outbox")]
    assert len(rids) == len(set(rids)), rids
    in_tally = [v["remote_id"] for v in mocktally.STATE["vouchers"]]
    for r in db.q("SELECT * FROM tally_outbox WHERE status = 'posted'"):
        assert in_tally.count(r["remote_id"]) == 1, r["remote_id"]
    assert set(in_tally) <= set(rids), set(in_tally) - set(rids)


def _party_amount(xml_text: str) -> float:
    """What a voucher puts on the party's ledger (receipt or credit note)."""
    v = ET.fromstring(xml_text).find(".//VOUCHER")
    party = v.findtext("PARTYLEDGERNAME")
    for le in v.findall("LEDGERENTRIES.LIST"):
        if le.findtext("ISPARTYLEDGER") == "Yes" or (
                party and le.findtext("LEDGERNAME") == party):
            return abs(float(le.findtext("AMOUNT")))
    for le in v.findall("LEDGERENTRIES.LIST"):
        if le.findtext("LEDGERNAME") not in ("Cash", "Bank Account"):
            return abs(float(le.findtext("AMOUNT")))
    raise AssertionError("no party ledger")
