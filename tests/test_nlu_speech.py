"""Real outputs of the speech model on the eval clips (random commas,
misheard brand words), plus reviewer fixes: compound numbers, removal lines,
X nahi Y swaps and pick_short on a plain yes."""
import pytest

from app.nlu import answer, owner
from app.nlu.numbers import parse_number
from app.nlu.parse import parse_order
from app.nlu.seedcat import seed_catalog

CAT = seed_catalog()


def P(text):
    return parse_order(text, CAT)


def top(line):
    return line["candidates"][0]["item_id"] if line["candidates"] else None


def sure(line):
    c = line["candidates"]
    return bool(c) and c[0]["score"] >= 85 and (len(c) < 2 or c[0]["score"] - c[1]["score"] >= 10)


def by_family(lines):
    return {l["family"]: l for l in lines if l["family"]}


# (heard text, [(family, item or None, qty, unit)])
CASES = [
    ("Bhaiya, Parle-G, das vaala do peti bhej do.", [("parleg", "parleg-10", 2, "peti")]),
    ("Bhaiya, paarleji, das vaala do peti bhej do.", [("parleg", "parleg-10", 2, "peti")]),
    ("Colgate, bees vaala do darjan, lakshy, balaabi, tin darjan.",
     [("colgate", "colgate-20", 2, "dozen"), ("lux", "lux-pink", 3, "dozen")]),
    ("Sirph Excel ek kilo do peti aur tata namak ek bora.",
     [("surf", "surf-1kg", 2, "peti"), ("tatasalt", "tatasalt-1kg", 1, "bora")]),
    ("Dedh peti, Maggi, baarahvaala.", [("maggi", "maggi-12pk", 1.5, "peti")]),
    ("Dedh peti Maggi baarahvaala.", [("maggi", "maggi-12pk", 1.5, "peti")]),
    ("Print plus ek rupe vaala das ladi.", [("clinicplus", "clinicplus-1", 10, "ladi")]),
    ("Printed plus ek rupe vaala das ladi.", [("clinicplus", "clinicplus-1", 10, "ladi")]),
    ("Colgate bis vaala do darjan lakshy, galaabi tin darjan.",
     [("colgate", "colgate-20", 2, "dozen"), ("lux", "lux-pink", 3, "dozen")]),
    ("Colgate bees vaala do darjan, laks, gulabi, tin darjan.",
     [("colgate", "colgate-20", 2, "dozen"), ("lux", "lux-pink", 3, "dozen")]),
    ("Corcure paanch vaala, do ladi lace, nila das vaala, ek ladi.",
     [("kurkure", "kurkure-5", 2, "ladi"), ("lays", "lays-blue-10", 1, "ladi")]),
    ("Kurkure paanch vaala, do ladi lace, nila das vaala, ek ladi.",
     [("kurkure", "kurkure-5", 2, "ladi"), ("lays", "lays-blue-10", 1, "ladi")]),
    ("Thumse up ek peti aur bisleriy ek liter paanch peti.",
     [("thumsup", "thumsup-250", 1, "peti"), ("bisleri", "bisleri-1l", 5, "peti")]),
    ("Thums up ek peti, aur bijeri ek liter, paanch peti.",
     [("thumsup", "thumsup-250", 1, "peti"), ("bisleri", "bisleri-1l", 5, "peti")]),
    ("Dhai, peti, Parle, G, bis vaala.", [("parleg", "parleg-20", 2.5, "peti")]),
    ("Dhai, peti, paarule, bis vaala.", [("parleg", "parleg-20", 2.5, "peti")]),
    ("Chini do bora aur aashirvaad aata das kilo paanch karta.",
     [("sugar", "sugar-kg", 2, "bora"), ("aashirvaad", "aashirvaad-10", 5, "katta")]),
    ("Chini, do, bora, aur aashirvaad atta das kilo paanch katta.",
     [("sugar", "sugar-kg", 2, "bora"), ("aashirvaad", "aashirvaad-10", 5, "katta")]),
    ("Bhaiya, Maggi tin packet aur parliament das vaala do paintis bhej do.",
     [("maggi", None, 3, "packet"), ("parleg", "parleg-10", 2, "peti")]),
    ("Gupta ji do peti paarle ji das vaala dedh peti maigi",
     [("parleg", "parleg-10", 2, "peti"), ("maggi", None, 1.5, "peti")]),
]


@pytest.mark.parametrize("heard,want", CASES, ids=[c[0][:40] for c in CASES])
def test_speech_outputs(heard, want):
    got = by_family(P(heard))
    assert set(got) == {w[0] for w in want}, P(heard)
    for fam, item, qty, unit in want:
        l = got[fam]
        assert (l["qty"], l["unit"]) == (qty, unit), l
        if item:
            assert top(l) == item and sure(l), l


@pytest.mark.parametrize("heard", ["Vim baar das vaala do box rinsa, Punjab, darjan.",
                                   "Vim baar das vaala do woks, rinsa, bunacha, darjan.",
                                   "Vim bar das vaala do woks, rinsa, bunchaar, darjan."])
def test_rin_not_given_a_confident_wrong_qty(heard):
    got = by_family(P(heard))
    v = got["vim"]
    assert (top(v), v["qty"], v["unit"]) == ("vim-bar-10", 2, "box")
    r = got["rin"]
    assert top(r) == "rin-bar"
    assert r["qty"] in (None, 4)
    if r["qty"] is None:
        assert not sure(r)          # flagged, never a confident wrong line


def test_unknown_word_stuck_to_item_lowers_confidence():
    l = by_family(P("lux, xyzab, 3 dozen"))["lux"]
    assert l["qty"] == 3 and not sure(l)


def test_unknown_item_with_own_qty_stays_separate():
    lines = P("maggi, frooti 1 crate")
    assert [(l["family"], l["qty"]) for l in lines] == [("maggi", None), (None, 1)]


def test_commas_inside_one_item_do_not_split():
    assert len(P("Maggi, 12 wala, 2 peti")) == 1
    assert len(P("2 peti, Surf, 1 kilo")) == 1


def test_commas_between_items_still_split():
    lines = P("Maggi 2 peti, Surf 1 peti")
    assert [(l["family"], l["qty"]) for l in lines] == [("maggi", 2), ("surf", 1)]


def test_misheard_unit_only_after_number():
    assert P("aashirvaad 5 karta")[0]["unit"] == "katta"
    assert P("vim 2 woks")[0]["unit"] == "box"


# ------------------------------------------------------------ compound numbers
@pytest.mark.parametrize("text,val", [
    ("ek hazaar teen sau", 1300), ("1 hazaar 300", 1300), ("teen sau assi", 380),
    ("do lakh pachas hazaar", 250000), ("ek hazaar teen sau pachas", 1350),
    ("paanch hazaar", 5000),
])
def test_compound_numbers(text, val):
    assert parse_number(text) == val


def test_owner_rate_in_words():
    r = owner.parse_owner("Aaj Maggi baarah wala paanch peti aayi, ek hazaar teen sau rupaye peti", CAT)
    assert r["intent"] == "stock_in"
    l = r["lines"][0]
    assert (top(l), l["qty"], l["unit"], l["rate"], l["rate_unit"]) == ("maggi-12pk", 5, "peti", 1300, "peti")


# ------------------------------------------------------------ removal lines
@pytest.mark.parametrize("text,fam", [("Maggi nahi chahiye", "maggi"), ("Maggi hata do", "maggi"),
                                      ("Maggi cancel", "maggi"), ("Surf mat bhejna", "surf")])
def test_removal_on_its_own(text, fam):
    lines = P(text)
    assert len(lines) == 1
    l = lines[0]
    assert l["remove"] is True and l["family"] == fam
    assert l["qty"] is None and l["unit"] is None
    assert l["candidates"] and set(l["attrs"]) == {"mrp", "batch", "pack"}


def test_x_nahi_y_swap():
    lines = P("Parle-G nahi Monaco do peti")
    mon = [l for l in lines if l["family"] == "monaco"]
    rem = [l for l in lines if l.get("remove")]
    assert len(lines) == 2
    assert (top(mon[0]), mon[0]["qty"], mon[0]["unit"]) == ("monaco-10", 2, "peti")
    assert rem[0]["family"] == "parleg" and rem[0]["qty"] is None


def test_x_qty_nahi_y_takes_qty():
    lines = P("Parle-G 2 peti nahi Monaco")
    mon = [l for l in lines if l["family"] == "monaco"][0]
    assert (mon["qty"], mon["unit"]) == (2, "peti")
    assert [l["family"] for l in lines if l.get("remove")] == ["parleg"]


def test_no_item_correction_is_not_removal():
    lines = P("do peti nahi ek peti")
    assert not any(l.get("remove") for l in lines)
    assert lines[0]["qty"] == 1


def test_earlier_line_in_same_message_is_deleted_not_marked():
    assert P("Maggi 2 peti, Maggi cancel") == []
    lines = P("Surf 2 peti nahi 1 peti")
    assert len(lines) == 1 and "remove" not in lines[0]


def test_unknown_item_cancel_gives_nothing():
    assert P("Tide wala cancel") == []


def test_ordinary_lines_have_no_remove_key():
    assert all("remove" not in l for l in P("Maggi 2 peti, Surf 1 peti"))


# ------------------------------------------------------------ pick_short
@pytest.mark.parametrize("text,kind", [
    ("haan", "available"), ("haan bhej do", "available"), ("theek hai", "available"),
    ("ok", "available"), ("Maggi bhej do", None), ("surf 1 peti de do", None),
    ("haan doosra de do", "swap"), ("baad mein", "pending"),
])
def test_pick_short_yes_and_items(text, kind):
    assert answer.pick_short(text, CAT) == kind
