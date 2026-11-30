"""Purchase orders to suppliers, from what is running low.

"Order bana do" (or "Nestle ka order bana do") makes one draft per supplier
from the low-stock list (suggested cases from app/stock/book.py), reads it
back, takes edits by voice, and only on yes: draws the PO, sends it to the
supplier's WhatsApp if a number is set (OC_WA_SUPPLIER_PHONES), records it
as an open PO and posts a Purchase Order voucher to Tally. A later supplier
bill (photo or voice) is checked against the open PO before stock goes in.

PO states: draft (being read back), then open (sent), then partial (some
goods came) and closed (all came); a draft can also be cancelled.
"""
import os
from datetime import datetime

from .. import catalog, db
from ..nlu import answer, intent, parse
from ..orders import state
from ..orders.reply import Reply
from ..seed import data
from ..speech import say
from ..stock import book
from . import docs, tallyops, words

OPEN_STATES = ("open", "partial")


# ---------- who supplies what ----------

def family_supplier() -> dict:
    from ..orders.owner import FAMILY_SUPPLIER
    return FAMILY_SUPPLIER


def supplier(sid: str):
    return db.one("SELECT * FROM supplier WHERE id = ?", sid)


def supplier_name(sid: str) -> str:
    s = supplier(sid)
    return s["tally_name"] if s else sid


SUPPLIER_HI = {"ganesh": "श्री गणेश एजेंसीज़", "mahalaxmi": "महालक्ष्मी ट्रेडर्स",
               "omsai": "ओम साई एंटरप्राइज़ेज़", "coolcorp": "कूल बेवरेजेज़"}


def supplier_hi(sid: str) -> str:
    return SUPPLIER_HI.get(sid, "सप्लायर")


def supplier_phone(sid: str) -> str | None:
    """OC_WA_SUPPLIER_PHONES=ganesh=+9198xxxxxxxx,omsai=+9197xxxxxxxx.
    The seed suppliers have no number."""
    from ..channels import phones
    for k, p in phones._pairs(os.environ.get("OC_WA_SUPPLIER_PHONES", "")):
        if k == sid:
            return p
    return None


def suppliers_named(text: str) -> list:
    rows = [(s["id"], s["display"], words.SUPPLIER_WORDS.get(s["id"], []))
            for s in db.q("SELECT * FROM supplier")]
    hits = words.named(text, rows)
    if hits:
        return list(dict.fromkeys(hits))
    fams = [l["family"] for l in parse.parse_order(text, catalog.items()) if l.get("family")]
    fs = family_supplier()
    return list(dict.fromkeys(fs[f] for f in fams if f in fs))


def last_rate(item_id: str) -> tuple:
    """(ex-GST rate per base unit, True if from a real purchase)."""
    r = db.one("SELECT l.rate FROM purchase_line l JOIN purchase p ON p.id = "
               "l.purchase_id WHERE l.item_id = ? AND p.state = 'confirmed' AND "
               "l.rate > 0 ORDER BY p.id DESC LIMIT 1", item_id)
    if r:
        return round(r["rate"], 4), True
    it = catalog.by_id()[item_id]
    return round(it["rate"] * 0.92, 4), False


# ---------- reading ----------

def po_lines(po_id: int) -> list:
    return db.q("SELECT * FROM po_line WHERE po_id = ? ORDER BY pos", po_id)


def get(po_id: int):
    return db.one("SELECT * FROM po WHERE id = ?", po_id)


def drafts() -> list:
    return db.q("SELECT * FROM po WHERE state = 'draft' ORDER BY id")


def on_order(item_id: str) -> float:
    """Base units still to come on open POs."""
    r = db.one("SELECT COALESCE(SUM(l.base_qty - l.received), 0) n FROM po_line l "
               "JOIN po p ON p.id = l.po_id WHERE l.item_id = ? AND p.state IN "
               "('open', 'partial') AND l.base_qty > l.received", item_id)
    return r["n"]


def recalc(po_id: int) -> dict:
    from ..tally.xml import totals
    ls = po_lines(po_id)
    total = totals([{"amount": l["amount"], "gst_rate": l["gst_rate"]} for l in ls]
                   )["grand"] if ls else 0
    db.run("UPDATE po SET total = ? WHERE id = ?", total, po_id)
    return get(po_id)


def _set_qty(l: dict, it: dict, qty: float, unit: str | None):
    word, csize = book.case_of(it)
    unit = unit if unit in it["units"] else word
    per = it["units"].get(unit, csize)
    l["qty"], l["unit"] = qty, unit
    l["base_qty"] = round(qty * per, 3)
    l["amount"] = round(l["base_qty"] * l["rate"], 2)


def _add_line(po_id: int, it: dict, qty: float, unit: str | None, pos: int) -> int:
    rate, _ = last_rate(it["id"])
    l = {"rate": rate}
    _set_qty(l, it, qty, unit)
    return db.run("INSERT INTO po_line(po_id, pos, item_id, qty, unit, base_qty, rate, "
                  "gst_rate, amount) VALUES(?,?,?,?,?,?,?,?,?)", po_id, pos, it["id"],
                  l["qty"], l["unit"], l["base_qty"], rate, it["gst_rate"], l["amount"])


def _save_line(l: dict):
    db.run("UPDATE po_line SET qty = ?, unit = ?, base_qty = ?, amount = ? WHERE id = ?",
           l["qty"], l["unit"], l["base_qty"], l["amount"], l["id"])


# ---------- making drafts ----------

def low_by_supplier() -> tuple:
    """({supplier_id: [stockrow]}, [stockrow with no known supplier],
    [stockrow already on an open PO])."""
    fs = family_supplier()
    groups, nosup, ordered = {}, [], []
    for r in book.low_items():
        if on_order(r["item_id"]) > 0:
            ordered.append(r)
            continue
        sid = fs.get(r["family"])
        if not sid:
            nosup.append(r)
            continue
        groups.setdefault(sid, []).append(r)
    return groups, nosup, ordered


def create_draft(phone: str, sid: str, rows: list) -> dict:
    no = db.next_no("po")
    pid = db.run("INSERT INTO po(ref, supplier_id, state, created_by, created_at) "
                 "VALUES(?,?, 'draft', ?, ?)", f"PO-{datetime.now():%Y%m%d}-{no:04d}",
                 sid, phone, db.now())
    cat = catalog.by_id()
    for k, r in enumerate(rows):
        _add_line(pid, cat[r["item_id"]], r["suggest_cases"], r["case_unit"], k)
    db.event("po_draft", {"supplier": sid, "lines": len(rows)})
    return recalc(pid)


def readback(po: dict, phone: str, head: str = "", head_hi: str = "") -> Reply:
    cat = catalog.by_id()
    ls = po_lines(po["id"])
    name = supplier_name(po["supplier_id"])
    parts_ro = [f"{cat[l['item_id']]['spoken']} {say.num_ro(l['qty'])} {l['unit']}" for l in ls]
    parts_hi = [f"{say.item_hi(l['item_id'])} {say.num_hi(l['qty'])} {say.unit_hi(l['unit'])}"
                for l in ls]
    ro = (head + " " if head else "") + f"{name} ko: " + ", ".join(parts_ro) + \
        f". Kul lagbhag Rs {say.rupees(po['total'])}. Bhej doon?"
    hi = (head_hi + " " if head_hi else "") + f"{supplier_hi(po['supplier_id'])} को: " + ", ".join(parts_hi) + \
        f"। कुल लगभग {say.money_hi(po['total'])} रुपये। भेज दूं?"
    others = [d for d in drafts() if d["id"] != po["id"]]
    if others:
        ro += " Baaki taiyar: " + ", ".join(supplier_name(d["supplier_id"]) for d in others) + "."
        hi += f" {say.num_hi(len(others))} और सप्लायर के ऑर्डर तैयार हैं।"
    state.ask(phone, "po", po_id=po["id"])
    return Reply(ro, hi, [{"id": f"po_yes:{po['id']}", "label": "Haan, bhej do"},
                          {"id": f"po_edit:{po['id']}", "label": "Badlo"},
                          {"id": f"po_cancel:{po['id']}", "label": "Cancel"}],
                 line="owner", to=phone)


def _named_lines(text: str, sid: str) -> list:
    """Items said with a quantity ('Nestle ka order, Maggi 12 wala 5 peti')
    that this supplier supplies and that are clear."""
    fs = family_supplier()
    out = []
    for l in parse.parse_order(text, catalog.items()):
        c = l.get("candidates") or []
        if not c or l.get("qty") is None or fs.get(l.get("family")) != sid:
            continue
        if c[0]["score"] >= 85 and (len(c) < 2 or c[0]["score"] - c[1]["score"] >= 10):
            it = catalog.by_id()[c[0]["item_id"]]
            word, csize = book.case_of(it)
            out.append({"item_id": it["id"], "suggest_cases": l["qty"],
                        "case_unit": l["unit"] if l.get("unit") in it["units"] else word})
    return out


def start(phone: str, text: str) -> list:
    sids = suppliers_named(text)
    open_d = drafts()
    if open_d:
        mine = [d for d in open_d if not sids or d["supplier_id"] in sids]
        if mine:
            return [readback(mine[0], phone, "Yeh order pehle se taiyar hai.",
                             "यह ऑर्डर पहले से तैयार है।")]
    groups, nosup, ordered = low_by_supplier()
    if sids:
        sid = sids[0]
        rows = _named_lines(text, sid) or groups.get(sid, [])
        if not rows:
            name = supplier_name(sid)
            extra = ""
            if any(family_supplier().get(r["family"]) == sid for r in ordered):
                extra = " Jo kam hai wo pehle wale PO mein aa raha hai."
            return [Reply(f"{name} ka kuch kam nahi hai, order ki zaroorat nahi.{extra}",
                          f"{supplier_hi(sid)} का कुछ कम नहीं है, ऑर्डर की ज़रूरत नहीं।",
                          line="owner", to=phone)]
        po = create_draft(phone, sid, rows)
        return [readback(po, phone)]
    if not groups:
        msg = "Abhi kuch kam nahi hai, supplier ko order ki zaroorat nahi."
        if ordered:
            msg = "Jo kam hai wo pehle se khule PO mein aa raha hai. Naye order ki zaroorat nahi."
        if nosup:
            msg = ("Kam to hai: " + ", ".join(r["spoken"] for r in nosup[:4]) +
                   ", par inka supplier tay nahi. Inhe khud mangwa lijiye.")
        return [Reply(msg, "अभी किसी सप्लायर को ऑर्डर की ज़रूरत नहीं।" if not nosup else
                      "कुछ चीज़ें कम हैं पर उनका सप्लायर तय नहीं।", line="owner", to=phone)]
    made = [create_draft(phone, sid, rows) for sid, rows in groups.items()]
    head, head_hi = "", ""
    if nosup:
        head = ("(" + ", ".join(r["spoken"] for r in nosup[:3]) +
                " ka supplier tay nahi, inhe list mein nahi daala.)")
        head_hi = "कुछ चीज़ों का सप्लायर तय नहीं, उन्हें नहीं डाला।"
    return [readback(made[0], phone, head, head_hi)]


# ---------- editing a draft ----------

def _family_pick(text: str, family: str, skip: set):
    """The family item the words point to, when it is not on the PO."""
    items = [i for i in catalog.items() if i["family"] == family]
    opts = [{"item_id": i["id"], "spoken": i["spoken"], "mrp": i["mrp"],
             "aliases": i["aliases"], "mrp_batch": i["mrp_batch"], "last": False} for i in items]
    k = answer.pick_option(text, opts)
    if k is None or items[k]["id"] in skip:
        return None
    return items[k]


def edit(po: dict, phone: str, text: str) -> list | None:
    """Voice edits on a draft: 'Maggi single 5 peti kar do', 'Maggi special
    hata do'. None when the text is not an edit (the caller goes on)."""
    cat = catalog.by_id()
    parsed = [l for l in parse.parse_order(text, catalog.items()) if l.get("family")]
    removing = words.wants_remove(text) or any(l.get("remove") for l in parsed)
    parsed = [l for l in parsed if l.get("qty") is not None or l.get("remove") or removing]
    if not parsed:
        return None
    ls = po_lines(po["id"])
    fs = family_supplier()
    notes_ro, notes_hi = [], []
    for pl in parsed:
        c = pl.get("candidates") or []
        sure = c and c[0]["score"] >= 85 and (len(c) < 2 or c[0]["score"] - c[1]["score"] >= 10)
        fam_lines = [l for l in ls if cat[l["item_id"]]["family"] == pl["family"]]
        hit, new_item = None, None
        if sure:
            hit = next((l for l in ls if l["item_id"] == c[0]["item_id"]), None)
            new_item = None if hit else cat[c[0]["item_id"]]
        elif len(fam_lines) == 1:
            hit = fam_lines[0]
        elif fam_lines:
            opts = [{"item_id": l["item_id"], "spoken": cat[l["item_id"]]["spoken"],
                     "mrp": cat[l["item_id"]]["mrp"], "aliases": cat[l["item_id"]]["aliases"],
                     "mrp_batch": cat[l["item_id"]]["mrp_batch"], "last": False}
                    for l in fam_lines]
            k = answer.pick_option(text, opts)
            if k is None:
                new_item = _family_pick(text, pl["family"], {l["item_id"] for l in ls})
            if k is None and new_item is None:
                names = " ya ".join(o["spoken"] for o in opts)
                return [Reply(f"Kaunsa? Is order mein {names} hain. Poora naam boliye.",
                              "कौनसा? पूरा नाम बोलिए।", line="owner", to=phone)]
            if k is not None:
                hit = fam_lines[k]
        removing_this = pl.get("remove") or (removing and pl.get("qty") is None)
        if hit and removing_this:
            db.run("DELETE FROM po_line WHERE id = ?", hit["id"])
            ls = [l for l in ls if l["id"] != hit["id"]]
            notes_ro.append(f"{cat[hit['item_id']]['spoken']} hata diya")
            notes_hi.append(f"{say.item_hi(hit['item_id'])} हटा दिया")
        elif hit:
            _set_qty(hit, cat[hit["item_id"]], pl["qty"], pl.get("unit") or hit["unit"])
            _save_line(hit)
            notes_ro.append(f"{cat[hit['item_id']]['spoken']} {say.num_ro(hit['qty'])} {hit['unit']}")
            notes_hi.append(f"{say.item_hi(hit['item_id'])} {say.num_hi(hit['qty'])} "
                            f"{say.unit_hi(hit['unit'])}")
        else:
            label = (new_item or {}).get("spoken") or pl.get("phrase") or "Yeh item"
            if removing_this:
                return [Reply(f"{label} is order mein hai hi nahi.",
                              "यह चीज़ इस ऑर्डर में है ही नहीं।", line="owner", to=phone)]
            if new_item is None:
                return [Reply(f"'{pl.get('phrase')}' is order mein nahi hai. Poora naam boliye, "
                              "jaise 'Maggi single 5 peti'.", "यह चीज़ इस ऑर्डर में नहीं है। "
                              "पूरा नाम बोलिए।", line="owner", to=phone)]
            if fs.get(new_item["family"]) != po["supplier_id"]:
                other = fs.get(new_item["family"])
                where = f", wo {supplier_name(other)} se aata hai" if other else ""
                return [Reply(f"{new_item['spoken']} is order mein nahi hai{where}. "
                              f"{supplier_name(po['supplier_id'])} ke order mein nahi jodunga.",
                              "यह चीज़ इस सप्लायर की नहीं है, इस ऑर्डर में नहीं जोड़ूंगा।",
                              line="owner", to=phone)]
            _add_line(po["id"], new_item, pl["qty"], pl.get("unit"), len(ls) + 1)
            ls = po_lines(po["id"])
            notes_ro.append(f"{new_item['spoken']} joda (pehle order mein nahi tha)")
            notes_hi.append(f"{say.item_hi(new_item['id'])} जोड़ा")
    if not po_lines(po["id"]):
        db.run("UPDATE po SET state = 'cancelled' WHERE id = ?", po["id"])
        state.done(phone)
        return [Reply("Order mein kuch nahi bacha, isliye cancel kar diya.",
                      "ऑर्डर में कुछ नहीं बचा, इसलिए कैंसल कर दिया।", line="owner", to=phone)]
    po = recalc(po["id"])
    return [readback(po, phone, "Theek hai: " + ", ".join(notes_ro) + ".",
                     "ठीक है: " + ", ".join(notes_hi) + "।")]


# ---------- yes / cancel ----------

def _next(phone: str) -> list:
    d = drafts()
    return [readback(d[0], phone, "Agla:", "अगला:")] if d else []


def cancel(po_id: int, phone: str) -> list:
    cur = db.conn().execute("UPDATE po SET state = 'cancelled' WHERE id = ? AND "
                            "state = 'draft'", (po_id,))
    state.done(phone)
    if cur.rowcount == 0:
        return [stale(po_id, phone)]
    return [Reply("PO cancel kar diya, supplier ko kuch nahi gaya.",
                  "ऑर्डर कैंसल कर दिया, सप्लायर को कुछ नहीं गया।", line="owner", to=phone)] \
        + _next(phone)


def stale(po_id: int, phone: str) -> Reply:
    po = get(po_id)
    st = po["state"] if po else None
    ro = {"open": "Yeh order pehle hi bhej diya tha.", "partial": "Yeh order pehle hi bhej diya tha.",
          "closed": "Yeh order poora aa chuka hai.",
          "cancelled": "Yeh order cancel ho chuka hai."}.get(st, "Yeh purana sawaal tha.")
    return Reply(ro, "यह पुराना सवाल था, कुछ नहीं बदला।", line="owner", to=phone)


async def send(po_id: int, phone: str) -> list:
    """Only after the owner's yes. Idempotent: a second yes changes nothing."""
    from ..channels import whatsapp
    from ..tally import xml
    po = get(po_id)
    if not po or po["state"] != "draft":
        state.done(phone)
        return [stale(po_id, phone)]
    po = recalc(po_id)
    png, pdf = docs.render_po(po_id)
    cur = db.conn().execute("UPDATE po SET state = 'open', sent_at = ?, png = ?, pdf = ? "
                            "WHERE id = ? AND state = 'draft'", (db.now(), png, pdf, po_id))
    if cur.rowcount == 0:
        return [stale(po_id, phone)]
    state.done(phone)
    name = supplier_name(po["supplier_id"])
    to = supplier_phone(po["supplier_id"])
    sent = False
    if to and whatsapp.enabled():
        try:
            sent = await whatsapp.send_document(
                to, pdf, f"Purchase Order {po['ref']} from {data.COMPANY['name']}",
                filename=f"{po['ref']}.pdf")
        except Exception:
            sent = False
    db.run("UPDATE po SET sent_via = ? WHERE id = ?", "whatsapp" if sent else "owner", po_id)
    cat = catalog.by_id()
    tl = [{"item_name": cat[l["item_id"]]["tally_name"],
           "unit_tally": cat[l["item_id"]]["base_unit"], "base_qty": l["base_qty"],
           "rate": round(l["amount"] / l["base_qty"], 2) if l["base_qty"] else l["rate"],
           "amount": round(l["amount"], 2), "gst_rate": l["gst_rate"]} for l in po_lines(po_id)]
    remote = f"OC-PO-{po['ref']}"
    x = xml.purchase_order(data.COMPANY["tally_company"], datetime.now().strftime("%Y%m%d"),
                           po["ref"], remote, supplier(po["supplier_id"])["tally_name"], tl,
                           f"Purchase order {po['ref']} by voice")
    res = await tallyops.post("po", po_id, remote, x)
    tally_ro = "Tally mein PO ban gaya." if res["ok"] else "Tally band hai, PO queue mein hai."
    if sent:
        ro = f"PO {po['ref']} {name} ko WhatsApp par bhej diya. {tally_ro}"
        hi = f"ऑर्डर {supplier_hi(po['supplier_id'])} को व्हाट्सऐप पर भेज दिया।"
    elif to and whatsapp.enabled():
        ro = (f"PO {po['ref']} ban gaya, par WhatsApp par {name} ko nahi gaya (Meta ne roka; "
              f"supplier ne 24 ghante mein message na kiya ho to aisa hota hai). Yeh PDF aap "
              f"khud bhej dijiye. {tally_ro}")
        hi = "ऑर्डर बन गया पर व्हाट्सऐप पर नहीं गया। यह पीडीएफ आप खुद भेज दीजिए।"
    elif to:
        ro = (f"PO {po['ref']} ban gaya. WhatsApp abhi band hai, isliye {name} ko yeh PDF "
              f"aap khud bhej dijiye. {tally_ro}")
        hi = "ऑर्डर बन गया। व्हाट्सऐप बंद है, यह पीडीएफ आप खुद भेज दीजिए।"
    else:
        ro = (f"PO {po['ref']} ban gaya. {name} ka WhatsApp number hamare paas nahi hai, "
              f"yeh PDF aap khud bhej dijiye. {tally_ro}")
        hi = "ऑर्डर बन गया। सप्लायर का नंबर नहीं है, यह पीडीएफ आप खुद भेज दीजिए।"
    db.event("po_sent", {"po": po["ref"], "via": "whatsapp" if sent else "owner"})
    return [Reply(ro, hi, line="owner", to=phone),
            Reply(f"{po['ref']}: {name}, kul lagbhag Rs {say.rupees(po['total'])}.",
                  image=png, document=pdf, line="owner", to=phone)] + _next(phone)


# ---------- the supplier's bill against the open PO ----------

def open_pos(sid: str) -> list:
    return db.q("SELECT * FROM po WHERE supplier_id = ? AND state IN ('open', 'partial') "
                "ORDER BY id", sid)


def compare(purchase_id: int) -> dict | None:
    """What differs between a purchase (still in review) and the supplier's
    open POs: short, extra, rate changes. None when no open PO."""
    from ..orders import owner
    p = db.one("SELECT * FROM purchase WHERE id = ?", purchase_id)
    pos = open_pos(p["supplier_id"]) if p else []
    if not pos:
        return None
    want = {}
    for po in pos:
        for l in po_lines(po["id"]):
            left = l["base_qty"] - l["received"]
            if left > 1e-9:
                w = want.setdefault(l["item_id"], {"base": 0, "rate": l["rate"]})
                w["base"] += left
    got = {}
    for l in owner.plines(purchase_id):
        if l["item_id"] and (l["base_qty"] or 0) > 0:
            g = got.setdefault(l["item_id"], {"base": 0, "amount": 0})
            g["base"] += l["base_qty"]
            g["amount"] += l["amount"] or 0
    short, extra, rate = [], [], []
    for iid, w in want.items():
        g = got.get(iid)
        if not g:
            short.append((iid, w["base"]))
        elif g["base"] < w["base"] - 1e-9:
            short.append((iid, w["base"] - g["base"]))
    for iid, g in got.items():
        w = want.get(iid)
        if not w:
            extra.append((iid, g["base"]))
            continue
        if g["base"] > w["base"] + 1e-9:
            extra.append((iid, g["base"] - w["base"]))
        r = g["amount"] / g["base"] if g["base"] else 0
        if w["rate"] and abs(r - w["rate"]) / w["rate"] > 0.02 and abs(r - w["rate"]) > 0.05:
            rate.append((iid, w["rate"], r))
    return {"pos": [po["ref"] for po in pos], "short": short, "extra": extra, "rate": rate}


def diff_reply(purchase_id: int, phone: str) -> Reply | None:
    p = db.one("SELECT * FROM purchase WHERE id = ?", purchase_id)
    if not p or not p["supplier_id"]:
        return None
    d = compare(purchase_id)
    name = supplier_name(p["supplier_id"])
    if d is None:
        if db.one("SELECT 1 x FROM po WHERE state IN ('open', 'partial') LIMIT 1"):
            return Reply(f"{name} ka koi khula PO nahi tha; yeh maal bina order ke aaya.",
                         f"{supplier_hi(p['supplier_id'])} का कोई खुला ऑर्डर नहीं था।", line="owner", to=phone,
                         purchase_id=purchase_id)
        return None
    cat = catalog.by_id()
    ro, hi = [], []
    for iid, q in d["short"]:
        ro.append(f"{cat[iid]['spoken']} {book.in_cases(cat[iid], q)} kam aaya")
        hi.append(f"{say.item_hi(iid)} कम आया")
    for iid, q in d["extra"]:
        ro.append(f"{cat[iid]['spoken']} {book.in_cases(cat[iid], q)} zyada aaya (PO mein nahi)")
        hi.append(f"{say.item_hi(iid)} ज़्यादा आया")
    for iid, old, new in d["rate"]:
        per, size = book.case_of(cat[iid])
        ro.append(f"{cat[iid]['spoken']} ka rate Rs {say.rupees(old * size)} se "
                  f"Rs {say.rupees(new * size)} {per} ho gaya")
        hi.append(f"{say.item_hi(iid)} का रेट बदल गया")
    refs = ", ".join(d["pos"])
    if not ro:
        return Reply(f"PO {refs} se mila liya: sab theek, jitna manga tha utna aaya.",
                     "ऑर्डर से मिला लिया, सब ठीक है।", line="owner", to=phone,
                     purchase_id=purchase_id)
    return Reply(f"PO {refs} se milaya. Farak: " + "; ".join(ro) + ".",
                 "ऑर्डर से मिलाया। फर्क: " + "। ".join(hi) + "।", line="owner", to=phone,
                 purchase_id=purchase_id)


def receive(purchase_id: int) -> list:
    """After the purchase is confirmed: count the goods against the open POs
    of that supplier, oldest first. A PO is partial until all of it came."""
    from ..orders import owner
    p = db.one("SELECT * FROM purchase WHERE id = ?", purchase_id)
    pos = open_pos(p["supplier_id"]) if p else []
    if not pos:
        return []
    got = {}
    for l in owner.plines(purchase_id):
        if l["item_id"] and (l["base_qty"] or 0) > 0:
            got[l["item_id"]] = got.get(l["item_id"], 0) + l["base_qty"]
    touched = []
    for po in pos:
        for l in po_lines(po["id"]):
            left = l["base_qty"] - l["received"]
            q = got.get(l["item_id"], 0)
            if left <= 1e-9 or q <= 1e-9:
                continue
            take = min(left, q)
            got[l["item_id"]] = q - take
            ex = db.one("SELECT id FROM po_receipt WHERE po_id = ? AND purchase_id = ? "
                        "AND item_id = ?", po["id"], purchase_id, l["item_id"])
            if ex:
                continue
            db.run("UPDATE po_line SET received = received + ? WHERE id = ?", take, l["id"])
            db.run("INSERT INTO po_receipt(po_id, purchase_id, item_id, base_qty, at) "
                   "VALUES(?,?,?,?,?)", po["id"], purchase_id, l["item_id"], take, db.now())
            if po["id"] not in touched:
                touched.append(po["id"])
    out = []
    cat = catalog.by_id()
    for po_id in touched:
        ls = po_lines(po_id)
        left = [(l["item_id"], l["base_qty"] - l["received"]) for l in ls
                if l["base_qty"] - l["received"] > 1e-9]
        po = get(po_id)
        if left:
            db.run("UPDATE po SET state = 'partial' WHERE id = ?", po_id)
            names = ", ".join(f"{cat[i]['spoken']} {book.in_cases(cat[i], q)}" for i, q in left[:4])
            out.append(Reply(f"PO {po['ref']} abhi poora nahi aaya. Baaki: {names}.",
                             "ऑर्डर अभी पूरा नहीं आया, कुछ बाकी है।"))
        else:
            db.run("UPDATE po SET state = 'closed' WHERE id = ?", po_id)
            out.append(Reply(f"PO {po['ref']} poora aa gaya, band kar diya.",
                             "ऑर्डर पूरा आ गया।"))
    return out


# ---------- the owner's words while a draft is open ----------

def is_yes(text: str) -> bool:
    return intent.is_yes(text) and not words.wants_remove(text)


def po_json(po_id: int) -> dict:
    po = get(po_id)
    cat = catalog.by_id()
    s = supplier(po["supplier_id"])
    return {"id": po["id"], "ref": po["ref"], "state": po["state"],
            "supplier": {"id": s["id"], "display": s["display"]} if s else None,
            "has_phone": bool(supplier_phone(po["supplier_id"])),
            "sent_via": po["sent_via"], "sent_at": po["sent_at"], "created_at": po["created_at"],
            "total": po["total"], "tally_status": po["tally_status"],
            "image_url": f"/media/uploads/{po['png']}" if po["png"] else None,
            "pdf_url": f"/media/uploads/{po['pdf']}" if po["pdf"] else None,
            "lines": [{"id": l["id"], "item_id": l["item_id"],
                       "item_name": cat[l["item_id"]]["tally_name"],
                       "spoken": cat[l["item_id"]]["spoken"], "qty": l["qty"], "unit": l["unit"],
                       "base_qty": l["base_qty"], "received": l["received"], "rate": l["rate"],
                       "amount": l["amount"]} for l in po_lines(po_id)]}
