"""Where the owner's operations meet the two lines.

owner(...)    is called first by app/orders/owner.py; retailer(...) first by
app/orders/service.py. Each returns replies when the message is about
purchase orders, dispatch, returns or expiry, else None and the line goes
on exactly as before. after_purchase_created / after_purchase_confirmed are
called around the existing stock-in flow (PO check, expiry batches)."""
from .. import catalog
from ..nlu import intent, parse
from ..orders import state
from ..orders.reply import Reply
from . import dispatch, expiry, po, returns, words

OWNER_BUTTONS = {"po_yes", "po_edit", "po_cancel", "disp", "disp_all", "deliv",
                 "deliv_all", "rok", "rno"}


async def owner(phone: str, text: str, button: str | None, image) -> list | None:
    if button:
        kind, _, rest = button.partition(":")
        if kind not in OWNER_BUTTONS:
            return None
        return await _owner_button(phone, kind, rest)
    if image or not (text or "").strip():
        return None
    from ..nlu import owner as nlu_owner
    from ..orders import owner as core
    asked = state.last(phone)
    k = asked.get("kind")

    # answers to a question this module asked
    if k == "po":
        d = po.get(asked.get("po_id") or 0)
        if d and d["state"] == "draft":
            if words.wants_po(text) and not parse.parse_order(text, catalog.items()):
                return [po.readback(d, phone, "Yeh order pehle se taiyar hai.",
                                    "यह ऑर्डर पहले से तैयार है।")]
            if intent.is_cancel(text):
                return po.cancel(d["id"], phone)
            if po.is_yes(text):
                return await po.send(d["id"], phone)
            if intent.is_no(text):
                return [Reply("Kya badalna hai? Jaise 'Maggi single 5 peti kar do' ya 'Maggi "
                              "special hata do'. Ya 'cancel' boliye.",
                              "क्या बदलना है? या कैंसल बोलिए।")]
            core_intent = nlu_owner.parse_owner(text, catalog.items())["intent"]
            if core_intent in ("other", "approve", "yes", "no", "cancel"):
                r = po.edit(d, phone, text)
                if r is not None:
                    return r
    if k == "return" and not _new_request(text):
        dec = returns.owner_reply(phone, asked, text)
        if dec and not _money_ok(phone):
            return _not_owner()
        if dec and dec[0] == "approve":
            return await returns.approve(asked["return_id"], dec[1], phone)
        if dec and dec[0] == "reject":
            return returns.reject(asked["return_id"], phone)
    if k == "expiry_q":
        r = await _expiry_answer(phone, asked, text)
        if r is not None:
            return r
    if k == "dispatch_pick":
        r = await dispatch.answer_pick(phone, asked, text)
        if r is not None:
            return r

    # new requests
    if words.wants_expiry_list(text):
        return [expiry.answer()]
    rest, clause = words.split_expiry(text)
    if clause:
        got = words.parse_expiry(clause)
        parsed = nlu_owner.parse_owner(rest, catalog.items()) if rest else {"intent": "other"}
        if parsed["intent"] == "stock_in" and parsed.get("lines"):
            p = core.from_voice(phone, parsed["lines"], text)
            diff = po.diff_reply(p["id"], phone)
            out = [diff] if diff else []
            if got and got["kind"] == "date":
                return out + expiry.attach(phone, p["id"], rest, got)
            return out + core.purchase_readback(p, phone) + [expiry.ask_vague(phone, p["id"])]
        p = core.open_purchase(phone)
        if p:
            return expiry.attach(phone, p["id"], rest or text, got)
        return [Reply("Kis maal ki expiry? Pehle 'maal aaya' boliye ya bill ki photo bhejiye, "
                      "phir expiry boliye.", "किस माल की एक्सपायरी? पहले माल आया बोलिए।")]
    if words.wants_packing(text):
        return dispatch.packing_replies(phone)
    if words.wants_delivered(text) and dispatch.names_said(text):
        return await dispatch.owner_says(phone, text, delivered=True)
    if words.wants_dispatch(text) and not (po.suppliers_named(text)
                                           and not dispatch.names_said(text)):
        return await dispatch.owner_says(phone, text)
    if words.wants_po(text) and k != "bill" and not dispatch.parties_named(text):
        return po.start(phone, text)
    if words.wants_returns_list(text):
        return returns.pending_reply(phone)
    shops = dispatch.parties_named(text)
    if shops and words.wants_return(text):
        # "Sharma se 1 peti Surf return aaya": a shop's return, never a
        # supplier stock-in (that would book a purchase and skip the credit)
        from .. import db
        p = db.one("SELECT display FROM party WHERE id = ?", shops[0])
        return [Reply(f"{p['display']} ki wapsi: arzi dukaan ke number se aati hai (jaise "
                      "'Surf ki ek peti wapas'), phir aapke haan par stock, khata aur credit "
                      "note ek saath badalte hain. Isse maal aaya (purchase) nahi banaya.",
                      "दुकान की वापसी उनके नंबर से आती है। इसे माल आया नहीं माना।")]
    return None


def _money_ok(phone: str) -> bool:
    """A return credits the shop's khata: like a payment, only the owner
    (or the desk) decides it, not every staff phone."""
    from ..orders import udhaar
    return udhaar.is_owner(phone)


def _not_owner() -> list:
    return [Reply("Wapsi (paise ka faisla) sirf malik maan sakte hain.",
                  "वापसी का फ़ैसला सिर्फ मालिक कर सकते हैं।")]


def _new_request(text: str) -> bool:
    """'order bana do', 'Gupta ka maal nikal gaya', 'aaj kya pack karna hai':
    a new request, never a yes to the open question ("bana do" alone is)."""
    return (words.wants_po(text) or words.wants_dispatch(text) or
            words.wants_packing(text) or words.wants_delivered(text))


async def _owner_button(phone: str, kind: str, rest: str) -> list:
    try:
        if kind == "po_yes":
            return await po.send(int(rest), phone)
        if kind == "po_cancel":
            return po.cancel(int(rest), phone)
        if kind == "po_edit":
            d = po.get(int(rest))
            if not d or d["state"] != "draft":
                return [po.stale(int(rest), phone)]
            state.ask(phone, "po", po_id=d["id"])
            return [Reply("Kya badalna hai? Jaise 'Maggi single 5 peti kar do' ya 'Maggi "
                          "special hata do'.", "क्या बदलना है? बोल दीजिए।")]
        if kind in ("disp", "disp_all", "deliv", "deliv_all"):
            return await dispatch.button(phone, kind, rest)
        if kind in ("rok", "rno") and not _money_ok(phone):
            return _not_owner()
        if kind == "rok":
            rid, _, bucket = rest.partition(":")
            return await returns.approve(int(rid), bucket or "stock", phone)
        if kind == "rno":
            return returns.reject(int(rest), phone)
    except ValueError:
        pass
    return [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।")]


async def _expiry_answer(phone: str, asked: dict, text: str) -> list | None:
    from ..orders import owner as core
    pid = asked.get("purchase_id")
    p = core.open_purchase(phone)
    if not p or (pid and p["id"] != pid):
        state.done(phone)
        return None
    got = words.parse_expiry(text)
    if got is None and asked.get("date"):
        got = {"kind": "date", "date": asked["date"], "spoken": words.month_ro(asked["date"])}
        if expiry.lines_for(p["id"], text):
            return expiry.attach(phone, p["id"], text, got)
        return None
    if got is not None:
        return expiry.attach(phone, p["id"], text, got)
    if intent.is_yes(text):          # yes to the stock read-back, no expiry
        return await core.confirm_purchase(p["id"], phone)
    return None


async def retailer(pid: str, text: str, button: str | None, order) -> list | None:
    if button:
        if not button.startswith("ret:"):
            return None
        parts = button.split(":")
        r = returns.get(int(parts[1])) if len(parts) == 4 and parts[1].isdigit() else None
        if not r or r["party_id"] != pid:
            return [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।", to=pid)]
        return returns.pick(r, parts[2], parts[3])
    text = (text or "").strip()
    if not text:
        return None
    r = returns.asking(pid)
    if r:
        out = returns.answer_open(r, text)
        if out is not None:
            return out
    kind = words.wants_return(text)
    if kind:
        return returns.start(pid, text, kind)
    if words.wants_eta(text):
        named = [l for l in parse.parse_order(text, catalog.items()) if l.get("family")]
        if not named:
            return [dispatch.eta(pid)]
    return None


def after_purchase_created(p: dict, replies: list, phone: str) -> list:
    """A purchase just made from a photo or voice: note printed expiry
    dates, and say how it differs from the supplier's open PO."""
    out = list(replies)
    try:
        if p.get("source") == "photo":
            n = expiry.from_rows(p["id"])
            if n:
                out.append(Reply(f"Bill par {n} cheezon ki expiry likhi thi, wo bhi likh li.",
                                 "बिल पर लिखी एक्सपायरी भी लिख ली।", line="owner", to=phone))
        diff = po.diff_reply(p["id"], phone)
        if diff:
            out.insert(0, diff)
    except Exception:
        pass
    return out


def after_purchase_confirmed(purchase_id: int) -> list:
    """Stock went in: expiry batches, and the goods counted against open POs."""
    try:
        expiry.on_confirm(purchase_id)
        return po.receive(purchase_id)
    except Exception:
        import traceback
        traceback.print_exc()
        return []
