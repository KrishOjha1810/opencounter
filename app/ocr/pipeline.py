"""Supplier bill photo to rows.

Default engine is RapidOCR (local, CPU, no key). It gives text boxes; we
straighten them, group them into rows by y-centre, find the table header to
learn where each column sits, read each row, and then check the numbers:
qty x rate must be within 1% of amount, and the rows must add up to the
taxable value and, with the taxes, to the printed grand total.

Optional: OC_VISION=gemini with GEMINI_API_KEY sends the photo to Gemini with
a JSON schema; its rows go through the same checks. Any Gemini failure falls
back to RapidOCR.
"""
import base64
import json
import math
import os
import re
import statistics
import threading
import time
from datetime import date

from .text import UNIT_WORDS, lost_leading_digits, parse_number, respace

_ENGINE = None
_ENGINE_LOCK = threading.Lock()

GST_RATES = {0.0, 0.1, 0.25, 3.0, 5.0, 12.0, 18.0, 28.0, 40.0}

HEADER_KEYS = [
    ("sr", ["sr.no", "srno", "s.no", "sno", "sr", "sl"]),
    ("desc", ["itemdescription", "description", "particulars", "particular", "product", "item"]),
    ("hsn", ["hsn/sac", "hsncode", "hsn", "sac"]),
    ("qty", ["quantity", "qty"]),
    ("unit", ["unit", "uom", "pack"]),
    ("rate", ["rate", "price"]),
    ("gst", ["gst%", "gst", "tax%"]),
    ("amount", ["amount", "taxablevalue", "value", "total"]),
]
FOOTER_RE = re.compile(r"taxable|subtotal|sub-total|cgst|sgst|igst|roundoff|round|grandtotal|"
                       r"nettotal|netamount|totalamount|invoicetotal|billamount|^total", re.I)
UNIT_RE = re.compile(r"^(\d+(?:\.\d+)?)?\s*(" + "|".join(sorted(UNIT_WORDS, key=len, reverse=True))
                     + r")\.?$", re.I)
MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
GSTIN_RE = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]")


# ---------------------------------------------------------------- engine

def engine():
    """Lazily created RapidOCR singleton (model load takes about a second)."""
    global _ENGINE
    if _ENGINE is None:
        with _ENGINE_LOCK:
            if _ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR
                _ENGINE = RapidOCR(use_cls=False, rec_batch_num=16)
    return _ENGINE


def ready() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- geometry

def _token(box, text, score=1.0):
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    return {"text": str(text).strip(), "x0": min(xs), "x1": max(xs), "y0": min(ys),
            "y1": max(ys), "cx": sum(xs) / 4, "cy": sum(ys) / 4, "h": max(ys) - min(ys),
            "score": float(score), "box": [list(map(float, p)) for p in box]}


def skew_angle(tokens):
    """Median slope (radians) of the top edge of long text boxes."""
    angles = []
    for t in tokens:
        b = t.get("box")
        if not b:
            continue
        dx, dy = b[1][0] - b[0][0], b[1][1] - b[0][1]
        if dx > 4 * max(t["h"] * 0.5, 1) and dx > 60:
            angles.append(math.atan2(dy, dx))
    if len(angles) < 5:
        return 0.0
    return statistics.median(angles)


def deskew(tokens, angle, cx=0.0, cy=0.0):
    """Rotate token geometry by -angle so printed rows become horizontal."""
    if abs(angle) < 0.002:
        return tokens
    c, s = math.cos(-angle), math.sin(-angle)
    out = []
    for t in tokens:
        pts = [((x - cx) * c - (y - cy) * s + cx, (x - cx) * s + (y - cy) * c + cy)
               for x, y in t["box"]]
        nt = _token(pts, t["text"], t["score"])
        # the rotated quad is still a little tilted; keep the true text height
        nt["h"] = min(nt["h"], math.dist(pts[0], pts[3]) or nt["h"])
        out.append(nt)
    return out


def cluster_rows(tokens, tol=0.6):
    """Group tokens into printed rows by y-centre.

    A token joins the current row when its y-centre is within tol x the
    median token height of the row's running mean y-centre. Each row comes
    back sorted left to right.
    """
    if not tokens:
        return []
    hs = sorted(t["h"] for t in tokens if t["h"] > 0) or [10]
    lim = tol * hs[len(hs) // 2]
    rows, cur = [], []
    for t in sorted(tokens, key=lambda t: t["cy"]):
        if cur and abs(t["cy"] - sum(x["cy"] for x in cur) / len(cur)) > lim:
            rows.append(sorted(cur, key=lambda t: t["x0"]))
            cur = []
        cur.append(t)
    if cur:
        rows.append(sorted(cur, key=lambda t: t["x0"]))
    return rows


def split_words(tok):
    """Split a token into words with x ranges interpolated by character index.

    '5% 5,952.00' becomes two words; '40%1,257.60' also splits after the %."""
    text = re.sub(r"%(?=\S)", "% ", tok["text"])
    if " " not in text.strip():
        return [dict(tok, text=text.strip())]
    n = max(len(text), 1)
    span = tok["x1"] - tok["x0"]
    out = []
    for m in re.finditer(r"\S+", text):
        w = dict(tok)
        w["text"] = m.group()
        w["x0"] = tok["x0"] + span * m.start() / n
        w["x1"] = tok["x0"] + span * m.end() / n
        w["cx"] = (w["x0"] + w["x1"]) / 2
        out.append(w)
    return out


def row_text(row):
    return " ".join(t["text"] for t in row)


# ---------------------------------------------------------------- header / columns

def find_header(rows):
    """Index of the table header row and its column spans, or (None, None)."""
    best = (0, None, None)
    for i, row in enumerate(rows[:-1]):
        cols = _header_cols(row)
        if i + 1 < len(rows) and 2 <= len(cols) < 6:  # header split over two OCR rows
            merged = _header_cols(sorted(row + rows[i + 1], key=lambda t: t["x0"]))
            if len(merged) > len(cols) and not any(_is_money(t["text"]) for t in rows[i + 1]):
                cols = merged
        names = {c[0] for c in cols}
        if len(names) >= 4 and "amount" in names and ("qty" in names or "rate" in names):
            if len(names) > best[0]:
                best = (len(names), i, cols)
    return best[1], best[2]


def _header_cols(row):
    found = {}
    for tok in row:
        raw = tok["text"]
        low = re.sub(r"\s+", "", raw.lower())
        if not low:
            continue
        span = tok["x1"] - tok["x0"]
        pos, last_end = 0, 0
        while pos < len(low):
            hit = None
            starts = pos == 0 or pos == last_end or not low[pos - 1].isalpha()
            for name, keys in HEADER_KEYS if starts else []:
                for k in keys:
                    if low.startswith(k, pos) and name not in found and _key_ends(low, pos + len(k)):
                        if hit is None or len(k) > len(hit[1]):
                            hit = (name, k)
            if hit:
                name, k = hit
                x0 = tok["x0"] + span * pos / len(low)
                x1 = tok["x0"] + span * (pos + len(k)) / len(low)
                found[name] = (x0, x1)
                pos += len(k)
                last_end = pos
            else:
                pos += 1
    return sorted(((n, x0, x1) for n, (x0, x1) in found.items()), key=lambda c: c[1])


_ALL_KEYS = [k for _, ks in HEADER_KEYS for k in ks]


def _key_ends(low, end):
    """A header word must end there ('gst' in 'gstin' is not a header) unless
    another header word follows straight on ('gst%amount')."""
    if end >= len(low) or not low[end].isalpha():
        return True
    return any(low.startswith(k, end) for k in _ALL_KEYS)


def assign_columns(words, cols):
    """Assign each word to the header column whose band holds its centre."""
    bounds = []
    for a, b in zip(cols, cols[1:]):
        bounds.append((a[2] + b[1]) / 2)
    out = {c[0]: [] for c in cols}
    for w in words:
        k = 0
        while k < len(bounds) and w["cx"] > bounds[k]:
            k += 1
        out[cols[k][0]].append(w)
    return out


# ---------------------------------------------------------------- row parsing

def _is_money(s):
    return bool(re.fullmatch(r"[-+]?[\d,]*\d\.\d{1,2}", s.strip().replace(" ", "")))


def _num_join(words):
    """Numeric cell: join split pieces without spaces ('2' + ',224.00')."""
    return "".join(w["text"] for w in words).replace(" ", "")


def parse_row_columns(words, cols):
    cells = assign_columns(words, cols)
    get = lambda k: cells.get(k, [])  # noqa: E731
    desc = " ".join(w["text"] for w in get("desc"))
    if "sr" not in cells and get("desc"):  # a leading serial number in the desc band
        desc = re.sub(r"^\d{1,3}[.)]?\s+", "", desc)
    hsn = re.sub(r"\D", "", "".join(w["text"] for w in get("hsn"))) or None
    qty_txt = " ".join(w["text"] for w in get("qty"))
    unit_txt = " ".join(w["text"] for w in get("unit")).strip()
    qty, unit = None, unit_txt.upper().rstrip(".") or None
    m = re.match(r"^\s*([\d.,]+)\s*([A-Za-z]+)?\.?\s*$", qty_txt)
    if m:
        qty = parse_number(m.group(1))
        if m.group(2) and not unit:
            unit = m.group(2).upper()
    rate_raw = _num_join(get("rate"))
    amt_raw = _num_join(get("amount"))
    gst = parse_number(_num_join(get("gst")))
    return {"raw_text": desc.strip(), "hsn": hsn, "qty": qty, "unit": unit,
            "rate": parse_number(rate_raw), "gst_rate": gst, "amount": parse_number(amt_raw),
            "_raw": {"rate": rate_raw, "amount": amt_raw}}


def parse_row_tokens(words):
    """Header-free fallback: classify each word by what it looks like."""
    ws = [w["text"] for w in words]
    if ws and re.fullmatch(r"\d{1,3}[.)]?", ws[0]):
        ws = ws[1:]
    money = [i for i, s in enumerate(ws) if _is_money(s)]
    amount = rate = gst = qty = unit = hsn = None
    amt_raw = rate_raw = ""
    end = len(ws)
    if money:
        amt_raw = ws[money[-1]]
        amount = parse_number(amt_raw)
        end = money[-1]
        if len(money) >= 2:
            rate_raw = ws[money[-2]]
            rate = parse_number(rate_raw)
            end = money[-2]
    for i in range(end, len(ws)):
        s = ws[i]
        if s.endswith("%") or (parse_number(s) in GST_RATES and i not in money):
            gst = parse_number(s)
    first_num = end
    for i in range(end - 1, -1, -1):
        s = ws[i]
        um = UNIT_RE.match(s)
        if um and unit is None:
            unit = um.group(2).upper()
            if um.group(1):
                qty = parse_number(um.group(1))
                first_num = i
            continue
        if qty is None and re.fullmatch(r"\d+(?:\.\d+)?", s) and not re.fullmatch(r"\d{4}|\d{6}|\d{8}", s):
            qty = parse_number(s)
            first_num = i
            continue
        if hsn is None and re.fullmatch(r"\d{4}|\d{6}|\d{8}", s):
            hsn = s
            first_num = i
            continue
        break
    desc = " ".join(ws[:first_num])
    return {"raw_text": desc.strip(), "hsn": hsn, "qty": qty, "unit": unit, "rate": rate,
            "gst_rate": gst, "amount": amount, "_raw": {"rate": rate_raw, "amount": amt_raw}}


def _digits(v):
    return re.sub(r"\D", "", f"{v:.2f}")


def check_row(r):
    """Set r['ok'] (qty x rate within 1% of amount); repair clipped digits.

    Repairs are only taken when the other two fields agree exactly:
    a dropped decimal point, or leading digits lost at a column rule
    (',257.60' when qty x rate is 1,257.60)."""
    q, rt, a = r.get("qty"), r.get("rate"), r.get("amount")
    raw = r.pop("_raw", {}) or {}
    r["repaired"] = []

    def close(x, y):
        return x is not None and y is not None and y != 0 and abs(x - y) <= 0.01 * abs(y)

    if q and rt and a and close(q * rt, a):
        r["ok"] = True
        return r
    if q and rt:
        exp = round(q * rt, 2)
        if a is not None and (close(a / 100, exp) or
                              (lost_leading_digits(raw.get("amount", "")) or a < exp) and
                              _digits(exp).endswith(_digits(a)) and a > 0):
            r["amount"] = exp
            r["repaired"].append("amount")
            r["ok"] = True
            return r
    if q and a:
        exp = round(a / q, 2)
        if rt is not None and (close(rt / 100, exp) or
                               (rt < exp and _digits(exp).endswith(_digits(rt)) and rt > 0)):
            r["rate"] = exp
            r["repaired"].append("rate")
            r["ok"] = True
            return r
    if rt and a and (q is None or q == 0):
        exp = a / rt
        if abs(exp - round(exp)) < 0.01 and round(exp) > 0:
            r["qty"] = float(round(exp))
            r["repaired"].append("qty")
            r["ok"] = False  # derived, not independently checked
            return r
    r["ok"] = False
    return r


def _score(r):
    s = sum(r.get(k) is not None for k in ("qty", "rate", "amount", "unit", "hsn", "gst_rate"))
    return (r.get("ok", False), s)


# ---------------------------------------------------------------- page fields

def _right_number(row):
    for t in reversed(row):
        for w in reversed(split_words(t)):
            v = parse_number(w["text"])
            if v is not None and not w["text"].endswith("%") and ("." in w["text"] or "," in w["text"]):
                return v
    return None


def parse_date(text):
    m = re.search(r"(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{2,4})", text)
    if m:
        d, mo, y = (int(g) for g in m.groups())
    else:
        m = re.search(r"(\d{1,2})[\s\-/]*([A-Za-z]{3})[A-Za-z]*[\s\-/,]*(\d{2,4})", text)
        if not m or m.group(2).lower() not in MONTHS:
            return None
        d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        try:
            return date(y, d, mo).isoformat()
        except ValueError:
            return None


def clean_invoice_no(s):
    """Upper-case; in a mostly-letter segment read 0 as O ('0sE/1187' -> 'OSE/1187')."""
    parts = re.split(r"([/\-])", s.upper())
    out = []
    for p in parts:
        letters = sum(c.isalpha() for c in p)
        if letters and letters >= sum(c.isdigit() for c in p):
            p = p.replace("0", "O")
        out.append(p)
    return "".join(out)


def page_fields(rows, height):
    texts = [row_text(r) for r in rows]
    out = {"supplier_name": None, "supplier_gstin": None, "invoice_no": None, "invoice_date": None}
    for t in texts:
        c = re.sub(r"\s+", "", t)
        if out["invoice_no"] is None:
            m = re.search(r"(?:invoice|inv|bill)\.?(?:no|number|#)\.?[:\-]?([A-Za-z0-9][A-Za-z0-9/\-]*)",
                          c, re.I)
            if m:
                out["invoice_no"] = clean_invoice_no(m.group(1))
        if out["invoice_date"] is None and re.search(r"date|dt\.", c, re.I):
            out["invoice_date"] = parse_date(c[re.search(r"date|dt\.", c, re.I).end():])
        if out["supplier_gstin"] is None:
            m = GSTIN_RE.search(c.upper())
            if m:
                out["supplier_gstin"] = m.group()
    if out["invoice_date"] is None:
        for t in texts:
            d = parse_date(t)
            if d:
                out["invoice_date"] = d
                break
    # supplier name: the tallest mostly-letters line near the top
    skip = re.compile(r"invoice|gstin|bill\s*to|original|duplicate|phone|ph:|state|date|"
                      r"cash|credit|memo|^for\b", re.I)
    cands = []
    for r in rows:
        if r[0]["cy"] > 0.3 * height:
            break
        for t in r:
            letters = sum(ch.isalpha() for ch in t["text"])
            if letters >= 4 and letters >= 0.7 * len(t["text"].replace(" ", "")) and not skip.search(t["text"]):
                cands.append(t)
    if cands:
        top = max(cands, key=lambda t: (t["h"], -t["cy"]))
        name = top["text"]
        key = re.sub(r"[^a-z]", "", name.lower())
        for t in texts:  # the signature line "For Shree Ganesh Agencies" keeps its spaces
            m = re.match(r"\s*for\s*(.+)$", t, re.I)
            if m and re.sub(r"[^a-z]", "", m.group(1).lower()) == key:
                name = m.group(1)
                break
        out["supplier_name"] = respace(name).strip()
    return out


def footer_fields(rows):
    f = {"taxable": None, "cgst": None, "sgst": None, "igst": None, "round_off": None,
         "printed_total": None}
    for r in rows:
        c = re.sub(r"[\s.:]", "", row_text(r).lower())
        v = _right_number(r)
        if v is None:
            continue
        if "grandtotal" in c or "nettotal" in c or "netamount" in c or "invoicetotal" in c \
                or "totalamount" in c or "billamount" in c or "netpayable" in c:
            f["printed_total"] = v
        elif "taxable" in c or "subtotal" in c:
            f["taxable"] = v
        elif "cgst" in c:
            f["cgst"] = v
        elif "sgst" in c or "utgst" in c:
            f["sgst"] = v
        elif "igst" in c:
            f["igst"] = v
        elif "round" in c:
            f["round_off"] = v
        elif re.search(r"(?<!items)total", c) and "items" not in c and f["printed_total"] is None:
            f["printed_total"] = v
    return f


def check_totals(rows, foot):
    """rows_total vs taxable (Rs 1) and taxable + taxes + round off vs grand total (Rs 1)."""
    rows_total = round(sum(r["amount"] or 0 for r in rows), 2)
    checks = []
    if foot.get("taxable") is not None:
        checks.append(abs(rows_total - foot["taxable"]) <= 1.0)
    pt = foot.get("printed_total")
    if pt is not None:
        base = foot["taxable"] if foot.get("taxable") is not None else rows_total
        taxes = [foot.get(k) for k in ("cgst", "sgst", "igst")]
        if any(t is not None for t in taxes):
            tax = sum(t or 0 for t in taxes)
        else:
            tax = sum((r["amount"] or 0) * (r.get("gst_rate") or 0) / 100 for r in rows)
        exp = base + tax + (foot.get("round_off") or 0)
        checks.append(abs(exp - pt) <= 1.0 or abs(base + tax - pt) <= 1.0)
        if foot.get("taxable") is None:
            checks.append(abs(rows_total + tax - pt) <= 1.0)
    return rows_total, bool(checks) and all(checks)


# ---------------------------------------------------------------- main

def _image_size(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def tokens_from_rapidocr(path):
    res, _ = engine()(str(path))
    return [_token(b, txt, s) for b, txt, s in (res or [])]


def parse_tokens(tokens, width, height):
    """Turn OCR tokens into the read_bill dict (without engine/ocr_ms)."""
    ang = skew_angle(tokens)
    tokens = deskew(tokens, ang, width / 2, height / 2)
    rows = cluster_rows(tokens)
    hi, cols = find_header(rows)
    body_start = (hi + 1) if hi is not None else 0
    if hi is not None and hi + 1 < len(rows) and len(_header_cols(rows[hi])) < len(cols or []):
        body_start = hi + 2
    items, foot_rows = [], []
    in_foot = False
    for row in rows[body_start:]:
        c = re.sub(r"[\s.:]", "", row_text(row).lower())
        has_money = any(_is_money(w["text"]) for t in row for w in split_words(t))
        if not in_foot and FOOTER_RE.search(c) and not _row_has_qty_unit(row):
            in_foot = True
        if in_foot:
            foot_rows.append(row)
            continue
        words = [w for t in row for w in split_words(t)]
        if not has_money:
            if items and words and not any(is_amt(w) for w in words) and row[0]["cy"] - items[-1]["_y"] < 2.2 * row[0]["h"]:
                items[-1]["raw_text"] = (items[-1]["raw_text"] + " " + row_text(row)).strip()
            continue
        cand = []
        if cols:
            cand.append(check_row(parse_row_columns(words, cols)))
        cand.append(check_row(parse_row_tokens(words)))
        r = max(cand, key=_score)
        if r.get("amount") is None or (r.get("qty") is None and r.get("rate") is None):
            continue
        r["_y"] = row[0]["cy"]
        items.append(r)
    pf = page_fields(rows, height)
    foot = footer_fields(foot_rows if foot_rows else rows)
    out_rows = []
    for r in items:
        r.pop("_y", None)
        r["raw_text"] = respace(r["raw_text"])
        r["unit"] = (r.get("unit") or "").upper() or None
        r["qty"] = float(r["qty"]) if r.get("qty") is not None else None
        out_rows.append(r)
    rows_total, total_ok = check_totals(out_rows, foot)
    return {**pf, "rows": out_rows, "printed_total": foot["printed_total"],
            "rows_total": rows_total, "total_ok": total_ok, "taxable": foot["taxable"],
            "cgst": foot["cgst"], "sgst": foot["sgst"], "igst": foot["igst"],
            "round_off": foot["round_off"], "skew_deg": round(math.degrees(ang), 2)}


def is_amt(w):
    return _is_money(w["text"])


def _row_has_qty_unit(row):
    return any(UNIT_RE.match(w["text"]) and w["text"].upper() not in ("NO",)
               for t in row for w in split_words(t)) and \
        sum(_is_money(w["text"]) for t in row for w in split_words(t)) >= 2


def read_bill(path) -> dict:
    """Read a supplier GST invoice photo. See docs/CONTRACTS.md app/ocr."""
    if os.environ.get("OC_VISION", "local").lower() == "gemini" and os.environ.get("GEMINI_API_KEY"):
        try:
            return read_bill_gemini(path)
        except Exception as e:  # never block the owner on a cloud failure
            fallback_reason = f"gemini failed: {e.__class__.__name__}"
        else:
            fallback_reason = None
    else:
        fallback_reason = None
    t0 = time.perf_counter()
    tokens = tokens_from_rapidocr(path)
    ocr_ms = int((time.perf_counter() - t0) * 1000)
    w, h = _image_size(path)
    out = parse_tokens(tokens, w, h)
    out = {"engine": "rapidocr", "ocr_ms": ocr_ms, **out}
    if fallback_reason:
        out["note"] = fallback_reason
    return out


# ---------------------------------------------------------------- gemini (optional)

GEMINI_MODEL = os.environ.get("OC_GEMINI_MODEL", "gemini-2.5-flash-lite")
GEMINI_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "supplier_name": {"type": "STRING", "nullable": True},
        "supplier_gstin": {"type": "STRING", "nullable": True},
        "invoice_no": {"type": "STRING", "nullable": True},
        "invoice_date": {"type": "STRING", "nullable": True, "description": "YYYY-MM-DD"},
        "rows": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "raw_text": {"type": "STRING"}, "hsn": {"type": "STRING", "nullable": True},
            "qty": {"type": "NUMBER"}, "unit": {"type": "STRING", "nullable": True},
            "rate": {"type": "NUMBER"}, "gst_rate": {"type": "NUMBER", "nullable": True},
            "amount": {"type": "NUMBER"}},
            "required": ["raw_text", "qty", "rate", "amount"]}},
        "taxable": {"type": "NUMBER", "nullable": True},
        "cgst": {"type": "NUMBER", "nullable": True},
        "sgst": {"type": "NUMBER", "nullable": True},
        "igst": {"type": "NUMBER", "nullable": True},
        "round_off": {"type": "NUMBER", "nullable": True},
        "printed_total": {"type": "NUMBER", "nullable": True, "description": "grand total"},
    },
    "required": ["rows"],
}
GEMINI_PROMPT = ("This is a photo of an Indian GST purchase invoice. Read every line item of the "
                 "goods table exactly as printed (description, HSN, quantity, unit such as CS/CTN/"
                 "BOX/PCS, rate per unit, GST percent, line amount) and the footer totals. Do not "
                 "correct or compute numbers; copy what is printed. Use null when a field is absent.")


def read_bill_gemini(path) -> dict:
    import httpx
    key = os.environ["GEMINI_API_KEY"]
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    mime = "image/png" if str(path).lower().endswith(".png") else (
        "application/pdf" if str(path).lower().endswith(".pdf") else "image/jpeg")
    body = {"contents": [{"parts": [{"text": GEMINI_PROMPT},
                                    {"inline_data": {"mime_type": mime, "data": b64}}]}],
            "generationConfig": {"responseMimeType": "application/json",
                                 "responseSchema": GEMINI_SCHEMA, "temperature": 0}}
    t0 = time.perf_counter()
    resp = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                      headers={"x-goog-api-key": key}, json=body, timeout=40)
    resp.raise_for_status()
    ocr_ms = int((time.perf_counter() - t0) * 1000)
    data = json.loads(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
    return from_structured(data, "gemini", ocr_ms)


def from_structured(data, engine_name, ocr_ms):
    """Run any provider's structured rows through the same validator."""
    rows = []
    for r in data.get("rows") or []:
        row = {"raw_text": str(r.get("raw_text") or "").strip(),
               "hsn": re.sub(r"\D", "", str(r.get("hsn") or "")) or None,
               "qty": parse_number(r.get("qty")), "unit": (r.get("unit") or "").upper() or None,
               "rate": parse_number(r.get("rate")), "gst_rate": parse_number(r.get("gst_rate")),
               "amount": parse_number(r.get("amount"))}
        rows.append(check_row(row))
    foot = {k: parse_number(data.get(k)) for k in
            ("taxable", "cgst", "sgst", "igst", "round_off", "printed_total")}
    rows_total, total_ok = check_totals(rows, foot)
    d = data.get("invoice_date")
    return {"engine": engine_name, "ocr_ms": ocr_ms, "supplier_name": data.get("supplier_name"),
            "supplier_gstin": data.get("supplier_gstin"), "invoice_no": data.get("invoice_no"),
            "invoice_date": (d if d and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else parse_date(d or "")),
            "rows": rows, "printed_total": foot["printed_total"], "rows_total": rows_total,
            "total_ok": total_ok, **{k: foot[k] for k in ("taxable", "cgst", "sgst", "igst", "round_off")}}
