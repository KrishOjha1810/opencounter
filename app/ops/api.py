"""HTTP API for the owner's operations (mounted by app/main.py).

GET  /api/pos                     [po]          GET /api/pos/{id}
POST /api/pos/{id}/send           the owner's yes from the desk
POST /api/pos/{id}/cancel
GET  /api/returns                 [return]
POST /api/returns/{id}/approve    {bucket: stock|damaged}   the owner's yes
POST /api/returns/{id}/reject
POST /api/orders/{id}/dispatch    "Maal nikla"   POST /api/orders/{id}/delivered
GET  /api/packing                 {orders, items, image_url}
GET  /api/expiry?days=60          [{item_id, name, expiry, qty_base, qty, days}]
POST /api/ops/summary/run         {force?}  test hook: send the evening summary now
                                  (still once per day)
"""
import time

from fastapi import APIRouter, HTTPException

from .. import db
from ..orders.alerts import owner_phone
from . import dispatch, docs, expiry, po, returns, summary

router = APIRouter()


def _deliver():
    from ..main import deliver
    return deliver


def ops_state() -> dict:
    """One frame for the desk: POs, returns and how much is left to pack."""
    return {"pos": [po.po_json(r["id"]) for r in db.q(
                "SELECT id FROM po ORDER BY id DESC LIMIT 20")],
            "returns": [returns.return_json(returns.get(r["id"])) for r in db.q(
                "SELECT id FROM return_req WHERE state NOT IN ('dropped') ORDER BY id DESC "
                "LIMIT 20")],
            "to_pack": dispatch.undelivered()}


@router.get("/api/pos")
async def pos():
    return ops_state()["pos"]


@router.get("/api/pos/{pid}")
async def get_po(pid: int):
    if not po.get(pid):
        raise HTTPException(404)
    return po.po_json(pid)


@router.post("/api/pos/{pid}/send")
async def send_po(pid: int):
    d = po.get(pid)
    if not d:
        raise HTTPException(404)
    if d["state"] != "draft":
        raise HTTPException(409, "yeh PO pehle hi bheja ya cancel ho chuka")
    who = d["created_by"] or owner_phone()
    replies = await po.send(pid, who)
    await _deliver()(replies, "owner", who, time.time())
    return po.po_json(pid)


@router.post("/api/pos/{pid}/cancel")
async def cancel_po(pid: int):
    d = po.get(pid)
    if not d:
        raise HTTPException(404)
    if d["state"] != "draft":
        raise HTTPException(409, "sirf kaccha PO cancel ho sakta hai")
    who = d["created_by"] or owner_phone()
    replies = po.cancel(pid, who)
    await _deliver()(replies, "owner", who, time.time())
    return po.po_json(pid)


@router.get("/api/returns")
async def list_returns():
    return ops_state()["returns"]


@router.post("/api/returns/{rid}/approve")
async def approve_return(rid: int, body: dict | None = None):
    r = returns.get(rid)
    if not r:
        raise HTTPException(404)
    if r["state"] != "requested":
        raise HTTPException(409, "yeh wapsi pehle hi tay ho chuki")
    who = owner_phone() or "desk"
    replies = await returns.approve(rid, (body or {}).get("bucket") or "stock", who)
    await _deliver()(replies, "owner", who, time.time())
    return returns.return_json(returns.get(rid))


@router.post("/api/returns/{rid}/reject")
async def reject_return(rid: int):
    r = returns.get(rid)
    if not r:
        raise HTTPException(404)
    if r["state"] != "requested":
        raise HTTPException(409, "yeh wapsi pehle hi tay ho chuki")
    who = owner_phone() or "desk"
    replies = returns.reject(rid, who)
    await _deliver()(replies, "owner", who, time.time())
    return returns.return_json(returns.get(rid))


@router.post("/api/orders/{oid}/dispatch")
async def dispatch_order(oid: int):
    o = db.one("SELECT state FROM orders WHERE id = ?", oid)
    if not o:
        raise HTTPException(404)
    if o["state"] != "billed":
        raise HTTPException(409, "bill ke baad hi maal nikal sakta hai")
    if (dispatch.state_of(oid) or {}).get("state") != "pending":
        raise HTTPException(409, "maal pehle hi nikal chuka")
    who = owner_phone() or "desk"
    replies = await dispatch.mark(oid, who)
    await _deliver()(replies, "owner", who, time.time())
    return dispatch.state_of(oid)


@router.post("/api/orders/{oid}/delivered")
async def delivered_order(oid: int):
    if (dispatch.state_of(oid) or {}).get("state") != "dispatched":
        raise HTTPException(409, "pehle maal nikalna chahiye")
    who = owner_phone() or "desk"
    replies = dispatch.mark_delivered(oid, who)
    await _deliver()(replies, "owner", who, time.time())
    return dispatch.state_of(oid)


@router.get("/api/packing")
async def packing():
    pack = dispatch.packing()
    pack["image_url"] = None
    if pack["orders"]:
        try:
            pack["image_url"] = f"/media/uploads/{docs.render_packing(pack)}"
        except Exception:
            pass
    return pack


@router.get("/api/expiry")
async def expiring(days: int = 60):
    return expiry.expiring(max(1, min(days, 365)))


@router.post("/api/ops/summary/run")
async def run_summary(body: dict | None = None):
    replies = summary.run(force=bool((body or {}).get("force", True)))
    if replies:
        await _deliver()(replies, "owner", replies[0].to, time.time())
    return {"sent": bool(replies), "text": replies[0].text if replies else None}
