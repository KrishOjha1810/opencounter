"""Restock reminder sent first, without an order coming in.

Once a day (OC_NUDGE_AT, default 10:30) each party with a due habit item
gets at most ONE message on the order line:

  "Namaste Gupta ji! Surf Excel ek kilo aap har hafte lete ho, 9 din ho
   gaye. Ek peti bhej doon, ya abhi stock hai?"

"Haan, bhejo" starts a normal order for the usual quantity, so the usual
read-back and "haan" still come before any bill. "Abhi stock hai" mutes the
item for QUIET_DAYS through the same suggestion table habits.quiet reads.
"""
import asyncio
import os
import time
from datetime import datetime, timedelta

from .. import catalog, db
from ..nlu import intent
from ..nlu.parse import parse_order
from ..speech import say
from ..stock import book
from . import habits
from .reply import Reply

QUIET_DAYS = habits.QUIET_DAYS
OPEN_HOURS = 48          # a nudge older than this is no longer answered
NO_WORDS = habits.NO_WORDS | {"mat", "rehne"}


def nudge_at() -> tuple | None:
    raw = os.environ.get("OC_NUDGE_AT", "10:30")
    if raw.strip().lower() in ("off", "none", "0", ""):
        return None
    try:
        h, m = (int(x) for x in raw.strip().split(":"))
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except ValueError:
        pass
    return 10, 30


def _recent(pid: str, item_id: str) -> bool:
    since = (datetime.now() - timedelta(days=QUIET_DAYS)).isoformat(timespec="seconds")
    return bool(db.one("SELECT 1 AS x FROM nudge WHERE party_id = ? AND item_id = ? "
                       "AND created_at >= ?", pid, item_id, since))


def _due_for(pid: str):
    from . import service
    if service.open_order(pid):
        return None
    cat = catalog.by_id()
    for c in habits.cycles(pid):
        it = cat.get(c["item_id"])
        if not it or habits.quiet(pid, it["id"]) or _recent(pid, it["id"]):
            continue
        if book.available(it["id"]) < (c["base_qty"] or 0):
            continue
        return c
    return None


def due_nudges() -> list:
    """[{party_id, item_id, gap, since, qty, unit, base_qty}], one per party."""
    out = []
    for p in db.q("SELECT id FROM party ORDER BY id"):
        c = _due_for(p["id"])
        if c:
            out.append({"party_id": p["id"], **c})
    return out


def _words(pid: str, n: dict) -> tuple[str, str]:
    it = catalog.by_id()[n["item_id"]]
    p = db.one("SELECT * FROM party WHERE id = ?", pid)
    c_ro, c_hi = habits.cycle_words(n["gap_days"])
    q_ro, q_hi = say.qty_pair(n["qty"], n["unit"])
    q_ro = q_ro[:1].upper() + q_ro[1:]
    ro = (f"Namaste {p['spoken']}! {it['spoken']} aap {c_ro} lete ho, "
          f"{n['since_days']} din ho gaye. {q_ro} bhej doon, ya abhi stock hai?")
    hi = (f"नमस्ते {say.party_hi(pid, p['spoken'])}! {say.item_hi(it['id'], it['spoken'])} "
          f"आप {c_hi} लेते हो, {say.num_hi(n['since_days'])} दिन हो गए। "
          f"{q_hi} भेज दूँ, या अभी स्टॉक है?")
    return ro, hi


def send(pid: str) -> Reply | None:
    """Record and build the one nudge for this party, or None if nothing is due."""
    c = _due_for(pid)
    if not c:
        return None
    nid = db.run("INSERT INTO nudge(party_id, item_id, qty, unit, base_qty, gap_days, "
                 "since_days, state, created_at) VALUES(?,?,?,?,?,?,?,?,?)", pid,
                 c["item_id"], c["qty"], c["unit"], c["base_qty"], c["gap"],
                 c["since"], "sent", db.now())
    n = db.one("SELECT * FROM nudge WHERE id = ?", nid)
    ro, hi = _words(pid, n)
    db.event("nudge", {"party": pid, "item": c["item_id"]})
    return Reply(ro, hi, line="order", to=pid,
                 buttons=[{"id": f"nudge_yes:{nid}", "label": "Haan, bhejo"},
                          {"id": f"nudge_no:{nid}", "label": "Abhi stock hai"}])


def run_now() -> list:
    out = []
    for d in due_nudges():
        r = send(d["party_id"])
        if r:
            out.append(r)
    return out


# ---------- the shopkeeper's answer ----------

def pending(pid: str):
    since = (datetime.now() - timedelta(hours=OPEN_HOURS)).isoformat(timespec="seconds")
    return db.one("SELECT * FROM nudge WHERE party_id = ? AND state = 'sent' AND "
                  "created_at >= ? ORDER BY id DESC LIMIT 1", pid, since)


def _decide(n: dict, state: str, order_id=None):
    db.run("UPDATE nudge SET state = ?, decided_at = ?, order_id = ? WHERE id = ?",
           state, db.now(), order_id, n["id"])


def yes(n: dict) -> list:
    from . import service
    it = catalog.by_id()[n["item_id"]]
    pl = {"phrase": f"{it['spoken']} (yaad dilaya)", "qty": n["qty"], "unit": n["unit"],
          "family": it["family"], "candidates": [{"item_id": it["id"], "score": 100}]}
    order = service.new_order(n["party_id"], "nudge: haan, bhejo", None, [pl])
    _decide(n, "yes", order["id"])
    return service.next_step(order)


def no(n: dict) -> list:
    _decide(n, "no")
    # the same row habits.quiet reads, so the read-back stays quiet too
    db.run("INSERT INTO suggestion(order_id, party_id, item_id, qty, unit, gap_days, "
           "since_days, state, created_at, decided_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
           None, n["party_id"], n["item_id"], n["qty"], n["unit"], n["gap_days"],
           n["since_days"], "declined", db.now(), db.now())
    p = db.one("SELECT * FROM party WHERE id = ?", n["party_id"])
    return [Reply(f"Theek hai {p['spoken']}, jab chahiye bol dena.",
                  f"ठीक है {say.party_hi(p['id'], p['spoken'])}, जब चाहिए बोल देना।",
                  to=n["party_id"])]


def on_button(pid: str, kind: str, nid: int) -> list | None:
    from . import service
    n = db.one("SELECT * FROM nudge WHERE id = ?", nid)
    if not n or n["party_id"] != pid or n["state"] != "sent" or service.open_order(pid):
        return None
    return yes(n) if kind == "nudge_yes" else no(n)


def on_text(pid: str, order, text: str) -> list | None:
    """'haan bhej do' or 'stock hai' / 'nahi' right after a nudge. A message
    naming some other item is a normal order and is left alone."""
    if order or not text:
        return None
    n = pending(pid)
    if not n:
        return None
    fam = catalog.by_id()[n["item_id"]]["family"]
    fams = {l.get("family") for l in parse_order(text, catalog.items()) if l.get("family")}
    if fams - {fam}:
        return None
    words = set(text.lower().replace(",", " ").replace("!", " ").split())
    if "stock" in words or words & NO_WORDS:
        return no(n)
    if fams:
        return None          # "Surf do peti": a normal order with its own quantity
    if intent.is_yes(text) or any(w.startswith("bhej") for w in words):
        return yes(n)
    return None


# ---------- once a day ----------

_DONE = {"day": None}


def due(now: datetime) -> bool:
    at = nudge_at()
    return at is not None and (now.hour, now.minute) >= at


async def loop(deliver, every: float = 60.0):
    """Background task in the app lifespan, like ops.summary.loop. The 7-day
    per-item rule keeps a restart from sending the same nudge twice."""
    while True:
        try:
            now = datetime.now()
            day = now.strftime("%Y-%m-%d")
            if _DONE["day"] != day and due(now):
                _DONE["day"] = day
                for r in run_now():
                    await deliver([r], "order", r.to, time.time())
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(every)
