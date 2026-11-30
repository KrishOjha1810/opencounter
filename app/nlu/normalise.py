"""Text normalisation for Hinglish order messages.

`norm(text)` gives a lower-case Roman string with punctuation removed,
Devanagari transliterated, unit spellings collapsed and common brand
mis-hearings fixed. `norm_breaks(text)` is the same but keeps clause
breaks (commas, full stops, newlines, danda) as a "|" token so the
parser can split lines.
"""
import re
import unicodedata
from functools import lru_cache

# ---------------------------------------------------------------- Devanagari
_DEV_WORDS = {
    "हाँ": "haan", "हां": "haan", "हा": "haan", "जी": "ji", "नहीं": "nahi",
    "नही": "nahi", "ठीक": "theek", "है": "hai", "सही": "sahi", "दो": "do",
    "एक": "ek", "तीन": "teen", "चार": "chaar", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhah", "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das",
    "बीस": "bees", "आधा": "aadha", "डेढ़": "dedh", "डेढ": "dedh", "ढाई": "dhai",
    "सवा": "sawa", "पौने": "paune", "साढ़े": "saadhe", "साढे": "saadhe",
    "पेटी": "peti", "दर्जन": "darjan", "मैगी": "maggi", "मैग्गी": "maggi",
    "पारले": "parle", "पार्ले": "parle", "वाला": "wala", "वाली": "wali",
    "वाले": "wale", "और": "aur", "कैंसल": "cancel", "कैंसिल": "cancel",
    "बोरा": "bora", "बोरी": "bori", "किलो": "kilo", "पैकेट": "packet",
    "लड़ी": "ladi", "लडी": "ladi", "रुपये": "rupaye", "रुपए": "rupaye",
    "भेज": "bhej", "दीजिए": "dijiye", "करो": "karo", "कर": "kar",
    "ओके": "ok", "भैया": "bhaiya", "चीनी": "cheeni", "नमक": "namak",
    "सर्फ": "surf", "सर्फ़": "surf", "कोलगेट": "colgate", "हल्दीराम": "haldiram",
    "बिस्लेरी": "bisleri", "थम्स": "thums", "अप": "up", "कोक": "coke",
    "मत": "mat", "भेजो": "bhejo", "रहने": "rehne", "पुराना": "purana",
    "नया": "naya", "बड़ा": "bada", "छोटा": "chhota", "जीरो": "zero",
    # money, returns, dispatch and owner words (spelled the way the rest of
    # the app matches them, not letter by letter: "kaa" would match nothing)
    "का": "ka", "की": "ki", "के": "ke", "को": "ko", "से": "se", "ने": "ne",
    "कितना": "kitna", "कितने": "kitne", "कितनी": "kitni", "बाकी": "baaki",
    "बाक़ी": "baaki", "मेरा": "mera", "मेरे": "mere", "हिसाब": "hisaab",
    "उधार": "udhaar", "गया": "gaya", "गई": "gayi", "गए": "gaye", "दिया": "diya",
    "दिए": "diye", "दिये": "diye", "दी": "di", "किया": "kiya", "किए": "kiye",
    "भेजे": "bheje", "भेजा": "bheja", "वापस": "wapas", "वापिस": "wapis",
    "माल": "maal", "कब": "kab", "आएगा": "aayega", "आयेगा": "aayega",
    "आएगी": "aayegi", "निकल": "nikal", "निकला": "nikla", "पहुंच": "pahunch",
    "पहुँच": "pahunch", "बना": "bana", "बनाओ": "banao", "ऑर्डर": "order",
    "आर्डर": "order", "बिल": "bill", "यूपीआई": "upi", "कैश": "cash",
    "नकद": "nakad", "लेना": "lena", "लेनी": "leni", "फटे": "phate",
    "टूटे": "toote", "खराब": "kharab", "ख़राब": "kharab", "रेट": "rate",
    "क्या": "kya", "गुप्ता": "gupta", "शर्मा": "sharma", "वर्मा": "verma",
    "सौ": "sau", "हज़ार": "hazaar", "हजार": "hazaar", "बताओ": "batao",
    "याद": "yaad", "दिला": "dila", "भूल": "bhool", "जाओ": "jao", "सब": "sab",
}

_DEV_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u",
               "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o",
               "ऍ": "e"}
_DEV_MATRAS = {"ा": "aa", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri",
               "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e"}
_DEV_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch",
             "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th",
             "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d",
             "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh",
             "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
             "ष": "sh", "स": "s", "ह": "h", "ळ": "l"}
_NUKTA_CONS = {"क": "k", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "dh",
               "फ": "f"}
_VIRAMA, _NUKTA = "्", "़"
_ANUSVARA = {"ं": "n", "ँ": "n", "ः": "h"}
_DEV_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}


def _translit_word(w: str) -> str:
    if w in _DEV_WORDS:
        return _DEV_WORDS[w]
    # syllables: [consonant, vowel or None, schwa?]
    syl = []
    i = 0
    n = len(w)
    while i < n:
        ch = w[i]
        if ch in _DEV_CONS:
            cons = _DEV_CONS[ch]
            i += 1
            if i < n and w[i] == _NUKTA:
                cons = _NUKTA_CONS.get(ch, cons)
                i += 1
            if i < n and w[i] in _DEV_MATRAS:
                syl.append([cons, _DEV_MATRAS[w[i]], False])
                i += 1
            elif i < n and w[i] == _VIRAMA:
                syl.append([cons, "", False])
                i += 1
            else:
                syl.append([cons, "a", True])
        elif ch in _DEV_VOWELS:
            syl.append(["", _DEV_VOWELS[ch], False])
            i += 1
        elif ch in _ANUSVARA:
            if syl:
                syl[-1][1] += _ANUSVARA[ch]
                syl[-1][2] = False
            i += 1
        elif ch in _DEV_DIGITS:
            syl.append([_DEV_DIGITS[ch], "", False])
            i += 1
        else:
            syl.append([ch, "", False])
            i += 1
    # schwa deletion: final, then right to left in V C _ C V context
    if len(syl) > 1 and syl[-1][2]:
        syl[-1][1] = ""
        syl[-1][2] = False
    for k in range(len(syl) - 2, 0, -1):
        if syl[k][2] and syl[k - 1][1] and syl[k + 1][1] and syl[k + 1][0]:
            syl[k][1] = ""
            syl[k][2] = False
    return "".join(c + v for c, v, _ in syl)


def _has_dev(text: str) -> bool:
    return any("ऀ" <= c <= "ॿ" for c in text)


def translit(text: str) -> str:
    """Rough Devanagari to Roman. Non-Devanagari text passes through."""
    if not _has_dev(text):
        return text
    text = text.replace("।", " | ").replace("॥", " | ")
    out = []
    for tok in re.split(r"(\s+)", text):
        if tok and _has_dev(tok):
            # split off any trailing punctuation
            m = re.match(r"^([ऀ-ॿ]+)(.*)$", tok)
            if m:
                out.append(_translit_word(m.group(1)) + m.group(2))
            else:
                out.append("".join(_translit_word(p) if _has_dev(p) else p
                                   for p in re.split(r"([ऀ-ॿ]+)", tok)))
        else:
            out.append(tok)
    return "".join(out)


# ---------------------------------------------------------------- token maps
COUNT_UNITS = {"peti", "dozen", "ladi", "patti", "bora", "katta", "bag",
               "packet", "piece", "botal", "jar", "dibba", "box", "crate",
               "pouch", "tin"}
SIZE_UNITS = {"kilo", "gram", "litre", "ml"}

_TOKEN_MAP = {}


def _add(canon, *variants):
    for v in variants:
        _TOKEN_MAP[v] = canon


_add("peti", "peti", "petee", "pety", "petti", "peeti", "pethi", "petiyan",
     "petiya", "petiyaan", "petiyan", "case", "cases", "carton", "cartons",
     "ctn", "cartoon", "cs", "cfc", "pet", "peti's")
_add("dozen", "dozen", "dozens", "darjan", "darjen", "darzan", "dazan", "dzn",
     "dz", "dozan", "darjun", "darjan's", "drjn")
_add("ladi", "ladi", "laddi", "ladee", "ladiya", "ladiyan", "lari", "laree",
     "ladhi", "ladiyaan")
_add("patti", "patti", "patta", "strip", "strips", "pattiyan")
_add("bora", "bora", "bori", "boriya", "boriyan", "bore", "pota", "boraa")
_add("katta", "katta", "katte", "kattaa", "katah")
_add("bag", "bag", "bags", "thaila")
_add("packet", "packet", "packets", "pkt", "pkts", "paket", "pakit",
     "pakat", "pckt", "packit", "pakite")
_add("piece", "piece", "pieces", "pc", "pcs", "peice", "pis", "nag", "nug",
     "pice", "peace", "piece's")
_add("botal", "botal", "bottle", "bottles", "bottal", "botel", "btl",
     "bothal", "botl", "botle")
_add("jar", "jar", "jars", "barni")
_add("dibba", "dibba", "dabba", "dibbi", "dabbe", "dibbe", "dabbi")
_add("box", "box", "boxes", "bax", "boxs")
_add("crate", "crate", "crates", "karet", "kret", "krate")
_add("pouch", "pouch", "pouches", "pauch")
_add("tin", "tin", "tins", "peepa")
_add("kilo", "kg", "kgs", "kilo", "kilos", "kilogram", "kilograms", "kelo")
_add("gram", "gm", "gms", "gram", "grams", "gramm", "grm", "graam")
_add("ml", "ml", "mls")
_add("litre", "ltr", "ltrs", "litre", "liter", "litres", "liters", "litr",
     "lit", "leetar", "litar", "lt")
_add("rs", "rs", "rupe", "rupay", "rupaye", "rupay", "rupees", "rupee", "rupiya", "rupaiya",
     "rupye", "rupya", "inr")
_add("wala", "wala", "waala", "vala", "vaala", "walla", "valla", "wla")
_add("wali", "wali", "waali", "vali", "vaali")
_add("wale", "wale", "waale", "vale", "vaale")
_add("chhota", "chhota", "chota", "chhotu", "small", "chhote", "chote")
_add("chhoti", "chhoti", "choti")
_add("bada", "bada", "badi", "bade", "big", "large", "bda", "barda")
_add("purana", "purana", "purani", "puraana", "puraani", "purane", "puraane", "old")
_add("naya", "naya", "nayi", "naye", "new", "nya")
_add("nahi", "nahi", "nahin", "nhi", "nai", "nahee", "nahii", "nehi")
_add("theek", "theek", "thik", "thiik", "teek", "tik")
_add("haan", "haan", "han", "haa", "haanji", "haaan")
_add("cancel", "cancel", "cancal", "kensal", "cancil", "cansel", "kancel")
_add("special", "special", "speshal", "spesal", "spcl")
_add("single", "single", "singal", "sinngle")
_add("colgate", "colgate", "kolget", "kolgate", "colget", "kolgaet", "colgat")
_add("surf", "surf", "sarf", "sarph", "sorf")
_add("maggi", "maggi", "megi", "magi", "maggie", "meggi", "magie", "maagi",
     "mggi", "maigi", "maiggi", "meggie", "magee")
_add("aashirvaad", "aashirvaad", "ashirwad", "ashirvad", "aashirwad",
     "asirvad", "aashirvad", "ashirvaad", "aashirwaad")
_add("fortune", "fortune", "forchun", "forchune", "fortun", "forchyun")
_add("monaco", "monaco", "monako", "monacco")
_add("kurkure", "kurkure", "kurkura", "kurkurey", "kurkurae")
_add("lifebuoy", "lifebuoy", "lifeboy", "lifebouy", "lifebuoy's", "laifboy")
_add("dettol", "dettol", "detol", "dettal")
_add("bisleri", "bisleri", "bislery", "bisleree", "bislari")
_add("ghadi", "ghadi", "ghari", "ghadee")
_add("haldiram", "haldiram", "haldiraam", "haldirams")
_add("lays", "lays", "lay's", "lais", "leys")
_add("eclairs", "eclairs", "eclair", "ekler", "eklair", "eclare")
_add("cheeni", "cheeni")
_add("lux", "lux", "lakshy", "laks", "lucks", "laksh", "luks", "lax")
_add("gulabi", "gulabi", "balaabi", "balabi", "galaabi", "gulaabi", "galabi", "gulabee")
_add("kurkure", "corcure", "corkure", "kurkuray", "kurkuri", "korkure")
_add("lays", "lace", "les", "lesh", "laze", "lez")
_add("bisleri", "bijeri", "bisleriy", "bislary", "bisleree", "bislery", "bijleri")
_add("rin", "rin", "rinsa", "reen")
_add("surf", "sirph")
_add("parle", "paarule", "parule", "paarle", "parlay", "parle", "parley", "parlay", "paarle", "parli", "paarley", "paarale", "parale")


def canon_token(t: str) -> str:
    return _TOKEN_MAP.get(t, t)


# phrase level fixes applied to the space-joined token string
_PHRASE_FIXES = [
    (r"\bparliament\b", "parle g"),
    # Whisper hears "Parle-G" as "pahle ji" in quick speech; only before a size
    (r"\b(?:pahle|pehle|pahale|pehale)\s+(?:ji|jee|g)(?=\s+(?:das|paanch|panch|bees|pachaas|\d))", "parle g"),
    (r"\b(?:coque|coak|kok|cok)\b", "coke"),
    (r"\bparle\s+(?:ji|jee|g|gee|z)\b", "parle g"),
    (r"\b(?:parleg|parleji|parlegee|parlejee|parlg)\b", "parle g"),
    (r"\bpaa?r(?:le|ley|ule|ale)(?:ji|jee|gee)\b", "parle g"),
    (r"\b(?:thumbs|thumps|tums|thams|thumb|thumse|thumbse|thamse)\s+up\b", "thums up"),
    (r"\b(?:print|printed|prit|clinik|klinik|cleanic|kline|clinical|clean)\s+plus\b", "clinic plus"),
    (r"\bsirf\s+excel\b", "surf excel"),
    (r"\b(?:thumsup|thumbsup)\b", "thums up"),
    (r"\bhaldi\s+ram\b", "haldiram"),
    (r"\bclinic\s+(?:pilus|plas|plush)\b", "clinic plus"),
    (r"\bclinik\s+plus\b", "clinic plus"),
    (r"\b(?:goodday|gud\s+day|good\s+de)\b", "good day"),
    (r"\b(?:coka|koka|coca)\s+(?:cola|kola)\b", "coca cola"),
    (r"\b(\d+|sau)\s+(?:m\s+l|mla|mal)\b", r"\1 ml"),     # "750 MLA" is 750 ml
    (r"\bek\s+kaam\s+karo\b", " "),
    (r"\bek\s+baat\b", " "),
    (r"\bek\s+dum\b", " "),
    (r"\bnahi\s+nahi\b", "nahi"),
    (r"\bthanks?\s+you\b", " "),
]
_PHRASE_FIXES = [(re.compile(p), r) for p, r in _PHRASE_FIXES]


def _prep(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = translit(text)
    text = text.lower()
    text = text.replace("₹", " rs ")
    text = re.sub(r"(\d+)\s*/-", r"\1 rs", text)
    text = re.sub(r"\brs\.", " rs ", text)
    text = text.replace("'", "").replace("’", "")
    text = re.sub(r"(\d),(\d{3})", r"\1\2", text)          # 1,450 -> 1450
    text = re.sub(r"(\d)\.(\d)", "\\1\x00\\2", text)         # protect decimals
    text = re.sub(r"[\n\r,.;:!?।|]+", " | ", text)
    text = text.replace("\x00", ".")
    text = re.sub(r"(\d+)\s*[x\*]\s*(\d+)", r"\1 x \2", text)
    text = re.sub(r"(\d)\s*g\b", r"\1 gram", text)
    text = re.sub(r"(\d)\s*l\b", r"\1 litre", text)
    text = re.sub(r"(\d)([a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])(\d)", r"\1 \2", text)
    text = re.sub(r"[^a-z0-9.| ]+", " ", text)
    # fused price word from the speech model: "baarahvaala" -> "baarah vaala"
    text = re.sub(r"\b([a-z]{3,}?)(vaala|waala|wala|vala|vaali|waali|wali|vali|vaale|waale|wale|vale)\b",
                  r"\1 \2", text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", text)
    toks = [canon_token(t) for t in text.split()]
    s = " ".join(toks)
    for rx, rep in _PHRASE_FIXES:
        s = rx.sub(rep, s)
    toks = [canon_token(t) for t in s.split()]
    return " ".join(toks)


def norm_breaks(text: str) -> str:
    """Like norm() but keeps clause breaks as a standalone '|' token."""
    s = _prep(text)
    s = re.sub(r"(\|\s*)+", "| ", s).strip()
    return s.strip("| ").strip()


def norm(text: str) -> str:
    """Lower-case Roman form of a message with punctuation removed."""
    return " ".join(t for t in _prep(text).split() if t != "|")


@lru_cache(maxsize=20000)
def skeleton(word: str) -> str:
    """Rough phonetic key: kolget and colgate end up close."""
    s = word.lower()
    s = s.replace("chh", "\x01").replace("ch", "\x01")
    for a, b in (("ph", "f"), ("sh", "s"), ("kh", "k"), ("gh", "g"),
                 ("th", "t"), ("dh", "d"), ("bh", "b"), ("jh", "j"),
                 ("ck", "k"), ("q", "k"), ("c", "k"), ("w", "v"), ("z", "j"),
                 ("x", "ks"), ("ee", "i"), ("oo", "u"), ("y", "i")):
        s = s.replace(a, b)
    s = s.replace("\x01", "ch")
    s = re.sub(r"(.)\1+", r"\1", s)
    if len(s) > 2 and s.endswith("h"):
        s = s[:-1]
    return s
