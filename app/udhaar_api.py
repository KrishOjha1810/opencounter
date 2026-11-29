"""HTTP for udhaar on the desk: the per-party outstanding and the payment
claims waiting for the owner. Confirming from the desk is the owner's own
explicit yes (the same as tapping "Haan, mil gaya" on the Owner line)."""
import time

from fastapi import APIRouter, HTTPException

from . import db
from .orders import udhaar

router = APIRouter()


@router.get("/api/udhaar")
async def udhaar_state():
    return udhaar.snapshot()


async def _deliver(replies: list):
    from . import main
    pay_owner = udhaar.owner_phone()
    await main.deliver(replies, "owner", pay_owner, time.time())


@router.post("/api/payments/{pay_id}/confirm")
async def confirm_payment(pay_id: int, body: dict | None = None):
    pay = udhaar.get(pay_id)
    if not pay:
        raise HTTPException(404)
    if pay["state"] != "pending":
        raise HTTPException(409, "is payment par faisla ho chuka hai")
    paise = (body or {}).get("amount_paise")
    replies = await udhaar.confirm(pay_id, "desk", int(paise) if paise is not None else None)
    if (udhaar.get(pay_id) or {}).get("state") != "confirmed":
        raise HTTPException(409, replies[0].text if replies else "confirm nahi hua")
    await _deliver(replies)
    return udhaar.snapshot()


@router.post("/api/payments/{pay_id}/reject")
async def reject_payment(pay_id: int):
    pay = udhaar.get(pay_id)
    if not pay:
        raise HTTPException(404)
    if pay["state"] != "pending":
        raise HTTPException(409, "is payment par faisla ho chuka hai")
    await _deliver(udhaar.reject(pay_id, "desk"))
    return udhaar.snapshot()


def payment_tally(res: dict):
    """The retry loop delivered a queued Receipt: record it on the payment."""
    db.run("UPDATE payment SET tally_status = ?, tally_voucher = ?, tally_error = ? "
           "WHERE id = ?", res["status"], str(res.get("voucher_no") or ""),
           res.get("error", ""), res["ref_id"])
