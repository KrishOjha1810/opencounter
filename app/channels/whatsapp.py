"""WhatsApp channel over the official Meta WhatsApp Cloud API.

Both lines run on one WhatsApp number; the sender decides the line:
a number in the staff list is the Owner line, a number that belongs to a
party is the Order line, anything else gets a polite "not registered" reply.

Inbound:  GET/POST /webhook/whatsapp. A message is stored and pushed to the
          dashboard exactly like a message typed on the demo phone, then the
          same process() runs (speech, OCR, buttons all unchanged).
Outbound: main.deliver() calls relay() for every reply, so a reply lands on
          the dashboard and on WhatsApp. Only numbers that have written to us
          on WhatsApp (or are mapped in by env) are ever sent to, so the seed
          placeholder numbers never reach Meta.

Proactive messages (low-stock alerts) outside the 24 hour customer service
window need an approved template. This build sends them free-form; Meta
answers error 131047, which is logged and left on the dashboard.
See docs/WHATSAPP.md."""
import asyncio
import hashlib
import hmac
import json
import logging
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .. import config, db
from ..orders.reply import Reply
from . import phones

log = logging.getLogger("opencounter.whatsapp")
router = APIRouter()

BUTTON_TITLE_MAX = 20
ROW_TITLE_MAX = 24
ROW_DESC_MAX = 72
BODY_MAX = 1024
TEXT_MAX = 4096
MAX_BUTTONS = 3
MAX_ROWS = 10
MEDIA_MAX = 16 * 1024 * 1024
OUTSIDE_WINDOW = 131047          # "re-engagement message": 24h window closed
META_HOSTS = ("facebook.com", "fbsbx.com", "whatsapp.net", "fbcdn.net")
EXT = {"audio/ogg": ".ogg", "audio/opus": ".ogg", "audio/mpeg": ".mp3",
       "audio/mp4": ".m4a", "audio/aac": ".aac", "audio/amr": ".amr",
       "audio/wav": ".wav", "audio/x-wav": ".wav", "image/jpeg": ".jpg",
       "image/png": ".png", "image/webp": ".webp"}

_warned = {"secret": False}
_inproc = None
_tasks: set = set()


# ---------- settings ----------

def enabled() -> bool:
    return bool(config.WA_TOKEN and config.WA_PHONE_ID)


def status() -> str:
    return "on" if enabled() else "off"


def _base() -> tuple:
    """(transport or None, graph base url). OC_WA_GRAPH=inproc runs the
    mock Graph API inside this process (tests)."""
    global _inproc
    if config.WA_GRAPH == "inproc":
        if _inproc is None:
            from mockwa.server import app
            _inproc = httpx.ASGITransport(app=app)
        return _inproc, "http://mockwa/v21.0"
    return None, config.WA_GRAPH


def _client(timeout: float = 15.0) -> httpx.AsyncClient:
    tr, _ = _base()
    headers = {"Authorization": f"Bearer {config.WA_TOKEN}"}
    if tr is not None:
        return httpx.AsyncClient(transport=tr, headers=headers, timeout=timeout)
    return httpx.AsyncClient(headers=headers, timeout=timeout)


def _trusted_media_url(url: str) -> bool:
    """The bearer token only goes to Meta (or to the configured graph host,
    which is the mock in tests and local demos)."""
    host = (urlparse(url).hostname or "").lower()
    graph_host = (urlparse(_base()[1]).hostname or "").lower()
    return bool(host) and (host == graph_host or
                           any(host == h or host.endswith("." + h) for h in META_HOSTS))


def masked(phone: str) -> str:
    return (phone[:3] + "*****" + phone[-4:]) if len(phone) > 7 else "***"


# ---------- small tables ----------

def _ensure():
    db.conn().executescript("""
CREATE TABLE IF NOT EXISTS wa_seen(wamid TEXT PRIMARY KEY, at TEXT);
CREATE TABLE IF NOT EXISTS wa_contact(phone TEXT PRIMARY KEY, name TEXT, last_in TEXT);
CREATE TABLE IF NOT EXISTS wa_unknown(phone TEXT PRIMARY KEY, name TEXT,
  first_at TEXT, last_at TEXT, count INTEGER DEFAULT 0, last_type TEXT);
""")


def first_time(wamid: str) -> bool:
    """True once per message id. Meta retries a webhook until it gets a 200,
    and may deliver the same message more than once."""
    if not wamid:
        return True
    _ensure()
    cur = db.conn().execute("INSERT OR IGNORE INTO wa_seen VALUES(?, ?)",
                            (wamid, db.now()))
    return cur.rowcount == 1


def _touch_contact(phone: str, name: str | None):
    _ensure()
    db.run("INSERT INTO wa_contact(phone, name, last_in) VALUES(?,?,?) "
           "ON CONFLICT(phone) DO UPDATE SET name = COALESCE(excluded.name, name), "
           "last_in = excluded.last_in", phone, name, db.now())


def active(phone: str) -> bool:
    """Send only to numbers that wrote to us on WhatsApp, or that the env
    maps in on purpose. Seed placeholders never qualify."""
    if not phone:
        return False
    if phone in phones.mapped():
        return True
    _ensure()
    return db.one("SELECT 1 AS x FROM wa_contact WHERE phone = ?", phone) is not None


def route(phone: str) -> tuple:
    """('owner', phone) for staff, ('order', party_id) for a party, else
    (None, None)."""
    if db.one("SELECT phone FROM staff WHERE phone = ?", phone):
        return "owner", phone
    p = db.one("SELECT id FROM party WHERE phone = ?", phone)
    if p:
        return "order", p["id"]
    return None, None


def recipient(line: str, to: str | None) -> str | None:
    if not to:
        return None
    if line == "order":
        p = db.one("SELECT phone FROM party WHERE id = ?", to)
        return p["phone"] if p and p["phone"] else None
    phone = phones.norm(to)
    return phone if db.one("SELECT phone FROM staff WHERE phone = ?", phone) else None


# ---------- formatting ----------

def clip(text: str, n: int) -> str:
    """Fit text into n characters, cutting at a word boundary when that
    keeps at least half of it, never leaving a dangling comma or bracket."""
    s = " ".join((text or "").split())
    if len(s) <= n:
        return s
    sp = s[:n + 1].rfind(" ")
    out = s[:sp] if sp >= n // 2 else s[:n]
    return out.rstrip(" ,;:([/") or s[:n]


def _unique_titles(labels: list, n: int) -> list:
    out, seen = [], set()
    for lab in labels:
        t = clip(lab, n) or "Option"
        k = 2
        while t.lower() in seen:
            suffix = f" {k}"
            t = clip(lab, n - len(suffix)) + suffix
            k += 1
        seen.add(t.lower())
        out.append(t)
    return out


def build(to_phone: str, text: str, buttons: list | None = None) -> dict:
    """One Cloud API message body for a reply: plain text, up to 3 reply
    buttons, or a list for more options. Button ids are our own ids, so a
    tap comes back as exactly what the web button sends."""
    to = to_phone.lstrip("+")
    head = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
    buttons = [b for b in (buttons or []) if b.get("id")]
    if not buttons:
        return {**head, "type": "text",
                "text": {"body": (text or "")[:TEXT_MAX], "preview_url": False}}
    body = clip(text, BODY_MAX) if len(text or "") > BODY_MAX else (text or "Chuniye:")
    if len(buttons) <= MAX_BUTTONS:
        titles = _unique_titles([b.get("label") or b["id"] for b in buttons],
                                BUTTON_TITLE_MAX)
        return {**head, "type": "interactive", "interactive": {
            "type": "button", "body": {"text": body},
            "action": {"buttons": [{"type": "reply",
                                    "reply": {"id": b["id"][:256], "title": t}}
                                   for b, t in zip(buttons, titles)]}}}
    if len(buttons) > MAX_ROWS:
        log.warning("WhatsApp list holds %d rows; %d dropped", MAX_ROWS,
                    len(buttons) - MAX_ROWS)
        buttons = buttons[:MAX_ROWS]
    labels = [b.get("label") or b["id"] for b in buttons]
    titles = _unique_titles(labels, ROW_TITLE_MAX)
    rows = []
    for b, t, lab in zip(buttons, titles, labels):
        row = {"id": b["id"][:200], "title": t}
        if t != " ".join(lab.split()):
            row["description"] = clip(lab, ROW_DESC_MAX)
        rows.append(row)
    return {**head, "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body},
        "action": {"button": "Chuniye", "sections": [{"title": "Options", "rows": rows}]}}}


# ---------- audio ----------

def wav_to_ogg(src: Path, dst: Path) -> bool:
    """Our WAV to OGG/Opus mono 48 kHz (what WhatsApp plays as a voice
    note). PyAV first, then ffmpeg, else False (text only)."""
    try:
        import av
        with av.open(str(src)) as inp, av.open(str(dst), "w", format="ogg") as out:
            st = out.add_stream("libopus", rate=48000, layout="mono")
            st.bit_rate = 32000
            res = av.AudioResampler(format="s16", layout="mono", rate=48000)
            for frame in inp.decode(audio=0):
                for f in res.resample(frame):
                    for p in st.encode(f):
                        out.mux(p)
            for f in res.resample(None):
                for p in st.encode(f):
                    out.mux(p)
            for p in st.encode(None):
                out.mux(p)
        return dst.exists() and dst.stat().st_size > 0
    except Exception as e:
        log.info("PyAV opus encode failed (%s); trying ffmpeg", e)
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    for codec in (["-c:a", "libopus"], ["-c:a", "opus", "-strict", "-2"]):
        try:
            r = subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(src),
                                "-ac", "1", "-ar", "48000", *codec, "-b:a", "32k",
                                str(dst)], capture_output=True, timeout=30)
            if r.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
                return True
        except Exception:
            pass
    return False


# ---------- Graph API calls ----------

async def _post_message(body: dict) -> dict:
    """Send one message. Returns {"ok", "id"?, "code"?}. Never raises for a
    Meta error; never logs the token."""
    _, base = _base()
    try:
        async with _client() as c:
            res = await c.post(f"{base}/{config.WA_PHONE_ID}/messages", json=body)
    except httpx.HTTPError as e:
        log.warning("WhatsApp send failed: %s", type(e).__name__)
        return {"ok": False, "code": None}
    if res.status_code < 400:
        msgs = (res.json() or {}).get("messages") or [{}]
        return {"ok": True, "id": msgs[0].get("id")}
    try:
        err = res.json().get("error", {})
    except ValueError:
        err = {}
    code = err.get("code")
    to = "+" + str(body.get("to", ""))
    if code == OUTSIDE_WINDOW:
        log.warning("WhatsApp: 24 hour window closed for %s; message kept on the "
                    "dashboard only (needs an approved template)", masked(to))
        db.event("wa_outside_window", {"to": masked(to), "type": body.get("type")})
        from .. import main
        await main.send("alert", {"text": "WhatsApp: 24 ghante ki window band hai, "
                                          f"message sirf dashboard par ({masked(to)})"})
    else:
        log.warning("WhatsApp send failed: HTTP %s code %s: %s", res.status_code,
                    code, (err.get("message") or "")[:200])
        db.event("wa_send_failed", {"to": masked(to), "code": code,
                                    "status": res.status_code})
    return {"ok": False, "code": code}


async def upload_audio(ogg: Path) -> str | None:
    return await upload_media(ogg, "audio/ogg")


async def upload_media(path: Path, mime: str) -> str | None:
    _, base = _base()
    try:
        async with _client(30) as c:
            res = await c.post(f"{base}/{config.WA_PHONE_ID}/media",
                               data={"messaging_product": "whatsapp", "type": mime},
                               files={"file": (path.name, path.read_bytes(), mime)})
    except httpx.HTTPError as e:
        log.warning("WhatsApp media upload failed: %s", type(e).__name__)
        return None
    if res.status_code >= 400:
        log.warning("WhatsApp media upload failed: HTTP %s", res.status_code)
        return None
    return (res.json() or {}).get("id")


async def download(media_id: str, folder: Path, prefix: str) -> Path | None:
    """Fetch an inbound voice note or photo: look up the media url, then
    download it with the bearer token."""
    if not media_id or not enabled():
        return None
    _, base = _base()
    try:
        async with _client(30) as c:
            meta = await c.get(f"{base}/{media_id}")
            if meta.status_code != 200:
                log.warning("WhatsApp media lookup failed: HTTP %s", meta.status_code)
                return None
            info = meta.json()
            url = info.get("url") or ""
            if not _trusted_media_url(url):
                log.warning("WhatsApp media url host not trusted; skipped")
                return None
            r = await c.get(url)
    except httpx.HTTPError as e:
        log.warning("WhatsApp media download failed: %s", type(e).__name__)
        return None
    if r.status_code != 200 or not r.content or len(r.content) > MEDIA_MAX:
        log.warning("WhatsApp media download failed: HTTP %s", r.status_code)
        return None
    mime = (info.get("mime_type") or r.headers.get("content-type") or "").split(";")[0].strip()
    path = folder / f"{prefix}-{uuid.uuid4().hex[:10]}{EXT.get(mime, '.bin')}"
    path.write_bytes(r.content)
    return path


async def mark_read(wamid: str):
    if enabled() and wamid:
        await _post_message({"messaging_product": "whatsapp", "status": "read",
                             "message_id": wamid})


# ---------- outbound ----------

async def send_reply(phone: str, text: str, buttons: list | None = None,
                     audio: str | None = None) -> bool:
    """Voice note first (when there is one), then the text bubble with its
    buttons, so the buttons sit at the bottom of the chat."""
    if not enabled():
        return False
    if audio:
        src = config.AUDIO_DIR / audio
        ogg = src.with_suffix(".ogg")
        try:
            ok = src.exists() and await asyncio.to_thread(wav_to_ogg, src, ogg)
            mid = await upload_audio(ogg) if ok else None
        finally:
            ogg.unlink(missing_ok=True)
        if mid:
            res = await _post_message({"messaging_product": "whatsapp",
                                       "recipient_type": "individual",
                                       "to": phone.lstrip("+"), "type": "audio",
                                       # voice: shows as a voice note, not a file
                                       "audio": {"id": mid, "voice": True}})
            if not res["ok"] and res.get("code") == OUTSIDE_WINDOW:
                return False
    res = await _post_message(build(phone, text, buttons))
    return res["ok"]


async def send_document(phone: str, name: str, caption: str,
                        filename: str | None = None) -> bool:
    """The bill PDF as a WhatsApp document, with the reply as its caption.
    filename overrides the 'Bill-<no>.pdf' name (a purchase order)."""
    path = config.UPLOAD_DIR / name
    mid = await upload_media(path, "application/pdf") if path.exists() else None
    if not mid:
        return (await _post_message(build(phone, caption)))["ok"]
    no = name.split("-")[1] if name.count("-") >= 2 else ""
    if filename is None and name.startswith("po-") and name.count("-") >= 2:
        filename = name[3:].rsplit("-", 1)[0] + ".pdf"      # PO-20261129-0001.pdf
    res = await _post_message({"messaging_product": "whatsapp",
                               "recipient_type": "individual",
                               "to": phone.lstrip("+"), "type": "document",
                               "document": {"id": mid, "caption": clip(caption, 1024),
                                            "filename": filename or f"Bill-{no or 'copy'}.pdf"}})
    return res["ok"]


async def relay(line: str, to: str | None, r: Reply, audio: str | None = None):
    """Called by main.deliver() for every reply. No-op when the channel is
    off or the recipient has never used WhatsApp. Never raises."""
    if not enabled():
        return
    try:
        phone = recipient(line, to)
        if phone and active(phone):
            if r.document:
                await send_document(phone, r.document, r.text)
            else:
                await send_reply(phone, r.text, r.buttons, audio)
    except Exception:
        log.exception("WhatsApp relay failed")


# ---------- inbound ----------

def messages_in(payload: dict) -> list:
    """[(message, profile name)] from a webhook body. Status callbacks
    (sent, delivered, read, failed) carry no messages and are skipped."""
    out = []
    for entry in payload.get("entry") or []:
        for ch in entry.get("changes") or []:
            if ch.get("field", "messages") != "messages":
                continue
            v = ch.get("value") or {}
            pid = (v.get("metadata") or {}).get("phone_number_id")
            if pid and config.WA_PHONE_ID and str(pid) != str(config.WA_PHONE_ID):
                continue                    # another number on the same app
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name")
                     for c in v.get("contacts") or []}
            for m in v.get("messages") or []:
                out.append((m, names.get(m.get("from"))))
    return out


def signature_ok(raw: bytes, header: str | None) -> bool:
    secret = config.WA_APP_SECRET
    if not secret:
        if not _warned["secret"]:
            log.warning("OC_WA_APP_SECRET is not set: WhatsApp webhook signatures "
                        "are NOT checked. Set it before going live.")
            _warned["secret"] = True
        return True
    if not header or not header.startswith("sha256="):
        return False
    want = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header[7:].strip().lower())


async def _say(line: str, sender: str, inbound: dict, text: str):
    """Store the inbound message for the dashboard, then answer with a
    canned line through the normal delivery path."""
    from .. import main
    await main.send("message", main.msg_json(inbound))
    await main.deliver([Reply(text)], line, sender, time.time())


async def _unknown(phone: str, name: str | None, m: dict):
    from .. import main
    _ensure()
    mtype = m.get("type")
    db.run("INSERT INTO wa_unknown(phone, name, first_at, last_at, count, last_type) "
           "VALUES(?,?,?,?,1,?) ON CONFLICT(phone) DO UPDATE SET "
           "name = COALESCE(excluded.name, name), last_at = excluded.last_at, "
           "count = count + 1, last_type = excluded.last_type",
           phone, name, db.now(), db.now(), mtype)
    db.event("wa_unknown", {"phone": phone, "name": name, "type": mtype})
    text = ((m.get("text") or {}).get("body") or f"({mtype})")[:500]
    main.store("order", f"wa:{phone}", "in", "text", text)
    await main.send("alert", {"text": f"WhatsApp: anjaan number {masked(phone)}"
                                      f"{' (' + name + ')' if name else ''} ne message bheja"})
    await send_reply(phone, "Namaste! Yeh number abhi hamare paas registered nahi "
                            "hai. Order ke liye dukaan par apna number judwa "
                            "lijiye, phir yahin message kijiye.")


async def handle(m: dict, name: str | None = None):
    """One inbound WhatsApp message, start to finish."""
    from .. import main
    phone = phones.norm(m.get("from"))
    if not phone:
        return
    _touch_contact(phone, name)
    t = asyncio.create_task(mark_read(m.get("id")))     # blue ticks
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    line, sender = route(phone)
    if line is None:
        return await _unknown(phone, name, m)

    mtype = m.get("type")
    if mtype in ("reaction", "system"):          # an emoji on a bubble, a number change
        return
    kind, text, shown, button = "text", "", "", None
    audio_path, image = None, None
    if mtype == "text":
        text = shown = (m.get("text") or {}).get("body", "")
    elif mtype in ("audio", "voice"):
        kind = "audio"
        audio_path = await download((m.get(mtype) or {}).get("id"), config.AUDIO_DIR, "in-wa")
        if audio_path is None:
            row = main.store(line, sender, "in", "text", "(voice note)")
            return await _say(line, sender, row, "Voice note nahi mil paya, "
                                                 "ek baar phir bhejiye.")
    elif mtype == "image" or (mtype == "document" and str(
            (m.get("document") or {}).get("mime_type", "")).startswith("image/")):
        media = m.get(mtype) or {}
        shown = media.get("caption") or ""
        if line != "owner":
            row = main.store(line, sender, "in", "text", shown or "(photo)")
            return await _say(line, sender, row, "Photo nahi samajh paaye. Order "
                                                 "ke liye voice note ya message bhejiye.")
        kind = "image"
        path = await download(media.get("id"), config.UPLOAD_DIR, "img-wa")
        if path is None:
            row = main.store(line, sender, "in", "text", shown or "(photo)")
            return await _say(line, sender, row, "Photo nahi mil payi, ek baar "
                                                 "phir bhejiye.")
        image = (path.name, str(path))
    elif mtype == "interactive":
        it = m.get("interactive") or {}
        rep = it.get(it.get("type") or "") or {}
        kind, button, shown = "button", rep.get("id"), rep.get("title") or ""
    elif mtype == "button":                     # quick reply on a template
        b = m.get("button") or {}
        kind, button, shown = "button", b.get("payload"), b.get("text") or ""
    else:
        row = main.store(line, sender, "in", "text", f"({mtype})")
        return await _say(line, sender, row, "Yeh message samajh nahi aaya. "
                                             "Voice note ya text bhejiye.")
    if kind == "button" and not button:
        return
    row = main.store(line, sender, "in", kind, shown,
                     audio=audio_path.name if audio_path else None,
                     image=image[0] if image else None)
    await main.process(row, kind, text, button, audio_path, image)


async def handle_all(items: list):
    for m, name in items:
        try:
            await handle(m, name)
        except Exception:
            log.exception("WhatsApp inbound failed")


# ---------- routes ----------

@router.get("/webhook/whatsapp")
async def verify(request: Request):
    q = request.query_params
    token = q.get("hub.verify_token") or ""
    if (q.get("hub.mode") == "subscribe" and config.WA_VERIFY_TOKEN
            and hmac.compare_digest(token, config.WA_VERIFY_TOKEN)):
        return PlainTextResponse(q.get("hub.challenge") or "")
    return PlainTextResponse("forbidden", status_code=403)


@router.post("/webhook/whatsapp")
async def webhook(request: Request, background: BackgroundTasks):
    raw = await request.body()
    if not signature_ok(raw, request.headers.get("x-hub-signature-256")):
        return PlainTextResponse("bad signature", status_code=403)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return PlainTextResponse("bad json", status_code=400)
    fresh = [(m, n) for m, n in messages_in(payload) if first_time(m.get("id"))]
    if fresh:
        background.add_task(handle_all, fresh)
    return JSONResponse({"ok": True, "accepted": len(fresh)})
