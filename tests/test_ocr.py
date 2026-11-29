"""Bill photo reader: unit tests (no OCR) plus a run over the 4 bundled samples.

Run: .venv/bin/python -m pytest tests/test_ocr.py -q -s
"""
import json
import os
from pathlib import Path

import pytest

from app.ocr import eval as ocr_eval
from app.ocr import match, pipeline
from app.ocr.text import parse_number, respace

BILLS = Path(__file__).resolve().parent.parent / "samples" / "bills"
CATALOG = match.catalog_from_seed()


def tok(text, x0, y0, x1, y1):
    return pipeline._token([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], text)


# ---------------------------------------------------------------- no OCR needed

@pytest.mark.parametrize("s,want", [
    ("1,190.40", 1190.4), ("12,34,567.50", 1234567.5), ("5%", 5.0), ("Rs.1,152.00", 1152.0),
    ("-0.20", -0.2), ("2O0.00", 200.0), ("834.00", 834.0), (",257.60", 257.6),
    ("10/-", 10.0), ("abc", None), ("", None), (None, None),
])
def test_parse_number(s, want):
    assert parse_number(s) == want


def test_cluster_rows_groups_by_y_centre():
    toks = [tok("B", 300, 102, 340, 124), tok("A", 10, 100, 60, 122), tok("C", 500, 98, 560, 121),
            tok("D", 10, 150, 60, 172), tok("E", 300, 153, 360, 175)]
    rows = pipeline.cluster_rows(toks)
    assert [[t["text"] for t in r] for r in rows] == [["A", "B", "C"], ["D", "E"]]


def test_cluster_rows_after_deskew():
    # a 2 degree tilt over 1000 px is 35 px: rows only separate after deskew
    import math
    a = math.radians(2)
    toks = []
    for row, y in enumerate((100, 160)):
        for x in (50, 400, 750, 1000):
            pts = [(x, y), (x + 150, y), (x + 150, y + 22), (x, y + 22)]
            pts = [(px, py + math.tan(a) * px) for px, py in pts]
            toks.append(pipeline._token(pts, f"r{row}"))
    ang = pipeline.skew_angle(toks)
    assert abs(math.degrees(ang) - 2) < 0.3
    rows = pipeline.cluster_rows(pipeline.deskew(toks, ang, 600, 800))
    assert [sorted({t["text"] for t in r}) for r in rows] == [["r0"], ["r1"]]


def test_split_words_interpolates_x():
    ws = pipeline.split_words(tok("5% 5,952.00", 1000, 0, 1110, 20))
    assert [w["text"] for w in ws] == ["5%", "5,952.00"]
    assert ws[0]["x1"] < ws[1]["x0"]
    assert [w["text"] for w in pipeline.split_words(tok("40%1,257.60", 0, 0, 100, 20))] == ["40%", "1,257.60"]


def test_header_and_columns():
    hdr = [tok("Sr", 60, 0, 85, 20), tok("Item Description", 120, 0, 290, 20), tok("HSN", 572, 0, 620, 20),
           tok("Qty", 720, 0, 758, 20), tok("Unit", 782, 0, 830, 20), tok("Rate", 915, 0, 962, 20),
           tok("GST%Amount", 990, 0, 1166, 20)]
    row = [tok("3", 66, 50, 80, 70), tok("MAGGIMASALA12X70G", 120, 50, 400, 70), tok("19023010", 572, 50, 672, 70),
           tok("2", 745, 50, 758, 70), tok("CTN", 782, 50, 830, 70), tok("1,112.00", 872, 50, 962, 70),
           tok("5%", 1010, 50, 1038, 70), tok("2", 1080, 50, 1092, 70), tok(",224.00", 1095, 50, 1166, 70)]
    hi, cols = pipeline.find_header([hdr, row])
    assert hi == 0 and [c[0] for c in cols] == ["sr", "desc", "hsn", "qty", "unit", "rate", "gst", "amount"]
    words = [w for t in row for w in pipeline.split_words(t)]
    r = pipeline.check_row(pipeline.parse_row_columns(words, cols))
    assert (r["qty"], r["unit"], r["rate"], r["gst_rate"], r["amount"], r["ok"]) == (2, "CTN", 1112.0, 5.0, 2224.0, True)
    assert r["hsn"] == "19023010" and r["raw_text"] == "MAGGIMASALA12X70G"


def test_token_fallback_without_header():
    words = [w for t in [tok("1 PARLE-G 10/- 72N 19053100 10 CTN 597.60 5% 5,976.00", 0, 0, 1100, 20)]
             for w in pipeline.split_words(t)]
    r = pipeline.check_row(pipeline.parse_row_tokens(words))
    assert (r["qty"], r["unit"], r["rate"], r["amount"], r["hsn"], r["ok"]) == (10, "CTN", 597.6, 5976.0, "19053100", True)
    assert r["raw_text"] == "PARLE-G 10/- 72N"


def test_check_row_repairs_clipped_leading_digit():
    r = pipeline.check_row({"qty": 4.0, "rate": 314.4, "amount": 257.6, "_raw": {"amount": ",257.60"}})
    assert r["ok"] and r["amount"] == 1257.6 and r["repaired"] == ["amount"]
    r = pipeline.check_row({"qty": 4.0, "rate": 314.4, "amount": 999.0, "_raw": {"amount": "999.00"}})
    assert not r["ok"] and r["amount"] == 999.0


def test_totals_check():
    rows = [{"amount": 1000.0, "gst_rate": 5.0}, {"amount": 500.0, "gst_rate": 18.0}]
    foot = {"taxable": 1500.0, "cgst": 70.0, "sgst": 70.0, "round_off": 0.0, "printed_total": 1640.0}
    assert pipeline.check_totals(rows, foot) == (1500.0, True)
    assert pipeline.check_totals(rows, dict(foot, printed_total=1700.0))[1] is False


def test_parse_date_and_invoice_no():
    assert pipeline.parse_date("28/11/2026") == "2026-11-28"
    assert pipeline.parse_date("28-Nov-26") == "2026-11-28"
    assert pipeline.clean_invoice_no("0sE/1187") == "OSE/1187"


def test_respace_and_raw_norm():
    assert respace("MAGGIMASALA4X70G24N") == "MAGGI MASALA 4X70G 24N"
    assert respace("PARLE-GGLUCO5/-NEWPACK144N") == "PARLE-G GLUCO 5/- NEW PACK 144N"
    assert match.raw_norm("MAGGI MASALA 4X70G") == match.raw_norm("MAGGIMASALA4X70G") == "maggimasala4x70g"
    assert match.raw_norm("PARLE-G 10/- 72N") == "parleg1072n"


def test_unit_mapping():
    by = {it["id"]: it for it in CATALOG}
    assert match.map_unit("CS", by["coke-250"]) == ("crate", 24)
    assert match.map_unit("CTN", by["coke-750"]) == ("peti", 24)
    assert match.map_unit("BOX", by["clinicplus-1"]) == ("box", 960)
    assert match.map_unit("BOX", by["maggi-70"]) == ("peti", 96)
    assert match.map_unit("PCS", by["maggi-12pk"]) == ("pcs", 1)
    assert match.map_unit("NOS", by["sugar-kg"]) == ("kg", 1)


def test_match_text_rows_and_alias():
    rows = [{"raw_text": t, "hsn": h, "qty": q, "unit": u, "rate": r} for t, h, q, u, r in [
        ("MAGGI MASALA 12X70G FAMILY PACK", "19023010", 2, "CTN", 1112.0),
        ("PARLE-G 10/- 72N", "19053100", 10, "CTN", 597.6),
        ("PARLE-G 5/- 144N", "19053100", 1, "CTN", 590.4),
        ("VASELINE LOTION 100ML", "33049990", 12, "PCS", 85.0),
        ("SURF EXCEL EASY WASH 1KG", "34022010", 2, "CS", 1230.0),  # case of 10, we keep 20
    ]]
    m = match.match_rows(rows, "x", CATALOG, {})
    assert (m[0]["item_id"], m[0]["unit_word"], m[0]["base_qty"], m[0]["confidence"]) == ("maggi-12pk", "peti", 16, "sure")
    assert (m[1]["item_id"], m[1]["base_qty"], m[1]["confidence"]) == ("parleg-10", 720, "sure")
    assert m[2]["item_id"] is None and m[2]["confidence"] == "ask"
    assert {c["item_id"] for c in m[2]["candidates"][:2]} == {"parleg-5-old", "parleg-5-new"}
    assert m[3]["item_id"] is None and m[3]["confidence"] == "ask"
    assert m[4]["item_id"] == "surf-1kg" and m[4]["confidence"] == "check" and m[4]["note"]
    # once the owner fixes the line, the alias makes it sure, with his unit
    al = {match.raw_norm("PARLE-G 5/- 144N"): {"item_id": "parleg-5-old", "unit_word": "peti",
                                                "base_qty_per_unit": 144}}
    m = match.match_rows(rows[2:3], "x", CATALOG, al)
    assert (m[0]["item_id"], m[0]["base_qty"], m[0]["confidence"]) == ("parleg-5-old", 144, "sure")


def test_gemini_structured_goes_through_same_validator():
    data = {"supplier_name": "X", "invoice_no": "1", "invoice_date": "28/11/2026",
            "rows": [{"raw_text": "A", "qty": 2, "rate": 10.0, "amount": 20.0, "gst_rate": 5},
                     {"raw_text": "B", "qty": 2, "rate": 10.0, "amount": 25.0}],
            "taxable": 45.0, "cgst": 0.5, "sgst": 0.5, "printed_total": 46.0}
    out = pipeline.from_structured(data, "gemini", 5)
    assert [r["ok"] for r in out["rows"]] == [True, False]
    assert out["invoice_date"] == "2026-11-28" and out["total_ok"] is True


# ---------------------------------------------------------------- the 4 samples (runs OCR)

@pytest.fixture(scope="module")
def ev():
    os.environ.pop("OC_VISION", None)  # never call a cloud model in tests
    return ocr_eval.evaluate()


def test_samples_exist():
    names = sorted(p.name for p in BILLS.glob("*.truth.json"))
    assert len(names) == 4
    for n in names:
        assert (BILLS / n.replace(".truth.json", ".png")).exists()


def test_samples_field_accuracy(ev):
    print("\n" + ocr_eval.summary(ev))
    h, n = ev["overall"]["row_exact"]
    assert n >= 20 and h / n >= 0.85, f"rows parsed exactly {h}/{n}"
    for name, res in ev["results"].items():
        assert res["engine"] == "rapidocr" and res["ocr_ms"] > 0
        truth = json.loads((BILLS / f"{name}.truth.json").read_text())
        assert abs(len(res["rows"]) - len(truth["rows"])) <= 1, name


def test_samples_matching(ev):
    h, n = ev["overall"]["match"]
    assert h / n >= 0.85, f"matched {h}/{n}"
    for name, res in ev["results"].items():
        truth = json.loads((BILLS / f"{name}.truth.json").read_text())
        m = match.match_rows(res["rows"], truth["supplier_id"], CATALOG, {})
        known = {(t["item_id"], t["qty"], t["unit"]) for t in truth["rows"] if t["item_id"]}
        got = {(r["item_id"], r["qty"], r["unit"]) for r in m if r["item_id"]}
        missing = known - got
        assert len(missing) <= max(1, len(known) // 6), f"{name}: {missing}"
        wrong = got - known
        assert not wrong, f"{name}: mapped to the wrong item {wrong}"
