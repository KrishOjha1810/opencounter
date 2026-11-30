"""The evening voice summary on the Owner line, once a day.

At OC_SUMMARY_AT (default 21:00, local time) the owner gets one voice note:
today's sales and bills, udhaar added and collected, low items, pending
returns and orders not yet delivered. Sent once per day: the day is claimed
in the ops_day table before sending, so a restart never sends it twice.

Outstanding is only READ from the party table (payments belong to another
module). Udhaar collected comes from a payment table when one exists, else
from the morning snapshot of total outstanding."""
import asyncio
import os
import time
from datetime import datetime

from .. import db
from ..orders.alerts import owner_phone
from ..orders.reply import Reply
from ..speech import say
from ..stock import book
from . import dispatch, returns


def summary_at() -> tuple | None:
    """(hour, minute) from OC_SUMMARY_AT; 'off' turns the clock off (the
    test hook still sends)."""
    raw = os.environ.get("OC_SUMMARY_AT", "21:00")
    if raw.strip().lower() in ("off", "none", "0", ""):
        return None
    try:
        h, m = raw.strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except ValueError:
        pass
    return 21, 0


def total_outstanding() -> float:
    return db.one("SELECT COALESCE(SUM(outstanding), 0) n FROM party")["n"]


def snapshot(day: str):
    """Morning total of outstanding, the base for 'udhaar collected'."""
    db.run("INSERT OR IGNORE INTO ops_day(day, outstanding_open) VALUES(?, ?)", day,
           total_outstanding())


def _payments_today(day: str):
    """Sum of today's payments if a payments module keeps a table, else None."""
    try:
        for name in ("payment", "payments"):
            if not db.one("SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                          name):
                continue
            cols = {c["name"] for c in db.q(f"PRAGMA table_info({name})")}
            ts = next((c for c in ("at", "created_at", "paid_at", "received_at") if c in cols),
                      None)
            if name == "payment" and {"state", "decided_at", "amount"} <= cols:
                # only money the owner confirmed counts, never a retailer's claim
                return db.one("SELECT COALESCE(SUM(amount), 0) n FROM payment WHERE "
                              "state = 'confirmed' AND decided_at >= ?", day)["n"]
            if "amount" in cols and ts:
                return db.one(f"SELECT COALESCE(SUM(amount), 0) n FROM {name} WHERE "
                              f"{ts} >= ?", day)["n"]
    except Exception:
        return None
    return None


def facts(day: str | None = None) -> dict:
    day = day or datetime.now().strftime("%Y-%m-%d")
    b = db.one("SELECT COUNT(*) n, COALESCE(SUM(total), 0) v FROM orders WHERE state = "
               "'billed' AND billed_at >= ? AND ref NOT LIKE 'OC-SEED%'", day)
    credit = db.one("SELECT COALESCE(SUM(credit_total), 0) v FROM return_req WHERE state = "
                    "'approved' AND decided_at >= ?", day)["v"]
    now_total = total_outstanding()
    collected = _payments_today(day)
    if collected is None:
        row = db.one("SELECT outstanding_open FROM ops_day WHERE day = ?", day)
        if row and row["outstanding_open"] is not None:
            c = row["outstanding_open"] + b["v"] - credit - now_total
            collected = round(c, 2) if c > 0.5 else 0.0
    low = book.low_items()
    und = dispatch.undelivered()
    return {"day": day, "bills": b["n"], "sales": b["v"], "added": b["v"], "credit": credit,
            "collected": collected, "outstanding": now_total, "low": len(low),
            "low_names": [r["spoken"] for r in low[:3]], "returns": len(returns.pending()),
            "to_pack": und["pending"], "on_road": und["on_road"]}


def build(day: str | None = None) -> Reply:
    f = facts(day)
    ro = [f"Aaj ka hisaab: {f['bills']} bill, bikri Rs {say.rupees(f['sales'])}."]
    hi = [f"आज का हिसाब: {say.num_hi(f['bills'])} बिल, बिक्री {say.money_hi(f['sales'])} रुपये।"]
    ro.append(f"Udhaar juda Rs {say.rupees(f['added'])}" +
              (f", wapas aaya Rs {say.rupees(f['collected'])}" if f["collected"] is not None
               else "") + f". Kul baaki Rs {say.rupees(f['outstanding'])}.")
    hi.append(f"उधार जुड़ा {say.money_hi(f['added'])} रुपये" +
              (f", वापस आया {say.money_hi(f['collected'])} रुपये" if f["collected"] is not None
               else "") + f"। कुल बाकी {say.money_hi(f['outstanding'])} रुपये।")
    if f["credit"]:
        ro.append(f"Wapsi ke credit note Rs {say.rupees(f['credit'])}.")
        hi.append(f"वापसी के {say.money_hi(f['credit'])} रुपये।")
    if f["low"]:
        ro.append(f"{f['low']} item kam: " + ", ".join(f["low_names"]) +
                  (" aur bhi." if f["low"] > 3 else "."))
        hi.append(f"{say.num_hi(f['low'])} चीज़ें कम हैं।")
    if f["returns"]:
        ro.append(f"{f['returns']} wapsi aapke haan ke liye ruki hain.")
        hi.append(f"{say.num_hi(f['returns'])} वापसी आपके हाँ के लिए रुकी हैं।")
    if f["to_pack"] or f["on_road"]:
        ro.append(f"{f['to_pack']} bill ka maal nikla nahi, {f['on_road']} raste mein.")
        hi.append(f"{say.num_hi(f['to_pack'])} बिल का माल निकला नहीं, "
                  f"{say.num_hi(f['on_road'])} रास्ते में।")
    else:
        ro.append("Saara maal nikal gaya.")
        hi.append("सारा माल निकल गया।")
    return Reply(" ".join(ro), " ".join(hi), line="owner", to=owner_phone())


def due(now: datetime) -> bool:
    at = summary_at()
    return at is not None and (now.hour, now.minute) >= at


def claim(day: str) -> bool:
    """True once per day: the first caller wins, every later one (also
    after a restart) gets False."""
    snapshot(day)
    cur = db.conn().execute("UPDATE ops_day SET summary_sent_at = ? WHERE day = ? AND "
                            "summary_sent_at IS NULL", (db.now(), day))
    return cur.rowcount == 1


def run(now: datetime | None = None, force: bool = False) -> list:
    """Replies to send now (one voice note), or [] if not due or already
    sent today. force skips the clock, not the once-a-day rule."""
    now = now or datetime.now()
    day = now.strftime("%Y-%m-%d")
    snapshot(day)
    if not owner_phone() or not (force or due(now)):
        return []
    if not claim(day):
        return []
    r = build(day)
    db.run("UPDATE ops_day SET summary_text = ? WHERE day = ?", r.text, day)
    db.event("daily_summary", {"day": day})
    return [r]


async def loop(deliver, every: float = 30.0):
    """Background task in the app lifespan. deliver(replies, line, to, t0)
    is app.main.deliver."""
    while True:
        try:
            replies = run()
            if replies:
                await deliver(replies, "owner", replies[0].to, time.time())
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(every)
