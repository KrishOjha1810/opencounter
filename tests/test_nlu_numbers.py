import pytest

from app.nlu.normalise import norm, norm_breaks
from app.nlu.numbers import parse_number, to_digits


@pytest.mark.parametrize("text,val", [
    ("12", 12), ("1.5", 1.5), ("ek", 1), ("do peti", 2), ("teen", 3),
    ("chaar", 4), ("char", 4), ("paanch", 5), ("das", 10), ("dus", 10),
    ("barah", 12), ("pandrah", 15), ("bees", 20), ("pachchis", 25),
    ("tees", 30), ("chalis", 40), ("pachaas", 50), ("assi", 80), ("sau", 100),
    ("ten", 10), ("twenty", 20), ("teen sau assi", 380), ("do sau", 200),
])
def test_number_words(text, val):
    assert parse_number(text) == val


@pytest.mark.parametrize("text,val", [
    ("aadha peti", 0.5), ("pauna", 0.75), ("sawa", 1.25), ("dedh peti", 1.5),
    ("paune do", 1.75), ("sawa do", 2.25), ("dhai", 2.5), ("paune teen", 2.75),
    ("saadhe teen", 3.5), ("sawa bora", 1.25), ("saadhe paanch", 5.5),
])
def test_fractions(text, val):
    assert parse_number(text) == pytest.approx(val)


def test_do_at_clause_end_is_give():
    assert to_digits(norm("bhej do").split()) == ["bhej", "do"]
    assert to_digits(norm("2 peti do").split()) == ["2", "peti", "do"]
    assert to_digits(norm("do peti").split()) == ["2", "peti"]


def test_ek_do_is_vague():
    assert parse_number("ek do peti") is None


def test_tin_is_three_before_unit_else_unit():
    assert to_digits(norm("maggi tin packet").split()) == ["maggi", "3", "packet"]
    assert to_digits(norm("fortune 5 tin").split()) == ["fortune", "5", "tin"]


def test_saath_only_sixty_before_unit():
    assert to_digits(norm("saath peti").split()) == ["60", "peti"]
    assert parse_number("saath") is None


def test_paintis_after_number_is_peti():
    assert to_digits(norm("do paintis").split()) == ["2", "peti"]
    assert parse_number("paintis") == 35


def test_norm_basic():
    assert norm("Parle-G 10/- wala, 2 PETI!") == "parle g 10 rs wala 2 peti"
    assert norm("5kg wala") == "5 kilo wala"
    assert norm("Thums Up 250ml") == "thums up 250 ml"
    assert norm("2 darjan") == "2 dozen"
    assert norm("1 case") == "1 peti"


@pytest.mark.parametrize("raw,fixed", [
    ("parle ji", "parle g"), ("parliament", "parle g"), ("paarle ji", "parle g"),
    ("megi", "maggi"), ("maigi", "maggi"), ("kolget", "colgate"), ("sarf", "surf"),
    ("thumbs up", "thums up"), ("haldi ram", "haldiram"), ("ashirwad", "aashirvaad"),
])
def test_brand_fixes(raw, fixed):
    assert norm(raw) == fixed


def test_devanagari():
    assert norm("हाँ") == "haan"
    assert norm("मैगी दो पेटी") == "maggi do peti"
    assert norm("पारले जी") == "parle g"
    assert norm("कोलगेट") == "colgate"
    assert norm("दर्जन") == "dozen"


def test_breaks_kept():
    assert norm_breaks("maggi 2 peti, surf 1 peti") == "maggi 2 peti | surf 1 peti"
