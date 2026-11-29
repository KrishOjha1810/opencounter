"""Match supplier bill rows to our own stock items and units.

Order (CONTRACTS.md app/ocr): exact supplier alias (sure); then attributes
read from the printed name (pack size 70G / 12X70G / 1KG / 250ML, MRP 10/- or
RS 10, NEW/OLD pack, pieces per case 72N) and the HSN prefix; then rapidfuzz
token_set_ratio. Score bands from PLAN 17.7: +5 per agreeing attribute,
-30 per conflicting one; sure at >= 85 with a 10 point lead and no conflict,
ask below 60 or when the second is within 10, check otherwise.
"""
import re

from rapidfuzz import fuzz

from .text import compact, default_vocab, prune_vocab, respace

CASE_UNITS = {"CS", "CTN", "CASE", "CAS", "CRT", "CRATE", "CTNS", "CASES"}
BOX_UNITS = {"BOX", "BX", "BOXES"}
PIECE_UNITS = {"PCS", "PC", "NOS", "NO", "EA", "PKT", "PKTS", "PIECE", "PIECES"}
DOZEN_UNITS = {"DZ", "DOZ", "DOZEN"}
COLD_DRINK_HSN = ("2202", "2201")

SURE, GAP, ASK = 85, 10, 60


def raw_norm(text) -> str:
    """Key for supplier_aliases: lower-case letters and digits only.

    Spaces and punctuation are dropped because OCR keeps or drops them at
    random ('MAGGI MASALA 4X70G' and 'MAGGIMASALA4X70G' are one line)."""
    t = str(text or "").lower().replace("/-", "")
    return compact(t)


# ---------------------------------------------------------------- attributes

_SIZE_RE = re.compile(r"(?<![\d.])(?:(\d+)\s*[x\*]\s*)?(\d+(?:\.\d+)?)\s*(kgs?|kg|gms?|gm|g|ml|ltrs?|ltr|litre|l)(?![a-z])",
                      re.I)


def _size(text):
    """('multi', grams-or-ml, 'w'|'v') for the first pack size in text, else None."""
    for m in _SIZE_RE.finditer(text):
        n = int(m.group(1)) if m.group(1) else 1
        v = float(m.group(2))
        u = m.group(3).lower()
        if u.startswith("k"):
            return (n, v * 1000, "w")
        if u.startswith("g"):
            return (n, v, "w")
        if u.startswith("m"):
            return (n, v, "v")
        return (n, v * 1000, "v")
    return None


def attrs_from_raw(raw):
    t = respace(str(raw or "")).upper()
    a = {}
    s = _size(t)
    if s:
        a["size"] = s
    m = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*/-|\b(?:RS\.?|MRP)\s*(\d+(?:\.\d+)?)", t)
    if m:
        a["mrp"] = float(m.group(1) or m.group(2))
    m = re.search(r"(?<![\d.X])(\d{1,3})\s*N\b", t)
    if m:
        a["count"] = int(m.group(1))
    if re.search(r"\bNEW\b", t):
        a["batch"] = "new"
    elif re.search(r"\bOLD\b", t):
        a["batch"] = "old"
    return a


def attrs_from_item(item):
    a = {}
    s = _size(item.get("tally_name", ""))
    if s:
        a["size"] = s
    if item.get("mrp") is not None:
        a["mrp"] = float(item["mrp"])
    if item.get("mrp_batch"):
        a["batch"] = item["mrp_batch"]
    return a


def compare(raw_a, item, hsn=None):
    """(agree, conflict) counts between a printed line and one item."""
    ia = attrs_from_item(item)
    agree = conflict = 0
    if "size" in raw_a and "size" in ia:
        if raw_a["size"] == ia["size"]:
            agree += 1
        else:
            conflict += 1
    if "mrp" in raw_a and "mrp" in ia:
        if abs(raw_a["mrp"] - ia["mrp"]) < 0.01:
            agree += 1
        else:
            conflict += 1
    if "batch" in raw_a and "batch" in ia:
        if raw_a["batch"] == ia["batch"]:
            agree += 1
        else:
            conflict += 1
    if "count" in raw_a:
        packs = [v for v in (item.get("units") or {}).values() if v > 1]
        if raw_a["count"] in packs:
            agree += 1
    ih = str(item.get("hsn") or "")
    if hsn and ih:
        n = min(4, len(ih), len(hsn))
        if hsn[:n] == ih[:n]:
            agree += 1
        else:
            conflict += 1
    return agree, conflict


# ---------------------------------------------------------------- units

def map_unit(supplier_unit, item):
    """(unit_word, base units per supplier unit) for a supplier's unit on our item."""
    units = item.get("units") or {}
    u = (supplier_unit or "").upper().rstrip(".")
    base_word = str(item.get("base_unit") or "pcs").lower()
    cold = str(item.get("hsn") or "").startswith(COLD_DRINK_HSN)
    if u in CASE_UNITS:
        order = (["crate", "peti"] if cold or u in ("CRT", "CRATE") else ["peti"]) + ["box", "bora", "katta"]
    elif u in BOX_UNITS:
        order = ["box", "peti"]
    elif u in DOZEN_UNITS:
        if "dozen" in units:
            return "dozen", units["dozen"]
        return base_word, 12
    elif u in PIECE_UNITS or u in ("KG", "KGS", "LTR") or not u:
        return base_word, 1
    else:
        order = ["peti", "box"]
    for w in order:
        if w in units:
            return w, units[w]
    big = max(units.items(), key=lambda kv: kv[1]) if units else (base_word, 1)
    return big[0], big[1]


# ---------------------------------------------------------------- matching

def _item_texts(item):
    return [item.get("tally_name", "")] + list(item.get("aliases") or [])


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower().replace("/-", " ")).strip()


def catalog_vocab(catalog):
    words = set(default_vocab())
    for it in catalog:
        for s in _item_texts(it) + [it.get("spoken", "")]:
            words.update(re.findall(r"[a-z]+", str(s).lower()))
    return prune_vocab(words)


def score_items(raw, catalog, hsn=None, vocab=None):
    """All items scored for one printed line, best first: [(score, item, agree, conflict)]."""
    spaced = _norm(respace(raw, vocab))
    ra = attrs_from_raw(raw)
    out = []
    for it in catalog:
        txt = max(fuzz.token_set_ratio(spaced, _norm(s)) for s in _item_texts(it) if s)
        agree, conflict = compare(ra, it, hsn)
        out.append((txt + 5 * agree - 30 * conflict, it, agree, conflict))
    out.sort(key=lambda x: -x[0])
    return out


def match_rows(rows, supplier_id, catalog, supplier_aliases=None):
    """Add item_id, unit_word, base_qty, confidence, candidates to each row.

    rows: read_bill()["rows"]. catalog: db.items() shape (id, tally_name, mrp,
    mrp_batch, hsn, rate, base_unit, units, aliases). supplier_aliases:
    {raw_norm: {"item_id", "unit_word", "base_qty_per_unit"}} for this supplier.
    """
    aliases = supplier_aliases or {}
    by_id = {it["id"]: it for it in catalog}
    vocab = catalog_vocab(catalog)
    out = []
    for r in rows:
        r = dict(r)
        key = raw_norm(r.get("raw_text"))
        r["note"] = None
        al = aliases.get(key)
        if al and al.get("item_id") in by_id:
            it = by_id[al["item_id"]]
            unit_word, per = map_unit(r.get("unit"), it)
            u = (r.get("unit") or "").upper()
            if al.get("unit_word") and al.get("base_qty_per_unit") and u not in PIECE_UNITS:
                unit_word, per = al["unit_word"], float(al["base_qty_per_unit"])
            r.update(item_id=it["id"], unit_word=unit_word, confidence="sure",
                     candidates=[{"item_id": it["id"], "score": 110}])
            r["base_qty"] = _base(r.get("qty"), per)
            out.append(r)
            continue
        scored = score_items(r.get("raw_text") or "", catalog, r.get("hsn"), vocab)
        top = scored[0] if scored else None
        second = scored[1][0] if len(scored) > 1 else 0
        r["candidates"] = [{"item_id": it["id"], "score": round(float(s), 1)}
                           for s, it, _, _ in scored[:3]]
        if not top or top[0] < ASK:
            r.update(item_id=None, unit_word=None, base_qty=None, confidence="ask")
            out.append(r)
            continue
        s, it, agree, conflict = top
        if top[0] - second < GAP:
            conf = "ask"
        elif s >= SURE and conflict == 0:
            conf = "sure"
        else:
            conf = "check"
        unit_word, per = map_unit(r.get("unit"), it)
        # the rate tells us how many pieces the supplier's case really holds
        if conf == "sure" and r.get("rate") and it.get("rate"):
            implied = float(r["rate"]) / float(it["rate"])
            if not (0.8 * per <= implied <= 1.25 * per):
                conf = "check"
                r["note"] = f"rate suggests {implied:.0f} per {r.get('unit') or 'unit'}, we have {per:g}"
        if conf == "ask":
            r.update(item_id=None, unit_word=None, base_qty=None, confidence="ask")
        else:
            r.update(item_id=it["id"], unit_word=unit_word, base_qty=_base(r.get("qty"), per),
                     confidence=conf)
        out.append(r)
    return out


def _base(qty, per):
    if qty is None:
        return None
    v = float(qty) * float(per)
    return float(round(v)) if abs(v - round(v)) < 1e-6 else round(v, 3)


def catalog_from_seed():
    """The seed catalogue in db.items() shape, for tests and offline use."""
    from app.seed import data
    out = []
    for (iid, tname, fam, spoken, mrp, batch, hsn, gst, rate, base, units,
         aliases, opening, lead) in data.ITEMS:
        out.append({"id": iid, "tally_name": tname, "family": fam, "spoken": spoken, "mrp": mrp,
                    "mrp_batch": batch, "hsn": hsn, "gst_rate": gst, "rate": rate,
                    "base_unit": base, "units": units, "aliases": aliases})
    return out
