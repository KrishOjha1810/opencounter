"""Small text helpers shared by the bill reader and the matcher.

Pure functions, no OCR needed, so they are unit tested directly.
"""
import re
from functools import lru_cache

# Words that appear on supplier bills but not in our catalogue names.
EXTRA_WORDS = """
noodles min minute family pack gluco glucose new old soap shampoo sachet lotion pet rgb
crate bar easy wash total rose butter cashew special masala biscuit biscuits cream
detergent powder liquid bottle can tin jar box pouch refill combo offer free mrp rs
agencies agency traders trading enterprises enterprise distributor distributors
company co pvt ltd private limited sales marketing corporation stores store
shree shri sri om sai ganesh mahalaxmi cool beverages beverage demo wholesale
coca cola thums up excel surf lux lifebuoy clinic plus vim parle good day maggi
vaseline ponds dove rin wheel tata salt tea gold colgate dettol strong teeth
""".split()

UNIT_WORDS = {"CS", "CTN", "CASE", "CAS", "CRT", "CRATE", "BOX", "BX", "PCS", "PC", "NOS",
              "NO", "PKT", "EA", "DZ", "DOZ", "KG", "KGS", "LTR", "BAG", "JAR", "BORA"}

_NUM_RE = re.compile(r"^[-+]?\d[\d,]*(?:\.\d+)?$|^[-+]?\.\d+$")


def parse_number(s):
    """'1,190.40' -> 1190.4, '5%' -> 5.0, 'Rs.1,152.00' -> 1152.0, '12,34,567.50' -> 1234567.5.

    Returns None when the text is not a number. Common OCR slips inside a
    number are fixed: O or o for 0, l or I for 1, a stray space.
    """
    if s is None:
        return None
    t = str(s).strip()
    t = re.sub(r"^(?:rs\.?|inr|mrp)\s*", "", t, flags=re.I)
    t = t.replace("\u20b9", "").replace(" ", "").rstrip("%").rstrip("/-").strip()
    if not t:
        return None
    if re.search(r"\d", t):
        t = re.sub(r"(?<=\d)[Oo]|[Oo](?=\d)", "0", t)
        t = re.sub(r"(?<=\d)[lI]|[lI](?=\d)", "1", t)
    neg = t.startswith("-")
    t = t.lstrip("+-")
    if t.startswith(","):  # a leading digit was lost; keep what we have
        t = t.lstrip(",")
    if not _NUM_RE.match(t):
        return None
    try:
        v = float(t.replace(",", ""))
    except ValueError:
        return None
    return -v if neg else v


def is_number(s):
    return parse_number(s) is not None


def lost_leading_digits(s):
    """True when OCR clipped the start of a number (',257.60')."""
    return str(s).strip().lstrip("-").startswith(",")


@lru_cache(maxsize=8)
def _vocab_from(words):
    return frozenset(w for w in words if len(w) >= 2)


def seed_vocab():
    """Lower-case words from the seed catalogue and suppliers plus bill words."""
    from app.seed import data
    words = set(EXTRA_WORDS)
    for it in data.ITEMS:
        for s in [it[1], it[2], it[3], *it[11]]:
            words.update(re.findall(r"[a-z]+", s.lower()))
    for s in data.SUPPLIERS:
        words.update(re.findall(r"[a-z]+", (s[1] + " " + s[2]).lower()))
    return prune_vocab(words)


def prune_vocab(words):
    """Drop glued words that split into other known words ('goodday', 'thumsup')
    so a glued OCR run is split the same way as the catalogue spells it."""
    words = {w for w in words if len(w) >= 2}
    out = set()
    for w in words:
        seg = _segment(w, frozenset(words - {w})) if len(w) >= 6 else None
        if not seg:
            out.add(w)
    return frozenset(out)


_SEED_VOCAB = None


def default_vocab():
    global _SEED_VOCAB
    if _SEED_VOCAB is None:
        _SEED_VOCAB = seed_vocab()
    return _SEED_VOCAB


def _segment(run, vocab):
    """Split a letters-only run into known words; None unless fully covered."""
    low = run.lower()
    n = len(low)
    best = [None] * (n + 1)
    best[0] = (0, [])
    maxw = max((len(w) for w in vocab), default=0)
    for i in range(n):
        if best[i] is None:
            continue
        for j in range(i + 2, min(n, i + maxw) + 1):
            if low[i:j] in vocab:
                cand = (best[i][0] + 1, best[i][1] + [(i, j)])
                if best[j] is None or cand[0] < best[j][0]:
                    best[j] = cand
    if best[n] is None:
        return None
    return [run[i:j] for i, j in best[n][1]]


_PACK = r"\d+(?:\.\d+)?(?:[Xx]\d+(?:\.\d+)?)?(?:KG|kg|GMS|GM|gm|ML|ml|LTR|G|g|L|N)"


def respace(text, vocab=None):
    """Put back spaces OCR dropped: 'MAGGIMASALA4X70G24N' -> 'MAGGI MASALA 4X70G 24N'."""
    if not text:
        return text
    vocab = vocab or default_vocab()
    t = str(text)
    t = re.sub(r"(?<=[A-Za-z]{2})(?=\d)", " ", t)          # MASALA4X -> MASALA 4X
    t = re.sub(r"(?<=-[A-Za-z])(?=\d)", " ", t)             # PARLE-G10 -> PARLE-G 10
    t = re.sub(r"(?<=/-)(?=[A-Za-z0-9])", " ", t)           # 10/-72N -> 10/- 72N
    t = re.sub(r"(" + _PACK + r")(?=[A-Za-z0-9])", r"\1 ", t)  # 70G24N -> 70G 24N
    t = re.sub(r"(?<=\d)(?=[A-Za-z]{3,})", " ", t)          # 1SACHET -> 1 SACHET
    t = re.sub(r"(?<=[A-Za-z])(?=\d+/-)", " ", t)
    out = []
    for w in t.split():
        parts = re.split(r"([A-Za-z]{4,})", w)
        rebuilt = []
        for k, p in enumerate(parts):
            if p and p.isalpha() and len(p) >= 4 and p.lower() not in vocab:
                seg = _segment(p, vocab)
                if seg is None and k > 0 and parts[k - 1].endswith("-"):
                    rest = _segment(p[1:], vocab)  # PARLE-GGLUCO -> PARLE-G GLUCO
                    seg = [p[0]] + rest if rest else None
                rebuilt.append(" ".join(seg) if seg else p)
            else:
                rebuilt.append(p)
        out.append("".join(rebuilt))
    t = " ".join(out)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def compact(text):
    """Lower-case letters and digits only (space and punctuation free)."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())
