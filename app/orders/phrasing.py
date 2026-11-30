"""Say the same thing in a few natural ways, so the bot does not sound like
a tape loop. Only fixed phrases are swapped (greeting, "kaunsa?", read-back
opener and closer, bill done, thanks, not understood); facts, numbers and
buttons are never touched.

The pick is deterministic: a hash of the shop, the order and the turn (how
many messages that shop has sent so far), so a replay of the same chat says
the same words. OC_VARY=0 keeps the first (canonical) phrase every time;
the tests run that way because they check exact text."""
import zlib

from .. import config, db

# (name, where, [(roman, devanagari), ...]); the first pair is what the
# order flow writes, the rest are alternatives with the same meaning.
# where: "start" (text begins with it), "end" (ends with it), "any"
PHRASES = [
    ("greet_hello", "start", [
        ("Namaste ", "नमस्ते "),
        ("Ram Ram ", "राम राम "),
        ("Namaskar ", "नमस्कार "),
    ]),
    ("greet_ask", "any", [
        ("Order bol dijiye, jaise 'Maggi do peti, Parle-G das wala ek peti'.",
         "ऑर्डर बोल दीजिए।"),
        ("Boliye, kya bhejna hai? Jaise 'Maggi do peti'.",
         "बोलिए, क्या भेजना है?"),
        ("Aaj kya chahiye? Bol dijiye, jaise 'Parle-G das wala ek peti'.",
         "आज क्या चाहिए? बोल दीजिए।"),
        ("Haan ji, order bataiye. Jaise 'Maggi do peti'.",
         "हाँ जी, ऑर्डर बताइए।"),
    ]),
    ("which", "any", [
        (" kaunsa? ", " कौन सा चाहिए? "),
        (" mein kaunsa wala? ", " में कौन सा वाला? "),
        (" kaunsa bhejun? ", " कौन सा भेजूँ? "),
    ]),
    ("rb_close_long", "end", [
        ("Itna order sahi hai?", "इतना ऑर्डर सही है?"),
        ("Bas itna hi, pakka?", "बस इतना ही, पक्का?"),
        ("Aur kuch, ya itna pakka kar doon?", "और कुछ, या इतना पक्का कर दूँ?"),
    ]),
    ("rb_close", "end", [
        ("Sahi hai?", "सही है?"),
        ("Theek hai?", "ठीक है?"),
        ("Pakka kar doon?", "पक्का कर दूँ?"),
        ("Bhej doon?", "भेज दूँ?"),
    ]),
    ("bill_done", "start", [
        ("Bill ban gaya.", "बिल बन गया।"),
        ("Ho gaya, bill ban gaya.", "हो गया, बिल बन गया।"),
        ("Bill taiyaar hai.", "बिल तैयार है।"),
    ]),
    ("thanks", "end", [
        ("Dhanyavaad!", "धन्यवाद!"),
        ("Shukriya ji!", "शुक्रिया जी!"),
        ("Bahut dhanyavaad!", "बहुत धन्यवाद!"),
    ]),
    ("not_understood", "start", [
        ("Samajh nahi aaya.", "समझ नहीं आया।"),
        ("Maaf kijiye, samjha nahi.", "माफ़ कीजिए, समझा नहीं।"),
        ("Thoda phir se boliye, samajh nahi aaya.",
         "थोड़ा फिर से बोलिए, समझ नहीं आया।"),
    ]),
    ("got_it", "start", [
        ("Order mil gaya.", "ऑर्डर मिल गया।"),
        ("Order aa gaya.", "ऑर्डर आ गया।"),
        ("Order le liya.", "ऑर्डर ले लिया।"),
    ]),
    ("cancelled", "start", [
        ("Order cancel kar diya.", "ऑर्डर कैंसल कर दिया।"),
        ("Theek hai, order cancel kar diya.", "ठीक है, ऑर्डर कैंसल कर दिया।"),
        ("Order hata diya.", "ऑर्डर हटा दिया।"),
    ]),
]

# said before a read-back ("Gupta ji, 2 peti ..."); "" keeps it plain
RB_OPEN = [("", ""), ("Likh liya. ", "लिख लिया। "), ("Theek hai. ", "ठीक है। "),
           ("Achha ji. ", "अच्छा जी। ")]


def turn(pid: str) -> int:
    try:
        r = db.one("SELECT COUNT(*) AS n FROM message WHERE line = 'order' AND "
                   "(sender = ? OR party_id = ?)", pid, pid)
        return int((r or {}).get("n") or 0)
    except Exception:
        return 0


def choose(name: str, n: int, pid: str, order_id, t: int) -> int:
    return zlib.crc32(f"{name}|{pid}|{order_id or 0}|{t}".encode()) % n


def _swap(s: str, old: str, new: str, where: str) -> str | None:
    if not s or not old:
        return None
    if where == "start" and s.startswith(old):
        return new + s[len(old):]
    if where == "end" and s.endswith(old):
        return s[:-len(old)] + new
    if where == "any" and old in s:
        return s.replace(old, new, 1)
    return None


def vary(reply, pid: str, t: int):
    """Swap the fixed phrases in one reply. Returns the same object."""
    oid = reply.order_id
    for name, where, opts in PHRASES:
        ro0, hi0 = opts[0]
        k = choose(name, len(opts), pid, oid, t)
        if k == 0:
            continue
        ro, hi = opts[k]
        new = _swap(reply.text, ro0, ro, where)
        if new is None:
            continue
        reply.text = new
        new_hi = _swap(reply.hi, hi0, hi, where)
        if new_hi is not None:
            reply.hi = new_hi
    if any(str(b.get("id", "")).startswith("yes:") for b in reply.buttons or []) \
            and not reply.text.startswith(("Order", "Maaf")):
        ro, hi = RB_OPEN[choose("rb_open", len(RB_OPEN), pid, oid, t)]
        reply.text = ro + reply.text
        reply.hi = (hi + reply.hi) if reply.hi else reply.hi
    return reply


def apply(pid: str, replies: list) -> list:
    """Vary every reply that goes back to this shop (not the owner's line)."""
    if not config.VARY:
        return replies
    t = turn(pid)
    for r in replies:
        if r.line == "order" and (r.to in (None, pid)):
            vary(r, pid, t)
    return replies
