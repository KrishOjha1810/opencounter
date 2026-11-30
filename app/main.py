"""OpenCounter web server: the demo chat for both lines, the desk, the
stock book and the Tally panel, over one HTTP API and one WebSocket."""
import asyncio
import json
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect

from . import auth, catalog, config, db, samples
from .channels import whatsapp
from .ops import api as ops_api, dispatch as ops_dispatch, summary as ops_summary
from .ops import tallyops as ops_tally
from .orders import nudge, owner, service, state, vocab
from .orders.reply import Reply
from .speech import stt, tts
from .stock import book
from .tally import client

CLIENTS: set = set()
HEALTH = {"ocr": "loading", "tally": "down"}


# ---------- serialising ----------

def audio_url(name):
    return f"/media/audio/{name}" if name else None


def bill_pdf(m: dict) -> str | None:
    """A bill copy image has its PDF next to it in uploads."""
    img = m["image"] or ""
    if img.startswith(("bill-", "po-")) and img.endswith(".png"):
        pdf = img[:-4] + ".pdf"
        if (config.UPLOAD_DIR / pdf).exists():
            return f"/media/uploads/{pdf}"
    return None


def msg_json(m: dict) -> dict:
    return {"id": m["id"], "line": m["line"], "sender": m["sender"],
            "direction": m["direction"], "kind": m["kind"], "text": m["text"],
            "audio_url": audio_url(m["audio"]),
            "image_url": f"/media/uploads/{m['image']}" if m["image"] else None,
            "buttons": json.loads(m["buttons"] or "[]"),
            "document_url": bill_pdf(m),
            "order_id": m["order_id"], "purchase_id": m["purchase_id"],
            "created_at": m["created_at"], "transcript_ms": m["stt_ms"]}


def order_json(oid: int) -> dict:
    o = db.one("SELECT * FROM orders WHERE id = ?", oid)
    cat = catalog.by_id()
    p = db.one("SELECT id, display FROM party WHERE id = ?", o["party_id"])
    lines = []
    for l in service.lines_of(oid):
        opts = (l["options"] or {}).get("items") or []
        lines.append({"id": l["id"], "phrase": l["phrase"], "item_id": l["item_id"],
                      "item_name": cat[l["item_id"]]["tally_name"] if l["item_id"] else None,
                      "spoken": cat[l["item_id"]]["spoken"] if l["item_id"] else None,
                      "qty": l["qty"], "unit": l["unit"], "base_qty": l["base_qty"],
                      "rate": l["rate"], "amount": l["amount"],
                      "confidence": l["confidence"], "status": l["status"],
                      "options": [{"item_id": i, "spoken": cat[i]["spoken"]} for i in opts],
                      "question": (l["options"] or {}).get("kind"),
                      "note": l["note"]})
    return {"id": o["id"], "ref": o["ref"], "party": p, "state": o["state"],
            "total": o["total"], "attention": json.loads(o["attention"] or "[]"),
            "bill_no": o["bill_no"], "transcript": o["transcript"],
            "audio_url": audio_url(o["audio"]), "created_at": o["created_at"],
            "billed_at": o["billed_at"], "lines": lines,
            "tally_status": o["tally_status"], "tally_error": o["tally_error"],
            "tally_voucher": o["tally_voucher"], "dispatch": ops_dispatch.state_of(oid),
            "pdf_url": _order_pdf(oid)}


def _order_pdf(oid: int) -> str | None:
    """The latest bill PDF sent for this order, for the owner app's "Bill" link."""
    m = db.one("SELECT * FROM message WHERE order_id = ? AND image IS NOT NULL "
               "ORDER BY id DESC LIMIT 1", oid)
    return bill_pdf(m) if m else None


def purchase_json(pid: int) -> dict:
    p = db.one("SELECT * FROM purchase WHERE id = ?", pid)
    cat = catalog.by_id()
    sup = db.one("SELECT id, display FROM supplier WHERE id = ?", p["supplier_id"])
    lines = []
    for l in owner.plines(pid):
        lines.append({"id": l["id"], "raw_text": l["raw_text"], "item_id": l["item_id"],
                      "item_name": cat[l["item_id"]]["tally_name"] if l["item_id"] else None,
                      "qty": l["qty"], "unit": l["unit"], "base_qty": l["base_qty"],
                      "rate": l["rate"], "amount": l["amount"],
                      "confidence": l["confidence"], "note": l["note"],
                      "candidates": [{"item_id": c["item_id"],
                                      "item_name": cat[c["item_id"]]["tally_name"],
                                      "score": c.get("score")}
                                     for c in l["candidates"] if c["item_id"] in cat]})
    total_ok = (p["printed_total"] is None or
                abs((p["printed_total"] or 0) - (p["total"] or 0)) <= 2)
    return {"id": p["id"], "ref": p["ref"], "supplier": sup, "source": p["source"],
            "image_url": f"/media/uploads/{p['image']}" if p["image"] else None,
            "state": p["state"], "total": p["total"], "printed_total": p["printed_total"],
            "total_ok": total_ok, "ocr_ms": p["ocr_ms"], "lines": lines,
            "tally_status": p["tally_status"], "tally_error": p["tally_error"],
            "invoice_no": p["supplier_invoice_no"], "created_at": p["created_at"]}


def voucher_json(v: dict) -> dict:
    vno = None
    if v.get("response"):
        r = client.parse(v["response"])
        vno = r.get("voucher_no")
    kind = ops_tally.label(v["kind"]) or {"sale": "Sales", "receipt": "Receipt"}.get(v["kind"], "Purchase")
    return {"id": v["id"], "kind": kind,
            "ref_id": v["ref_id"], "remote_id": v["remote_id"], "status": v["status"],
            "voucher_no": vno, "error": v["last_error"], "xml": v["xml"],
            "response": v["response"], "created_at": v["created_at"]}


# ---------- broadcasting ----------

async def send(type_: str, data):
    dead = []
    for ws in list(CLIENTS):
        try:
            await ws.send_text(json.dumps({"type": type_, "data": data},
                                          ensure_ascii=False, default=str))
        except Exception:
            dead.append(ws)
    for ws in dead:
        CLIENTS.discard(ws)


async def push_state(order_ids=(), purchase_ids=(), stock_all=True):
    if not CLIENTS:
        return              # nobody is watching: skip building the frames
    for oid in dict.fromkeys(i for i in order_ids if i):
        await send("order", order_json(oid))
    for pid in dict.fromkeys(i for i in purchase_ids if i):
        await send("purchase", purchase_json(pid))
    if stock_all:
        await send("stock", book.rows())
    await send_udhaar()
    await send("ops", ops_api.ops_state())      # POs, returns, to pack
    await send("words", vocab.listing())     # the shop's learned words
    for v in client.vouchers(5)[::-1]:
        await send("tally", voucher_json(v))


async def send_udhaar():
    """Outstanding per party and open payment claims, for the desk."""
    from .orders import udhaar
    await send("udhaar", udhaar.snapshot())


def store(line, sender, direction, kind, text="", audio=None, image=None,
          buttons=None, order_id=None, purchase_id=None, stt_ms=None) -> dict:
    mid = db.run("INSERT INTO message(line, sender, direction, kind, text, audio, "
                 "image, buttons, order_id, purchase_id, stt_ms, created_at) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", line, sender, direction, kind,
                 text, audio, image, json.dumps(buttons or []), order_id,
                 purchase_id, stt_ms, db.now())
    return db.one("SELECT * FROM message WHERE id = ?", mid)


async def deliver(replies: list, default_line: str, default_to: str, t0: float):
    oids, pids = [], []
    for r in replies:
        line = r.line or default_line
        to = r.to or default_to
        audio = await asyncio.to_thread(tts.speak, r.hi) if r.hi else None
        kind = "audio" if audio else "image" if r.image else "text"
        m = store(line, to, "out", kind, r.text, audio, image=r.image,
                  buttons=r.buttons, order_id=r.order_id, purchase_id=r.purchase_id)
        await send("message", msg_json(m))
        await whatsapp.relay(line, to, r, audio)    # WhatsApp copy; no-op when off
        if r.alert:
            await send("alert", {"text": r.text, "line": line, "to": to})
        oids.append(r.order_id)
        pids.append(r.purchase_id)
    await push_state(oids, pids)
    return round(time.time() - t0, 2)


LOCKS: dict = {}


async def process(m: dict, kind: str, text: str = "",
                  button: str | None = None, audio_path: Path | None = None,
                  image: tuple | None = None):
    """One inbound message, start to finish. Messages from one sender are
    handled one at a time, in order."""
    line, sender = m["line"], m["sender"]
    lock = LOCKS.setdefault((line, sender), asyncio.Lock())
    async with lock:
        await _process(m, line, sender, kind, text, button, audio_path, image)


async def _process(m, line, sender, kind, text, button, audio_path, image):
    t0 = time.time()
    audio_name = audio_path.name if audio_path else None
    await send("message", msg_json(m))
    stt_ms = None
    try:
        if kind == "audio" and audio_path:
            try:
                text, stt_ms = await asyncio.to_thread(stt.transcribe, audio_path)
            except Exception:
                text, stt_ms = "", None     # unreadable audio: ask again below
            db.run("UPDATE message SET text = ?, stt_ms = ? WHERE id = ?", text,
                   stt_ms, m["id"])
            m = db.one("SELECT * FROM message WHERE id = ?", m["id"])
            await send("message", msg_json(m))
        if line == "order":
            replies = await service.on_message(sender, text, button,
                                               audio=audio_name)
        else:
            replies = await owner.on_message(sender, text, button, image)
    except Exception as e:  # never leave the chat silent
        import traceback
        traceback.print_exc()
        replies = [Reply("Kuch gadbad ho gayi, ek baar phir bhejiye.",
                         "कुछ गड़बड़ हो गई, एक बार फिर भेजिए।")]
        db.event("error", {"error": str(e)})
    if m.get("order_id") is None and replies and replies[0].order_id:
        db.run("UPDATE message SET order_id = ? WHERE id = ?", replies[0].order_id,
               m["id"])
    secs = await deliver(replies, line, sender, t0)
    await send("timing", {"seconds": secs, "stt_ms": stt_ms, "line": line})


# ---------- app ----------

async def tally_retry_loop():
    while True:
        await asyncio.sleep(15)
        try:
            up = await client.up()
            HEALTH["tally"] = "up" if up else "down"
            await send("health", health())
            if not up:
                continue
            for row in db.q("SELECT id FROM tally_outbox WHERE status = 'queued'"):
                res = await client.deliver(row["id"])
                if res["kind"] == "receipt":
                    from . import udhaar_api
                    udhaar_api.payment_tally(res)
                    await send_udhaar()
                    continue
                if ops_tally.record(res):          # a PO or a credit note
                    await send("ops", ops_api.ops_state())
                    continue
                tbl = "orders" if res["kind"] == "sale" else "purchase"
                db.run(f"UPDATE {tbl} SET tally_status = ?, tally_voucher = ?, "
                       "tally_error = ? WHERE id = ?", res["status"],
                       str(res.get("voucher_no") or ""), res.get("error", ""),
                       res["ref_id"])
                await push_state([res["ref_id"]] if tbl == "orders" else [],
                                 [res["ref_id"]] if tbl == "purchase" else [],
                                 stock_all=False)
        except Exception:
            pass


def warm():
    stt.load()
    tts.load()
    try:
        from .ocr import pipeline
        if hasattr(pipeline, "warm"):
            pipeline.warm()
        HEALTH["ocr"] = "ready"
    except Exception:
        HEALTH["ocr"] = "off"


@asynccontextmanager
async def lifespan(app):
    db.init()
    asyncio.get_event_loop().run_in_executor(None, warm)
    HEALTH["tally"] = "up" if await client.up() else "down"
    task = asyncio.create_task(tally_retry_loop())
    evening = asyncio.create_task(ops_summary.loop(deliver))   # daily summary
    morning = asyncio.create_task(nudge.loop(deliver))         # restock reminders
    yield
    task.cancel()
    evening.cancel()
    morning.cancel()


app = FastAPI(title=config.NAME, lifespan=lifespan)


@app.middleware("http")
async def guard(request: Request, call_next):
    """Every /api route needs a login, except health, bootstrap and the
    login and setup routes themselves. The WhatsApp webhook and media are
    outside /api and stay open."""
    user = auth.user_from_cookies(request.cookies)
    request.state.user = user
    path = request.url.path
    if path.startswith("/api/") and not auth.is_public(path):
        if not user:
            return JSONResponse({"detail": "Pehle login kariye"}, status_code=401)
        if user["role"] != "owner" and auth.owner_only(request.method, path):
            return JSONResponse({"detail": "Yeh sirf malik kar sakte hain"},
                                status_code=403)
    return await call_next(request)


def health() -> dict:
    return {"stt": stt.STATUS["stt"], "tts": tts.STATUS["tts"],
            "voice": tts.STATUS.get("engine", ""),
            "ocr": HEALTH["ocr"], "tally": HEALTH["tally"],
            "whatsapp": whatsapp.status()}


def button_label(line: str, sender: str, button_id: str | None) -> str:
    """The label of the button tapped, from the newest bot message that
    offered it, so the chat shows what was chosen (also after a reload)."""
    if not button_id:
        return ""
    for r in db.q("SELECT buttons FROM message WHERE line = ? AND sender = ? "
                  "AND direction = 'out' AND buttons LIKE ? ORDER BY id DESC "
                  "LIMIT 3", line, sender, f'%"{button_id}"%'):
        for b in json.loads(r["buttons"] or "[]"):
            if b.get("id") == button_id:
                return b.get("label", "")
    return ""


@app.get("/api/health")
async def api_health():
    return health()


@app.get("/api/bootstrap")
async def bootstrap(request: Request):
    from .seed import data
    who = auth.auth_state(request)
    if not who["user"]:
        # logged out: only what the login screen needs
        return {"name": config.NAME, "company": {"name": data.COMPANY.get("name", "")},
                "auth": who, "parties": [], "staff": [],
                "samples": {"notes": [], "bills": []}, "settings": {}}
    bills = sorted((config.SAMPLES / "bills").glob("*.png"))
    return {"name": config.NAME, "company": data.COMPANY, "auth": who,
            "parties": db.q("SELECT id, display, spoken, phone, credit_limit, "
                            "outstanding FROM party"),
            "staff": db.q("SELECT phone, name, role FROM staff"),
            "samples": {
                "notes": [{"id": n[0], "line": n[1], "label": n[2], "text": n[3],
                           "audio_url": f"/media/samples/notes/{n[0]}.wav"
                           if (config.SAMPLES / "notes" / f"{n[0]}.wav").exists() else None}
                          for n in samples.NOTES],
                "bills": [{"id": b.stem, "label": b.stem.replace("_", " "),
                           "image_url": f"/media/samples/bills/{b.name}"} for b in bills]},
            "settings": {"auto_bill": config.AUTO_BILL,
                         "high_value_cap": config.HIGH_VALUE_CAP,
                         "tally_mode": "mock" if config.TALLY_MODE == "mock" else "real",
                         "tally_voucher": config.TALLY_VOUCHER}}


@app.post("/api/messages")
async def post_message(line: str = Form(...), sender: str = Form(...),
                       kind: str = Form("text"), text: str = Form(""),
                       button_id: str = Form(None), sample_id: str = Form(None),
                       file: UploadFile | None = File(None)):
    if line not in ("order", "owner"):
        raise HTTPException(400, "line must be order or owner")
    audio_path, image = None, None
    if sample_id:
        if not sample_id.replace("_", "").replace("-", "").isalnum():
            raise HTTPException(400, "bad sample id")
        note = next((n for n in samples.NOTES if n[0] == sample_id), None)
        bill = config.SAMPLES / "bills" / f"{sample_id}.png"
        if note:
            src = config.SAMPLES / "notes" / f"{sample_id}.wav"
            if src.exists() and stt.STATUS["stt"] == "ready":
                kind = "audio"
                audio_path = config.AUDIO_DIR / f"in-{uuid.uuid4().hex[:10]}.wav"
                shutil.copy(src, audio_path)
            else:
                kind, text = "text", note[3]
        elif bill.exists():
            kind = "image"
            name = f"bill-{uuid.uuid4().hex[:10]}.png"
            shutil.copy(bill, config.UPLOAD_DIR / name)
            image = (name, str(config.UPLOAD_DIR / name))
        else:
            raise HTTPException(404, "no such sample")
    elif file is not None:
        data = await file.read()
        if len(data) > 15 * 1024 * 1024:
            raise HTTPException(413, "file too large")
        ext = {"audio/webm": ".webm", "audio/mp4": ".m4a", "audio/ogg": ".ogg",
               "audio/wav": ".wav", "audio/x-wav": ".wav", "image/png": ".png",
               "image/jpeg": ".jpg", "image/webp": ".webp"}.get(
            (file.content_type or "").split(";")[0], "")
        ctype = (file.content_type or "").split(";")[0]
        if kind == "image" and not ctype.startswith("image/"):
            raise HTTPException(415, "bill photo must be an image")
        if kind != "image" and not (ctype.startswith("audio/") or ctype == "video/webm"
                                    or ctype == "application/octet-stream"):
            raise HTTPException(415, "voice note must be audio")
        if kind == "image":
            name = f"img-{uuid.uuid4().hex[:10]}{ext or '.jpg'}"
            (config.UPLOAD_DIR / name).write_bytes(data)
            image = (name, str(config.UPLOAD_DIR / name))
        else:
            kind = "audio"
            audio_path = config.AUDIO_DIR / f"in-{uuid.uuid4().hex[:10]}{ext or '.webm'}"
            audio_path.write_bytes(data)
    elif kind == "button":
        text = button_label(line, sender, button_id)
    m = store(line, sender, "in", kind, text if kind != "audio" else "",
              audio=audio_path.name if audio_path else None,
              image=image[0] if image else None)
    # a button carries its id only; the label is for the chat, not the parser
    asyncio.create_task(process(m, kind, "" if kind == "button" else text,
                                button_id, audio_path, image))
    return {"ok": True, "message_id": m["id"]}


@app.get("/api/messages")
async def get_messages(line: str, sender: str):
    return [msg_json(m) for m in db.q(
        "SELECT * FROM message WHERE line = ? AND sender = ? ORDER BY id", line,
        sender)]


@app.get("/api/orders")
async def orders():
    return [order_json(o["id"]) for o in db.q(
        "SELECT id FROM orders WHERE ref NOT LIKE 'OC-SEED%' ORDER BY id DESC "
        "LIMIT 50")]


@app.get("/api/orders/{oid}")
async def order(oid: int):
    if not db.one("SELECT id FROM orders WHERE id = ?", oid):
        raise HTTPException(404)
    return order_json(oid)


@app.post("/api/orders/{oid}/bill")
async def bill_order(oid: int):
    o = db.one("SELECT * FROM orders WHERE id = ?", oid)
    if not o or o["state"] != "needs_attention":
        raise HTTPException(409, "only a needs-attention order can be billed here")
    replies = await service.bill(oid, "desk")
    if db.one("SELECT state FROM orders WHERE id = ?", oid)["state"] != "billed":
        raise HTTPException(409, replies[0].text if replies else "not billed")
    await deliver(replies, "order", o["party_id"], time.time())
    return order_json(oid)


@app.post("/api/orders/{oid}/cancel")
async def cancel_order(oid: int):
    o = db.one("SELECT * FROM orders WHERE id = ?", oid)
    if not o or o["state"] == "billed":
        raise HTTPException(409, "a billed order cannot be cancelled here")
    replies = service.cancel(o, "desk")
    await deliver(replies, "order", o["party_id"], time.time())
    return order_json(oid)


@app.get("/api/purchases")
async def purchases():
    return [purchase_json(p["id"]) for p in db.q(
        "SELECT id FROM purchase ORDER BY id DESC LIMIT 30")]


@app.get("/api/purchases/{pid}")
async def purchase(pid: int):
    if not db.one("SELECT id FROM purchase WHERE id = ?", pid):
        raise HTTPException(404)
    return purchase_json(pid)


@app.post("/api/purchases/{pid}/confirm")
async def confirm_purchase(pid: int):
    p = db.one("SELECT * FROM purchase WHERE id = ?", pid)
    if not p or p["state"] != "reviewing":
        raise HTTPException(409, "not reviewing")
    replies = await owner.confirm_purchase(pid, p["created_by"])
    await deliver(replies, "owner", p["created_by"], time.time())
    return purchase_json(pid)


@app.patch("/api/purchases/{pid}/lines/{lid}")
async def patch_purchase_line(pid: int, lid: int, body: dict):
    l = db.one("SELECT * FROM purchase_line WHERE id = ? AND purchase_id = ?", lid, pid)
    if not l:
        raise HTTPException(404)
    # stock and Tally were written on confirm; a later edit would not reach them
    if db.one("SELECT state FROM purchase WHERE id = ?", pid)["state"] != "reviewing":
        raise HTTPException(409, "not reviewing")
    cat = catalog.by_id()
    l["candidates"] = json.loads(l["candidates"] or "[]")
    l["options"] = None
    if body.get("item_id"):
        if body["item_id"] not in cat:
            raise HTTPException(400, "unknown item")
        it = cat[body["item_id"]]
        l["item_id"] = it["id"]
        unit = body.get("unit") or ("peti" if "peti" in it["units"] else
                                    next(iter(it["units"])))
        if (l.get("unit_raw") or "").upper() in ("PCS", "NOS", "PC") and not body.get("unit"):
            unit = "packet" if "packet" in it["units"] else unit
        l["unit"] = unit
        l["gst_rate"] = l["gst_rate"] if l["gst_rate"] is not None else it["gst_rate"]
    if body.get("qty") is not None:
        l["qty"] = float(body["qty"])
    if l["item_id"]:
        it = cat[l["item_id"]]
        l["base_qty"] = round((l["qty"] or 0) * it["units"].get(l["unit"], 1), 3)
        l["rate"] = round((l["amount"] or 0) / l["base_qty"], 4) if l["base_qty"] else 0
        l["confidence"] = "sure"
        l["note"] = "malik ne theek kiya"
    owner.save_pline(l)
    owner.recalc(pid)
    db.run("UPDATE purchase SET pending_line = NULL WHERE id = ?", pid)
    await send("purchase", purchase_json(pid))
    return purchase_json(pid)


@app.get("/api/stock")
async def stock():
    return book.rows()


@app.get("/api/stock/{item_id}/moves")
async def stock_moves(item_id: str):
    return book.moves(item_id)


@app.get("/api/words")
async def words():
    """Words each shop uses for a pack, learned from its answers."""
    return vocab.listing()


@app.delete("/api/words/{party_id}/{phrase}")
async def forget_word(party_id: str, phrase: str):
    if not vocab.forget(party_id, phrase):
        raise HTTPException(404, "no such learned word")
    await send("words", vocab.listing())
    return {"ok": True}


@app.get("/api/schemes")
async def schemes_list():
    from .orders import schemes
    return schemes.active()


@app.get("/api/tally/vouchers")
async def vouchers():
    return [voucher_json(v) for v in client.vouchers()]


@app.post("/api/tally/mode")
async def tally_mode(body: dict):
    mode = body.get("mode", "ok")
    await client.set_mode(mode)
    HEALTH["tally"] = "up" if await client.up() else "down"
    await send("health", health())
    await send("tally", {"mode": mode})
    return {"mode": mode}


@app.post("/api/nudges/run")
async def run_nudges():
    """Send due restock reminders now (owner only, see auth.OWNER_ONLY)."""
    replies = nudge.run_now()
    for r in replies:
        await deliver([r], "order", r.to, time.time())
    return {"sent": [{"to": r.to, "text": r.text} for r in replies]}


@app.post("/api/demo/reset")
async def demo_reset():
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    state.ASKED.clear()          # an old "haan" must not answer a new id 1
    await client.reset()
    for f in config.AUDIO_DIR.glob("*"):
        f.unlink(missing_ok=True)
    await send("reset", {})
    return {"ok": True}


@app.websocket("/ws")
async def ws(socket: WebSocket):
    if not config.DEMO_MODE and not auth.user_from_cookies(socket.cookies):
        await socket.close(code=4401)
        return
    await socket.accept()
    CLIENTS.add(socket)
    await socket.send_text(json.dumps({"type": "health", "data": health()}))
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        CLIENTS.discard(socket)


# WhatsApp Cloud API webhook (app/channels/whatsapp.py); before the "/" mount.
app.include_router(whatsapp.router)
app.include_router(auth.router)           # login, logout, first-run setup


@app.get("/docs/WHATSAPP.md")
async def whatsapp_doc():
    """The WhatsApp setup guide, linked from the setup wizard."""
    f = config.ROOT / "docs" / "WHATSAPP.md"
    return PlainTextResponse(f.read_text() if f.exists() else "Not found",
                             media_type="text/plain; charset=utf-8")
from . import udhaar_api  # noqa: E402  (desk udhaar and payment claims)
app.include_router(udhaar_api.router)
app.include_router(ops_api.router)        # POs, returns, dispatch, packing, expiry

app.mount("/media/audio", StaticFiles(directory=config.AUDIO_DIR), name="audio")
app.mount("/media/uploads", StaticFiles(directory=config.UPLOAD_DIR), name="uploads")
app.mount("/media/samples", StaticFiles(directory=config.SAMPLES), name="samples")
app.mount("/", StaticFiles(directory=Path(__file__).parent / "web", html=True),
          name="web")
