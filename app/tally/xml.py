"""TallyPrime XML: Sales invoice (stock goes out), Sales Order (no stock),
Purchase invoice (stock comes in). New-style envelope everywhere.

Shapes follow the official Tally sample (research/tally.md 2(b)); the
Purchase voucher mirrors it and is unverified against a real Tally
(research/inventory-tech.md 2(b)). Amounts must balance to the paisa.
"""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

LEDGERS = {
    "sales": "Sales GST {rate}%", "purchase": "Purchase GST {rate}%",
    "cgst_out": "CGST Output", "sgst_out": "SGST Output",
    "cgst_in": "CGST Input", "sgst_in": "SGST Input",
    "round": "Round Off", "godown": "Main Location", "batch": "Primary Batch",
}


def money(x: float) -> str:
    return f"{x:.2f}"


def qty(x: float) -> str:
    return f"{x:g}"


def esc(s: str) -> str:
    return escape(str(s), {'"': "&quot;"})


def totals(lines: list) -> dict:
    """lines: dicts with amount (ex-GST) and gst_rate. Returns taxable,
    cgst, sgst, round off and grand total (rounded to the rupee)."""
    taxable = round(sum(l["amount"] for l in lines), 2)
    by_rate = defaultdict(float)
    for l in lines:
        by_rate[l["gst_rate"]] += l["amount"]
    gst = round(sum(a * r / 100 for r, a in by_rate.items()), 2)
    cgst = round(gst / 2, 2)
    sgst = round(gst - cgst, 2)
    gross = round(taxable + cgst + sgst, 2)
    # to the rupee, 50 paise up (Python's round() would take 10.50 to 10)
    grand = float(Decimal(str(gross)).quantize(Decimal("1"), ROUND_HALF_UP))
    return {"taxable": taxable, "cgst": cgst, "sgst": sgst,
            "round": round(grand - gross, 2), "grand": grand,
            "by_rate": dict(by_rate)}


def envelope(company: str, voucher: str) -> str:
    return ("<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Import"
            "</TALLYREQUEST><TYPE>Data</TYPE><ID>Vouchers</ID></HEADER>"
            "<BODY><DESC><STATICVARIABLES><SVCURRENTCOMPANY>"
            f"{esc(company)}</SVCURRENTCOMPANY></STATICVARIABLES></DESC>"
            f"<DATA><TALLYMESSAGE>{voucher}</TALLYMESSAGE></DATA></BODY>"
            "</ENVELOPE>")


def _inv_lines(lines: list, sign: int, ledger_tpl: str, deemed: str) -> str:
    out = []
    for l in lines:
        amt = money(sign * l["amount"])
        q = f" {qty(l['base_qty'])} {l['unit_tally']}"
        out.append(
            "<ALLINVENTORYENTRIES.LIST>"
            f"<STOCKITEMNAME>{esc(l['item_name'])}</STOCKITEMNAME>"
            f"<ISDEEMEDPOSITIVE>{deemed}</ISDEEMEDPOSITIVE>"
            f"<RATE>{money(l['rate'])}/{esc(l['unit_tally'])}</RATE>"
            f"<AMOUNT>{amt}</AMOUNT><ACTUALQTY>{q}</ACTUALQTY>"
            f"<BILLEDQTY>{q}</BILLEDQTY>"
            "<BATCHALLOCATIONS.LIST>"
            f"<GODOWNNAME>{LEDGERS['godown']}</GODOWNNAME>"
            f"<BATCHNAME>{LEDGERS['batch']}</BATCHNAME>"
            f"<AMOUNT>{amt}</AMOUNT><ACTUALQTY>{q}</ACTUALQTY>"
            f"<BILLEDQTY>{q}</BILLEDQTY></BATCHALLOCATIONS.LIST>"
            "<ACCOUNTINGALLOCATIONS.LIST>"
            f"<LEDGERNAME>{esc(ledger_tpl.format(rate=qty(l['gst_rate'])))}"
            f"</LEDGERNAME><ISDEEMEDPOSITIVE>{deemed}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{amt}</AMOUNT></ACCOUNTINGALLOCATIONS.LIST>"
            "</ALLINVENTORYENTRIES.LIST>")
    return "".join(out)


def _ledger(name: str, deemed: str, amount: float, party: bool = False,
            bill: str | None = None) -> str:
    s = (f"<LEDGERENTRIES.LIST><LEDGERNAME>{esc(name)}</LEDGERNAME>"
         f"<ISDEEMEDPOSITIVE>{deemed}</ISDEEMEDPOSITIVE>")
    if party:
        s += "<ISPARTYLEDGER>Yes</ISPARTYLEDGER>"
    s += f"<AMOUNT>{money(amount)}</AMOUNT>"
    if bill:
        s += (f"<BILLALLOCATIONS.LIST><NAME>{esc(bill)}</NAME><BILLTYPE>"
              f"New Ref</BILLTYPE><AMOUNT>{money(amount)}</AMOUNT>"
              "</BILLALLOCATIONS.LIST>")
    return s + "</LEDGERENTRIES.LIST>"


def sales(company: str, date: str, ref: str, remote_id: str, party: str,
          lines: list, narration: str, order: bool = False) -> str:
    """Sales invoice (default) or Sales Order. date is YYYYMMDD."""
    t = totals(lines)
    vtype = "Sales Order" if order else "Sales"
    view = "Invoice Voucher View"
    v = (f'<VOUCHER VCHTYPE="{vtype}" ACTION="Create" OBJVIEW="{view}" '
         f'REMOTEID="{esc(remote_id)}">'
         f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE>"
         f"<VOUCHERTYPENAME>{vtype}</VOUCHERTYPENAME>"
         f"<REFERENCE>{esc(ref)}</REFERENCE>"
         f"<PARTYLEDGERNAME>{esc(party)}</PARTYLEDGERNAME>"
         f"<PERSISTEDVIEW>{view}</PERSISTEDVIEW>"
         "<VCHENTRYMODE>Item Invoice</VCHENTRYMODE>"
         f"<ISINVOICE>{'No' if order else 'Yes'}</ISINVOICE>"
         f"<NARRATION>{esc(narration[:200])}</NARRATION>")
    v += _ledger(party, "Yes", -t["grand"], party=True, bill=ref)
    v += _ledger(LEDGERS["cgst_out"], "No", t["cgst"])
    v += _ledger(LEDGERS["sgst_out"], "No", t["sgst"])
    if t["round"]:
        v += _ledger(LEDGERS["round"], "No", t["round"])
    v += _inv_lines(lines, 1, LEDGERS["sales"], "No")
    v += "</VOUCHER>"
    return envelope(company, v)


def purchase(company: str, date: str, ref: str, remote_id: str,
             supplier: str, supplier_invoice: str, invoice_date: str,
             lines: list, narration: str) -> str:
    t = totals(lines)
    v = ('<VOUCHER VCHTYPE="Purchase" ACTION="Create" '
         f'OBJVIEW="Invoice Voucher View" REMOTEID="{esc(remote_id)}">'
         f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE>"
         "<VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>"
         f"<REFERENCE>{esc(supplier_invoice or ref)}</REFERENCE>"
         f"<REFERENCEDATE>{invoice_date or date}</REFERENCEDATE>"
         f"<PARTYLEDGERNAME>{esc(supplier)}</PARTYLEDGERNAME>"
         "<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW>"
         "<VCHENTRYMODE>Item Invoice</VCHENTRYMODE><ISINVOICE>Yes</ISINVOICE>"
         f"<NARRATION>{esc(narration[:200])}</NARRATION>")
    v += _ledger(supplier, "No", t["grand"], party=True,
                 bill=supplier_invoice or ref)
    v += _ledger(LEDGERS["cgst_in"], "Yes", -t["cgst"])
    v += _ledger(LEDGERS["sgst_in"], "Yes", -t["sgst"])
    if t["round"]:
        v += _ledger(LEDGERS["round"], "Yes", -t["round"])
    v += _inv_lines(lines, -1, LEDGERS["purchase"], "Yes")
    v += "</VOUCHER>"
    return envelope(company, v)


def receipt(company: str, date: str, ref: str, remote_id: str, party: str,
            amount: float, mode: str | None, narration: str,
            cash_ledger: str = "Cash", bank_ledger: str = "Bank Account") -> str:
    """Receipt voucher: money in from a party. The party ledger is credited
    (positive amount, not deemed positive) and Cash, or the Bank ledger for
    UPI, bank transfer and cheque, is debited. Booked On Account, because a
    spoken payment does not say which bill it settles. date is YYYYMMDD.
    Unverified against a real TallyPrime, like the Purchase voucher."""
    if amount <= 0:
        raise ValueError("receipt amount must be positive")
    to = cash_ledger if (mode or "cash") == "cash" else bank_ledger
    v = ('<VOUCHER VCHTYPE="Receipt" ACTION="Create" '
         f'OBJVIEW="Accounting Voucher View" REMOTEID="{esc(remote_id)}">'
         f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE>"
         "<VOUCHERTYPENAME>Receipt</VOUCHERTYPENAME>"
         f"<REFERENCE>{esc(ref)}</REFERENCE>"
         f"<PARTYLEDGERNAME>{esc(party)}</PARTYLEDGERNAME>"
         "<PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>"
         f"<NARRATION>{esc(narration[:200])}</NARRATION>")
    v += (f"<LEDGERENTRIES.LIST><LEDGERNAME>{esc(party)}</LEDGERNAME>"
          "<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><ISPARTYLEDGER>Yes</ISPARTYLEDGER>"
          f"<AMOUNT>{money(amount)}</AMOUNT>"
          f"<BILLALLOCATIONS.LIST><NAME>{esc(ref)}</NAME><BILLTYPE>On Account"
          f"</BILLTYPE><AMOUNT>{money(amount)}</AMOUNT></BILLALLOCATIONS.LIST>"
          "</LEDGERENTRIES.LIST>")
    v += _ledger(to, "Yes", -amount)
    v += "</VOUCHER>"
    return envelope(company, v)


def purchase_order(company: str, date: str, ref: str, remote_id: str,
                   supplier: str, lines: list, narration: str,
                   due_date: str | None = None) -> str:
    """Purchase Order to a supplier (no stock moves until the goods come).
    Same signs as a Purchase; ISINVOICE No. Unverified against a real Tally."""
    t = totals(lines)
    v = ('<VOUCHER VCHTYPE="Purchase Order" ACTION="Create" '
         f'OBJVIEW="Invoice Voucher View" REMOTEID="{esc(remote_id)}">'
         f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE>"
         "<VOUCHERTYPENAME>Purchase Order</VOUCHERTYPENAME>"
         f"<REFERENCE>{esc(ref)}</REFERENCE>"
         f"<PARTYLEDGERNAME>{esc(supplier)}</PARTYLEDGERNAME>"
         "<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW>"
         "<VCHENTRYMODE>Item Invoice</VCHENTRYMODE><ISINVOICE>No</ISINVOICE>"
         f"<NARRATION>{esc(narration[:200])}</NARRATION>")
    v += _ledger(supplier, "No", t["grand"], party=True)
    v += _ledger(LEDGERS["cgst_in"], "Yes", -t["cgst"])
    v += _ledger(LEDGERS["sgst_in"], "Yes", -t["sgst"])
    if t["round"]:
        v += _ledger(LEDGERS["round"], "Yes", -t["round"])
    body = _inv_lines(lines, -1, LEDGERS["purchase"], "Yes")
    if due_date:
        body = body.replace("<BATCHALLOCATIONS.LIST>",
                            f"<BATCHALLOCATIONS.LIST><ORDERNO>{esc(ref)}</ORDERNO>"
                            f"<ORDERDUEDATE>{due_date}</ORDERDUEDATE>")
    v += body + "</VOUCHER>"
    return envelope(company, v)


def credit_note(company: str, date: str, ref: str, remote_id: str, party: str,
                against_bill: str, lines: list, narration: str) -> str:
    """Credit Note for goods a retailer sent back (a sales return). The
    reverse of a Sales invoice: party credited, items come back in, output
    GST reversed, adjusted against the original bill."""
    t = totals(lines)
    v = ('<VOUCHER VCHTYPE="Credit Note" ACTION="Create" '
         f'OBJVIEW="Invoice Voucher View" REMOTEID="{esc(remote_id)}">'
         f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE>"
         "<VOUCHERTYPENAME>Credit Note</VOUCHERTYPENAME>"
         f"<REFERENCE>{esc(ref)}</REFERENCE>"
         f"<PARTYLEDGERNAME>{esc(party)}</PARTYLEDGERNAME>"
         "<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW>"
         "<VCHENTRYMODE>Item Invoice</VCHENTRYMODE><ISINVOICE>Yes</ISINVOICE>"
         f"<NARRATION>{esc(narration[:200])}</NARRATION>")
    s = (f"<LEDGERENTRIES.LIST><LEDGERNAME>{esc(party)}</LEDGERNAME>"
         "<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><ISPARTYLEDGER>Yes</ISPARTYLEDGER>"
         f"<AMOUNT>{money(t['grand'])}</AMOUNT>"
         f"<BILLALLOCATIONS.LIST><NAME>{esc(against_bill)}</NAME>"
         f"<BILLTYPE>Agst Ref</BILLTYPE><AMOUNT>{money(t['grand'])}</AMOUNT>"
         "</BILLALLOCATIONS.LIST></LEDGERENTRIES.LIST>")
    v += s
    v += _ledger(LEDGERS["cgst_out"], "Yes", -t["cgst"])
    v += _ledger(LEDGERS["sgst_out"], "Yes", -t["sgst"])
    if t["round"]:
        v += _ledger(LEDGERS["round"], "Yes", -t["round"])
    v += _inv_lines(lines, -1, LEDGERS["sales"], "Yes")
    v += "</VOUCHER>"
    return envelope(company, v)
