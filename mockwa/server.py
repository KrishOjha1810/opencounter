"""Mock WhatsApp Cloud API (Graph API) for tests and offline demos. Clearly a
MOCK: it is not Meta and is not affiliated with Meta or WhatsApp.

It records every message the app sends, serves media upload and download,
rejects what the real API rejects for our message shapes (button title over
20 characters, more than 3 buttons, list row title over 24, more than 10
rows, empty body, missing bearer token), and can pretend a recipient's 24
hour window is closed (error 131047).

Run it:   .venv/bin/python -m mockwa.server serve            (port 9100)
App:      OC_WA_GRAPH=http://127.0.0.1:9100/v21.0 OC_WA_TOKEN=dev OC_WA_PHONE_ID=PNID
Inbound:  .venv/bin/python -m mockwa.server send --from +910000000101 --text "Maggi teen packet"
          (signs the webhook with OC_WA_APP_SECRET when it is set)
Sent log: GET http://127.0.0.1:9100/_sent
"""
import argparse
import hashlib
import hmac
import itertools
import json
import os
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

app = FastAPI(title="Mock WhatsApp Graph API (not Meta)")
_ids = itertools.count(1)
STATE = {"sent": [], "read": [], "media": {}, "closed": set()}


def _err(status: int, code: int, message: str, details: str = "") -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": "OAuthException",
                                   "code": code, "error_data": {"details": details},
                                   "fbtrace_id": "MOCK"}}, status_code=status)


def _authed(request: Request) -> bool:
    a = request.headers.get("authorization") or ""
    return a.startswith("Bearer ") and len(a) > len("Bearer ")


def validate(body: dict) -> str:
    """'' if the real API would accept this shape, else the reason."""
    if body.get("messaging_product") != "whatsapp" or not body.get("to"):
        return "messaging_product and to are required"
    t = body.get("type")
    if t == "text":
        b = (body.get("text") or {}).get("body") or ""
        return "" if 0 < len(b) <= 4096 else "text body must be 1 to 4096 characters"
    if t in ("audio", "document", "image"):
        return "" if (body.get(t) or {}).get("id") in STATE["media"] else "unknown media id"
    if t != "interactive":
        return f"unsupported type {t}"
    it = body.get("interactive") or {}
    text = (it.get("body") or {}).get("text") or ""
    if not 0 < len(text) <= 1024:
        return "interactive body must be 1 to 1024 characters"
    action = it.get("action") or {}
    if it.get("type") == "button":
        bs = action.get("buttons") or []
        if not 1 <= len(bs) <= 3:
            return "1 to 3 buttons"
        titles = [b["reply"]["title"] for b in bs]
        if any(not 0 < len(x) <= 20 for x in titles):
            return "button title must be 1 to 20 characters"
        if len(set(titles)) != len(titles):
            return "button titles must be unique"
        if any(not 0 < len(b["reply"]["id"]) <= 256 for b in bs):
            return "button id must be 1 to 256 characters"
        return ""
    if it.get("type") == "list":
        if not 0 < len(action.get("button") or "") <= 20:
            return "list button text must be 1 to 20 characters"
        rows = [r for s in action.get("sections") or [] for r in s.get("rows") or []]
        if not 1 <= len(rows) <= 10:
            return "1 to 10 rows"
        if any(not 0 < len(r.get("title") or "") <= 24 for r in rows):
            return "row title must be 1 to 24 characters"
        if any(len(r.get("description") or "") > 72 for r in rows):
            return "row description must be at most 72 characters"
        if any(not 0 < len(r.get("id") or "") <= 200 for r in rows):
            return "row id must be 1 to 200 characters"
        return ""
    return "unknown interactive type"


# ---------- Graph API surface ----------

@app.get("/_media/{media_id}/download")
async def media_download(media_id: str, request: Request):
    if not _authed(request):
        return _err(401, 190, "Invalid OAuth access token")
    m = STATE["media"].get(media_id)
    if not m:
        return _err(404, 100, "Unsupported get request")
    return Response(m["bytes"], media_type=m["mime"])


@app.post("/{ver}/{phone_id}/messages")
async def messages(ver: str, phone_id: str, request: Request):
    if not _authed(request):
        return _err(401, 190, "Invalid OAuth access token")
    body = await request.json()
    if body.get("status") == "read":
        STATE["read"].append(body.get("message_id"))
        return {"success": True}
    problem = validate(body)
    if problem:
        return _err(400, 131009, "(#131009) Parameter value is not valid", problem)
    to = str(body["to"])
    if to in STATE["closed"]:
        return _err(400, 131047, "(#131047) Re-engagement message",
                    "Message failed to send because more than 24 hours have "
                    "passed since the customer last replied to this number.")
    wamid = f"wamid.MOCK{next(_ids)}"
    STATE["sent"].append({"id": wamid, "phone_id": phone_id, "at": time.time(), **body})
    return {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to}],
            "messages": [{"id": wamid}]}


@app.post("/{ver}/{phone_id}/media")
async def upload(ver: str, phone_id: str, request: Request):
    if not _authed(request):
        return _err(401, 190, "Invalid OAuth access token")
    form = await request.form()
    f = form.get("file")
    if f is None or form.get("messaging_product") != "whatsapp":
        return _err(400, 100, "file and messaging_product are required")
    data = await f.read()
    mid = add_media(data, form.get("type") or f.content_type or "application/octet-stream",
                    uploaded=True)
    return {"id": mid}


@app.get("/{ver}/{media_id}")
async def media_info(ver: str, media_id: str, request: Request):
    if not _authed(request):
        return _err(401, 190, "Invalid OAuth access token")
    m = STATE["media"].get(media_id)
    if not m:
        return _err(404, 100, "Unsupported get request")
    return {"messaging_product": "whatsapp", "id": media_id, "mime_type": m["mime"],
            "sha256": hashlib.sha256(m["bytes"]).hexdigest(), "file_size": len(m["bytes"]),
            "url": f"{str(request.base_url).rstrip('/')}/_media/{media_id}/download"}


# ---------- test and demo helpers ----------

@app.get("/_sent")
def sent_log():
    return [{k: v for k, v in s.items()} for s in STATE["sent"]]


@app.post("/_media")
async def media_add(request: Request):
    """Register inbound media (as if a user sent it); returns its id."""
    return {"id": add_media(await request.body(),
                            request.headers.get("content-type") or "application/octet-stream")}


@app.post("/_closed/{phone}")
def close_window(phone: str):
    STATE["closed"].add(phone.lstrip("+"))
    return {"closed": sorted(STATE["closed"])}


@app.post("/_reset")
def reset_route():
    reset()
    return {"ok": True}


def reset():
    STATE.update({"sent": [], "read": [], "media": {}, "closed": set()})


def add_media(data: bytes, mime: str, uploaded: bool = False) -> str:
    mid = f"{'up' if uploaded else 'in'}{next(_ids)}"
    STATE["media"][mid] = {"bytes": data, "mime": mime.split(";")[0].strip(),
                           "uploaded": uploaded}
    return mid


def sent() -> list:
    return STATE["sent"]


def sign(raw: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def inbound(frm: str, *, text: str | None = None, audio_id: str | None = None,
            image_id: str | None = None, button: tuple | None = None,
            list_reply: tuple | None = None, wamid: str | None = None,
            name: str = "Test User", phone_id: str = "PNID",
            caption: str | None = None) -> dict:
    """A webhook body exactly shaped like Meta's for one inbound message.
    button and list_reply are (id, title)."""
    wa = frm.lstrip("+")
    m = {"from": wa, "id": wamid or f"wamid.IN{uuid.uuid4().hex[:16]}",
         "timestamp": str(int(time.time()))}
    if text is not None:
        m.update(type="text", text={"body": text})
    elif audio_id:
        m.update(type="audio", audio={"id": audio_id, "mime_type": "audio/ogg; codecs=opus",
                                      "voice": True})
    elif image_id:
        img = {"id": image_id, "mime_type": "image/png"}
        if caption:
            img["caption"] = caption
        m.update(type="image", image=img)
    elif button:
        m.update(type="interactive", interactive={
            "type": "button_reply", "button_reply": {"id": button[0], "title": button[1]}})
    elif list_reply:
        m.update(type="interactive", interactive={
            "type": "list_reply", "list_reply": {"id": list_reply[0], "title": list_reply[1]}})
    return {"object": "whatsapp_business_account", "entry": [{
        "id": "WABA", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "15550000000", "phone_number_id": phone_id},
            "contacts": [{"profile": {"name": name}, "wa_id": wa}],
            "messages": [m]}}]}]}


def status_callback(to: str, wamid: str = "wamid.OUT1", status: str = "delivered",
                    phone_id: str = "PNID") -> dict:
    return {"object": "whatsapp_business_account", "entry": [{
        "id": "WABA", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "15550000000", "phone_number_id": phone_id},
            "statuses": [{"id": wamid, "status": status, "timestamp": str(int(time.time())),
                          "recipient_id": to.lstrip("+")}]}}]}]}


def signed(payload: dict, secret: str | None) -> tuple:
    """(raw body, headers) for posting a webhook the way Meta signs it."""
    raw = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Hub-Signature-256"] = sign(raw, secret)
    return raw, headers


def post_inbound(payload: dict, url: str = "http://127.0.0.1:8080/webhook/whatsapp",
                 secret: str | None = None):
    import httpx
    raw, headers = signed(payload, secret if secret is not None
                          else os.environ.get("OC_WA_APP_SECRET"))
    return httpx.post(url, content=raw, headers=headers, timeout=30)


def _cli():
    ap = argparse.ArgumentParser(description="Mock WhatsApp Graph API (not Meta)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=9100)
    s2 = sub.add_parser("send", help="post a signed inbound webhook to the app")
    s2.add_argument("--app", default="http://127.0.0.1:8080")
    s2.add_argument("--mock", default="http://127.0.0.1:9100",
                    help="running mock, used to host --audio/--image media")
    s2.add_argument("--from", dest="frm", required=True)
    s2.add_argument("--text")
    s2.add_argument("--button", help="button id to tap, for example yes:12")
    s2.add_argument("--audio", help="path to an .ogg voice note")
    s2.add_argument("--image", help="path to a bill photo")
    s2.add_argument("--phone-id", default=os.environ.get("OC_WA_PHONE_ID", "PNID"))
    a = ap.parse_args()
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run(app, host="127.0.0.1", port=a.port)
        return
    import httpx
    kw = {}
    if a.audio or a.image:
        path = a.audio or a.image
        mime = "audio/ogg" if a.audio else ("image/png" if path.endswith(".png") else "image/jpeg")
        with open(path, "rb") as fh:
            r = httpx.post(f"{a.mock}/_media", content=fh.read(),
                           headers={"Content-Type": mime})
        kw["audio_id" if a.audio else "image_id"] = r.json()["id"]
    elif a.button:
        kw["button"] = (a.button, a.button)
    else:
        kw["text"] = a.text or ""
    r = post_inbound(inbound(a.frm, phone_id=a.phone_id, **kw),
                     url=f"{a.app.rstrip('/')}/webhook/whatsapp")
    print(r.status_code, r.text)


if __name__ == "__main__":
    _cli()
