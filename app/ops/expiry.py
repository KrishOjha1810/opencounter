"""Expiry dates on purchases, and simple batches.

A purchase line can carry an expiry date: spoken ("expiry March 2027") or
printed on the supplier's bill ("EXP 03/27" in the row). When the purchase
is confirmed each such line becomes a batch (item, expiry, quantity).

The stock book is not changed: on_hand is still the sum of moves. What is
left of each batch is worked out from on_hand, first-expiry-first-out:
sales are taken to use up the earliest expiry first, so the stock still on
hand sits in the latest-expiring batches. Stock beyond all known batches
has no expiry on record (and is taken to be the oldest).
"""
import re
from datetime import date, timedelta

from .. import catalog, db
from ..orders import state
from ..orders.reply import Reply
from ..speech import say
from ..stock import book
from . import words

WINDOW = 60


def set_line(purchase_id: int, line_id: int, iso: str):
    db.run("INSERT INTO purchase_expiry(line_id, purchase_id, expiry) VALUES(?,?,?) "
           "ON CONFLICT(line_id) DO UPDATE SET expiry = excluded.expiry", line_id,
           purchase_id, iso)


def of_purchase(purchase_id: int) -> dict:
    return {r["line_id"]: r["expiry"] for r in db.q(
        "SELECT * FROM purchase_expiry WHERE purchase_id = ?", purchase_id)}


def from_rows(purchase_id: int) -> int:
    """Expiry printed in a bill row ('EXP 03/27', 'Exp: 31/03/2027')."""
    n = 0
    for l in db.q("SELECT id, raw_text FROM purchase_line WHERE purchase_id = ?", purchase_id):
        raw = l["raw_text"] or ""
        m = re.search(r"\b(exp\w*|best before|bb)\b[:.\s]*([0-9][0-9/\-. ]{3,10})", raw, re.I)
        if not m:
            continue
        got = words.parse_expiry("expiry " + m.group(2))
        if got and got.get("kind") == "date":
            set_line(purchase_id, l["id"], got["date"])
            n += 1
    return n


def lines_for(purchase_id: int, text: str) -> list | None:
    """Which lines of the purchase an expiry is for: the item named, or the
    only line. None when it cannot be told."""
    from ..nlu import parse
    from ..orders import owner
    ls = [l for l in owner.plines(purchase_id) if l["item_id"]]
    if len(ls) == 1:
        return ls
    cat = catalog.by_id()
    fams = [l["family"] for l in parse.parse_order(text, catalog.items()) if l.get("family")]
    if fams:
        hit = [l for l in ls if cat[l["item_id"]]["family"] in fams]
        return hit or None
    return None


def ask_vague(phone: str, purchase_id: int | None) -> Reply:
    state.ask(phone, "expiry_q", purchase_id=purchase_id)
    return Reply("Expiry ki pakki tareekh boliye, jaise 'expiry March 2027'. Is tarah se "
                 "tareekh pakki nahi hoti.",
                 "एक्सपायरी की पक्की तारीख बोलिए, जैसे मार्च दो हज़ार सत्ताईस।",
                 line="owner", to=phone)


def attach(phone: str, purchase_id: int, text: str, got: dict) -> list:
    """Put a spoken expiry on the open purchase. Asks when the date is not
    exact, is already past, or the item is not clear."""
    from ..orders import owner
    if not got or got["kind"] != "date":
        return [ask_vague(phone, purchase_id)]
    if got["date"] < date.today().isoformat():
        state.ask(phone, "expiry_q", purchase_id=purchase_id)
        return [Reply(f"{got['spoken']} to nikal chuka. Sahi expiry boliye.",
                      "यह तारीख तो निकल चुकी। सही एक्सपायरी बोलिए।", line="owner", to=phone)]
    ls = lines_for(purchase_id, text)
    if not ls:
        state.ask(phone, "expiry_q", purchase_id=purchase_id, date=got["date"])
        cat = catalog.by_id()
        names = ", ".join(cat[l["item_id"]]["spoken"] for l in owner.plines(purchase_id)
                          if l["item_id"])
        return [Reply(f"Kis cheez ki expiry {got['spoken']}? ({names}). Naam ke saath boliye, "
                      f"jaise 'Maggi ki expiry {got['spoken']}'.",
                      "किस चीज़ की एक्सपायरी? नाम के साथ बोलिए।", line="owner", to=phone)]
    for l in ls:
        set_line(purchase_id, l["id"], got["date"])
    cat = catalog.by_id()
    names = ", ".join(cat[l["item_id"]]["spoken"] for l in ls)
    p = db.one("SELECT * FROM purchase WHERE id = ?", purchase_id)
    out = [Reply(f"Expiry {got['spoken']} likh li: {names}.",
                 f"एक्सपायरी {words.month_hi(got['date'])} लिख ली।", line="owner", to=phone,
                 purchase_id=purchase_id)]
    if p and p["state"] == "reviewing":
        out += owner.purchase_readback(p, phone)
    return out


def on_confirm(purchase_id: int):
    """Purchase confirmed: each line with an expiry becomes a batch."""
    from ..orders import owner
    exp = of_purchase(purchase_id)
    for l in owner.plines(purchase_id):
        if l["id"] in exp and l["item_id"] and (l["base_qty"] or 0) > 0:
            if db.one("SELECT 1 x FROM stock_batch WHERE line_id = ?", l["id"]):
                continue
            db.run("INSERT INTO stock_batch(item_id, expiry, qty_base, purchase_id, line_id, "
                   "source, created_at) VALUES(?,?,?,?,?, 'purchase', ?)", l["item_id"],
                   exp[l["id"]], l["base_qty"], purchase_id, l["id"], db.now())


def batches_left(item_id: str) -> list:
    """Batches with what is left in each (first expiry first out)."""
    left = max(book.on_hand(item_id), 0)
    out = []
    for b in db.q("SELECT * FROM stock_batch WHERE item_id = ? AND expiry IS NOT NULL "
                  "ORDER BY expiry DESC, id DESC", item_id):
        take = min(left, b["qty_base"])
        left -= take
        b["left"] = take
        out.append(b)
    return [b for b in out if b["left"] > 1e-9][::-1]


def expiring(days: int = WINDOW) -> list:
    until = (date.today() + timedelta(days=days)).isoformat()
    cat = catalog.by_id()
    out = []
    for r in db.q("SELECT DISTINCT item_id FROM stock_batch"):
        if r["item_id"] not in cat:
            continue
        for b in batches_left(r["item_id"]):
            if b["expiry"] <= until:
                out.append({"item_id": r["item_id"], "name": cat[r["item_id"]]["tally_name"],
                            "spoken": cat[r["item_id"]]["spoken"], "expiry": b["expiry"],
                            "qty_base": b["left"],
                            "qty": book.in_cases(cat[r["item_id"]], b["left"]),
                            "days": (date.fromisoformat(b["expiry"]) - date.today()).days})
    out.sort(key=lambda x: x["expiry"])
    return out


def answer(days: int = WINDOW) -> Reply:
    rows = expiring(days)
    if not rows:
        return Reply(f"Agle {days} din mein kuch expire nahi ho raha (jitni expiry likhi hai).",
                     f"अगले {say.num_hi(days)} दिन में कुछ एक्सपायर नहीं हो रहा।", line="owner")
    ro, hi = [], []
    for r in rows[:6]:
        when = "nikal chuki" if r["days"] < 0 else f"{r['days']} din mein"
        ro.append(f"{r['spoken']} {r['qty']} ({words.month_ro(r['expiry'])}, {when})")
        hi.append(f"{say.item_hi(r['item_id'])} {say.num_hi(max(r['days'], 0))} दिन में")
    more = f" Aur {len(rows) - 6}." if len(rows) > 6 else ""
    return Reply(f"Agle {days} din mein expire: " + "; ".join(ro) + "." + more +
                 " Pehle yahi bechiye.",
                 "जल्दी एक्सपायर होने वाला: " + "। ".join(hi) + "। पहले यही बेचिए।",
                 line="owner")
