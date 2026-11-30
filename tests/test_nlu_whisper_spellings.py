"""How Whisper spells numbers and units in shop orders."""
import pytest

from app import catalog, db
from app.nlu import money, parse


@pytest.fixture(autouse=True)
def fresh():
    db.init(reset=True)
    catalog.reset()


def lines(text):
    return [(x["family"], x["qty"], x["unit"]) for x in parse.parse_order(text, catalog.items())]


@pytest.mark.parametrize("text,want", [
    ("monaco das wala tin peti", ("monaco", 3.0, "peti")),
    ("fortune soya saadhe tin peti", ("fortune", 3.5, "peti")),
    ("Pony do peti thums up", ("thumsup", 1.75, "peti")),
    ("Eclairs do hazaar", ("eclairs", 2.0, "jar")),
    ("coca cola saadhe saat sau MLA tin peti", ("coke", 3.0, "peti")),
])
def test_misheard_number_and_unit_words(text, want):
    assert lines(text)[0] == want


def test_eclairs_and_pulse_jars_together():
    assert lines("Eclairs do hazaar pulse ek hazaar") == [("eclairs", 2.0, "jar"), ("pulse", 1.0, "jar")]


def test_tin_after_a_number_is_still_a_unit():
    assert lines("2 tin dalda")[0][1:] == (2.0, "tin")


def test_hazaar_next_to_money_words_is_not_a_jar():
    assert all(u != "jar" for _, _, u in lines("eclairs do hazaar rupaye ka maal"))
    assert money.parse_amount("do hazaar cash diye") == 2000
