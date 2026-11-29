"""Enquiries before ordering: "Maggi ka rate kya hai", "Surf hai kya",
"Parle-G kitne ka hai", "coke 2 litre kab aayega". Pure functions, no DB.

split(text, catalog) -> list of clauses, each
  {"text": raw clause, "kind": "rate"|"stock"|"arrive"|None,
   "item_text": the clause without the enquiry words (for the parser),
   "names_item": bool}
A clause with kind None is an order clause. A clause that names no item and
asks nothing ("2 peti", "bhaiya") belongs to the enquiry next to it: numbers
said in an enquiry are never a quantity.
"""
import re

from .index import analyse
from .normalise import norm
from .numbers import tag
from .parse import parse_order

# STT and spelling variants mapped to one word before matching
CANON = {
    "kyaa": "kya", "kia": "kya", "kaa": "ka", "kee": "ki", "kay": "ka",
    "h": "hai", "he": "hai", "hain": "hai", "hai": "hai", "haai": "hai",
    "raet": "rate", "reat": "rate", "ret": "rate", "rait": "rate",
    "reit": "rate", "rates": "rate", "bhaav": "bhav", "bhao": "bhav",
    "bhaw": "bhav", "kitna": "kitne", "kitni": "kitne", "kitnaa": "kitne",
    "kitane": "kitne", "kitnay": "kitne", "aaega": "aayega", "ayega": "aayega",
    "aaegi": "aayega", "aayegi": "aayega", "ayegi": "aayega",
    "aaenge": "aayega", "aayenge": "aayega", "aega": "aayega",
    "milegi": "milega", "milenge": "milega", "keemat": "kimat",
    "qeemat": "kimat", "daam": "dam", "price": "rate", "mrp": "mrp",
}
RATE_RX = re.compile(
    r"\b(rate|bhav|dam|kimat|mrp|kitne (ka|ki|ke|mein|me|main|ko|rupaye|rupay|"
    r"rupee|rs|paise)|(ka|ki|ke) kitne|kya (lagega|lagta|lagegi|padega)|"
    r"kitne (lagega|lagta|padega))\b")
STOCK_RX = re.compile(
    r"\b(hai kya|kya hai .*\bstock|milega|mil (jayega|jaega|jaayega)|"
    r"available|stock (mein|me|hai)|(aaya|aayi|aaye) (kya|hai kya)|"
    r"kitne (hai|bacha|bachi|bache|pada|padi|pade)|bacha hai kya|"
    r"kya (milega|hai)$|milta|milti|milte)\b")
ARRIVE_RX = re.compile(r"\b(kab (aayega|tak|milega|aa|aane|ayega|aaye)|"
                       r"kab se milega)\b")
# money talk is the retailer's own balance, not an item enquiry
BALANCE_RX = re.compile(
    r"\b(hisab|hisaab|balance|outstanding|udhar|udhaar|baki kitne|baaki kitne|"
    r"kitne dena|payment|khata|khaata|bakaya|paise kitne|bill kitne)\b")
MARKER_WORDS = {"rupaye", "rupay", "rupee", "rs", "paise", "lagega",
                "lagta", "lagegi", "padega", "milta", "milti", "milte", "rate", "bhav", "dam", "kimat", "mrp", "kitne", "kya", "hai",
                "milega", "available", "stock", "kab", "aayega", "tak", "aa",
                "aane", "aaye", "aaya", "aayi", "bacha", "bachi", "bache",
                "batao", "bataiye", "bata", "do", "dijiye", "abhi", "aapke",
                "paas", "pass", "mil", "jayega", "jaega", "se", "ka", "ki",
                "ke", "mein", "me", "main", "ko", "pada", "padi", "bhaiya",
                "bhai", "ji", "sir"}
SPLIT_RX = re.compile(r"[,?.!;\n।]+|\s+(?:aur|and|phir|fir)\s+", re.I)


SHORT_ANSWER = {"jitna", "jitni", "jitne", "utna", "utni", "utne"}
ASK_RX = re.compile(r"\b(hai|h|he|hain)\s*\?")


def prep(text: str) -> str:
    """'Surf hai?' asks: the question mark is kept as a word before
    punctuation is stripped."""
    return ASK_RX.sub(" hai kya ", text or "")


def canon(text: str) -> str:
    return " ".join(CANON.get(w, w) for w in norm(text).split())


def kind_of(text: str) -> str | None:
    s = canon(prep(text))
    if not s or SHORT_ANSWER & set(s.split()):
        return None                       # "jitna milega utna bhej do"
    if ARRIVE_RX.search(s):
        return "arrive"
    if RATE_RX.search(s):
        return "rate"
    if STOCK_RX.search(s):
        return "stock"
    return None


def is_balance(text: str) -> bool:
    return bool(BALANCE_RX.search(canon(text)))


def item_text(text: str) -> str:
    """The clause without the enquiry words, for the item parser."""
    return " ".join(w for w in canon(prep(text)).split() if w not in MARKER_WORDS)


def unknown_words(text: str) -> list:
    """Words that may name an item the catalogue does not have."""
    an = analyse(tag(item_text(text).split()))
    return [w for w in an.content if len(w) >= 3]


def split(text: str, catalog: list) -> list:
    raw = [c.strip() for c in SPLIT_RX.split(prep(text)) if c and c.strip()]
    out = []
    for c in raw:
        k = kind_of(c)
        it = item_text(c) if k else c
        lines = [l for l in parse_order(it, catalog) if l.get("family")] if it else []
        out.append({"text": c, "kind": k, "item_text": it,
                    "names_item": bool(lines)})
    # a clause that names nothing and asks nothing goes with the enquiry
    # before it (or after it): "Maggi hai kya, 2 peti"
    for k, c in enumerate(out):
        if c["kind"] or c["names_item"] or not _bare(c["text"]):
            continue
        near = [out[j] for j in (k - 1, k + 1) if 0 <= j < len(out)
                and out[j]["kind"]]
        if near:
            c["kind"] = "absorbed"
    return out


def _bare(text: str) -> bool:
    """Only numbers, units and filler ("2 peti", "do daal dena"): may be
    absorbed by an enquiry. A cancel or repeat is never absorbed."""
    from .intent import REPEAT_RX, is_cancel
    from .normalise import COUNT_UNITS, SIZE_UNITS
    s = norm(text)
    if not s or REPEAT_RX.search(s) or is_cancel(text) or \
            {"cancel", "hatao", "hata"} & set(s.split()):
        return False
    an = analyse(tag(s.split()))
    return not an.content or all(w in {"daal", "dal", "dalna", "daalna", "bill",
                                       "ho", "agar", "bhi"} for w in an.content)


def has_enquiry(text: str) -> bool:
    return kind_of(text) is not None
