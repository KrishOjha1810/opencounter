"""Returns and damage: "do packet phate nikle", "Surf ki ek peti wapas leni
hai". Never automatic.

The retailer's words become a return REQUEST for one item against one of
his bills (asked which item, which pack, which bill or how many when that
is not clear). A request can never be more than was billed to him for that
item on that bill, less what already came back. The owner hears it with
buttons; only on his yes does the stock come back (sellable, or into a
damaged bucket that is not sellable), the party's outstanding go down, and
a Tally Credit Note post through the outbox.

States: asking (a question is open), then requested, then approved or
rejected; an asking request can also end as dropped (he moved on) or
cancelled (he said rehne do).
"""
import json
from datetime import datetime, timedelta

from .. import catalog, db
from ..nlu import answer, intent, parse
from ..orders import state
from ..orders.alerts import owner_phone
from ..orders.reply import Reply
from ..seed import data
from ..speech import say
from ..stock import book
from ..tally.xml import totals
from . import tallyops, words


def get(rid: int):
    r = db.one("SELECT * FROM return_req WHERE id = ?", rid)
    if r:
        r["options"] = json.loads(r["options"] or "null")
    return r


def asking(pid: str):
    since = (datetime.now() - timedelta(hours=6)).isoformat(timespec="seconds")
    r = db.one("SELECT id FROM return_req WHERE party_id = ? AND state = 'asking' AND "
               "created_at >= ? ORDER BY id DESC LIMIT 1", pid, since)
    return get(r["id"]) if r else None


def save(r: dict):
    db.run("UPDATE return_req SET state=?, need=?, options=?, order_id=?, bill_no=?, "
           "item_id=?, qty=?, unit=?, base_qty=?, rate=?, gst_rate=?, amount=?, "
           "credit_total=?, note=? WHERE id=?", r["state"], r.get("need"),
           json.dumps(r.get("options")), r.get("order_id"), r.get("bill_no"),
           r.get("item_id"), r.get("qty"), r.get("unit"), r.get("base_qty"), r.get("rate"),
           r.get("gst_rate"), r.get("amount"), r.get("credit_total"), r.get("note"), r["id"])


# ---------- what he bought ----------

def bought(pid: str, item_id: str | None = None, family: str | None = None) -> list:
    """Billed lines for this party, newest bill first, with what is still
    returnable on each."""
    sql = ("SELECT l.item_id, l.base_qty, l.rate, l.gst_rate, l.family, o.id order_id, "
           "o.bill_no, o.billed_at FROM order_line l JOIN orders o ON o.id = l.order_id "
           "WHERE o.party_id = ? AND o.state = 'billed' AND l.status = 'ok' AND "
           "l.item_id IS NOT NULL")
    args = [pid]
    if item_id:
        sql += " AND l.item_id = ?"
        args.append(item_id)
    # the paid line before a free scheme line of the same item on one bill
    rows = db.q(sql + " ORDER BY o.billed_at DESC, o.id DESC, (l.rate = 0), l.id", *args)
    cat = catalog.by_id()
    out = []
    for r in rows:
        if family and cat[r["item_id"]]["family"] != family:
            continue
        r["returnable"] = round(r["base_qty"] - already(r["order_id"], r["item_id"]), 3)
        out.append(r)
    return out


def already(order_id: int, item_id: str, exclude: int | None = None) -> float:
    r = db.one("SELECT COALESCE(SUM(base_qty), 0) n FROM return_req WHERE order_id = ? AND "
               "item_id = ? AND state IN ('requested', 'approved') AND id IS NOT ?",
               order_id, item_id, exclude)
    return r["n"]


# ---------- the retailer's side ----------

def start(pid: str, text: str, kind: str) -> list:
    """A new request from the retailer's words."""
    no = db.next_no("return")
    lines = [l for l in parse.parse_order(text, catalog.items())
             if l.get("family") or l.get("qty") is not None]
    pl = next((l for l in lines if l.get("family")), lines[0] if lines else {})
    rid = db.run("INSERT INTO return_req(ref, party_id, kind, state, phrase, family, qty, "
                 "unit, created_at) VALUES(?,?,?, 'asking', ?,?,?,?,?)", f"RT-{no:04d}", pid,
                 kind, text[:200], pl.get("family"), pl.get("qty"), pl.get("unit"), db.now())
    r = get(rid)
    extra = ""
    if len([l for l in lines if l.get("family")]) > 1:
        extra = " (Ek baar mein ek cheez; baaki alag se boliye.)"
    out = advance(r, text, pl)
    if extra and out:
        out[0].text += extra
    return out


def advance(r: dict, text: str, pl: dict | None = None) -> list:
    """Fill what is missing (item, pack, bill, quantity) and ask for the
    next missing piece, or file the request with the owner."""
    pid = r["party_id"]
    cat = catalog.by_id()
    pl = pl or {}
    # 1. which item
    if not r.get("item_id"):
        fam = r.get("family")
        if not fam:
            r["need"] = "item"
            save(r)
            return [_ask(r, "Kaunsa maal? Jaise 'Maggi single ke do packet phate nikle'.",
                         "कौनसा माल? जैसे मैगी सिंगल के दो पैकेट।")]
        cands = pl.get("candidates") or []
        sure = cands and cands[0]["score"] >= 85 and (
            len(cands) < 2 or cands[0]["score"] - cands[1]["score"] >= 10)
        if sure:
            iid = cands[0]["item_id"]
            if not bought(pid, iid):
                return _refuse(r, f"Aapne {cat[iid]['spoken']} hamse kisi bill mein nahi liya, "
                               "isliye wapas nahi ho sakta.",
                               "यह चीज़ आपने हमसे किसी बिल में नहीं ली, वापस नहीं हो सकती।")
            r["item_id"] = iid
        else:
            fam_items = list(dict.fromkeys(b["item_id"] for b in bought(pid, family=fam)))
            if not fam_items:
                name = next((i["spoken"].split()[0] for i in catalog.items()
                             if i["family"] == fam), fam)
                return _refuse(r, f"Aapne {name} hamse kisi bill mein nahi liya, isliye "
                               "wapas nahi ho sakta.",
                               "यह चीज़ आपने हमसे किसी बिल में नहीं ली, वापस नहीं हो सकती।")
            if len(fam_items) == 1:
                r["item_id"] = fam_items[0]
            else:
                r["need"], r["options"] = "variant", {"items": fam_items[:3]}
                save(r)
                names = ", ya ".join(cat[i]["spoken"] for i in fam_items[:3])
                btns = [{"id": f"ret:{r['id']}:item:{k}", "label": cat[i]["spoken"]}
                        for k, i in enumerate(fam_items[:3])]
                return [_ask(r, f"Kaunsa? {names}?", "कौनसा? " + ", या ".join(
                    say.item_hi(i) for i in fam_items[:3]) + "?", btns)]
    it = cat[r["item_id"]]
    # 2. which bill
    if not r.get("order_id"):
        rows = [b for b in bought(pid, r["item_id"]) if b["returnable"] > 1e-9]
        all_rows = bought(pid, r["item_id"])
        no = words.bill_number(text)
        if no:
            hit = next((b for b in all_rows if b["bill_no"] == no), None)
            if not hit:
                r["need"] = "bill"
                save(r)
                return [_ask(r, f"Bill {no} mein {it['spoken']} nahi tha. Sahi bill number "
                             "boliye.", "उस बिल में यह चीज़ नहीं थी। सही बिल नंबर बोलिए।",
                             _bill_buttons(r, rows))]
            rows = [hit]
        elif words.says_last(text) and rows:
            rows = rows[:1]
        if not rows:
            return _refuse(r, f"{it['spoken']} ke saare bill ka maal pehle hi wapas ho chuka "
                           "hai.", "इसका सारा माल पहले ही वापस हो चुका है।")
        if len(rows) > 1:
            r["need"] = "bill"
            save(r)
            bills = " ya ".join(f"{b['bill_no']} ({_day(b['billed_at'])})" for b in rows[:3])
            return [_ask(r, f"{it['spoken']} kis bill ka hai? {bills}?",
                         "किस बिल का है? " + " या ".join(say.num_hi(b["bill_no"])
                                                       for b in rows[:3]) + "?",
                         _bill_buttons(r, rows))]
        r["order_id"], r["bill_no"] = rows[0]["order_id"], rows[0]["bill_no"]
        r["rate"], r["gst_rate"] = rows[0]["rate"], rows[0]["gst_rate"]
    # 3. how many
    if r.get("qty") is None:
        r["need"] = "qty"
        save(r)
        return [_ask(r, f"{it['spoken']} kitna wapas? Jaise 'do packet' ya 'ek peti'.",
                     "कितना वापस? जैसे दो पैकेट या एक पेटी।")]
    unit = r.get("unit") or it["base_unit"].lower()
    per = it["units"].get(unit) if r.get("unit") else 1
    if per is None:
        r["need"], r["qty"] = "qty", None
        save(r)
        return [_ask(r, f"{it['spoken']} '{unit}' mein nahi aata. Kitne packet ya peti?",
                     "कितने पैकेट या पेटी?")]
    base = round(r["qty"] * per, 3)
    line = next((b for b in bought(pid, r["item_id"]) if b["order_id"] == r["order_id"]), None)
    left = round(line["base_qty"] - already(r["order_id"], r["item_id"], r["id"]), 3) if line else 0
    if base > left + 1e-9:
        r["need"], r["qty"] = "qty", None
        save(r)
        was = line["base_qty"] if line else 0
        back = was - left
        ro = (f"Bill {r['bill_no']} mein {it['spoken']} sirf {book.in_cases(it, was)} tha"
              + (f", {book.in_cases(it, back)} pehle wapas ho chuka" if back > 1e-9 else "")
              + f". Usse zyada wapas nahi ho sakta. Kitna wapas? (zyada se zyada "
              f"{book.in_cases(it, left)})")
        if left <= 1e-9:
            return _refuse(r, ro.split(". Kitna")[0] + ".", "इससे ज़्यादा वापस नहीं हो सकता।")
        return [_ask(r, ro, "बिल में इससे कम था, इससे ज़्यादा वापस नहीं हो सकता। कितना वापस?")]
    r["unit"], r["base_qty"] = unit, base
    # free scheme goods were billed at rate 0: they come back at rate 0
    rate = r["rate"] if r.get("rate") is not None else it["rate"]
    r["amount"] = round(base * rate, 2)
    r["credit_total"] = totals([{"amount": r["amount"], "gst_rate": r["gst_rate"] or 0}])["grand"]
    r["state"], r["need"], r["options"] = "requested", None, None
    save(r)
    return filed(get(r["id"]))


def _day(ts: str | None) -> str:
    return datetime.fromisoformat(ts).strftime("%d %b").lstrip("0") if ts else ""


def _bill_buttons(r: dict, rows: list) -> list:
    return [{"id": f"ret:{r['id']}:bill:{b['order_id']}", "label": f"Bill {b['bill_no']}"}
            for b in rows[:3]]


def _ask(r: dict, ro: str, hi: str, buttons=None) -> Reply:
    return Reply(ro, hi, buttons or [], to=r["party_id"])


def _refuse(r: dict, ro: str, hi: str) -> list:
    r["state"], r["need"], r["note"] = "cancelled", None, ro[:200]
    save(r)
    return [Reply(ro, hi, to=r["party_id"])]


def describe(r: dict) -> tuple:
    it = catalog.by_id()[r["item_id"]]
    q_ro, q_hi = say.qty_pair(r["qty"], r["unit"])
    what = "phata/kharab" if r["kind"] == "damaged" else "wapas"
    return it, q_ro, q_hi, what


def filed(r: dict) -> list:
    """Request complete: the retailer is told it went to the owner; the owner
    hears it with the read-back of what a yes will do, and buttons."""
    it, q_ro, q_hi, what = describe(r)
    p = db.one("SELECT * FROM party WHERE id = ?", r["party_id"])
    owner = owner_phone()
    default = "damaged" if r["kind"] == "damaged" else "stock"
    # another open question of the owner: buttons only (state.notify)
    sole = state.notify(owner, "return", return_id=r["id"], bucket=default)
    where = "kharab maal mein (bikega nahi)" if default == "damaged" else "stock mein"
    return [
        Reply(f"Theek hai: {it['spoken']} {q_ro} {what}, bill {r['bill_no']}. Malik ko bata "
              "diya; unke haan bolne par aapke khate mein kam hoga.",
              f"ठीक है, {say.item_hi(it['id'])} {q_hi} वापसी की बात मालिक को बता दी। उनके हाँ "
              "बोलने पर आपके खाते में कम होगा।", to=r["party_id"]),
        Reply(f"Wapsi ki arzi {r['ref']}: {p['display']}, {it['spoken']} {q_ro} {what} "
              f"(bill {r['bill_no']}), Rs {say.rupees(r['credit_total'])}. Haan par: maal "
              f"{where}, khate se Rs {say.rupees(r['credit_total'])} kam, Tally mein credit "
              "note. Wapas lein?" + ("" if sole or not owner else
                                     " (Pichhle sawaal ke liye uska button dabaiye.)"),
              f"{say.party_hi(p['id'], p['spoken'])} ने {say.item_hi(it['id'])} {q_hi} वापस "
              f"करने को कहा है, {say.money_hi(r['credit_total'])} रुपये। वापस लें?",
              [{"id": f"rok:{r['id']}:stock", "label": "Haan, stock mein"},
               {"id": f"rok:{r['id']}:damaged", "label": "Haan, kharab maal"},
               {"id": f"rno:{r['id']}", "label": "Nahi"}],
              line="owner", to=owner, alert=True),
    ]


def answer_open(r: dict, text: str) -> list | None:
    """The retailer's next message while a question about his return is
    open. None when it is not an answer (the order line takes it)."""
    if intent.is_cancel(text) or (intent.is_no(text) and not words.bill_number(text)):
        r["state"], r["need"] = "cancelled", None
        save(r)
        return [Reply("Theek hai, wapsi ki baat chhod di.", "ठीक है, वापसी की बात छोड़ दी।",
                      to=r["party_id"])]
    need = r.get("need")
    cat = catalog.by_id()
    parsed = [l for l in parse.parse_order(text, catalog.items())
              if l.get("family") or l.get("qty") is not None]
    if need == "item":
        pl = next((l for l in parsed if l.get("family")), None)
        if pl:
            r["family"] = pl["family"]
            if pl.get("qty") is not None:
                r["qty"], r["unit"] = pl["qty"], pl.get("unit")
            return advance(r, text, pl)
    elif need == "variant":
        items = (r.get("options") or {}).get("items") or []
        opts = [{"item_id": i, "spoken": cat[i]["spoken"], "mrp": cat[i]["mrp"],
                 "aliases": cat[i]["aliases"], "mrp_batch": cat[i]["mrp_batch"], "last": False}
                for i in items]
        k = answer.pick_option(text, opts)
        if k is not None:
            return pick(r, "item", k)
    elif need == "bill":
        no = words.bill_number(text)
        if no or words.says_last(text):
            return advance(r, text)
        k = answer.pick_option(text, [{"item_id": str(b["order_id"]), "spoken": str(b["bill_no"]),
                                       "mrp": None, "aliases": [], "mrp_batch": None,
                                       "last": False}
                                      for b in bought(r["party_id"], r["item_id"])
                                      if b["returnable"] > 1e-9][:3])
        if k is not None:
            rows = [b for b in bought(r["party_id"], r["item_id"]) if b["returnable"] > 1e-9]
            return pick(r, "bill", rows[k]["order_id"])
    elif need == "qty":
        pl = next((l for l in parsed if l.get("qty") is not None), None)
        if pl:
            r["qty"], r["unit"] = pl["qty"], pl.get("unit")
            return advance(r, text, pl)
    if words.wants_return(text):
        return None          # a fresh request; the caller starts one
    r["state"], r["need"] = "dropped", None
    save(r)
    return None


def pick(r: dict, what: str, val) -> list:
    """A tapped answer: ret:<id>:item:<k> or ret:<id>:bill:<order id>."""
    if r["state"] != "asking":
        return [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।", to=r["party_id"])]
    if what == "item":
        items = (r.get("options") or {}).get("items") or []
        if not (0 <= int(val) < len(items)):
            return [Reply("Samajh nahi aaya.", "समझ नहीं आया।", to=r["party_id"])]
        r["item_id"], r["options"] = items[int(val)], None
        if not bought(r["party_id"], r["item_id"]):
            return _refuse(r, "Yeh aapne hamse nahi liya.", "यह आपने हमसे नहीं लिया।")
        return advance(r, "")
    if what == "bill":
        row = next((b for b in bought(r["party_id"], r["item_id"])
                    if b["order_id"] == int(val)), None)
        if not row:
            return [Reply("Yeh bill nahi mila.", "यह बिल नहीं मिला।", to=r["party_id"])]
        r["order_id"], r["bill_no"] = row["order_id"], row["bill_no"]
        r["rate"], r["gst_rate"] = row["rate"], row["gst_rate"]
        return advance(r, "")
    return [Reply("Samajh nahi aaya.", "समझ नहीं आया।", to=r["party_id"])]


# ---------- the owner's side ----------

def stale(r: dict | None, phone: str) -> list:
    st = r["state"] if r else None
    ro = {"approved": "Yeh wapsi pehle hi maan li gayi thi, dobara kuch nahi kiya.",
          "rejected": "Yeh wapsi pehle hi mana ho chuki thi.",
          "cancelled": "Dukaan ne yeh wapsi chhod di thi."}.get(st, "Yeh purana sawaal tha.")
    return [Reply(ro, "यह पहले ही तय हो चुका है, कुछ नहीं बदला।", line="owner", to=phone)]


async def approve(rid: int, bucket: str, actor: str) -> list:
    """Only on the owner's yes. Idempotent: a second tap changes nothing."""
    from ..tally import xml
    r = get(rid)
    if not r or r["state"] != "requested":
        return stale(r, actor)
    if r["base_qty"] > (next((b["base_qty"] for b in bought(r["party_id"], r["item_id"])
                              if b["order_id"] == r["order_id"]), 0)
                        - already(r["order_id"], r["item_id"], rid)) + 1e-9:
        return [Reply("Yeh wapsi bill se zyada ho gayi (beech mein aur wapsi hui). Kuch nahi "
                      "kiya.", "यह वापसी बिल से ज़्यादा है, कुछ नहीं किया।", line="owner",
                      to=actor)]
    bucket = "damaged" if bucket == "damaged" else "stock"
    cur = db.conn().execute("UPDATE return_req SET state = 'approved', bucket = ?, "
                            "decided_at = ?, decided_by = ?, tally_status = 'queued' WHERE "
                            "id = ? AND state = 'requested'", (bucket, db.now(), actor, rid))
    if cur.rowcount == 0:
        return stale(get(rid), actor)
    state.done(actor)
    it, q_ro, q_hi, _ = describe(r)
    if bucket == "stock":
        book.move(r["item_id"], r["base_qty"], "return", "return", rid, actor)
    else:
        db.run("INSERT INTO damaged_move(item_id, qty_base, ref_type, ref_id, actor, at) "
               "VALUES(?,?, 'return', ?,?,?)", r["item_id"], r["base_qty"], rid, actor, db.now())
    db.run("UPDATE party SET outstanding = outstanding - ? WHERE id = ?", r["credit_total"],
           r["party_id"])
    p = db.one("SELECT * FROM party WHERE id = ?", r["party_id"])
    cn = f"CN-{db.next_no('credit_note'):04d}"
    remote = f"OC-CN-{r['ref']}"
    x = xml.credit_note(data.COMPANY["tally_company"], datetime.now().strftime("%Y%m%d"), cn,
                        remote, p["tally_name"], str(r["bill_no"]),
                        [{"item_name": it["tally_name"], "unit_tally": it["base_unit"],
                          "base_qty": r["base_qty"],
                          "rate": r["rate"] if r["rate"] is not None else it["rate"],
                          "amount": r["amount"], "gst_rate": r["gst_rate"] or 0}],
                        f"{'Damaged' if r['kind'] == 'damaged' else 'Return'} {r['ref']} "
                        f"against bill {r['bill_no']}")
    db.run("UPDATE return_req SET note = ? WHERE id = ?", cn, rid)
    res = await tallyops.post("credit_note", rid, remote, x)
    db.event("return_approved", {"ref": r["ref"], "bucket": bucket, "cn": cn})
    where = "stock mein wapas" if bucket == "stock" else "kharab maal mein (bikne wale stock mein nahi)"
    tally_ro = "Tally mein credit note ban gaya." if res["ok"] else \
        "Tally band hai, credit note queue mein hai."
    return [Reply(f"Wapsi pakki ({r['ref']}): {it['spoken']} {q_ro} {where}. {p['display']} ke "
                  f"khate se Rs {say.rupees(r['credit_total'])} kam. {tally_ro}",
                  f"वापसी पक्की। खाते से {say.money_hi(r['credit_total'])} रुपये कम किए।",
                  line="owner", to=actor),
            Reply(f"Malik ne wapsi maan li: {it['spoken']} {q_ro}. Aapke khate se Rs "
                  f"{say.rupees(r['credit_total'])} kam kar diye (credit note {cn}).",
                  f"मालिक ने वापसी मान ली। आपके खाते से {say.money_hi(r['credit_total'])} रुपये कम "
                  "कर दिए।", to=r["party_id"])]


def reject(rid: int, actor: str) -> list:
    r = get(rid)
    cur = db.conn().execute("UPDATE return_req SET state = 'rejected', decided_at = ?, "
                            "decided_by = ? WHERE id = ? AND state = 'requested'",
                            (db.now(), actor, rid))
    if cur.rowcount == 0:
        return stale(r, actor)
    state.done(actor)
    it, q_ro, _, _ = describe(r)
    return [Reply(f"Theek hai, {r['ref']} ki wapsi nahi li. Dukaan ko bata diya.",
                  "ठीक है, वापसी नहीं ली। दुकान को बता दिया।", line="owner", to=actor),
            Reply(f"Malik ne {it['spoken']} {q_ro} ki wapsi abhi nahi maani. Unse baat kar "
                  "lijiye.", "मालिक ने वापसी अभी नहीं मानी। उनसे बात कर लीजिए।",
                  to=r["party_id"])]


def owner_reply(phone: str, asked: dict, text: str):
    """'haan' / 'haan stock mein' / 'kharab mein daal do' / 'nahi' after a
    return notification. Returns ('approve', bucket) | ('reject',) | None."""
    s = words.s_of(text)
    if intent.is_cancel(text) or intent.is_no(text):
        return ("reject",)
    bucket = None
    if any(w in s for w in ("kharab", "damage", "phata", "phate", "toota")):
        bucket = "damaged"
    elif any(w in s for w in ("stock", "achha maal", "bikne", "wapas rakh", "godown")):
        bucket = "stock"
    if intent.is_yes(text) or (bucket and ("haan" in s.split() or "daal" in s or "rakh" in s)):
        return ("approve", bucket or asked.get("bucket") or "stock")
    return None


def pending() -> list:
    return db.q("SELECT * FROM return_req WHERE state = 'requested' ORDER BY id")


def pending_reply(phone: str) -> list:
    rows = pending()
    if not rows:
        return [Reply("Koi wapsi baaki nahi.", "कोई वापसी बाकी नहीं।")]
    cat = catalog.by_id()
    out = []
    for r in rows[:3]:
        p = db.one("SELECT display FROM party WHERE id = ?", r["party_id"])
        q_ro, _ = say.qty_pair(r["qty"], r["unit"])
        out.append(Reply(f"{r['ref']}: {p['display']}, {cat[r['item_id']]['spoken']} {q_ro} "
                         f"(bill {r['bill_no']}), Rs {say.rupees(r['credit_total'])}. Wapas lein?",
                         "वापसी बाकी है। वापस लें?",
                         [{"id": f"rok:{r['id']}:stock", "label": "Haan, stock mein"},
                          {"id": f"rok:{r['id']}:damaged", "label": "Haan, kharab maal"},
                          {"id": f"rno:{r['id']}", "label": "Nahi"}]))
    if len(rows) > 3:
        out[-1].text += f" Aur {len(rows) - 3} baaki."
    return out


def damaged_qty(item_id: str) -> float:
    r = db.one("SELECT COALESCE(SUM(qty_base), 0) n FROM damaged_move WHERE item_id = ?", item_id)
    return r["n"]


def return_json(r: dict) -> dict:
    cat = catalog.by_id()
    p = db.one("SELECT id, display FROM party WHERE id = ?", r["party_id"])
    return {"id": r["id"], "ref": r["ref"], "party": p, "kind": r["kind"], "state": r["state"],
            "need": r["need"], "phrase": r["phrase"], "item_id": r["item_id"],
            "item_name": cat[r["item_id"]]["tally_name"] if r["item_id"] else None,
            "qty": r["qty"], "unit": r["unit"], "base_qty": r["base_qty"],
            "bill_no": r["bill_no"], "credit_total": r["credit_total"], "bucket": r["bucket"],
            "credit_note": r["note"] if r["state"] == "approved" else None,
            "note": r["note"] if r["state"] != "approved" else None,
            "tally_status": r["tally_status"], "created_at": r["created_at"],
            "decided_at": r["decided_at"]}
