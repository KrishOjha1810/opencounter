"""Accuracy on a labelled set, published with its size.

  python -m app.evaluate            speech + parser on samples/eval/*.wav
  python -m app.evaluate --text     parser only, on the reference text
  python -m app.evaluate --set eval_holdout   a set the parser was never tuned on

Each clip has the lines a person meant. A line is CORRECT when the family,
quantity and unit match; FLAGGED when the system asked or held it instead
of stating something wrong; MISSED when no line was found (the read-back
leaves it out, so the retailer hears it is missing); WRONG when it was
stated as sure and is wrong.
The number that matters for trust is WRONG, not the average.

The bundled clips are spoken by a synthetic Hindi voice, so these numbers
show the pipeline works; they are not a measure of real shop recordings.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "samples" / "eval"


def main():
    from app import catalog, db
    from app.nlu import parse
    from app.speech import stt
    db.init()
    text_only = "--text" in sys.argv
    global EVAL
    if "--set" in sys.argv:
        EVAL = ROOT / "samples" / sys.argv[sys.argv.index("--set") + 1]
    labels = json.loads((EVAL / "labels.json").read_text())
    tot = {"lines": 0, "correct": 0, "flagged": 0, "missed": 0, "wrong": 0, "ms": []}
    rows = []
    for c in labels:
        if text_only:
            heard, ms = c["text"], 0
        else:
            heard, ms = stt.transcribe(EVAL / c["clip"])
            tot["ms"].append(ms)
        got = parse.parse_order(heard, catalog.items())
        for want in c["lines"]:
            tot["lines"] += 1
            hit = next((g for g in got if g.get("family") == want["family"]), None)
            if not hit:
                res = "missed"         # heard as missing in the read-back
            else:
                top = hit["candidates"][0] if hit["candidates"] else None
                sure = bool(top) and top["score"] >= 85 and (
                    len(hit["candidates"]) < 2 or
                    top["score"] - hit["candidates"][1]["score"] >= 10)
                qty_ok = abs((hit.get("qty") or 0) - want["qty"]) < 1e-6
                unit_ok = (hit.get("unit") or "") == want["unit"]
                item_ok = (not want.get("item")) or (top and top["item_id"] == want["item"])
                if qty_ok and unit_ok and item_ok:
                    res = "correct" if (sure or not want.get("item")) else "flagged"
                elif not sure:
                    res = "flagged"
                else:
                    res = "wrong"
            tot[res] += 1
            rows.append((c["clip"], want["family"], res, heard))
    n = tot["lines"]
    out = {"clips": len(labels), "lines": n,
           "correct_pct": round(100 * tot["correct"] / n, 1),
           "flagged_pct": round(100 * tot["flagged"] / n, 1),
           "missed_pct": round(100 * tot["missed"] / n, 1),
           "wrong_pct": round(100 * tot["wrong"] / n, 1),
           "avg_stt_ms": int(sum(tot["ms"]) / len(tot["ms"])) if tot["ms"] else None,
           "mode": "text" if text_only else "speech", "set": EVAL.name,
           "note": "synthetic voice clips; not real shop recordings"}
    print(json.dumps(out, indent=1))
    for r in rows:
        if r[2] != "correct":
            print(" ", r[2].upper(), r[0], r[1], "|", r[3])
    (ROOT / "var").mkdir(exist_ok=True)
    (ROOT / "var" / f"eval_{EVAL.name}_{out['mode']}.json").write_text(json.dumps(out))
    return out


if __name__ == "__main__":
    main()
