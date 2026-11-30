"""Message intent and the confirm lexicon.

classify(text) -> "order" | "repeat" | "greeting" | "balance" | "other"
is_yes / is_no / is_cancel: a message with any item, number or unit token
is never a plain yes, no or cancel (it is a correction).

All functions take an optional catalogue; without one the seed catalogue
is used to recognise item words.
"""
import re

from .index import analyse, get_index
from .normalise import COUNT_UNITS, SIZE_UNITS, norm
from .numbers import tag
from .parse import PRONOUNS as _PRONOUNS, _family_of, parse_lines
from .seedcat import seed_catalog

YES_CORE = {"haan", "ha", "ji", "jee", "theek", "sahi", "ok", "okay", "yes",
            "yup", "yeah", "bilkul", "done", "confirm", "confirmed", "chalega",
            "thikhai", "hanji", "correct", "perfect", "haanji"}
# "achha" alone is "I see", not "bill it"; with a real yes word it is fine
ACK_ONLY = {"accha", "acha", "achha", "hmm", "hm", "hmmm"}
YES_VERB_PAIRS = {("kar", "do"), ("bhej", "do"), ("kar", "dijiye"),
                  ("bhej", "dijiye"), ("bana", "do"), ("de", "do"),
                  # "book kar do", "likh lo", "order laga do" after a read-back
                  ("book", "kar"), ("book", "karo"), ("buk", "kar"),
                  ("buk", "karo"), ("likh", "lo"), ("likh", "do"),
                  ("laga", "do"), ("lagaa", "do"), ("order", "lagao"),
                  ("pakka", "karo"), ("pakka", "kar"), ("final", "karo"),
                  ("book", "kardo"), ("buk", "kardo")}
YES_FILL = {"hai", "bhaiya", "bhai", "sir", "dada", "please", "plz", "kar",
            "do", "bhej", "dijiye", "karo", "bhejo", "de", "bana", "sab",
            "ekdum", "bas", "to", "toh", "na", "hi", "bhi", "aap", "ye",
            "yeh", "wo", "order", "jaldi", "abhi", "thik", "h", "sahab", "book",
            "buk", "likh", "lo", "laga", "lagaa", "lagao", "pakka", "final",
            "karna", "kardo"} | ACK_ONLY
NO_WORDS = {"nahi", "no", "galat", "mat", "nope", "naa"}
CANCEL_PHRASES = [("cancel",), ("rehne", "do"), ("mat", "bhejo"),
                  ("mat", "bhejna"), ("nahi", "chahiye"), ("order", "cancel")]
REPEAT_RX = re.compile(
    r"\b(repeat|kal wala order|kal wala|pichhli baar|pichli baar|pichhla order|"
    r"pichla order|same as last|same order|last time|wahi order|jaisa pichhli|"
    r"pichhle hafte wala|last order|dobara wahi)\b")
BALANCE_RX = re.compile(
    r"\b(hisab|hisaab|balance|outstanding|udhar|udhaar|baki kitna|baaki kitna|"
    r"kitna dena|payment|khata|khaata|ledger|bakaya|paise kitne|bill kitna)\b")
GREET_RX = re.compile(
    r"^(namaste|namaskar|hello|hi|hii|hey|ram ram|jai shree krishna|"
    r"jai shri krishna|good morning|salaam|salam|kaise ho|pranam|radhe radhe|"
    r"jai mata di|bhaiya|bhai|ji|sat sri akal|\s)+$")


def _cat(catalog):
    return catalog if catalog is not None else seed_catalog()


def has_order_tokens(text: str, catalog=None) -> bool:
    """True when the text holds a number, a unit word or an item word."""
    toks = tag(norm(text).split())
    if any(t.is_num for t in toks):
        return True
    if any(t.text in COUNT_UNITS or t.text in SIZE_UNITS for t in toks):
        # a lone "tin" is a unit word only after a number; ignore it here
        if any(t.text in COUNT_UNITS | SIZE_UNITS and t.text != "tin" for t in toks):
            return True
    an = analyse(toks)
    if an.content:
        fam, _, _ = _family_of(get_index(_cat(catalog)), an.content)
        if fam:
            return True
    return False


def _words(text):
    return norm(text).split()


def _has_phrase(words, phrase):
    m = len(phrase)
    return any(tuple(words[i:i + m]) == phrase for i in range(len(words) - m + 1))


def is_cancel(text: str, catalog=None) -> bool:
    w = _words(text)
    if not w or "baaki" in w or "baki" in w:
        return False
    if not any(_has_phrase(w, p) for p in CANCEL_PHRASES):
        return False
    # "Tide wala cancel" names a line, not the whole order
    rest = [t for t in analyse(tag(w)).content if t not in _PRONOUNS]
    if rest:
        return False
    return not has_order_tokens(text, catalog)


def is_yes(text: str, catalog=None) -> bool:
    w = _words(text)
    if not w or text.strip().endswith("?"):     # "haan?" asks, it does not agree
        return False
    if any(x in NO_WORDS for x in w):
        return False
    core = any(x in YES_CORE for x in w) or any(
        (w[i], w[i + 1]) in YES_VERB_PAIRS for i in range(len(w) - 1))
    if not core:
        return False
    if not all(x in YES_CORE or x in YES_FILL for x in w):
        return False
    return not has_order_tokens(text, catalog)


def is_no(text: str, catalog=None) -> bool:
    w = _words(text)
    if not w:
        return False
    if not any(x in NO_WORDS or (x == "na" and len(w) == 1) for x in w):
        return False
    if is_cancel(text, catalog):
        return False
    if any(_has_phrase(w, p) for p in CANCEL_PHRASES):
        return False
    return not has_order_tokens(text, catalog)


def classify(text: str, catalog=None) -> str:
    s = norm(text)
    if not s:
        return "other"
    if REPEAT_RX.search(s):
        return "repeat"
    lines = parse_lines(text, _cat(catalog))
    # "Maggi do peti, aur hisaab bhi batana": naming an item makes it an order
    if BALANCE_RX.search(s) and not any(l["family"] for l in lines):
        return "balance"
    if any(l["family"] or l["qty"] is not None for l in lines):
        return "order"
    if GREET_RX.match(s):
        return "greeting"
    return "other"
