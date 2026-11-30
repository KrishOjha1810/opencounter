"""The stock book: append-only moves, reservations, and the reorder rule.

on_hand   = sum of stock_move.qty_base
reserved  = sum of active reservations (confirmed orders not yet billed)
available = on_hand - reserved
"""
import math
from datetime import datetime, timedelta

from .. import catalog, db

WINDOW_DAYS = 28


def on_hand(item_id: str) -> float:
    r = db.one("SELECT COALESCE(SUM(qty_base), 0) AS n FROM stock_move "
               "WHERE item_id = ?", item_id)
    return r["n"]


def reserved(item_id: str, exclude_order: int | None = None) -> float:
    r = db.one("SELECT COALESCE(SUM(qty_base), 0) AS n FROM reservation "
               "WHERE item_id = ? AND status = 'active' AND order_id IS NOT ?",
               item_id, exclude_order)
    return r["n"]


def available(item_id: str, exclude_order: int | None = None) -> float:
    return on_hand(item_id) - reserved(item_id, exclude_order)


def move(item_id: str, qty_base: float, kind: str, ref_type: str,
         ref_id, actor: str):
    db.run("INSERT INTO stock_move(item_id, qty_base, kind, ref_type, ref_id, "
           "actor, at) VALUES(?,?,?,?,?,?,?)", item_id, qty_base, kind,
           ref_type, ref_id, actor, db.now())


def reserve(order_id: int, lines: list):
    """lines: [(item_id, qty_base)]. Replaces any earlier reservation."""
    release(order_id)
    for item_id, qty in lines:
        if item_id and qty > 0:
            db.run("INSERT INTO reservation(order_id, item_id, qty_base, "
                   "status) VALUES(?,?,?, 'active')", order_id, item_id, qty)


def release(order_id: int):
    db.run("UPDATE reservation SET status = 'released' WHERE order_id = ? "
           "AND status = 'active'", order_id)


def bill(order_id: int, lines: list, actor: str):
    """Write the sale moves and close the reservations."""
    for item_id, qty in lines:
        if item_id and qty > 0:
            move(item_id, -qty, "sale", "order", order_id, actor)
    db.run("UPDATE reservation SET status = 'billed' WHERE order_id = ? "
           "AND status = 'active'", order_id)


def sold_since(item_id: str, days: int = WINDOW_DAYS) -> float:
    since = (datetime.now() - timedelta(days=days)).isoformat()
    r = db.one("SELECT COALESCE(-SUM(qty_base), 0) AS n FROM stock_move "
               "WHERE item_id = ? AND kind = 'sale' AND at >= ?", item_id,
               since)
    return r["n"]


def case_of(it: dict) -> tuple:
    """The biggest unit traders count this item in (peti, bora, box...)."""
    units = {k: v for k, v in it["units"].items() if v > 1}
    if not units:
        return it["base_unit"], 1
    word = max(units, key=units.get)
    return word, units[word]


def row(it: dict, oh=None, rs=None, sold=None) -> dict:
    if oh is None:
        oh, rs, sold = on_hand(it["id"]), reserved(it["id"]), sold_since(it["id"])
    av = oh - rs
    avg = sold / WINDOW_DAYS
    rop = avg * (it.get("lead_days", 2) + it.get("safety_days", 2))
    cword, csize = case_of(it)
    low = av <= rop and avg > 0 or av <= 0
    need = rop + 7 * avg - av
    suggest = max(1, math.ceil(need / csize)) if low and need > 0 else (
        1 if low else 0)
    return {"item_id": it["id"], "name": it["tally_name"],
            "family": it["family"], "spoken": it["spoken"], "mrp": it["mrp"],
            "mrp_batch": it["mrp_batch"], "base_unit": it["base_unit"],
            "on_hand": oh, "reserved": rs, "available": av,
            "case_unit": cword, "case_size": csize,
            "avg_daily": round(avg, 2), "reorder_point": round(rop, 1),
            "low": bool(low), "suggest_cases": suggest}


def rows() -> list:
    """Every item's row, from three grouped queries instead of three per item."""
    since = (datetime.now() - timedelta(days=WINDOW_DAYS)).isoformat()
    oh = _sums("SELECT item_id, SUM(qty_base) AS n FROM stock_move GROUP BY item_id")
    rs = _sums("SELECT item_id, SUM(qty_base) AS n FROM reservation WHERE "
               "status = 'active' GROUP BY item_id")
    sold = _sums("SELECT item_id, -SUM(qty_base) AS n FROM stock_move WHERE "
                 "kind = 'sale' AND at >= ? GROUP BY item_id", since)
    return [row(it, oh.get(it["id"], 0), rs.get(it["id"], 0),
                sold.get(it["id"], 0)) for it in catalog.items()]


def _sums(sql: str, *args) -> dict:
    return {r["item_id"]: r["n"] for r in db.q(sql, *args) if r["n"] is not None}


def low_items() -> list:
    return [r for r in rows() if r["low"]]


def moves(item_id: str, limit: int = 20) -> list:
    return db.q("SELECT qty_base, kind, ref_type, ref_id, actor, at FROM "
                "stock_move WHERE item_id = ? ORDER BY id DESC LIMIT ?",
                item_id, limit)


def in_cases(it: dict, qty_base: float) -> str:
    """'3 peti 12' style, for speech and the screen."""
    cword, csize = case_of(it)
    if csize <= 1:
        return f"{fmt(qty_base)} {it['base_unit'].lower()}"
    whole, rest = divmod(int(round(qty_base)), int(csize))
    if whole and rest:
        return f"{whole} {cword} aur {rest} {unit_word_base(it)}"
    if whole:
        return f"{whole} {cword}"
    return f"{rest} {unit_word_base(it)}"


def unit_word_base(it: dict) -> str:
    b = it["base_unit"].lower()
    return {"pcs": "piece", "kg": "kilo", "jar": "jar"}.get(b, b)


def fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"
