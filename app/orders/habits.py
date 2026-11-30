"""Habit reminder in the read-back (one per order, never added silently).

A party buys an item on a cycle when billed history has at least 3 buys
(on different days) of it; the cycle is the median gap. When the days since
the last buy reach the cycle plus 20 percent, the item is in stock for the
usual quantity, and the order does not already have that family, the
read-back offers it ONCE:

  "Gupta ji, Surf Excel ek kilo har hafte lete ho, 9 din ho gaye. Woh bhi
   bhejna ho to 'Surf bhi' boliye. Itna order sahi hai?"

The read-back's own question comes last, so a plain "haan" (or the "Haan,
bill banao" button) bills exactly the lines read back. The suggestion is
added only by its own button ("Surf bhi jodo") or by naming the item
("Surf bhi bhejo"), and then the order is read back again for a fresh yes.
"Surf nahi" (or its button) suppresses the item for that party for 7 days.
No suggestion when the order had a question, a short or pending line, or a
line to check.
"""
from datetime import datetime, timedelta
from statistics import median

from .. import catalog, db
from ..nlu import intent
from ..nlu.parse import parse_order
from ..speech import say
from ..stock import book
from .reply import Reply

MIN_BUYS = 3
LATE = 1.2            # 20 percent past the usual gap
QUIET_DAYS = 7
MIN_GAP = 2           # daily buyers are not a "habit" worth a reminder
STALE = 4             # 4 cycles late: the habit has stopped, stay quiet
NO_WORDS = {"nahi", "na", "no", "nako", "nai"}
MAT_VERBS = {"bhejo", "bhejna", "dena", "do", "lena", "chahiye", "jodo", ""}


def _day(ts: str):
    return datetime.fromisoformat(ts).date()


def cycles(pid: str) -> list:
    """[{item_id, gap, since, qty, unit, base_qty}] for items bought on a
    cycle by this party, most overdue first. Free scheme lines do not count."""
    rows = db.q(
        "SELECT l.item_id, l.qty, l.unit, l.base_qty, o.billed_at FROM order_line l "
        "JOIN orders o ON o.id = l.order_id WHERE o.party_id = ? AND "
        "o.state = 'billed' AND o.billed_at IS NOT NULL AND l.status = 'ok' AND "
        "l.item_id IS NOT NULL AND COALESCE(l.rate, 0) > 0 AND l.id NOT IN "
        "(SELECT line_id FROM scheme_line WHERE line_id IS NOT NULL) "
        "ORDER BY o.billed_at", pid)
    by = {}
    for r in rows:
        by.setdefault(r["item_id"], []).append(r)
    today = datetime.now().date()
    out = []
    for iid, rs in by.items():
        days = sorted({_day(r["billed_at"]) for r in rs})
        if len(days) < MIN_BUYS:
            continue
        gaps = [(b - a).days for a, b in zip(days, days[1:])]
        gap = median(gaps)
        since = (today - days[-1]).days
        if gap < MIN_GAP or since < LATE * gap or since > STALE * gap:
            continue
        last = rs[-1]
        out.append({"item_id": iid, "gap": gap, "since": since,
                    "qty": last["qty"], "unit": last["unit"],
                    "base_qty": last["base_qty"]})
    out.sort(key=lambda c: -c["since"] / c["gap"])
    return out


def quiet(pid: str, item_id: str) -> bool:
    """Declined in the last 7 days, or let pass (a plain haan) today."""
    since = (datetime.now() - timedelta(days=QUIET_DAYS)).isoformat(
        timespec="seconds")
    day = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
    return bool(db.one("SELECT 1 AS x FROM suggestion WHERE party_id = ? AND "
                       "item_id = ? AND ((state = 'declined' AND decided_at >= ?) "
                       "OR (state = 'ignored' AND decided_at >= ?))",
                       pid, item_id, since, day))


def offered(order_id: int):
    return db.one("SELECT * FROM suggestion WHERE order_id = ? AND state = "
                  "'offered' ORDER BY id DESC LIMIT 1", order_id)


def for_readback(order: dict, ls: list):
    """The one suggestion to show in this read-back, or None."""
    cur = offered(order["id"])
    cat = catalog.by_id()
    live = [l for l in ls if l["status"] != "removed"]
    fams = {cat[l["item_id"]]["family"] for l in live if l["item_id"]}
    if cur:
        it = cat.get(cur["item_id"])
        if it and it["family"] not in fams and \
                book.available(it["id"], order["id"]) >= (cur["qty"] or 0) * \
                it["units"].get(cur["unit"], 1):
            return cur
        db.run("UPDATE suggestion SET state = 'dropped', decided_at = ? WHERE "
               "id = ?", db.now(), cur["id"])
        return None
    if db.one("SELECT 1 AS x FROM suggestion WHERE order_id = ?", order["id"]):
        return None                                   # at most one per order
    if (order.get("clarify_turns") or 0) > 0:
        return None
    from .schemes import guard as scheme_short
    if scheme_short(order["id"]):
        return None
    if any(l["status"] in ("short", "pending", "unknown") or l["options"] or
           l["confidence"] != "sure" for l in live if not _free(l)):
        return None
    for c in cycles(order["party_id"]):
        it = cat.get(c["item_id"])
        if not it or it["family"] in fams or quiet(order["party_id"], it["id"]):
            continue
        if book.available(it["id"], order["id"]) < (c["base_qty"] or 0):
            continue
        sid = db.run("INSERT INTO suggestion(order_id, party_id, item_id, qty, "
                     "unit, gap_days, since_days, state, created_at) VALUES"
                     "(?,?,?,?,?,?,?,?,?)", order["id"], order["party_id"],
                     it["id"], c["qty"], c["unit"], c["gap"], c["since"],
                     "offered", db.now())
        return db.one("SELECT * FROM suggestion WHERE id = ?", sid)
    return None


def _free(l: dict) -> bool:
    from .schemes import is_free
    return is_free(l["id"])


def short_name(it: dict) -> str:
    return it["spoken"].split()[0]


def cycle_words(gap: float) -> tuple[str, str]:
    g = round(gap)
    if 6 <= g <= 8:
        return "har hafte", "हर हफ्ते"
    if 13 <= g <= 16:
        return "har do hafte", "हर दो हफ्ते"
    if 28 <= g <= 32:
        return "har mahine", "हर महीने"
    return f"har {g} din", f"हर {say.num_hi(g)} दिन"


def words(order: dict, s: dict) -> tuple[str, str]:
    cat = catalog.by_id()
    it = cat[s["item_id"]]
    p = db.one("SELECT * FROM party WHERE id = ?", order["party_id"])
    c_ro, c_hi = cycle_words(s["gap_days"])
    q_ro, q_hi = say.qty_pair(s["qty"], s["unit"])
    ro = (f"{p['spoken']}, {it['spoken']} {c_ro} lete ho, {s['since_days']} din "
          f"ho gaye. Woh bhi ({q_ro}) bhejna ho to '{short_name(it)} bhi' boliye.")
    # the read-back already said his name; once is enough in the voice
    hi = (f"और, {say.item_hi(it['id'])} आप {c_hi} "
          f"लेते हो, {say.num_hi(s['since_days'])} दिन हो गए। वो भी {q_hi} भेजना हो, "
          f"तो बोलिए, {say.item_hi(it['id']).split()[0]} भी।")
    return ro, hi


def buttons(s: dict) -> list:
    it = catalog.by_id()[s["item_id"]]
    n = short_name(it)
    return [{"id": f"sugg:{s['id']}", "label": f"{n} bhi jodo"},
            {"id": f"suggno:{s['id']}", "label": f"{n} nahi"}]


# ---------- the retailer's answer ----------

def _decide(s: dict, state: str):
    db.run("UPDATE suggestion SET state = ?, decided_at = ? WHERE id = ?",
           state, db.now(), s["id"])
    db.event("suggestion", {"item": s["item_id"], "state": state},
             order_id=s["order_id"])


def accept(order: dict, s: dict, qty=None, unit=None) -> list:
    from . import service
    cat = catalog.by_id()
    it = cat[s["item_id"]]
    qty = qty or s["qty"]
    unit = unit if unit in it["units"] else s["unit"]
    need = qty * it["units"].get(unit, 1)
    if book.available(it["id"], order["id"]) < need:
        _decide(s, "gone")
        r = service.next_step(order)
        r.insert(0, Reply(f"Maaf kijiye, {it['spoken']} abhi utna stock mein "
                          "nahi bacha, nahi joda.",
                          f"माफ़ कीजिए, {say.item_hi(it['id'])} अभी उतना स्टॉक में "
                          "नहीं बचा।", order_id=order["id"], to=order["party_id"]))
        return r
    _decide(s, "added")
    ls = service.lines_of(order["id"])
    l = service.add_line(order, max([x["pos"] for x in ls] + [0]) + 1, {
        "phrase": f"{it['spoken']} (yaad dilaya)", "qty": qty, "unit": unit,
        "family": it["family"],
        "candidates": [{"item_id": it["id"], "score": 100}]})
    l["note"] = "yaad dilane par aapne joda"
    service.save_line(l)
    return service.next_step(order)


def decline(order: dict, s: dict) -> list:
    from . import service
    _decide(s, "declined")
    return service.next_step(order)


def on_button(order: dict | None, kind: str, sid: int) -> list | None:
    s = db.one("SELECT * FROM suggestion WHERE id = ?", sid)
    if not s or not order or s["order_id"] != order["id"] or \
            s["state"] != "offered" or order["state"] != "awaiting_confirm":
        return None                           # the caller says "purana sawaal"
    return accept(order, s) if kind == "sugg" else decline(order, s)


def on_text(order: dict, text: str) -> list | None:
    """'Surf bhi bhejo' adds the suggestion; 'Surf nahi' declines it.
    Anything else (a plain haan included) is not about the suggestion."""
    if not order or order["state"] != "awaiting_confirm":
        return None
    s = offered(order["id"])
    if not s:
        return None
    cat = catalog.by_id()
    it = cat[s["item_id"]]
    lines = parse_order(text, catalog.items())
    fams = {l.get("family") for l in lines if l.get("family")}
    if fams != {it["family"]}:
        return None
    words = text.lower().replace(",", " ").split()
    said_no = bool(set(words) & NO_WORDS) or any(
        w == "mat" and nx in MAT_VERBS for w, nx in zip(words, words[1:] + [""]))
    if any(w.startswith(("bhul", "bhool")) for w in words):
        said_no = False                   # "Surf mat bhulna": a yes, not a no
    if said_no or any(l.get("remove") for l in lines):
        return decline(order, s)
    l = next(x for x in lines if x.get("family") == it["family"])
    cands = l.get("candidates") or []
    top = cands[0]["score"] if cands else 0
    ok = [c["item_id"] for c in cands if top - c["score"] <= 10]
    if it["id"] not in ok:
        return None                    # a different pack: a normal correction
    if intent.is_cancel(text):
        return None
    return accept(order, s, l.get("qty"), l.get("unit"))


def close(order_id: int):
    """At billing: a suggestion still on offer was not taken."""
    db.run("UPDATE suggestion SET state = 'ignored', decided_at = ? WHERE "
           "order_id = ? AND state = 'offered'", db.now(), order_id)
