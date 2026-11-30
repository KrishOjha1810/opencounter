"""Stock book, reorder rule, Tally XML and the mock Tally."""
import asyncio
import re

import pytest

from app import catalog, db
from app.orders import service
from app.stock import book
from app.tally import client, xml


@pytest.fixture(autouse=True)
def fresh():
    db.init(reset=True)
    catalog.reset()
    asyncio.run(client.reset())
    yield


def test_available_is_on_hand_minus_reserved():
    oh = book.on_hand("maggi-12pk")
    assert oh == 40
    book.reserve(1, [("maggi-12pk", 16)])
    assert book.reserved("maggi-12pk") == 16
    assert book.available("maggi-12pk") == 24
    assert book.available("maggi-12pk", exclude_order=1) == 40


def test_release_and_bill():
    book.reserve(5, [("parleg-10", 72)])
    book.release(5)
    assert book.available("parleg-10") == 360
    book.reserve(6, [("parleg-10", 72)])
    book.bill(6, [("parleg-10", 72)], "test")
    assert book.on_hand("parleg-10") == 288
    assert book.reserved("parleg-10") == 0


def test_moves_are_append_only_and_signed():
    book.move("surf-1kg", 20, "purchase", "purchase", 1, "t")
    assert book.on_hand("surf-1kg") == 60
    kinds = [m["kind"] for m in book.moves("surf-1kg", 3)]
    assert kinds[0] == "purchase"


def test_reorder_rule_flags_an_item_with_no_stock():
    it = catalog.by_id()["maggi-special"]
    r = book.row(it)
    assert r["available"] == 0 and r["low"] and r["suggest_cases"] >= 1


def test_in_cases_reads_like_a_trader():
    it = catalog.by_id()["maggi-70"]
    assert book.in_cases(it, 288) == "3 peti"
    assert book.in_cases(it, 100) == "1 peti aur 4 piece"


def test_totals_balance_with_round_off():
    t = xml.totals([{"amount": 1000.0, "gst_rate": 5},
                    {"amount": 333.33, "gst_rate": 18}])
    assert t["grand"] == round(t["grand"])
    assert abs(t["taxable"] + t["cgst"] + t["sgst"] + t["round"] - t["grand"]) < 0.005


def _sale(party="Gupta Kirana Store", item="Maggi Masala 70g", qty=96,
          rate=12.40, gst=5, remote="R1"):
    return xml.sales("Demo Wholesale Traders", "20261130", "1001", remote, party,
                     [{"item_name": item, "unit_tally": "Pcs", "base_qty": qty,
                       "rate": rate, "amount": round(qty * rate, 2),
                       "gst_rate": gst}], "Voice order test & check")


def test_sales_invoice_is_accepted_and_idempotent():
    async def go():
        ob = client.enqueue("sale", 1, "R1", _sale())
        r1 = await client.deliver(ob)
        r2 = await client.deliver(ob)
        return r1, r2
    r1, r2 = asyncio.run(go())
    assert r1["ok"] and r1["created"] == 1
    assert r2["ok"] and r2["altered"] == 1


def test_mock_rejects_unknown_item_and_party():
    async def go(x, rid):
        return await client.deliver(client.enqueue("sale", 2, rid, x))
    bad_item = asyncio.run(go(_sale(item="Maggi 70 gm", remote="R2"), "R2"))
    assert not bad_item["ok"] and "Stock Item" in bad_item["error"]
    bad_party = asyncio.run(go(_sale(party="Nobody Store", remote="R3"), "R3"))
    assert not bad_party["ok"] and "Ledger" in bad_party["error"]


def test_ampersand_is_escaped_in_narration():
    assert "&amp;" in _sale() and not re.search(r"&(?!amp;|quot;)", _sale())


def test_purchase_voucher_balances_and_is_accepted():
    x = xml.purchase("Demo Wholesale Traders", "20261130", "PI-1", "P1",
                     "Shree Ganesh Agencies", "SGA-778", "20261128",
                     [{"item_name": "Maggi Masala 12x70g", "unit_tally": "Pcs",
                       "base_qty": 40, "rate": 130.0, "amount": 5200.0,
                       "gst_rate": 5}], "test")
    r = asyncio.run(client.deliver(client.enqueue("purchase", 1, "P1", x)))
    assert r["ok"], r


def test_tally_off_keeps_the_voucher_queued():
    async def go():
        await client.set_mode("off")
        r = await client.deliver(client.enqueue("sale", 3, "R9", _sale(remote="R9")))
        await client.set_mode("ok")
        return r
    r = asyncio.run(go())
    assert r["status"] == "queued"


def test_rows_match_per_item_row():
    asyncio.run(service.on_message("verma", "Parle-G bees wala ek peti"))
    asyncio.run(service.on_message("verma", "haan"))
    for r in book.rows():
        assert r == book.row(catalog.by_id()[r["item_id"]])
