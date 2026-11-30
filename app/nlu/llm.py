"""Optional small LLM for the messages the rules cannot read.

Used only when the rule system gives up (not an order, not an enquiry, not
udhaar, not any known intent) and for small talk or general questions
("kal dukaan khuli hai?", "kaise ho bhaiya", "rate badha kya?").

What it may do: answer in one or two short spoken Hinglish lines, or, when
the message is really an order said in odd words, rephrase it as a plain
order ("Maggi 12 wala 3 packet"). The server then runs that text through
the normal parser, read-back and "haan" flow.
What it never does: create, change or confirm an order or a bill, quote a
price or stock that is not in the list we give it, or promise delivery.

Provider (OC_LLM_PROVIDER): gemini by default (GEMINI_API_KEY, free tier
from Google AI Studio), or openai for any OpenAI-compatible server (Groq,
a local Ollama: OC_LLM_BASE_URL + OC_LLM_KEY), or anthropic. Off unless
that provider's key (or, for openai, a base URL) is set. Text only, no
audio, no phone numbers. A 429, any error or a slow answer (over
OC_LLM_TIMEOUT seconds) and we fall back silently to the usual reply.
Keys go in headers, never in a URL, and nothing secret is logged."""
import json
import re

import httpx

from .. import catalog, config
from ..seed import data

GEMINI_URL = ("https://generativelanguage.googleapis.com/v1beta/models/"
              "{model}:generateContent")
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
TRANSPORT = None        # tests put an httpx.MockTransport here

# phrases that would mean the model is acting on an order; we drop such a reply
ACTING = re.compile(r"\b(bill ban|bill bana|order pakka|order confirm|confirm kar|"
                    r"bhej diya|dispatch|order book ho|book ho gaya|likh liya)\w*",
                    re.I)
DASHES = str.maketrans({"\u2014": ", ", "\u2013": ", ", "\u2192": " ",
                        "\u2190": " "})


def _key() -> str:
    return {"gemini": config.GEMINI_KEY, "anthropic": config.ANTHROPIC_KEY,
            "openai": config.LLM_KEY}.get(config.LLM_PROVIDER, "")


def enabled() -> bool:
    if config.LLM_PROVIDER == "openai":     # a local Ollama needs no key
        return bool(config.LLM_BASE_URL)
    return bool(_key())


def _stock_word(item_id: str) -> str:
    from ..stock import book
    try:
        n = book.available(item_id)
    except Exception:
        return "pata nahi"
    return "hai" if n > 0 else "khatam"


def items_list() -> str:
    rows = []
    for it in catalog.items():
        rows.append(f"- {it['spoken']} | MRP {it['mrp']:g} | stock: "
                    f"{_stock_word(it['id'])}")
    return "\n".join(rows)


def system_prompt(party: dict) -> str:
    shop = data.COMPANY["name"]
    who = party.get("spoken") or party.get("display") or "ji"
    return f"""You are the voice of {shop}, a wholesale distributor in India. A kirana shopkeeper, {who}, sent a WhatsApp voice note; you see its text (speech to text, so words may be misheard). The normal order system could not understand it, so it came to you.

Items we sell (spoken name | MRP | stock right now):
{items_list()}

Rules:
1. Reply like a friendly Indian distributor on the phone: short spoken Hinglish, one or two short sentences, no lists, no emojis.
2. You can NOT create, change, confirm or cancel an order or a bill. Never say an order is booked, confirmed, billed or sent.
3. Never invent a price, discount, scheme, stock level, delivery time or shop timing. Use only the list above. If you do not know (timings, GST rates, rate changes, delivery), say you will ask the owner (malik) and tell them.
4. If the message is really an order in odd words (for example "Maggi book kar do", "Maggi likh lo", "order lagao Maggi"), put the order in plain words in "order_text", using the spoken names above, with the quantity if they said one (for example "Maggi 12 wala 3 packet"). Do not add a quantity they did not say. The system will read it back and ask them to say haan.
5. Otherwise answer briefly and, if it fits, invite them to say their order.

Answer with JSON only, no other text:
{{"text": "<reply in Latin-script Hinglish>", "hi": "<the same reply in Devanagari, for the Hindi voice>", "order_text": "<plain order or empty>"}}"""


def _parse(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        out = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(out, dict):
        return None
    clean = {k: str(out.get(k) or "").translate(DASHES).strip()[:400]
             for k in ("text", "hi", "order_text")}
    if ACTING.search(clean["text"]):
        clean["text"] = clean["hi"] = ""     # it tried to act on an order
    if not clean["text"] and not clean["order_text"]:
        return None
    return clean



def _request(system: str, text: str) -> tuple[str, dict, dict]:
    """(url, headers, body) for the configured provider."""
    p, model = config.LLM_PROVIDER, config.LLM_MODEL
    if p == "anthropic":
        return ANTHROPIC_URL, {
            "x-api-key": config.ANTHROPIC_KEY,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json"}, {
            "model": model, "max_tokens": 600, "system": system,
            "messages": [{"role": "user", "content": text}],
            "output_config": {"effort": "low"}}
    if p == "openai":
        headers = {"content-type": "application/json"}
        if config.LLM_KEY:
            headers["authorization"] = f"Bearer {config.LLM_KEY}"
        return f"{config.LLM_BASE_URL}/chat/completions", headers, {
            "model": model, "temperature": 0.6, "max_tokens": 300,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": text}]}
    gen = {"temperature": 0.6, "maxOutputTokens": 300,
           "responseMimeType": "application/json"}
    if model.startswith("gemini-2"):
        # 2.5 flash thinks by default and would spend the token budget on it
        gen["thinkingConfig"] = {"thinkingBudget": 0}
    elif model.startswith("gemini-3"):
        # 3.x takes a level instead; "minimal" answers in under a second
        gen["thinkingConfig"] = {"thinkingLevel": "minimal"}
    return GEMINI_URL.format(model=model), {
        "x-goog-api-key": config.GEMINI_KEY,
        "content-type": "application/json"}, {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": gen}


def _answer_text(res: dict) -> str:
    p = config.LLM_PROVIDER
    if p == "anthropic":
        if res.get("stop_reason") == "refusal":
            return ""
        return "".join(b.get("text", "") for b in res.get("content", [])
                       if b.get("type") == "text")
    if p == "openai":
        return res["choices"][0]["message"]["content"] or ""
    return res["candidates"][0]["content"]["parts"][0]["text"]


async def think(text: str, party: dict) -> dict | None:
    """{'text', 'hi', 'order_text'} or None (off, 429, error, timeout, junk)."""
    if not enabled() or not (text or "").strip():
        return None
    try:
        url, headers, body = _request(system_prompt(party), text.strip()[:500])
        async with httpx.AsyncClient(timeout=config.LLM_TIMEOUT,
                                     transport=TRANSPORT) as c:
            r = await c.post(url, headers=headers, json=body)
        if r.status_code != 200:        # 429 on the free tier, 5xx, bad key
            return None
        return _parse(_answer_text(r.json()))
    except Exception:          # network, timeout, odd JSON: the rules answer
        return None
