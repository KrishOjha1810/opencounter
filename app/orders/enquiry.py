"""Answers to enquiries on the Order line (rate, in stock, when it comes).

An enquiry never opens, changes or answers an order. A message that mixes
an enquiry with an order ("Maggi ka rate kya hai, aur 2 peti Surf bhejo")
gets the answer, and the order part goes on to the normal order flow.
"""
from .. import catalog, db
from ..nlu import enquiry as nlu_enq
from ..nlu.parse import parse_order
from ..speech import say
from ..stock import book
from .reply import Reply

MAX_ITEMS = 3
NOT_ITEMS = {"bill", "order", "maal", "mal", "maa", "saman", "samaan", "delivery", "gaadi",
             "gadi", "payment", "paisa", "paise", "parchi", "mera", "hamara",
             "humara", "apna", "aapka", "kahaan", "kahan", "kaha", "kidhar",
             "kyun", "kab"}
ORDER_VERBS = {"bhej", "bhejo", "bhejna", "bhejiye", "dena", "dijiye", "chahiye",
               "chaiye", "likh", "likho"}


def _orderish(text: str) -> bool:
    """An enquiry that also sounds like an order (a number, 'bhejo'): it is
    still only answered, and he is told how to order."""
    from ..nlu.normalise import norm
    from ..nlu.numbers import tag
    toks = tag(norm(text).split())
    return any(t.is_num for t in toks) or any(t.text in ORDER_VERBS for t in toks)


def split(pid: str, text: str, order: dict | None) -> tuple[list, str] | None:
    """(answers, order text left over), or None when there is no enquiry."""
    if not text or not nlu_enq.has_enquiry(text):
        return None
    cat_items = catalog.items()
    clauses = nlu_enq.split(text, cat_items)
    for c in clauses:
        # "order kab aayega", "bill aaya kya": not about an item; the order
        # flow (or delivery and payments) answers those
        if c["kind"] in ("stock", "arrive") and not c["names_item"] and \
                not [w for w in nlu_enq.unknown_words(c["item_text"])
                     if w not in NOT_ITEMS]:
            c["kind"] = None if not c["item_text"].strip() else "skip"
    asks = [c for c in clauses if c["kind"] in ("rate", "stock", "arrive")]
    if not asks:
        return None
    from .service import wants_bill
    if (nlu_enq.is_balance(text) or wants_bill(text)) and \
            not any(c["names_item"] for c in asks):
        return None                       # "hisaab kitna hai": the balance
    absorbed = any(c["kind"] == "absorbed" for c in clauses)
    rest = ", ".join(c["text"] for c in clauses if c["kind"] in (None, "skip"))
    out = []
    for c in asks:
        out += answer(pid, c, order)
    if (absorbed or any(_orderish(c["text"]) for c in asks)) and not rest:
        p = db.one("SELECT spoken FROM party WHERE id = ?", pid) or {}
        out.append(Reply("Order karna ho to poora boliye, jaise 'Maggi 12 wala "
                         "2 peti bhejo'.",
                         "ऑर्डर करना हो तो पूरा बोलिए, जैसे मैगी बारह वाला दो पेटी भेजो।",
                         to=pid))
    return out, rest


def items_for(item_text: str, order: dict | None) -> tuple[list, list]:
    """(item ids asked about, unknown words). With a variant question open,
    a bare "12 wala kitne ka hai" is about that family."""
    cat = catalog.by_id()
    lines = [l for l in parse_order(item_text, catalog.items())
             if l.get("family") and not l.get("remove")]
    if not lines and order and order.get("pending_line"):
        from . import service
        pl = next((l for l in service.lines_of(order["id"])
                   if l["id"] == order["pending_line"]), None)
        if pl and pl.get("family") and item_text.strip():
            lines = [l for l in parse_order(f"{pl['family']} {item_text}",
                                            catalog.items()) if l.get("family")]
    if not lines:
        return [], nlu_enq.unknown_words(item_text)
    ids = []
    for l in lines:
        cands = [c for c in l["candidates"] if c["item_id"] in cat]
        if not cands:
            continue
        top = cands[0]["score"]
        second = cands[1]["score"] if len(cands) > 1 else 0
        if top >= 85 and top - second >= 10:
            pick = [cands[0]["item_id"]]
        else:
            pick = [c["item_id"] for c in cands if top - c["score"] <= 10]
            # the whole family when only the brand was said
            fam = [i["id"] for i in catalog.items() if i["family"] == l["family"]]
            if len(pick) >= len(fam) - 1:
                pick = fam
        # in stock first, then by price, at most MAX_ITEMS
        pick.sort(key=lambda i: (book.available(i) <= 0, cat[i]["mrp"] or 0))
        for i in pick[:MAX_ITEMS]:
            if i not in ids:
                ids.append(i)
    return ids, []


def _rate_parts(it: dict) -> tuple[str, str]:
    with_gst = it["rate"] * (1 + (it["gst_rate"] or 0) / 100)
    cword, csize = book.case_of(it)
    from .schemes import _base_unit_word
    base = _base_unit_word(it)
    ro = f"MRP {it['mrp']:g}, rate {with_gst:.2f}/{base} GST ke saath"
    hi = f"एम आर पी {say.num_hi(int(round(it['mrp'])))}"
    if csize > 1:
        case_rate = with_gst * csize
        ro += f" ({cword} {say.rupees(case_rate)})"
        hi += (f", एक {say.unit_hi(cword)} {say.num_hi(int(round(case_rate)))} "
               "रुपये, जीएसटी के साथ")
    else:
        hi += f", {say.num_hi(int(round(with_gst)))} रुपये जीएसटी के साथ"
    return ro, hi


def _stock_parts(it: dict) -> tuple[str, str, bool]:
    from .service import _hi_cases
    av = max(book.available(it["id"]), 0)
    if av <= 0:
        return "abhi khatam", "अभी खत्म", False
    return (f"{book.in_cases(it, av)} stock mein",
            f"{_hi_cases(it, av)} स्टॉक में", True)


def answer(pid: str, clause: dict, order: dict | None) -> list:
    cat = catalog.by_id()
    p = db.one("SELECT * FROM party WHERE id = ?", pid)
    who_ro = f"{p['spoken']}, " if p else ""
    who_hi = f"{say.party_hi(pid, p['spoken'])}, " if p else ""
    ids, unknown = items_for(clause["item_text"], order)
    if not ids:
        if unknown:
            name = " ".join(unknown[:3])
            return [Reply(f"{who_ro}'{name}' hamare paas nahi milta.",
                          f"{who_hi}यह चीज़ हमारे पास नहीं मिलती।", to=pid)]
        what = {"rate": "rate", "stock": "stock", "arrive": "maal"}[clause["kind"]]
        return [Reply(f"Kis cheez ka {what}? Naam boliye, jaise 'Maggi ka rate'.",
                      "किस चीज़ का? नाम बोलिए, जैसे मैगी का रेट।", to=pid)]
    kind = clause["kind"]
    ro, hi, owner_ask = [], [], []
    for i in ids:
        it = cat[i]
        s_ro, s_hi, have = _stock_parts(it)
        if kind == "rate":
            r_ro, r_hi = _rate_parts(it)
            ro.append(f"{it['spoken']}: {r_ro}; {s_ro}")
            hi.append(f"{say.item_hi(i, it['spoken'])}, {r_hi}, {s_hi}")
        elif kind == "stock":
            ro.append(f"{it['spoken']}: {'haan, ' if have else ''}{s_ro}")
            hi.append(f"{say.item_hi(i, it['spoken'])} {'है, ' if have else ''}{s_hi}")
        else:
            if have:
                ro.append(f"{it['spoken']} abhi {s_ro} hai")
                hi.append(f"{say.item_hi(i, it['spoken'])} अभी {s_hi} है")
            else:
                ro.append(f"{it['spoken']} abhi khatam hai, kab aayega malik "
                          "batayenge")
                hi.append(f"{say.item_hi(i, it['spoken'])} अभी खत्म है, कब आएगा "
                          "मालिक बताएंगे")
                owner_ask.append(it)
    out = [Reply(who_ro + "; ".join(ro) + ".", who_hi + "। ".join(hi) + "।",
                 to=pid)]
    if owner_ask:
        owner = db.one("SELECT phone FROM staff WHERE role = 'owner' LIMIT 1")
        if owner and p:
            names = ", ".join(it["spoken"] for it in owner_ask)
            out.append(Reply(f"{p['display']} poochh rahe hain: {names} kab "
                             "aayega? (abhi khatam)",
                             f"{say.party_hi(pid, p['spoken'])} पूछ रहे हैं, माल "
                             "कब आएगा? अभी खत्म है।",
                             line="owner", to=owner["phone"]))
    db.event("enquiry", {"party": pid, "kind": kind, "items": ids,
                         "text": clause["text"]})
    return out
