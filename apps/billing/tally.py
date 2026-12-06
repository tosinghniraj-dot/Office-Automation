"""
Export of invoices and receipts to Tally (TallyPrime / Tally.ERP 9) as an XML file for
Gateway of Tally → Import → Transactions (or Masters for the ledger file).

Sales voucher (one per issued invoice)
    Dr  Client ledger           invoice total     bill-wise: New Ref = invoice number
    Cr  Professional fees       taxable value
    Cr  Output CGST / SGST      or Output IGST
    Cr  Reimbursement ledger    pure-agent recoveries (no GST, Rule 33)
    Cr/Dr Round off             the rounding on the invoice
A cancelled invoice that never went to Tally goes as a cancelled voucher, so the series in Tally has no gap.
An invoice cancelled after it went to Tally must be cancelled in Tally by hand; the export page lists them.

Receipt voucher (one per receipt)
    Dr  Bank (or Cash)          amount received
    Dr  TDS receivable          TDS deducted by the client
    Cr  Client ledger           amount + TDS      bill-wise: Agst Ref per invoice settled, On Account for the rest

Ledger and voucher-type names come from Tally settings and must match the Tally company exactly. Always try a
new file first on a backup copy of the Tally company.
"""
import xml.etree.ElementTree as ET
from decimal import Decimal

from django.db.models import F
from django.utils import timezone

from apps.billing.models import ZERO, Invoice, Receipt, TallySettings, money
from apps.core.india import STATE_NAMES


def _d(day):
    return day.strftime("%Y%m%d")


def _amt(x):
    return f"{money(x):.2f}"


def _sub(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, tag, attrs)
    if text is not None:
        el.text = str(text)
    return el


def _envelope(report):
    env = ET.Element("ENVELOPE")
    head = _sub(env, "HEADER")
    _sub(head, "TALLYREQUEST", "Import Data")
    imp = _sub(_sub(env, "BODY"), "IMPORTDATA")
    desc = _sub(imp, "REQUESTDESC")
    _sub(desc, "REPORTNAME", report)
    req = _sub(imp, "REQUESTDATA")
    return env, req


def _entry(voucher, ledger, amount, debit, bills=()):
    """Tally: debit amounts are negative with ISDEEMEDPOSITIVE Yes; credits positive with No."""
    e = _sub(voucher, "ALLLEDGERENTRIES.LIST")
    _sub(e, "LEDGERNAME", ledger)
    _sub(e, "ISDEEMEDPOSITIVE", "Yes" if debit else "No")
    _sub(e, "ISPARTYLEDGER", "Yes" if bills else "No")
    _sub(e, "AMOUNT", _amt(-amount if debit else amount))
    for name, kind, value in bills:
        b = _sub(e, "BILLALLOCATIONS.LIST")
        if name:
            _sub(b, "NAME", name)
        _sub(b, "BILLTYPE", kind)
        _sub(b, "AMOUNT", _amt(-value if debit else value))
    return e


def _voucher(req, vtype, day, number, narration, party, ts_extra=None, cancelled=False):
    msg = _sub(req, "TALLYMESSAGE", **{"xmlns:UDF": "TallyUDF"})
    v = _sub(msg, "VOUCHER", VCHTYPE=vtype, ACTION="Create", OBJVIEW="Accounting Voucher View")
    _sub(v, "DATE", _d(day))
    _sub(v, "VOUCHERTYPENAME", vtype)
    _sub(v, "VOUCHERNUMBER", number)
    _sub(v, "REFERENCE", number)
    _sub(v, "PARTYLEDGERNAME", party)
    for k, val in (ts_extra or {}).items():
        if val:
            _sub(v, k, val)
    _sub(v, "NARRATION", narration[:500])
    _sub(v, "PERSISTEDVIEW", "Accounting Voucher View")
    _sub(v, "ISINVOICE", "No")
    if cancelled:
        _sub(v, "ISCANCELLED", "Yes")
    return v


def invoice_voucher(req, inv, ts):
    party = ts.party_ledger(inv.client)
    extra = {"PARTYGSTIN": inv.recipient_gstin, "PLACEOFSUPPLY": STATE_NAMES.get(inv.place_of_supply, ""),
             "STATENAME": STATE_NAMES.get(inv.recipient_state, ""), "PARTYNAME": inv.recipient_name}
    lines = "; ".join(l.description for l in inv.lines.all())
    if inv.status == Invoice.Status.CANCELLED:
        return _voucher(req, ts.sales_voucher_type, inv.date, inv.number,
                        f"Cancelled: {inv.cancel_reason}", party, extra, cancelled=True)
    v = _voucher(req, ts.sales_voucher_type, inv.date, inv.number, f"Being professional fees: {lines}", party, extra)
    _entry(v, party, inv.total, True, bills=[(inv.number, "New Ref", inv.total)])
    if inv.taxable_value:
        _entry(v, ts.fees_ledger, inv.taxable_value, False)
    for amount, ledger in ((inv.cgst, ts.cgst_ledger), (inv.sgst, ts.sgst_ledger), (inv.igst, ts.igst_ledger)):
        if amount:
            _entry(v, ledger, amount, False)
    if inv.reimbursements:
        _entry(v, ts.reimbursement_ledger, inv.reimbursements, False)
    if inv.round_off:  # positive: total rounded up → credit; negative → debit
        _entry(v, ts.round_off_ledger, abs(inv.round_off), inv.round_off < 0)
    return v


def receipt_voucher(req, r, ts):
    party = ts.party_ledger(r.client)
    narration = f"Being amount received from {r.client.name} by {r.get_mode_display()}"
    if r.reference:
        narration += f", ref. {r.reference}"
    if r.tds:
        narration += f"; TDS deducted by the client Rs. {_amt(r.tds)}"
    v = _voucher(req, ts.receipt_voucher_type, r.date, r.number, narration, party)
    bills = [(a.invoice.number, "Agst Ref", a.amount) for a in r.allocations.select_related("invoice")]
    on_account = r.settled - sum((b[2] for b in bills), ZERO)
    if on_account > 0:
        bills.append(("", "On Account", on_account))
    _entry(v, ts.cash_ledger if r.mode == Receipt.Mode.CASH else ts.bank_ledger, r.amount, True)
    if r.tds:
        _entry(v, ts.tds_ledger, r.tds, True)
    _entry(v, party, r.settled, False, bills=bills)
    return v


def _ledger(req, name, group, **fields):
    msg = _sub(req, "TALLYMESSAGE", **{"xmlns:UDF": "TallyUDF"})
    led = _sub(msg, "LEDGER", NAME=name, ACTION="Create")
    names = _sub(_sub(led, "LANGUAGENAME.LIST"), "NAME.LIST", TYPE="String")
    _sub(names, "NAME", name)
    _sub(led, "PARENT", group)
    for k, val in fields.items():
        if isinstance(val, list):
            box = _sub(led, f"{k}.LIST", TYPE="String")
            for line in val:
                _sub(box, k, line)
        elif val:
            _sub(led, k, val)
    return led


def party_ledgers(req, clients, ts):
    n = 0
    for c in clients:
        reg = c.gst_registrations.order_by("pk").first() if hasattr(c, "gst_registrations") else None
        gstin = reg.gstin if reg else ""
        state = STATE_NAMES.get(gstin[:2] if gstin else (c.state or ""), "")
        address = [x for x in (c.address or "").splitlines() if x.strip()][:4]
        if c.city:
            address.append(" ".join(p for p in (c.city, c.pincode) if p))
        _ledger(req, ts.party_ledger(c), ts.party_group, ISBILLWISEON="Yes", AFFECTSSTOCK="No",
                ADDRESS=address, LEDSTATENAME=state, COUNTRYNAME="India" if state else "",
                PARTYGSTIN=gstin, GSTREGISTRATIONTYPE="Regular" if gstin else "Unregistered",
                INCOMETAXNUMBER=c.pan, PINCODE=c.pincode, EMAIL=c.email, LEDGERMOBILE=c.mobile)
        n += 1
    return n


def firm_ledgers(req, ts):
    rows = [(ts.fees_ledger, ts.fees_group, {}),
            (ts.cgst_ledger, "Duties & Taxes", {"TAXTYPE": "GST", "GSTDUTYHEAD": "Central Tax"}),
            (ts.sgst_ledger, "Duties & Taxes", {"TAXTYPE": "GST", "GSTDUTYHEAD": "State Tax"}),
            (ts.igst_ledger, "Duties & Taxes", {"TAXTYPE": "GST", "GSTDUTYHEAD": "Integrated Tax"}),
            (ts.reimbursement_ledger, ts.reimbursement_group, {}),
            (ts.round_off_ledger, ts.round_off_group, {}),
            (ts.tds_ledger, ts.tds_group, {}),
            (ts.bank_ledger, "Bank Accounts", {}),
            (ts.cash_ledger, "Cash-in-Hand", {})]
    for name, group, extra in rows:
        _ledger(req, name, group, **extra)
    return len(rows)


def _bytes(env):
    ET.indent(env)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(env, encoding="utf-8")


def select(date_from, date_to, include_earlier=False):
    inv = (Invoice.objects.filter(date__gte=date_from, date__lte=date_to)
           .exclude(status=Invoice.Status.DRAFT).select_related("client").prefetch_related("lines")
           .order_by("date", "seq"))
    rec = (Receipt.objects.filter(date__gte=date_from, date__lte=date_to, cancelled=False)
           .select_related("client").prefetch_related("allocations__invoice").order_by("date", "seq"))
    # an invoice cancelled after it went to Tally: cancel it there by hand
    cancel_by_hand = list(inv.filter(status=Invoice.Status.CANCELLED, tally_exported_at__isnull=False,
                                     cancelled_at__gt=F("tally_exported_at")))
    receipts_cancelled = list(Receipt.objects.filter(date__gte=date_from, date__lte=date_to, cancelled=True,
                                                     tally_exported_at__isnull=False))
    if not include_earlier:
        inv, rec = inv.filter(tally_exported_at__isnull=True), rec.filter(tally_exported_at__isnull=True)
    return list(inv), list(rec), cancel_by_hand, receipts_cancelled


def vouchers_xml(invoices, receipts, ts=None):
    ts = ts or TallySettings.get()
    env, req = _envelope("Vouchers")
    for inv in invoices:
        invoice_voucher(req, inv, ts)
    for r in receipts:
        receipt_voucher(req, r, ts)
    return _bytes(env)


def ledgers_xml(clients, ts=None, include_firm=True):
    ts = ts or TallySettings.get()
    env, req = _envelope("All Masters")
    n = firm_ledgers(req, ts) if include_firm else 0
    n += party_ledgers(req, clients, ts)
    return _bytes(env), n


def mark_exported(invoices, receipts):
    now = timezone.now()
    Invoice.objects.filter(pk__in=[i.pk for i in invoices]).update(tally_exported_at=now)
    Receipt.objects.filter(pk__in=[r.pk for r in receipts]).update(tally_exported_at=now)


def check_balanced(xml_bytes):
    """Every voucher's entries add up to zero (a Tally import refuses one that does not). Returns problems."""
    root = ET.fromstring(xml_bytes)
    out = []
    for v in root.iter("VOUCHER"):
        total = sum((Decimal(a.text) for e in v.findall("ALLLEDGERENTRIES.LIST") for a in e.findall("AMOUNT")), ZERO)
        if total != 0 and v.findtext("ISCANCELLED") != "Yes":
            out.append(f"{v.findtext('VOUCHERNUMBER')}: differs by {total}")
        for e in v.findall("ALLLEDGERENTRIES.LIST"):
            bills = e.findall("BILLALLOCATIONS.LIST")
            if bills and sum((Decimal(b.findtext("AMOUNT")) for b in bills), ZERO) != Decimal(e.findtext("AMOUNT")):
                out.append(f"{v.findtext('VOUCHERNUMBER')}: bill allocations do not add up")
    return out
