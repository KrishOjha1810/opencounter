"""Send vouchers to Tally (the bundled mock by default) through an outbox.

HTTP 200 is not success: CREATED, ALTERED, ERRORS, EXCEPTIONS and LINEERROR
decide. Both response shapes (ENVELOPE and bare RESPONSE) are parsed. A
voucher that cannot be delivered stays queued and is retried."""
import re

import httpx

from .. import config, db

_inproc = None


def _transport():
    """OC_TALLY_URL=inproc runs the mock inside this process (tests, demo
    without a second service)."""
    global _inproc
    if config.TALLY_URL == "inproc":
        if _inproc is None:
            from mocktally.server import app
            _inproc = httpx.ASGITransport(app=app)
        return _inproc, "http://mock"
    return None, config.TALLY_URL


def _client(timeout=5.0):
    tr, base = _transport()
    if tr is not None:
        return httpx.AsyncClient(transport=tr, base_url=base, timeout=timeout)
    return httpx.AsyncClient(base_url=base, timeout=timeout)


def parse(text: str) -> dict:
    def n(tag):
        m = re.search(rf"<{tag}>\s*(-?\d+)\s*</{tag}>", text)
        return int(m.group(1)) if m else 0
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text, re.S)
    if "<RESPONSE>" in text and "<CREATED>" not in text:
        msg = re.sub(r"<[^>]+>", "", text).strip()
        return {"ok": False, "error": msg or "Unknown response"}
    created, altered = n("CREATED"), n("ALTERED")
    errors, exc = n("ERRORS"), n("EXCEPTIONS")
    ok = (created or altered) and not errors and not exc
    error = err.group(1).strip() if err else (
        "Tally reported an exception" if exc else "" if ok else
        "Nothing was created")
    return {"ok": bool(ok), "error": error, "voucher_no": n("VCHNUMBER"),
            "created": created, "altered": altered}


def enqueue(kind: str, ref_id: int, remote_id: str, xml: str) -> int:
    ex = db.one("SELECT id FROM tally_outbox WHERE remote_id = ?", remote_id)
    if ex:
        db.run("UPDATE tally_outbox SET xml = ?, status = 'queued' WHERE id = ?",
               xml, ex["id"])
        return ex["id"]
    return db.run("INSERT INTO tally_outbox(kind, ref_id, remote_id, xml, "
                  "status, created_at) VALUES(?,?,?,?, 'queued', ?)", kind,
                  ref_id, remote_id, xml, db.now())


async def deliver(outbox_id: int) -> dict:
    row = db.one("SELECT * FROM tally_outbox WHERE id = ?", outbox_id)
    try:
        async with _client() as c:
            r = await c.post("/", content=row["xml"].encode("utf-8"),
                             headers={"Content-Type": "text/xml"})
        if r.status_code != 200:
            res = {"ok": False, "error": "Tally band hai", "down": True}
        else:
            res = parse(r.text)
            res["response"] = r.text
    except httpx.HTTPError:
        res = {"ok": False, "error": "Tally band hai", "down": True}
    status = "posted" if res["ok"] else ("queued" if res.get("down")
                                         else "failed")
    db.run("UPDATE tally_outbox SET attempts = attempts + 1, status = ?, "
           "last_error = ?, response = ? WHERE id = ?", status,
           res.get("error", ""), res.get("response", ""), outbox_id)
    res["status"] = status
    res["kind"], res["ref_id"] = row["kind"], row["ref_id"]
    return res


async def set_mode(mode: str):
    try:
        async with _client() as c:
            await c.post(f"/mode/{mode}")
    except httpx.HTTPError:
        pass


async def reset():
    try:
        async with _client() as c:
            await c.post("/reset")
    except httpx.HTTPError:
        pass


async def up() -> bool:
    try:
        async with _client(timeout=2) as c:
            r = await c.get("/health")
            return r.status_code == 200 and r.json().get("mode") != "off"
    except Exception:
        return False


def vouchers(limit: int = 50) -> list:
    return db.q("SELECT id, kind, ref_id, remote_id, status, attempts, "
                "last_error, xml, response, created_at FROM tally_outbox "
                "ORDER BY id DESC LIMIT ?", limit)
