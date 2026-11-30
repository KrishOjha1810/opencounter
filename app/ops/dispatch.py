"""Dispatch and delivery of billed orders, and the packing list.

A billed order is 'pending' (to pack) until the owner or munshi says
"Gupta ka maal nikal gaya" or taps "Maal nikla"; then 'dispatched' and the
retailer hears "Aapka maal nikal gaya, bill 1013"; then 'delivered' when
"Gupta ka maal pahunch gaya". Only billed orders can be dispatched, once.
"""
from datetime import datetime

from .. import catalog, db
from ..orders import state
from ..orders.reply import Reply
from ..speech import say
from ..stock import book
from . import docs, words

LIVE = "ref NOT LIKE 'OC-SEED%'"     # seed orders are history, not to pack


def state_of(order_id: int) -> dict | None:
    """{'state': pending|dispatched|delivered, ...} for a billed order,
    None for any other order."""
    o = db.one("SELECT state, ref FROM orders WHERE id = ?", order_id)
    if not o or o["state"] != "billed" or o["ref"].startswith("OC-SEED"):
        return None
    d = db.one("SELECT * FROM dispatch WHERE order_id = ?", order_id)
    if not d:
        return {"state": "pending", "dispatched_at": None, "delivered_at": None}
    return {"state": d["state"], "dispatched_at": d["dispatched_at"],
            "delivered_at": d["delivered_at"], "by": d["dispatched_by"]}


def _clock(ts: str | None) -> str:
    if not ts:
        return ""
    t = datetime.fromisoformat(ts)
    return t.strftime("%I:%M %p").lstrip("0").lower()


def _clock_hi(ts: str | None) -> str:
    if not ts:
        return ""
    t = datetime.fromisoformat(ts)
    h = t.hour % 12 or 12
    return f"{say.num_hi(h)} बजकर {say.num_hi(t.minute)} मिनट" if t.minute else f"{say.num_hi(h)} बजे"


def parties_named(text: str) -> list:
    rows = [(p["id"], p["display"], [p["spoken"].lower().replace(" ji", "")])
            for p in db.q("SELECT id, display, spoken FROM party")]
    return words.named(text, rows)


def billed_orders(pid: str | None = None, st: str | None = "pending") -> list:
    sql = (f"SELECT o.* FROM orders o LEFT JOIN dispatch d ON d.order_id = o.id "
           f"WHERE o.state = 'billed' AND o.{LIVE}")
    args = []
    if pid:
        sql += " AND o.party_id = ?"
        args.append(pid)
    if st == "pending":
        sql += " AND d.order_id IS NULL"
    elif st:
        sql += " AND d.state = ?"
        args.append(st)
    return db.q(sql + " ORDER BY o.billed_at, o.id", *args)


async def mark(order_id: int, actor: str) -> list:
    """Dispatch one billed order and tell the retailer. Idempotent."""
    o = db.one("SELECT * FROM orders WHERE id = ?", order_id)
    if not o:
        return [Reply("Yeh order nahi mila.", "यह ऑर्डर नहीं मिला।", line="owner")]
    if o["state"] != "billed":
        return [Reply(f"Yeh order abhi bill nahi hua ({o['state']}), maal nahi nikal sakta.",
                      "यह ऑर्डर अभी बिल नहीं हुआ, माल नहीं निकल सकता।", line="owner")]
    cur = db.conn().execute("INSERT OR IGNORE INTO dispatch(order_id, state, dispatched_at, "
                            "dispatched_by) VALUES(?, 'dispatched', ?, ?)",
                            (order_id, db.now(), actor))
    p = db.one("SELECT * FROM party WHERE id = ?", o["party_id"])
    if cur.rowcount == 0:
        d = db.one("SELECT * FROM dispatch WHERE order_id = ?", order_id)
        return [Reply(f"{p['display']} ka bill {o['bill_no']} pehle hi nikal chuka hai "
                      f"({_clock(d['dispatched_at'])}).",
                      "यह माल पहले ही निकल चुका है।", line="owner", order_id=order_id)]
    db.event("dispatched", {"by": actor}, order_id=order_id)
    return [Reply(f"Theek hai, {p['display']} ka maal nikla (bill {o['bill_no']}). "
                  "Dukaan ko bata diya.",
                  f"ठीक है, {say.party_hi(p['id'], p['spoken'])} का माल निकला। दुकान को बता दिया।",
                  line="owner", order_id=order_id),
            Reply(f"Aapka maal nikal gaya, bill {o['bill_no']}.",
                  f"आपका माल निकल गया, बिल {say.num_hi(o['bill_no'])}।",
                  line="order", to=p["id"], order_id=order_id)]


def mark_delivered(order_id: int, actor: str) -> list:
    cur = db.conn().execute("UPDATE dispatch SET state = 'delivered', delivered_at = ? "
                            "WHERE order_id = ? AND state = 'dispatched'", (db.now(), order_id))
    o = db.one("SELECT * FROM orders WHERE id = ?", order_id)
    if cur.rowcount == 0:
        st = state_of(order_id) or {"state": o["state"] if o else "?"}
        if st["state"] == "delivered":
            return [Reply(f"Bill {o['bill_no']} pehle hi pahuncha likha hai.",
                          "यह पहले ही पहुँचा लिखा है।", line="owner")]
        return [Reply(f"Bill {o['bill_no'] if o else ''} ka maal abhi nikla hi nahi likha. "
                      "Pehle 'maal nikal gaya' boliye.", "यह माल अभी निकला ही नहीं लिखा।",
                      line="owner")]
    db.event("delivered", {"by": actor}, order_id=order_id)
    return [Reply(f"Likh liya: bill {o['bill_no']} ka maal pahunch gaya.",
                  "लिख लिया, माल पहुँच गया।", line="owner", order_id=order_id)]


def _pick(phone: str, orders: list, verb: str) -> list:
    btns = [{"id": f"{verb}:{o['id']}", "label": f"Bill {o['bill_no']}"} for o in orders[:3]]
    btns.append({"id": f"{verb}_all:{','.join(str(o['id']) for o in orders)}", "label": "Sab"})
    state.ask(phone, "dispatch_pick", verb=verb, order_ids=[o["id"] for o in orders])
    bills = ", ".join(str(o["bill_no"]) for o in orders)
    return [Reply(f"Kaunsa bill? {bills}. Ya 'sab' boliye.", "कौनसा बिल? या सब बोलिए।",
                  btns, line="owner", to=phone)]


async def owner_says(phone: str, text: str, delivered: bool = False) -> list | None:
    """'Gupta ka maal nikal gaya' / 'Gupta ka maal pahunch gaya'."""
    pids = parties_named(text)
    no = words.bill_number(text)
    if no:
        o = db.one(f"SELECT * FROM orders WHERE bill_no = ? AND {LIVE}", no)
        if not o or (pids and o["party_id"] not in pids):
            return [Reply(f"Bill {no} nahi mila.", "यह बिल नहीं मिला।")]
        return mark_delivered(o["id"], phone) if delivered else await mark(o["id"], phone)
    if not pids:
        return [Reply("Kiska maal? Dukaan ka naam boliye, jaise 'Gupta ka maal nikal gaya'.",
                      "किसका माल? दुकान का नाम बोलिए।")]
    if len(pids) > 1:
        return [Reply("Ek baar mein ek dukaan ka naam boliye.", "एक बार में एक दुकान का नाम बोलिए।")]
    pid = pids[0]
    p = db.one("SELECT * FROM party WHERE id = ?", pid)
    want = "dispatched" if delivered else "pending"
    orders = billed_orders(pid, want)
    if not orders:
        return [_why_none(p, delivered)]
    s = words.s_of(text)
    if len(orders) > 1 and not any(w in s.split() for w in ("sab", "saare", "sare", "dono")):
        return _pick(phone, orders, "deliv" if delivered else "disp")
    out = []
    for o in orders:
        out += mark_delivered(o["id"], phone) if delivered else await mark(o["id"], phone)
    return out


def _why_none(p: dict, delivered: bool) -> Reply:
    pid = p["id"]
    if delivered:
        pend = billed_orders(pid, "pending")
        if pend:
            return Reply(f"{p['display']} ka maal abhi nikla hi nahi likha (bill "
                         f"{pend[-1]['bill_no']}). Pehle 'maal nikal gaya' boliye.",
                         "माल अभी निकला ही नहीं लिखा।")
        return Reply(f"{p['display']} ka koi maal raste mein nahi hai.",
                     "इनका कोई माल रास्ते में नहीं है।")
    done = billed_orders(pid, "dispatched") + billed_orders(pid, "delivered")
    open_o = db.one(f"SELECT * FROM orders WHERE party_id = ? AND {LIVE} AND state IN "
                    "('clarifying', 'awaiting_confirm', 'needs_attention') ORDER BY id DESC "
                    "LIMIT 1", pid)
    if open_o:
        why = "malik ke paas ruka hai" if open_o["state"] == "needs_attention" else \
            "abhi pakka nahi hua"
        return Reply(f"{p['display']} ka order abhi bill nahi hua ({why}). Bill ke baad maal "
                     "niklega.", "इनका ऑर्डर अभी बिल नहीं हुआ, बिल के बाद माल निकलेगा।")
    if done:
        d = state_of(done[-1]["id"])
        return Reply(f"{p['display']} ka bill {done[-1]['bill_no']} pehle hi nikal chuka hai "
                     f"({_clock(d['dispatched_at'])}).", "यह माल पहले ही निकल चुका है।")
    return Reply(f"{p['display']} ka koi bill nahi bana jiska maal nikalna ho.",
                 "इनका कोई बिल नहीं जिसका माल निकलना हो।")


async def button(phone: str, kind: str, rest: str) -> list:
    state.done(phone)
    ids = [int(x) for x in rest.split(",") if x.strip().isdigit()]
    out = []
    for oid in ids:
        if kind.startswith("deliv"):
            out += mark_delivered(oid, phone)
        else:
            out += await mark(oid, phone)
    return out or [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।")]


async def answer_pick(phone: str, asked: dict, text: str) -> list | None:
    s = words.s_of(text)
    ids = asked.get("order_ids") or []
    if any(w in s.split() for w in ("sab", "saare", "sare", "dono")):
        return await button(phone, asked["verb"] + "_all", ",".join(map(str, ids)))
    no = words.bill_number(text)
    if no:
        o = db.one("SELECT id FROM orders WHERE bill_no = ?", no)
        if o and o["id"] in ids:
            return await button(phone, asked["verb"], str(o["id"]))
    return None


# ---------- packing list ----------

def packing() -> dict:
    """Billed orders not yet dispatched: per order the lines in cases and
    loose pieces, and the total to pick per item."""
    cat = catalog.by_id()
    orders, total = [], {}
    for o in billed_orders(None, "pending"):
        p = db.one("SELECT display FROM party WHERE id = ?", o["party_id"])
        ls = db.q("SELECT item_id, base_qty FROM order_line WHERE order_id = ? AND "
                  "item_id IS NOT NULL AND status = 'ok' ORDER BY pos", o["id"])
        lines = []
        for l in ls:
            it = cat[l["item_id"]]
            lines.append({"item_id": it["id"], "name": it["tally_name"],
                          "base_qty": l["base_qty"], "pick": book.in_cases(it, l["base_qty"])})
            total[it["id"]] = total.get(it["id"], 0) + l["base_qty"]
        orders.append({"order_id": o["id"], "bill_no": o["bill_no"], "party": p["display"],
                       "billed_at": o["billed_at"], "lines": lines})
    items = [{"item_id": i, "name": cat[i]["tally_name"], "base_qty": q,
              "pick": book.in_cases(cat[i], q)} for i, q in total.items()]
    items.sort(key=lambda x: x["name"])
    return {"orders": orders, "items": items}


def packing_replies(phone: str) -> list:
    pack = packing()
    if not pack["orders"]:
        return [Reply("Aaj pack karne ko kuch nahi, saare bill ka maal nikal chuka.",
                      "आज पैक करने को कुछ नहीं।")]
    ro = [f"{o['party']} (bill {o['bill_no']}): " + ", ".join(
        f"{l['name']} {l['pick']}" for l in o["lines"]) for o in pack["orders"]]
    n = len(pack["orders"])
    text = f"Pack karna hai, {n} bill: " + "; ".join(ro) + "."
    hi = f"{say.num_hi(n)} बिल का माल पैक करना है। लिस्ट भेज दी।"
    out = [Reply(text, hi)]
    try:
        png = docs.render_packing(pack)
        btns = [{"id": f"disp:{o['order_id']}", "label": f"Maal nikla: {o['bill_no']}"}
                for o in pack["orders"][:3]]
        out.append(Reply("Packing list (godown ke liye).", image=png, buttons=btns))
    except Exception:
        pass
    return out


# ---------- the retailer asks ----------

def eta(pid: str) -> Reply:
    """'Maal kab aayega': the true state of his latest orders."""
    p = db.one("SELECT * FROM party WHERE id = ?", pid)
    pend = billed_orders(pid, "pending")
    road = billed_orders(pid, "dispatched")
    if road:
        o = road[-1]
        d = state_of(o["id"])
        return Reply(f"Aapka maal {_clock(d['dispatched_at'])} baje nikal chuka hai (bill "
                     f"{o['bill_no']}), raste mein hai.",
                     f"आपका माल {_clock_hi(d['dispatched_at'])} निकल चुका है, रास्ते में है।",
                     to=pid, order_id=o["id"])
    if pend:
        o = pend[-1]
        return Reply(f"Bill {o['bill_no']} ban gaya hai, maal abhi pack ho raha hai, nikla "
                     "nahi. Nikalte hi awaaz bhej denge.",
                     f"बिल {say.num_hi(o['bill_no'])} बन गया है, माल अभी पैक हो रहा है। "
                     "निकलते ही बता देंगे।", to=pid, order_id=o["id"])
    last = db.one(f"SELECT * FROM orders WHERE party_id = ? AND {LIVE} AND state NOT IN "
                  "('not_an_order') ORDER BY id DESC LIMIT 1", pid)
    if not last:
        return Reply("Aapka koi order nahi hai. Order bol dijiye, jaise 'Maggi do peti'.",
                     "आपका कोई ऑर्डर नहीं है। ऑर्डर बोल दीजिए।", to=pid)
    st = last["state"]
    if st == "needs_attention":
        return Reply("Aapka order malik ke paas hai. Bill bante hi maal niklega, bata denge.",
                     "आपका ऑर्डर मालिक के पास है। बिल बनते ही बता देंगे।", to=pid,
                     order_id=last["id"])
    if st in ("clarifying", "awaiting_confirm"):
        return Reply("Aapka order abhi pakka nahi hua. Upar wale sawaal ka jawab dijiye ya "
                     "'haan' boliye, tab bill banega.",
                     "आपका ऑर्डर अभी पक्का नहीं हुआ। हाँ बोलिए, तब बिल बनेगा।", to=pid,
                     order_id=last["id"])
    if st == "cancelled":
        return Reply("Aapka pichhla order cancel hua tha. Naya order bol dijiye.",
                     "आपका पिछला ऑर्डर कैंसल हुआ था।", to=pid, order_id=last["id"])
    done = billed_orders(pid, "delivered")
    if done:
        d = state_of(done[-1]["id"])
        return Reply(f"Bill {done[-1]['bill_no']} ka maal {_clock(d['delivered_at'])} baje "
                     "pahunch gaya tha.", "आपका माल पहुँच गया था।", to=pid,
                     order_id=done[-1]["id"])
    return Reply("Aapka koi maal baaki nahi hai.", "आपका कोई माल बाकी नहीं है।", to=pid)


def undelivered() -> dict:
    def count(cond: str) -> int:
        return db.one("SELECT COUNT(*) AS n FROM orders o LEFT JOIN dispatch d ON "
                      f"d.order_id = o.id WHERE o.state = 'billed' AND o.{LIVE} "
                      f"AND {cond}")["n"]
    return {"pending": count("d.order_id IS NULL"),
            "on_road": count("d.state = 'dispatched'")}


def names_said(text: str) -> bool:
    return bool(parties_named(text)) or bool(words.bill_number(text))
