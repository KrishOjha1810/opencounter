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
"""
from .index import (KA, WALA, CatalogIndex, analyse, coverage, get_index,
                    size_key, size_label, tok_sim, _cvariants)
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
        s = max(0.0, min(100.0, s))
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
def _segments(s: str) -> list[list[str]]:
    segs, cur = [], []
    for t in s.split():
        if t in SPLIT_WORDS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _pair_split(toks: list[Tok], idx) -> list[list[Tok]]:
    """Split "Surf 1 peti Maggi 2 peti" into one chunk per quantity."""
    pairs = []
    for i in range(len(toks) - 1):
        if toks[i].is_num and toks[i + 1].text in COUNT_UNITS:
            pairs.append(i)
    if len(pairs) < 2:
        return [toks]
    bounds = [(p, p + 2) for p in pairs]
    gaps = [toks[:bounds[0][0]]]
    for k in range(len(bounds) - 1):
        gaps.append(toks[bounds[k][1]:bounds[k + 1][0]])
    gaps.append(toks[bounds[-1][1]:])
    pair_toks = [toks[a:b] for a, b in bounds]
    m = len(pairs)
    item_first = []
    for k in range(m):
        ch = gaps[k] + pair_toks[k]
        if k == m - 1:
            ch = ch + gaps[m]
        item_first.append(ch)
    qty_first = []
    for k in range(m):
        ch = pair_toks[k] + gaps[k + 1]
        if k == 0:
            ch = gaps[0] + ch
        qty_first.append(ch)

    def fams(chunks):
        n = 0
        for ch in chunks:
            f, _, _ = _family_of(idx, analyse(ch).content)
            n += f is not None
        return n
    fi, qf = fams(item_first), fams(qty_first)
    if fi > qf:
        return item_first
    if qf > fi:
        return qty_first
    lead, _, _ = _family_of(idx, analyse(gaps[0]).content)
    return item_first if lead else qty_first


def _extract_rate(toks: list[Tok]):
    """Owner line: '380 rupaye peti', 'rate 380', '380 ka rate'. Returns
    (rate, rate_unit, remaining toks)."""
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
            return t.num, unit, toks[:a] + toks[b:]
    return None, None, toks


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
    return removed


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


def _process(seg_words, idx, lines, owner):
    toks = tag(seg_words)
    rate = rate_unit = None
    if owner:
        rate, rate_unit, toks = _extract_rate(toks)
        if rate is not None and not analyse(toks).content and not any(
                x["kind"] == "qty" for x in analyse(toks).nums):
            if lines and lines[-1].get("rate") is None:
                lines[-1]["rate"], lines[-1]["rate_unit"] = rate, rate_unit
                return
    words = [t.text for t in toks]
    if not words:
        return
    if _has_cancel(words):
        _cancel(toks, idx, lines)
        return
    if any(w in REPLACE_WORDS for w in words):
        _replace(toks, idx, lines)
        return
    # in-segment correction "X nahi Y"
    cut = [i for i, w in enumerate(words) if w in CORRECTION_WORDS]
    if cut:
        parts, last = [], 0
        for c in cut:
            parts.append(toks[last:c])
            last = c + 1
        parts.append(toks[last:])
        parts = [p for p in parts if p]
        if parts:
            prev = lines[-1] if lines else None
            cur = None
            for p in parts:
                ln = build_line(p, idx, cur or prev)
                cur = _merge(cur, ln, " ".join(t.text for t in toks))
            if cur is not None:
                if owner:
                    cur.setdefault("rate", rate)
                    cur.setdefault("rate_unit", rate_unit)
                lines.append(cur)
        return
    for chunk in _pair_split(toks, idx):
        prev = lines[-1] if lines else None
        ln = build_line(chunk, idx, prev)
        if ln is not None:
            if owner:
                ln["rate"], ln["rate_unit"] = rate, rate_unit
                rate = rate_unit = None
            lines.append(ln)


def parse_lines(text: str, catalog: list, owner: bool = False) -> list[dict]:
    """Internal entry: lines including private keys (prefixed with _)."""
    idx = get_index(catalog)
    lines: list[dict] = []
    for seg in _segments(norm_breaks(text)):
        _process(seg, idx, lines, owner)
    return lines


def public(line: dict, owner: bool = False) -> dict:
    out = {"phrase": line["phrase"], "qty": line["qty"], "unit": line["unit"],
           "family": line["family"], "candidates": list(line["candidates"]),
           "attrs": dict(line["attrs"])}
    if owner:
        out["rate"] = line.get("rate")
        out["rate_unit"] = line.get("rate_unit")
    return out


def parse_order(text: str, catalog: list) -> list[dict]:
    """One dict per order line; see module docstring and CONTRACTS.md."""
    return [public(l) for l in parse_lines(text, catalog)]
