"""Learning the shop's own words (party vocabulary), without ever guessing.

1. A retailer answers a "which pack?" question: the words of the line he
   said ("surf bada wala" -> key "surf bada") are noted against the item he
   chose, for THAT party only (word_seen, source "answer").
2. Only when that order is billed does the note count: the first billed
   answer makes a CANDIDATE; each later billed order where the same party
   picks the same item again (asked again, the candidate offered first)
   confirms it; after 2 confirmations it is TRUSTED ("seekh liya").
3. A trusted word resolves the line by itself, as "check" the first time it
   is used alone (sure after that), and the read-back always names the
   exact pack: "Surf Excel ek kilo, jo aap 'surf bada' bolte ho".
4. A correction of a line resolved by a learned word ("nahi, chhota wala")
   demotes the word at once (back to a candidate with no confirmations). A
   billed answer that picks a different item does the same.
Never learned: unconfirmed or cancelled orders, owner-edited lines, lines
the retailer changed after answering, keys that are only numbers or generic
words or only the brand name, keys without the brand (they would leak into
another family), and keys that already name a different item in the
global catalogue.
"""
import re

from .. import catalog, db
from ..nlu.index import STOP, get_index
from ..nlu.normalise import COUNT_UNITS, SIZE_UNITS, norm
from ..nlu.numbers import tag
from ..nlu.parse import parse_order
from ..speech import say
from .reply import Reply

CONFIRMS_TO_TRUST = 2
GENERIC = {"wala", "wali", "wale", "packet", "pkt", "peti", "de", "do", "dena",
           "dijiye", "bhej", "bhejo", "bhejna", "chahiye", "ka", "ki", "ke",
           "bhi", "aur", "haan", "nahi", "ek", "maal", "saman", "samaan",
           "item", "cheez", "chiz", "jodo", "jod", "joda", "lao", "lana",
           "pack", "roz", "rozana", "same", "wahi", "vahi", "hamesha", "usual",
           "normal", "regular", "pichhla", "pichhli", "pichla", "pichli",
           "achha", "accha", "badhiya", "sasta", "mehenga"} | STOP
LIVE = ("candidate", "trusted")


def key_of(phrase: str | None) -> str | None:
    """The words of a line that can name a pack: no numbers, units or
    generic words. None when nothing is left."""
    if not phrase:
        return None
    toks = tag(norm(phrase).split())
    words = [t.text for t in toks if not t.is_num and t.text not in GENERIC
             and t.text not in COUNT_UNITS and t.text not in SIZE_UNITS
             and not t.text.isdigit() and not t.text.startswith("_")
             and len(t.text) >= 2]
    words = list(dict.fromkeys(words))
    return " ".join(words) if words else None


def _brand_tokens(family: str) -> set:
    idx = get_index(catalog.items())
    info = idx.fam_info.get(family) or {}
    return (set(info.get("tokens", set())) - set(info.get("distinct", set()))) | {family}


def learnable(key: str | None, item_id: str) -> bool:
    cat = catalog.by_id()
    if not key or item_id not in cat:
        return False
    fam = cat[item_id]["family"]
    words = key.split()
    brand = _brand_tokens(fam)
    from ..nlu.index import tok_sim
    has_brand = [w for w in words if any(tok_sim(w, b) >= 0.84 for b in brand)]
    extra = [w for w in words if w not in has_brand]
    if not has_brand or not extra:
        return False
    lines = [l for l in parse_order(key, catalog.items()) if l.get("family")]
    if len(lines) != 1 or lines[0]["family"] != fam:
        return False
    c = lines[0]["candidates"]
    if c and c[0]["score"] >= 85 and (len(c) < 2 or c[0]["score"] - c[1]["score"] >= 10):
        return False            # the catalogue already names one item: no need, or a clash
    return True


def word(pid: str, key: str):
    return db.one("SELECT * FROM party_word WHERE party_id = ? AND phrase = ?",
                  pid, key)


# ---------- hooks from the order flow ----------

def prefer(order: dict, l: dict):
    """Before a new line is resolved: a trusted word names the item; a
    candidate is offered first when the line is asked about."""
    key = key_of(l.get("phrase"))
    w = word(order["party_id"], key) if key else None
    if not w or w["state"] not in LIVE:
        return
    cat = catalog.by_id()
    if w["item_id"] not in cat or (l.get("family") and l["family"] != w["family"]):
        return
    if w["state"] == "trusted":
        l["candidates"] = [{"item_id": w["item_id"], "score": 100}]
        l["family"] = w["family"]
        l["_word"] = dict(w)
    else:
        l["_prefer"] = w["item_id"]


def after_resolve(order: dict, l: dict):
    w = l.pop("_word", None)
    l.pop("_prefer", None)
    if not w or l.get("item_id") != w["item_id"]:
        return
    if l.get("confidence") == "sure" and not w["alone"]:
        l["confidence"] = "check"         # first time used alone: check
    l["note"] = (f"aapka shabd '{w['phrase']}' " + (l.get("note") or "")).strip()
    db.run("INSERT OR REPLACE INTO word_seen(line_id, order_id, party_id, phrase, "
           "item_id, source, changed) VALUES(?,?,?,?,?,?,0)", l["id"], order["id"],
           order["party_id"], w["phrase"], w["item_id"], "use")


def saw_answer(order: dict, l: dict):
    """A variant question was answered: note the line's words for learning
    (counted only if this order is billed with the line unchanged)."""
    key = key_of(l.get("phrase"))
    if not key or not l.get("item_id"):
        return
    db.run("INSERT OR REPLACE INTO word_seen(line_id, order_id, party_id, phrase, "
           "item_id, source, changed) VALUES(?,?,?,?,?,?,0)", l["id"], order["id"],
           order["party_id"], key, l["item_id"], "answer")


def demote(pid: str, key: str, why: str):
    db.run("UPDATE party_word SET state = 'candidate', confirms = 0, alone = 0, "
           "trusted_at = NULL, updated_at = ? WHERE party_id = ? AND phrase = ?",
           db.now(), pid, key)
    db.event("word_demoted", {"party": pid, "phrase": key, "why": why})


def on_correct(order: dict, l: dict, pl: dict | None = None):
    """The retailer changed a line's item (or removed it): a learned word
    that chose it is demoted at once; an answer he gave for it no longer
    teaches anything. A quantity change alone is not a contradiction."""
    s = db.one("SELECT * FROM word_seen WHERE line_id = ?", l["id"])
    if not s:
        return
    if pl is not None and not pl.get("remove"):
        c = pl.get("candidates") or []
        new = c[0]["item_id"] if c and c[0]["score"] >= 85 and (
            len(c) < 2 or c[0]["score"] - c[1]["score"] >= 10) else None
        if new is None or new == l.get("item_id"):
            return
    if s["source"] == "use" and not (pl or {}).get("remove"):
        demote(s["party_id"], s["phrase"], "correction")
        db.run("DELETE FROM word_seen WHERE line_id = ?", l["id"])
    else:
        db.run("UPDATE word_seen SET changed = 1 WHERE line_id = ?", l["id"])


def word_lines(order_id: int) -> dict:
    """line_id -> phrase for lines resolved by a learned word."""
    return {r["line_id"]: r["phrase"] for r in db.q(
        "SELECT line_id, phrase FROM word_seen WHERE order_id = ? AND source = "
        "'use'", order_id)}


def on_text(order: dict, text: str) -> list | None:
    """'nahi, chhota wala' after a read-back that used a learned word: the
    word is demoted now and the line is asked again (or set, if the words
    pick exactly one pack of that family)."""
    from ..nlu import answer, intent
    from . import service
    if not order or order["state"] != "awaiting_confirm":
        return None
    used = word_lines(order["id"])
    if len(used) != 1:
        return None
    named = [l for l in parse_order(text, catalog.items()) if l.get("family")]
    if named:
        return _named_correction(order, used, named)
    w = set(norm(text).split())
    if not (w & {"nahi", "galat", "na", "nai"}):
        return None
    rest = " ".join(x for x in norm(text).split() if x not in ("nahi", "galat",
                                                               "na", "nai"))
    if not rest or all(x in STOP for x in rest.split()):
        return None                       # a bare "nahi": ask what to change
    from ..nlu.index import analyse
    an = analyse(tag(rest.split()))
    if not (an.packs or an.batch or an.content or any(
            x["kind"] in ("wala", "ka", "rs", "pack", "size", "size_wala")
            for x in an.nums)):
        return None                       # "nahi, 2 peti": a quantity, not the pack
    lid, key = next(iter(used.items()))
    l = next((x for x in service.lines_of(order["id"]) if x["id"] == lid), None)
    if not l:
        return None
    demote(order["party_id"], key, "correction")
    db.run("DELETE FROM word_seen WHERE line_id = ?", lid)
    cat = catalog.by_id()
    fam = [i["id"] for i in catalog.items() if i["family"] == l["family"]
           and i["id"] != l["item_id"]]
    opts = [{"item_id": i, "spoken": cat[i]["spoken"], "mrp": cat[i]["mrp"],
             "aliases": cat[i]["aliases"], "mrp_batch": cat[i]["mrp_batch"],
             "last": False} for i in fam]
    k = answer.pick_option(rest, opts) if rest and opts else None
    if k is not None:
        l["item_id"] = fam[k]
        l["confidence"] = "sure"
        l["note"] = "aapne badla"
        l["options"] = None
        service._price(l, cat[l["item_id"]])
        service.stock_check(order, l)
        service.save_line(l)
        return service.next_step(order)
    l["item_id"] = None
    l["confidence"] = "ask"
    l["note"] = "aapne badla"
    l["candidates"] = [{"item_id": i, "score": 72} for i in fam]
    if fam:
        l["_prefer"] = fam[0]         # the pack he did not just reject, first
    service.resolve(order, l)
    service.save_line(l)
    return service.next_step(order)


def _named_correction(order: dict, used: dict, named: list) -> list | None:
    """'Surf chhota wala' (brand named) after a read-back that used a learned
    word for Surf: unless it clearly names the same pack, the word is demoted
    and the line decided again (a clear other pack, or a question)."""
    from ..nlu import answer
    from ..nlu.index import analyse
    from . import service
    lid, key = next(iter(used.items()))
    l = next((x for x in service.lines_of(order["id"]) if x["id"] == lid), None)
    if not l or len(named) != 1 or named[0].get("remove") or \
            named[0]["family"] != l["family"]:
        return None
    pl = named[0]
    if key_of(pl.get("phrase")) == key:
        return None                       # the same words again (a quantity change)
    brand = _brand_tokens(l["family"])
    an = analyse(tag(norm(pl.get("phrase") or "").split()))
    signal = an.packs or an.batch or [c for c in an.content if c not in brand] or \
        any(x["kind"] in ("wala", "ka", "rs", "pack", "size_wala") for x in an.nums) or \
        pl.get("attrs", {}).get("pack")
    if not signal:
        return None                       # "Surf 2 peti": only the quantity
    c = pl.get("candidates") or []
    sure = c and c[0]["score"] >= 85 and (len(c) < 2 or
                                          c[0]["score"] - c[1]["score"] >= 10)
    if sure and c[0]["item_id"] == l["item_id"]:
        return None                       # he named the same pack: fine
    demote(order["party_id"], key, "correction")
    db.run("DELETE FROM word_seen WHERE line_id = ?", lid)
    cat = catalog.by_id()
    if pl.get("qty"):
        l["qty"] = pl["qty"]
        l["unit"] = pl.get("unit") or l["unit"]
    pick = c[0]["item_id"] if sure else None
    if pick is None:
        fam = [i["id"] for i in catalog.items() if i["family"] == l["family"]
               and i["id"] != l["item_id"]]
        opts = [{"item_id": i, "spoken": cat[i]["spoken"], "mrp": cat[i]["mrp"],
                 "aliases": cat[i]["aliases"], "mrp_batch": cat[i]["mrp_batch"],
                 "last": False} for i in fam]
        k = answer.pick_option(pl.get("phrase") or "", opts) if opts else None
        pick = fam[k] if k is not None else None
    l["note"] = "aapne badla"
    l["options"] = None
    if pick:
        l["item_id"], l["confidence"] = pick, "sure"
        service._price(l, cat[pick])
        service.stock_check(order, l)
    else:
        fam = [i["id"] for i in catalog.items() if i["family"] == l["family"]
               and i["id"] != l["item_id"]]
        l["item_id"], l["confidence"] = None, "ask"
        l["candidates"] = [{"item_id": i, "score": 72} for i in fam]
        if fam:
            l["_prefer"] = fam[0]
        service.resolve(order, l)
    service.save_line(l)
    return service.next_step(order)


def after_bill(order_id: int) -> list:
    """Count what this billed order teaches. Returns the words that became
    trusted just now."""
    from . import service
    o = db.one("SELECT * FROM orders WHERE id = ?", order_id)
    if not o or o["state"] != "billed":
        return []
    lines = {l["id"]: l for l in service.lines_of(order_id)}
    fresh = []
    done = set()          # one order counts once per word, however many lines
    for s in db.q("SELECT * FROM word_seen WHERE order_id = ? ORDER BY line_id",
                  order_id):
        l = lines.get(s["line_id"])
        if s["changed"] or not l or l["status"] != "ok" or \
                l["item_id"] != s["item_id"] or "malik" in (l["note"] or ""):
            continue
        if s["phrase"] in done:
            continue
        done.add(s["phrase"])
        w = word(o["party_id"], s["phrase"])
        now = db.now()
        if s["source"] == "use":
            if w and w["state"] == "trusted" and w["item_id"] == s["item_id"]:
                db.run("UPDATE party_word SET confirms = confirms + 1, alone = "
                       "alone + 1, updated_at = ? WHERE party_id = ? AND phrase = ?",
                       now, o["party_id"], s["phrase"])
            continue
        if not w:
            if learnable(s["phrase"], s["item_id"]):
                db.run("INSERT INTO party_word(party_id, phrase, item_id, family, "
                       "state, confirms, alone, created_at, updated_at) VALUES"
                       "(?,?,?,?,?,0,0,?,?)", o["party_id"], s["phrase"],
                       s["item_id"], catalog.by_id()[s["item_id"]]["family"],
                       "candidate", now, now)
            continue
        if w["item_id"] != s["item_id"]:
            # a contradiction: start again from this answer
            db.run("UPDATE party_word SET item_id = ?, state = 'candidate', "
                   "confirms = 0, alone = 0, trusted_at = NULL, updated_at = ? "
                   "WHERE party_id = ? AND phrase = ?", s["item_id"], now,
                   o["party_id"], s["phrase"])
            continue
        n = w["confirms"] + 1
        trust = w["state"] == "candidate" and n >= CONFIRMS_TO_TRUST
        db.run("UPDATE party_word SET confirms = ?, state = ?, updated_at = ?, "
               "trusted_at = COALESCE(trusted_at, ?) WHERE party_id = ? AND "
               "phrase = ?", n, "trusted" if trust or w["state"] == "trusted"
               else "candidate", now, now if trust else None, o["party_id"],
               s["phrase"])
        if trust:
            fresh.append(s["phrase"])
            db.event("word_trusted", {"party": o["party_id"], "phrase": s["phrase"],
                                      "item": s["item_id"]}, order_id=order_id)
    return fresh


# ---------- the owner: see and forget ----------

def listing() -> list:
    cat = catalog.by_id()
    out = []
    for r in db.q("SELECT w.*, p.display FROM party_word w JOIN party p ON "
                  "p.id = w.party_id WHERE w.state IN ('candidate', 'trusted') "
                  "ORDER BY w.state = 'trusted' DESC, w.updated_at DESC"):
        it = cat.get(r["item_id"]) or {}
        out.append({"party": {"id": r["party_id"], "display": r["display"]},
                    "phrase": r["phrase"], "item_id": r["item_id"],
                    "item_name": it.get("tally_name"), "spoken": it.get("spoken"),
                    "state": r["state"], "confirms": r["confirms"],
                    "needed": CONFIRMS_TO_TRUST, "trusted_at": r["trusted_at"],
                    "updated_at": r["updated_at"]})
    return out


def forget(pid: str, key: str) -> bool:
    n = db.one("SELECT COUNT(*) AS n FROM party_word WHERE party_id = ? AND "
               "phrase = ?", pid, key)["n"]
    db.run("DELETE FROM party_word WHERE party_id = ? AND phrase = ?", pid, key)
    db.run("DELETE FROM word_seen WHERE party_id = ? AND phrase = ? AND line_id IN "
           "(SELECT l.id FROM order_line l JOIN orders o ON o.id = l.order_id "
           "WHERE o.state IN ('clarifying', 'awaiting_confirm'))", pid, key)
    if n:
        db.event("word_forgotten", {"party": pid, "phrase": key})
    return bool(n)


FORGET_RX = re.compile(r"\b(bhool|bhul|bhulo|bhoolo|bhula|bhoola|mita|mitao|"
                       r"mitado|forget)\b")
LIST_RX = re.compile(r"\b(seekh\w*|sikh\w*|shabd|learned|words)\b")


def _party_in(words: list):
    best = None
    for p in db.q("SELECT id, display, spoken FROM party"):
        names = {p["id"]} | {w for w in norm(p["spoken"] or "").split()
                             if w not in ("ji", "store", "kirana")}
        for k, w in enumerate(words):
            if w in names and (best is None or k < best[1]):
                best = (p, k)
    return best


def owner_command(text: str) -> list | None:
    """'Gupta ka bada wala bhool jao' forgets a learned word; 'kya seekha',
    'Gupta ke shabd' lists them. None when the text is about something else."""
    s = norm(text or "")
    words = s.split()
    if FORGET_RX.search(s):
        hit = _party_in(words)
        if not hit:
            return None                   # "isko bhool jao": not about a shop's word
        p, k = hit
        stop_at = next((j for j, w in enumerate(words) if FORGET_RX.match(w)),
                       len(words))
        key = key_of(" ".join(w for w in words[k + 1:stop_at]
                              if w not in ("ka", "ki", "ke", "shabd", "jo", "bolte")))
        rows = [r for r in db.q("SELECT * FROM party_word WHERE party_id = ? AND "
                                "state IN ('candidate', 'trusted')", p["id"])]
        if key:
            kw = set(key.split())
            rows = [r for r in rows if kw <= set(r["phrase"].split())]
        if not rows:
            return [Reply(f"{p['display']} ka '{key or ''}' koi seekha hua shabd "
                          "nahi hai.", "ऐसा कोई सीखा हुआ शब्द नहीं है।", line="owner")]
        if len(rows) > 1:
            names = ", ".join(f"'{r['phrase']}'" for r in rows)
            return [Reply(f"{p['display']} ke kai shabd hain: {names}. Poora "
                          "boliye kaunsa bhoolna hai.",
                          "कई शब्द हैं, पूरा बोलिए कौनसा भूलना है।", line="owner")]
        r = rows[0]
        forget(p["id"], r["phrase"])
        it = catalog.by_id().get(r["item_id"]) or {}
        return [Reply(f"Bhool gaye: {p['display']} ka '{r['phrase']}' "
                      f"({it.get('spoken', r['item_id'])}). Ab yeh phir se "
                      "poochh ke chalega.",
                      f"भूल गए। अब {say.party_hi(p['id'], p['spoken'])} से फिर से "
                      "पूछ कर चलेगा।", line="owner")]
    if LIST_RX.search(s) and ("kya" in words or "shabd" in words or
                              _party_in(words)):
        hit = _party_in(words)
        rows = listing()
        if hit:
            rows = [r for r in rows if r["party"]["id"] == hit[0]["id"]]
        if not rows:
            return [Reply("Abhi koi shabd seekha nahi.", "अभी कोई शब्द सीखा नहीं।",
                          line="owner")]
        parts = [f"{r['party']['display']}: '{r['phrase']}' = {r['spoken']}"
                 + (" (seekh liya)" if r["state"] == "trusted" else
                    f" (seekh rahe, {r['confirms']}/{r['needed']})")
                 for r in rows[:8]]
        return [Reply("; ".join(parts) + ".",
                      f"{say.num_hi(len(rows))} शब्द सीखे हैं, स्क्रीन पर देखिए।",
                      line="owner")]
    return None
