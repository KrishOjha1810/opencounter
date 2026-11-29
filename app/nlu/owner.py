"""Owner line messages: stock in, stock questions, counts, approvals.

parse_owner(text, catalog) -> {"intent", "lines", "supplier_hint"}
Lines are the parse_order line dicts plus "rate" and "rate_unit"
("380 rupaye peti" gives rate 380.0, rate_unit "peti").
"""
import re

from . import intent as _intent
from .index import STOP
from .normalise import norm
from .parse import parse_lines, public

COUNT_RX = re.compile(r"\b(asal|asli|gin liya|gin li|ginti|gina|counted|count|actually|physically|asal mein)\b")
IN_RX = re.compile(r"\b(aaya|aayi|aaye|aa gaya|aa gayi|aa gaye|received|utra|utri|utre|"
                   r"kharida|kharidi|purchase|mila|mili|mil gaya|aai|ayi|aya)\b")
LOW_RX = re.compile(r"\b(khatam|khatm|khtam|khatham|mangwana|mangana|mangwa|mangwani|kam ho|low stock|"
                    r"reorder|kya lana|kya mangaye|order karna hai)\b")
QUERY_RX = re.compile(r"\b(kitna|kitni|kitne|stock)\b")
SUMMARY_RX = re.compile(r"\b(hisab|hisaab|hisaab|his aab|hai saath|aaj ka kaam|summary|report|bikri|bika|kitne order|"
                        r"order kitne|aaj ka total|sale kitni|galla)\b")
APPROVE_RX = re.compile(r"\b(bana do|bill bana|bill kar|approve|bill bhej|bill nikal|"
                        r"bill banao|banao)\b")
SUPPLIER_RX = re.compile(r"((?:[a-z]+\s+){0,2}[a-z]+)\s+se\s+(?:aaya|aayi|aaye|maal|aa|mila|bill)")
SUPPLIER_RX2 = re.compile(r"\b(?:supplier|from|party)\s+([a-z]+(?:\s+[a-z]+)?)")


def _supplier(s: str):
    for rx in (SUPPLIER_RX, SUPPLIER_RX2):
        m = rx.search(s)
        if m:
            words = [w for w in m.group(1).split() if w not in STOP and not w.isdigit()]
            if words:
                return " ".join(words)
    return None


def parse_owner(text: str, catalog: list) -> dict:
    s = norm(text)
    out = {"intent": "other", "lines": [], "supplier_hint": None}
    if not s:
        return out
    lines = [public(l, owner=True) for l in parse_lines(text, catalog, owner=True)]
    with_item = [l for l in lines if l["family"] or l["qty"] is not None]
    has_qty = any(l["qty"] is not None for l in lines)
    if COUNT_RX.search(s) and has_qty:
        out.update(intent="count", lines=with_item)
    elif IN_RX.search(s) and any(l["family"] for l in lines):
        # only lines that name an item; stray number words are not items
        out.update(intent="stock_in", lines=[l for l in with_item if l["family"]],
                   supplier_hint=_supplier(s))
    elif LOW_RX.search(s):
        out["intent"] = "low_stock"
    elif QUERY_RX.search(s) and any(l["family"] for l in lines):
        for l in with_item:
            l["qty"] = None
            l["unit"] = None
        out.update(intent="stock_query", lines=[l for l in with_item if l["family"]])
    elif SUMMARY_RX.search(s):
        out["intent"] = "summary"
    elif APPROVE_RX.search(s):
        out["intent"] = "approve"
    elif _intent.is_cancel(text, catalog):
        out["intent"] = "cancel"
    elif _intent.is_yes(text, catalog):
        out["intent"] = "yes"
    elif _intent.is_no(text, catalog):
        out["intent"] = "no"
    elif re.search(r"\bmaal\b", s) and has_qty:
        out.update(intent="stock_in", lines=with_item, supplier_hint=_supplier(s))
    else:
        out["lines"] = with_item
    return out
