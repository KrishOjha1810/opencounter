"""Catalogue index for the parser: built once per catalogue and cached.

Everything is derived from the catalogue dicts passed in (family, spoken,
tally_name, aliases, mrp, mrp_batch); no item ids are hardcoded here.
"""
import json
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache

from rapidfuzz import fuzz

from .normalise import COUNT_UNITS, SIZE_UNITS, norm, skeleton
from .numbers import Tok, tag

WALA = {"wala", "wali", "wale"}
KA = {"ka", "ki", "ke"}
PACK_WORDS = {"bada": "bada", "chhota": "chhota", "chhoti": "chhota",
              "single": "single", "special": "special"}
BATCH_WORDS = {"purana": "old", "naya": "new"}
SIZE_BASE = {"kilo": ("g", 1000.0), "gram": ("g", 1.0),
             "litre": ("ml", 1000.0), "ml": ("ml", 1.0)}

STOP = {
    "bhaiya", "bhaiyya", "bhaiyaa", "bhai", "bhaisahab", "ji", "jee", "dada",
    "sir", "sahab", "seth", "please", "plz", "pls", "jaldi", "abhi", "aaj",
    "kal", "subah", "sham", "shaam", "bhej", "bhejo", "bhejna", "bhejiye",
    "bhejiyega", "bhijwa", "bhijwana", "bhijwa", "dena", "de", "dijiye",
    "dijiyega", "do", "kar", "karo", "karna", "kardo", "kariye", "likh",
    "likho", "likhna", "lo", "le", "lena", "chahiye", "chaiye", "hai",
    "hain", "tha", "the", "thi", "hi", "bhi", "bas", "sirf", "wo", "woh",
    "vo", "ye", "yeh", "maal", "ka", "ki", "ke", "ko", "se", "me", "mein",
    "mai", "par", "pe", "wala", "wali", "wale", "aur", "and", "to", "toh",
    "na", "haan", "ha", "ok", "okay", "theek", "order", "total", "rs",
    "ghar", "pada", "padi", "of", "a", "an", "is", "the", "extra", "zyada",
    "jyada", "aur", "bhi", "x", "pack", "wahi", "yaar", "zara", "jara",
    "kitna", "kitni", "kitne", "bachi", "bacha", "bache", "stock", "aaya",
    "aayi", "aaye", "aa", "gaya", "gayi", "gaye", "asal", "asli", "gin",
    "liya", "ginti", "uska", "uski", "usko", "iska", "iski", "isko",
    "nahi", "cancel", "mat", "rehne", "hata", "hatao", "remove", "for",
    "per", "rate", "bhav", "bhaav", "chalega", "dijiye", "dukan", "dukaan",
    "lagana", "laga", "baaki", "baki", "hum", "main", "mera", "meri", "hamara",
    "hamari", "apna", "apni", "ek", "yahan", "wahan", "kaam", "bolo", "bol",
    "rahe", "raha", "rahi", "sakte", "sakta", "hoga", "hogi", "kya", "kaise",
    "unit", "units", "aisa", "jo", "sab", "saara", "saare", "hisab",
}


@dataclass
class Analysis:
    toks: list
    seq: list = field(default_factory=list)       # token texts (numbers as digits)
    content: list = field(default_factory=list)   # words that may name an item
    content_idx: list = field(default_factory=list)
    nums: list = field(default_factory=list)      # dicts: kind, value, unit
    packs: list = field(default_factory=list)     # word packs: bada, family pack, ...
    batch: str | None = None


def _is_unit(t):
    return t in COUNT_UNITS or t in SIZE_UNITS


def analyse(toks: list[Tok]) -> Analysis:
    """Classify numbers (quantity, price point, pack, size) and words."""
    an = Analysis(toks=toks, seq=[t.text for t in toks])
    n = len(toks)
    used = [False] * n

    def txt(k):
        return toks[k].text if 0 <= k < n else None

    for i, t in enumerate(toks):
        if used[i] or not t.is_num:
            continue
        nx, nx2, pv = txt(i + 1), txt(i + 2), txt(i - 1)
        used[i] = True
        if t.vague:
            if nx in COUNT_UNITS or nx in SIZE_UNITS:
                used[i + 1] = True
                an.nums.append({"kind": "vague", "value": None, "unit": nx})
            continue
        v = t.num
        if nx in WALA:
            used[i + 1] = True
            an.nums.append({"kind": "wala", "value": v, "unit": None})
        elif nx == "rs" and nx2 in WALA:
            used[i + 1] = used[i + 2] = True
            an.nums.append({"kind": "wala", "value": v, "unit": None})
        elif nx in KA and nx2 == "pack":
            used[i + 1] = used[i + 2] = True
            an.nums.append({"kind": "pack", "value": v, "unit": None})
        elif nx == "pack":
            used[i + 1] = True
            an.nums.append({"kind": "pack", "value": v, "unit": None})
        elif nx == "x" and i + 2 < n and toks[i + 2].is_num:
            used[i + 1] = used[i + 2] = True
            if txt(i + 3) in SIZE_UNITS:
                used[i + 3] = True
            an.nums.append({"kind": "pack", "value": v, "unit": None})
        elif nx in SIZE_UNITS:
            used[i + 1] = True
            kind = "size"
            if nx2 in WALA:
                used[i + 2] = True
                kind = "size_wala"
            an.nums.append({"kind": kind, "value": v, "unit": nx})
        elif nx in COUNT_UNITS:
            used[i + 1] = True
            an.nums.append({"kind": "qty", "value": v, "unit": nx})
        elif nx in KA:
            used[i + 1] = True
            an.nums.append({"kind": "ka", "value": v, "unit": None})
        elif pv == "rs" or nx == "rs":
            if nx == "rs":
                used[i + 1] = True
            an.nums.append({"kind": "rs", "value": v, "unit": None})
        else:
            an.nums.append({"kind": "bare", "value": v, "unit": None})
    for i, t in enumerate(toks):
        if used[i]:
            continue
        w = t.text
        if w in PACK_WORDS:
            an.packs.append(PACK_WORDS[w])
        elif w == "family":
            an.packs.append("family pack")
            if txt(i + 1) == "pack":
                used[i + 1] = True
        elif w in BATCH_WORDS:
            an.batch = BATCH_WORDS[w]
        elif _is_unit(w) or w in STOP or len(w) < 1:
            continue
        elif w.startswith("_"):
            continue
        else:
            an.content.append(w)
            an.content_idx.append(i)
    return an


def size_key(value, unit):
    dim, mult = SIZE_BASE[unit]
    return (dim, round(value * mult, 3))


def size_label(value, unit):
    return f"{value:g} {unit}"


# ---------------------------------------------------------------- similarity
@lru_cache(maxsize=50000)
def tok_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    sa, sb = skeleton(a), skeleton(b)
    if sa == sb:
        return 0.97
    if min(len(a), len(b), len(sa), len(sb)) < 4:
        return 0.0
    r = fuzz.ratio(sa, sb) / 100.0
    return r * 0.95 if r >= 0.84 else 0.0


def _cvariants(content: list[str]) -> list[str]:
    out = list(content)
    for i in range(len(content) - 1):
        out.append(content[i] + content[i + 1])
    for i in range(len(content) - 2):
        out.append(content[i] + content[i + 1] + content[i + 2])
    return out


def coverage(key: list[str], cvars: list[str], weight) -> float:
    """Share of the key's weight matched by the content words."""
    if not key or not cvars:
        return 0.0
    best = [0.0] * len(key)
    for i, kt in enumerate(key):
        for c in cvars:
            s = tok_sim(kt, c)
            if s > best[i]:
                best[i] = s
    for i in range(len(key) - 1):
        joined = key[i] + key[i + 1]
        s = max(tok_sim(joined, c) for c in cvars)
        if s > min(best[i], best[i + 1]):
            best[i] = max(best[i], s)
            best[i + 1] = max(best[i + 1], s)
    tot = sum(weight(k) for k in key)
    if tot <= 0:
        return 0.0
    return sum(best[i] * weight(k) for i, k in enumerate(key)) / tot


# ---------------------------------------------------------------- the index
@dataclass
class ItemProfile:
    id: str
    family: str
    mrp: int | None
    batch: str | None
    order: int
    keys: list = field(default_factory=list)        # content token lists
    seqs: list = field(default_factory=list)        # alias token sequences
    packs: set = field(default_factory=set)
    sizes: set = field(default_factory=set)
    nums: set = field(default_factory=set)
    tokens: set = field(default_factory=set)
    spoken: str = ""
    units: dict = field(default_factory=dict)


class CatalogIndex:
    def __init__(self, catalog: list):
        self.items: list[ItemProfile] = []
        self.by_id: dict = {}
        self.families: "OrderedDict[str, list]" = OrderedDict()
        for k, it in enumerate(catalog):
            p = self._profile(it, k)
            self.items.append(p)
            self.by_id[p.id] = p
            self.families.setdefault(p.family, []).append(p)
        # tokens shared by 3 or more families are generic (masala, gram...)
        fam_tok = Counter()
        for fam, ps in self.families.items():
            toks = set()
            for p in ps:
                toks |= p.tokens
            for t in toks:
                fam_tok[t] += 1
        self.generic = {t for t, c in fam_tok.items() if c >= 3}
        self.fam_info = {}
        for fam, ps in self.families.items():
            cnt = Counter()
            for p in ps:
                for t in p.tokens:
                    cnt[t] += 1
            alltoks = set(cnt)
            distinct = {t for t, c in cnt.items() if c < len(ps)} - self.generic
            self.fam_info[fam] = {
                "mrps": {p.mrp for p in ps if p.mrp is not None},
                "packs": set().union(*[p.packs for p in ps]),
                "sizes": set().union(*[p.sizes for p in ps]),
                "nums": set().union(*[p.nums for p in ps]),
                "tokens": alltoks,
                "distinct": distinct,
            }
        self.all_mrps = {p.mrp for p in self.items if p.mrp is not None}

    def weight(self, t: str) -> float:
        if t in self.generic:
            return 0.25
        return 1.0 if len(t) >= 3 else 0.4

    @staticmethod
    def _profile(it: dict, order: int) -> ItemProfile:
        aliases = it.get("aliases") or []
        if isinstance(aliases, str):
            try:
                aliases = json.loads(aliases)
            except ValueError:
                aliases = [aliases]
        units = it.get("units") or {}
        if isinstance(units, str):
            try:
                units = json.loads(units)
            except ValueError:
                units = {}
        mrp = it.get("mrp")
        mrp = int(round(float(mrp))) if mrp not in (None, "") else None
        p = ItemProfile(id=str(it["id"]), family=str(it.get("family") or it["id"]),
                        mrp=mrp, batch=it.get("mrp_batch") or None, order=order,
                        spoken=it.get("spoken") or "", units=units)
        phrases = [(a, True) for a in aliases]
        if it.get("spoken"):
            phrases.append((it["spoken"], True))
        if it.get("tally_name"):
            phrases.append((it["tally_name"], False))
        p.keys.append([p.family])
        p.tokens.add(p.family)
        for text, is_seq in phrases:
            toks = tag(norm(text).split())
            an = analyse(toks)
            if is_seq:
                p.seqs.append(tuple(an.seq))
            for nm in an.nums:
                v = nm["value"]
                if v is None:
                    continue
                p.nums.add(v)
                if nm["kind"] == "wala":
                    if mrp is None or abs(v - mrp) > 1e-9:
                        p.packs.add(f"{v:g} pack")
                elif nm["kind"] == "pack":
                    p.packs.add(f"{v:g} pack")
                elif nm["kind"] in ("size", "size_wala"):
                    p.sizes.add(size_key(v, nm["unit"]))
            p.packs.update(an.packs)
            if an.content:
                p.keys.append(an.content)
                p.tokens.update(an.content)
        return p


_CACHE: "OrderedDict[int, CatalogIndex]" = OrderedDict()


def _fingerprint(catalog: list) -> int:
    parts = []
    for it in catalog:
        al = it.get("aliases") or []
        parts.append((it.get("id"), it.get("family"), it.get("mrp"),
                      it.get("mrp_batch"), it.get("spoken"), it.get("tally_name"),
                      tuple(al) if isinstance(al, list) else str(al)))
    return hash(tuple(parts))


def get_index(catalog: list) -> CatalogIndex:
    key = _fingerprint(catalog)
    idx = _CACHE.get(key)
    if idx is None:
        idx = CatalogIndex(catalog)
        _CACHE[key] = idx
        while len(_CACHE) > 8:
            _CACHE.popitem(last=False)
    else:
        _CACHE.move_to_end(key)
    return idx
