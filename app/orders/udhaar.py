"""Udhaar (credit) and payments, on both lines.

Order line (the retailer):
  "mera kitna baaki hai": outstanding, credit room, last 3 bills/payments.
  "500 UPI kar diya": a CLAIM, never money received. It is stored as a
      pending payment, the retailer hears "malik se confirm karke bata
      denge", and the owner gets the claim with buttons.
Owner line:
  "kisse kitna lena hai", "sabse zyada udhaar kiska", "Gupta ka kitna baaki".
  "Gupta ne 3000 cash diye": read back, then an explicit yes.
  "sabko yaad dila do": dry-run list first, then an explicit yes.

The one rule: party.outstanding changes ONLY in confirm(), only on an
explicit yes from a staff member with role 'owner' (or the desk), only
once per payment (a guarded UPDATE), and the Tally Receipt goes through
the same idempotent outbox as every other voucher.
"""
import json
import re
import uuid
from datetime import date, datetime, timedelta

from .. import catalog, config, db
from ..nlu import intent, money, parse
from ..nlu.normalise import norm
from ..seed import data
from ..speech import say
from . import state
from .reply import Reply

DUP_MINUTES = 10           # same amount again inside this: ask, do not count twice
ASK_MINUTES = 30           # how long a "kitne bheje?" question stays open
OPEN_CLAIMS = ("pending", "need_amount", "dup_check")
OWNER_BUTTONS = ("pay_ok", "pay_no", "pay_alt", "remind_ok", "remind_no")

MODE_RO = {"cash": "cash", "upi": "UPI", "bank": "bank transfer",
           "cheque": "cheque"}
MODE_HI = {"cash": "नकद", "upi": "यूपीआई", "bank": "बैंक ट्रांसफर",
           "cheque": "चेक"}
MONTH_HI = ("जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर "
            "नवंबर दिसंबर").split()
GENERIC = {"kirana", "store", "stores", "general", "provision", "ji", "shop",
           "traders", "and", "the", "bhandar", "mart"}
YES_GOT = re.compile(r"\b(mil gaya|mil gaye|mil gayi|mila hai|mile hai|aa gaya|"
                     r"aa gaye|haan mila|haan mile)\b")
# "order bana do", "bill bana do": about something else, never a yes to money
OTHER_THING = re.compile(r"\b(order|ordar|bill|bil|po|maal|wapsi|wapas)\b")
NO_GOT = re.compile(r"\b(nahi mila|nahi mile|nahi aaya|nahi aaye|nahi aayi)\b")


# ---------- small helpers ----------

def _now() -> datetime:
    return datetime.now()


def party(pid: str):
    return db.one("SELECT * FROM party WHERE id = ?", pid)


def owner_phone():
    r = db.one("SELECT phone FROM staff WHERE role = 'owner' LIMIT 1")
    return r["phone"] if r else None


def is_owner(phone: str) -> bool:
    r = db.one("SELECT role FROM staff WHERE phone = ?", phone)
    return bool(r) and r["role"] == "owner"


def get(pay_id: int):
    r = db.one("SELECT * FROM payment WHERE id = ?", pay_id)
    if r:
        r["flags"] = json.loads(r["flags"] or "[]")
    return r


def rs(x: float) -> str:
    return "Rs " + say.rupees(abs(x or 0))


def owes(outstanding: float, owner: bool = False) -> tuple:
    """How a balance is said: positive is owed, negative is an advance
    ("aapka Rs X jama hai" to the retailer, "Rs X advance jama" to the owner)."""
    o = outstanding or 0
    if o > 0.5:
        return f"baaki {rs(o)}", f"बाकी {say.num_hi(round(o))} रुपये"
    if o < -0.5:
        if owner:
            return (f"{rs(o)} advance jama",
                    f"{say.num_hi(round(-o))} रुपये एडवांस जमा")
        return (f"aapka {rs(o)} jama hai",
                f"आपका {say.num_hi(round(-o))} रुपये जमा है")
    return "koi baaki nahi", "कोई बाकी नहीं"


def _done_if(phone: str, pay_id: int):
    """Forget the owner's open question only if it was about this payment,
    so tapping an old payment button never wipes a purchase question."""
    asked = state.last(phone)
    if asked.get("kind") in ("pay", "pay_amount") and asked.get("payment_id") == pay_id:
        state.done(phone)


def _day(at: str) -> tuple:
    try:
        d = datetime.fromisoformat(at).date()
    except (TypeError, ValueError):
        return "", ""
    if d == date.today():
        return "aaj", "आज"
    if d == date.today() - timedelta(days=1):
        return "kal", "कल"
    return d.strftime("%d %b").lstrip("0"), f"{say.num_hi(d.day)} {MONTH_HI[d.month - 1]}"


def names_item(text: str) -> bool:
    """A message that names a catalogue item is an order, never money talk."""
    return any(l.get("family") for l in parse.parse_order(text, catalog.items()))


def find_parties(text: str) -> list:
    """Parties named in the text ("Gupta", "Jai Ambe", "Sharma ji")."""
    words = norm(text).split()
    joined = " " + " ".join(words) + " "
    hits = []
    for p in db.q("SELECT * FROM party ORDER BY id"):
        keys = {p["id"].lower()}
        for name in (p["display"], p["spoken"], p["tally_name"]):
            ws = [w for w in norm(name).split() if w not in GENERIC]
            if ws:
                keys.add(" ".join(ws))
                if len(ws[0]) >= 4:
                    keys.add(ws[0])
        if any(f" {k} " in joined for k in keys):
            hits.append(p)
    return hits


# ---------- the ledger ----------

def history(pid: str, n: int = 3) -> list:
    """Last n bills and confirmed payments, newest first."""
    bills = db.q("SELECT bill_no, total, billed_at AS at FROM orders WHERE "
                 "party_id = ? AND state = 'billed' AND ref NOT LIKE 'OC-SEED%' "
                 "AND billed_at IS NOT NULL ORDER BY billed_at DESC, id DESC "
                 "LIMIT ?", pid, n)
    pays = db.q("SELECT id, amount, mode, decided_at AS at FROM payment WHERE "
                "party_id = ? AND state = 'confirmed' ORDER BY decided_at DESC, "
                "id DESC LIMIT ?", pid, n)
    rows = ([dict(b, kind="bill") for b in bills] +
            [dict(x, kind="payment") for x in pays])
    rows.sort(key=lambda r: r["at"] or "", reverse=True)
    return rows[:n]


def _history_words(pid: str) -> tuple:
    ro, hi = [], []
    for r in history(pid):
        d_ro, d_hi = _day(r["at"])
        if r["kind"] == "bill":
            ro.append(f"bill {r['bill_no']} {rs(r['total'])} ({d_ro})")
            hi.append(f"{d_hi} बिल {say.num_hi(round(r['total']))} रुपये")
        else:
            ro.append(f"payment {rs(r['amount'])} mila ({d_ro})")
            hi.append(f"{d_hi} {say.num_hi(round(r['amount']))} रुपये मिले")
    return ro, hi


def pending_total(pid: str) -> float:
    r = db.one("SELECT COALESCE(SUM(amount), 0) AS s FROM payment WHERE "
               "party_id = ? AND state = 'pending' AND amount IS NOT NULL", pid)
    return r["s"] if r else 0


def balance_reply(p: dict, to: str | None = None, line: str = "order") -> Reply:
    """Outstanding, how much more he can take on credit, the last 3 entries."""
    o = p["outstanding"] or 0
    room = (p["credit_limit"] or 0) - o
    b_ro, b_hi = owes(o, owner=line == "owner")
    you_ro = "aapka " if o > 0.5 and line == "order" else ""
    you_hi = "आपका " if o > 0.5 and line == "order" else ""
    who_ro = p["spoken"] if line == "order" else p["display"]
    ro = f"{who_ro}, {you_ro}{b_ro} hai." if o > 0.5 else f"{who_ro}, {b_ro}."
    hi = (f"{say.party_hi(p['id'], p['spoken'])}, {you_hi}{b_hi} है।")
    if p["credit_limit"]:
        ro += (f" Limit {rs(p['credit_limit'])}, abhi {rs(max(room, 0))} ka maal "
               "aur udhaar par le sakte hain." if room > 0 else
               f" Limit {rs(p['credit_limit'])} poori ho gayi hai.")
        hi += (f" अभी {say.num_hi(round(max(room, 0)))} रुपये का माल और उधार पर "
               "ले सकते हैं।" if room > 0 else " उधार की लिमिट पूरी हो गई है।")
    h_ro, h_hi = _history_words(p["id"])
    if h_ro:
        ro += " Pichhle: " + "; ".join(h_ro) + "."
        hi += " पिछले: " + "; ".join(h_hi) + "।"
    pend = pending_total(p["id"])
    if pend:
        ro += f" {rs(pend)} ka payment malik confirm karenge, tab ghatega."
        hi += f" {say.num_hi(round(pend))} रुपये का पेमेंट मालिक कन्फ़र्म करेंगे।"
    return Reply(ro, hi, line=line, to=to or p["id"])


# ---------- claims ----------

def _insert(p: dict, amount, mode, source: str, st: str, text: str,
            audio=None, by: str | None = None) -> int:
    return db.run("INSERT INTO payment(party_id, amount, claimed_amount, mode, "
                  "source, state, text, audio, flags, created_by, created_at) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?)", p["id"], amount, amount, mode,
                  source, st, text, audio, "[]", by or p["id"], db.now())


def _set(pay_id: int, **kw):
    if "flags" in kw:
        kw["flags"] = json.dumps(kw["flags"], ensure_ascii=False)
    sets = ", ".join(f"{k} = ?" for k in kw)
    db.run(f"UPDATE payment SET {sets} WHERE id = ?", *kw.values(), pay_id)
    db.event("payment", {"id": pay_id, **{k: str(v) for k, v in kw.items()}})


def last_bill_total(pid: str):
    r = db.one("SELECT total FROM orders WHERE party_id = ? AND state = 'billed' "
               "AND ref NOT LIKE 'OC-SEED%' AND total > 0 ORDER BY billed_at DESC, "
               "id DESC LIMIT 1", pid)
    return r["total"] if r else None


def flags_for(p: dict, amount, extra: list | None = None) -> list:
    """What the owner should look at before saying yes."""
    out = list(extra or [])
    if amount is None:
        return out + ["amount nahi bataya"]
    o = p["outstanding"] or 0
    if o <= 0.5:
        out.append("koi baaki nahi tha, yeh advance hoga")
    elif amount > o + 0.5:
        out.append(f"baaki {rs(o)} se zyada; {rs(amount - o)} advance banega")
    lb = last_bill_total(p["id"])
    if lb and amount > 2 * lb:
        out.append(f"pichhle bill ({rs(lb)}) ke do guna se zyada; amount galat "
                   "suna ho sakta hai, pakka karein")
    return out


def _recent_same(pid: str, amount: float, not_id: int | None = None):
    since = (_now() - timedelta(minutes=DUP_MINUTES)).isoformat(timespec="seconds")
    return db.one("SELECT * FROM payment WHERE party_id = ? AND id != ? AND "
                  "state IN ('pending', 'confirmed') AND created_at >= ? AND "
                  "(ABS(COALESCE(claimed_amount, -1) - ?) < 0.5 OR "
                  "ABS(COALESCE(amount, -1) - ?) < 0.5) ORDER BY id DESC LIMIT 1",
                  pid, not_id or -1, since, amount, amount)


def _waiting(pid: str, st: str):
    since = (_now() - timedelta(minutes=ASK_MINUTES)).isoformat(timespec="seconds")
    return db.one("SELECT * FROM payment WHERE party_id = ? AND state = ? AND "
                  "source = 'retailer' AND created_at >= ? ORDER BY id DESC "
                  "LIMIT 1", pid, st, since)


def _thanks(p: dict) -> Reply:
    return Reply("Shukriya, malik se confirm karke bata denge.",
                 "शुक्रिया, मालिक से कन्फ़र्म करके बता देंगे।", to=p["id"])


def owner_buttons(pay: dict) -> list:
    if pay["amount"] is None:
        return [{"id": f"pay_alt:{pay['id']}", "label": "Amount batao"},
                {"id": f"pay_no:{pay['id']}", "label": "Nahi mila"}]
    return [{"id": f"pay_ok:{pay['id']}:{round(pay['amount'] * 100)}",
             "label": "Haan, mil gaya"},
            {"id": f"pay_no:{pay['id']}", "label": "Nahi mila"},
            {"id": f"pay_alt:{pay['id']}", "label": "Amount alag hai"}]


def notify_owner(pay_id: int) -> Reply:
    """The claim on the Owner line, with what to check, and the buttons."""
    pay = get(pay_id)
    p = party(pay["party_id"])
    mode_ro = f" {MODE_RO[pay['mode']]} se" if pay["mode"] else ""
    mode_hi = f" {MODE_HI[pay['mode']]} से" if pay["mode"] else ""
    b_ro, b_hi = owes(p["outstanding"], owner=True)
    said = (pay["text"] or "").strip()
    if pay["amount"] is None:
        ro = (f"{p['display']} kehte hain paise bheje{mode_ro}, amount nahi bataya "
              f"('{said[:80]}'). Abhi {b_ro}. Kitne mile?")
        hi = (f"{say.party_hi(p['id'], p['spoken'])} कहते हैं पैसे भेजे{mode_hi}, "
              "रकम नहीं बताई। कितने मिले?")
    else:
        ro = (f"{p['display']} kehte hain {rs(pay['amount'])}{mode_ro} bheje "
              f"('{said[:80]}'). Abhi {b_ro}.")
        hi = (f"{say.party_hi(p['id'], p['spoken'])} कहते हैं "
              f"{say.num_hi(round(pay['amount']))} रुपये{mode_hi} भेजे। "
              f"अभी {b_hi}।")
        if pay["flags"]:
            ro += " Dhyan dein: " + "; ".join(pay["flags"]) + "."
            hi += " ध्यान दें, रकम जांच लीजिए।"
        ro += " Mil gaya?"
        hi += " मिल गया?"
    own = owner_phone()
    if state.last(own):
        # a bare "haan" now could mean either one (an older payment, a
        # return, a held order, a PO): buttons only from here
        kind = state.last(own).get("kind")
        state.notify(own)
        ro += (" (Pichhle payment ke liye uska button dabaiye.)"
               if kind in ("pay", "pay_amount") else
               " (Pichhle sawaal ke liye uska button dabaiye.)")
    return Reply(ro, hi, owner_buttons(pay), line="owner", to=own, alert=True)


def _open_claim(p: dict, pay_id: int, extra_flags: list | None = None) -> list:
    pay = get(pay_id)
    _set(pay_id, state="pending", flags=flags_for(p, pay["amount"], extra_flags))
    return [_thanks(p), notify_owner(pay_id)]


def claim(p: dict, text: str, audio: str | None = None) -> list:
    """The retailer says he paid. Stored as a claim; nothing else changes."""
    amount = money.parse_amount(text)
    mode = money.parse_mode(text)
    # a fresh claim replaces any half-asked one, so nothing hangs open
    db.run("UPDATE payment SET state = 'dropped' WHERE party_id = ? AND state IN "
           "('need_amount', 'dup_check') AND source = 'retailer'", p["id"])
    if amount is None:
        _insert(p, None, mode, "retailer", "need_amount", text, audio)
        return [Reply("Shukriya. Kitne rupaye bheje? Amount bata dijiye, jaise "
                      "'paanch sau'.",
                      "शुक्रिया। कितने रुपये भेजे? रकम बता दीजिए।", to=p["id"])]
    return _with_amount(p, amount, mode, text, audio)


def _with_amount(p, amount, mode, text, audio, pay_id: int | None = None) -> list:
    dup = _recent_same(p["id"], amount, pay_id)
    if pay_id is None:
        pay_id = _insert(p, amount, mode, "retailer", "need_amount", text, audio)
    else:
        _set(pay_id, amount=amount, claimed_amount=amount,
             mode=mode or get(pay_id)["mode"])
    if dup:
        _set(pay_id, state="dup_check")
        mins = max(1, int((_now() - datetime.fromisoformat(dup["created_at"]))
                          .total_seconds() // 60))
        return [Reply(f"Aapne {mins} minute pehle bhi {rs(amount)} ka bataya tha. "
                      "Yeh naya payment hai, ya wahi?",
                      f"आपने {say.num_hi(mins)} मिनट पहले भी "
                      f"{say.num_hi(round(amount))} रुपये का बताया था। यह नया "
                      "पेमेंट है, या वही?",
                      [{"id": f"udup:{pay_id}:new", "label": "Naya payment hai"},
                       {"id": f"udup:{pay_id}:same", "label": "Wahi tha"}],
                      to=p["id"])]
    return _open_claim(p, pay_id)


def _dup_answer(p: dict, pay_id: int, which: str) -> list:
    pay = get(pay_id)
    if not pay or pay["party_id"] != p["id"] or pay["state"] != "dup_check":
        return [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।", to=p["id"])]
    if which == "same":
        _set(pay_id, state="duplicate")
        return [Reply("Theek hai, ek hi baar gina hai.",
                      "ठीक है, एक ही बार गिना है।", to=p["id"])]
    return _open_claim(p, pay_id, [f"{DUP_MINUTES} minute mein isi amount ka "
                                   "doosra payment (retailer ne kaha naya hai)"])


def retailer(pid: str, text: str, button: str | None = None,
             audio: str | None = None, open_order=None) -> list | None:
    """Order line hook. Returns replies when the message is about money,
    None to let the order flow handle it."""
    p = party(pid)
    if not p:
        return None
    if button:
        kind, _, rest = button.partition(":")
        if kind in OWNER_BUTTONS:
            return [Reply("Payment sirf malik confirm kar sakte hain. Unhe bata "
                          "diya hai, woh dekh kar batayenge.",
                          "पेमेंट सिर्फ मालिक कन्फ़र्म कर सकते हैं।", to=pid)]
        if kind == "udup":
            pay_id, _, which = rest.partition(":")
            if not pay_id.isdigit():
                return [Reply("Yeh purana sawaal tha.", "यह पुराना सवाल था।", to=p["id"])]
            return _dup_answer(p, int(pay_id), which)
        return None
    text = (text or "").strip()
    if not text:
        return None
    item = names_item(text)
    if not item:
        dup = _waiting(pid, "dup_check")
        if dup:
            s = norm(text)
            if re.search(r"\b(naya|nayi|alag|doosra|dusra|aur ek|ek aur)\b", s):
                return _dup_answer(p, dup["id"], "new")
            if re.search(r"\b(wahi|vahi|wohi|same|ek hi|pehle wala|wo hi)\b", s):
                return _dup_answer(p, dup["id"], "same")
        wait = _waiting(pid, "need_amount")
        if wait:
            amount = money.parse_amount(text)
            if open_order and not money.MONEY_RX.search(norm(text)):
                amount = None          # "5" may answer the order's question
            if amount:
                return _with_amount(p, amount, money.parse_mode(text) or wait["mode"],
                                    (wait["text"] or "") + " / " + text, wait["audio"],
                                    pay_id=wait["id"])
            elif not open_order and not money.is_balance_q(text):
                # asked once already: pass it to the owner without an amount
                _set(wait["id"], state="pending",
                     flags=flags_for(p, None), text=(wait["text"] or "") + " / " + text)
                return [_thanks(p), notify_owner(wait["id"])]
    if item:
        return None
    if money.is_claim(text):
        return claim(p, text, audio)
    if money.is_balance_q(text) and (not open_order or money.clear_balance_q(text)):
        return [balance_reply(p)]
    return None


CLAUSE_RX = re.compile(r"[,;।]+|\s+(?:aur|and|phir|fir)\s+", re.I)


def split_claim(pid: str, text: str, button=None) -> tuple:
    """'Surf 1 peti wapas, aur 500 bhej diye', 'Maggi 2 peti bhejo aur 500
    UPI kar diya', 'haan, aur 500 bhej diye': two things in one message.
    The payment clause becomes a claim (replies); the rest goes on as
    before. ([], text) when the message is not such a mix."""
    if button or not text or not party(pid):
        return [], text
    parts = [c.strip() for c in CLAUSE_RX.split(text) if c and c.strip()]
    if len(parts) < 2:
        return [], text
    # only with an amount said: "paise kal de diye the" next to an order stays
    # with the order (asking "kitne?" mid-order would muddle its question)
    paid = [c for c in parts if money.is_claim(c) and not names_item(c)
            and money.parse_amount(c)]
    rest = [c for c in parts if c not in paid]
    if len(paid) != 1 or not rest:
        return [], text
    rest_text = ", ".join(rest)
    from ..nlu import enquiry as nlu_enq
    from ..ops import words as ops_words
    if not (names_item(rest_text) or ops_words.wants_return(rest_text) or
            intent.is_yes(rest_text) or nlu_enq.has_enquiry(rest_text) or
            ops_words.wants_eta(rest_text)):
        return [], text                    # "500 bhej diye, Gupta ji": one claim
    return claim(party(pid), paid[0]), rest_text


# ---------- the owner's decision ----------

async def confirm(pay_id: int, actor: str, amount_paise: int | None = None) -> list:
    """The owner's explicit yes. The only place outstanding goes down.
    Idempotent: a second yes (or a stale button) changes nothing."""
    from ..tally import client, xml
    pay = get(pay_id)
    if not pay:
        return [Reply("Yeh payment nahi mila.", "यह पेमेंट नहीं मिला।", line="owner")]
    if pay["state"] == "confirmed":
        return [Reply(f"Yeh payment pehle hi jama ho chuka hai (receipt "
                      f"{pay['receipt_no']}). Dobara nahi joda.",
                      "यह पेमेंट पहले ही जमा हो चुका है। दोबारा नहीं जोड़ा।",
                      line="owner")]
    if pay["state"] != "pending":
        return [Reply("Yeh purana sawaal hai, ab is par kuch nahi kiya.",
                      "यह पुराना सवाल है।", line="owner")]
    if pay["amount"] is None or pay["amount"] <= 0:
        return [Reply("Pehle amount bataiye: 'Amount alag hai' dabaiye.",
                      "पहले रकम बताइए।", line="owner")]
    if amount_paise is not None and amount_paise != round(pay["amount"] * 100):
        return [Reply(f"Yeh button purane amount ka hai. Ab amount {rs(pay['amount'])} "
                      "hai; naye message par haan kahiye.",
                      "यह बटन पुरानी रकम का है।", line="owner")]
    cur = db.conn().execute("UPDATE payment SET state = 'confirmed', decided_by = ?, "
                            "decided_at = ? WHERE id = ? AND state = 'pending'",
                            (actor, db.now(), pay_id))
    if cur.rowcount != 1:            # someone else said yes a moment ago
        return [Reply("Yeh payment pehle hi jama ho chuka hai.",
                      "यह पेमेंट पहले ही जमा हो चुका है।", line="owner")]
    db.run("UPDATE party SET outstanding = outstanding - ? WHERE id = ?",
           pay["amount"], pay["party_id"])
    p = party(pay["party_id"])
    rno = db.next_no("receipt", 1)
    remote = f"OC-RCPT-{_now():%Y%m%d}-{pay_id:04d}"
    _set(pay_id, receipt_no=rno, outstanding_after=p["outstanding"],
         tally_status="queued")
    x = xml.receipt(data.COMPANY["tally_company"], _now().strftime("%Y%m%d"),
                    f"R-{rno}", remote, p["tally_name"], pay["amount"], pay["mode"],
                    f"Payment {MODE_RO.get(pay['mode'], 'cash')} from "
                    f"{p['display']}, confirmed by owner ({pay['source']} said: "
                    f"{(pay['text'] or '')[:80]})",
                    config.TALLY_CASH_LEDGER, config.TALLY_BANK_LEDGER)
    ob = client.enqueue("receipt", pay_id, remote, x)
    res = await client.deliver(ob)
    db.run("UPDATE payment SET tally_status = ?, tally_voucher = ?, tally_error = ? "
           "WHERE id = ?", res["status"], str(res.get("voucher_no") or ""),
           res.get("error", ""), pay_id)
    b_ro, b_hi = owes(p["outstanding"])
    o_ro, o_hi = owes(p["outstanding"], owner=True)
    tally = ("Tally mein receipt ban gayi." if res["ok"] else
             "Tally band hai, receipt queue mein hai, chalu hote hi jayegi."
             if res["status"] == "queued" else
             f"Tally ne receipt nahi li: {res.get('error', '')}")
    _done_if(actor, pay_id)
    _done_if(owner_phone(), pay_id)
    return [
        Reply(f"Jama kiya: {p['display']} se {rs(pay['amount'])}. Ab {o_ro}. {tally}",
              f"जमा किया, {say.num_hi(round(pay['amount']))} रुपये। अब {o_hi}।",
              line="owner"),
        Reply(f"{rs(pay['amount'])} mil gaye, ab {b_ro}. Dhanyavaad!",
              f"{say.num_hi(round(pay['amount']))} रुपये मिल गए, अब {b_hi}। धन्यवाद!",
              to=p["id"]),
    ]


def reject(pay_id: int, actor: str) -> list:
    pay = get(pay_id)
    if not pay or pay["state"] not in ("pending",):
        st = pay["state"] if pay else ""
        word = "jama ho chuka" if st == "confirmed" else "band ho chuka"
        return [Reply(f"Yeh payment pehle hi {word} hai, kuch nahi badla.",
                      "इस पर पहले ही फ़ैसला हो चुका है।", line="owner")]
    _set(pay_id, state="rejected", decided_by=actor, decided_at=db.now())
    _done_if(actor, pay_id)
    _done_if(owner_phone(), pay_id)
    p = party(pay["party_id"])
    out = [Reply(f"Theek hai, {p['display']} ka baaki nahi badla.",
                 "ठीक है, बाकी नहीं बदला।", line="owner")]
    if pay["source"] == "retailer":
        amt_ro = f"{rs(pay['amount'])} " if pay["amount"] else "payment "
        amt_hi = f"{say.num_hi(round(pay['amount']))} रुपये " if pay["amount"] else "पेमेंट "
        out.append(Reply(f"Malik ko abhi {amt_ro}nahi mila. Ek baar check karke "
                         "bataiye, ya UPI ka screenshot bhej dijiye.",
                         f"मालिक को अभी {amt_hi}नहीं मिला। एक बार चेक करके बताइए।",
                         to=p["id"]))
    return out


def ask_amount(pay_id: int, phone: str) -> list:
    pay = get(pay_id)
    if not pay or pay["state"] != "pending":
        return reject(pay_id, phone) if pay and pay["state"] == "confirmed" else [
            Reply("Yeh purana sawaal hai.", "यह पुराना सवाल है।", line="owner")]
    p = party(pay["party_id"])
    state.ask(phone, "pay_amount", payment_id=pay_id)
    return [Reply(f"{p['display']} se kitne mile? Amount boliye, jaise 'do hazaar'.",
                  f"{say.party_hi(p['id'], p['spoken'])} से कितने मिले? रकम बोलिए।",
                  line="owner")]


def readback(pay_id: int, phone: str) -> list:
    """Read the payment back to the owner; only a yes after this posts it."""
    pay = get(pay_id)
    p = party(pay["party_id"])
    after = (p["outstanding"] or 0) - pay["amount"]
    mode_ro = f" {MODE_RO[pay['mode']]}" if pay["mode"] else ""
    mode_hi = f" {MODE_HI[pay['mode']]}" if pay["mode"] else ""
    a_ro, a_hi = owes(after, owner=True)
    b_ro, _ = owes(p["outstanding"], owner=True)
    ro = (f"{p['display']} se {rs(pay['amount'])}{mode_ro} mile, sahi? Haan kehne par "
          f"{b_ro} se ab {a_ro} ho jayega.")
    hi = (f"{say.party_hi(p['id'], p['spoken'])} से {say.num_hi(round(pay['amount']))} "
          f"रुपये{mode_hi} मिले, सही? हां कहने पर अब {a_hi} हो जाएगा।")
    if pay["flags"]:
        ro += " Dhyan dein: " + "; ".join(pay["flags"]) + "."
    state.ask(phone, "pay", payment_id=pay_id,
              amount_paise=round(pay["amount"] * 100))
    btns = [{"id": f"pay_ok:{pay_id}:{round(pay['amount'] * 100)}",
             "label": "Haan, jama karo"}]
    if pay["source"] == "retailer":
        btns += [{"id": f"pay_alt:{pay_id}", "label": "Amount alag hai"},
                 {"id": f"pay_no:{pay_id}", "label": "Nahi mila"}]
    else:
        btns.append({"id": f"pay_no:{pay_id}", "label": "Nahi, galat"})
    return [Reply(ro, hi, btns, line="owner")]


def owner_entry(phone: str, text: str, p: dict) -> list:
    """"Gupta ne 3000 cash diye": the owner says it himself. Read back first."""
    amount = money.parse_amount(text)
    mode = money.parse_mode(text)
    # the retailer already claimed this: confirm that claim, do not add another
    if amount:
        open_ = db.one("SELECT id FROM payment WHERE party_id = ? AND state = "
                       "'pending' AND ABS(amount - ?) < 0.5 ORDER BY id DESC LIMIT 1",
                       p["id"], amount)
        if open_:
            if mode:
                _set(open_["id"], mode=mode)
            return readback(open_["id"], phone)
    pay_id = _insert(p, amount, mode, "owner", "pending", text, by=phone)
    extra = []
    if amount and _recent_same(p["id"], amount, pay_id):
        extra.append(f"{DUP_MINUTES} minute mein isi amount ka doosra payment")
    _set(pay_id, flags=flags_for(p, amount, extra) if amount else [])
    if not amount:
        return ask_amount(pay_id, phone)
    return readback(pay_id, phone)


# ---------- owner answers ----------

def list_answer(top: bool = False) -> Reply:
    rows = db.q("SELECT * FROM party WHERE outstanding > 0.5 ORDER BY outstanding DESC")
    if not rows:
        return Reply("Abhi kisi se kuch lena nahi hai.", "अभी किसी से कुछ लेना नहीं है।",
                     line="owner")
    if top:
        p = rows[0]
        return Reply(f"Sabse zyada udhaar {p['display']} ka: {rs(p['outstanding'])} "
                     f"(limit {rs(p['credit_limit'])}).",
                     f"सबसे ज़्यादा उधार {say.party_hi(p['id'], p['spoken'])} का, "
                     f"{say.num_hi(round(p['outstanding']))} रुपये।", line="owner")
    total = sum(r["outstanding"] for r in rows)
    ro = ", ".join(f"{r['display']} {rs(r['outstanding'])}" for r in rows)
    hi = ", ".join(f"{say.party_hi(r['id'], r['spoken'])} "
                   f"{say.num_hi(round(r['outstanding']))}" for r in rows)
    out_ro = f"Lena hai: {ro}. Kul {rs(total)}."
    out_hi = f"लेना है: {hi}। कुल {say.num_hi(round(total))} रुपये।"
    n = db.one("SELECT COUNT(*) AS n FROM payment WHERE state = 'pending'")["n"]
    if n:
        out_ro += f" {n} payment aapke confirm karne ko."
        out_hi += f" {say.num_hi(n)} पेमेंट आपके कन्फ़र्म करने को।"
    return Reply(out_ro, out_hi, line="owner")


# ---------- reminders ----------

def wa_window_closed(p: dict) -> bool:
    """WhatsApp only allows free-form messages within 24 hours of the
    party's last message; outside it needs an approved template, which this
    build does not have. In the web demo (WhatsApp off) the window is open."""
    from ..channels import whatsapp
    if not whatsapp.enabled():
        return False
    try:
        whatsapp._ensure()
        r = db.one("SELECT last_in FROM wa_contact WHERE phone = ?", p["phone"])
    except Exception:
        return True
    if not r or not r["last_in"]:
        return True
    return datetime.fromisoformat(r["last_in"]) < _now() - timedelta(hours=24)


def _vpa_words() -> str:
    demo = " (demo)" if config.UPI_VPA == config.UPI_VPA_DEFAULT else ""
    return f"{config.UPI_VPA}{demo}"


def remind_plan(threshold: float) -> dict:
    today = date.today().isoformat()
    send, done_, closed = [], [], []
    for p in db.q("SELECT * FROM party WHERE outstanding > ? ORDER BY outstanding "
                  "DESC", threshold):
        if db.one("SELECT 1 AS x FROM udhaar_reminder WHERE party_id = ? AND day = ? "
                  "AND state = 'sent'", p["id"], today):
            done_.append(p)
        elif wa_window_closed(p):
            closed.append(p)
        else:
            send.append(p)
    return {"send": send, "done": done_, "closed": closed}


def remind_dry(phone: str, text: str) -> list:
    th = money.parse_amount(text) or config.REMIND_ABOVE
    plan = remind_plan(th)
    notes = []
    if plan["done"]:
        notes.append("aaj pehle hi yaad dilaya: " +
                     ", ".join(p["display"] for p in plan["done"]))
    if plan["closed"]:
        notes.append("WhatsApp ki 24 ghante ki window band, inhe phone kijiye: " +
                     ", ".join(p["display"] for p in plan["closed"]))
    if not plan["send"]:
        ro = f"{rs(th)} se zyada baaki wala koi nahi jise abhi yaad dilaun."
        if notes:
            ro += " (" + "; ".join(notes) + ")"
        return [Reply(ro, "अभी किसी को याद दिलाने की ज़रूरत नहीं।", line="owner")]
    token = uuid.uuid4().hex[:8]
    state.ask(phone, "remind", token=token, threshold=th,
              parties=[p["id"] for p in plan["send"]])
    names = ", ".join(f"{p['display']} {rs(p['outstanding'])}" for p in plan["send"])
    ro = (f"{rs(th)} se zyada baaki wale {len(plan['send'])} ko yaad dilaunga: "
          f"{names}.")
    if notes:
        ro += " (" + "; ".join(notes) + ")"
    ro += " Sabko bhej doon?"
    hi = (f"{say.num_hi(len(plan['send']))} लोगों को याद दिलाऊंगा। सबको भेज दूं?")
    return [Reply(ro, hi, [{"id": f"remind_ok:{token}", "label": "Haan, bhej do"},
                           {"id": f"remind_no:{token}", "label": "Nahi"}],
                  line="owner")]


def remind_send(phone: str, token: str) -> list:
    asked = state.last(phone)
    if asked.get("kind") != "remind" or asked.get("token") != token:
        sent = db.one("SELECT COUNT(*) AS n FROM udhaar_reminder WHERE batch = ?", token)
        if sent and sent["n"]:
            return [Reply("Yeh reminder pehle hi bhej diye the, dobara nahi bheje.",
                          "यह पहले ही भेज दिए थे।", line="owner")]
        return [Reply("Yeh purani list hai. 'Sabko yaad dila do' phir se boliye.",
                      "यह पुरानी लिस्ट है।", line="owner")]
    state.done(phone)
    today = date.today().isoformat()
    out, n = [], 0
    company = data.COMPANY["name"]
    for pid in asked["parties"]:
        p = party(pid)
        if not p or (p["outstanding"] or 0) <= asked["threshold"]:
            continue                   # paid in the meantime
        try:
            db.run("INSERT INTO udhaar_reminder(batch, party_id, amount, day, state, "
                   "created_by, created_at) VALUES(?,?,?,?, 'sent', ?, ?)", token,
                   pid, p["outstanding"], today, phone, db.now())
        except Exception:
            continue                   # already reminded today
        n += 1
        out.append(Reply(
            f"Namaste {p['spoken']}, {company} se yaad dila rahe hain: aapka "
            f"{rs(p['outstanding'])} baaki hai. Suvidha ho to UPI {_vpa_words()} par "
            "bhej dijiye, ya bata dijiye kab denge. Dhanyavaad.",
            f"नमस्ते {say.party_hi(p['id'], p['spoken'])}, याद दिला रहे हैं, आपका "
            f"{say.num_hi(round(p['outstanding']))} रुपये बाकी है। सुविधा हो तो भेज "
            "दीजिए। धन्यवाद।", to=pid))
    if n:
        head = Reply(f"{n} party ko yaad dila diya.",
                     f"{say.num_hi(n)} लोगों को याद दिला दिया।", line="owner")
    else:
        head = Reply("Kisi ko nahi bheja: sab ne beech mein de diya, ya aaj ho chuka.",
                     "किसी को नहीं भेजा।", line="owner")
    out.insert(0, head)
    return out


# ---------- owner line hook ----------

def _yes(text: str) -> bool:
    s = norm(text)
    return (intent.is_yes(text) or bool(YES_GOT.search(s))) and not NO_GOT.search(s)


def _no(text: str) -> bool:
    s = norm(text)
    return bool(NO_GOT.search(s)) or intent.is_no(text) or intent.is_cancel(text)


async def owner(phone: str, text: str = "", button: str | None = None) -> list | None:
    """Owner line hook. Returns replies when the message is about udhaar or
    payments, None to let the rest of the owner line handle it."""
    if button:
        kind, _, rest = button.partition(":")
        if kind not in OWNER_BUTTONS:
            return None
        if not is_owner(phone):
            return [Reply("Paise ka faisla sirf malik kar sakte hain.",
                          "पैसे का फ़ैसला सिर्फ मालिक कर सकते हैं।", line="owner")]
        parts = rest.split(":")
        if kind in ("pay_ok", "pay_no", "pay_alt") and not parts[0].isdigit():
            return [Reply("Yeh purana sawaal hai.", "यह पुराना सवाल है।", line="owner")]
        if kind == "pay_ok":
            paise = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            return await confirm(int(parts[0]), phone, paise)
        if kind == "pay_no":
            return reject(int(parts[0]), phone)
        if kind == "pay_alt":
            return ask_amount(int(parts[0]), phone)
        if kind == "remind_ok":
            return remind_send(phone, parts[0])
        if kind == "remind_no":
            if state.last(phone).get("token") == parts[0]:
                state.done(phone)
            return [Reply("Theek hai, kisi ko nahi bheja.", "ठीक है, किसी को नहीं भेजा।",
                          line="owner")]
        return None
    text = (text or "").strip()
    if not text:
        return None
    asked = state.last(phone)
    k = asked.get("kind")
    if k in ("pay", "pay_amount") and (get(asked["payment_id"]) or {}).get("state") \
            != "pending":
        state.done(phone)              # decided elsewhere (desk, a button)
        asked, k = {}, None
    if k == "pay_amount":
        amount = money.parse_amount(text)
        pay = get(asked["payment_id"])
        if amount and pay and pay["state"] == "pending":
            p = party(pay["party_id"])
            extra = [f for f in pay["flags"] if "doosra payment" in f]
            if pay["claimed_amount"] and abs(pay["claimed_amount"] - amount) >= 0.5:
                extra.append(f"retailer ne {rs(pay['claimed_amount'])} bataya tha")
            _set(pay["id"], amount=amount, mode=money.parse_mode(text) or pay["mode"],
                 flags=flags_for(p, amount, extra))
            return readback(pay["id"], phone)
        if _no(text):
            state.done(phone)
            return [Reply("Theek hai, kuch nahi badla.", "ठीक है, कुछ नहीं बदला।",
                          line="owner")]
        if not names_item(text):
            return [Reply("Amount samajh nahi aaya. Sirf rakam boliye, jaise 'do hazaar'.",
                          "रकम समझ नहीं आई। सिर्फ रकम बोलिए।", line="owner")]
    if k == "pay":
        if _yes(text) and not money.amounts(text) and not OTHER_THING.search(norm(text)):
            if not is_owner(phone):
                return [Reply("Paise ka faisla sirf malik kar sakte hain.",
                              "पैसे का फ़ैसला सिर्फ मालिक कर सकते हैं।", line="owner")]
            return await confirm(asked["payment_id"], phone, asked.get("amount_paise"))
        if _no(text):
            pay = get(asked["payment_id"])
            if pay and pay["source"] == "retailer" and pay["state"] == "pending" \
                    and not NO_GOT.search(norm(text)):
                # "nahi" to a read-back amount: ask the amount again
                return ask_amount(pay["id"], phone)
            if pay and pay["source"] == "owner" and pay["state"] == "pending":
                _set(pay["id"], state="cancelled", decided_by=phone,
                     decided_at=db.now())
                state.done(phone)
                return [Reply("Theek hai, kuch jama nahi kiya.",
                              "ठीक है, कुछ जमा नहीं किया।", line="owner")]
            return reject(asked["payment_id"], phone)
    if k == "remind":
        if _yes(text):
            return remind_send(phone, asked["token"])
        if _no(text):
            state.done(phone)
            return [Reply("Theek hai, kisi ko nahi bheja.", "ठीक है, किसी को नहीं भेजा।",
                          line="owner")]
    if names_item(text):
        return None
    if money.is_remind(text):
        return remind_dry(phone, text)
    q = money.owner_query(text)
    if q in ("list", "top"):
        return [list_answer(top=q == "top")]
    hits = find_parties(text)
    if q == "party" or (hits and money.is_balance_q(text)):
        if len(hits) != 1:
            return [Reply("Kis party ka? Jaise 'Gupta ka kitna baaki'.",
                          "किस पार्टी का? जैसे गुप्ता का कितना बाकी।", line="owner")]
        return [balance_reply(hits[0], to=phone, line="owner")]
    if hits and money.owner_got(text):
        if len(hits) != 1:
            return [Reply("Kisne diye? Ek party ka naam boliye.",
                          "किसने दिए? एक पार्टी का नाम बोलिए।", line="owner")]
        if not is_owner(phone):
            return [Reply("Paise ka faisla sirf malik kar sakte hain.",
                          "पैसे का फ़ैसला सिर्फ मालिक कर सकते हैं।", line="owner")]
        return owner_entry(phone, text, hits[0])
    return None


# ---------- for the desk ----------

def snapshot() -> dict:
    parties = []
    for p in db.q("SELECT * FROM party ORDER BY outstanding DESC, display"):
        parties.append({"id": p["id"], "display": p["display"],
                        "outstanding": p["outstanding"],
                        "credit_limit": p["credit_limit"],
                        "room": (p["credit_limit"] or 0) - (p["outstanding"] or 0),
                        "pending": pending_total(p["id"])})
    claims = []
    rows = db.q("SELECT * FROM payment WHERE state IN ('pending', 'need_amount', "
                "'dup_check') OR decided_at >= ? ORDER BY id DESC LIMIT 30",
                (_now() - timedelta(days=1)).isoformat(timespec="seconds"))
    names = {p["id"]: p["display"] for p in parties}
    for r in rows:
        claims.append({"id": r["id"], "party": {"id": r["party_id"],
                                                "display": names.get(r["party_id"])},
                       "amount": r["amount"], "claimed_amount": r["claimed_amount"],
                       "mode": r["mode"], "source": r["source"], "state": r["state"],
                       "flags": json.loads(r["flags"] or "[]"), "text": r["text"],
                       "created_at": r["created_at"], "receipt_no": r["receipt_no"],
                       "tally_status": r["tally_status"]})
    return {"parties": parties, "claims": claims,
            "total": sum(p["outstanding"] for p in parties if p["outstanding"] > 0)}
