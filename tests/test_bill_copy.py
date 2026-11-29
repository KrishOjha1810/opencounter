"""The retailer gets the bill itself, and can ask for it again."""
import asyncio

import pytest

from app import catalog, config, db
from app.bills import invoice
from app.orders import owner, service
from app.tally import client


@pytest.fixture(autouse=True)
def fresh():
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    asyncio.run(client.reset())
    yield


def say(pid, text=None, button=None):
    return asyncio.run(service.on_message(pid, text or "", button))


def billed(pid="gupta"):
    say(pid, "Maggi teen packet aur Parle-G das wala do peti")
    say(pid, "pehla")
    return say(pid, "haan theek hai")


def test_bill_reply_carries_the_invoice_picture_and_pdf():
    r = billed()
    copy = [x for x in r if x.image]
    assert len(copy) == 1
    c = copy[0]
    assert c.text.startswith("Aapka bill") and "1,693" in c.text
    assert (config.UPLOAD_DIR / c.image).read_bytes()[:4] == b"\x89PNG"
    assert (config.UPLOAD_DIR / c.document).read_bytes()[:5] == b"%PDF-"
    assert c.to == "gupta" and c.order_id


@pytest.mark.parametrize("text", ["Bill kahaan hai?", "bhaiya bill bhej do",
                                  "bill nahi aaya", "parchi bhejo",
                                  "invoice ki copy chahiye"])
def test_asking_for_the_bill_sends_the_last_one_again(text):
    billed()
    r = say("gupta", text)
    assert len(r) == 1 and r[0].image and r[0].text.startswith("Yeh raha aapka bill")


def test_asking_for_a_bill_with_none_made_says_so():
    db.run("UPDATE orders SET state = 'cancelled' WHERE party_id = 'verma'")
    r = say("verma", "bill bhejo")
    assert not r[0].image and "koi bill nahi" in r[0].text


def test_an_order_mentioning_bill_is_still_an_order():
    r = say("gupta", "Maggi do peti")
    assert not any(x.image for x in r)


def test_amount_in_words_is_indian():
    assert invoice.words(1693) == "One thousand six hundred ninety-three"
    assert invoice.words(100000) == "One lakh"
    assert invoice.words(12500000) == "One crore twenty-five lakh"
