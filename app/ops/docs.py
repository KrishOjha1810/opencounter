"""Paper for the owner's operations, drawn like the bill (app/bills/invoice.py):
the Purchase Order sent to a supplier (PNG for the chat, PDF for WhatsApp)
and the packing list for the godown boy (PNG)."""
from datetime import datetime

from PIL import Image, ImageDraw

from .. import catalog, config, db
from ..bills.invoice import ACCENT, INK, gstin_label, MUTE, PAD, RULE, W, _font, _money, words
from ..seed import data
from ..speech import say
from ..stock import book
from ..tally.xml import totals


def _head(d, title: str, right: str, y: int) -> int:
    f_big, f_b, f_s = _font(40, True), _font(24, True), _font(20)
    d.text((PAD, y), data.COMPANY["name"], font=f_big, fill=INK)
    d.text((W - PAD, y + 8), title, font=f_b, fill=ACCENT, anchor="ra")
    y += 56
    d.text((PAD, y), f"{data.COMPANY['state']}   GSTIN {gstin_label()}", font=f_s, fill=MUTE)
    d.text((W - PAD, y), right, font=f_s, fill=MUTE, anchor="ra")
    return y + 50


def render_po(po_id: int) -> tuple:
    """(png, pdf) names in uploads for a purchase order."""
    po = db.one("SELECT * FROM po WHERE id = ?", po_id)
    sup = db.one("SELECT * FROM supplier WHERE id = ?", po["supplier_id"])
    cat = catalog.by_id()
    rows = db.q("SELECT * FROM po_line WHERE po_id = ? ORDER BY pos", po_id)
    t = totals([{"amount": r["amount"] or 0, "gst_rate": r["gst_rate"] or 0} for r in rows])
    img = Image.new("RGB", (W, max(900 + 90 * len(rows), 1100)), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_b, f, f_s = _font(24, True), _font(24), _font(20)
    when = datetime.fromisoformat(po["created_at"]) if po["created_at"] else datetime.now()
    y = _head(d, "PURCHASE ORDER", when.strftime("%d %b %Y"), PAD)
    d.text((PAD, y), "To", font=f_s, fill=MUTE)
    d.text((W - PAD, y), f"PO no. {po['ref']}", font=f_b, fill=INK, anchor="ra")
    y += 30
    d.text((PAD, y), sup["tally_name"] if sup else "Supplier", font=f_b, fill=INK)
    y += 34
    if sup and sup["gstin"]:
        d.text((PAD, y), f"GSTIN {sup['gstin']} (demo)", font=f_s, fill=MUTE)
    y += 56
    cols = [(PAD, "Item", "la"), (640, "HSN", "la"), (880, "Qty", "ra"),
            (1010, "Rate", "ra"), (W - PAD, "Amount", "ra")]
    d.line((PAD, y, W - PAD, y), fill=INK, width=2)
    y += 14
    for x, hd, a in cols:
        d.text((x, y), hd, font=f_s, fill=MUTE, anchor=a)
    y += 38
    d.line((PAD, y, W - PAD, y), fill=RULE, width=1)
    for r in rows:
        it = cat[r["item_id"]]
        y += 18
        vals = [it["tally_name"], it["hsn"] or "", f"{r['qty']:g} {r['unit']}",
                _money(r["rate"]), _money(r["amount"])]
        for (x, _, a), v in zip(cols, vals):
            d.text((x, y), v, font=f, fill=INK, anchor=a)
        y += 34
        d.text((cols[2][0], y), f"{r['base_qty']:g} {it['base_unit'].lower()}",
               font=f_s, fill=MUTE, anchor="ra")
        d.text((cols[3][0], y), "per " + it["base_unit"].lower(), font=f_s, fill=MUTE, anchor="ra")
        y += 36
        d.line((PAD, y, W - PAD, y), fill=RULE, width=1)
    y += 26
    for label, val, bold in (("Taxable value", _money(t["taxable"]), False),
                             ("GST", _money(t["cgst"] + t["sgst"]), False),
                             ("Approx. total (Rs)", say.rupees(t["grand"]), True)):
        d.text((800, y), label, font=f_b if bold else f, fill=INK if bold else MUTE)
        d.text((W - PAD, y), val, font=f_b if bold else f, fill=INK, anchor="ra")
        y += 40
    y += 10
    d.text((PAD, y), f"Rupees {words(int(t['grand']))} only (approx.)", font=f, fill=INK)
    y += 60
    d.text((PAD, y), "Rates are estimates from our last purchase; please bill at your "
           "current rates and print batch expiry.", font=f_s, fill=MUTE)
    y += 30
    d.text((PAD, y), "Made from a voice instruction by the owner.", font=f_s, fill=MUTE)
    img = img.crop((0, 0, W, y + PAD))
    stem = f"po-{po['ref']}-{po['id']}"
    png, pdf = f"{stem}.png", f"{stem}.pdf"
    img.save(config.UPLOAD_DIR / png, optimize=True)
    img.save(config.UPLOAD_DIR / pdf, "PDF", resolution=150)
    return png, pdf


def render_packing(pack: dict) -> str:
    """PNG of the packing list: per order the lines in cases and loose
    pieces, then the total pick per item."""
    orders, items = pack["orders"], pack["items"]
    n = sum(len(o["lines"]) + 2 for o in orders) + len(items) + 6
    img = Image.new("RGB", (W, max(400 + 44 * n, 900)), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_b, f, f_s = _font(26, True), _font(24), _font(20)
    y = _head(d, "PACKING LIST", datetime.now().strftime("%d %b %Y, %I:%M %p"), PAD)
    if not orders:
        d.text((PAD, y), "Aaj pack karne ko kuch nahi.", font=f, fill=INK)
        y += 40
    for o in orders:
        d.line((PAD, y, W - PAD, y), fill=INK, width=2)
        y += 12
        d.text((PAD, y), o["party"], font=f_b, fill=INK)
        d.text((W - PAD, y), f"Bill {o['bill_no']}", font=f_b, fill=INK, anchor="ra")
        y += 42
        for l in o["lines"]:
            d.text((PAD + 30, y), "[  ]", font=f, fill=MUTE)
            d.text((PAD + 100, y), l["name"], font=f, fill=INK)
            d.text((W - PAD, y), l["pick"], font=f_b, fill=INK, anchor="ra")
            y += 40
        y += 10
    if items:
        y += 20
        d.text((PAD, y), "Godown se kul nikalna", font=f_b, fill=ACCENT)
        y += 44
        d.line((PAD, y, W - PAD, y), fill=RULE, width=1)
        for it in items:
            y += 10
            d.text((PAD, y), it["name"], font=f, fill=INK)
            d.text((W - PAD, y), it["pick"], font=f_b, fill=INK, anchor="ra")
            y += 34
            d.line((PAD, y, W - PAD, y), fill=RULE, width=1)
    y += 30
    d.text((PAD, y), "Peti poori ginein, khule piece alag se. Tick lagaiye.", font=f_s, fill=MUTE)
    img = img.crop((0, 0, W, y + PAD))
    name = f"pack-{datetime.now():%Y%m%d-%H%M%S}-{len(orders)}.png"
    img.save(config.UPLOAD_DIR / name, optimize=True)
    return name


def pick_text(it: dict, qty_base: float) -> str:
    return book.in_cases(it, qty_base)
