import pytest

from app.nlu import answer, intent, owner
from app.nlu.seedcat import seed_catalog

CAT = seed_catalog()


@pytest.mark.parametrize("text", ["haan", "Haan, thik hai.", "ji", "theek hai", "sahi hai",
                                  "ok", "haan ji", "kar do", "bhej do", "हाँ", "जी",
                                  "ठीक है", "सही है", "haan bhaiya bhej do"])
def test_is_yes(text):
    assert intent.is_yes(text)


@pytest.mark.parametrize("text", ["haan Maggi 2 peti", "haan 2 peti", "nahi", "",
                                  "nahi, Maggi ek peti", "cancel", "kya"])
def test_not_yes(text):
    assert not intent.is_yes(text)


def test_is_no_and_correction():
    assert intent.is_no("nahi")
    assert intent.is_no("नहीं")
    assert not intent.is_no("nahi, Maggi ek peti")
    assert not intent.is_no("haan")


@pytest.mark.parametrize("text,val", [
    ("cancel", True), ("order cancel", True), ("rehne do", True), ("mat bhejo", True),
    ("bhaiya order cancel kar do", True), ("Tide wala cancel", False),
    ("rehne do baaki", False), ("Maggi cancel", False), ("haan", False),
])
def test_is_cancel(text, val):
    assert intent.is_cancel(text) is val


@pytest.mark.parametrize("text,kind", [
    ("Maggi 2 peti", "order"), ("namaste bhaiya", "greeting"), ("hello", "greeting"),
    ("Bhaiya kal wala order repeat kar do, bas Maggi 2 peti zyada", "repeat"),
    ("Same as last time. Tata namak 1 bora extra", "repeat"),
    ("Pichla hisab kitna hai? 5000 abhi phonepe kar raha hu", "balance"),
    ("kya haal hai", "other"), ("", "other"),
])
def test_classify(text, kind):
    assert intent.classify(text) == kind


MAGGI_OPTS = [
    {"item_id": "maggi-12pk", "spoken": "Maggi 12 wala family pack", "mrp": 168,
     "aliases": ["maggi 12 pack", "maggi family pack", "maggi bada", "maggi 12 wala"], "last": True},
    {"item_id": "maggi-70", "spoken": "Maggi single 15 wala", "mrp": 15,
     "aliases": ["maggi single", "maggi 15 wala", "maggi chhota", "maggi 70 gram"], "last": False},
    {"item_id": "maggi-4pk", "spoken": "Maggi chaar wala pack", "mrp": 58,
     "aliases": ["maggi 4 pack", "maggi chaar wala", "maggi 58 wala"], "last": False},
]


@pytest.mark.parametrize("text,idx", [
    ("pehla", 0), ("pehle wala", 0), ("first", 0), ("1", 0), ("doosra", 1), ("second", 1),
    ("teesra", 2), ("aakhri", 2), ("last", 2), ("15 wala", 1), ("pandrah wala", 1),
    ("12 wala", 0), ("family pack", 0), ("bada", 0), ("chhota", 1), ("single", 1),
    ("chaar wala", 2), ("4 pack", 2), ("58 wala", 2), ("wahi", 0), ("same", 0),
    ("pichhli baar wala", 0), ("कुछ भी", None), ("pata nahi", None),
])
def test_pick_option(text, idx):
    assert answer.pick_option(text, MAGGI_OPTS) == idx


def test_pick_option_old_new():
    opts = [{"item_id": "parleg-5-old", "spoken": "Parle-G 5 wala purana", "mrp": 5,
             "aliases": ["parle g purana"], "last": False},
            {"item_id": "parleg-5-new", "spoken": "Parle-G 5 wala naya", "mrp": 5,
             "aliases": ["parle g naya"], "last": False}]
    assert answer.pick_option("purana", opts) == 0
    assert answer.pick_option("naya wala", opts) == 1
    assert answer.pick_option("5 wala", opts) is None


def test_pick_option_distinct_word():
    opts = [{"item_id": "a", "spoken": "Good Day butter 5 wala", "mrp": 5, "aliases": [], "last": False},
            {"item_id": "b", "spoken": "Good Day kaju 10 wala", "mrp": 10, "aliases": [], "last": False}]
    assert answer.pick_option("kaju wala", opts) == 1
    assert answer.pick_option("", opts) is None
    assert answer.pick_option("pehla", []) is None


@pytest.mark.parametrize("text,kind", [
    ("1 bhej do", "available"), ("jitna hai bhej do", "available"), ("jo hai wo bhej do", "available"),
    ("haan doosra de do", "swap"), ("chaar wala de do", "swap"), ("badal do", "swap"),
    ("baad mein", "pending"), ("jab aaye tab", "pending"), ("rehne do baaki", "pending"),
    ("1 bhej do baaki baad mein", "pending"), ("hmm", None),
])
def test_pick_short(text, kind):
    assert answer.pick_short(text) == kind


# ------------------------------------------------------------ owner line
def O(text):
    return owner.parse_owner(text, CAT)


def test_owner_stock_in_with_rate():
    r = O("aaj Parle-G das wala ki 20 peti aayi, 380 rupaye peti")
    assert r["intent"] == "stock_in"
    l = r["lines"][0]
    assert (l["candidates"][0]["item_id"], l["qty"], l["unit"]) == ("parleg-10", 20, "peti")
    assert (l["rate"], l["rate_unit"]) == (380, "peti")


def test_owner_stock_in_simple():
    r = O("Maggi 12 wala 5 peti aaya")
    assert r["intent"] == "stock_in"
    l = r["lines"][0]
    assert (l["candidates"][0]["item_id"], l["qty"], l["rate"]) == ("maggi-12pk", 5, None)


def test_owner_maal_aaya_list_and_supplier():
    r = O("Ganesh agencies se maal aaya: Maggi 12 wala 10 peti rate 1300 per peti, Surf 1 kilo 5 peti")
    assert r["intent"] == "stock_in" and r["supplier_hint"] == "ganesh agencies"
    assert [l["family"] for l in r["lines"]] == ["maggi", "surf"]
    assert r["lines"][0]["rate"] == 1300 and r["lines"][0]["qty"] == 10


@pytest.mark.parametrize("text,fam", [("Maggi kitni bachi hai", "maggi"),
                                      ("Surf ka stock kitna hai", "surf")])
def test_owner_stock_query(text, fam):
    r = O(text)
    assert r["intent"] == "stock_query"
    assert r["lines"][0]["family"] == fam and r["lines"][0]["qty"] is None


def test_owner_count():
    r = O("Maggi 12 wala asal mein 14 peti hai")
    assert r["intent"] == "count"
    assert (r["lines"][0]["candidates"][0]["item_id"], r["lines"][0]["qty"]) == ("maggi-12pk", 14)
    r = O("gin liya, Parle 10 wala 3 peti hai")
    assert r["intent"] == "count" and r["lines"][0]["candidates"][0]["item_id"] == "parleg-10"


@pytest.mark.parametrize("text,kind", [
    ("kya khatam ho raha hai", "low_stock"), ("kya mangwana hai", "low_stock"),
    ("haan bana do", "approve"), ("bill bana do", "approve"), ("aaj ka hisaab", "summary"),
    ("aaj kitne order", "summary"), ("haan", "yes"), ("nahi", "no"), ("cancel", "cancel"),
    ("kal milte hain", "other"),
])
def test_owner_intents(text, kind):
    r = O(text)
    assert r["intent"] == kind
    assert set(r) == {"intent", "lines", "supplier_hint"}
