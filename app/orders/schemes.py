"""Trade schemes ("10 peti par 1 peti free") on the Order line.

When a paid line qualifies, the free goods become their own order line at
rate 0: the read-back says so, the retailer's yes covers it, it reserves and
takes stock like any line, and it goes to Tally as a zero-amount inventory
line. Free goods are capped at what is in stock after the paid goods; a
shortfall is said in the read-back and sends the order to the owner.
An order just below a threshold hears it once ("1 peti aur lo to 1 peti
free"); nothing is ever added for it.
"""
import json
import math

from .. import catalog, db
from ..speech import say
from ..stock import book

FREE_NOTE = "scheme ka free maal"
SHORT_REASON = "scheme ka free maal poora stock mein nahi"


def active() -> list:
    return db.q("SELECT * FROM scheme WHERE active = 1 ORDER BY id")


def free_line_ids(order_id: int) -> set:
    return {r["line_id"] for r in db.q(
        "SELECT line_id FROM scheme_line WHERE order_id = ? AND line_id IS NOT "
        "NULL", order_id)}


def is_free(line_id: int) -> bool:
    return bool(db.one("SELECT 1 AS x FROM scheme_line WHERE line_id = ?",
                       line_id))


def _base_unit_word(it: dict) -> str:
    one = [k for k, v in it["units"].items() if v == 1]
    return one[0] if one else book.unit_word_base(it)


def _qty_in(it: dict, base: float, unit: str) -> tuple[float, str]:
    per = it["units"].get(unit, 1)
    if per and abs(base / per - round(base / per)) < 1e-9:
        return round(base / per), unit
    return base, _base_unit_word(it)


def _clear(order_id: int):
    ids = free_line_ids(order_id)
    for lid in ids:
        db.run("DELETE FROM order_line WHERE id = ?", lid)
    db.run("DELETE FROM scheme_line WHERE order_id = ?", order_id)


def sync(order: dict) -> list:
    """Recompute the free lines of an order from its paid lines. Returns
    notes for the read-back: [{"kind": "free"|"short"|"near", ...}]."""
    from . import service
    cat = catalog.by_id()
    oid = order["id"]
    _clear(oid)
    paid = [l for l in service.lines_of(oid) if l["item_id"] and
            l["status"] == "ok" and not l["options"]]
    notes = []
    pos = max([l["pos"] for l in service.lines_of(oid)] + [0]) + 1
    for s in active():
        if s["item_id"] not in cat or s["free_item_id"] not in cat:
            continue
        it, fit = cat[s["item_id"]], cat[s["free_item_id"]]
        per_buy = it["units"].get(s["buy_unit"])
        per_free = fit["units"].get(s["free_unit"])
        if not per_buy or not per_free:
            continue
        thresh = s["buy_qty"] * per_buy
        got = sum(l["base_qty"] or 0 for l in paid if l["item_id"] == it["id"])
        if got <= 0:
            continue
        times = math.floor(got / thresh + 1e-9)
        if times >= 1:
            want = times * s["free_qty"] * per_free
            used = sum(l["base_qty"] or 0 for l in paid if l["item_id"] == fit["id"])
            room = max(book.available(fit["id"], oid) - used, 0)
            give = min(want, room)
            lid = None
            if give > 0:
                qty, unit = _qty_in(fit, give, s["free_unit"])
                lid = db.run(
                    "INSERT INTO order_line(order_id, pos, phrase, family, item_id, "
                    "qty, unit, base_qty, rate, amount, gst_rate, confidence, "
                    "candidates, options, note, status) VALUES(?,?,?,?,?,?,?,?,?,"
                    "?,?,?,?,?,?,?)", oid, pos, f"scheme: {s['label']}", None,
                    fit["id"], qty, unit, give, 0, 0, fit["gst_rate"], "sure",
                    json.dumps([]), json.dumps(None),
                    f"{FREE_NOTE} ({s['label']})", "ok")
                pos += 1
            db.run("INSERT INTO scheme_line(order_id, scheme_id, line_id, "
                   "free_base, short_base) VALUES(?,?,?,?,?)", oid, s["id"], lid,
                   want, want - give)
            notes.append({"kind": "free" if give >= want else "short",
                          "scheme": s, "give": give, "want": want, "item": fit})
            continue
        rem = thresh - got
        near = rem <= per_buy if s["buy_qty"] >= 2 else rem <= 0.25 * thresh
        if near and not db.one("SELECT 1 AS x FROM scheme_hint WHERE order_id = ? "
                               "AND scheme_id = ?", oid, s["id"]):
            notes.append({"kind": "near", "scheme": s, "rem": rem, "item": it,
                          "free_item": fit})
    return notes


def mark_hinted(order_id: int, notes: list):
    for n in notes:
        if n["kind"] == "near":
            db.run("INSERT OR IGNORE INTO scheme_hint(order_id, scheme_id) "
                   "VALUES(?,?)", order_id, n["scheme"]["id"])


def words(notes: list) -> tuple[list, list]:
    """Read-back sentences (Roman, Devanagari) for the scheme notes."""
    ro, hi = [], []
    for n in notes:
        s = n["scheme"]
        if n["kind"] == "free":
            ro.append(f"Scheme: {s['label']}, free maal joda hai (rate 0)")
            hi.append(f"स्कीम में {say.item_hi(n['item']['id'])} फ्री जोड़ा है")
        elif n["kind"] == "short":
            fit = n["item"]
            have = (f"{book.in_cases(fit, n['give'])} hi joda" if n["give"] > 0
                    else "abhi kuch nahi bacha")
            ro.append(f"Scheme: {s['label']}, par free maal poora stock mein "
                      f"nahi ({have}). Malik dekh ke batayenge")
            hi.append("स्कीम का फ्री माल अभी पूरा स्टॉक में नहीं है, मालिक देख कर "
                      "बताएंगे")
        else:
            it, fit = n["item"], n["free_item"]
            q, u = _qty_in(it, n["rem"], s["buy_unit"])
            fq_ro, fq_hi = say.qty_pair(s["free_qty"], s["free_unit"])
            q_ro, q_hi = say.qty_pair(q, u)
            ro.append(f"{it['spoken']} {q_ro} aur lo to {fq_ro} "
                      f"{fit['spoken'] if fit['id'] != it['id'] else ''}".rstrip()
                      + " free")
            hi.append(f"{say.item_hi(it['id'])} {q_hi} और लो तो {fq_hi} फ्री")
    return ro, hi


def guard(order_id: int) -> list:
    r = db.one("SELECT COALESCE(SUM(short_base), 0) AS n FROM scheme_line "
               "WHERE order_id = ?", order_id)
    return [SHORT_REASON] if r and r["n"] > 1e-9 else []
