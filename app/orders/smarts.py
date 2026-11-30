"""Retailer smarts on the Order line, wired into service.py through a few
named hooks: enquiries (enquiry.py), habit reminders (habits.py), the
shop's own words (vocab.py) and trade schemes (schemes.py).

before() runs ahead of the normal order flow; readback_* add to the
read-back; after_bill() runs once a bill is made. Nothing here bills or
adds a line without the retailer's explicit yes on the exact lines.
"""
import hashlib
import json

from .. import db
from . import enquiry, habits, nudge, schemes, vocab
from .reply import Reply


def sig(order_id: int) -> str:
    """A short fingerprint of what a read-back said. A "Haan" button from an
    older read-back of the same order must not bill lines changed since."""
    from . import service
    rows = sorted((l["item_id"] or "", float(l["base_qty"] or 0),
                   float(l["rate"] or 0), l["status"])
                  for l in service.lines_of(order_id)
                  if l["status"] != "removed" and l["item_id"])
    return hashlib.sha1(json.dumps(rows).encode()).hexdigest()[:8]


def _stale(pid: str) -> list:
    return [Reply("Yeh purana sawaal tha. Naya order bol dijiye.",
                  "यह पुराना सवाल था। नया ऑर्डर बोल दीजिए।", to=pid)]


def _reminder(order: dict) -> list:
    """After an enquiry while an order is open: say the open question again
    (without counting it as a new turn)."""
    from . import service
    order = db.one("SELECT * FROM orders WHERE id = ?", order["id"])
    if order["state"] == "awaiting_confirm":
        return [service.readback(order, service.lines_of(order["id"]))]
    l = next((x for x in service.lines_of(order["id"])
              if x["id"] == order["pending_line"]), None)
    if l and l["options"]:
        q = service.question(order, l)
        q.text = "Aapka order: " + q.text
        q.hi = "आपका ऑर्डर। " + q.hi
        return [q]
    return []


def _answers_short(order: dict | None, text: str) -> bool:
    """'jitna milega utna bhej do' answers the short-stock question."""
    from . import service
    if not order or order["state"] != "clarifying":
        return False
    l = next((x for x in service.lines_of(order["id"])
              if x["id"] == order["pending_line"]), None)
    return bool(l and l["options"] and l["options"].get("kind") == "short"
                and service._short(text) is not None)


async def before(pid: str, text: str, button: str | None) -> tuple[list, str | None]:
    """(replies, text for the normal flow). Text None: fully handled here."""
    from . import service
    if not service.party(pid):
        return [], text
    order = service.open_order(pid)
    if button:
        kind, _, rest = button.partition(":")
        if kind in ("sugg", "suggno"):
            try:
                sid = int(rest)
            except ValueError:
                return _stale(pid), None
            r = habits.on_button(order, kind, sid)
            return (r if r is not None else _stale(pid)), None
        if kind in ("nudge_yes", "nudge_no"):
            try:
                nid = int(rest)
            except ValueError:
                return _stale(pid), None
            r = nudge.on_button(pid, kind, nid)
            return (r if r is not None else _stale(pid)), None
        if kind == "yes":
            parts = button.split(":")
            if len(parts) >= 3 and order and str(order["id"]) == parts[1] and \
                    order["state"] == "awaiting_confirm" and parts[2] != sig(order["id"]):
                r = service.readback(order, service.lines_of(order["id"]))
                r.text = "Order badal chuka hai. " + r.text
                r.hi = "ऑर्डर बदल चुका है। " + r.hi
                return [r], None
        return [], text
    if not text:
        return [], text
    r = nudge.on_text(pid, order, text)     # "abhi stock hai" is an answer, not an enquiry
    if r is not None:
        return r, None
    out = []
    split = None if _answers_short(order, text) else enquiry.split(pid, text, order)
    if split is not None:
        out, text = split
        if not text:
            return out + (_reminder(order) if order else []), None
    from ..ops import words as ops_words
    if ops_words.wants_return(text):
        return out, text                  # a return, never an add or a correction
    for hook in (habits.on_text, vocab.on_text):
        r = hook(order, text)
        if r is not None:
            return out + r, None
    return out, text


def readback_lines(order: dict) -> tuple[list, list]:
    """Sync the free scheme lines, then the fresh lines and scheme notes."""
    from . import service
    notes = schemes.sync(order)
    return service.lines_of(order["id"]), notes


def line_words(order_id: int, l: dict, cache: dict) -> tuple[str, str]:
    """Extra words after one read-back line: free goods, a learned word."""
    if "free" not in cache:
        cache["free"] = schemes.free_line_ids(order_id)
        cache["words"] = vocab.word_lines(order_id)
    if l["id"] in cache["free"]:
        return " free (scheme)", " फ्री, स्कीम में"
    if l["id"] in cache["words"]:
        return (f", jo aap '{cache['words'][l['id']]}' bolte ho",
                ", जो आप अपने शब्द में बोलते हो")
    return "", ""


def readback_extras(order: dict, ls: list, notes: list) -> tuple[str, str, list | None, str, str]:
    """(roman, devanagari, buttons or None, question roman, question hi)."""
    ro, hi = schemes.words(notes)
    schemes.mark_hinted(order["id"], notes)
    s = habits.for_readback(order, ls)
    text_ro = " ".join(x + "." for x in ro)
    text_hi = " ".join(x + "।" for x in hi)
    yes = {"id": f"yes:{order['id']}:{sig(order['id'])}", "label": "Haan, sahi hai"}
    tail = [{"id": f"edit:{order['id']}", "label": "Badlo"},
            {"id": f"cancel:{order['id']}", "label": "Cancel"}]
    if not s:
        return text_ro, text_hi, [yes] + tail, "Sahi hai?", "सही है?"
    h_ro, h_hi = habits.words(order, s)
    yes["label"] = "Haan, bill banao"
    return ((text_ro + " " + h_ro).strip(), (text_hi + " " + h_hi).strip(),
            [yes] + habits.buttons(s) + tail, "Itna order sahi hai?",
            "इतना ऑर्डर सही है?")


def guard(order_id: int) -> list:
    return schemes.guard(order_id)


def after_bill(order_id: int) -> list:
    """Learn from the billed order and close any suggestion left on offer."""
    habits.close(order_id)
    try:
        vocab.after_bill(order_id)
    except Exception as e:           # learning must never block a bill
        db.event("error", {"where": "vocab.after_bill", "error": str(e)},
                 order_id=order_id)
    return []


def going_to_ask(order: dict):
    """The order goes back to a question: free lines wait for the next
    read-back (they are only ever billed after a yes on a read-back)."""
    schemes._clear(order["id"])
