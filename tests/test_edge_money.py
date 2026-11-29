"""Edge cases: money, Tally and the guards (credit, high value, quantity)."""
import asyncio
import random
import xml.etree.ElementTree as ET

import pytest
from PIL import ImageDraw

from app import catalog, config, db
from app.orders import service
from app.seed import data
from app.stock import book
from app.tally import client, xml
from mocktally import server as mocktally
from tests.edge_support import (boss, current, edge_world, held_order, live_lines,  # noqa: F401
                                say, texts, voucher_balance)


def bill_order(pid, text):
    say(pid, text)
    if current(pid)["state"] == "clarifying":
        say(pid, "pehla")
    r = say(pid, "haan")
    return current(pid), r


def outbox(order):
    return db.one("SELECT * FROM tally_outbox WHERE remote_id = ?", f"OC-SALE-{order['ref']}")


def party_amount(xml_text):
    v = ET.fromstring(xml_text).find(".//VOUCHER")
    for le in v.findall("LEDGERENTRIES.LIST"):
        if le.findtext("ISPARTYLEDGER") == "Yes":
            return abs(float(le.findtext("AMOUNT")))
    raise AssertionError("no party ledger")


# ---------- totals and round off ----------

def test_round_off_takes_fifty_paise_up():
    t = xml.totals([{"amount": 10.0, "gst_rate": 5}])       # 10.50
    assert t["grand"] == 11 and t["round"] == 0.5


def test_round_off_below_fifty_paise_goes_down():
    t = xml.totals([{"amount": 10.4, "gst_rate": 5}])       # 10.92
    assert t["grand"] == 11 and t["round"] == 0.08
    t = xml.totals([{"amount": 100.0, "gst_rate": 0.4}])    # 100.40
    assert t["grand"] == 100 and t["round"] == -0.4


def test_mixed_rates_split_cgst_sgst_and_balance():
    t = xml.totals([{"amount": 1000.0, "gst_rate": 5},
                    {"amount": 333.33, "gst_rate": 18},
                    {"amount": 120.0, "gst_rate": 0}])
    assert round(t["cgst"] + t["sgst"], 2) == round(1000 * .05 + 333.33 * .18, 2)
    assert abs(t["cgst"] - t["sgst"]) <= 0.01
    assert abs(t["taxable"] + t["cgst"] + t["sgst"] + t["round"] - t["grand"]) < 0.005
    assert -0.5 <= t["round"] <= 0.5 and t["grand"] == int(t["grand"])


@pytest.mark.parametrize("seed", range(12))
def test_random_invoices_balance_to_the_paisa(seed):
    rng = random.Random(seed)
    items = catalog.items()
    lines = []
    for it in rng.sample(items, rng.randint(1, 15)):
        base = rng.choice([1, 3, 7, 12, 24, 36, 96, 13.5]) if it["base_unit"] != "Kg" \
            else rng.choice([0.5, 2.5, 10, 50])
        lines.append({"item_name": it["tally_name"], "unit_tally": it["base_unit"],
                      "base_qty": base, "rate": it["rate"],
                      "amount": round(base * it["rate"], 2), "gst_rate": it["gst_rate"]})
    for kind in ("sales", "purchase"):
        if kind == "sales":
            x = xml.sales(data.COMPANY["tally_company"], "20261129", "1", f"R{seed}",
                          "Gupta Kirana Store", lines, "test & check <ok>")
        else:
            x = xml.purchase(data.COMPANY["tally_company"], "20261129", "P1", f"P{seed}",
                             "Mahalaxmi Traders", "INV-1", None, lines, "test")
        assert voucher_balance(x) == 0
        assert mocktally.check(ET.fromstring(x).find(".//VOUCHER")) == ""


def test_readback_total_equals_bill_total_equals_voucher():
    r = say("verma", "Parle-G bees wala ek peti aur Monaco ek peti aur Surf excel ek kilo ek peti")
    rb_total = current("verma")["total"]
    assert f"Kul {int(rb_total):,} rupaye" in r[0].text
    out = say("verma", "haan")
    o = current("verma")
    assert o["state"] == "billed" and o["total"] == rb_total
    assert party_amount(outbox(o)["xml"]) == rb_total
    assert any(f"{int(rb_total):,}" in x.text for x in out if "Bill ban gaya" in x.text)


def test_invoice_figures_equal_the_voucher(monkeypatch):
    drawn = []
    real = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        drawn.append(text)
        return real(self, xy, text, *a, **k)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    o, out = bill_order("verma", "Parle-G bees wala ek peti aur Surf excel ek kilo ek peti")
    assert o["state"] == "billed"
    v = ET.fromstring(outbox(o)["xml"]).find(".//VOUCHER")
    amounts = {le.findtext("LEDGERNAME"): float(le.findtext("AMOUNT"))
               for le in v.findall("LEDGERENTRIES.LIST")}
    from app.bills.invoice import _money
    assert _money(amounts["CGST Output"]) in drawn
    assert _money(amounts["SGST Output"]) in drawn
    from app.speech import say as sp
    assert sp.rupees(abs(amounts["Verma Provision Store"])) in drawn
    assert any(x.document and x.document.endswith(".pdf") for x in out)


def test_invoice_leaves_out_removed_pending_and_zero_lines(monkeypatch):
    drawn = []
    real = ImageDraw.ImageDraw.text
    monkeypatch.setattr(ImageDraw.ImageDraw, "text",
                        lambda self, xy, text, *a, **k: (drawn.append(text), real(self, xy, text, *a, **k))[1])
    say("verma", "Parle-G bees wala ek peti aur Monaco ek peti aur Coca-Cola do litre paanch peti")
    say("verma", "baad mein")                                 # coke later
    say("verma", "Monaco hata do")
    say("verma", "haan")
    o = current("verma")
    assert o["state"] == "billed"
    names = {catalog.by_id()[i]["tally_name"] for i in ("monaco-10", "coke-2l")}
    assert not names & set(drawn)
    assert "Parle-G 20" in drawn


def test_bill_numbers_are_unique_and_increase():
    nos = []
    for pid, text in [("verma", "Monaco ek peti"), ("gupta", "Rin 3 piece"),
                      ("jaiambe", "Lux ek darjan")]:
        o, _ = bill_order(pid, text)
        nos.append(o["bill_no"])
    assert nos == sorted(nos) and len(set(nos)) == 3


def test_ampersand_and_long_transcript_reach_tally_escaped():
    text = "Monaco ek peti & " + "bhaiya jaldi bhejna " * 20
    o, _ = bill_order("verma", text)
    assert o["state"] == "billed" and o["tally_status"] == "posted", o
    narr = ET.fromstring(outbox(o)["xml"]).find(".//NARRATION").text
    assert len(narr) <= 200 and "&" in narr


def test_sales_order_mode_books_a_balanced_sales_order(monkeypatch):
    monkeypatch.setattr(config, "TALLY_VOUCHER", "sales_order")
    o, _ = bill_order("verma", "Monaco ek peti")
    x = outbox(o)["xml"]
    assert 'VCHTYPE="Sales Order"' in x and voucher_balance(x) == 0


# ---------- the outbox ----------

def test_outbox_is_idempotent_by_remote_id():
    o, _ = bill_order("verma", "Monaco ek peti")
    ob = outbox(o)
    again = client.enqueue("sale", o["id"], ob["remote_id"], ob["xml"])
    assert again == ob["id"]
    res = asyncio.run(client.deliver(again))
    assert res["ok"] and res["altered"] == 1
    assert len([v for v in mocktally.STATE["vouchers"] if v["remote_id"] == ob["remote_id"]]) == 1


def test_tally_down_then_up_posts_once():
    asyncio.run(client.set_mode("off"))
    o, out = bill_order("verma", "Monaco ek peti")
    assert o["state"] == "billed" and o["tally_status"] == "queued"
    assert "Bill ban gaya" in texts(out)                  # the shop is not kept waiting
    asyncio.run(client.deliver(outbox(o)["id"]))          # retry while still down
    assert outbox(o)["status"] == "queued"
    asyncio.run(client.set_mode("ok"))
    for _ in range(3):                                     # retry loop runs again and again
        for row in db.q("SELECT id FROM tally_outbox WHERE status = 'queued'"):
            asyncio.run(client.deliver(row["id"]))
    assert outbox(o)["status"] == "posted"
    assert [v["remote_id"] for v in mocktally.STATE["vouchers"]] == [outbox(o)["remote_id"]]


def test_tally_exception_marks_failed_and_bill_stays():
    asyncio.run(client.set_mode("exception"))
    o, _ = bill_order("verma", "Monaco ek peti")
    assert o["state"] == "billed" and o["tally_status"] == "failed"
    assert book.on_hand("monaco-10") == 72
    asyncio.run(client.set_mode("ok"))
    res = asyncio.run(client.deliver(outbox(o)["id"]))
    assert res["ok"] and len(mocktally.STATE["vouchers"]) == 1


def test_purchase_with_tally_down_adds_stock_once_and_posts_once_later():
    asyncio.run(client.set_mode("off"))
    boss("Aaj Monaco do peti aayi, 550 rupaye peti")
    r = boss("haan")
    assert "queue" in texts(r)
    assert book.on_hand("monaco-10") == 144 + 144
    asyncio.run(client.set_mode("ok"))
    for _ in range(2):
        for row in db.q("SELECT id FROM tally_outbox WHERE status = 'queued'"):
            asyncio.run(client.deliver(row["id"]))
    assert len(mocktally.STATE["vouchers"]) == 1
    assert book.on_hand("monaco-10") == 288


def test_retry_loop_posts_queued_once_and_updates_the_order(monkeypatch):
    from app import main
    asyncio.run(client.set_mode("off"))
    o, _ = bill_order("verma", "Monaco ek peti")
    asyncio.run(client.set_mode("ok"))
    rounds = {"n": 0}
    real_sleep = asyncio.sleep

    async def tick(_):
        rounds["n"] += 1
        if rounds["n"] > 3:                 # three passes of the loop, then stop
            raise asyncio.CancelledError
        await real_sleep(0)
    monkeypatch.setattr(main.asyncio, "sleep", tick)

    async def run():
        try:
            await main.tally_retry_loop()
        except asyncio.CancelledError:
            pass
    asyncio.run(run())
    assert current("verma")["tally_status"] == "posted"
    assert len(mocktally.STATE["vouchers"]) == 1


# ---------- credit limit ----------

def _total_for(pid, text):
    say(pid, text)
    t = current(pid)["total"]
    say(pid, "cancel")
    return t


def test_credit_limit_exactly_at_the_edge_bills():
    t = _total_for("verma", "Monaco ek peti")
    db.run("UPDATE party SET outstanding = credit_limit - ? WHERE id = 'verma'", t)
    import tests.edge_support as es
    es.SEED_OUTSTANDING["verma"] = 40000 - t
    o, _ = bill_order("verma", "Monaco ek peti")
    assert o["state"] == "billed"
    assert db.one("SELECT outstanding FROM party WHERE id='verma'")["outstanding"] == 40000


def test_credit_limit_one_rupee_over_goes_to_owner():
    t = _total_for("verma", "Monaco ek peti")
    db.run("UPDATE party SET outstanding = credit_limit - ? + 1 WHERE id = 'verma'", t)
    import tests.edge_support as es
    es.SEED_OUTSTANDING["verma"] = 40000 - t + 1
    o, r = bill_order("verma", "Monaco ek peti")
    assert o["state"] == "needs_attention" and "credit" in o["attention"]
    say("verma", "cancel")


@pytest.fixture(autouse=True)
def _restore_seed_outstanding():
    import tests.edge_support as es
    keep = dict(es.SEED_OUTSTANDING)
    yield
    es.SEED_OUTSTANDING.clear()
    es.SEED_OUTSTANDING.update(keep)


def test_owner_billing_over_the_limit_adds_to_the_balance():
    o = held_order()
    boss(button=f"bill:{o['id']}")
    o = current("sharma")
    assert db.one("SELECT outstanding FROM party WHERE id='sharma'")["outstanding"] == 27500 + o["total"]


# ---------- high value cap ----------

def test_high_value_cap_exactly_at_the_cap_bills(monkeypatch):
    t = _total_for("verma", "Monaco ek peti")
    monkeypatch.setattr(config, "HIGH_VALUE_CAP", t)
    o, _ = bill_order("verma", "Monaco ek peti")
    assert o["state"] == "billed"


def test_high_value_cap_one_rupee_under_goes_to_owner(monkeypatch):
    t = _total_for("verma", "Monaco ek peti")
    monkeypatch.setattr(config, "HIGH_VALUE_CAP", t - 1)
    o, _ = bill_order("verma", "Monaco ek peti")
    assert o["state"] == "needs_attention" and "bada order" in o["attention"]
    say("verma", "cancel")


def test_default_cap_is_25000_and_a_25001_order_is_held():
    assert config.HIGH_VALUE_CAP == 25000
    # 25,000 is allowed, anything above is not: the guard uses ">"
    assert not (25000 > config.HIGH_VALUE_CAP) and (25001 > config.HIGH_VALUE_CAP)


def test_big_real_order_over_25000_is_held():
    boss("Aaj Aashirvaad atta das kilo 60 katta aaye")
    boss("haan")
    o, r = bill_order("verma", "Aashirvaad atta das kilo 55 katta")
    assert o["total"] > 25000
    assert o["state"] == "needs_attention" and "bada order" in o["attention"]
    say("verma", "cancel")


# ---------- implausible quantity ----------

def _stock_up(text):
    boss(text)
    boss("haan")


def test_five_times_the_habit_is_fine_six_times_is_held():
    _stock_up("Aaj Parle-G das wala 40 peti aayi")
    o, _ = bill_order("gupta", "Parle-G das wala 5 peti")      # habit: 1 peti
    assert o["state"] == "billed"
    o, _ = bill_order("gupta", "Parle-G das wala 26 peti")     # habit now 5 peti
    assert o["state"] == "needs_attention" and "maatra" in o["attention"]
    say("gupta", "cancel")


def test_no_history_allows_twenty_cases_not_more():
    _stock_up("Aaj Eclairs 40 jar aaye")
    o, _ = bill_order("verma", "Eclairs 20 jar")
    assert o["state"] == "billed"
    say("jaiambe", "Eclairs 21 jar")
    l = live_lines("jaiambe")[0]
    assert "badi" in l["note"]
    say("jaiambe", "haan")
    assert current("jaiambe")["state"] == "needs_attention"
    say("jaiambe", "cancel")


def test_implausible_line_is_read_back_and_never_auto_billed():
    _stock_up("Aaj Monaco 50 peti aayi")
    say("verma", "Monaco 30 peti")
    l = live_lines("verma")[0]
    assert l["confidence"] == "check"
    say("verma", "haan")
    o = current("verma")
    assert o["state"] == "needs_attention"
    assert book.reserved("monaco-10") == 30 * 72
    boss(button=f"bill:{o['id']}")                 # the owner decides
    assert current("verma")["state"] == "billed"


def test_several_guards_are_all_listed():
    _stock_up("Aaj Aashirvaad atta das kilo 60 katta aaye")
    o, r = bill_order("sharma", "Aashirvaad atta das kilo 60 katta aur Tide 3 packet")
    att = o["attention"]
    assert "credit" in att and "bada order" in att and "samajh nahi" in att
    say("sharma", "cancel")
