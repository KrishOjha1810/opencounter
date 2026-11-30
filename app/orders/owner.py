"""The Owner line: what came in (voice or the supplier's bill photo), what
is left, what is running out, and approvals. Only allowlisted staff phones
reach this line."""
import json
from datetime import datetime

from .. import catalog, db
from ..nlu import answer, owner as nlu_owner
from ..seed import data
from ..speech import say
from ..stock import book
from . import service, state
from .reply import Reply

PENDING: dict = {}          # phone -> {"kind": "count", ...}

FAMILY_SUPPLIER = {"maggi": "ganesh", "parleg": "mahalaxmi",
                   "goodday": "mahalaxmi", "monaco": "mahalaxmi",
                   "coke": "coolcorp", "thumsup": "coolcorp",
                   "surf": "omsai", "wheel": "omsai", "vim": "omsai",
                   "rin": "omsai", "lux": "omsai", "lifebuoy": "omsai",
                   "clinicplus": "omsai"}

HELP = ("Aap bol sakte hain: 'Parle-G das wala 20 peti aayi', 'Maggi kitni "
        "bachi hai', 'kya khatam ho raha hai', 'Maggi 12 wala asal mein 4 peti "
        "hai', 'aaj ka hisaab'. Ya supplier ke bill ki photo bhejiye.")
HELP_HI = ("आप बोल सकते हैं: माल आया, स्टॉक कितना है, क्या खत्म हो रहा है, "
           "या सप्लायर के बिल की फोटो भेजिए।")


def staff(phone: str):
    return db.one("SELECT * FROM staff WHERE phone = ?", phone)


def open_purchase(phone: str):
    return db.one("SELECT * FROM purchase WHERE created_by = ? AND state = "
                  "'reviewing' ORDER BY id DESC LIMIT 1", phone)


def plines(pid: int) -> list:
    out = db.q("SELECT * FROM purchase_line WHERE purchase_id = ? ORDER BY pos",
               pid)
    for l in out:
        l["candidates"] = json.loads(l["candidates"] or "[]")
        l["options"] = json.loads(l["options"] or "null")
    return out


def save_pline(l: dict):
    db.run("UPDATE purchase_line SET item_id=?, qty=?, unit=?, base_qty=?, "
           "rate=?, gst_rate=?, amount=?, confidence=?, candidates=?, note=?, "
           "options=? WHERE id=?", l.get("item_id"), l.get("qty"), l.get("unit"),
           l.get("base_qty"), l.get("rate"), l.get("gst_rate"), l.get("amount"),
           l.get("confidence"), json.dumps(l.get("candidates", [])),
           l.get("note", ""), json.dumps(l.get("options")), l["id"])


def recalc(pid: int) -> dict:
    from ..tally.xml import totals
    ls = [l for l in plines(pid) if l["item_id"] and (l["base_qty"] or 0) > 0]
    total = totals([{"amount": round(l["amount"] or 0, 2),
                     "gst_rate": l["gst_rate"] or 0} for l in ls])["grand"] if ls else 0
    db.run("UPDATE purchase SET total = ? WHERE id = ?", total, pid)
    return db.one("SELECT * FROM purchase WHERE id = ?", pid)


# ---------- creating a purchase ----------

def _price_voice(l: dict, it: dict):
    word, per, _ = service._unit_for(it, l.get("unit"))
    qty = l.get("qty") or 1
    l["unit"], l["qty"] = word, qty
    l["base_qty"] = round(qty * per, 3)
    if l.get("rate") and l.get("rate_unit"):
        per_rate = it["units"].get(l["rate_unit"], per)
        l["rate"] = round(l["rate"] / per_rate, 4)
        l["note"] = ""
    elif l.get("rate"):
        l["rate"] = round(l["rate"] / per, 4)
        l["note"] = ""
    else:
        l["rate"] = round(it["rate"] * 0.92, 4)
        l["note"] = "rate nahi bola, andaaza"
    l["gst_rate"] = it["gst_rate"]
    l["amount"] = round(l["base_qty"] * l["rate"], 2)


def from_voice(phone: str, lines: list, text: str) -> dict:
    cat = catalog.by_id()
    fam = next((l.get("family") for l in lines if l.get("family")), None)
    sup = FAMILY_SUPPLIER.get(fam, data.SUPPLIERS[0][0])
    no = db.next_no("purchase")
    pid = db.run("INSERT INTO purchase(ref, supplier_id, source, state, "
                 "created_by, created_at) VALUES(?,?,?,?,?,?)",
                 f"PI-{datetime.now():%Y%m%d}-{no:04d}", sup, "voice",
                 "reviewing", phone, db.now())
    for k, pl in enumerate(lines):
        lid = db.run("INSERT INTO purchase_line(purchase_id, pos, raw_text) "
                     "VALUES(?,?,?)", pid, k, pl.get("phrase", ""))
        l = dict(pl, id=lid)
        cands = [c for c in pl.get("candidates", []) if c["item_id"] in cat]
        l["candidates"] = cands
        if not cands:
            l.update(item_id=None, confidence="ask", note="item nahi mila")
        elif cands[0]["score"] >= 85 and (len(cands) < 2 or
                                          cands[0]["score"] - cands[1]["score"] >= 10):
            l.update(item_id=cands[0]["item_id"], confidence="sure")
            _price_voice(l, cat[l["item_id"]])
        else:
            close = [c["item_id"] for c in cands
                     if cands[0]["score"] - c["score"] <= 10][:3]
            if len(close) == 1:
                l.update(item_id=close[0], confidence="check")
                _price_voice(l, cat[close[0]])
            else:
                l.update(item_id=None, confidence="ask",
                         options={"kind": "variant", "items": close})
        save_pline(l)
    db.event("purchase_created", {"source": "voice", "text": text},
             purchase_id=pid)
    return recalc(pid)


def from_photo(phone: str, image_name: str, image_path: str) -> dict:
    from ..ocr import match, pipeline
    res = pipeline.read_bill(image_path)
    sup = guess_supplier(res.get("supplier_name") or "", res.get("supplier_gstin"))
    aliases = {r["raw_norm"]: {"item_id": r["item_id"], "unit_word": r["unit_word"],
                               "base_qty_per_unit": r["base_qty"]}
               for r in db.q("SELECT * FROM supplier_alias WHERE supplier_id = ?",
                             sup)}
    rows = match.match_rows(res["rows"], sup, catalog.items(), aliases)
    no = db.next_no("purchase")
    pid = db.run("INSERT INTO purchase(ref, supplier_id, supplier_invoice_no, "
                 "invoice_date, source, image, state, printed_total, created_by, "
                 "created_at, ocr_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 f"PI-{datetime.now():%Y%m%d}-{no:04d}", sup,
                 res.get("invoice_no"), res.get("invoice_date"), "photo",
                 image_name, "reviewing", res.get("printed_total"), phone,
                 db.now(), res.get("ocr_ms"))
    cat = catalog.by_id()
    for k, r in enumerate(rows):
        iid = r.get("item_id")
        base = r.get("base_qty") or 0
        rate_base = (r["amount"] / base) if base else 0
        lid = db.run("INSERT INTO purchase_line(purchase_id, pos, raw_text, "
                     "unit_raw) VALUES(?,?,?,?)", pid, k, r.get("raw_text", ""),
                     r.get("unit"))
        l = {"id": lid, "item_id": iid, "qty": r.get("qty"),
             "unit": r.get("unit_word") or r.get("unit"), "base_qty": base,
             "rate": round(rate_base, 4),
             "gst_rate": r.get("gst_rate") if r.get("gst_rate") is not None
             else (cat[iid]["gst_rate"] if iid else 0),
             "amount": r.get("amount") or 0,
             "confidence": r.get("confidence", "ask"),
             "candidates": r.get("candidates", []),
             "note": "" if r.get("ok", True) else "qty x rate amount se nahi milta",
             "options": None}
        if l["confidence"] == "ask" and iid is None and len(l["candidates"]) >= 2:
            l["options"] = {"kind": "variant",
                            "items": [c["item_id"] for c in l["candidates"][:3]]}
        save_pline(l)
    db.event("purchase_created", {"source": "photo", "ocr_ms": res.get("ocr_ms"),
                                  "engine": res.get("engine")}, purchase_id=pid)
    return recalc(pid)


def guess_supplier(name: str, gstin: str | None = None) -> str:
    from rapidfuzz import fuzz
    if gstin:
        for sid, _, _, g in data.SUPPLIERS:
            if g and g.replace(" ", "").upper() == gstin.replace(" ", "").upper():
                return sid
    best, score = data.SUPPLIERS[0][0], 0
    for sid, tname, disp, _ in data.SUPPLIERS:
        s = max(fuzz.partial_ratio(name.lower(), tname.lower()),
                fuzz.partial_ratio(name.lower(), disp.lower()))
        if s > score:
            best, score = sid, s
    return best


# ---------- talking about a purchase ----------

def purchase_readback(p: dict, phone: str) -> list:
    cat = catalog.by_id()
    ls = plines(p["id"])
    sup = db.one("SELECT * FROM supplier WHERE id = ?", p["supplier_id"])
    ask = [l for l in ls if l["options"]]
    if ask:
        l = ask[0]
        db.run("UPDATE purchase SET pending_line = ? WHERE id = ?", l["id"], p["id"])
        items = [cat[i] for i in l["options"]["items"]]
        ro = (f"'{l['raw_text']}' kaunsa hai? " +
              ", ya ".join(it["spoken"] for it in items) + "?")
        hi = ("यह कौनसा है? " + ", या ".join(say.item_hi(it["id"]) for it in items) + "?")
        btns = [{"id": f"popt:{l['id']}:{k}", "label": it["spoken"]}
                for k, it in enumerate(items)]
        btns.append({"id": f"popt:{l['id']}:none", "label": "Ye hamara item nahi"})
        ro += " Ya ye hamara item nahi?"
        hi += " या यह हमारा आइटम नहीं?"
        state.ask(phone, "purchase_q", purchase_id=p["id"], line_id=l["id"])
        return [Reply(ro, hi, btns, purchase_id=p["id"], line="owner", to=phone)]
    good = [l for l in ls if l["item_id"]]
    unknown = [l for l in ls if not l["item_id"]]
    head_ro = (f"{sup['display'] if sup else 'Supplier'} ka bill padh liya: "
               if p["source"] == "photo" else "")
    head_hi = ("बिल पढ़ लिया। " if p["source"] == "photo" else "")
    parts_ro, parts_hi = [], []
    for l in good[:6]:
        it = cat[l["item_id"]]
        q_ro, q_hi = say.qty_pair(l["qty"] or 0, l["unit"])
        parts_ro.append(f"{q_ro} {it['spoken']}")
        parts_hi.append(f"{q_hi} {say.item_hi(it['id'])}")
    more = len(good) - 6
    ro = head_ro + ", ".join(parts_ro) + (f", aur {more} cheezein" if more > 0 else "")
    hi = head_hi + ", ".join(parts_hi) + (f", और {say.num_hi(more)} चीज़ें" if more > 0 else "")
    ro += f". Kul Rs {say.rupees(p['total'])}."
    hi += f"। कुल {say.money_hi(p['total'])} रुपये।"
    if p["source"] == "photo" and p.get("printed_total"):
        from ..tally.xml import totals
        every = totals([{"amount": l["amount"] or 0, "gst_rate": l["gst_rate"] or 0}
                        for l in ls])["grand"]
        if abs((p["printed_total"] or 0) - p["total"]) <= 2:
            ro += " Bill ka total mil gaya."
            hi += " बिल का टोटल मिल गया।"
        elif unknown and abs((p["printed_total"] or 0) - every) <= 2:
            ro += (f" Bill ka total Rs {say.rupees(p['printed_total'])} mil gaya; "
                   f"chhodi hui cheezon ke Rs {say.rupees(every - p['total'])} kam kiye.")
            hi += " बिल का टोटल मिल गया, छोड़ी हुई चीज़ें कम कीं।"
        else:
            ro += f" Dhyan dein: bill par Rs {say.rupees(p['printed_total'])} likha hai."
            hi += f" ध्यान दें: बिल पर {say.num_hi(p['printed_total'])} लिखा है।"
    if unknown:
        names = ", ".join(l["raw_text"][:30] for l in unknown)
        ro += f" Ye hamari list mein nahi: {names}. Inhe chhod dunga."
        hi += f" {say.num_hi(len(unknown))} चीज़ें हमारी लिस्ट में नहीं हैं, इन्हें छोड़ दूंगा।"
    ro += " Stock chadha doon?"
    hi += " स्टॉक चढ़ा दूं?"
    state.ask(phone, "purchase", purchase_id=p["id"])
    btns = [{"id": f"pconfirm:{p['id']}", "label": "Haan, chadha do"},
            {"id": f"pcancel:{p['id']}", "label": "Cancel"}]
    return [Reply(ro, hi, btns, purchase_id=p["id"], line="owner", to=phone)]


async def confirm_purchase(pid: int, phone: str) -> list:
    from ..tally import client, xml
    p = recalc(pid)
    if p["state"] != "reviewing":
        return []
    if any(l["options"] for l in plines(pid)):
        return [Reply("Pehle upar wale sawaal ka jawab dijiye.",
                      "पहले ऊपर वाले सवाल का जवाब दीजिए।")]
    if not [l for l in plines(pid) if l["item_id"]]:
        return [Reply("Is bill mein hamara koi item nahi mila, kuch nahi chadhaya.",
                      "इस बिल में हमारा कोई आइटम नहीं मिला।")]
    cat = catalog.by_id()
    ls = [l for l in plines(pid) if l["item_id"] and (l["base_qty"] or 0) > 0]
    for l in ls:
        book.move(l["item_id"], l["base_qty"], "purchase", "purchase", pid, phone)
        if p["source"] == "photo" and l.get("raw_text"):
            learn_alias(p["supplier_id"], l)
    db.run("UPDATE purchase SET state = 'confirmed', confirmed_at = ?, "
           "tally_status = 'queued', pending_line = NULL WHERE id = ?",
           db.now(), pid)
    sup = db.one("SELECT * FROM supplier WHERE id = ?", p["supplier_id"])
    tl = [{"item_name": cat[l["item_id"]]["tally_name"],
           "unit_tally": cat[l["item_id"]]["base_unit"],
           "base_qty": l["base_qty"], "rate": round(l["amount"] / l["base_qty"], 2),
           "amount": round(l["amount"], 2),
           "gst_rate": l["gst_rate"] or 0} for l in ls]
    remote = f"OC-PUR-{p['ref']}"
    xm = xml.purchase(data.COMPANY["tally_company"],
                      datetime.now().strftime("%Y%m%d"), p["ref"], remote,
                      sup["tally_name"], p.get("supplier_invoice_no") or p["ref"],
                      (p.get("invoice_date") or "").replace("-", "") or None,
                      tl, f"Stock in by {p['source']} {p['ref']}")
    ob = client.enqueue("purchase", pid, remote, xm)
    res = await client.deliver(ob)
    db.run("UPDATE purchase SET tally_status = ?, tally_voucher = ?, "
           "tally_error = ? WHERE id = ?", res["status"],
           str(res.get("voucher_no") or ""), res.get("error", ""), pid)
    n = len(ls)
    state.done(phone)
    from ..ops import routes as ops_routes   # expiry batches, open PO received
    extra = ops_routes.after_purchase_confirmed(pid)
    word_ro, word_hi = ("cheez", "चीज़") if n == 1 else ("cheezein", "चीज़ें")
    return [Reply(f"Stock chadha diya: {n} {word_ro}. Tally mein purchase "
                  f"{'ban gayi' if res['ok'] else 'queue mein hai'}.",
                  f"स्टॉक चढ़ा दिया, {say.num_hi(n)} {word_hi}।",
                  purchase_id=pid, line="owner", to=phone)] + extra


def learn_alias(supplier_id: str, l: dict):
    from ..ocr import match
    if (l.get("unit_raw") or "").upper() in ("PCS", "NOS", "PC", "PIECE"):
        return
    key = match.raw_norm(l["raw_text"])
    per = (l["base_qty"] / l["qty"]) if l.get("qty") else 1
    if per <= 1:
        return
    db.run("INSERT INTO supplier_alias(supplier_id, raw_norm, item_id, unit_word, "
           "base_qty, hits, last_used) VALUES(?,?,?,?,?,1,?) ON CONFLICT"
           "(supplier_id, raw_norm) DO UPDATE SET item_id = excluded.item_id, "
           "unit_word = excluded.unit_word, base_qty = excluded.base_qty, "
           "hits = hits + 1, last_used = excluded.last_used", supplier_id, key,
           l["item_id"], l["unit"], per, db.now())


# ---------- answers for the owner ----------

def stock_answer(lines: list) -> Reply:
    cat = catalog.by_id()
    fams = []
    for l in lines:
        f = l.get("family")
        if not f and l.get("candidates"):
            f = cat.get(l["candidates"][0]["item_id"], {}).get("family")
        if f and f not in fams:
            fams.append(f)
    if not fams:
        return Reply("Kaunse item ka stock? Jaise 'Maggi kitni bachi hai'.",
                     "किस चीज़ का स्टॉक? जैसे मैगी कितनी बची है।", line="owner")
    ro, hi = [], []
    for f in fams:
        for it in [i for i in catalog.items() if i["family"] == f]:
            r = book.row(it)
            av = max(r["available"], 0)
            res = f" ({book.in_cases(it, r['reserved'])} order mein)" if r["reserved"] else ""
            if av <= 0:
                ro.append(f"{it['spoken']}: khatam")
                hi.append(f"{say.item_hi(it['id'])} खत्म")
            else:
                ro.append(f"{it['spoken']}: {book.in_cases(it, av)}{res}")
                hi.append(f"{say.item_hi(it['id'])} {service._hi_cases(it, av)}")
    return Reply("; ".join(ro) + ".", "। ".join(hi) + "।", line="owner")


def low_answer() -> Reply:
    low = book.low_items()
    if not low:
        return Reply("Abhi kuch khatam nahi ho raha.", "अभी कुछ खत्म नहीं हो रहा।",
                     line="owner")
    low.sort(key=lambda r: r["available"] / max(r["avg_daily"], 0.01))
    ro = [f"{r['spoken']} ({r['suggest_cases']} {r['case_unit']})" for r in low[:6]]
    hi = [f"{say.item_hi(r['item_id'])} {say.num_hi(r['suggest_cases'])} "
          f"{say.unit_hi(r['case_unit'])}" for r in low[:6]]
    more = f" aur {len(low) - 6} aur." if len(low) > 6 else "."
    return Reply("Mangwana hai: " + ", ".join(ro) + more,
                 "मंगवाना है: " + ", ".join(hi) + "।", line="owner")


def summary_answer() -> Reply:
    today = datetime.now().strftime("%Y-%m-%d")
    rows = db.q("SELECT state, COUNT(*) n, COALESCE(SUM(total),0) v FROM orders "
                "WHERE created_at >= ? AND ref NOT LIKE 'OC-SEED%' GROUP BY state",
                today)
    by = {r["state"]: r for r in rows}
    n = sum(r["n"] for r in rows)
    billed = by.get("billed", {"n": 0, "v": 0})
    att = by.get("needs_attention", {"n": 0})["n"]
    low = len(book.low_items())
    ro = (f"Aaj {n} order aaye, {billed['n']} ka bill bana, kul Rs "
          f"{say.rupees(billed['v'])}." + (f" {att} aapke dekhne ko." if att else "")
          + f" {low} item kam hain.")
    hi = (f"आज {say.num_hi(n)} ऑर्डर आए, {say.num_hi(billed['n'])} का बिल बना, कुल "
          f"{say.money_hi(billed['v'])} रुपये। {say.num_hi(att)} आपके देखने को। "
          f"{say.num_hi(low)} चीज़ें कम हैं।")
    return Reply(ro, hi, line="owner")


# ---------- entry point ----------

async def on_message(phone: str, text: str = "", button: str | None = None,
                     image: tuple | None = None) -> list:
    who = staff(phone)
    if not who:
        return [Reply("Yeh line sirf dukaan ke staff ke liye hai.",
                      "यह लाइन सिर्फ दुकान के स्टाफ के लिए है।", line="owner",
                      to=phone)]
    out = await _handle(phone, text or "", button, image)
    for r in out:
        if r.to in (None, phone):        # replies to this staff member
            r.line, r.to = "owner", phone
    return out


async def _bill_and_tell(order_id: int, phone: str) -> list:
    out = await service.bill(order_id, phone)
    state.done(phone)
    if any(r.to not in (None, phone) for r in out):   # the retailer was told
        o = db.one("SELECT ref, bill_no FROM orders WHERE id = ?", order_id)
        out.insert(0, Reply(f"Bill bana diya (number {o['bill_no']}), dukaan ko bata diya.",
                            "बिल बना दिया, दुकान को बता दिया।"))
    return out


async def _udhaar(phone, text, button):
    """Udhaar list, payments and reminders (app/orders/udhaar.py)."""
    from . import udhaar
    return await udhaar.owner(phone, text, button)


async def _handle(phone, text, button, image) -> list:
    if not image:
        money_talk = await _udhaar(phone, text, button)
        if money_talk is not None:
            return money_talk
    from ..ops import routes as ops_routes   # POs, dispatch, returns, expiry
    hooked = await ops_routes.owner(phone, text, button, image)
    if hooked is not None:
        return hooked
    if button:
        kind, _, rest = button.partition(":")
        try:
            out = await _owner_button(phone, kind, rest)
        except ValueError:
            out = None                  # a malformed id counts as an old one
        if out is not None:
            return out
        if kind in ("bill", "hold", "pconfirm", "pcancel", "popt"):
            return [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।")]
    if image:
        name, path = image
        p = from_photo(phone, name, path)
        return ops_routes.after_purchase_created(p, purchase_readback(p, phone), phone)

    from . import vocab
    words = vocab.owner_command(text)      # "Gupta ka bada wala bhool jao"
    if words is not None:
        return words

    asked = state.last(phone)
    p = open_purchase(phone)
    if asked.get("kind") == "purchase_q" and p and p.get("pending_line"):
        l = next((x for x in plines(p["id"]) if x["id"] == p["pending_line"]), None)
        if l and l["options"]:
            low = text.lower()
            if any(w in low for w in ("koi nahi", "hamara nahi", "nahi hai hamara",
                                      "list mein nahi", "chhod do", "chhodo")):
                return _pick_purchase(phone, l["id"], None)
            cat = catalog.by_id()
            opts = [{"item_id": i, "spoken": cat[i]["spoken"], "mrp": cat[i]["mrp"],
                     "aliases": cat[i]["aliases"], "mrp_batch": cat[i]["mrp_batch"],
                     "last": False} for i in l["options"]["items"]]
            k = answer.pick_option(text, opts)
            if k is not None:
                return _pick_purchase(phone, l["id"], k)

    parsed = nlu_owner.parse_owner(text, catalog.items())
    it_ = parsed.get("intent")
    if it_ in ("yes", "approve"):
        kind = asked.get("kind")
        if it_ == "approve" or kind == "bill":
            oid = asked.get("order_id") if kind == "bill" else None
            # "Gupta ka order bana do": only Gupta's order, never another shop's
            from .udhaar import find_parties
            named = [x["id"] for x in find_parties(text)]
            if oid is not None and named:
                o_ = db.one("SELECT party_id FROM orders WHERE id = ?", oid)
                if not o_ or o_["party_id"] not in named:
                    oid = None
            if oid is None:
                att = db.q("SELECT id, party_id FROM orders WHERE state = "
                           "'needs_attention' ORDER BY id DESC LIMIT 4")
                if named:
                    att = [a for a in att if a["party_id"] in named]
                    if not att:
                        p_ = db.one("SELECT display FROM party WHERE id = ?", named[0])
                        return [Reply(f"{p_['display']} ka koi order ruka hua nahi hai.",
                                      "उनका कोई ऑर्डर रुका हुआ नहीं है।")]
                if len(att) > 1:
                    return _which_order(att)       # never guess which bill
                oid = att[0]["id"] if att else None
            if oid:
                return await _bill_and_tell(oid, phone)
            return [Reply("Koi order ruka hua nahi hai.", "कोई ऑर्डर रुका हुआ नहीं है।")]
        if kind == "count" or PENDING.get(phone, {}).get("kind") == "count":
            return _apply_count(phone)
        if kind == "purchase_q":
            return [Reply("Pehle bataiye ye kaunsa item hai, ya 'ye hamara item nahi'.",
                          "पहले बताइए यह कौनसा आइटम है।")]
        if kind == "purchase" and p:
            return await confirm_purchase(p["id"], phone)
        return [Reply("Kis cheez ke liye haan? " + HELP, HELP_HI)]
    if it_ in ("no", "cancel"):
        if asked.get("kind") in ("purchase", "purchase_q") and p:
            db.run("UPDATE purchase SET state = 'cancelled' WHERE id = ?", p["id"])
            state.done(phone)
            return [Reply("Cancel kar diya.", "कैंसल कर दिया।")]
        PENDING.pop(phone, None)
        state.done(phone)
        return [Reply("Theek hai.", "ठीक है।")]
    if it_ == "stock_in" and parsed.get("lines"):
        p = from_voice(phone, parsed["lines"], text)
        return ops_routes.after_purchase_created(p, purchase_readback(p, phone), phone)
    if it_ == "stock_query":
        return [stock_answer(parsed.get("lines", []))]
    if it_ == "count" and parsed.get("lines"):
        return _ask_count(phone, parsed["lines"][0])
    if it_ == "low_stock":
        return [low_answer()]
    if it_ == "summary":
        return [summary_answer()]
    return [Reply("Samajh nahi aaya. " + HELP, "समझ नहीं आया। " + HELP_HI)]


def _which_order(rows: list) -> list:
    """Several orders wait for the owner: 'haan bana do' must say which."""
    btns, names = [], []
    for r in rows[:3]:
        o = db.one("SELECT o.id, o.ref, o.total, p.display FROM orders o JOIN "
                   "party p ON p.id = o.party_id WHERE o.id = ?", r["id"])
        names.append(f"{o['display']} (Rs {say.rupees(o['total'])})")
        btns.append({"id": f"bill:{o['id']}", "label": o["display"]})
    return [Reply(f"{len(rows) if len(rows) < 4 else 'Kai'} order ruke hain: "
                  + ", ".join(names) + ". Kiska bill banaun?",
                  "कई ऑर्डर रुके हैं। किसका बिल बनाऊं?", btns)]


async def _owner_button(phone: str, kind: str, rest: str):
    """The Owner line's own buttons; None when it is not one of them."""
    if kind == "bill":
        return await _bill_and_tell(int(rest), phone)
    if kind == "hold":
        state.done(phone)
        db.event("held", {"by": phone}, order_id=int(rest))
        return [Reply("Theek hai, order ruka hua hai. Desk par 'Bill banao' se "
                      "baad mein bana sakte hain.", "ठीक है, ऑर्डर रुका हुआ है।")]
    if kind == "pconfirm":
        return await confirm_purchase(int(rest), phone)
    if kind == "pcancel":
        db.run("UPDATE purchase SET state = 'cancelled' WHERE id = ? AND "
               "state = 'reviewing'", int(rest))
        state.done(phone)
        return [Reply("Cancel kar diya.", "कैंसल कर दिया।")]
    if kind == "popt":
        lid, k = rest.split(":")
        open_ = db.one("SELECT p.state FROM purchase_line l JOIN purchase p ON "
                       "p.id = l.purchase_id WHERE l.id = ?", int(lid))
        if not open_ or open_["state"] not in ("reviewing", "draft"):
            return None
        return _pick_purchase(phone, int(lid), None if k == "none" else int(k))
    if kind == "count_yes":
        return _apply_count(phone)
    if kind == "count_no":
        PENDING.pop(phone, None)
        state.done(phone)
        return [Reply("Theek hai, book jaisi thi waisi hai.", "ठीक है।")]
    return None


def _pick_purchase(phone: str, lid: int, k) -> list:
    cat = catalog.by_id()
    l = db.one("SELECT * FROM purchase_line WHERE id = ?", lid)
    l["options"] = json.loads(l["options"] or "null")
    l["candidates"] = json.loads(l["candidates"] or "[]")
    if l["options"] and k is None:          # not one of our items: set aside
        p = db.one("SELECT * FROM purchase WHERE id = ?", l["purchase_id"])
        l.update(item_id=None, options=None, confidence="ask",
                 note="hamara item nahi, chhod diya")
        save_pline(l)
        db.run("UPDATE purchase SET pending_line = NULL WHERE id = ?", p["id"])
        return purchase_readback(recalc(p["id"]), phone)
    if not l["options"] or not (0 <= k < len(l["options"]["items"])):
        return [Reply("Samajh nahi aaya.", "समझ नहीं आया।")]
    iid = l["options"]["items"][k]
    it = cat[iid]
    p = db.one("SELECT * FROM purchase WHERE id = ?", l["purchase_id"])
    l["item_id"], l["confidence"], l["options"] = iid, "sure", None
    if p["source"] == "voice":
        _price_voice(l, it)
    else:
        unit = "peti" if "peti" in it["units"] else next(iter(it["units"]))
        if (l.get("unit_raw") or "").upper() in ("PCS", "NOS", "PC"):
            unit = "packet" if "packet" in it["units"] else unit
        per = it["units"].get(unit, 1)
        l["unit"], l["base_qty"] = unit, round((l["qty"] or 0) * per, 3)
        l["rate"] = round(l["amount"] / l["base_qty"], 4) if l["base_qty"] else 0
        l["gst_rate"] = l["gst_rate"] if l["gst_rate"] is not None else it["gst_rate"]
    save_pline(l)
    db.run("UPDATE purchase SET pending_line = NULL WHERE id = ?", p["id"])
    return purchase_readback(recalc(p["id"]), phone)


def _ask_count(phone: str, l: dict) -> list:
    cat = catalog.by_id()
    cands = l.get("candidates") or []
    if not cands:
        return [Reply("Kaunsa item gina? Jaise 'Maggi 12 wala asal mein 4 peti hai'.",
                      "कौनसा आइटम गिना?")]
    it = cat[cands[0]["item_id"]]
    word, per, _ = service._unit_for(it, l.get("unit"))
    counted = (l.get("qty") or 0) * per
    oh = book.on_hand(it["id"])
    diff = counted - oh
    PENDING[phone] = {"kind": "count", "item_id": it["id"], "diff": diff,
                      "counted": counted}
    state.ask(phone, "count", item_id=it["id"])
    if abs(diff) < 1e-9:
        PENDING.pop(phone, None)
        return [Reply(f"{it['spoken']}: book mein bhi {book.in_cases(it, oh)} hai. "
                      "Sab theek.", "बुक में भी उतना ही है। सब ठीक।")]
    word_ro = "kam" if diff < 0 else "zyada"
    word_hi = "कम" if diff < 0 else "ज़्यादा"
    return [Reply(f"{it['spoken']}: book mein {book.in_cases(it, oh)} tha, aapne "
                  f"{book.in_cases(it, counted)} gina. {book.in_cases(it, abs(diff))} "
                  f"{word_ro}. Theek kar doon?",
                  f"{say.item_hi(it['id'])}: बुक में {service._hi_cases(it, oh)} था, "
                  f"गिनती में {service._hi_cases(it, counted)}। {service._hi_cases(it, abs(diff))} "
                  f"{word_hi}। ठीक कर दूं?",
                  [{"id": "count_yes", "label": "Haan, theek karo"},
                   {"id": "count_no", "label": "Nahi"}])]


def _apply_count(phone: str) -> list:
    pc = PENDING.pop(phone, None)
    state.done(phone)
    if not pc:
        return [Reply("Koi ginti baaki nahi.", "कोई गिनती बाकी नहीं।")]
    book.move(pc["item_id"], pc["diff"], "adjust", "count", None, phone)
    it = catalog.by_id()[pc["item_id"]]
    return [Reply(f"Theek kar diya. {it['spoken']} ab {book.in_cases(it, book.on_hand(it['id']))}.",
                  "ठीक कर दिया।")]
