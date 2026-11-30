"""The Order line: a retailer's message becomes a confirmed, billed order.

Flow:
  a message becomes lines; each line is resolved against the catalogue AND
  the stock; at most one question at a time (which variant? short, what to
  do?); then a read-back; on "haan" the stock is reserved and the order bills
  itself if every guard passes, else it waits in the owner's queue; the bill
  takes the stock out.
Nothing is billed before a yes. Nobody swaps an item silently.
"""
import json
import re
from datetime import datetime

from .. import catalog, config, db
from ..nlu import answer, intent, parse
from ..seed import data
from ..speech import say
from ..stock import book
from . import state
from .alerts import owner_phone
from . import phrasing
from .reply import Reply

SURE, CHECK, ASK = "sure", "check", "ask"
OPEN = ("clarifying", "awaiting_confirm")

def yes_no(oid: int, version: str = "") -> list:
    yes = f"yes:{oid}:{version}" if version else f"yes:{oid}"
    return [{"id": yes, "label": "Haan, sahi hai"},
            {"id": f"edit:{oid}", "label": "Badlo"},
            {"id": f"cancel:{oid}", "label": "Cancel"}]


# ---------- reading the order ----------

def party(pid: str) -> dict:
    return db.one("SELECT * FROM party WHERE id = ?", pid)


def open_order(pid: str):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND state IN "
                  "('clarifying', 'awaiting_confirm') ORDER BY id DESC LIMIT 1",
                  pid)


def lines_of(order_id: int) -> list:
    out = db.q("SELECT * FROM order_line WHERE order_id = ? ORDER BY pos",
               order_id)
    for l in out:
        l["candidates"] = json.loads(l["candidates"] or "[]")
        l["options"] = json.loads(l["options"] or "null")
    return out


def last_pick(pid: str, family: str) -> str | None:
    r = db.one("SELECT l.item_id FROM order_line l JOIN orders o ON "
               "o.id = l.order_id WHERE o.party_id = ? AND l.family = ? AND "
               "o.state = 'billed' AND l.item_id IS NOT NULL "
               "ORDER BY o.id DESC LIMIT 1", pid, family)
    return r["item_id"] if r else None


# ---------- resolving one line ----------

def _unit_for(it: dict, unit: str | None) -> tuple[str, float, bool]:
    """(unit word, base units per that unit, guessed?)"""
    units = it["units"]
    if unit and unit in units:
        return unit, units[unit], False
    if unit in ("piece", "pcs", "nag", "packet", "pkt") and it["base_unit"]:
        return "packet", 1, False
    if unit in ("case", "carton", "ctn", "cs") and "peti" in units:
        return "peti", units["peti"], False
    cword, csize = book.case_of(it)
    return cword, csize, True


def _price(l: dict, it: dict):
    word, per, guessed = _unit_for(it, l.get("unit"))
    qty = 1 if l.get("qty") is None else l["qty"]     # a spoken 0 stays 0
    l["unit"] = word
    l["base_qty"] = round(qty * per, 3)
    l["qty"] = qty
    l["rate"] = it["rate"]
    l["gst_rate"] = it["gst_rate"]
    l["amount"] = round(l["base_qty"] * it["rate"], 2)
    return guessed


def resolve(order: dict, l: dict) -> dict:
    """Decide item, confidence and any question for one parsed line.
    l carries phrase, qty, unit, family, candidates (from the parser)."""
    cat = catalog.by_id()
    cands = [c for c in l.get("candidates", []) if c["item_id"] in cat]
    l.setdefault("note", "")
    if not cands:
        l.update(item_id=None, confidence=ASK, status="unknown",
                 note="item nahi mila", options=None, amount=0, base_qty=0)
        return l
    top = cands[0]
    second = cands[1]["score"] if len(cands) > 1 else 0
    family = l.get("family") or cat[top["item_id"]]["family"]
    l["family"] = family
    sure = top["score"] >= 85 and top["score"] - second >= 10
    if sure:
        l["item_id"] = top["item_id"]
        l["confidence"] = SURE
    else:
        close = [c["item_id"] for c in cands
                 if top["score"] - c["score"] <= 10] or [top["item_id"]]
        fam_items = [i["id"] for i in catalog.items() if i["family"] == family]
        pool = close if len(close) > 1 else fam_items
        lp = l.get("_prefer") or last_pick(order["party_id"], family)
        instock = [i for i in pool if book.available(i, order["id"]) > 0]
        opts = list(dict.fromkeys(([lp] if lp in instock else []) + sorted(
            instock, key=lambda i: (-book.sold_since(i), cat[i]["mrp"]))))
        # older MRP stock is offered before the newer one of the same pack
        opts.sort(key=lambda i: (i != lp, cat[i]["mrp_batch"] == "new"))
        opts = opts[:config.MAX_OPTIONS]
        if not opts:
            l.update(item_id=top["item_id"], confidence=CHECK,
                     note="is family mein kuch stock mein nahi")
        elif len(opts) == 1:
            l.update(item_id=opts[0], confidence=CHECK,
                     note=f"sirf {cat[opts[0]]['spoken']} hai")
        else:
            l.update(item_id=None, confidence=ASK,
                     options={"kind": "variant", "items": opts, "last": lp})
            return l
    it = cat[l["item_id"]]
    if _price(l, it) and l["confidence"] == SURE:
        l["confidence"] = CHECK
        l["note"] = (l["note"] + f" unit nahi bola, {l['unit']} maana").strip()
    if implausible(order["party_id"], it, l["base_qty"]):
        l["confidence"] = CHECK
        l["note"] = (l["note"] + " " + BIG).strip()
    if l.get("vague") or l["base_qty"] <= 0:
        l["confidence"] = CHECK
        l["note"] = (l["note"] + " " + UNSURE_QTY).strip()
    elif not float(l["base_qty"]).is_integer() and it["base_unit"] != "Kg":
        l["confidence"] = CHECK
        l["note"] = (l["note"] + " " + PART_PIECE).strip()
    return stock_check(order, l)


BIG = "maatra bahut badi lagti hai"
UNSURE_QTY = "maatra pakki nahi"          # "do-teen peti", "0 peti"
PART_PIECE = "poore piece nahi bante"     # dedh peti of a 9-bottle case
ASKED_NOTE = "poochh ke chuna ({n} vikalp diye)"


def implausible(pid: str, it: dict, base_qty: float) -> bool:
    """More than 5 times this shop's biggest past quantity of the item, or
    with no history more than 20 cases: speech may have misheard a number."""
    r = db.one("SELECT MAX(l.base_qty) AS m FROM order_line l JOIN orders o ON "
               "o.id = l.order_id WHERE o.party_id = ? AND l.item_id = ? AND "
               "o.state = 'billed'", pid, it["id"])
    past = (r or {}).get("m")
    _, case = book.case_of(it)
    limit = 5 * past if past else 20 * case
    return base_qty > max(limit, case)


def stock_check(order: dict, l: dict) -> dict:
    cat = catalog.by_id()
    it = cat[l["item_id"]]
    avail = book.available(it["id"], order["id"])
    l["status"] = "ok"
    if l["base_qty"] <= avail:
        l["options"] = None
        return l
    have = {i["id"]: book.available(i["id"], order["id"]) for i in catalog.items()
            if i["family"] == it["family"] and i["id"] != it["id"]}
    siblings = [i for i, n in have.items() if n > 0]
    swap = max(siblings, key=have.get, default=None)
    l["options"] = {"kind": "short", "avail": max(avail, 0), "swap": swap}
    l["confidence"] = ASK
    return l


# ---------- questions ----------

def question(order: dict, l: dict) -> Reply:
    cat = catalog.by_id()
    p = party(order["party_id"])
    o = l["options"]
    if o["kind"] == "variant":
        items = [cat[i] for i in o["items"]]
        batches = {it["mrp_batch"] for it in items}
        if batches == {"old", "new"} and len({it["mrp"] for it in items}) == 1:
            ro = (f"{items[0]['spoken'].rsplit(' ', 1)[0]}: purana pack ya "
                  "naya pack?")
            hi = (f"{say.item_hi(items[0]['id']).rsplit(' ', 1)[0]}, "
                  "पुराना पैक या नया पैक?")
        else:
            fam = items[0]["spoken"].split()[0]
            parts_ro, parts_hi = [], []
            head_hi, rest_hi = _split_hi([it["id"] for it in items])
            for k, it in enumerate(items):
                pre_ro = "Pichhli baar " if it["id"] == o.get("last") else ""
                pre_hi = "पिछली बार वाला, " if it["id"] == o.get("last") else ""
                parts_ro.append(f"{pre_ro}{it['spoken']} ({it['mrp']:g} rupaye)")
                parts_hi.append(f"{pre_hi}{rest_hi[k]}")
            ro = f"{fam} kaunsa? " + ", ya ".join(parts_ro) + "?"
            # say "Maggi" once, then just the variants: "barah wala, ya single?"
            hi = f"{head_hi} कौन सा चाहिए? " + ", या ".join(parts_hi) + "?"
        btns = [{"id": f"opt:{l['id']}:{k}", "label": cat[i]["spoken"]}
                for k, i in enumerate(o["items"])]
        return Reply(ro, hi, btns, order_id=order["id"], to=p["id"])
    it = cat[l["item_id"]]
    have_ro = book.in_cases(it, o["avail"]) if o["avail"] > 0 else ""
    if o["avail"] > 0:
        ro = f"{it['spoken']} sirf {have_ro} bacha hai. Utna bhej dein"
        hi = f"{say.item_hi(it['id'])} सिर्फ {_hi_cases(it, o['avail'])} बचा है। उतना भेज दें"
    else:
        ro = f"{it['spoken']} abhi khatam hai."
        hi = f"{say.item_hi(it['id'])} अभी खत्म है।"
    btns = []
    if o["avail"] > 0:
        btns.append({"id": f"short:{l['id']}:available", "label": f"{have_ro} bhejo"})
    if o.get("swap"):
        sw = cat[o["swap"]]
        ro += f", ya {sw['spoken']} de dein" if o["avail"] > 0 else f" {sw['spoken']} de dein?"
        hi += f", या {say.item_hi(sw['id'])} दे दें" if o["avail"] > 0 else f" {say.item_hi(sw['id'])} दे दें?"
        btns.append({"id": f"short:{l['id']}:swap", "label": f"{sw['spoken']} do"})
    ro += ", ya baaki baad mein?" if o["avail"] > 0 else " Ya jab aayega tab bhejein?"
    hi += ", या बाकी बाद में?" if o["avail"] > 0 else " या जब आएगा तब भेजें?"
    btns.append({"id": f"short:{l['id']}:pending", "label": "Baad mein"})
    return Reply(ro, hi, btns, order_id=order["id"], to=p["id"])


def _split_hi(ids: list) -> tuple[str, list]:
    """('मैगी', ['बारह वाला फैमिली पैक', 'सिंगल पंद्रह वाला']): the words every
    option shares are said once; each option keeps only what differs."""
    names = [say.item_hi(i).split() for i in ids]
    n = 0
    while all(len(w) > n + 1 for w in names) and len({w[n] for w in names}) == 1:
        n += 1
    if n == 0:
        return names[0][0] if names[0] else "", [" ".join(w) for w in names]
    return " ".join(names[0][:n]), [" ".join(w[n:]) for w in names]


def _hi_cases(it: dict, qty_base: float) -> str:
    cword, csize = book.case_of(it)
    whole, rest = divmod(int(round(qty_base)), int(csize) if csize > 1 else 1)
    base_hi = say.unit_hi(book.unit_word_base(it))
    if csize <= 1:
        return f"{say.num_hi(qty_base)} {base_hi}"
    if whole and rest:
        return f"{say.num_hi(whole)} {say.unit_hi(cword)} और {say.num_hi(rest)} {base_hi}"
    if whole:
        return f"{say.num_hi(whole)} {say.unit_hi(cword)}"
    return f"{say.num_hi(rest)} {base_hi}"


def apply_answer(order: dict, l: dict, choice) -> bool:
    """Apply an answer to the pending line. Returns False if not understood."""
    cat = catalog.by_id()
    o = l["options"]
    if o["kind"] == "variant":
        if choice is None or not (0 <= choice < len(o["items"])):
            return False
        l["item_id"] = o["items"][choice]
        l["confidence"] = SURE
        l["options"] = None
        # the table must show this was asked, not guessed
        l["note"] = ASKED_NOTE.format(n=len(o["items"]))
        _price(l, cat[l["item_id"]])
        stock_check(order, l)
        save_line(l)
        from . import vocab
        vocab.saw_answer(order, l)    # may teach a word once billed
        return True
    if choice == "available":
        it = cat[l["item_id"]]
        per = it["units"].get(l["unit"], 1)
        now = max(book.available(it["id"], order["id"]), 0)   # not the old offer
        if now <= 0:
            stock_check(order, l)       # sold out meanwhile: ask again
            save_line(l)
            return True
        l["base_qty"] = min(now, l["base_qty"] or now)
        l["qty"] = round(l["base_qty"] / per, 3)
        l["amount"] = round(l["base_qty"] * l["rate"], 2)
        l["note"] = "jitna stock tha utna"
    elif choice == "swap" and o.get("swap"):
        new = cat[o["swap"]]
        l["item_id"] = new["id"]
        l["note"] = f"{cat[o['swap']]['spoken']} diya (badle mein)"
        _price(l, new)
        l["options"] = None
        stock_check(order, l)
        l["confidence"] = SURE if not l["options"] else ASK
        save_line(l)
        return True
    elif choice == "pending":
        l["status"] = "pending"
        l["note"] = "baad mein bhejenge"
    else:
        return False
    l["options"] = None
    l["confidence"] = SURE
    save_line(l)
    return True


# ---------- persistence ----------

def save_line(l: dict):
    db.run("UPDATE order_line SET item_id=?, qty=?, unit=?, base_qty=?, rate=?, "
           "amount=?, gst_rate=?, confidence=?, candidates=?, options=?, note=?, "
           "status=?, family=? WHERE id=?", l.get("item_id"), l.get("qty"),
           l.get("unit"), l.get("base_qty"), l.get("rate"), l.get("amount"),
           l.get("gst_rate"), l.get("confidence"),
           json.dumps(l.get("candidates", [])), json.dumps(l.get("options")),
           l.get("note", ""), l.get("status", "ok"), l.get("family"), l["id"])


def add_line(order: dict, pos: int, pl: dict) -> dict:
    lid = db.run("INSERT INTO order_line(order_id, pos, phrase, family, "
                 "candidates) VALUES(?,?,?,?,?)", order["id"], pos,
                 pl.get("phrase", ""), pl.get("family"),
                 json.dumps(pl.get("candidates", [])))
    l = dict(pl, id=lid, order_id=order["id"], pos=pos)
    from . import vocab
    vocab.prefer(order, l)            # the shop's own learned words
    resolve(order, l)
    vocab.after_resolve(order, l)
    save_line(l)
    return l


def refresh(order_id: int) -> dict:
    o = db.one("SELECT * FROM orders WHERE id = ?", order_id)
    ls = [l for l in lines_of(order_id) if l["status"] not in ("removed",)]
    billable = [l for l in ls if l["item_id"] and l["status"] == "ok"
                and not l["options"]]
    from ..tally.xml import totals
    t = totals([{"amount": l["amount"] or 0, "gst_rate": l["gst_rate"] or 0}
                for l in billable]) if billable else {"grand": 0}
    db.run("UPDATE orders SET total = ? WHERE id = ?", t["grand"], order_id)
    o["total"] = t["grand"]
    return o


def set_state(order_id: int, state: str, **kw):
    sets = ", ".join(f"{k} = ?" for k in kw)
    db.run(f"UPDATE orders SET state = ?{', ' + sets if sets else ''} "
           "WHERE id = ?", state, *kw.values(), order_id)
    db.event("state", {"state": state, **{k: str(v) for k, v in kw.items()}},
             order_id=order_id)


# ---------- the conversation ----------

def next_step(order: dict) -> list:
    """Ask the next question, or read back if nothing is unclear."""
    order = refresh(order["id"])
    ls = lines_of(order["id"])
    pending = [l for l in ls if l["options"] and l["status"] not in
               ("removed", "unknown")]
    if pending:
        from . import smarts
        smarts.going_to_ask(order)        # free scheme lines wait for a read-back
        if order["clarify_turns"] >= config.MAX_CLARIFY_TURNS + len(ls):
            set_state(order["id"], "needs_attention",
                      attention=json.dumps(["sawaal ka jawab nahi mila"]))
            return [Reply("Theek hai, malik se baat karke batate hain.",
                          "ठीक है, मालिक से बात करके बताते हैं।",
                          order_id=order["id"], to=order["party_id"])]
        l = pending[0]
        db.run("UPDATE orders SET pending_line = ?, clarify_turns = "
               "clarify_turns + 1 WHERE id = ?", l["id"], order["id"])
        set_state(order["id"], "clarifying")
        return [question(order, l)]
    if not any(l["item_id"] and l["status"] in ("ok", "pending") for l in ls):
        book.release(order["id"])
        set_state(order["id"], "cancelled", pending_line=None)
        return [Reply("Order mein kuch nahi bacha, isliye band kar diya. Naya "
                      "order bol dijiye.",
                      "ऑर्डर में कुछ नहीं बचा, इसलिए बंद कर दिया। नया ऑर्डर बोल दीजिए।",
                      order_id=order["id"], to=order["party_id"])]
    set_state(order["id"], "awaiting_confirm", pending_line=None)
    return [readback(order, ls)]


def readback(order: dict, ls: list) -> Reply:
    from . import smarts
    cat = catalog.by_id()
    p = party(order["party_id"])
    ls, scheme_notes = smarts.readback_lines(order)
    tags = {}
    ro, hi, notes_ro, notes_hi = [], [], [], []
    for l in ls:
        if l["status"] == "unknown":
            notes_ro.append(f"'{l['phrase']}' hamare paas nahi")
            notes_hi.append("एक चीज़ हमारे पास नहीं")
            continue
        if l["status"] == "removed" or not l["item_id"]:
            continue
        it = cat[l["item_id"]]
        q_ro, q_hi = say.qty_pair(l["qty"], l["unit"])
        if l["status"] == "pending":
            notes_ro.append(f"{it['spoken']} baad mein")
            notes_hi.append(f"{say.item_hi(it['id'])} बाद में")
            continue
        t_ro, t_hi = smarts.line_words(order["id"], l, tags)
        ro.append(f"{q_ro} {it['spoken']}{t_ro}")
        hi.append(f"{q_hi} {say.item_hi(it['id'])}{t_hi}")
        for doubt in (UNSURE_QTY, PART_PIECE):
            if doubt in (l["note"] or ""):
                notes_ro.append(f"{it['spoken']}: {doubt}")
                notes_hi.append(f"{say.item_hi(it['id'])} की मात्रा पक्की नहीं")
    total = refresh(order["id"])["total"]
    text = (f"{p['spoken']}, " + ", ".join(ro) +
            f". Kul {say.rupees(total)} rupaye.")
    speech = (f"{say.party_hi(p['id'], p['spoken'])}, " + ", ".join(hi) +
              f"। कुल {say.money_hi(total)} रुपये।")
    if notes_ro:
        text += " (" + "; ".join(notes_ro) + ")"
        speech += " " + "; ".join(notes_hi) + "।"
    x_ro, x_hi, btns, q_ro, q_hi = smarts.readback_extras(order, ls, scheme_notes)
    if x_ro:
        text += " " + x_ro
        speech += " " + x_hi
    text += " " + q_ro
    speech += " " + q_hi
    return Reply(text, speech, btns or yes_no(order["id"], version(order["id"])), order_id=order["id"],
                 to=p["id"])


def version(order_id: int) -> str:
    """The read-back fingerprint a yes button carries, so a tap on an older
    read-back cannot confirm a changed order. One definition for the whole
    app: smarts.sig (items, quantities, rates)."""
    from . import smarts
    return smarts.sig(order_id)


def new_order(pid: str, transcript: str, audio: str | None,
              parsed: list) -> dict:
    no = db.next_no("order")
    ref = f"OC-{datetime.now():%Y%m%d}-{no:04d}"
    oid = db.run("INSERT INTO orders(ref, party_id, state, created_at, "
                 "transcript, audio) VALUES(?,?,?,?,?,?)", ref, pid,
                 "clarifying", db.now(), transcript, audio)
    order = db.one("SELECT * FROM orders WHERE id = ?", oid)
    for k, pl in enumerate(merge_repeats(parsed)):
        add_line(order, k, pl)
    db.event("created", {"transcript": transcript}, order_id=oid)
    return order


def repeat_last(pid: str) -> list:
    last = db.one("SELECT id FROM orders WHERE party_id = ? AND state = "
                  "'billed' ORDER BY id DESC LIMIT 1", pid)
    if not last:
        return []
    out = []
    from .schemes import free_line_ids
    free = free_line_ids(last["id"])
    for l in lines_of(last["id"]):
        if l["item_id"] and l["id"] not in free:
            out.append({"phrase": l["phrase"], "qty": l["qty"],
                        "unit": l["unit"], "family": l["family"],
                        "candidates": [{"item_id": l["item_id"], "score": 100}]})
    return out


async def on_message(pid: str, text: str, button: str | None = None,
                     audio: str | None = None) -> list:
    """Everything a retailer sends comes through here. Returns replies.
    Enquiries, habit suggestions and learned-word corrections are handled
    first (smarts.before); the rest goes to the order flow."""
    from . import smarts, udhaar
    # "2 peti wapas, aur 500 bhej diye": the payment is its own claim
    said = (text or "").strip()
    paid, text = udhaar.split_claim(pid, said, button)
    pre, text = await smarts.before(pid, (text or "").strip(), button)
    if pre and all(r.unsure for r in pre) and not button:
        # "kal dukaan khuli hai?" read as a stock question about "khuli":
        # the LLM, when there is one, may know better
        p = party(pid)
        better = await brain(pid, p, said, audio, open_order(pid)) if p else None
        if better:            # it saw the whole message; nothing left over
            return phrasing.apply(pid, paid + better)
    pre = paid + pre
    if text is None:
        return phrasing.apply(pid, pre)
    return phrasing.apply(pid, pre + await _order_flow(pid, text, button, audio))


async def brain(pid: str, p: dict, text: str, audio: str | None = None,
                order: dict | None = None) -> list | None:
    """The optional LLM, for a message the rules could not read. Its own
    words come back as a reply; an order it recognised goes back through the
    normal parser and read-back (it never makes or confirms one itself).
    None means: no LLM, or it had nothing useful; use the usual reply."""
    from ..nlu import llm
    if not llm.enabled() or not text:
        return None
    out = await llm.think(text, p)
    if not out:
        return None
    plain = out.get("order_text") or ""
    if plain and any(x.get("family") for x in
                     parse.parse_order(plain, catalog.items())):
        db.event("llm", {"kind": "order"}, order_id=order["id"] if order else None)
        if order and order["state"] in OPEN:
            correct(order, parse.parse_order(plain, catalog.items()))
            return next_step(order)
        return await _order_flow(pid, plain, None, audio, use_brain=False)
    if not out.get("text"):
        return None
    db.event("llm", {"kind": "answer"}, order_id=order["id"] if order else None)
    return [Reply(out["text"], out.get("hi") or "", to=pid,
                  order_id=order["id"] if order else None)]


async def _order_flow(pid: str, text: str, button: str | None = None,
                      audio: str | None = None, use_brain: bool = True) -> list:
    """The order conversation itself (question, read-back, confirm)."""
    p = party(pid)
    if not p:
        return [Reply("Aapka number hamare paas nahi hai. Malik ko bata diya.",
                      "आपका नंबर हमारे पास नहीं है। मालिक को बता दिया।", to=pid)]
    order = open_order(pid)
    text = (text or "").strip()
    # balance questions and payment claims; an order always stays an order
    from . import udhaar
    money_talk = udhaar.retailer(pid, text, button, audio, order)
    if money_talk is not None:
        return money_talk
    from ..ops import routes as ops_routes   # returns, "maal kab aayega"
    hooked = await ops_routes.retailer(pid, text, button, order)
    if hooked is not None:
        return hooked
    bkind, bid = _button(button)
    if not button and wants_bill(text) and not order:
        last = db.one("SELECT id FROM orders WHERE party_id = ? AND state = "
                      "'billed' ORDER BY billed_at DESC, id DESC LIMIT 1", pid)
        if last:
            return bill_copy(last["id"], again=True)
        return [Reply("Abhi aapka koi bill nahi bana. Order bol dijiye.",
                      "अभी आपका कोई बिल नहीं बना। ऑर्डर बोल दीजिए।", to=pid)]
    parsed_text = declined(text, parse.parse_order(text, catalog.items())) if text else []
    items_named = [x for x in parsed_text if x.get("family")]

    # A button from an older message must not act on today's question.
    if bkind and bkind != "noop":
        if not order or (bid is not None and bid not in _ids_for(order)):
            return [Reply("Yeh purana sawaal tha. Naya order bol dijiye.",
                          "यह पुराना सवाल था। नया ऑर्डर बोल दीजिए।", to=pid)]
    if bkind == "yes" and order and order["state"] == "awaiting_confirm":
        seen = button.split(":")[2] if button.count(":") >= 2 else ""
        if seen and seen != version(order["id"]):
            # the tap was on an older read-back: read the order out again
            again = readback(order, lines_of(order["id"]))
            again.text = "Order badal chuka hai. " + again.text
            again.hi = "ऑर्डर बदल चुका है। " + again.hi
            return [again]

    if order and (bkind == "cancel" or (text and intent.is_cancel(text)
                                         and not items_named)):
        return cancel(order, "retailer")
    if not order and text and intent.is_cancel(text) and not items_named:
        held = db.one("SELECT * FROM orders WHERE party_id = ? AND state = "
                      "'needs_attention' ORDER BY id DESC LIMIT 1", pid)
        if held:
            return cancel(held, "retailer")
    reopened = []
    if not order and not bkind and items_named:
        order, reopened = reopen_held(pid, parsed_text)

    if order and order["state"] == "clarifying":
        l = next((x for x in lines_of(order["id"])
                  if x["id"] == order["pending_line"]), None)
        if l and l["options"]:
            other = [x for x in items_named if x.get("family") != l["family"]
                     or x.get("remove")]
            choice = None
            if bkind in ("opt", "short"):
                choice = button.split(":")[2]
                choice = int(choice) if bkind == "opt" else choice
            elif other:
                choice = None            # a new item or a removal: correction
            elif l["options"]["kind"] == "variant":
                cat = catalog.by_id()
                opts = [{"item_id": i, "spoken": cat[i]["spoken"],
                         "mrp": cat[i]["mrp"], "aliases": cat[i]["aliases"],
                         "mrp_batch": cat[i]["mrp_batch"],
                         "last": i == l["options"].get("last")}
                        for i in l["options"]["items"]]
                choice = answer.pick_option(text, opts)
            else:
                choice = _short(text)
            if choice is not None and apply_answer(order, l, choice):
                db.run("UPDATE orders SET misses = 0 WHERE id = ?", order["id"])
                return next_step(order)
            restated = [x for x in items_named if x.get("qty") is not None]
            if other or restated:
                # "Parle-G 4 peti" while asked about Parle-G: a new number
                # for that line, not an unclear answer
                correct(order, parsed_text)
                return next_step(order)
            misses = (order.get("misses") or 0) + 1
            db.run("UPDATE orders SET misses = ? WHERE id = ?", misses,
                   order["id"])
            if misses >= 3:
                set_state(order["id"], "needs_attention",
                          attention=json.dumps(["sawaal ka jawab samajh nahi aaya"]))
                return [Reply("Theek hai, malik aapse baat karke order bana denge.",
                              "ठीक है, मालिक आपसे बात करके ऑर्डर बना देंगे।",
                              order_id=order["id"], to=pid)]
            again = question(order, l)
            again.text = "Samajh nahi aaya. " + again.text
            again.hi = "समझ नहीं आया। " + again.hi
            return [again]

    if order and order["state"] in OPEN:
        if bkind == "yes" or (text and intent.is_yes(text) and not items_named):
            if order["state"] == "clarifying":
                return next_step(order)
            return await confirm(order)
        if bkind == "edit" or (text and intent.is_no(text) and not items_named):
            return [Reply("Kya badalna hai? Bol dijiye, jaise 'Maggi do peti'.",
                          "क्या बदलना है? बोल दीजिए, जैसे मैगी दो पेटी।",
                          order_id=order["id"], to=pid)]
        if parsed_text:
            correct(order, parsed_text)
            return next_step(order) + reopened
        if order["state"] == "awaiting_confirm" and (intent.classify(text) if text
                                                     else "other") == "other":
            # "haan... ruko", "hmm": not a yes, not a change; the order waits.
            # A side question ("kal khule ho?") gets an answer first.
            said = await brain(pid, p, text, audio, order) if use_brain else None
            if said and any(r.buttons for r in said):
                return said
            return (said or []) + [Reply("Order abhi pakka nahi hua. Sahi hai to 'haan' boliye, "
                          "badalna ho to bata dijiye.",
                          "ऑर्डर अभी पक्का नहीं हुआ। सही है तो हाँ बोलिए, बदलना हो तो बता दीजिए।",
                          yes_no(order["id"], version(order["id"])),
                          order_id=order["id"], to=pid)]

    if bkind:
        return [Reply("Koi order khula nahi hai. Naya order bol dijiye.",
                      "कोई ऑर्डर खुला नहीं है। नया ऑर्डर बोल दीजिए।", to=pid)]
    kind = intent.classify(text) if text else "other"
    if kind == "greeting" and not parsed_text and use_brain and \
            re.search(r"\b(kaise|kaisa|kya haal|theek ho)\b|\?", text.lower()):
        said = await brain(pid, p, text, audio)    # "kaise ho bhaiya?"
        if said:
            return said
    if kind == "greeting" and not parsed_text:
        return [Reply(f"Namaste {p['spoken']}! Order bol dijiye, jaise "
                      "'Maggi do peti, Parle-G das wala ek peti'.",
                      f"नमस्ते {say.party_hi(p['id'], p['spoken'])}! ऑर्डर बोल दीजिए।",
                      to=pid)]
    if kind == "balance":
        return [Reply(f"{p['spoken']}, aapka baaki {say.rupees(p['outstanding'])} "
                      "rupaye hai.",
                      f"{say.party_hi(p['id'], p['spoken'])}, आपका बाकी "
                      f"{say.money_hi(p['outstanding'])} रुपये है।", to=pid)]
    if text and intent.is_yes(text) and not parsed_text:
        return [Reply("Koi order khula nahi hai. Order bol dijiye, jaise 'Maggi do peti'.",
                      "कोई ऑर्डर खुला नहीं है। ऑर्डर बोल दीजिए।", to=pid)]
    parsed = repeat_last(pid) if kind == "repeat" else []
    if kind == "repeat" and not parsed:
        return [Reply("Pichhla order nahi mila. Poora order bol dijiye.",
                      "पिछला ऑर्डर नहीं मिला। पूरा ऑर्डर बोल दीजिए।", to=pid)]
    if kind == "repeat":
        parsed = merge(parsed, [x for x in parsed_text if not x.get("remove")],
                       add="zyada" in text.lower() or "extra" in text.lower())
    else:
        parsed = [x for x in parsed_text if not x.get("remove")]
    if not parsed:
        if not text:
            return [Reply("Awaaz saaf nahi aayi, ek baar phir boliye.",
                          "आवाज़ साफ नहीं आई, एक बार फिर बोलिए।", to=pid)]
        said = await brain(pid, p, text, audio) if use_brain else None
        if said:
            return said
        return [Reply("Samajh nahi aaya. Order aise boliye: 'Maggi do peti'.",
                      "समझ नहीं आया। ऑर्डर ऐसे बोलिए, मैगी दो पेटी।", to=pid)]
    order = new_order(pid, text, audio, parsed)
    ls = lines_of(order["id"])
    if all(l["status"] == "unknown" for l in ls):
        set_state(order["id"], "not_an_order")
        # "kal dukaan khuli hai?": no item we know; maybe a question
        said = await brain(pid, p, text, audio) if use_brain else None
        if said:
            return said
        names = ", ".join(l["phrase"] for l in ls)
        return [Reply(f"Maaf kijiye, '{names}' hamare paas nahi milta. Koi aur "
                      "cheez bol dijiye.",
                      "माफ़ कीजिए, यह चीज़ हमारे पास नहीं मिलती। कोई और चीज़ बोल दीजिए।",
                      order_id=order["id"], to=pid)]
    return next_step(order)


def declined(text: str, parsed: list) -> list:
    """'Surf nahi' (the habit reminder's own words, said once it is gone):
    a no to that item, never an order for it. Such a line becomes a removal
    (which removes nothing when the item is not on the order)."""
    from ..nlu.normalise import norm
    s = norm(text)
    for x in parsed:
        if not x.get("family") or x.get("remove") or x.get("qty") is not None:
            continue
        words = norm(x.get("phrase") or "").split()
        if words and re.search(rf"\b{re.escape(words[-1])}\s+(nahi|nahin|nai)\b"
                               r"(?!\s+(hai|he|h|tha|mila|aaya|\d))", s):
            x["remove"] = True
    return parsed


def reopen_held(pid: str, parsed: list) -> tuple:
    """A correction to an order already waiting for the owner ("Aashirvaad
    2 katta kar do") changes THAT order and asks again; it never starts a
    second order next to it. Returns (order or None, replies)."""
    held = db.one("SELECT * FROM orders WHERE party_id = ? AND state = "
                  "'needs_attention' ORDER BY id DESC LIMIT 1", pid)
    if not held:
        return None, []
    fams = {l["family"] for l in lines_of(held["id"]) if l["status"] != "removed"}
    if not any(x.get("family") in fams for x in parsed):
        return None, []                 # a different order, not a correction
    book.release(held["id"])
    set_state(held["id"], "awaiting_confirm", attention=None, confirmed_at=None)
    state.ASKED.update({k: {} for k, v in state.ASKED.items()
                        if v.get("order_id") == held["id"]})
    p = party(pid)
    owner = owner_phone()
    note = Reply(f"{p['display']} ne order ({held['ref'][-4:]}) badal diya; "
                 "unki haan ke baad phir aayega.",
                 "दुकान ने ऑर्डर बदल दिया।", order_id=held["id"], line="owner",
                 to=owner)
    return db.one("SELECT * FROM orders WHERE id = ?", held["id"]), [note]


def _button(button: str | None) -> tuple:
    """('opt'|'short'|'yes'|'edit'|'cancel'|None, id it belongs to or None).
    opt/short carry a line id; yes/edit/cancel carry an order id."""
    if not button:
        return None, None
    parts = button.split(":")
    kind = parts[0]
    try:
        if kind in ("opt", "short") and len(parts) >= 3:
            if kind == "opt":
                int(parts[2])
            return kind, ("line", int(parts[1]))
        if kind in ("yes", "edit", "cancel"):
            return kind, ("order", int(parts[1])) if len(parts) > 1 else None
    except ValueError:
        return kind, ("malformed", button)    # never matches an open question
    return "noop", None


def _ids_for(order: dict) -> set:
    ids = {("order", order["id"])}
    if order.get("pending_line"):
        ids.add(("line", order["pending_line"]))
    return ids


def _short(text: str):
    return answer.pick_short(text, catalog.items())


def merge(base: list, extra: list, add: bool = False) -> list:
    """'Kal wala repeat, bas Maggi 2 peti zyada': a named family changes
    that line (adds to it when 'zyada'/'extra' was said); a new one is added."""
    out = list(base)
    for e in extra:
        fam = e.get("family")
        hit = next((b for b in out if fam and b.get("family") == fam), None)
        if hit:
            if add and e.get("qty") and (e.get("unit") or hit["unit"]) == hit["unit"]:
                hit["qty"] = (hit.get("qty") or 0) + e["qty"]
            else:
                hit.update({k: v for k, v in e.items() if v is not None
                            and k in ("qty", "unit")})
        else:
            out.append(e)
    return out


def same_item(pl: dict):
    """What a parsed line names, so one item said twice is seen as one."""
    cands = pl.get("candidates") or []
    if not pl.get("family") or not cands:
        return None
    attrs = pl.get("attrs") or {}
    return (pl["family"], tuple(c["item_id"] for c in cands[:3]),
            attrs.get("mrp"), attrs.get("pack"), attrs.get("batch"))


def _specific(pl: dict) -> bool:
    cands = pl.get("candidates") or []
    return bool(cands) and cands[0]["score"] >= 85 and (
        len(cands) < 2 or cands[0]["score"] - cands[1]["score"] >= 10)


def merge_repeats(parsed: list) -> list:
    """'Parle-G das wala 2 peti, Parle-G das wala 3 peti': one item named
    twice in one message. The later statement wins; it is never billed twice."""
    out = []
    for pl in parsed:
        key = same_item(pl)
        if key is not None and not pl.get("remove"):
            out = [x for x in out if x.get("remove") or same_item(x) != key]
        out.append(pl)
    return out


def correct(order: dict, parsed: list):
    """A spoken correction: same family changes that line, new family adds."""
    ls = lines_of(order["id"])
    for pl in merge_repeats(parsed):
        fam = pl.get("family")
        live = [l for l in ls if fam and l["family"] == fam
                and l["status"] != "removed"]
        top = (pl.get("candidates") or [{}])[0].get("item_id")
        # "Maggi single 5 peti" changes the single line, not the 12-pack one
        hit = next((l for l in live if top and l["item_id"] == top and
                    _specific(pl)), live[0] if live else None)
        if hit:
            from . import vocab
            vocab.on_correct(order, hit, pl)
        if hit and pl.get("remove"):
            hit["status"] = "removed"
            save_line(hit)
            continue
        if hit:
            hit["qty"] = hit["qty"] if pl.get("qty") is None else pl["qty"]
            hit["unit"] = pl.get("unit") or hit["unit"]
            hit["vague"] = pl.get("vague")
            hit["note"] = ""          # the old doubt was about the old words
            cands = pl.get("candidates") or []
            # a more specific mention replaces the item; a family-only one
            # keeps what was chosen
            if _specific(pl):
                hit["candidates"] = cands
                hit["item_id"] = None
            else:
                hit["candidates"] = [{"item_id": hit["item_id"], "score": 100}] \
                    if hit["item_id"] else cands
            hit["options"] = None
            resolve(order, hit)
            save_line(hit)
        elif not fam and pl.get("qty") is not None and not pl.get("candidates") \
                and len([l for l in ls if l["status"] == "ok"]) == 1:
            # "nahi, 3 peti" with one line on the order: that line's quantity
            one = next(l for l in ls if l["status"] == "ok")
            one["qty"], one["unit"] = pl["qty"], pl.get("unit") or one["unit"]
            one["note"], one["options"] = "", None
            one["candidates"] = [{"item_id": one["item_id"], "score": 100}] \
                if one["item_id"] else one["candidates"]
            resolve(order, one)
            save_line(one)
        elif not pl.get("remove"):
            add_line(order, len(ls), pl)
    db.event("corrected", {"lines": len(parsed)}, order_id=order["id"])


def cancel(order: dict, who: str) -> list:
    book.release(order["id"])
    set_state(order["id"], "cancelled")
    return [Reply("Order cancel kar diya.", "ऑर्डर कैंसल कर दिया।",
                  order_id=order["id"], to=order["party_id"])]


# ---------- confirm and bill ----------

def guards(order: dict) -> list:
    """Why this order cannot bill itself. Empty means auto-bill is safe."""
    o = refresh(order["id"])
    p = party(o["party_id"])
    ls = lines_of(o["id"])
    why = []
    if any(l["status"] == "unknown" for l in ls):
        why.append("ek item samajh nahi aaya")
    if any(l["confidence"] == ASK and l["status"] == "ok" for l in ls):
        why.append("ek line ka sawaal baaki")
    for l in ls:
        if l["item_id"] and l["status"] == "ok" and \
                l["base_qty"] > book.available(l["item_id"], o["id"]) + 1e-9:
            why.append(f"{catalog.by_id()[l['item_id']]['spoken']} stock kam")
    if any(BIG in (l["note"] or "") for l in ls if l["status"] == "ok"):
        why.append("maatra bahut badi, sun kar pakka karein")
    if any(UNSURE_QTY in (l["note"] or "") for l in ls if l["status"] == "ok"):
        why.append("maatra pakki nahi, poochh kar likhein")
    if any(PART_PIECE in (l["note"] or "") for l in ls if l["status"] == "ok"):
        why.append("aadhe piece nahi bik sakte, maatra theek karein")
    if p["outstanding"] + o["total"] > p["credit_limit"]:
        why.append(f"credit limit paar (baaki {say.rupees(p['outstanding'])}, "
                   f"limit {say.rupees(p['credit_limit'])})")
    if o["total"] > config.HIGH_VALUE_CAP:
        why.append(f"bada order (Rs {say.rupees(o['total'])})")
    from . import smarts
    why += smarts.guard(o["id"])       # scheme free goods short
    if not config.AUTO_BILL:
        why.append("auto-bill band hai")
    if not [l for l in ls if l["item_id"] and l["status"] == "ok"]:
        why.append("bill karne ko kuch nahi")
    return why


async def confirm(order: dict) -> list:
    ls = lines_of(order["id"])
    gone = [l for l in ls if l["item_id"] and l["status"] == "ok" and
            (l["base_qty"] or 0) > book.available(l["item_id"], order["id"]) + 1e-9]
    if gone:
        # someone else took the stock after the read-back: ask, never
        # reserve what is not there
        for l in gone:
            stock_check(order, l)
            save_line(l)
        out = next_step(order)
        out[0].text = "Maaf kijiye, abhi abhi stock badla. " + out[0].text
        out[0].hi = "माफ़ कीजिए, अभी अभी स्टॉक बदला। " + out[0].hi
        return out
    book.reserve(order["id"], [(l["item_id"], l["base_qty"]) for l in ls
                               if l["item_id"] and l["status"] == "ok"])
    db.run("UPDATE orders SET confirmed_at = ? WHERE id = ?", db.now(),
           order["id"])
    why = guards(order)
    if not why:
        return await bill(order["id"], "auto", auto=True)
    set_state(order["id"], "needs_attention", attention=json.dumps(why,
              ensure_ascii=False))
    p = party(order["party_id"])
    o = refresh(order["id"])
    owner = owner_phone()
    # with another question of the owner open, buttons only (state.notify)
    sole = state.notify(owner, "bill", order_id=order["id"]) if owner else True
    return [
        Reply("Order mil gaya. Malik dekh kar bill banayenge, thodi der mein "
              "batate hain.",
              "ऑर्डर मिल गया। मालिक देख कर बिल बनाएंगे, थोड़ी देर में बताते हैं।",
              order_id=order["id"], to=p["id"]),
        Reply(f"{p['display']} ka order ({o['ref'][-4:]}), Rs {say.rupees(o['total'])}: "
              + "; ".join(why) + ". Bill banaun?"
              + ("" if sole else " (Pichhle sawaal ke liye uska button dabaiye.)"),
              f"{say.party_hi(p['id'], p['spoken'])} का ऑर्डर, कुल "
              f"{say.money_hi(o['total'])} रुपये, देखना है। बिल बनाऊं?",
              [{"id": f"bill:{order['id']}", "label": "Bill banao"},
               {"id": f"hold:{order['id']}", "label": "Ruko"}],
              order_id=order["id"], line="owner",
              to=owner),
    ]


async def bill(order_id: int, actor: str, auto: bool = False) -> list:
    """Make the bill. Only a confirmed order: from confirm() when every guard
    passed (auto), or by the owner for a needs-attention order."""
    from ..tally import client, xml
    o = refresh(order_id)
    p = party(o["party_id"])
    want = "awaiting_confirm" if auto else "needs_attention"
    if o["state"] != want:
        return [Reply(f"Yeh order bill nahi ho sakta (abhi '{o['state']}' hai).",
                      "यह ऑर्डर अभी बिल नहीं हो सकता।", line="owner")]
    cat = catalog.by_id()
    ls = [l for l in lines_of(order_id) if l["item_id"] and l["status"] == "ok"
          and not l["options"] and (l["base_qty"] or 0) > 0]
    if not ls:
        return [Reply("Is order mein bill karne ko kuch nahi hai.",
                      "इस ऑर्डर में बिल करने को कुछ नहीं है।", line="owner")]
    short = [cat[l["item_id"]]["spoken"] for l in ls
             if l["base_qty"] > book.available(l["item_id"], order_id) + 1e-9]
    if short:
        return [Reply("Stock kam hai, bill nahi banaya: " + ", ".join(short) +
                      ". Pehle maal chadhaiye ya order badliye.",
                      "स्टॉक कम है, बिल नहीं बनाया।", line="owner")]
    bill_no = db.next_no("bill", 1001)
    book.bill(order_id, [(l["item_id"], l["base_qty"]) for l in ls], actor)
    db.run("UPDATE party SET outstanding = outstanding + ? WHERE id = ?",
           o["total"], p["id"])
    set_state(order_id, "billed", billed_at=db.now(), bill_no=bill_no,
              tally_status="queued")
    from . import smarts
    smarts.after_bill(order_id)       # learn words, close suggestions
    tlines = [{"item_name": cat[l["item_id"]]["tally_name"],
               "unit_tally": cat[l["item_id"]]["base_unit"],
               "base_qty": l["base_qty"], "rate": l["rate"],
               "amount": l["amount"], "gst_rate": l["gst_rate"]} for l in ls]
    remote = f"OC-SALE-{o['ref']}"
    x = xml.sales(data.COMPANY["tally_company"],
                  datetime.now().strftime("%Y%m%d"), str(bill_no), remote,
                  p["tally_name"], tlines,
                  f"Voice order {o['ref']}: {o['transcript'] or ''}",
                  order=config.TALLY_VOUCHER == "sales_order")
    ob = client.enqueue("sale", order_id, remote, x)
    res = await client.deliver(ob)
    db.run("UPDATE orders SET tally_status = ?, tally_voucher = ?, "
           "tally_error = ? WHERE id = ?", res["status"],
           str(res.get("voucher_no") or ""), res.get("error", ""), order_id)
    out = [Reply(f"Bill ban gaya. Number {bill_no}, kul Rs {say.rupees(o['total'])}. "
                 "Dhanyavaad!",
                 f"बिल बन गया। नंबर {say.num_hi(bill_no)}, कुल "
                 f"{say.money_hi(o['total'])} रुपये। धन्यवाद!",
                 order_id=order_id, to=p["id"])]
    out += bill_copy(order_id)
    from . import alerts
    out += alerts.after_sale([l["item_id"] for l in ls])
    return out


def bill_copy(order_id: int, again: bool = False) -> list:
    """The bill itself for the retailer: a picture in the chat and a PDF
    on WhatsApp. Never blocks billing if drawing fails."""
    from ..bills import invoice
    o = refresh(order_id)
    try:
        png, pdf = invoice.render(order_id)
    except Exception:
        return []
    head = "Yeh raha aapka bill" if again else "Aapka bill"
    return [Reply(f"{head}: number {o['bill_no']}, kul Rs {say.rupees(o['total'])}.",
                  image=png, document=pdf, order_id=order_id, to=o["party_id"])]


BILL_ASK = re.compile(r"\b(bill|bil|invoice|parchi|parcha)\b.*\b(kaha+n?|kidhar|bhej\w*|"
                      r"do|dijiye|dena|chahiye|nahi aaya|nahi mila|copy|dikha\w*)\b"
                      r"|\b(bhej\w*|copy)\b.*\b(bill|bil|invoice|parchi)\b", re.I)


def wants_bill(text: str) -> bool:
    return bool(text) and bool(BILL_ASK.search(text))
