"""What the owner and the retailer say about operations: pure functions
over text (no writes). Purchase orders, dispatch, returns, expiry dates,
and which party or supplier a message names."""
import calendar
import re
from datetime import date

from ..nlu.normalise import norm

# ---------- intents ----------

PO_RX = re.compile(r"\b(order|po|purchase order|parchi|indent)\b")
PO_VERB_RX = re.compile(r"\b(bana|banao|banado|banaiye|bana do|taiyar|tayyar|ready|"
                        r"likh|likho|bhejna|bhejni)\b")
DISPATCH_RX = re.compile(r"\b(maal|saman|samaan|order|gaadi|delivery)\b.*\b(nikal|nikla|nikli|"
                         r"nikal gaya|nikal gayi|chala gaya|chal diya|bhej diya|ravana|"
                         r"dispatch|load ho gaya)\b|\bdispatch\b|\bmaal nikla\b")
DELIVERED_RX = re.compile(r"\b(pahunch|pahuch|pohoch|deliver ho|delivered|mil gaya|de diya|"
                          r"de aaya|de aaye)\b")
PACK_RX = re.compile(r"\b(packing|pick list|picking|godown list|packing list)\b"
                     r"|\bpack (karna|karni|karne|kar|hoga|hona|kiya|ho)\b"
                     r"|\bkya (kya )?(pack|bhejna|nikalna|jaana|jana)\b")
ETA_RX = re.compile(r"\b(kab|kitni der|kitna time|kahan hai|kaha hai|kidhar hai|abhi tak|"
                    r"status)\b.*\b(aayega|aayegi|ayega|aaega|aaenge|aayenge|pahunchega|"
                    r"milega|aaya nahi|nahi aaya|nahi aayi|maal|order|delivery)\b"
                    r"|\b(maal|order|delivery)\b.*\b(kab|kahan|kidhar)\b"
                    r"|\b(nahi aaya|nahi aayi|nahi pahuncha|abhi tak nahi)\b")
DAMAGE_RX = re.compile(r"\b(phat|phate|phata|phati|fat|fate|fata|toota|tuta|toote|tute|tooti|"
                       r"kharab|kharaab|damage|damaged|leak|leakage|sada|sade|gila|"
                       r"geela|bhiga|expire ho|expired|date nikal)\w*")
RETURN_RX = re.compile(r"\b(wapas|vapas|wapis|vapis|return|lauta|lautana|lautani)\w*")
EXPIRY_KEY_RX = re.compile(r"\b(expiry|expire|expires|expired|exp|ex date|best before|"
                           r"use before|use by|tak chalega|tak chalegi|tak ki date|"
                           r"tak ka maal|tareekh tak)\b")
EXPIRY_QUERY_RX = re.compile(r"\b(kya|kaun|kaunsa|konsa|kitna|kitni|list|batao|bataiye|"
                             r"dikhao|wala|wali|hone|jaldi)\b")
RETURNS_LIST_RX = re.compile(r"\b(wapsi|returns|return list|kya wapas|kitna wapas|kharab maal)\b")
REMOVE_RX = re.compile(r"\b(hata|hatao|hata do|nikal do|nikalo|cancel|remove|mat|chhod do|"
                       r"chhodo|nahi chahiye|kaat do|kaato)\b")


def s_of(text: str) -> str:
    return norm(text or "")


def wants_po(text: str) -> bool:
    s = s_of(text)
    if "bill" in s or "hisab" in s or "hisaab" in s:
        return False
    if re.search(r"\b(po|purchase order|indent)\b", s):
        return True
    return bool(PO_RX.search(s) and PO_VERB_RX.search(s)) or bool(
        re.search(r"\b(supplier|company) (ko|ka|ke liye) (order|maal)\b", s))


def wants_dispatch(text: str) -> bool:
    s = s_of(text)
    return bool(DISPATCH_RX.search(s)) and not ETA_RX.search(s) and "kab" not in s.split()


def wants_delivered(text: str) -> bool:
    s = s_of(text)
    return bool(re.search(r"\b(maal|saman|samaan|order|delivery)\b", s)) and bool(
        DELIVERED_RX.search(s)) and "kab" not in s.split()


def wants_packing(text: str) -> bool:
    return bool(PACK_RX.search(s_of(text)))


def wants_eta(text: str) -> bool:
    s = s_of(text)
    if re.search(r"\b(bill|bil|invoice|parchi|parcha|hisab|hisaab|balance|udhaar|udhar)\b", s):
        return False
    return bool(ETA_RX.search(s))


def wants_return(text: str) -> str | None:
    """'damaged' or 'return' when the retailer asks to send goods back."""
    s = s_of(text)
    if DAMAGE_RX.search(s):
        return "damaged"
    if RETURN_RX.search(s):
        return "return"
    return None


def wants_expiry_list(text: str) -> bool:
    s = s_of(text)
    if not EXPIRY_KEY_RX.search(s):
        return False
    return bool(EXPIRY_QUERY_RX.search(s)) and parse_expiry(text) in (None, {"kind": "vague"}) \
        and not re.search(r"\b(baad|mahine|mahina|saal)\b", s)


def wants_returns_list(text: str) -> bool:
    return bool(RETURNS_LIST_RX.search(s_of(text)))


def wants_remove(text: str) -> bool:
    return bool(REMOVE_RX.search(s_of(text)))


def bill_number(text: str) -> int | None:
    """A 4 digit bill number said in the message ('bill 1013')."""
    m = re.search(r"\b(1\d{3})\b", s_of(text))
    return int(m.group(1)) if m else None


def says_last(text: str) -> bool:
    return bool(re.search(r"\b(pichhla|pichla|pichhle|pichle|last|aakhri|kal wala|"
                          r"latest|naya wala|abhi wala)\b", s_of(text)))


# ---------- who is named ----------

GENERIC = {"shree", "shri", "sri", "jai", "new", "the", "general", "store",
           "kirana", "traders", "agencies", "enterprises", "ji"}


def name_keys(display: str, ident: str, extra=()) -> list:
    words = [w for w in norm(display).split() if w]
    keys = {ident.lower()}
    if words:
        keys.add(" ".join(words[:2]))
    keys |= {w for w in words if w not in GENERIC and len(w) >= 3}
    keys |= set(extra)
    return sorted(keys, key=len, reverse=True)


def named(text: str, rows: list) -> list:
    """rows: [(id, display, extra_keys)]. Ids whose name appears in text."""
    s = " " + s_of(text) + " "
    hits = []
    for ident, display, extra in rows:
        for k in name_keys(display, ident, extra):
            if k and f" {k} " in s:
                hits.append(ident)
                break
    return hits


SUPPLIER_WORDS = {"ganesh": ["nestle", "nestl", "maggi wale"],
                  "mahalaxmi": ["parle", "mahalakshmi"],
                  "omsai": ["hul", "unilever", "hindustan unilever", "om sai"],
                  "coolcorp": ["coca cola", "coke", "cool", "coca"]}


# ---------- expiry dates ----------

MONTHS = {}
for _n, _words in enumerate([
        "jan january janvari janwari janavari", "feb february farvari farwari febuary",
        "mar march maarch", "apr april aprail aprel", "may mai", "jun june joon jun",
        "jul july julai", "aug august agast agust", "sep sept september sitambar sitamber",
        "oct october aktubar aktoobar", "nov november navambar navamber",
        "dec december disambar disamber"], start=1):
    for _w in _words.split():
        MONTHS[_w] = _n
VAGUE_RX = re.compile(r"\b(mahine|mahina|mahino|month|months|saal|year|years|hafte|hafta|"
                      r"week|weeks|din|days|baad|agle|agla|aglaa|jaldi|thode|kuch)\b")


def _year(y: str, today: date):
    n = int(y)
    if n < 100:
        n += 2000
    return n if today.year - 1 <= n <= today.year + 10 else None


def _end_of_month(y: int, m: int) -> str:
    return date(y, m, calendar.monthrange(y, m)[1]).isoformat()


def parse_expiry(text: str, today: date | None = None):
    """{'kind': 'date', 'date': 'YYYY-MM-DD', 'spoken': 'March 2027'},
    {'kind': 'vague'} when an expiry is meant but no exact date can be made
    ("3 mahine baad", "March" with no year), or None when nothing is said.
    A month and year mean the end of that month, the way packs print it."""
    today = today or date.today()
    raw = (text or "").lower()
    s = s_of(text)
    m = re.search(r"\b(\d{1,2})[/\-. ](\d{1,2})[/\-. ](\d{2,4})\b", raw)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), _year(m.group(3), today)
        if y and 1 <= mo <= 12:
            try:
                dt = date(y, mo, d)
                return {"kind": "date", "date": dt.isoformat(),
                        "spoken": f"{d} {calendar.month_name[mo]} {y}"}
            except ValueError:
                return {"kind": "vague"}
    m = re.search(r"\b(20\d{2})[/\-.](\d{1,2})\b", raw)
    if m:
        y, mo = _year(m.group(1), today), int(m.group(2))
        if y and 1 <= mo <= 12:
            return {"kind": "date", "date": _end_of_month(y, mo),
                    "spoken": f"{calendar.month_name[mo]} {y}"}
    m = re.search(r"\b(\d{1,2})[/\-.](\d{2}|\d{4})\b", raw)
    if m and EXPIRY_KEY_RX.search(s):
        mo, y = int(m.group(1)), _year(m.group(2), today)
        if y and 1 <= mo <= 12:
            return {"kind": "date", "date": _end_of_month(y, mo),
                    "spoken": f"{calendar.month_name[mo]} {y}"}
    words = s.split()
    for i, w in enumerate(words):
        mo = MONTHS.get(w)
        if not mo or (w in ("may", "mai") and not EXPIRY_KEY_RX.search(s)):
            continue
        day = None
        if i and words[i - 1].isdigit() and 1 <= int(words[i - 1]) <= 31:
            day = int(words[i - 1])
        y = None
        if i + 1 < len(words) and words[i + 1].isdigit():
            y = _year(words[i + 1], today)
        if not y:
            return {"kind": "vague"}
        if day:
            try:
                return {"kind": "date", "date": date(y, mo, day).isoformat(),
                        "spoken": f"{day} {calendar.month_name[mo]} {y}"}
            except ValueError:
                return {"kind": "vague"}
        return {"kind": "date", "date": _end_of_month(y, mo),
                "spoken": f"{calendar.month_name[mo]} {y}"}
    if EXPIRY_KEY_RX.search(s):
        return {"kind": "vague"}
    if VAGUE_RX.search(s) and re.search(r"\b(baad|tak|mein)\b", s) and \
            re.search(r"\b(mahine|mahina|saal|hafte|din)\b", s):
        return {"kind": "vague"}
    return None


def split_expiry(text: str) -> tuple:
    """('Maggi 12 wala 5 peti aayi', 'expiry March 2027'): the clause that
    carries the expiry, cut out so the rest parses as it always did."""
    parts = re.split(r"(,|;|\baur\b|\band\b)", text or "")
    keep, exp = [], []
    for p in parts:
        if EXPIRY_KEY_RX.search(s_of(p)):
            exp.append(p)
        else:
            keep.append(p)
    rest = "".join(keep).strip(" ,;")
    rest = re.sub(r"\s*(,|;|\baur\b|\band\b)\s*$", "", rest).strip()
    return rest, " ".join(x.strip() for x in exp).strip()


def month_hi(iso: str) -> str:
    """'2027-03-31' as 'मार्च दो हज़ार सत्ताईस' for the voice."""
    from ..speech import say
    names = ["", "जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई",
             "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]
    y, m, _ = iso.split("-")
    return f"{names[int(m)]} {say.num_hi(int(y))}"


def month_ro(iso: str) -> str:
    y, m, _ = iso.split("-")
    return f"{calendar.month_name[int(m)]} {y}"
