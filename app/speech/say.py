"""Build what the bot says: a Roman line for the screen and a Devanagari
line for the Hindi voice, from the same facts."""
from ..seed import data

ONES = ("शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह "
        "पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस "
        "छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस "
        "छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस "
        "पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन "
        "चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ "
        "पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर "
        "चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी "
        "तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानबे "
        "बानबे तिरानबे चौरानबे पंचानबे छियानबे सत्तानबे अट्ठानबे "
        "निन्यानबे").split()


def num_hi(n: float) -> str:
    """Hindi words for a number, with the trader's fractions."""
    if n != int(n):
        whole, frac = int(n), round(n - int(n), 2)
        if whole == 1 and frac == 0.5:
            return "डेढ़"
        if whole == 2 and frac == 0.5:
            return "ढाई"
        if whole == 0 and frac == 0.5:
            return "आधा"
        if frac == 0.5:
            return "साढ़े " + num_hi(whole)
        if frac == 0.25:
            return "सवा " + num_hi(whole)
        if frac == 0.75:
            return "पौने " + num_hi(whole + 1)
        return num_hi(whole) + " दशमलव " + num_hi(int(round(frac * 100)))
    n = int(n)
    if n < 100:
        return ONES[n]
    parts = []
    for size, word in ((10000000, "करोड़"), (100000, "लाख"), (1000, "हज़ार"),
                       (100, "सौ")):
        if n >= size:
            parts.append(f"{num_hi(n // size)} {word}")
            n %= size
    if n:
        parts.append(ONES[n])
    return " ".join(parts)


def money_hi(x: float) -> str:
    """Rupees the way a shop says them: whole rupees, and 1,255 as
    "barah sau pachpan" rather than "ek hazaar do sau pachpan"."""
    n = int(round(x or 0))
    if n < 0:
        return "माइनस " + money_hi(-n)
    if 1100 <= n < 10000 and (n // 100) % 10:
        rest = n % 100
        return f"{num_hi(n // 100)} सौ" + (f" {ONES[rest]}" if rest else "")
    return num_hi(n)


def num_ro(n: float) -> str:
    if n != int(n):
        whole, frac = int(n), round(n - int(n), 2)
        if (whole, frac) == (1, 0.5):
            return "dedh"
        if (whole, frac) == (2, 0.5):
            return "dhai"
        if (whole, frac) == (0, 0.5):
            return "aadha"
        return f"{n:g}"
    return str(int(n))


def rupees(x: float) -> str:
    """Indian grouping: 1,23,456."""
    n = int(round(x))
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def item_hi(item_id: str, fallback: str = "") -> str:
    return data.SPOKEN_HI.get(item_id, fallback)


def unit_hi(unit: str | None) -> str:
    return data.UNIT_HI.get((unit or "").lower(), unit or "")


def party_hi(pid: str, fallback: str = "") -> str:
    return data.PARTY_HI.get(pid, fallback)


def qty_pair(qty: float, unit: str | None) -> tuple[str, str]:
    u = (unit or "").lower()
    return (f"{num_ro(qty)} {u}".strip(), f"{num_hi(qty)} {unit_hi(u)}".strip())
