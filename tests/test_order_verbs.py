"""Order words a shop actually uses: "book Maggi", "Maggi likh lo",
"order lagao Maggi" all mean an order; after a read-back, "book kar do"
and "order laga do" mean yes."""
import asyncio

import pytest

from app import catalog, db
from app.nlu import intent, parse
from app.nlu.seedcat import seed_catalog
from app.orders import owner, service
from app.tally import client

ORDERS = ["book Maggi", "Maggi book kar do", "Maggi likh lo", "Maggi daal do",
          "Maggi chahiye", "Maggi bhijwa do", "order lagao Maggi",
          "मैगी बुक कर दो", "Maggi ka order laga do", "book kar do Maggi"]


@pytest.mark.parametrize("text", ORDERS)
def test_order_verbs_name_the_item(text):
    cat = seed_catalog()
    assert intent.classify(text, cat) == "order"
    lines = parse.parse_order(text, cat)
    assert [l["family"] for l in lines] == ["maggi"]


def test_quantity_survives_the_verb():
    lines = parse.parse_order("Maggi 12 wala 3 packet book kar do", seed_catalog())
    assert len(lines) == 1
    assert lines[0]["qty"] == 3 and lines[0]["unit"] == "packet"
    assert lines[0]["candidates"][0]["item_id"] == "maggi-12pk"


@pytest.mark.parametrize("text", ["book kar do", "haan book kar do",
                                  "order book kar do", "likh lo", "order laga do",
                                  "pakka karo", "haan order lagao"])
def test_booking_words_after_readback_are_yes(text):
    assert intent.is_yes(text)


@pytest.mark.parametrize("text", ["Maggi book kar do", "do peti book kar do",
                                  "book kar do?"])
def test_booking_words_with_an_item_or_a_question_are_not_yes(text):
    assert not intent.is_yes(text)


@pytest.fixture
def fresh():
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    asyncio.run(client.reset())
    yield


def say(pid, text):
    return asyncio.run(service.on_message(pid, text, None))


@pytest.mark.parametrize("text", ["book Maggi", "Maggi likh lo",
                                  "order lagao Maggi", "Maggi bhijwa do"])
def test_flow_asks_which_maggi(fresh, text):
    r = say("gupta", text)
    assert "kaunsa" in r[0].text.lower()
    assert r[0].buttons and r[0].buttons[0]["id"].startswith("opt:")


def test_book_kar_do_bills_after_readback(fresh):
    say("gupta", "Maggi 12 wala 3 packet")
    r = say("gupta", "haan book kar do")
    assert any("Bill ban gaya" in x.text for x in r), [x.text for x in r]
