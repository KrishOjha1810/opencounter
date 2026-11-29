"""Owner operations: purchase orders, dispatch, returns, the evening summary
and expiry, end to end through the two lines with typed text."""
import asyncio
from datetime import date, datetime, timedelta

import httpx
import pytest

from app import catalog, config, db
from app.channels import whatsapp
from app.ops import expiry, po, returns, summary, tallyops, words
from app.orders import owner, service, state
from app.speech import tts
from app.stock import book
from app.tally import client
from mocktally import server as mocktally
from mockwa import server as mockwa

OWNER = "+910000000001"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("OC_WA_SUPPLIER_PHONES", raising=False)
    monkeypatch.setattr(tts, "speak", lambda hi: None)
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    state.ASKED.clear()
    asyncio.run(client.reset())
    yield


def say(pid, text=None, button=None):
    return asyncio.run(service.on_message(pid, text or "", button))



def ret_req(pid, text):
    """A return request; when the item is on several bills (Gupta buys Surf
    every week in the seed) answer the "kis bill ka" question with the
    newest bill, as a shop would."""
    r = say(pid, text)
    if r and "kis bill" in r[0].text and r[0].buttons:
        r = say(pid, button=r[0].buttons[0]["id"])
    return r

def boss(text=None, button=None, image=None, phone=OWNER):
    return asyncio.run(owner.on_message(phone, text or "", button, image))


def texts(rs):
    return " | ".join(r.text for r in rs)


def make_low(item_id, keep=1):
    book.move(item_id, keep - book.on_hand(item_id), "adjust", "count", None, "test")


def fill(item_id, qty=500):
    book.move(item_id, qty, "adjust", "count", None, "test")


def vouchers(vtype):
    return [v for v in mocktally.STATE["vouchers"] if v["type"] == vtype]


def billed_order(pid="gupta", text="Parle-G das wala ek peti"):
    say(pid, text)
    r = say(pid, "haan")
    o = db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE 'OC-SEED%' "
               "ORDER BY id DESC LIMIT 1", pid)
    assert o["state"] == "billed", texts(r)
    return o


def latest_po():
    return db.one("SELECT * FROM po ORDER BY id DESC LIMIT 1")


def no_dashes(rs):
    for r in rs:
        for s in (r.text, r.hi):
            assert "\u2014" not in s and "\u2013" not in s and "\u2192" not in s


# ---------------------------------------------------------------- purchase orders

def test_po_nothing_low_says_so():
    fill("maggi-special")
    assert not book.low_items()
    r = boss("order bana do")
    assert "kuch kam nahi" in r[0].text.lower(), r[0].text
    assert latest_po() is None
    r = boss("Parle ka order bana do")
    assert "kuch kam nahi" in r[0].text.lower() and "Mahalaxmi" in r[0].text


def test_po_draft_readback_edits_then_yes_sends_pdf_and_posts_tally():
    make_low("maggi-12pk")
    make_low("maggi-70")
    stock_before = {i["id"]: book.on_hand(i["id"]) for i in catalog.items()}
    r = boss("Nestle ka order bana do")
    t = r[0].text
    assert t.startswith("Shree Ganesh Agencies ko:") and "Bhej doon?" in t, t
    assert "Maggi 12 wala family pack" in t and "Maggi single 15 wala" in t
    assert r[0].hi and "भेज दूं" in r[0].hi
    assert latest_po()["state"] == "draft"
    r = boss("Maggi single 5 peti kar do")
    assert "Maggi single 15 wala 5 peti" in r[0].text, r[0].text
    r = boss("Maggi special hata do")
    assert "Maggi special" not in r[0].text.split("Theek hai:")[-1].split("ko:")[-1], r[0].text
    assert not vouchers("Purchase Order")
    r = boss("haan bhej do")
    p = latest_po()
    assert p["state"] == "open" and p["sent_via"] == "owner"
    assert "number hamare paas nahi" in r[0].text and "khud bhej" in r[0].text, r[0].text
    assert r[1].image and r[1].image.startswith("po-") and r[1].document.endswith(".pdf")
    assert (config.UPLOAD_DIR / r[1].document).exists()
    assert p["tally_status"] == "posted"
    assert len(vouchers("Purchase Order")) == 1
    lines = po.po_lines(p["id"])
    assert {l["item_id"]: l["qty"] for l in lines}["maggi-70"] == 5
    assert "maggi-special" not in {l["item_id"] for l in lines}
    # a PO is not stock: nothing moved
    assert {i["id"]: book.on_hand(i["id"]) for i in catalog.items()} == stock_before
    no_dashes(r)


def test_po_edit_naming_item_not_in_po():
    make_low("maggi-12pk")
    boss("Nestle ka order bana do")
    r = boss("Parle-G das wala 2 peti kar do")
    assert "Mahalaxmi" in r[0].text and "nahi jodunga" in r[0].text, r[0].text
    boss("Maggi special hata do")
    r = boss("Maggi special hata do")
    assert "hai hi nahi" in r[0].text, r[0].text
    # an item of this supplier that was not on the list is added, still read back
    r = boss("Maggi chaar wala pack 2 peti kar do")
    assert "joda" in r[0].text and "Bhej doon?" in r[0].text, r[0].text


def test_po_cancel_and_stale_buttons():
    make_low("maggi-12pk")
    r = boss("order bana do")
    pid = latest_po()["id"]
    r = boss("cancel")
    assert latest_po()["state"] == "cancelled" and "cancel" in r[0].text.lower()
    r = boss(button=f"po_yes:{pid}")
    assert "cancel ho chuka" in r[0].text
    assert latest_po()["state"] == "cancelled" and not vouchers("Purchase Order")


def test_duplicate_order_bana_do_keeps_one_draft():
    make_low("maggi-12pk")
    boss("order bana do")
    r = boss("order bana do")
    assert "pehle se taiyar" in r[0].text
    state.ASKED.clear()                    # even after other talk
    r = boss("Nestle ka order bana do")
    assert "pehle se taiyar" in r[0].text
    assert db.one("SELECT COUNT(*) n FROM po")["n"] == 1


def test_po_yes_twice_is_idempotent():
    make_low("maggi-12pk")
    boss("order bana do")
    pid = latest_po()["id"]
    boss(button=f"po_yes:{pid}")
    r = boss(button=f"po_yes:{pid}")
    assert "pehle hi bhej diya" in r[0].text
    assert len(vouchers("Purchase Order")) == 1
    assert db.one("SELECT COUNT(*) n FROM tally_outbox WHERE kind = 'po'")["n"] == 1


def test_po_one_draft_per_supplier_read_one_at_a_time():
    make_low("maggi-12pk")
    make_low("surf-1kg")
    r = boss("order bana do")
    assert "Baaki taiyar: Om Sai Enterprises" in r[0].text, r[0].text
    r = boss("haan")
    assert any("Agla:" in x.text and "Om Sai Enterprises ko" in x.text for x in r), texts(r)
    r = boss("haan")
    assert db.one("SELECT COUNT(*) n FROM po WHERE state = 'open'")["n"] == 2


def test_po_supplier_with_phone_gets_whatsapp_document(monkeypatch):
    monkeypatch.setenv("OC_WA_SUPPLIER_PHONES", "ganesh=+919812345678")
    monkeypatch.setattr(config, "WA_TOKEN", "t")
    monkeypatch.setattr(config, "WA_PHONE_ID", "PNID")
    monkeypatch.setattr(config, "WA_GRAPH", "inproc")
    mockwa.reset()
    make_low("maggi-12pk")
    boss("order bana do")
    r = boss("haan")
    assert "WhatsApp par bhej diya" in r[0].text, r[0].text
    docs_ = [s for s in mockwa.sent() if s.get("type") == "document"
             and s["to"] == "919812345678"]
    assert docs_ and docs_[0]["document"]["filename"].startswith("PO-")
    assert latest_po()["sent_via"] == "whatsapp"


def test_po_phone_set_but_whatsapp_off_tells_owner_to_send(monkeypatch):
    monkeypatch.setenv("OC_WA_SUPPLIER_PHONES", "ganesh=+919812345678")
    assert not whatsapp.enabled()
    make_low("maggi-12pk")
    boss("order bana do")
    r = boss("haan")
    assert "WhatsApp abhi band" in r[0].text and r[1].document


def test_po_tally_down_queues_then_posts_once():
    make_low("maggi-12pk")
    asyncio.run(client.set_mode("off"))
    boss("order bana do")
    r = boss("haan")
    assert "queue" in r[0].text
    assert latest_po()["tally_status"] == "queued"
    asyncio.run(client.set_mode("ok"))
    asyncio.run(tallyops.retry_queued())
    assert latest_po()["tally_status"] == "posted"
    assert asyncio.run(tallyops.retry_queued()) == []          # nothing left
    # a forced re-delivery is recognised by REMOTEID: no second voucher
    ob = db.one("SELECT id FROM tally_outbox WHERE kind = 'po'")["id"]
    res = asyncio.run(client.deliver(ob))
    assert res["altered"] == 1 and len(vouchers("Purchase Order")) == 1


def _sent_po(lines):
    """An open PO to Shree Ganesh with lines [(item, cases)]."""
    rows = [{"item_id": i, "suggest_cases": q, "case_unit": "peti"} for i, q in lines]
    d = po.create_draft(OWNER, "ganesh", rows)
    asyncio.run(po.send(d["id"], OWNER))
    return po.get(d["id"])


def test_supplier_bill_checked_against_open_po_then_partial_then_closed():
    p = _sent_po([("maggi-12pk", 3), ("maggi-70", 2)])
    r = boss("Aaj Maggi baarah wala do peti aayi, 1300 rupaye peti")
    t = texts(r)
    assert "PO " + p["ref"] in t and "kam aaya" in t and "rate" in t, t
    assert "Stock chadha doon" in r[-1].text
    r = boss("haan")
    assert po.get(p["id"])["state"] == "partial"
    assert any("abhi poora nahi aaya" in x.text for x in r), texts(r)
    r = boss("Maggi baarah wala ek peti aur Maggi single do peti aayi")
    t = texts(r)
    assert "sab theek" in t or "Farak" in t, t
    r = boss("haan")
    assert po.get(p["id"])["state"] == "closed", texts(r)
    assert any("poora aa gaya" in x.text for x in r)


def test_supplier_bill_with_extra_item_and_no_open_po():
    _sent_po([("maggi-12pk", 1)])
    r = boss("Maggi baarah wala ek peti aur Maggi chaar wala ek peti aayi")
    assert "zyada aaya" in texts(r), texts(r)
    boss("cancel")
    r = boss("Surf Excel ek kilo do peti aayi")
    assert "koi khula PO nahi" in texts(r), texts(r)
    boss("haan")
    assert po.get(latest_po()["id"])["state"] == "open"


# ---------------------------------------------------------------- dispatch

def test_dispatch_tells_retailer_and_is_once():
    o = billed_order()
    r = boss("Gupta ka maal nikal gaya")
    to_shop = [x for x in r if x.to == "gupta"]
    assert to_shop and f"Aapka maal nikal gaya, bill {o['bill_no']}" in to_shop[0].text
    assert to_shop[0].line == "order" and "निकल गया" in to_shop[0].hi
    r = boss("Gupta ka maal nikal gaya")
    assert "pehle hi nikal chuka" in r[0].text
    assert not [x for x in r if x.to == "gupta"]


def test_dispatch_for_unbilled_order_refused():
    say("verma", "Parle-G bees wala ek peti")          # awaiting confirm
    r = boss("Verma ka maal nikal gaya")
    assert "abhi bill nahi hua" in r[0].text, r[0].text
    r = boss("Sharma ka maal nikal gaya")
    assert "koi bill nahi" in r[0].text, r[0].text


def test_packing_list_text_image_and_button():
    o = billed_order()
    r = boss("aaj kya pack karna hai")
    assert "Pack karna hai" in r[0].text and "Parle-G 10" in r[0].text, r[0].text
    assert "1 peti" in r[0].text
    img = r[1]
    assert img.image and (config.UPLOAD_DIR / img.image).exists()
    assert img.buttons[0]["id"] == f"disp:{o['id']}"
    r = boss(button=img.buttons[0]["id"])
    assert any(x.to == "gupta" for x in r)
    r = boss(button=img.buttons[0]["id"])             # stale tap
    assert "pehle hi nikal chuka" in r[0].text
    r = boss("aaj kya pack karna hai")
    assert "kuch nahi" in r[0].text


def test_retailer_asks_when_goods_come_gets_true_state():
    r = say("jaiambe", "maal kab aayega")
    assert "koi order nahi" in r[0].text, r[0].text
    say("gupta", "Parle-G das wala ek peti")
    r = say("gupta", "maal kab aayega")
    assert "pakka nahi" in r[0].text, r[0].text
    say("gupta", "haan")
    r = say("gupta", "maal kab aayega")
    assert "pack ho raha" in r[0].text, r[0].text
    boss("Gupta ka maal nikal gaya")
    r = say("gupta", "maal kab aayega")
    assert "nikal chuka" in r[0].text and "raste" in r[0].text, r[0].text
    r = boss("Gupta ka maal pahunch gaya")
    assert "pahunch gaya" in r[0].text, r[0].text
    r = say("gupta", "mera order kahan hai")
    assert "pahunch gaya tha" in r[0].text, r[0].text


def test_dispatch_desk_api_and_order_json():
    o = billed_order()
    main = __import__("app.main", fromlist=["x"])
    assert main.order_json(o["id"])["dispatch"]["state"] == "pending"
    r = _api("POST", f"/api/orders/{o['id']}/dispatch")
    assert r.status_code == 200 and r.json()["state"] == "dispatched"
    assert _api("POST", f"/api/orders/{o['id']}/dispatch").status_code == 409
    msgs = db.q("SELECT * FROM message WHERE line = 'order' AND sender = 'gupta' AND "
                "direction = 'out' ORDER BY id DESC LIMIT 1")
    assert "maal nikal gaya" in msgs[0]["text"]


# ---------------------------------------------------------------- returns

def test_return_request_needs_owner_yes_then_credit_note():
    before_stock = book.on_hand("surf-1kg")
    before_out = db.one("SELECT outstanding FROM party WHERE id = 'gupta'")["outstanding"]
    r = ret_req("gupta", "Surf ki ek peti wapas leni hai")
    shop, boss_note = r[0], r[1]
    assert "Malik ko bata diya" in shop.text, texts(r)
    assert boss_note.line == "owner" and "Wapas lein?" in boss_note.text
    rr = db.one("SELECT * FROM return_req ORDER BY id DESC LIMIT 1")
    assert rr["state"] == "requested" and rr["item_id"] == "surf-1kg" and rr["base_qty"] == 20
    # nothing changes before the owner's yes
    assert book.on_hand("surf-1kg") == before_stock
    assert db.one("SELECT outstanding FROM party WHERE id = 'gupta'")["outstanding"] == before_out
    btn = next(b["id"] for b in boss_note.buttons if b["id"].endswith(":stock"))
    r = boss(button=btn)
    assert book.on_hand("surf-1kg") == before_stock + 20
    after_out = db.one("SELECT outstanding FROM party WHERE id = 'gupta'")["outstanding"]
    assert after_out == pytest.approx(before_out - rr["credit_total"])
    assert any(x.to == "gupta" and "khate se" in x.text for x in r)
    cn = vouchers("Credit Note")
    assert len(cn) == 1
    # yes tapped twice: nothing more
    r = boss(button=btn)
    assert "pehle hi maan li" in r[0].text
    assert book.on_hand("surf-1kg") == before_stock + 20
    assert db.one("SELECT outstanding FROM party WHERE id = 'gupta'")["outstanding"] == after_out
    assert len(vouchers("Credit Note")) == 1
    no_dashes(r)


def test_return_more_than_billed_is_refused_and_asked_again():
    r = ret_req("gupta", "Surf ki do peti wapas leni hai")
    assert "sirf 1 peti" in r[0].text and "zyada wapas nahi" in r[0].text, r[0].text
    assert db.one("SELECT state FROM return_req")["state"] == "asking"
    r = say("gupta", "ek peti")
    assert "Malik ko bata diya" in r[0].text, texts(r)


def test_return_for_item_never_bought():
    r = ret_req("verma", "Surf ki ek peti wapas leni hai")
    assert "kisi bill mein nahi liya" in r[0].text, r[0].text
    assert not db.q("SELECT * FROM return_req WHERE state = 'requested'")


def test_return_without_bill_across_two_bills_asks_which():
    billed_order("gupta", "Parle-G das wala ek peti")     # seed already has one
    r = say("gupta", "Parle-G das wala ke do packet phate nikle")
    assert "kis bill" in r[0].text, r[0].text
    assert len(r[0].buttons) == 2
    r = say("gupta", button=r[0].buttons[1]["id"])
    rr = db.one("SELECT * FROM return_req ORDER BY id DESC LIMIT 1")
    assert rr["state"] == "requested" and rr["kind"] == "damaged" and rr["base_qty"] == 2


def test_damage_with_no_item_named_asks_then_damaged_bucket():
    on = book.on_hand("maggi-12pk")
    r = say("gupta", "do packet phate nikle")
    assert "Kaunsa maal" in r[0].text, r[0].text
    r = say("gupta", "Maggi")
    assert "Malik ko bata diya" in r[0].text, texts(r)
    rid = db.one("SELECT id FROM return_req ORDER BY id DESC")["id"]
    r = boss("haan")
    assert db.one("SELECT state, bucket FROM return_req WHERE id = ?", rid) == \
        {"state": "approved", "bucket": "damaged"}
    assert book.on_hand("maggi-12pk") == on            # not sellable
    assert returns.damaged_qty("maggi-12pk") == 2


def test_owner_rejects_return():
    r = ret_req("gupta", "Surf ki ek peti wapas leni hai")
    rid = db.one("SELECT id FROM return_req")["id"]
    r = boss(button=f"rno:{rid}")
    assert any(x.to == "gupta" and "nahi maani" in x.text for x in r)
    r = boss(button=f"rok:{rid}:stock")                 # stale
    assert "mana ho chuki" in r[0].text
    assert not vouchers("Credit Note")


def test_credit_note_tally_down_then_retry():
    asyncio.run(client.set_mode("off"))
    ret_req("gupta", "Surf ki ek peti wapas leni hai")
    rid = db.one("SELECT id FROM return_req")["id"]
    r = boss(button=f"rok:{rid}:stock")
    assert "queue" in r[0].text
    asyncio.run(client.set_mode("ok"))
    asyncio.run(tallyops.retry_queued())
    assert db.one("SELECT tally_status FROM return_req")["tally_status"] == "posted"
    assert len(vouchers("Credit Note")) == 1


def test_return_cancel_by_retailer():
    say("gupta", "do packet phate nikle")
    r = say("gupta", "rehne do")
    assert "chhod di" in r[0].text
    assert db.one("SELECT state FROM return_req")["state"] == "cancelled"


# ---------------------------------------------------------------- expiry

def test_parse_expiry_words():
    today = date(2026, 11, 29)
    assert words.parse_expiry("expiry March 2027", today)["date"] == "2027-03-31"
    assert words.parse_expiry("exp 03/27", today)["date"] == "2027-03-31"
    assert words.parse_expiry("expiry 15/04/2027", today)["date"] == "2027-04-15"
    assert words.parse_expiry("expiry March", today) == {"kind": "vague"}
    assert words.parse_expiry("expiry 3 mahine baad", today) == {"kind": "vague"}
    assert words.parse_expiry("3 mahine baad", today) == {"kind": "vague"}
    assert words.parse_expiry("Maggi 12 wala 5 peti aayi", today) is None
    assert words.split_expiry("Maggi 12 wala 5 peti aayi, expiry March 2027") == \
        ("Maggi 12 wala 5 peti aayi", "expiry March 2027")


def test_whats_expiring_lists_60_days_with_qty():
    r = boss("kya expire hone wala hai")
    t = r[0].text
    assert "Parle-G 5 wala purana" in t and "Maggi single 15 wala" in t, t
    assert "Bisleri" not in t and "1 peti" in t


def test_stock_in_with_spoken_expiry_makes_a_batch():
    r = boss("Aaj Maggi baarah wala paanch peti aayi, 1300 rupaye peti, expiry March 2027")
    t = texts(r)
    assert "Expiry March 2027 likh li" in t and "Stock chadha doon" in r[-1].text, t
    boss("haan")
    b = db.one("SELECT * FROM stock_batch WHERE item_id = 'maggi-12pk'")
    assert b and b["expiry"] == "2027-03-31" and b["qty_base"] == 40


def test_vague_expiry_is_asked_back():
    r = boss("Maggi baarah wala paanch peti aayi, expiry 3 mahine baad")
    assert "pakki tareekh" in r[-1].text, texts(r)
    assert not db.q("SELECT * FROM purchase_expiry")
    r = boss("June 2027")
    assert "Expiry June 2027 likh li" in r[0].text, texts(r)
    boss("haan")
    assert db.one("SELECT expiry FROM stock_batch WHERE item_id = 'maggi-12pk'")["expiry"] \
        == "2027-06-30"


def test_expiry_on_two_line_purchase_asks_which_item():
    boss("Maggi baarah wala ek peti aur Surf Excel ek kilo do peti aayi")
    r = boss("expiry March 2027")
    assert "Kis cheez ki expiry" in r[0].text, r[0].text
    r = boss("Maggi ki")
    assert "likh li: Maggi 12 wala family pack" in r[0].text, texts(r)


def test_batches_are_first_expiry_first_out():
    db.run("DELETE FROM stock_batch WHERE item_id = 'maggi-70'")
    oh = book.on_hand("maggi-70")
    soon = (date.today() + timedelta(days=10)).isoformat()
    late = (date.today() + timedelta(days=300)).isoformat()
    db.run("INSERT INTO stock_batch(item_id, expiry, qty_base) VALUES('maggi-70', ?, 50)", soon)
    db.run("INSERT INTO stock_batch(item_id, expiry, qty_base) VALUES('maggi-70', ?, 100)", late)
    book.move("maggi-70", -(oh - 120), "sale", "test", None, "t")      # 120 left
    left = {b["expiry"]: b["left"] for b in expiry.batches_left("maggi-70")}
    assert left == {soon: 20, late: 100}
    assert expiry.expiring(60)[0]["qty_base"] == 20


def test_expiry_printed_on_bill_row_is_read():
    pid = db.run("INSERT INTO purchase(ref, supplier_id, source, state, created_by, "
                 "created_at) VALUES('PI-T', 'ganesh', 'photo', 'reviewing', ?, ?)",
                 OWNER, db.now())
    lid = db.run("INSERT INTO purchase_line(purchase_id, pos, raw_text, item_id, qty, unit, "
                 "base_qty, rate, gst_rate, amount, confidence, candidates) VALUES(?,0,"
                 "'MAGGI MASALA 70G EXP 03/27', 'maggi-70', 1, 'peti', 96, 12, 5, 1152, "
                 "'sure', '[]')", pid)
    assert expiry.from_rows(pid) == 1
    assert expiry.of_purchase(pid) == {lid: "2027-03-31"}


# ---------------------------------------------------------------- daily summary

def test_summary_once_per_day_even_after_restart():
    today = datetime.now().replace(hour=8, minute=0)
    assert summary.run(now=today) == []                  # not yet time
    evening = today.replace(hour=21, minute=5)
    r = summary.run(now=evening)
    assert len(r) == 1 and r[0].line == "owner" and r[0].to == OWNER
    assert "Aaj ka hisaab" in r[0].text and r[0].hi
    assert summary.run(now=evening) == []
    db._local.c = None                                   # a new connection, as after a restart
    assert summary.run(now=evening.replace(minute=40)) == []
    assert summary.run(now=evening, force=True) == []


def test_summary_counts_sales_returns_and_undelivered():
    o = billed_order()
    ret_req("gupta", "Surf ki ek peti wapas leni hai")
    r = summary.run(force=True)
    t = r[0].text
    assert "1 bill" in t and f"Rs {o['total']:.0f}"[:6] in t.replace(",", ""), t
    assert "1 wapsi" in t and "1 bill ka maal nikla nahi" in t, t
    assert "Kul baaki" in t


def test_summary_at_setting(monkeypatch):
    monkeypatch.setenv("OC_SUMMARY_AT", "06:30")
    assert summary.summary_at() == (6, 30)
    monkeypatch.setenv("OC_SUMMARY_AT", "nonsense")
    assert summary.summary_at() == (21, 0)
    monkeypatch.setenv("OC_SUMMARY_AT", "off")
    assert summary.run(now=datetime.now().replace(hour=23)) == []
    assert len(summary.run(force=True)) == 1


def test_summary_test_hook_api():
    r = _api("POST", "/api/ops/summary/run", json={"force": True})
    assert r.json()["sent"] is True
    r = _api("POST", "/api/ops/summary/run", json={"force": True})
    assert r.json()["sent"] is False
    msgs = db.q("SELECT * FROM message WHERE line = 'owner' AND text LIKE 'Aaj ka hisaab%'")
    assert len(msgs) == 1


# ---------------------------------------------------------------- desk API

def _api(method, url, **kw):
    from app.main import app

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://oc") as c:
            return await c.request(method, url, **kw)
    return asyncio.run(go())


def test_desk_api_po_returns_packing_expiry():
    make_low("maggi-12pk")
    boss("order bana do")
    pid = latest_po()["id"]
    lst = _api("GET", "/api/pos").json()
    assert lst[0]["state"] == "draft" and lst[0]["lines"]
    r = _api("POST", f"/api/pos/{pid}/send")
    assert r.status_code == 200 and r.json()["state"] == "open" and r.json()["pdf_url"]
    assert _api("POST", f"/api/pos/{pid}/send").status_code == 409
    ret_req("gupta", "Surf ki ek peti wapas leni hai")
    rid = _api("GET", "/api/returns").json()[0]["id"]
    r = _api("POST", f"/api/returns/{rid}/approve", json={"bucket": "damaged"})
    assert r.json()["state"] == "approved" and r.json()["bucket"] == "damaged"
    assert _api("POST", f"/api/returns/{rid}/approve", json={}).status_code == 409
    billed_order()
    pack = _api("GET", "/api/packing").json()
    assert pack["orders"] and pack["image_url"]
    assert _api("GET", "/api/expiry").json()
    tv = _api("GET", "/api/tally/vouchers").json()
    assert {"Purchase Order", "Credit Note"} <= {v["kind"] for v in tv}


def test_dispatch_two_bills_asks_which_then_sab():
    a = billed_order("gupta", "Parle-G das wala ek peti")
    b = billed_order("gupta", "Parle-G bees wala ek peti")
    r = boss("Gupta ka maal nikal gaya")
    assert "Kaunsa bill" in r[0].text and str(a["bill_no"]) in r[0].text, r[0].text
    r = boss("sab")
    shop = [x for x in r if x.to == "gupta"]
    assert len(shop) == 2 and str(b["bill_no"]) in shop[1].text


def test_return_button_from_another_shop_is_stale():
    say("gupta", "Parle-G das wala ek peti")
    say("gupta", "haan")
    r = say("gupta", "Parle-G das wala ke do packet phate nikle")
    btn = r[0].buttons[0]["id"]
    r = say("verma", button=btn)
    assert "purana sawaal" in r[0].text
    assert db.one("SELECT state FROM return_req")["state"] == "asking"


def test_summary_counts_only_confirmed_payments():
    from datetime import datetime
    from app.ops import summary
    day = datetime.now().strftime("%Y-%m-%d")
    now = datetime.now().isoformat(timespec="seconds")
    for amt, st, dec in ((500, "confirmed", now), (9000, "pending", None), (700, "rejected", now)):
        db.run("INSERT INTO payment(party_id, amount, state, created_at, decided_at) "
               "VALUES('gupta', ?, ?, ?, ?)", amt, st, now, dec)
    assert summary._payments_today(day) == 500
