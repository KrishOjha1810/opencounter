"""Numbers in Hinglish order text.

Digits, Hindi and English number words up to 100 (plus sau/hazaar
compounds), and the fraction words: aadha 0.5, pauna 0.75, sawa X = X+0.25
(sawa alone 1.25), dedh 1.5, dhai 2.5, paune X = X-0.25, saadhe X = X+0.5.

Position rules for homophones:
  - "do" is 2 before a unit, an item word or after a fraction word; at the
    end of a clause or after a verb (bhej do, kar do) it means "give".
  - "saath" is 60 only when a unit follows (else "with").
  - "tin" is 3 (teen) when a unit or wala follows, else the unit "tin".
  - "bara" is 12 when a unit follows, else "bada" (big).
  - "paintis" right after a number is the unit "peti" misheard, else 35.
  - "ek do peti" is a vague range: value None, vague=True.
"""
import re
from dataclasses import dataclass, field

from .normalise import COUNT_UNITS, SIZE_UNITS

_BASE = {
    0: ["zero", "shunya", "sifar"],
    1: ["ek", "aik", "one", "ik"], 2: ["do", "two", "du", "doh"],
    3: ["teen", "three", "tiin"], 4: ["chaar", "char", "four", "chaar"],
    5: ["paanch", "panch", "five", "paanc", "panj", "paach"],
    6: ["chhe", "chhah", "chah", "che", "chheh", "chhey", "six", "chhai"],
    7: ["saat", "seven", "sat"], 8: ["aath", "aat", "eight", "aanth"],
    9: ["nau", "nine"], 10: ["das", "dus", "ten", "dass"],
    11: ["gyarah", "gyara", "gyaarah", "eleven", "igyarah"],
    12: ["barah", "baarah", "baara", "twelve"],
    13: ["terah", "tera", "thirteen"], 14: ["chaudah", "chauda", "chodah", "fourteen"],
    15: ["pandrah", "pandra", "pindrah", "fifteen"], 16: ["solah", "sola", "sixteen"],
    17: ["satrah", "satra", "seventeen"], 18: ["atharah", "athara", "attharah", "eighteen"],
    19: ["unnis", "unnees", "nineteen"], 20: ["bees", "bis", "twenty", "biis"],
    21: ["ikkis", "ikkees"], 22: ["bais", "baees", "baaees"], 23: ["teis", "teyis"],
    24: ["chaubis", "chaubees", "chobis"], 25: ["pachis", "pachchis", "pachees", "pachchees"],
    26: ["chhabbis", "chhabbees"], 27: ["sattais", "sattaees"], 28: ["atthais", "athais", "atthaees"],
    29: ["untis", "untees"], 30: ["tees", "tis", "thirty"], 31: ["iktis", "ikattis"],
    32: ["battis", "battees"], 33: ["tentis", "taintis"], 34: ["chautis", "chauntis"],
    35: ["paintis", "paintees", "pentis"], 36: ["chhattis", "chhattees"],
    37: ["saintis", "saintees"], 38: ["adtis", "artis", "adtees"], 39: ["untalis", "untaalis"],
    40: ["chalis", "chaalis", "chalees", "forty"], 41: ["iktalis", "iktaalis"],
    42: ["bayalis", "bayaalis"], 43: ["tentalis", "taintalis"], 44: ["chavalis", "chauvalis"],
    45: ["paintalis", "paintaalis"], 46: ["chhiyalis", "chhiyaalis"], 47: ["saintalis", "saintaalis"],
    48: ["artalis", "adtalis", "artaalis"], 49: ["unchas", "unchaas"],
    50: ["pachas", "pachaas", "fifty"], 51: ["ikyavan", "ikyaavan"], 52: ["bavan", "baavan"],
    53: ["tirpan", "tirepan"], 54: ["chauvan", "chauvan"], 55: ["pachpan"],
    56: ["chhappan"], 57: ["sattavan"], 58: ["atthavan", "athavan"], 59: ["unsath"],
    60: ["sixty"], 61: ["iksath"], 62: ["basath"], 63: ["tirsath"], 64: ["chausath", "chaunsath"],
    65: ["painsath"], 66: ["chhiyasath"], 67: ["sadsath"], 68: ["adsath"], 69: ["unhattar"],
    70: ["sattar", "seventy"], 71: ["ikhattar"], 72: ["bahattar"], 73: ["tihattar"],
    74: ["chauhattar"], 75: ["pachhattar", "pachattar"], 76: ["chhihattar"],
    77: ["sathattar", "satattar"], 78: ["athhattar", "athattar"], 79: ["unasi", "unyasi"],
    80: ["assi", "eighty"], 81: ["ikyasi"], 82: ["bayasi"], 83: ["tirasi"], 84: ["chaurasi"],
    85: ["pachasi"], 86: ["chhiyasi"], 87: ["sattasi"], 88: ["athasi", "atthasi"],
    89: ["nawasi", "navasi"], 90: ["nabbe", "nabbey", "ninety"], 91: ["ikyanve"],
    92: ["banve", "baanve"], 93: ["tiranve"], 94: ["chauranve"], 95: ["pachanve"],
    96: ["chhiyanve"], 97: ["sattanve"], 98: ["athanve", "atthanve"],
    99: ["ninyanve", "ninnyanve"], 100: ["sau", "hundred"],
}
# words that must never be read as numbers in running text
_NOT_NUMBERS = {"tin", "so", "no", "sath", "saath"}

WORDS = {}
for _v, _ws in _BASE.items():
    for _w in _ws:
        if not _w:
            continue
        for _var in {_w, _w.replace("aa", "a"), _w.replace("ee", "i"),
                     _w.replace("v", "w"), _w.replace("w", "v")}:
            if _var and _var not in _NOT_NUMBERS and _var not in WORDS:
                WORDS[_var] = _v

FRACTION_ALONE = {"aadha": 0.5, "adha": 0.5, "aadhi": 0.5, "adhi": 0.5,
                  "aada": 0.5, "half": 0.5, "pauna": 0.75, "pona": 0.75,
                  "paona": 0.75, "dedh": 1.5, "derh": 1.5, "dhedh": 1.5,
                  "dhed": 1.5, "dhai": 2.5, "dhaai": 2.5, "dhayi": 2.5,
                  "adhai": 2.5, "dhaee": 2.5, "dhaaee": 2.5}
SAWA = {"sawa", "sava", "swa", "savaa", "sawaa"}
PAUNE = {"paune", "pone", "paunay", "paone", "pauney", "pony", "pauni"}
SAADHE = {"saadhe", "sadhe", "saade", "sade", "saare", "sarhe", "saadhey", "sadhey"}
MODIFIERS = SAWA | PAUNE | SAADHE
MULTIPLIERS = {"sau": 100, "hundred": 100, "hazaar": 1000, "hazar": 1000,
               "hajar": 1000, "hajaar": 1000, "thousand": 1000, "lakh": 100000,
               "lac": 100000, "laakh": 100000, "lakhs": 100000}

# verbs that make a following "do" mean "give"
GIVE_VERBS = {"bhej", "kar", "de", "le", "likh", "bana", "rakh", "bhijwa",
              "dila", "bata", "chala", "hata", "rehne", "mangwa", "nikal",
              "laga", "jod", "add", "dikha", "bol", "sun", "check", "badal",
              "kat", "kaat", "pakad", "utha", "pahuncha", "pahucha", "gin",
              "bhijwa", "bata", "bhar", "pack", "ho"}
_AFTER_GIVE = {"na", "please", "plz", "pls", "bhaiya", "bhai", "jaldi", "yaar",
               "ji", "abhi", "aaj", "kal", "sir", "dada", "zara", "jara", "|"}
PAINTIS = {"paintis", "paintees", "pentis", "paintiss", "paintish"}
# misheard unit words, trusted only right after a number
AFTER_NUM_UNITS = {"karta": "katta", "kata": "katta", "katha": "katta",
                   "kartha": "katta", "woks": "box", "boks": "box", "baks": "box",
                   "vox": "box", "wox": "box", "darjun": "dozen", "petty": "peti"}


@dataclass
class Tok:
    text: str
    num: float | None = None      # numeric value when this token is a number
    vague: bool = False           # "ek do": a range, ask
    raw: list = field(default_factory=list)

    @property
    def is_num(self):
        return self.num is not None or self.vague


def _plain_value(t: str):
    if re.fullmatch(r"\d+(\.\d+)?", t):
        v = float(t)
        return v
    return WORDS.get(t)


def _is_unitish(t):
    return t in COUNT_UNITS or t in SIZE_UNITS or t in PAINTIS


def tag(tokens: list[str]) -> list[Tok]:
    """Turn a token list into Tok objects, merging number phrases."""
    # Whisper writes teen (3) as "tin", which is also a unit. It is a number
    # inside a spoken number ("ek hazaar tin sau"), after saadhe/sawa/paune,
    # or right before another unit ("tin peti"). "2 tin" stays a unit.
    def _tin_is_teen(k):
        nxt = tokens[k + 1] if k + 1 < len(tokens) else None
        prev = tokens[k - 1] if k > 0 else None
        return (nxt in ("sau", "hazaar", "hazar", "lakh")
                or prev in ("hazaar", "hazar", "lakh") or prev in MODIFIERS
                or (nxt is not None and nxt != "tin" and _is_unitish(nxt)))
    tokens = ["teen" if t == "tin" and _tin_is_teen(k) else t
              for k, t in enumerate(tokens)]
    out: list[Tok] = []
    i, n = 0, len(tokens)
    while i < n:
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < n else None
        prev = tokens[i - 1] if i > 0 else None
        # fraction modifiers
        if t in MODIFIERS:
            v2 = _plain_value(nxt) if nxt is not None else None
            if v2 is not None and nxt not in ("tin",):
                if t in SAWA:
                    val = v2 + 0.25
                elif t in PAUNE:
                    val = v2 - 0.25
                else:
                    val = v2 + 0.5
                out.append(Tok(f"{val:g}", val, raw=[t, nxt]))
                i += 2
                continue
            if t in SAWA:
                out.append(Tok("1.25", 1.25, raw=[t]))
                i += 1
                continue
            out.append(Tok(t, raw=[t]))
            i += 1
            continue
        if t in FRACTION_ALONE:
            out.append(Tok(f"{FRACTION_ALONE[t]:g}", FRACTION_ALONE[t], raw=[t]))
            i += 1
            continue
        # special homophones
        if t in ("saath", "sath"):
            if nxt and nxt in COUNT_UNITS:
                out.append(Tok("60", 60.0, raw=[t]))
            else:
                out.append(Tok(t, raw=[t]))
            i += 1
            continue
        if t == "tin":
            prev_is_num = bool(out) and out[-1].is_num
            if not prev_is_num and nxt and (_is_unitish(nxt) or nxt in ("wala", "wali", "wale")):
                out.append(Tok("3", 3.0, raw=[t]))
            else:
                out.append(Tok("tin", raw=[t]))
            i += 1
            continue
        if t == "bara":
            if nxt and _is_unitish(nxt):
                out.append(Tok("12", 12.0, raw=[t]))
            else:
                out.append(Tok("bada", raw=[t]))
            i += 1
            continue
        if t in PAINTIS:
            if out and out[-1].is_num:
                out.append(Tok("peti", raw=[t]))
            else:
                out.append(Tok("35", 35.0, raw=[t]))
            i += 1
            continue
        if t in AFTER_NUM_UNITS and out and out[-1].is_num:
            out.append(Tok(AFTER_NUM_UNITS[t], raw=[t]))
            i += 1
            continue
        if t == "do":
            give = (nxt is None or nxt in _AFTER_GIVE or (prev in GIVE_VERBS))
            if give:
                out.append(Tok("do", raw=[t]))
                i += 1
                continue
        v = _plain_value(t)
        if v is not None:
            raw = [t]
            j = i + 1
            # compounds: do sau, teen sau assi, ek hazaar teen sau, 1 hazaar 300
            if j < n and tokens[j] in MULTIPLIERS:
                total, cur, last_mult = 0.0, float(v), None
                while j < n:
                    w = tokens[j]
                    if w in MULTIPLIERS:
                        m = MULTIPLIERS[w]
                        if m == 100:
                            cur = (cur or 1) * 100
                        else:
                            total += (cur or 1) * m
                            cur = 0.0
                        last_mult = m
                        raw.append(w)
                        j += 1
                        continue
                    v3 = _plain_value(w)
                    if (last_mult is not None and v3 is not None and v3 < last_mult
                            and (cur == 0 or v3 < 100) and w != "do"):
                        cur += v3
                        raw.append(w)
                        j += 1
                        last_mult = None
                        continue
                    break
                v = total + cur
            # vague range "ek do peti", "do teen peti"
            if j < n and j == i + 1:
                v2 = _plain_value(tokens[j])
                if (v2 is not None and not re.fullmatch(r"\d+(\.\d+)?", t)
                        and not re.fullmatch(r"\d+(\.\d+)?", tokens[j])
                        and v2 == v + 1 and v <= 9
                        and j + 1 < n and _is_unitish(tokens[j + 1])):
                    out.append(Tok(f"{t} {tokens[j]}", None, vague=True, raw=[t, tokens[j]]))
                    i = j + 1
                    continue
            out.append(Tok(f"{v:g}", float(v), raw=raw))
            i = j
            continue
        out.append(Tok(t, raw=[t]))
        i += 1
    return out


def parse_number(text: str) -> float | None:
    """First number in a short phrase ("dedh", "sawa do", "12"), else None."""
    from .normalise import norm
    toks = tag(norm(text).split())
    for t in toks:
        if t.num is not None:
            return t.num
    return None


def to_digits(tokens: list[str]) -> list[str]:
    """Token list with number phrases replaced by digit strings."""
    return [t.text for t in tag(tokens)]
