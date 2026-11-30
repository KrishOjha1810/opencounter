"""Order lines from a Hinglish order message.

parse_order(text, catalog) -> list of line dicts (see docs/CONTRACTS.md):
  {"phrase", "qty", "unit", "family", "candidates": [{"item_id", "score"}],
   "attrs": {"mrp", "batch", "pack"}}

Scores are 0..100. Rough guide to how they come out:
  - a family-only mention ("Maggi 3 packet") gives every variant 72, so the
    caller sees several candidates within 10 of each other and asks;
  - each attribute that agrees (price point, pack word, size, purana/naya)
    adds 14, an exact alias inside the phrase adds 18, so an alias plus an
    agreeing attribute lands at 100 (clamped);
  - an attribute that conflicts takes 35 off, so wrong variants fall below 40.
  - with old and new MRP of one pack and no batch stated, the old one gets
    +1 as a tiebreak (old stock goes first) and both stay within 10.

Corrections inside one message:
  - "Surf 2 peti nahi 1 peti": the later statement wins (one line, qty 1).
  - "Tide wala cancel", "wo hata do", "Maggi nahi chahiye": the matching
    earlier line is REMOVED from the returned list (not marked). A bare
    "wo cancel" removes the line just before it. If nothing earlier
    matches (the item was never ordered), nothing is removed.
  - "uski jagah Surf": replaces the item of the previous line, keeps its qty.

Removal lines (key "remove"):
  A line with "remove": True means "take this item off the open order".
  It has qty None and unit None and carries family/candidates/attrs of the
  item to remove. Ordinary lines do not have the key (treat absent as False).
  It is produced when:
  - a removal names an item that was NOT ordered earlier in the same
    message ("Maggi nahi chahiye", "Maggi hata do", "Maggi cancel",
    "Surf mat bhejna" sent on their own);
  - for the X side of "X nahi Y" when X and Y are different items
    ("Parle-G nahi Monaco do peti" gives a Monaco line and a Parle-G
    removal line; if Y has no quantity it takes X's).
  "do peti nahi ek peti" (no item named) never produces a removal.
"""
import copy
import re
from collections import OrderedDict

from .index import (BATCH_WORDS, KA, PACK_WORDS, STOP, WALA, CatalogIndex,
                    analyse, coverage, get_index, size_key, size_label, tok_sim,
                    _cvariants, _fingerprint)
from .normalise import COUNT_UNITS, SIZE_UNITS, norm_breaks
from .numbers import Tok, tag

SPLIT_WORDS = {"aur", "and", "phir", "fir", "tatha", "|"}
CORRECTION_WORDS = {"nahi", "matlab", "sorry"}
CANCEL_SINGLE = {"cancel", "hatao", "remove", "hata"}
CANCEL_PAIRS = {("rehne", "do"), ("mat", "bhejo"), ("mat", "bhejna"),
                ("mat", "dena"), ("mat", "do"), ("nahi", "chahiye"),
                ("nahi", "chaiye"), ("nikal", "do"), ("kaat", "do"),
                ("kat", "do"), ("hata", "do")}
REPLACE_WORDS = {"jagah", "badle", "instead", "jageh"}
PRONOUNS = {"wo", "woh", "vo", "ye", "yeh", "uska", "uski", "usko", "iska",
            "iski", "isko", "us", "is", "wala", "wali", "wale", "last",
            "pichhla", "pehla", "item", "line", "sab", "order"}
RATE_WORDS = {"rate", "bhav", "bhaav", "daam", "dam"}
PER_WORDS = {"per", "ka", "ki", "ke", "/", "ek", "1", "prati", "har"}

BASE = 72.0
ALIAS_BONUS = 18.0
ALIAS_PARTIAL = 4.0
AGREE = 14.0
CONFLICT = 35.0
FAMILY_MIN = 0.75


# ---------------------------------------------------------------- helpers
def _contains(seq: list, sub: tuple) -> bool:
    if not sub or len(sub) > len(seq):
        return False
    m = len(sub)
    for i in range(len(seq) - m + 1):
        if tuple(seq[i:i + m]) == sub:
            return True
    return False


def _item_N(idx: CatalogIndex, content: list) -> dict:
    if not content:
        return {}
    cv = _cvariants(content)
    out = {}
    for p in idx.items:
        best = 0.0
        for key in p.keys:
            c = coverage(key, cv, idx.weight)
            if c > best:
                best = c
                if best >= 0.999:
                    break
        out[p.id] = best
    return out


def _explained(idx: CatalogIndex, fam: str, content: list) -> bool:
    toks = idx.fam_info[fam]["tokens"]
    for c in content:
        if not any(tok_sim(c, t) >= 0.84 for t in toks):
            return False
    return True


def _resolve(an, idx: CatalogIndex, fam: str | None):
    """Decide which numbers are the quantity and which are attributes."""
    info = idx.fam_info.get(fam) if fam else None
    fam_mrps = info["mrps"] if info else set()
    fam_packs = info["packs"] if info else set()
    attrs = {"mrp": None, "batch": an.batch, "pack": None}
    packs = list(an.packs)
    sizes = []
    nums = []
    qty = unit = None
    vague = False

    def attr_number(v, strong):
        """A number that is not the quantity: price point, pack or plain."""
        pk = f"{v:g} pack"
        if fam:
            if v in fam_mrps:
                return "mrp"
            if pk in fam_packs:
                return "pack"
            return "mrp" if strong else "num"
        if strong or v in idx.all_mrps:
            return "mrp"
        return "num"

    def put(v, what):
        if what == "mrp":
            if attrs["mrp"] is None:
                attrs["mrp"] = int(v) if float(v).is_integer() else v
        elif what == "pack":
            packs.append(f"{v:g} pack")
        else:
            nums.append(v)

    qtys = [x for x in an.nums if x["kind"] in ("qty", "vague")]
    bare = [x for x in an.nums if x["kind"] == "bare"]
    free_sizes = [x for x in an.nums if x["kind"] == "size"]
    for x in an.nums:
        k, v = x["kind"], x["value"]
        if k == "wala":
            put(v, attr_number(v, True))
        elif k == "ka":
            put(v, attr_number(v, False) if fam or v in idx.all_mrps else "num")
        elif k == "rs":
            put(v, "mrp")
        elif k == "pack":
            put(v, "pack")
        elif k == "size_wala":
            sizes.append((v, x["unit"]))
    if qtys:
        q = qtys[-1]
        if q["kind"] == "vague":
            vague, unit = True, q["unit"]
        else:
            qty, unit = q["value"], q["unit"]
        for b in bare:
            put(b["value"], attr_number(b["value"], False))
        sizes.extend((s["value"], s["unit"]) for s in free_sizes)
    elif bare:
        qty = bare[-1]["value"]
        for b in bare[:-1]:
            put(b["value"], attr_number(b["value"], False))
        sizes.extend((s["value"], s["unit"]) for s in free_sizes)
    elif free_sizes:
        q = free_sizes[-1]
        qty, unit = q["value"], q["unit"]
        sizes.extend((s["value"], s["unit"]) for s in free_sizes[:-1])
    if sizes:
        attrs["pack"] = size_label(*sizes[0])
    if packs:
        attrs["pack"] = packs[0]
    return {"attrs": attrs, "packs": packs, "sizes": sizes, "nums": nums,
            "qty": qty, "unit": unit, "vague": vague}


def _score_family(idx, fam, N, res, content, seq, inherited):
    ps = idx.families[fam]
    info = idx.fam_info[fam]
    attrs = res["attrs"]
    covers = {}
    for p in ps:
        covers[p.id] = max((len(s) for s in p.seqs if _contains(seq, s)), default=0)
    maxcover = max(covers.values()) if covers else 0
    dist = [c for c in content if any(tok_sim(c, t) >= 0.84 for t in info["distinct"])]
    batches = {p.batch for p in ps if p.batch}
    # words that the family does not explain (a misheard word stuck to the
    # brand) lower every candidate so the line is checked, not trusted
    unexplained = [] if inherited else [
        c for c in content if c not in idx.generic
        and not any(tok_sim(c, t) >= 0.84 for t in info["tokens"])]
    penalty = min(30.0, 15.0 * len(unexplained))
    out = []
    for p in ps:
        n = 1.0 if inherited else N.get(p.id, 0.0)
        s = BASE * n
        cv = covers[p.id]
        if cv and cv == maxcover:
            s += ALIAS_BONUS
        elif cv:
            s += ALIAS_PARTIAL
        elif len(ps) == 1:
            # only one sellable item in the family: the brand alone names it
            s += ALIAS_BONUS * n
        mrp = attrs["mrp"]
        if mrp is not None and p.mrp is not None:
            if p.mrp == mrp:
                s += AGREE
            elif mrp in info["mrps"]:
                s -= CONFLICT
            else:
                # a price the family does not have (old MRP said from memory):
                # lean softly to the nearest variant, never decisive
                nearest = min(info["mrps"], key=lambda m: abs(m - mrp))
                if p.mrp == nearest and abs(nearest - mrp) <= 0.25 * nearest:
                    s += 5
        b = attrs["batch"]
        if b:
            if p.batch == b:
                s += AGREE
            elif p.batch:
                s -= CONFLICT
            elif batches:
                s -= 10
        elif p.batch == "old" and "new" in batches:
            s += 1
        for pk in res["packs"]:
            if pk in p.packs:
                s += AGREE
            elif pk in info["packs"]:
                s -= CONFLICT
        for v, u in res["sizes"]:
            sk = size_key(v, u)
            if sk in p.sizes:
                s += AGREE
            elif any(d == sk[0] for d, _ in p.sizes) and sk in info["sizes"]:
                s -= CONFLICT
            elif sk in info["sizes"]:
                s -= 20
        for v in res["nums"]:
            if v in p.nums:
                s += 6
            elif v in info["nums"]:
                s -= 15
        for c in dist:
            if any(tok_sim(c, t) >= 0.84 for t in p.tokens):
                s += 10
            else:
                s -= 15
        s = max(0.0, min(100.0, s) - penalty)
        out.append({"item_id": p.id, "score": round(s, 1), "_order": p.order})
    out.sort(key=lambda d: (-d["score"], d["_order"]))
    return [{"item_id": d["item_id"], "score": d["score"]} for d in out[:6]]


def _family_of(idx, content):
    N = _item_N(idx, content)
    if not N:
        return None, N, 0.0
    best = max(N.values())
    if best < FAMILY_MIN:
        return None, N, best
    for p in idx.items:            # catalogue order breaks ties
        if N[p.id] >= best - 1e-9:
            return p.family, N, best
    return None, N, best


# ---------------------------------------------------------------- one line
def build_line(toks: list[Tok], idx: CatalogIndex, prev: dict | None):
    """One line from a token chunk, or None when it holds nothing."""
    an = analyse(toks)
    content = an.content
    fam, N, nbest = _family_of(idx, content)
    inherited = False
    seq = list(an.seq)
    if fam is None and prev and prev.get("family"):
        pf = prev["family"]
        info = idx.fam_info[pf]
        has_attr = bool(an.packs or an.batch or any(
            x["kind"] in ("wala", "ka", "rs", "pack", "size_wala") for x in an.nums))
        ok = _explained(idx, pf, content) and (content or has_attr)
        if ok and has_attr:
            for x in an.nums:
                v = x["value"]
                if x["kind"] == "wala" and not (v in info["mrps"] or f"{v:g} pack" in info["packs"]):
                    ok = False
            for pk in an.packs:
                if pk not in info["packs"]:
                    ok = False
        if ok:
            fam, inherited = pf, True
            seq = list(prev.get("_brand") or []) + seq
    res = _resolve(an, idx, fam)
    if fam:
        cands = _score_family(idx, fam, N, res, content, seq, inherited)
    else:
        scored = []
        for p in idx.items:
            n = N.get(p.id, 0.0)
            if n >= 0.5:
                scored.append((-round(BASE * n, 1), p.order, p.id))
        scored.sort()
        cands = [{"item_id": i, "score": -s} for s, _, i in scored[:6]]
    has_attr = any(v is not None for v in res["attrs"].values())
    keep = (fam is not None and (res["qty"] is not None or res["unit"] or has_attr
                                 or inherited or nbest >= 0.95)) \
        or res["qty"] is not None or res["unit"] or res["vague"]
    if not keep:
        return None
    if fam:
        info = idx.fam_info[fam]
        brand = [c for c in content if not any(tok_sim(c, t) >= 0.84 for t in info["distinct"])]
        if inherited:
            brand = list(prev.get("_brand") or [])
    else:
        brand = []
    qty = res["qty"]
    return {
        "phrase": " ".join(t.text for t in toks),
        "qty": float(qty) if qty is not None else None,
        "unit": res["unit"],
        "family": fam,
        "candidates": cands,
        "attrs": res["attrs"],
        "_content": content,
        "_brand": brand,
        "_vague": res["vague"],
    }


# ---------------------------------------------------------------- segments
HARD_SPLIT = {"aur", "and", "phir", "fir", "tatha"}
_ATTR_WORDS = WALA | KA | {"pack", "family"} | set(PACK_WORDS) | set(BATCH_WORDS) | SIZE_UNITS


def _hard_segments(s: str) -> list[list[str]]:
    """Split on aur/and/phir only; commas stay as '|' (they are soft)."""
    segs, cur = [], []
    for t in s.split():
        if t in HARD_SPLIT:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _pieces(words: list[str]) -> list[list[str]]:
    out, cur = [], []
    for w in words:
        if w == "|":
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(w)
    if cur:
        out.append(cur)
    return out


def _fam(idx, words) -> str | None:
    cache = idx.__dict__.setdefault("_famcache", {})
    key = tuple(words)
    if key not in cache:
        if len(cache) > 20000:
            cache.clear()
        cache[key] = _family_of(idx, list(words))[0]
    return cache[key]


def _is_pair(toks, j, allowed=None):
    if j + 1 >= len(toks) or not toks[j].is_num:
        return False
    if allowed is not None and (j + 1) not in allowed:
        return False
    return toks[j + 1].text in COUNT_UNITS


def _split_pairs(toks, ch, mention_start=None):
    """One chunk holding several quantities becomes several lines; the later
    ones inherit the item ("parle g 5 wala 3 peti, 10 wala 1 peti")."""
    chs = set(ch)
    pairs = [j for j in ch if _is_pair(toks, j, chs)]
    if len(pairs) < 2 or (mention_start is not None and pairs[0] < mention_start):
        return [ch]
    ends = {j + 1 for j in pairs}
    groups, cur = [], []
    for t in ch:
        cur.append(t)
        if t in ends:
            groups.append(cur)
            cur = []
    if cur:
        groups[-1].extend(cur)
    return groups


def _chunk(toks, tpid, idx, prev):
    """Assign quantity, unit and price words to the item they belong to.

    Commas from the speech model are unreliable, so they only break item
    names; words with no item (quantities, units, price points) are given
    to the item before or after them, whichever explains the message best.
    """
    n = len(toks)
    if n == 0:
        return []
    an = analyse(toks)

    def stopish(t):
        return (not t.is_num) and t.text in STOP and t.text not in WALA and t.text not in KA

    runs = []
    for i in an.content_idx:
        if runs:
            last = runs[-1][-1]
            if tpid[last] == tpid[i] and all(stopish(t) for t in toks[last + 1:i]):
                runs[-1].append(i)
                continue
        runs.append([i])

    def words(r):
        return [toks[i].text for i in r]

    def adjacent(a, b):
        gap = toks[a[-1] + 1:b[0]]
        return not any(t.is_num or t.text in COUNT_UNITS or t.text in _ATTR_WORDS for t in gap)

    merged = []
    for r in runs:
        if merged and adjacent(merged[-1], r):
            a = merged[-1]
            fa, fb = _fam(idx, words(a)), _fam(idx, words(r))
            if ((fa and fa == fb)
                    or (fa and not fb and _explained(idx, fa, words(r)))
                    or (fb and not fa and _explained(idx, fb, words(a)))
                    or (not fa and not fb and _fam(idx, words(a) + words(r)))):
                merged[-1] = a + r
                continue
            # "lux, balaabi, 3 dozen": an unknown word right after an item,
            # separated only by a comma and without its own quantity in its
            # clause, is a misheard part of that item (scored lower below)
            if fa and not fb and a[-1] + 1 == r[0] and tpid[a[-1]] != tpid[r[0]]:
                nxt = next((j for j in range(r[-1] + 1, n) if _is_pair(toks, j)), None)
                if nxt is None or tpid[nxt] != tpid[r[-1]]:
                    merged[-1] = a + r
                    continue
        merged.append(r)

    mentions = []
    last_known = prev.get("family") if prev else None
    for r in merged:
        f = _fam(idx, words(r))
        known = f is not None
        if not known and last_known and _explained(idx, last_known, words(r)):
            known, f = True, last_known
        mentions.append({"start": r[0], "end": r[-1], "known": known,
                         "pieces": {tpid[i] for i in r}})
        if f:
            last_known = f

    allidx = list(range(n))
    if not mentions:
        return _split_pairs(toks, allidx)

    m = len(mentions)
    mat0 = [i for i in allidx if i < mentions[0]["start"]]
    tail = [i for i in allidx if i > mentions[-1]["end"]]
    blocks = [[i for i in allidx if mentions[k]["end"] < i < mentions[k + 1]["start"]]
              for k in range(m - 1)]
    options = []
    for B in blocks:
        bs = set(B)
        opts = {0, len(B)}
        for pos, j in enumerate(B):
            if _is_pair(toks, j, bs):
                opts.add(pos)
                opts.add(pos + 2)
        options.append(sorted(opts, reverse=True))

    def attrish(t):
        return toks[t].text in _ATTR_WORDS

    def chunks_for(cuts):
        chs = []
        for k in range(m):
            span = list(range(mentions[k]["start"], mentions[k]["end"] + 1))
            ch = list(span)
            if k == 0:
                ch = mat0 + ch
            else:
                ch = blocks[k - 1][cuts[k - 1]:] + ch
            if k < m - 1:
                ch = ch + blocks[k][:cuts[k]]
            else:
                ch = ch + tail
            chs.append(sorted(ch))
        return chs

    def score(chs):
        total = 0.0
        for k, ch in enumerate(chs):
            mt = mentions[k]
            chs_ = set(ch)
            pairs = [j for j in ch if _is_pair(toks, j, chs_)]
            npairs = len(pairs)
            if mt["known"]:
                if npairs == 0:
                    total -= 1
                else:
                    total += 1
                    pe = pairs[0] + 1
                    for j in pairs[1:]:
                        between = [t for t in ch if pe < t < j]
                        total += 0.5 if any(attrish(t) for t in between) else -0.5
                        pe = j + 1
            elif npairs:
                total += 0.6 - 0.5 * (npairs - 1)
            if pairs and any(j < mt["start"] for j in pairs) and any(j > mt["end"] for j in pairs):
                total -= 1
            total += 0.3 * sum(1 for j in pairs if tpid[j] in mt["pieces"])
        return total

    best, best_cuts = None, None
    count = 1
    for o in options:
        count *= len(o)
    if count <= 20000:
        import itertools
        for cuts in itertools.product(*options):
            sc = score(chunks_for(cuts))
            if best is None or sc > best + 1e-9:
                best, best_cuts = sc, cuts
    else:
        # greedy, one block at a time
        best_cuts = []
        for k, o in enumerate(options):
            cand = None
            for c in o:
                trial = list(best_cuts) + [c] + [opt[0] for opt in options[k + 1:]]
                sc = score(chunks_for(trial))
                if cand is None or sc > cand[0] + 1e-9:
                    cand = (sc, c)
            best_cuts.append(cand[1])
    out = []
    for k, ch in enumerate(chunks_for(best_cuts)):
        out.extend(_split_pairs(toks, ch, mentions[k]["start"]))
    return out


def _extract_rate(toks: list[Tok]):
    """Owner line: '380 rupaye peti', 'rate 380', '380 ka rate'. Returns
    (rate, rate_unit, (start, end)) for the first rate phrase found."""
    n = len(toks)
    for i, t in enumerate(toks):
        if not t.is_num or t.num is None:
            continue
        nx = toks[i + 1].text if i + 1 < n else None
        nx2 = toks[i + 2].text if i + 2 < n else None
        pv = toks[i - 1].text if i > 0 else None
        pv2 = toks[i - 2].text if i > 1 else None
        span = None
        if nx == "rs" and nx2 not in WALA:
            j = i + 2
            if j < n and toks[j].text in PER_WORDS and j + 1 < n and toks[j + 1].text in COUNT_UNITS | SIZE_UNITS:
                j += 1
            unit = toks[j].text if j < n and toks[j].text in COUNT_UNITS | SIZE_UNITS else None
            span = (i, j + 1 if unit else i + 2, unit)
        elif pv in RATE_WORDS or (pv in KA and pv2 in RATE_WORDS) or pv == "rs" and pv2 in RATE_WORDS:
            start = i - 1 if pv in RATE_WORDS else i - 2
            j = i + 1
            if j < n and toks[j].text == "rs":
                j += 1
            if j < n and toks[j].text in PER_WORDS and j + 1 < n and toks[j + 1].text in COUNT_UNITS:
                j += 1
            unit = toks[j].text if j < n and toks[j].text in COUNT_UNITS else None
            span = (start, j + 1 if unit else j, unit)
        elif nx in KA and nx2 in RATE_WORDS:
            span = (i, i + 3, None)
        elif nx == "per" and nx2 in COUNT_UNITS:
            span = (i, i + 3, nx2)
        elif nx in ("me", "mein", "mai") and i + 1 < n:
            span = (i, i + 2, None)
        if span:
            a, b, unit = span
            return t.num, unit, (a, b)
    return None, None, None


def _has_cancel(words: list[str]) -> bool:
    if any(w in CANCEL_SINGLE for w in words):
        return True
    return any((words[i], words[i + 1]) in CANCEL_PAIRS for i in range(len(words) - 1))


def _strip(toks, drop):
    return [t for t in toks if t.text not in drop]


def _cancel(toks, idx, lines):
    words = [t.text for t in toks]
    drop = CANCEL_SINGLE | {a for a, _ in CANCEL_PAIRS} | {b for _, b in CANCEL_PAIRS} | PRONOUNS
    rest = [t for t in toks if t.text not in drop]
    an = analyse(rest)
    if not an.content and not an.nums and not an.packs and not an.batch:
        if lines:
            lines.pop()
        return
    prev = lines[-1] if lines else None
    ln = build_line(rest, idx, prev) if (an.content or an.nums or an.packs) else None
    fam = ln["family"] if ln else None
    if fam is None and not an.content and prev and prev.get("family"):
        fam = prev["family"]
    removed = False
    for k in range(len(lines) - 1, -1, -1):
        L = lines[k]
        hit = False
        if fam and L.get("family") == fam:
            hit = True
            want = ln["attrs"] if ln else {}
            if want and (want.get("mrp") or want.get("pack")) and L["candidates"]:
                top = idx.by_id.get(L["candidates"][0]["item_id"])
                if want.get("mrp") and top and top.mrp != want["mrp"] and L["attrs"].get("mrp") != want["mrp"]:
                    hit = False
                if want.get("pack") and L["attrs"].get("pack") and L["attrs"]["pack"] != want["pack"]:
                    hit = False
        elif not fam and an.content and set(an.content) & set(L.get("_content") or []):
            hit = True
        if hit:
            lines.pop(k)
            removed = True
    if not removed and fam and an.content:
        # nothing ordered earlier in this message: tell the caller to remove
        # it from the open order
        rm = ln if ln is not None else _item_line(rest, idx)
        if rm is not None and rm.get("family"):
            lines.append(_as_removal(rm, " ".join(words)))
    return removed


def _item_line(toks, idx):
    """A line for an item mention with no quantity (never dropped)."""
    an = analyse(toks)
    fam, N, _ = _family_of(idx, an.content)
    if not fam:
        return None
    res = _resolve(an, idx, fam)
    return {"phrase": " ".join(t.text for t in toks), "qty": None, "unit": None,
            "family": fam,
            "candidates": _score_family(idx, fam, N, res, an.content, an.seq, False),
            "attrs": res["attrs"], "_content": an.content, "_brand": an.content}


def _as_removal(line, phrase=None):
    out = dict(line)
    out["qty"] = None
    out["unit"] = None
    out["remove"] = True
    if phrase:
        out["phrase"] = phrase
    return out


def _replace(toks, idx, lines):
    rest = _strip(toks, REPLACE_WORDS | PRONOUNS | KA | {"ki", "ke"})
    prev = lines[-1] if lines else None
    ln = build_line(rest, idx, None)
    if not prev:
        if ln:
            lines.append(ln)
        return
    an = analyse(rest)
    if ln is None:
        # only an item name with no number: build with family detection only
        fam, N, _ = _family_of(idx, an.content)
        if not fam and not an.content:
            return
        ln = {"family": fam, "candidates": [], "attrs": {"mrp": None, "batch": None, "pack": None},
              "qty": None, "unit": None, "_content": an.content, "_brand": an.content}
        if fam:
            res = _resolve(an, idx, fam)
            ln["candidates"] = _score_family(idx, fam, N, res, an.content, an.seq, False)
            ln["attrs"] = res["attrs"]
    new = dict(prev)
    new["family"] = ln["family"]
    new["candidates"] = ln["candidates"]
    new["attrs"] = ln["attrs"]
    new["_content"], new["_brand"] = ln["_content"], ln.get("_brand", [])
    if ln.get("qty") is not None:
        new["qty"], new["unit"] = ln["qty"], ln["unit"] or prev["unit"]
    new["phrase"] = prev["phrase"] + " | " + " ".join(t.text for t in toks)
    lines[-1] = new


def _merge(left, right, phrase):
    if left is None:
        return right
    if right is None:
        return left
    out = dict(left)
    if right["family"] or right["_content"]:
        for k in ("family", "candidates", "attrs", "_content", "_brand"):
            out[k] = right[k]
    if right["qty"] is not None or right.get("_vague"):
        out["qty"] = right["qty"]
        out["_vague"] = right.get("_vague")
        out["unit"] = right["unit"] or left["unit"]
    elif right["unit"]:
        out["unit"] = right["unit"]
    out["phrase"] = phrase
    return out


def _process_group(pieces, idx, lines, owner):
    words, pid = [], []
    for k, pw in enumerate(pieces):
        words += pw
        pid += [k] * len(pw)
    if not words:
        return
    toks = tag(words)
    tpid, pos = [], 0
    for t in toks:
        tpid.append(pid[min(pos, len(pid) - 1)])
        pos += max(1, len(t.raw))
    rates = []
    if owner:
        for _ in range(8):
            rate, unit, span = _extract_rate(toks)
            if span is None:
                break
            a, b = span
            toks = toks[:a] + [Tok("_rate", raw=["_rate"])] + toks[b:]
            tpid = tpid[:a] + [tpid[a]] + tpid[b:]
            rates.append((rate, unit))
    # in-message correction "X nahi Y": later statement wins
    parts, cur = [], []
    for i, t in enumerate(toks):
        if t.text in CORRECTION_WORDS:
            if cur:
                parts.append(cur)
            cur = []
        else:
            cur.append(i)
    if cur:
        parts.append(cur)
    phrase_all = " ".join(t.text for t in toks if t.text != "_rate")
    group = []      # (line, [token indices])
    for pn, part in enumerate(parts):
        ptoks = [toks[i] for i in part]
        ppid = [tpid[i] for i in part]
        start_prev = group[-1][0] if group else (lines[-1] if lines else None)
        built = []
        for ch in _chunk(ptoks, ppid, idx, start_prev):
            prev = built[-1][0] if built else start_prev
            ln = build_line([ptoks[i] for i in ch], idx, prev)
            if ln is not None:
                ln["phrase"] = " ".join(ptoks[i].text for i in ch if ptoks[i].text != "_rate")
                built.append((ln, [part[i] for i in ch]))
        if not built and len(parts) > 1 and pn < len(parts) - 1:
            # "Parle-G nahi Monaco": keep the named item so the swap is seen
            il = _item_line(ptoks, idx)
            if il is not None:
                built.append((il, list(part)))
        if pn > 0 and group and built:
            last, lidx = group[-1]
            right = built[0][0]
            swap = last.get("family") and not last.get("remove") and (
                (right.get("family") and right["family"] != last["family"])
                or (right.get("family") is None and right.get("_content")))
            if swap:
                # "Parle-G nahi Monaco do peti": Monaco replaces Parle-G
                if right["qty"] is None and not right.get("_vague"):
                    right["qty"], right["unit"] = last["qty"], last["unit"]
                group[-1] = (_as_removal(last), lidx)
                group.extend(built)
            else:
                group[-1] = (_merge(last, right, phrase_all), lidx + built[0][1])
                group.extend(built[1:])
        else:
            group.extend(built)
    if owner:
        for ln, _ in group:
            ln.setdefault("rate", None)
            ln.setdefault("rate_unit", None)
        rpos = [i for i, t in enumerate(toks) if t.text == "_rate"]
        for (rate, unit), r in zip(rates, rpos):
            target = None
            for ln, ix in group:
                if r in ix:
                    target = ln
            if target is None:
                before = [ln for ln, ix in group if ix and min(ix) < r]
                target = before[-1] if before else (group[0][0] if group else (lines[-1] if lines else None))
            if target is not None and target.get("rate") is None:
                target["rate"], target["rate_unit"] = rate, unit
    lines.extend(ln for ln, _ in group)


def _process(seg_words, idx, lines, owner):
    group = []
    for piece in _pieces(seg_words):
        words = piece
        if _has_cancel(words):
            _process_group(group, idx, lines, owner)
            group = []
            _cancel(tag(words), idx, lines)
        elif any(w in REPLACE_WORDS for w in words):
            _process_group(group, idx, lines, owner)
            group = []
            _replace(tag(words), idx, lines)
        else:
            group.append(piece)
    _process_group(group, idx, lines, owner)


_HAZAAR = re.compile(r"\b(ek|do|teen|tin|chaar|char|paanch|\d{1,2})\s+haz(?:aa?r|ar)\b",
                     re.I)
_MONEY = re.compile(r"\b(rs|rupa?ye?|rupees?|paise|cash|upi|diye|bheje|ka|ki|ke)\b", re.I)


def _jar_not_thousand(text: str, catalog: list) -> str:
    """Whisper hears "do jar" as "do hazaar". Only for items sold by the jar,
    and never when money words are near, so "do hazaar cash diye" stays 2000."""
    fams = {i["family"] for i in catalog if "jar" in (i.get("units") or {})}
    if not fams or not _HAZAAR.search(text):
        return text

    def fix(m):
        near = text[max(0, m.start() - 40):m.end() + 40].lower()
        after = text[m.end():m.end() + 12]
        if _MONEY.search(after) or not any(f in near for f in fams):
            return m.group(0)
        return f"{m.group(1)} jar"
    return _HAZAAR.sub(fix, text)


def parse_lines(text: str, catalog: list, owner: bool = False) -> list[dict]:
    """Internal entry: lines including private keys (prefixed with _)."""
    idx = get_index(catalog)
    if not owner:
        text = _jar_not_thousand(text or "", catalog)
    lines: list[dict] = []
    for seg in _hard_segments(norm_breaks(text)):
        _process(seg, idx, lines, owner)
    if owner:
        for ln in lines:
            ln.setdefault("rate", None)
            ln.setdefault("rate_unit", None)
    return lines


def public(line: dict, owner: bool = False) -> dict:
    out = {"phrase": line["phrase"], "qty": line["qty"], "unit": line["unit"],
           "family": line["family"], "candidates": list(line["candidates"]),
           "attrs": dict(line["attrs"])}
    if line.get("remove"):
        out["remove"] = True
    if line.get("_vague"):
        out["vague"] = True         # "do-teen peti": a range, not a number
    if owner:
        out["rate"] = line.get("rate")
        out["rate_unit"] = line.get("rate_unit")
    return out


_PARSED: OrderedDict = OrderedDict()


def parse_order(text: str, catalog: list) -> list[dict]:
    """One dict per order line; see module docstring and CONTRACTS.md."""
    # Several handlers look at the same message in turn, so remember recent
    # results. Callers edit the lines they get, hence the copy.
    key = (text, _fingerprint(catalog))
    hit = _PARSED.get(key)
    if hit is None:
        hit = [public(l) for l in parse_lines(text, catalog)]
        _PARSED[key] = hit
        if len(_PARSED) > 256:
            _PARSED.popitem(last=False)
    else:
        _PARSED.move_to_end(key)
    return copy.deepcopy(hit)
