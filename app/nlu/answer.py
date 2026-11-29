"""Answers to a clarifying question.

pick_option(text, options) -> index into options, or None when unclear.
  options: [{"item_id", "spoken", "mrp", "aliases", "last": bool,
             optional "mrp_batch"}] in the order they were spoken.
pick_short(text) -> "available" | "swap" | "pending" | None for the
  short-stock offer ("1 bhej dein, ya chaar wala se poora karein?").
"""
from .index import CatalogIndex, analyse, get_index, size_key, tok_sim
from .normalise import norm
from .numbers import tag

ORDINALS = {
    0: {"pehla", "pehle", "pahla", "pahle", "pehli", "pahli", "first", "1st",
        "pehlewala", "starting", "pahlaa", "pehlaa"},      # last two: Devanagari
    1: {"doosra", "dusra", "doosri", "dusri", "doosre", "dusre", "second",
        "2nd", "dusara", "dusraa", "doosraa"},
    2: {"teesra", "tisra", "teesri", "tisri", "teesre", "tisre", "third", "3rd",
        "teesraa", "tisraa"},
    3: {"chautha", "chauthi", "chauthe", "fourth", "4th"},
}
LAST_WORDS = {"aakhri", "akhri", "aakhiri", "akhiri", "last", "antim", "aakhir",
              "aakhri wala"}
SAME_WORDS = {"wahi", "vahi", "same", "pichhla", "pichla", "pichhli", "pichli",
              "pichhle", "pichle", "usual", "hamesha"}
PENDING_PHRASES = [("baad",), ("jab", "aaye"), ("jab", "aayega"), ("jab", "aayegi"),
                   ("pending",), ("rehne", "do"), ("intezaar",), ("ruk",),
                   ("agli", "baar"), ("next", "time"), ("aane", "par"),
                   ("aane", "pe"), ("later",)]
SWAP_WORDS = {"doosra", "dusra", "doosri", "dusri", "doosre", "dusre", "badal",
              "badlo", "badli", "change", "swap", "jagah", "replace", "aur",
              "dusre"}
AVAILABLE_WORDS = {"jitna", "jitni", "jitne", "utna", "utni", "available",
                   "bacha", "bachi", "bache"}


def _has(words, phrase):
    m = len(phrase)
    return any(tuple(words[i:i + m]) == phrase for i in range(len(words) - m + 1))


def _batch_of(opt):
    b = opt.get("mrp_batch")
    if b:
        return b
    text = " ".join([opt.get("spoken") or ""] + list(opt.get("aliases") or []))
    w = norm(text).split()
    if "purana" in w:
        return "old"
    if "naya" in w:
        return "new"
    return None


def _unique(idxs):
    idxs = sorted(set(idxs))
    return idxs[0] if len(idxs) == 1 else None


def pick_option(text: str, options: list) -> int | None:
    if not options:
        return None
    words = norm(text).split()
    if not words:
        return None
    toks = tag(words)
    an = analyse(toks)
    cat = [{"id": str(k), "family": "opt", "spoken": o.get("spoken") or "",
            "mrp": o.get("mrp"), "mrp_batch": _batch_of(o),
            "aliases": list(o.get("aliases") or [])} for k, o in enumerate(options)]
    idx = CatalogIndex(cat)
    profs = idx.items
    n = len(options)

    # 1. price, pack, size, batch
    hits = None

    def narrow(match):
        nonlocal hits
        cur = {k for k in range(n) if match(k)}
        hits = cur if hits is None else (hits & cur if hits & cur else hits)

    for x in an.nums:
        v, kind = x["value"], x["kind"]
        if v is None:
            continue
        if kind in ("wala", "ka", "rs", "pack", "bare"):
            by_mrp = {k for k in range(n) if profs[k].mrp == v}
            by_pack = {k for k in range(n) if f"{v:g} pack" in profs[k].packs}
            if kind == "bare" and not by_mrp and not by_pack:
                continue
            if kind == "bare" and v <= n and not (by_mrp or by_pack):
                continue
            if by_mrp:
                narrow(lambda k, s=by_mrp: k in s)
            elif by_pack:
                narrow(lambda k, s=by_pack: k in s)
            elif kind == "bare":
                continue
            else:
                narrow(lambda k: False)
        elif kind in ("size", "size_wala"):
            sk = size_key(v, x["unit"])
            narrow(lambda k, sk=sk: sk in profs[k].sizes)
    for pk in an.packs:
        narrow(lambda k, pk=pk: pk in profs[k].packs)
    if an.batch:
        narrow(lambda k: _batch_of(options[k]) == an.batch)
    if hits is not None:
        u = _unique(hits)
        if u is not None:
            return u

    # 2. "wahi" / "same" / "pichhli baar wala"
    if any(w in SAME_WORDS for w in words) or _has(words, ("last", "time")):
        lasts = [k for k, o in enumerate(options) if o.get("last")]
        if len(lasts) == 1:
            return lasts[0]

    # 3. ordinals
    for k, ws in ORDINALS.items():
        if any(w in ws for w in words) and k < n:
            return k
    if any(w in LAST_WORDS for w in words):
        return n - 1
    nums = [t.num for t in toks if t.num is not None]
    if len(nums) == 1 and float(nums[0]).is_integer() and 1 <= nums[0] <= n \
            and not any(x["kind"] in ("wala", "ka") for x in an.nums):
        return int(nums[0]) - 1

    # 4. a distinctive word from one option ("butter wala", "lite")
    scores = []
    for k, p in enumerate(profs):
        others = set().union(*[q.tokens for j, q in enumerate(profs) if j != k]) if n > 1 else set()
        own = p.tokens - others
        s = sum(1 for c in an.content if any(tok_sim(c, t) >= 0.84 for t in own))
        scores.append(s)
    best = max(scores)
    if best > 0 and scores.count(best) == 1:
        return scores.index(best)
    return None


def pick_short(text: str, catalog: list | None = None) -> str | None:
    """None also when the text names an item: the caller treats that as a
    correction, not an answer. A plain yes ("haan", "theek hai") means
    "send what is available"."""
    from .intent import is_yes
    from .parse import _family_of
    from .seedcat import seed_catalog
    words = norm(text).split()
    if not words:
        return None
    cat = catalog if catalog is not None else seed_catalog()
    an0 = analyse(tag(words))
    if an0.content and _family_of(get_index(cat), an0.content)[0]:
        return None
    if any(_has(words, p) for p in PENDING_PHRASES):
        return "pending"
    if is_yes(text, cat):
        return "available"
    toks = tag(words)
    an = analyse(toks)
    if any(w in SWAP_WORDS for w in words) or an.packs or any(
            x["kind"] in ("wala", "pack", "size_wala") for x in an.nums):
        return "swap"
    if any(w in AVAILABLE_WORDS for w in words) or _has(words, ("jo", "hai")):
        return "available"
    if any(t.num is not None for t in toks) and any(
            w in ("bhej", "bhejo", "de", "dijiye", "do", "dena", "bhejna") for w in words):
        return "available"
    if _has(words, ("bhej", "do")) or _has(words, ("wahi", "bhej")):
        return "available"
    return None
