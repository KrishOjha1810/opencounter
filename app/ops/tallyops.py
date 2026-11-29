"""Purchase Orders and Credit Notes go to Tally through the same outbox as
bills: idempotent by REMOTEID, queued when Tally is off, retried later."""
from .. import db
from ..tally import client

# outbox kind: (table, label on the Tally panel)
KINDS = {"po": ("po", "Purchase Order"), "credit_note": ("return_req", "Credit Note")}


def label(kind: str) -> str | None:
    return KINDS.get(kind, (None, None))[1]


async def post(kind: str, ref_id: int, remote_id: str, xml: str) -> dict:
    ob = client.enqueue(kind, ref_id, remote_id, xml)
    row = db.one("SELECT status FROM tally_outbox WHERE id = ?", ob)
    res = await client.deliver(ob)
    record(res)
    res["was"] = row["status"]
    return res


def record(res: dict) -> bool:
    """Write a delivery result onto its PO or return. False when the kind
    is not one of ours (the caller handles sales and purchases)."""
    tbl = KINDS.get(res.get("kind"), (None,))[0]
    if not tbl:
        return False
    db.run(f"UPDATE {tbl} SET tally_status = ?, tally_voucher = ?, tally_error = ? "
           "WHERE id = ?", res["status"], str(res.get("voucher_no") or ""),
           res.get("error", ""), res["ref_id"])
    return True


async def retry_queued() -> list:
    """Deliver every queued PO and Credit Note once (the app's retry loop
    does this for all kinds; tests call it directly)."""
    out = []
    for row in db.q("SELECT id FROM tally_outbox WHERE status = 'queued' AND "
                    "kind IN ('po', 'credit_note')"):
        res = await client.deliver(row["id"])
        record(res)
        out.append(res)
    return out
