"""Field accuracy of the bill reader on the bundled samples (the published tile).

Run: .venv/bin/python -m app.ocr.eval
"""
import json
from pathlib import Path

from . import match, pipeline

ROOT = Path(__file__).resolve().parent.parent.parent
BILLS = ROOT / "samples" / "bills"
ROW_FIELDS = ["qty", "unit", "rate", "amount", "hsn", "gst_rate", "raw_text"]
PAGE_FIELDS = ["supplier_name", "invoice_no", "invoice_date", "printed_total", "total_ok"]


def _same(field, got, want):
    if field == "raw_text":
        return match.raw_norm(got) == match.raw_norm(want)
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        return got is not None and abs(float(got) - float(want)) < 0.005
    if isinstance(want, str) and isinstance(got, str):
        return got.strip().lower() == want.strip().lower()
    return got == want


def _align(got_rows, want_rows):
    """Pair parsed rows with truth rows: by order when counts agree, else by amount."""
    if len(got_rows) == len(want_rows):
        return list(zip(got_rows, want_rows))
    pairs, used = [], set()
    for w in want_rows:
        best = None
        for i, g in enumerate(got_rows):
            if i in used:
                continue
            if g.get("amount") is not None and abs(g["amount"] - w["amount"]) < 0.01:
                best = i
                break
        if best is None:
            pairs.append((None, w))
        else:
            used.add(best)
            pairs.append((got_rows[best], w))
    return pairs


def score_bill(result, truth, catalog=None):
    """Per-field (hits, total) for one bill, plus match accuracy on known rows."""
    catalog = catalog or match.catalog_from_seed()
    s = {f: [0, 0] for f in ROW_FIELDS + ["row_exact"] + PAGE_FIELDS + ["match"]}
    pairs = _align(result["rows"], truth["rows"])
    for g, w in pairs:
        for f in ROW_FIELDS:
            s[f][1] += 1
            s[f][0] += bool(g) and _same(f, g.get(f), w[f])
        s["row_exact"][1] += 1
        s["row_exact"][0] += bool(g) and all(_same(f, g.get(f), w[f]) for f in ("qty", "rate", "amount"))
    want_page = {"supplier_name": truth["supplier_name"], "invoice_no": truth["invoice_no"],
                 "invoice_date": truth["invoice_date"], "printed_total": truth["grand_total"],
                 "total_ok": True}
    for f in PAGE_FIELDS:
        s[f][1] += 1
        s[f][0] += _same(f, result.get(f), want_page[f])
    matched = match.match_rows([g for g, _ in pairs if g], truth["supplier_id"], catalog, {})
    for m, (_, w) in zip(matched, [p for p in pairs if p[0]]):
        s["match"][1] += 1
        if w["item_id"]:
            s["match"][0] += (m["item_id"] == w["item_id"] and m["unit_word"] == w.get("unit_word")
                              and m["base_qty"] == w.get("base_qty") and m["confidence"] == "sure")
        else:  # unknown or ambiguous: must be asked, never guessed
            s["match"][0] += m["item_id"] is None and m["confidence"] == "ask"
    s["match"][1] += sum(1 for g, _ in pairs if not g)
    return s


def evaluate(names=None, results=None):
    """Read every sample (or reuse results) and return per-bill and overall scores."""
    catalog = match.catalog_from_seed()
    per, total, ms = {}, {}, []
    results = results if results is not None else {}
    for tp in sorted(BILLS.glob("*.truth.json")):
        name = tp.name[:-len(".truth.json")]
        if names and name not in names:
            continue
        truth = json.loads(tp.read_text())
        res = results.get(name) or pipeline.read_bill(BILLS / f"{name}.png")
        results[name] = res
        ms.append(res["ocr_ms"])
        s = score_bill(res, truth, catalog)
        per[name] = s
        for f, (h, n) in s.items():
            total.setdefault(f, [0, 0])
            total[f][0] += h
            total[f][1] += n
    return {"bills": per, "overall": total, "avg_ocr_ms": int(sum(ms) / len(ms)) if ms else 0,
            "results": results}


def _pct(h, n):
    return f"{100 * h / n:5.1f}%" if n else "   n/a"


def summary(ev):
    fields = ROW_FIELDS + ["row_exact", "match"] + PAGE_FIELDS
    lines = ["field".ljust(14) + "".join(n.split("_")[0][:9].rjust(10) for n in ev["bills"]) + "   overall"]
    for f in fields:
        cells = "".join(_pct(*ev["bills"][n][f]).rjust(10) for n in ev["bills"])
        h, n = ev["overall"][f]
        lines.append(f.ljust(14) + cells + f"   {_pct(h, n)} ({h}/{n})")
    ms = "  ".join(f"{n}={ev['results'][n]['ocr_ms']}ms" for n in ev["bills"])
    lines.append(f"ocr_ms avg {ev['avg_ocr_ms']} per page ({ms})")
    return "\n".join(lines)


def main():
    ev = evaluate()
    print(summary(ev))
    return ev


if __name__ == "__main__":
    main()
