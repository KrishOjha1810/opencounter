"""Mock TallyPrime: accepts the same XML on port 9000 and rejects what a
real Tally would reject (unknown company, party, stock item, ledger or unit;
bad date, quantity or rate format; totals that do not balance; unescaped
ampersands). Vouchers: Sales, Sales Order, Purchase and Receipt (a Receipt
must credit the party and debit Cash or Bank Account by the same amount). Clearly a MOCK: it is not Tally and is not affiliated with
Tally Solutions.
"""
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Request, Response

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.seed import data  # noqa: E402

app = FastAPI(title="Mock Tally (not Tally)")
STATE = {"mode": "ok", "vouchers": [], "by_remote": {}, "vno": defaultdict(int)}

COMPANY = data.COMPANY["tally_company"]
PARTIES = {p[1] for p in data.PARTIES} | {s[1] for s in data.SUPPLIERS}
ITEMS = {i[1]: i[9] for i in data.ITEMS}          # name -> base unit
RATES = sorted({i[7] for i in data.ITEMS})
LEDGERS = PARTIES | {"CGST Output", "SGST Output", "CGST Input", "SGST Input",
                     "Round Off"} | {f"Sales GST {r:g}%" for r in RATES} | {
                         f"Purchase GST {r:g}%" for r in RATES}
CASH_BANK = {"Cash", "Bank Account"}       # what a Receipt may debit
LEDGERS |= CASH_BANK
VTYPES = {"Sales", "Sales Order", "Purchase", "Receipt", "Purchase Order", "Credit Note"}
SUPPLIER_LEDGERS = {s[1] for s in data.SUPPLIERS}
RETAILER_LEDGERS = {p[1] for p in data.PARTIES}
CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def reply(created=0, altered=0, errors=0, exceptions=0, lineerror="",
          vchnumber=0, lastvchid=0) -> Response:
    body = ("<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER>"
            "<BODY><DATA>"
            + (f"<LINEERROR>{lineerror}</LINEERROR>" if lineerror else "")
            + f"<CREATED>{created}</CREATED><ALTERED>{altered}</ALTERED>"
            "<DELETED>0</DELETED>"
            f"<LASTVCHID>{lastvchid}</LASTVCHID><LASTMID>0</LASTMID>"
            "<COMBINED>0</COMBINED><IGNORED>0</IGNORED>"
            f"<ERRORS>{errors}</ERRORS><CANCELLED>0</CANCELLED>"
            f"<EXCEPTIONS>{exceptions}</EXCEPTIONS>"
            f"<VCHNUMBER>{vchnumber}</VCHNUMBER><DESC></DESC>"
            "</DATA></BODY></ENVELOPE>")
    return Response(body, media_type="text/xml")


def amt(el) -> float:
    return float((el.findtext("AMOUNT") or "0").strip())


def check(v) -> str:
    """Return a Tally-style error, or '' if the voucher would be accepted."""
    vtype = v.get("VCHTYPE") or v.findtext("VOUCHERTYPENAME")
    if vtype not in VTYPES:
        return f"Voucher Type '{vtype}' does not exist!"
    date = v.findtext("DATE") or ""
    if not re.fullmatch(r"\d{8}", date):
        return f"Invalid date '{date}'"
    party = v.findtext("PARTYLEDGERNAME")
    if party not in PARTIES:
        return f"Ledger '{party}' does not exist!"
    if vtype == "Receipt":
        return check_receipt(v, party)
    err = check_ops(v, vtype, party)
    if err:
        return err
    total = 0.0
    for le in v.findall("LEDGERENTRIES.LIST"):
        name = le.findtext("LEDGERNAME")
        if name not in LEDGERS:
            return f"Ledger '{name}' does not exist!"
        total += amt(le)
    inv = v.findall("ALLINVENTORYENTRIES.LIST")
    if not inv:
        return "No Entries in Voucher!"
    for ie in inv:
        name = ie.findtext("STOCKITEMNAME")
        if name not in ITEMS:
            return f"Stock Item '{name}' does not exist!"
        unit = ITEMS[name]
        q = ie.findtext("ACTUALQTY") or ""
        if not re.fullmatch(rf" \d+(\.\d+)? {re.escape(unit)}", q):
            return f"Invalid quantity '{q}' for '{name}'"
        rate = ie.findtext("RATE") or ""
        if not re.fullmatch(rf"\d+\.\d{{2}}/{re.escape(unit)}", rate):
            return f"Invalid rate '{rate}'"
        for b in ie.findall("BATCHALLOCATIONS.LIST"):
            if b.findtext("GODOWNNAME") != "Main Location":
                return f"Godown '{b.findtext('GODOWNNAME')}' does not exist!"
        for a in ie.findall("ACCOUNTINGALLOCATIONS.LIST"):
            if a.findtext("LEDGERNAME") not in LEDGERS:
                return f"Ledger '{a.findtext('LEDGERNAME')}' does not exist!"
        total += amt(ie)
    if abs(round(total, 2)) >= 0.01:
        return f"Voucher totals do not match! Diff: {abs(total):.2f}"
    return ""


def check_receipt(v, party: str) -> str:
    """Receipt: money in. Exactly two ledger lines: the party credited
    (ISDEEMEDPOSITIVE No, amount above zero) and Cash or a bank ledger
    debited by the same amount. No stock lines."""
    if v.findall("ALLINVENTORYENTRIES.LIST"):
        return "Receipt cannot have stock items!"
    les = v.findall("LEDGERENTRIES.LIST")
    if len(les) != 2:
        return "Receipt needs one party line and one cash or bank line"
    total, credit, debit = 0.0, None, None
    for le in les:
        name = le.findtext("LEDGERNAME")
        if name not in LEDGERS:
            return f"Ledger '{name}' does not exist!"
        deemed = (le.findtext("ISDEEMEDPOSITIVE") or "").strip()
        a = amt(le)
        total += a
        if deemed == "No" and a > 0:
            credit = (name, a)
        elif deemed == "Yes" and a < 0:
            debit = (name, a)
        else:
            return f"ISDEEMEDPOSITIVE does not match the sign of '{name}'"
    if not credit or credit[0] != party:
        return f"Party '{party}' must be credited in a Receipt"
    if not debit or debit[0] not in CASH_BANK:
        return "Receipt must debit Cash or a bank ledger"
    if abs(round(total, 2)) >= 0.01:
        return f"Voucher totals do not match! Diff: {abs(total):.2f}"
    return ""


def check_ops(v, vtype: str, party: str) -> str:
    """Purchase Order and Credit Note rules (owner operations): a PO goes
    to a supplier and is not an invoice; a Credit Note goes to a customer,
    and must name the bill it is against."""
    if vtype == "Purchase Order":
        if party not in SUPPLIER_LEDGERS:
            return f"Ledger '{party}' is not under Sundry Creditors!"
        if (v.findtext("ISINVOICE") or "No") != "No":
            return "Purchase Order cannot be an invoice"
    if vtype == "Credit Note":
        if party not in RETAILER_LEDGERS:
            return f"Ledger '{party}' is not under Sundry Debtors!"
        ref = None
        for le in v.findall("LEDGERENTRIES.LIST"):
            if le.findtext("LEDGERNAME") == party:
                ref = le.find("BILLALLOCATIONS.LIST")
        if ref is None or (ref.findtext("BILLTYPE") or "") != "Agst Ref" \
                or not (ref.findtext("NAME") or "").strip():
            return "Credit Note must be against a bill (Agst Ref)"
    return ""


@app.post("/")
async def import_(request: Request):
    if STATE["mode"] == "off":
        return Response("Tally is not running (mock off)", status_code=503)
    raw = (await request.body()).decode("utf-8", "replace")
    raw = CTRL.sub("", raw)
    if re.search(r"&(?!amp;|lt;|gt;|quot;|apos;|#)", raw):
        return Response("<RESPONSE>Unknown Request, cannot be processed"
                        "</RESPONSE>", media_type="text/xml")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return Response("<RESPONSE>Unknown Request, cannot be processed"
                        "</RESPONSE>", media_type="text/xml")
    company = root.findtext(".//SVCURRENTCOMPANY")
    if company != COMPANY:
        return reply(errors=1, lineerror=f"Could not set '{company}' as "
                     "current company")
    if STATE["mode"] == "exception":
        return reply(exceptions=1)
    v = root.find(".//VOUCHER")
    if v is None:
        return reply(errors=1, lineerror="No voucher found")
    err = check(v)
    if err:
        return reply(errors=1, lineerror=err)
    rid = v.get("REMOTEID") or ""
    vtype = v.get("VCHTYPE")
    if rid and rid in STATE["by_remote"]:
        rec = STATE["by_remote"][rid]
        return reply(altered=1, vchnumber=rec["vchnumber"],
                     lastvchid=rec["id"])
    STATE["vno"][vtype] += 1
    rec = {"id": len(STATE["vouchers"]) + 1, "remote_id": rid,
           "type": vtype, "vchnumber": STATE["vno"][vtype],
           "party": v.findtext("PARTYLEDGERNAME"),
           "reference": v.findtext("REFERENCE"),
           "at": datetime.now().isoformat(timespec="seconds"),
           "items": [{"name": ie.findtext("STOCKITEMNAME"),
                      "qty": ie.findtext("ACTUALQTY").strip(),
                      "amount": amt(ie)}
                     for ie in v.findall("ALLINVENTORYENTRIES.LIST")]}
    if vtype == "Receipt":
        rec["amount"] = max(amt(le) for le in v.findall("LEDGERENTRIES.LIST"))
    STATE["vouchers"].append(rec)
    if rid:
        STATE["by_remote"][rid] = rec
    return reply(created=1, vchnumber=rec["vchnumber"], lastvchid=rec["id"])


@app.get("/vouchers")
def vouchers():
    return STATE["vouchers"]


@app.post("/mode/{mode}")
def set_mode(mode: str):
    if mode in ("ok", "off", "exception"):
        STATE["mode"] = mode
    return {"mode": STATE["mode"]}


@app.post("/reset")
def reset():
    STATE.update({"vouchers": [], "by_remote": {}, "mode": "ok",
                  "vno": defaultdict(int)})
    return {"ok": True}


@app.get("/health")
def health():
    return {"mode": STATE["mode"], "vouchers": len(STATE["vouchers"])}
