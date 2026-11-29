"""Udhaar (credit) and payments: balance questions, payment claims that
only the owner can turn into money, owner entries, reminders, the Tally
Receipt and the UPI QR on the bill."""
import asyncio
import re
from datetime import datetime, timedelta

import pytest

from app import catalog, config, db
from app.bills import invoice, upi
from app.nlu import intent, money
from app.orders import owner, service, state, udhaar
from app.tally import client, xml
from mocktally import server as mock

OWNER = "+910000000001"
MUNSHI = "+910000000002"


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


def boss(text=None, button=None, phone=OWNER):
    return asyncio.run(owner.on_message(phone, text or "", button, None))


def outstanding(pid):
    return db.one("SELECT outstanding FROM party WHERE id = ?", pid)["outstanding"]


def last_pay(pid=None):
    if pid:
        return udhaar.get(db.one("SELECT id FROM payment WHERE party_id = ? ORDER BY "
                                 "id DESC LIMIT 1", pid)["id"])
    return udhaar.get(db.one("SELECT id FROM payment ORDER BY id DESC LIMIT 1")["id"])


def to_owner(replies):
    return [r for r in replies if r.line == "owner"]


def to_shop(replies, pid):
    return [r for r in replies if r.line == "order" and r.to == pid]


def btn(reply, prefix):
    return next(b["id"] for b in reply.buttons if b["id"].startswith(prefix))


def receipts():
    return [v for v in mock.STATE["vouchers"] if v["type"] == "Receipt"]


def bill_one(pid="gupta"):
    say(pid, "Parle-G bees wala ek peti")
    return say(pid, "haan")


# ---------- amounts and intents ----------

@pytest.mark.parametrize("text,amount", [
    ("paanch sau", 500), ("500", 500), ("5 hazaar", 5000), ("dedh hazaar", 1500),
    ("dhai hazaar bheje", 2500), ("saadhe teen hazaar", 3500), ("Rs. 1,500", 1500),
    ("teen hazaar paanch sau", 3500), ("2.5k", 2500), ("₹2000 bhej diye", 2000),
    ("bill 1023 ka 500 rupaye diye", 500)])
def test_amounts_spoken_every_way(text, amount):
    assert money.parse_amount(text) == amount


def test_two_bare_numbers_are_unclear_not_guessed():
    assert money.parse_amount("bill 1023 ka 500 diye") is None


@pytest.mark.parametrize("text", ["paise bhej diye", "500 UPI kar diya",
                                  "kal 2000 cash diya tha", "payment kar di hai",
                                  "maine gpay se bheja hai"])
def test_payment_claims_are_recognised(text):
    assert money.is_claim(text)


@pytest.mark.parametrize("text", ["abhi phonepe kar raha hu", "paise kal dunga",
                                  "Maggi do peti bhej do", "haan bhej do"])
def test_promises_and_orders_are_not_claims(text):
    assert not money.is_claim(text)


def test_mode_words():
    assert money.parse_mode("500 UPI kar diya") == "upi"
    assert money.parse_mode("kal 2000 cash diya tha") == "cash"
    assert money.parse_mode("cheque de diya") == "cheque"
    assert money.parse_mode("paise bhej diye") is None


def test_order_with_balance_words_is_still_an_order_in_classify():
    assert intent.classify("Maggi do peti aur hisaab bhi bata dena") == "order"
    assert intent.classify("mera hisaab batao") == "balance"


# ---------- retailer: balance ----------

@pytest.mark.parametrize("text", ["mera kitna baaki hai", "hisaab batao",
                                  "udhaar kitna hai"])
def test_retailer_balance_question(text):
    r = say("gupta", text)
    assert len(r) == 1 and r[0].to == "gupta"
    assert "12,000" in r[0].text and "50,000" in r[0].text   # outstanding, limit
    assert "38,000" in r[0].text                              # room left
    assert r[0].hi and re.search(r"[ऀ-ॿ]", r[0].hi)
    assert service.open_order("gupta") is None                # not an order


def test_balance_lists_last_three_bills_and_payments():
    bill_one()
    r = say("gupta", "500 UPI kar diya")
    boss(button=btn(to_owner(r)[0], "pay_ok"))
    bill_one()
    bill_one()
    r = say("gupta", "mera kitna baaki hai")
    assert r[0].text.count("bill ") == 2 and "payment Rs 500" in r[0].text
    assert "Pichhle:" in r[0].text


def test_order_containing_balance_words_is_an_order():
    r = say("gupta", "Parle-G bees wala ek peti, aur hisaab bhi bata dena")
    o = service.open_order("gupta")
    assert o is not None and "sahi hai" in r[-1].text.lower()


def test_short_answer_with_baaki_is_not_a_balance_question():
    r = say("verma", "Coca-Cola do litre paanch peti")
    assert "bacha" in r[0].text
    r = say("verma", "baaki baad mein")
    assert service.open_order("verma")["state"] == "awaiting_confirm", r[0].text


# ---------- retailer: claims ----------

def test_claim_is_never_money_received_until_owner_says_yes():
    r = say("gupta", "500 UPI kar diya")
    shop, own = to_shop(r, "gupta"), to_owner(r)
    assert "malik se confirm karke bata denge" in shop[0].text
    assert own[0].to == OWNER and "Rs 500" in own[0].text and "UPI" in own[0].text
    labels = [b["label"] for b in own[0].buttons]
    assert labels == ["Haan, mil gaya", "Nahi mila", "Amount alag hai"]
    assert outstanding("gupta") == 12000
    assert last_pay()["state"] == "pending" and not receipts()
    out = boss(button=btn(own[0], "pay_ok"))
    assert outstanding("gupta") == 11500
    shop = to_shop(out, "gupta")
    assert shop and "Rs 500 mil gaye, ab baaki Rs 11,500" in shop[0].text
    assert len(receipts()) == 1 and receipts()[0]["amount"] == 500
    assert last_pay()["tally_status"] == "posted"


def test_mixed_order_and_payment_words_stay_an_order():
    say("gupta", "Parle-G bees wala ek peti, paise kal de diye the")
    assert service.open_order("gupta") is not None
    assert db.one("SELECT COUNT(*) n FROM payment")["n"] == 0


def test_amount_missing_is_asked_once():
    r = say("gupta", "paise bhej diye")
    assert "Kitne rupaye" in r[0].text and not to_owner(r)
    assert last_pay()["state"] == "need_amount"
    r = say("gupta", "paanch sau")
    assert to_owner(r) and "Rs 500" in to_owner(r)[0].text
    assert last_pay()["amount"] == 500 and last_pay()["state"] == "pending"


def test_amount_still_missing_goes_to_owner_without_asking_again():
    say("gupta", "paise bhej diye")
    r = say("gupta", "bhej diye na bhai")
    own = to_owner(r)
    assert own and "amount nahi bataya" in own[0].text
    assert not any(b["id"].startswith("pay_ok") for b in own[0].buttons)
    assert "Kitne rupaye" not in " ".join(x.text for x in r)
    # the owner gives the amount, hears it back, and only then it counts
    out = boss(button=btn(own[0], "pay_alt"))
    assert "kitne mile" in out[0].text.lower()
    out = boss("dedh hazaar")
    assert "Rs 1,500" in out[0].text and "sahi" in out[0].text
    assert outstanding("gupta") == 12000
    boss("haan")
    assert outstanding("gupta") == 10500


@pytest.mark.parametrize("text,amount", [("paanch sau bhej diye", 500),
                                         ("5 hazaar bhej diye", 5000),
                                         ("dedh hazaar UPI kar diya", 1500)])
def test_claim_amount_words(text, amount):
    r = say("gupta", text)
    assert last_pay()["amount"] == amount
    assert f"Rs {amount:,}" in to_owner(r)[0].text


def test_amount_larger_than_outstanding_and_bill_is_flagged():
    bill_one("verma")          # Verma had 0; one small bill
    out = outstanding("verma")
    r = say("verma", "5 hazaar bhej diye")
    t = to_owner(r)[0].text
    assert "advance" in t and "do guna" in t, t
    assert outstanding("verma") == out


def test_duplicate_claim_within_ten_minutes_is_asked_not_double_counted():
    r = say("gupta", "500 UPI kar diya")
    ok = btn(to_owner(r)[0], "pay_ok")
    r = say("gupta", "500 UPI kar diya")
    assert "naya payment" in r[0].text.lower() and not to_owner(r)
    r = say("gupta", button=btn(r[0], "udup") .rsplit(":", 1)[0] + ":same")
    assert "ek hi baar" in r[0].text
    boss(button=ok)
    assert outstanding("gupta") == 11500
    assert db.one("SELECT COUNT(*) n FROM payment WHERE state = 'pending'")["n"] == 0


def test_duplicate_claim_said_new_goes_to_owner_with_a_flag():
    say("gupta", "500 UPI kar diya")
    r = say("gupta", "500 UPI kar diya")
    r = say("gupta", "naya hai, doosra bheja")
    own = to_owner(r)
    assert own and "doosra payment" in own[0].text


def test_same_amount_after_ten_minutes_is_a_new_claim():
    say("gupta", "500 UPI kar diya")
    old = (datetime.now() - timedelta(minutes=11)).isoformat(timespec="seconds")
    db.run("UPDATE payment SET created_at = ?", old)
    r = say("gupta", "500 UPI kar diya")
    assert to_owner(r)


def test_owner_taps_yes_twice_one_receipt():
    r = say("gupta", "500 UPI kar diya")
    ok = btn(to_owner(r)[0], "pay_ok")
    boss(button=ok)
    again = boss(button=ok)
    assert "pehle hi jama" in again[0].text
    assert outstanding("gupta") == 11500 and len(receipts()) == 1
    assert db.one("SELECT COUNT(*) n FROM tally_outbox WHERE kind = 'receipt'")["n"] == 1


def test_owner_says_amount_is_different_reads_back_then_confirms():
    r = say("gupta", "5000 UPI kar diya")
    own = to_owner(r)[0]
    stale_ok = btn(own, "pay_ok")
    out = boss(button=btn(own, "pay_alt"))
    assert "kitne mile" in out[0].text.lower()
    out = boss("4500")
    assert "Rs 4,500" in out[0].text and "sahi" in out[0].text
    assert "5,000 bataya tha" in out[0].text
    assert outstanding("gupta") == 12000
    # the old "Haan, mil gaya" for 5000 must not post the new amount silently
    stale = boss(button=stale_ok)
    assert "purane amount" in stale[0].text and outstanding("gupta") == 12000
    out = boss("haan")
    assert outstanding("gupta") == 7500
    assert "Rs 4,500 mil gaye" in to_shop(out, "gupta")[0].text
    assert receipts()[0]["amount"] == 4500


def test_owner_says_not_received():
    r = say("gupta", "500 UPI kar diya")
    out = boss(button=btn(to_owner(r)[0], "pay_no"))
    assert outstanding("gupta") == 12000 and not receipts()
    assert "nahi mila" in to_shop(out, "gupta")[0].text
    assert last_pay()["state"] == "rejected"
    late = boss(button=btn(to_owner(r)[0], "pay_ok"))      # stale yes after no
    assert outstanding("gupta") == 12000 and "purana" in late[0].text


def test_advance_for_zero_outstanding_is_allowed_but_flagged():
    r = say("verma", "1000 cash diya")
    t = to_owner(r)[0].text
    assert "koi baaki nahi tha" in t and "advance" in t
    out = boss(button=btn(to_owner(r)[0], "pay_ok"))
    assert outstanding("verma") == -1000
    assert "aapka Rs 1,000 jama hai" in to_shop(out, "verma")[0].text
    r = say("verma", "mera kitna baaki hai")
    assert "Rs 1,000 jama hai" in r[0].text


def test_payment_bigger_than_outstanding_goes_negative():
    r = say("jaiambe", "5 hazaar UPI kar diya")             # owes 4000
    assert "1,000 advance" in to_owner(r)[0].text
    out = boss(button=btn(to_owner(r)[0], "pay_ok"))
    assert outstanding("jaiambe") == -1000
    assert "aapka Rs 1,000 jama hai" in to_shop(out, "jaiambe")[0].text


def test_partial_payments_add_up():
    for amt in ("2000", "3000"):
        r = say("sharma", f"{amt} cash diya")
        boss(button=btn(to_owner(r)[0], "pay_ok"))
    assert outstanding("sharma") == 22500
    assert len(receipts()) == 2


def test_retailer_cannot_confirm_his_own_payment():
    r = say("gupta", "500 UPI kar diya")
    ok = btn(to_owner(r)[0], "pay_ok")
    r = say("gupta", button=ok)
    assert "sirf malik" in r[0].text
    assert outstanding("gupta") == 12000 and last_pay()["state"] == "pending"
    say("gupta", "haan")                       # a bare yes on the order line
    assert outstanding("gupta") == 12000


def test_staff_who_is_not_owner_cannot_confirm():
    r = say("gupta", "500 UPI kar diya")
    out = boss(button=btn(to_owner(r)[0], "pay_ok"), phone=MUNSHI)
    assert "sirf malik" in out[0].text and outstanding("gupta") == 12000


def test_outstanding_never_changes_without_owner_confirmation():
    say("gupta", "paise bhej diye")
    say("gupta", "500")
    say("gupta", "kal 2000 cash diya tha")
    say("gupta", "mera kitna baaki hai")
    boss("kisse kitna lena hai")
    boss("Gupta ka kitna baaki")
    boss("haan")                         # a bare yes with nothing asked
    assert outstanding("gupta") == 12000 and not receipts()


def test_bare_yes_on_owner_line_does_not_confirm_a_proactive_claim():
    say("gupta", "500 UPI kar diya")
    out = boss("haan")
    assert outstanding("gupta") == 12000, out[0].text


def test_tally_down_receipt_is_queued_then_retried_once():
    r = say("gupta", "500 UPI kar diya")
    asyncio.run(client.set_mode("off"))
    out = boss(button=btn(to_owner(r)[0], "pay_ok"))
    assert outstanding("gupta") == 11500
    assert "queue" in out[0].text and last_pay()["tally_status"] == "queued"
    asyncio.run(client.set_mode("ok"))
    row = db.one("SELECT id FROM tally_outbox WHERE kind = 'receipt'")
    for _ in range(2):                    # the retry loop may run twice
        res = asyncio.run(client.deliver(row["id"]))
        assert res["ok"]
    assert len(receipts()) == 1           # REMOTEID keeps it to one voucher
    assert outstanding("gupta") == 11500


def test_credit_limit_guard_uses_updated_outstanding():
    # Sharma owes 27,500 of 30,000: a 3,137 order cannot auto-bill
    say("sharma", "Parle-G das wala paanch peti")
    say("sharma", "haan")
    o = db.one("SELECT * FROM orders WHERE party_id = 'sharma' AND ref NOT LIKE "
               "'OC-SEED%' ORDER BY id DESC LIMIT 1")
    assert o["state"] == "needs_attention" and "credit" in o["attention"]
    service.cancel(o, "test")
    r = say("sharma", "5000 cash diya")
    boss(button=btn(to_owner(r)[0], "pay_ok"))
    say("sharma", "Parle-G das wala paanch peti")
    out = say("sharma", "haan")
    o = db.one("SELECT * FROM orders WHERE party_id = 'sharma' ORDER BY id DESC LIMIT 1")
    assert o["state"] == "billed", [x.text for x in out]


# ---------- owner line ----------

def test_owner_list_top_and_one_party():
    r = boss("kisse kitna lena hai")
    t = r[0].text
    assert t.index("Sharma") < t.index("Gupta") < t.index("Jai Ambe")
    assert "Verma" not in t and "43,500" in t
    r = boss("sabse zyada udhaar kiska")
    assert "Sharma" in r[0].text and "27,500" in r[0].text
    r = boss("Gupta ka kitna baaki")
    assert "Gupta" in r[0].text and "12,000" in r[0].text


def test_owner_day_summary_is_not_taken_by_udhaar():
    r = boss("aaj ka hisaab")
    assert r[0].text.startswith("Aaj")


def test_owner_direct_entry_reads_back_then_posts():
    r = boss("Gupta ne 3000 cash diye")
    assert "Rs 3,000" in r[0].text and "sahi" in r[0].text and "cash" in r[0].text
    assert outstanding("gupta") == 12000
    out = boss("haan")
    assert outstanding("gupta") == 9000
    assert "Rs 3,000 mil gaye, ab baaki Rs 9,000" in to_shop(out, "gupta")[0].text
    v = receipts()[0]
    assert v["amount"] == 3000 and v["party"] == "Gupta Kirana Store"


def test_owner_direct_entry_no_cancels():
    boss("Gupta ne 3000 cash diye")
    out = boss("nahi")
    assert outstanding("gupta") == 12000 and "kuch jama nahi" in out[0].text


def test_owner_entry_matching_a_claim_confirms_that_claim_not_a_second():
    say("gupta", "3000 UPI kar diya")
    boss("Gupta ne 3000 diye")
    boss("haan")
    assert outstanding("gupta") == 9000
    assert db.one("SELECT COUNT(*) n FROM payment")["n"] == 1


def test_owner_entry_without_amount_asks():
    r = boss("Gupta ne paise diye")
    assert "kitne mile" in r[0].text.lower()
    r = boss("do hazaar")
    assert "Rs 2,000" in r[0].text
    boss("haan")
    assert outstanding("gupta") == 10000


def test_bulk_reminder_dry_run_then_confirm():
    r = boss("sabko yaad dila do")
    t = r[0].text
    assert "Sharma" in t and "Gupta" in t and "Jai Ambe" in t and "Verma" not in t
    assert "Sabko bhej doon" in t
    assert not [x for x in r if x.line == "order"]          # nothing sent yet
    ok = btn(r[0], "remind_ok")
    out = boss(button=ok)
    sent = [x for x in out if x.line == "order"]
    assert {x.to for x in sent} == {"sharma", "gupta", "jaiambe"}
    assert all("baaki" in x.text and "demo-wholesale@upi (demo)" in x.text for x in sent)
    again = boss(button=ok)
    assert "pehle hi bhej" in again[0].text and not [x for x in again if x.line == "order"]
    r = boss("sabko yaad dila do")
    assert "aaj pehle hi" in r[0].text


def test_reminder_threshold_and_no():
    r = boss("10000 se upar walon ko yaad dila do")
    assert "Jai Ambe" not in r[0].text and "Gupta" in r[0].text
    out = boss("nahi")
    assert "nahi bheja" in out[0].text
    assert db.one("SELECT COUNT(*) n FROM udhaar_reminder")["n"] == 0


def test_reminder_respects_whatsapp_24h_window(monkeypatch):
    from app.channels import whatsapp
    monkeypatch.setattr(whatsapp, "enabled", lambda: True)
    whatsapp._ensure()
    db.run("INSERT INTO wa_contact(phone, name, last_in) VALUES(?,?,?)",
           "+910000000101", "Gupta", db.now())
    db.run("INSERT INTO wa_contact(phone, name, last_in) VALUES(?,?,?)",
           "+910000000102", "Sharma",
           (datetime.now() - timedelta(hours=30)).isoformat(timespec="seconds"))
    try:
        r = boss("sabko yaad dila do")
        t = r[0].text
        assert "window band" in t
        out = boss(button=btn(r[0], "remind_ok"))
        assert {x.to for x in out if x.line == "order"} == {"gupta"}
    finally:   # wa_contact outlives a db reset; leave no placeholder behind
        db.run("DELETE FROM wa_contact WHERE phone IN (?, ?)",
               "+910000000101", "+910000000102")


def test_stale_payment_button_after_reset_of_question():
    out = boss(button="pay_ok:999:50000")
    assert "nahi mila" in out[0].text


# ---------- Tally and the bill ----------

def test_receipt_xml_is_accepted_and_bad_ones_rejected():
    x = xml.receipt("Demo Wholesale Traders", "20261129", "R-1", "OC-RCPT-T1",
                    "Gupta Kirana Store", 500, "upi", "test")
    assert "<LEDGERNAME>Bank Account</LEDGERNAME>" in x
    ob = client.enqueue("receipt", 1, "OC-RCPT-T1", x)
    assert asyncio.run(client.deliver(ob))["ok"]
    cash = xml.receipt("Demo Wholesale Traders", "20261129", "R-2", "OC-RCPT-T2",
                       "Gupta Kirana Store", 500, "cash", "test")
    assert "<LEDGERNAME>Cash</LEDGERNAME>" in cash
    bad = cash.replace("<AMOUNT>-500.00</AMOUNT>", "<AMOUNT>-400.00</AMOUNT>")
    ob = client.enqueue("receipt", 2, "OC-RCPT-T2", bad)
    res = asyncio.run(client.deliver(ob))
    assert not res["ok"] and "do not match" in res["error"]
    unknown = cash.replace("Gupta Kirana Store", "Nobody Store")
    ob = client.enqueue("receipt", 3, "OC-RCPT-T3", unknown.replace("OC-RCPT-T2", "OC-RCPT-T3"))
    assert "does not exist" in asyncio.run(client.deliver(ob))["error"]
    with pytest.raises(ValueError):
        xml.receipt("C", "20261129", "R", "X", "P", 0, "cash", "")


def test_bill_carries_upi_qr_for_its_total():
    r = bill_one()
    copy = next(x for x in r if x.image)
    o = db.one("SELECT * FROM orders WHERE party_id = 'gupta' ORDER BY id DESC LIMIT 1")
    want = upi.uri(o["total"], o["bill_no"])
    assert invoice.LAST_QR["uri"] == want
    assert want.startswith("upi://pay?pa=demo-wholesale@upi&pn=Demo%20Wholesale%20Traders")
    assert f"&am={o['total']:.2f}&tn=Bill%20{o['bill_no']}&cu=INR" in want
    from PIL import Image
    img = Image.open(config.UPLOAD_DIR / copy.image).convert("RGB")
    box = invoice.LAST_QR["box"]
    drawn = img.crop(box)
    assert list(drawn.getdata()) == list(upi.image(want, scale=5).getdata())
    assert upi.vpa_label() == "demo-wholesale@upi (demo)"


def test_upi_vpa_from_env(monkeypatch):
    monkeypatch.setattr(config, "UPI_VPA", "shop@okbank")
    assert "pa=shop@okbank" in upi.uri(100, 7) and upi.vpa_label() == "shop@okbank"


# ---------- desk ----------

def test_desk_snapshot_and_endpoints():
    from fastapi.testclient import TestClient
    from app import main
    r = say("gupta", "500 UPI kar diya")
    with TestClient(main.app) as c:
        snap = c.get("/api/udhaar").json()
        assert snap["parties"][0]["id"] == "sharma"
        claim = snap["claims"][0]
        assert claim["state"] == "pending" and claim["amount"] == 500
        bad = c.post(f"/api/payments/{claim['id']}/confirm", json={"amount_paise": 1})
        assert bad.status_code == 409 and outstanding("gupta") == 12000
        ok = c.post(f"/api/payments/{claim['id']}/confirm", json={"amount_paise": 50000})
        assert ok.status_code == 200 and outstanding("gupta") == 11500
        again = c.post(f"/api/payments/{claim['id']}/confirm", json={"amount_paise": 50000})
        assert again.status_code == 409 and outstanding("gupta") == 11500
        vs = c.get("/api/tally/vouchers").json()
        assert any(v["kind"] == "Receipt" for v in vs)


def test_owner_hears_advance_in_owner_words():
    r = say("verma", "1000 cash diya")
    out = boss(button=btn(to_owner(r)[0], "pay_ok"))
    assert "Rs 1,000 advance jama" in to_owner(out)[0].text
    r = boss("Verma ka kitna baaki")
    assert "advance jama" in r[0].text and "aapka" not in r[0].text


def test_old_payment_button_does_not_wipe_a_purchase_question():
    r = say("gupta", "500 UPI kar diya")
    ok = btn(to_owner(r)[0], "pay_ok")
    boss("Aaj Maggi baarah wala paanch peti aayi, 1300 rupaye peti")
    assert state.last(OWNER).get("kind") == "purchase"
    boss(button=ok)
    assert state.last(OWNER).get("kind") == "purchase"
    out = boss("haan")
    assert "chadha diya" in out[0].text


def test_retry_loop_records_the_receipt_on_the_payment():
    from app import udhaar_api
    r = say("gupta", "500 UPI kar diya")
    asyncio.run(client.set_mode("off"))
    boss(button=btn(to_owner(r)[0], "pay_ok"))
    asyncio.run(client.set_mode("ok"))
    row = db.one("SELECT id FROM tally_outbox WHERE status = 'queued'")
    udhaar_api.payment_tally(asyncio.run(client.deliver(row["id"])))
    assert last_pay()["tally_status"] == "posted"


def test_amount_after_an_order_in_between_fills_the_asked_claim():
    say("gupta", "paise bhej diye")                  # asked how much
    say("gupta", "Parle-G bees wala ek peti")        # an order in between
    say("gupta", "haan")
    say("gupta", "700 UPI kar diya")
    assert db.one("SELECT COUNT(*) n FROM payment")["n"] == 1
    assert last_pay()["amount"] == 700 and last_pay()["state"] == "pending"


def test_a_fresh_claim_replaces_an_unanswered_duplicate_question():
    say("gupta", "500 UPI kar diya")
    say("gupta", "500 UPI kar diya")                 # asked: naya ya wahi?
    asked = last_pay()["id"]
    r = say("gupta", "800 cash diya")
    assert udhaar.get(asked)["state"] == "dropped"
    assert last_pay()["amount"] == 800 and to_owner(r)


# ---------- regressions from the critic pass ----------

@pytest.mark.parametrize("text", ["abhi 500 nahi diye, kal denge", "500 nahi bheje abhi",
                                  "jo 500 ka maal diya tha wahi phir bhej do",
                                  "kal 500 ka order diya tha abhi tak nahi aaya",
                                  "1500 ka bill ho gaya"])
def test_denials_goods_and_bills_are_not_claims(text):
    say("gupta", text)
    assert db.one("SELECT COUNT(*) n FROM payment")["n"] == 0


@pytest.mark.parametrize("text", ["haan dena hai", "jo baaki hai wo cancel kar do",
                                  "baaki ka kya hua"])
def test_open_order_reply_is_not_taken_as_a_balance_question(text):
    say("gupta", "Parle-G bees wala ek peti")
    r = say("gupta", text)
    assert not any("12,000" in x.text for x in r), r[0].text


def test_open_order_with_a_clear_balance_word_still_answers():
    say("gupta", "Parle-G bees wala ek peti")
    r = say("gupta", "mera hisaab batao")
    assert "12,000" in r[0].text
    assert service.open_order("gupta")["state"] == "awaiting_confirm"


def test_number_answering_an_order_question_is_not_the_asked_amount():
    say("gupta", "paise bhej diye")
    r = say("gupta", "Maggi teen packet")
    assert "kaunsa" in r[0].text.lower()
    say("gupta", "1")
    assert last_pay()["amount"] is None and last_pay()["state"] == "need_amount"


def test_two_marked_amounts_are_unclear():
    assert money.parse_amount("300 rs cash aur 200 rs upi diye") is None


@pytest.mark.parametrize("text,amount", [("teen hazaar do sau", 3200),
                                         ("ek hazaar do sau UPI kiya", 1200)])
def test_thousands_then_hundreds(text, amount):
    assert money.parse_amount(text) == amount


def test_new_claim_makes_old_read_back_need_its_button():
    boss("Gupta ne 500 diye")
    r = say("sharma", "2000 cash diye")
    assert "button dabaiye" in to_owner(r)[0].text
    boss("haan")
    assert outstanding("gupta") == 12000 and outstanding("sharma") == 27500


@pytest.mark.parametrize("text", ["Sharma se 2 peti return aaya",
                                  "Gupta ne order diya tha, bill bana do"])
def test_owner_goods_and_bill_talk_is_not_a_payment(text):
    boss(text)
    assert db.one("SELECT COUNT(*) n FROM payment")["n"] == 0
    assert state.last(OWNER).get("kind") not in ("pay", "pay_amount")


def test_desk_decision_closes_the_owner_question():
    from fastapi.testclient import TestClient
    from app import main
    r = say("gupta", "500 UPI kar diya")
    boss(button=btn(to_owner(r)[0], "pay_alt"))
    pid = last_pay()["id"]
    with TestClient(main.app) as c:
        assert c.post(f"/api/payments/{pid}/reject").status_code == 200
    out = boss("aaj ka hisaab")
    assert out[0].text.startswith("Aaj")
