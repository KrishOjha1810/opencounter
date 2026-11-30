"""The bill itself: a GST tax invoice drawn as a PNG (for the chat preview)
and saved as a one-page PDF (for WhatsApp and printing). Pillow only.

Figures come from the same lines and `tally.xml.totals` that the Tally
voucher uses, so the paper bill and the books always agree."""
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .. import catalog, config, db
from ..seed import data
from ..speech import say
from ..tally.xml import totals

W, PAD = 1240, 70                    # A4 at 150 dpi is 1240 x 1754
INK, MUTE, RULE, ACCENT = (34, 32, 28), (110, 106, 98), (210, 206, 198), (31, 94, 70)
GSTIN = "27ZZZZZ0000Z1Z0"           # demo, obviously fake


def gstin_label() -> str:
    """The shop's own GSTIN once set up, else the fake demo one."""
    return data.COMPANY.get("gstin") or f"{GSTIN} (demo)"

ONES = ("zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _two(n: int) -> str:
    return ONES[n] if n < 20 else TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")


def _three(n: int) -> str:
    h, r = divmod(n, 100)
    return " ".join(x for x in ((ONES[h] + " hundred") if h else "",
                                _two(r) if r else "") if x)


def words(n: int) -> str:
    """Rupees in Indian words: 1693 is 'One thousand six hundred ninety-three'."""
    if n == 0:
        return "Zero"
    parts = []
    for name, size in (("crore", 10 ** 7), ("lakh", 10 ** 5), ("thousand", 1000)):
        q, n = divmod(n, size)
        if q:
            parts.append(f"{words(q).lower() if q >= 1000 else _three(q)} {name}")
    if n:
        parts.append(_three(n))
    s = " ".join(parts)
    return s[0].upper() + s[1:]


@lru_cache(maxsize=16)
def _font(size: int, bold: bool = False):
    for name in (("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
                 ("Arial Bold.ttf" if bold else "Arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _money(x: float) -> str:
    return say.rupees(x) if abs(x - round(x)) < 0.005 else f"{say.rupees(int(x))}.{round(abs(x) % 1 * 100):02d}"


LAST_QR: dict = {}                  # where the last bill's QR was drawn (tests)


def upi_block(img, d, y: int, amount: float, bill_no, f_b, f_s) -> int:
    """UPI QR for exactly this bill's total, left of the totals, with the
    UPI id in text. Returns the bottom edge it used."""
    from . import upi
    link = upi.uri(amount, bill_no)
    q = upi.image(link, scale=5)
    img.paste(q, (PAD - 10, y))
    LAST_QR.update(box=(PAD - 10, y, PAD - 10 + q.width, y + q.height), uri=link)
    tx = PAD + q.width
    d.text((tx, y + 30), "UPI se bhugtan", font=f_b, fill=INK)
    d.text((tx, y + 66), "Scan karke Rs " + say.rupees(amount), font=f_s, fill=MUTE)
    d.text((tx, y + 96), "UPI ID", font=f_s, fill=MUTE)
    d.text((tx, y + 124), upi.vpa_label(), font=f_s, fill=INK)
    return y + q.height


def render(order_id: int) -> tuple:
    """Draw bill for a billed order. Returns (png name, pdf name) in uploads."""
    o = db.one("SELECT * FROM orders WHERE id = ?", order_id)
    p = db.one("SELECT * FROM party WHERE id = ?", o["party_id"])
    cat = catalog.by_id()
    rows = db.q("SELECT * FROM order_line WHERE order_id = ? AND item_id IS NOT "
                "NULL AND status = 'ok' ORDER BY pos", order_id)
    t = totals([{"amount": r["amount"] or 0, "gst_rate": r["gst_rate"] or 0}
                for r in rows])
    H = 800 + 96 * len(rows)
    img = Image.new("RGB", (W, max(H, 1100)), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_big, f_b, f, f_s = _font(40, True), _font(24, True), _font(24), _font(20)

    y = PAD
    d.text((PAD, y), data.COMPANY["name"], font=f_big, fill=INK)
    d.text((W - PAD, y + 8), "TAX INVOICE", font=f_b, fill=ACCENT, anchor="ra")
    y += 56
    d.text((PAD, y), f"{data.COMPANY['state']}   GSTIN {gstin_label()}",
           font=f_s, fill=MUTE)
    y += 50
    when = datetime.fromisoformat(o["billed_at"]) if o["billed_at"] else datetime.now()
    d.text((PAD, y), "Bill to", font=f_s, fill=MUTE)
    d.text((W - PAD, y), f"Bill no. {o['bill_no']}", font=f_b, fill=INK, anchor="ra")
    y += 30
    d.text((PAD, y), p["tally_name"], font=f_b, fill=INK)
    d.text((W - PAD, y), when.strftime("%d %b %Y, %I:%M %p").replace(" 0", " "),
           font=f, fill=INK, anchor="ra")
    y += 34
    d.text((PAD, y), f"Order {o['ref']}", font=f_s, fill=MUTE)
    y += 56

    cols = [(PAD, "Item", "la"), (600, "HSN", "la"), (820, "Qty", "ra"),
            (940, "Rate", "ra"), (1020, "GST", "ra"), (W - PAD, "Amount", "ra")]
    d.line((PAD, y, W - PAD, y), fill=INK, width=2)
    y += 14
    for x, h, a in cols:
        d.text((x, y), h, font=f_s, fill=MUTE, anchor=a)
    y += 38
    d.line((PAD, y, W - PAD, y), fill=RULE, width=1)
    for r in rows:
        it = cat[r["item_id"]]
        y += 18
        q = f"{r['qty']:g} {r['unit'] or it['base_unit'].lower()}".strip()
        vals = [it["tally_name"], it["hsn"] or "", q, _money(r["rate"]),
                f"{r['gst_rate']:g}%", _money(r["amount"])]
        for (x, _, a), v in zip(cols, vals):
            d.text((x, y), v, font=f, fill=INK, anchor=a)
        y += 34
        if r["base_qty"] != r["qty"]:
            d.text((cols[2][0], y), f"{r['base_qty']:g} {it['base_unit'].lower()}",
                   font=f_s, fill=MUTE, anchor="ra")
            d.text((cols[3][0], y), "per " + it["base_unit"].lower(),
                   font=f_s, fill=MUTE, anchor="ra")
            y += 28
        y += 8
        d.line((PAD, y, W - PAD, y), fill=RULE, width=1)

    y += 26
    qr_bottom = upi_block(img, d, y, t["grand"], o["bill_no"], f_b, f_s)
    def total_row(label, val, bold=False):
        nonlocal y
        d.text((840, y), label, font=f_b if bold else f, fill=INK if bold else MUTE)
        d.text((W - PAD, y), val, font=f_b if bold else f, fill=INK, anchor="ra")
        y += 40 if bold else 34
    total_row("Taxable value", _money(t["taxable"]))
    total_row("CGST", _money(t["cgst"]))
    total_row("SGST", _money(t["sgst"]))
    if t["round"]:
        total_row("Round off", ("+" if t["round"] > 0 else "") + f"{t['round']:.2f}")
    d.line((840, y, W - PAD, y), fill=INK, width=2)
    y += 14
    total_row("Total (Rs)", say.rupees(t["grand"]), bold=True)
    y = max(y + 10, qr_bottom + 16)
    d.text((PAD, y), f"Rupees {words(int(t['grand']))} only", font=f, fill=INK)
    y += 60
    d.text((PAD, y), "Made from a voice order and posted to Tally. Goods once sold "
           "are returned only as agreed with the shop.", font=f_s, fill=MUTE)

    img = img.crop((0, 0, W, y + PAD))
    stem = f"bill-{o['bill_no']}-{o['id']}"
    png, pdf = f"{stem}.png", f"{stem}.pdf"
    img.save(config.UPLOAD_DIR / png, optimize=True)
    img.save(config.UPLOAD_DIR / pdf, "PDF", resolution=150)
    return png, pdf
