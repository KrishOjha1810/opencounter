"""Render 4 synthetic printed GST purchase invoices into samples/bills/.

SAMPLE DATA: fake GSTINs, fake addresses, sample prices from app/seed/data.py.
Each bill is written as <name>.png plus <name>.truth.json (the rows we expect
the reader to get back, the item each row is, and the printed totals).

Run: .venv/bin/python scripts/make_bills.py
"""
import io
import json
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.seed import data  # noqa: E402

OUT = ROOT / "samples" / "bills"
W, H = 1240, 1754
BUYER = "Demo Wholesale Traders"
BUYER_GSTIN = "27ZZZZZ0000Z1Z9"

ITEMS = {r[0]: r for r in data.ITEMS}
SUPP = {s[0]: s for s in data.SUPPLIERS}


def _rate(item_id, unit):
    """Supplier rate per supplier unit: our ex-GST piece rate times the pack."""
    it = ITEMS[item_id]
    units = it[10]
    per = {"CS": "peti", "CTN": "peti", "BOX": "box"}.get(unit)
    if item_id.startswith(("coke", "thumsup")) and unit in ("CS", "CTN"):
        per = "crate" if "crate" in units else "peti"
    n = units.get(per, 1) if per else 1
    if unit == "BOX" and "box" not in units:
        n = units["peti"]
    return round(it[8] * n, 2), (per if per in units else ("peti" if unit in ("CS", "CTN", "BOX") else "pcs")), n


# (printed description, item_id or None, hsn, qty, unit, gst, [rate override])
BILLS = [
    {
        "name": "bill1_nestle", "supplier": "ganesh", "inv": "SGA/26-27/0418",
        "date": "2026-11-26", "addr": "Shop 12, APMC Market Phase 2, Vashi, Navi Mumbai 400703",
        "rows": [
            ("MAGGI 2-MIN NOODLES MASALA 70G 96N", "maggi-70", "19023010", 5, "CS", 5),
            ("MAGGI MASALA 4X70G 24N", "maggi-4pk", "19023010", 3, "CS", 5),
            ("MAGGI MASALA 12X70G FAMILY PACK", "maggi-12pk", "19023010", 2, "CTN", 5),
            ("MAGGI SPECIAL MASALA 70G 20/-", "maggi-special", "19023010", 4, "CS", 5),
            ("MAGGI MASALA 12X70G FAMILY PACK", "maggi-12pk", "19023010", 6, "PCS", 5),
        ],
        "effects": None,
    },
    {
        "name": "bill2_parle", "supplier": "mahalaxmi", "inv": "MT-2611",
        "date": "2026-11-27", "addr": "Gala 4, Bhiwandi Road, Kalyan West, Thane 421301",
        "rows": [
            ("PARLE-G GLUCO 5/- NEW PACK 144N", "parleg-5-new", "19053100", 6, "CTN", 5),
            ("PARLE-G 10/- 72N", "parleg-10", "19053100", 10, "CTN", 5),
            ("PARLE-G 20/- 48N", "parleg-20", "19053100", 4, "CTN", 5),
            ("GOOD DAY BUTTER 5/- 120N", "goodday-butter-5", "19053100", 3, "CTN", 5),
            ("GOOD DAY CASHEW 10/- 72N", "goodday-kaju-10", "19053100", 2, "CTN", 5),
            ("PARLE-G 20/- 48N", "parleg-20", "19053100", 24, "PCS", 5),
            ("PARLE-G 5/- 144N", None, "19053100", 2, "CTN", 5, 590.40),
        ],
        "ambiguous": {6: ["parleg-5-new", "parleg-5-old"]},
        "effects": None,
    },
    {
        "name": "bill3_hul", "supplier": "omsai", "inv": "OSE/1187",
        "date": "2026-11-28", "addr": "Plot 7, Turbhe MIDC, Navi Mumbai 400705",
        "rows": [
            ("SURF EXCEL EASY WASH 1KG", "surf-1kg", "34022010", 2, "CS", 18),
            ("SURF EXCEL EASY WASH 500G", "surf-500", "34022010", 3, "CS", 18),
            ("LUX SOAP ROSE 100G", "lux-pink", "34011110", 1, "CS", 5),
            ("LIFEBUOY TOTAL 56G 10/-", "lifebuoy-small", "34011110", 2, "CS", 5),
            ("CLINIC PLUS SHAMPOO RS 1 SACHET", "clinicplus-1", "33051090", 2, "BOX", 5),
            ("VIM BAR 10/-", "vim-bar-10", "34052000", 4, "BOX", 18),
            ("VASELINE LOTION 100ML", None, "33049990", 12, "PCS", 18, 85.00),
        ],
        "effects": {"angle": -0.8, "noise": 6, "jpeg": 80, "blur": 0.4},
    },
    {
        "name": "bill4_cocacola", "supplier": "coolcorp", "inv": "CBD/2026/7731",
        "date": "2026-11-28", "addr": "Unit 3, Sector 18, Sanpada, Navi Mumbai 400705",
        "rows": [
            ("COCA-COLA 250ML RGB 24 CRATE", "coke-250", "22021010", 4, "CS", 40),
            ("COCA-COLA 750ML PET 24", "coke-750", "22021010", 3, "CS", 40),
            ("COCA-COLA 2L PET 9", "coke-2l", "22021010", 2, "CS", 40),
            ("THUMS UP 250ML RGB 24 CRATE", "thumsup-250", "22021010", 2, "CS", 40),
            ("COCA-COLA 2L PET", "coke-2l", "22021010", 6, "PCS", 40),
        ],
        "effects": {"angle": 1.6, "noise": 9, "jpeg": 65, "blur": 0.7, "shade": True},
    },
]


def _font(size, bold=False):
    names = (["DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "Arial Bold.ttf"] if bold else
             ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/System/Library/Fonts/Supplemental/Arial.ttf", "Arial.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def money(v):
    s = f"{v:,.2f}"
    head, dec = s.split(".")
    digits = head.replace(",", "")
    if len(digits) > 3:  # Indian grouping 1,23,456.00
        last3, rest = digits[-3:], digits[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        head = ",".join(groups + [last3])
    return f"{head}.{dec}"


def qty_str(q):
    return str(int(q)) if float(q).is_integer() else f"{q:g}"


def build(bill):
    sid = bill["supplier"]
    _, tname, _, gstin = SUPP[sid]
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f_title, f_big, f_med, f_txt, f_bold = (_font(40, True), _font(28, True), _font(22),
                                            _font(21), _font(21, True))
    ink, grey = (20, 20, 25), (90, 90, 90)

    def text(x, y, s, f=f_txt, anchor="la", fill=ink):
        d.text((x, y), s, font=f, fill=fill, anchor=anchor)

    text(W // 2, 70, tname.upper(), f_title, "ma")
    text(W // 2, 125, bill["addr"], f_med, "ma", grey)
    text(W // 2, 158, f"GSTIN: {gstin}     State: Maharashtra (27)", f_med, "ma", grey)
    d.line((60, 200, W - 60, 200), fill=ink, width=2)
    text(W // 2, 215, "TAX INVOICE", f_big, "ma")
    d.line((60, 258, W - 60, 258), fill=ink, width=1)
    y, m, dd = bill["date"].split("-")
    text(70, 280, "Bill To:", f_bold)
    text(70, 312, BUYER)
    text(70, 344, "Station Road, Panvel 410206")
    text(70, 376, f"GSTIN: {BUYER_GSTIN}")
    text(760, 280, f"Invoice No: {bill['inv']}", f_bold)
    text(760, 312, f"Date: {dd}/{m}/{y}")
    text(760, 344, "Place of Supply: Maharashtra")
    text(760, 376, "Payment: Credit 15 days")

    # table
    top = 430
    cols = {"sr": 62, "desc": 122, "hsn": 572, "qty_r": 758, "unit": 782, "rate_r": 962,
            "gst_r": 1038, "amt_r": 1166}
    vlines = [60, 112, 562, 682, 770, 852, 974, 1050, W - 60]
    rh = 46
    d.rectangle((60, top, W - 60, top + rh), fill=(232, 232, 232))
    hy = top + 12
    text(cols["sr"] + 2, hy, "Sr", f_bold)
    text(cols["desc"], hy, "Item Description", f_bold)
    text(cols["hsn"], hy, "HSN", f_bold)
    text(cols["qty_r"], hy, "Qty", f_bold, "ra")
    text(cols["unit"], hy, "Unit", f_bold)
    text(cols["rate_r"], hy, "Rate", f_bold, "ra")
    text(cols["gst_r"], hy, "GST%", f_bold, "ra")
    text(cols["amt_r"], hy, "Amount", f_bold, "ra")

    truth_rows, taxable, tax_by_rate = [], 0.0, {}
    y0 = top + rh
    for i, row in enumerate(bill["rows"]):
        desc, iid, hsn, qty, unit, gst = row[:6]
        if len(row) > 6:
            rate, uw, per = row[6], ("peti" if unit in ("CS", "CTN", "BOX") else "pcs"), None
            if iid is None and bill.get("ambiguous", {}).get(i):
                per = ITEMS[bill["ambiguous"][i][0]][10]["peti"]
        else:
            rate, uw, per = _rate(iid, unit)
        amount = round(qty * rate, 2)
        taxable += amount
        tax_by_rate[gst] = tax_by_rate.get(gst, 0) + amount
        ry = y0 + i * rh + 12
        text(cols["sr"] + 8, ry, str(i + 1))
        text(cols["desc"], ry, desc)
        text(cols["hsn"], ry, hsn)
        text(cols["qty_r"], ry, qty_str(qty), anchor="ra")
        text(cols["unit"], ry, unit)
        text(cols["rate_r"], ry, money(rate), anchor="ra")
        text(cols["gst_r"], ry, f"{gst}%", anchor="ra")
        text(cols["amt_r"], ry, money(amount), anchor="ra")
        d.line((60, y0 + (i + 1) * rh, W - 60, y0 + (i + 1) * rh), fill=(170, 170, 170), width=1)
        tr = {"raw_text": desc, "item_id": iid, "hsn": hsn, "qty": qty, "unit": unit,
              "rate": rate, "gst_rate": float(gst), "amount": amount}
        if iid:
            tr["unit_word"] = uw
            tr["base_qty"] = qty * (per if unit != "PCS" else 1)
        if bill.get("ambiguous", {}).get(i):
            tr["ambiguous_between"] = bill["ambiguous"][i]
        truth_rows.append(tr)
    bottom = y0 + len(bill["rows"]) * rh
    d.rectangle((60, top, W - 60, bottom), outline=ink, width=2)
    for x in vlines[1:-1]:
        d.line((x, top, x, bottom), fill=(150, 150, 150), width=1)

    cgst = sgst = 0.0
    lines = [("Taxable Value", taxable)]
    for g in sorted(tax_by_rate):
        half = round(tax_by_rate[g] * g / 200, 2)
        cgst += half
        sgst += half
    cgst, sgst = round(cgst, 2), round(sgst, 2)
    exact = taxable + cgst + sgst
    grand = float(round(exact))
    rnd = round(grand - exact, 2)
    lines += [("CGST", cgst), ("SGST", sgst), ("Round Off", rnd)]
    fy = bottom + 30
    for label, v in lines:
        text(800, fy, label)
        text(cols["amt_r"], fy, money(v) if v >= 0 else "-" + money(-v), anchor="ra")
        fy += 38
    d.line((790, fy, W - 60, fy), fill=ink, width=2)
    text(800, fy + 12, "GRAND TOTAL", f_bold)
    text(cols["amt_r"], fy + 12, money(grand), f_bold, "ra")
    text(70, bottom + 30, f"Total items: {len(bill['rows'])}", fill=grey)
    text(70, bottom + 62, "Goods once sold will not be taken back.", fill=grey)
    text(70, bottom + 94, "E. & O.E.  Subject to Navi Mumbai jurisdiction.", fill=grey)
    text(W - 70, fy + 160, f"For {tname}", f_med, "ra")
    text(W - 70, fy + 240, "Authorised Signatory", f_med, "ra", grey)

    truth = {
        "supplier_id": sid, "supplier_name": tname, "supplier_gstin": gstin,
        "invoice_no": bill["inv"], "invoice_date": bill["date"], "rows": truth_rows,
        "taxable": round(taxable, 2), "cgst": cgst, "sgst": sgst, "round_off": rnd,
        "grand_total": grand,
    }
    return img, truth


def phone(img, fx, seed):
    rng = np.random.default_rng(seed)
    img = img.rotate(fx["angle"], resample=Image.BICUBIC, expand=False, fillcolor=(245, 245, 240))
    a = np.asarray(img).astype(np.float32)
    if fx.get("shade"):
        xs = np.linspace(0.92, 1.0, a.shape[1])[None, :, None]
        ys = np.linspace(1.0, 0.94, a.shape[0])[:, None, None]
        a = a * xs * ys
    a = a * np.array([1.0, 0.99, 0.96])  # warm cast
    a += rng.normal(0, fx["noise"], a.shape)
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    img = img.filter(ImageFilter.GaussianBlur(fx["blur"]))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=fx["jpeg"])
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def main():
    random.seed(7)
    OUT.mkdir(parents=True, exist_ok=True)
    for n, bill in enumerate(BILLS):
        img, truth = build(bill)
        if bill["effects"]:
            img = phone(img, bill["effects"], seed=n)
        img.save(OUT / f"{bill['name']}.png", optimize=True)
        (OUT / f"{bill['name']}.truth.json").write_text(json.dumps(truth, indent=2) + "\n")
        print(f"{bill['name']}: {len(truth['rows'])} rows, grand total {truth['grand_total']}")


if __name__ == "__main__":
    main()
