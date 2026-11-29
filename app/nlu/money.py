"""Money talk: amounts, payment modes and udhaar (credit) questions.

Pure functions, no DB. Used by app/orders/udhaar.py for both lines.

parse_amount(text): float or None. "paanch sau", "500", "5 hazaar",
    "dedh hazaar", "Rs 1,500", "2.5k"
amounts(text): every amount in the text, in order
parse_mode(text): "cash", "upi", "bank", "cheque" or None
is_claim(text): "paise bhej diye", "500 UPI kar diya", "kal 2000 cash diya
    tha" (past tense only; "kar raha hoon" is not a claim)
is_balance_q(text): "mera kitna baaki hai", "hisaab batao"
owner_query(text): "list", "top", "party" or None
owner_got(text): "Gupta ne 3000 cash diye"
is_remind(text): "sabko yaad dila do"
A message that names an item is an order, not money talk: callers check that.
"""
import re

from .normalise import COUNT_UNITS, SIZE_UNITS, norm
from .numbers import MULTIPLIERS, tag

_K = {"k": 1000, "hajar": 1000}

MODE_WORDS = {
    "upi": ("upi", "gpay", "googlepay", "google pay", "phonepe", "phone pe",
            "paytm", "bhim", "online", "qr", "scan"),
    "cash": ("cash", "nakad", "nagad", "naqad", "haath mein", "haath me",
             "kesh"),
    "cheque": ("cheque", "check", "chek", "chq"),
    "bank": ("neft", "rtgs", "imps", "bank", "transfer", "account mein",
             "khate mein"),
}

MONEY_WORDS = r"(paise|paisa|pese|paisay|rupaye|rupay|rupees|rupee|rs|payment|pement|" \
              r"upi|gpay|phonepe|phone pe|paytm|cash|nakad|nagad|online|transfer|" \
              r"cheque|neft|rtgs|imps|amount|bhugtan)"
# past tense only: the money already went
PAST = r"(bhej diye|bhej diya|bhej di|bheje|bheja|bhej chuka|bhej chuke|" \
       r"kar diya|kar diye|kar di|kar chuka|kar chuke|kiya hai|kiye hai|kiya tha|" \
       r"kiye the|kiya|kiye|de diye|de diya|de di|diye|diya|di thi|di hai|" \
       r"jama kar diya|jama kiya|jama kiye|jama kara|daal diye|daal diya|dal diye|" \
       r"dal diya|transfer kiya|transfer kar diya|mara|maar diya|ho gaya|ho gayi|" \
       r"chala gaya|chale gaye|paid|sent|done)"
CLAIM_RX = re.compile(rf"\b{MONEY_WORDS}\b.*\b{PAST}\b|\b{PAST}\b.*\b{MONEY_WORDS}\b")
FUTURE_RX = re.compile(r"\b(kar raha|kar rahi|kar rahe|karunga|karungi|karenge|"
                       r"bhejunga|bhejenge|bhej raha|dunga|denge|de dunga|"
                       r"kal dunga|baad mein|kab|kitna|kitne|chahiye)\b")

BAL_WORDS = r"(hisaab|hisab|hisaab kitab|udhaar|udhar|udhari|outstanding|balance|" \
            r"khata|khaata|bakaya|ledger|statement)"
BAL_RX = re.compile(rf"\b{BAL_WORDS}\b")
BAAKI_Q_RX = re.compile(r"\b(baaki|baki|dena|dene)\b.*\b(kitna|kitne|batao|bata do|"
                        r"bataiye)\b|\b(kitna|kitne)\b.*\b(baaki|baki|dena|dene)\b")
NOT_BAL_RX = re.compile(r"\b(baad|bhej do|bhejo|jab|aayega|aaye|rehne|cancel|hata|"
                        r"maal|order)\b")
# not a payment that happened: a denial, or talk about goods, orders or bills
NOT_CLAIM_RX = re.compile(r"\b(nahi|nahin|nhi|nai|mat|maal|order|samaan|saman|"
                          r"return|wapas|bhej do|de do|bhejo|bhejna|chahiye|phir se|"
                          r"dobara|bana do|banao)\b")
MONEY_RX = re.compile(rf"\b{MONEY_WORDS}\b")

OWNER_LIST_RX = re.compile(
    r"\b(kisse|kis se|kisase|kisko|kis ko|kiska|kis ka|kiske|kinse|kinka|sabka|"
    r"sab ka|sabse|sab se|sare|saare|sabhi)\b.*\b(lena|leni|baaki|baki|udhaar|udhar|"
    r"dena|outstanding|bakaya|paisa|paise)\b"
    r"|\b(udhaar|udhar|bakaya|outstanding)\b.*\b(list|suchi|sab|kiska|kiske|kitna)\b"
    r"|\b(lena|leni)\b.*\b(kitna|kitne|kisse|kis se|baaki)\b")
OWNER_TOP_RX = re.compile(r"\b(sabse zyada|sabse jyada|sab se zyada|sabse bada|"
                          r"top|sabse adhik)\b")
OWNER_GOT_RX = re.compile(
    r"\b(ne|se)\b.*\b(diye|diya|di|de diye|de diya|mile|mila|mili|jama|bheje|"
    r"bheja|bhej diye|kiye|kiya|kar diye|kar diya|aaye|aaya|chuka diye)\b")
REMIND_RX = re.compile(
    r"\b(yaad|yad|reminder|remind|takaza|tagada|tagaada)\b.*\b(dila|dilao|dilado|"
    r"dila do|bhejo|bhej do|kar do|karo|de do)\b"
    r"|\b(sabko|sab ko|sabhi ko|sab)\b.*\b(yaad|yad|reminder|remind|takaza|tagada)\b")


NUM_WORD = (r"\d+|ek|do|teen|tin|chaar|char|paanch|panch|pach|chhah|chhe|che|saat|sat|"
            r"aath|ath|nau|das|dedh|dhai|saadhe|sade|paune")


def _toks(text: str):
    s = norm(text)
    # "2.5k" and "5k": a trailing k is thousand
    s = re.sub(r"\b(\d+(?:\.\d+)?)\s*k\b", r"\1 hazaar", s)
    # speech often writes "sau" as "so" ("panch so bhej diye" is 500, not 5)
    s = re.sub(rf"\b({NUM_WORD})\s+(so|sou|saw|sow)\b", r"\1 sau", s)
    return tag(s.split())


def amounts(text: str) -> list:
    """Every amount spoken in the text, in order."""
    toks = _toks(text)
    out, i = [], 0
    last_end, last_thousands = -1, False
    while i < len(toks):
        t = toks[i]
        if t.num is None:
            i += 1
            continue
        v = t.num
        j = i + 1
        # "dedh hazaar", "saadhe teen hazaar": a fraction before a multiplier
        while j < len(toks) and toks[j].num is None and toks[j].text in MULTIPLIERS:
            v *= MULTIPLIERS[toks[j].text]
            j += 1
        # "dedh hazaar paanch sau": a smaller number right after adds on
        if j > i + 1 and j < len(toks) and toks[j].num is not None and \
                toks[j].num < MULTIPLIERS[toks[j - 1].text]:
            v += toks[j].num
            j += 1
        thousands = any(w in MULTIPLIERS and MULTIPLIERS[w] >= 1000
                        for w in t.raw + [x.text for x in toks[i + 1:j]])
        if out and last_end == i and last_thousands and v < 1000:
            out[-1] = round(out[-1] + v, 2)      # "teen hazaar" + "do sau"
            last_thousands = False
        else:
            out.append(round(v, 2))
            last_thousands = thousands
        last_end = j
        i = j
    return out


def parse_amount(text: str) -> float | None:
    """The one amount in the text. When there are several, the one next to
    rupaye/rs; if that is still unclear, None (ask, do not guess)."""
    found = amounts(text)
    found = [a for a in found if a > 0]
    if not found:
        return None
    if len(set(found)) == 1:
        return found[0]
    s = norm(text)
    marked = {float(a or b) for a, b in re.findall(
        r"\brs\s+(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s+(?:rupaye|rupay|rupees|rs)\b", s)}
    return marked.pop() if len(marked) == 1 else None


def parse_mode(text: str) -> str | None:
    s = " " + norm(text) + " "
    for mode, words in MODE_WORDS.items():
        if any(f" {w} " in s for w in words):
            return mode
    return None


def is_claim(text: str) -> bool:
    s = norm(text)
    if not s or NOT_CLAIM_RX.search(s):
        return False
    if FUTURE_RX.search(s) and not re.search(r"\b(diye|diya|kar diya|bhej diye|"
                                                       r"bhej diya|de diye)\b", s):
        return False
    if CLAIM_RX.search(s):
        return True
    # "paanch sau bhej diye": an amount and a sending verb, no unit word
    words = set(s.split())
    return (bool(re.search(rf"\b{PAST}\b", s)) and not words & (COUNT_UNITS | SIZE_UNITS)
            and "bill" not in words
            and any(a >= 50 for a in amounts(text)))


def is_balance_q(text: str) -> bool:
    s = norm(text)
    if not s:
        return False
    if BAL_RX.search(s):
        return True
    return bool(BAAKI_Q_RX.search(s)) and not NOT_BAL_RX.search(s)


def clear_balance_q(text: str) -> bool:
    """Unmistakable even mid-order: a balance word, or "mera kitna baaki"
    (not "baaki ka kya hua", which may be about the order)."""
    s = norm(text)
    return bool(BAL_RX.search(s)) or bool(
        re.search(r"\b(mera|mere|apna|hamara|humara)\b", s)
        and re.search(r"\b(kitna|kitne)\b", s)
        and re.search(r"\b(baaki|baki|dena|dene)\b", s))


def owner_query(text: str) -> str | None:
    s = norm(text)
    if not s or re.search(r"\baaj\b", s):        # "aaj ka hisaab" is the day's summary
        return None
    if OWNER_TOP_RX.search(s) and re.search(r"\b(udhaar|udhar|baaki|baki|bakaya|lena)\b", s):
        return "top"
    if OWNER_LIST_RX.search(s):
        return "list"
    if re.search(r"\b(ka|ke|ki)\b.*\b(kitna|kitne)\b.*\b(baaki|baki|lena|udhaar|udhar|bakaya)\b"
                 r"|\b(ka|ke|ki)\b.*\b(baaki|baki|udhaar|udhar|bakaya|hisaab|hisab)\b", s):
        return "party"
    return None


def owner_got(text: str) -> bool:
    s = norm(text)
    if not s or not OWNER_GOT_RX.search(s) or FUTURE_RX.search(s):
        return False
    if re.search(r"\b(maal|order|bill|samaan|saman|return|wapas|bana do|banao|nahi|"
                 r"nahin)\b", s) or set(s.split()) & (COUNT_UNITS | SIZE_UNITS):
        return False
    return any(a >= 10 for a in amounts(text)) or bool(MONEY_RX.search(s))


def is_remind(text: str) -> bool:
    return bool(REMIND_RX.search(norm(text)))
