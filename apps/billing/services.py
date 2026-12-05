"""
Billing rules: draft suggestions, issue / cancel with gap-free numbering, receipts with allocation, ageing,
profitability and the GSTR-1 style register.
"""
import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.billing.models import (
    ZERO, BillingSettings, Invoice, InvoiceLine, Receipt, ReceiptAllocation, ServiceRate, fy_of, fy_short, money,
)

# SAC (Scheme of Classification of Services) proposed by area of work. Can be changed per service in Billing settings.
SAC_BY_CATEGORY = {
    "AUDIT": "998221",        # financial auditing services
    "ACCOUNTING": "998222",   # accounting and bookkeeping services
    "LABOUR": "998223",       # payroll services
    "GST": "998231",          # tax consulting and preparation services
    "INCOME_TAX": "998231",
    "TDS": "998231",
    "ROC": "998224",          # other similar services (n.e.c.)
    "OTHER": "998224",
}
INDIVIDUAL_TAX_SAC = "998232"  # individual tax preparation and planning
B2CL_LIMIT = Decimal("100000")  # inter-state supplies to unregistered persons above ₹1 lakh are reported invoice-wise
AGE_BUCKETS = [(0, 30, "0–30 days"), (31, 60, "31–60 days"), (61, 90, "61–90 days"),
               (91, 180, "91–180 days"), (181, None, "Over 180 days")]


def month_bounds(y, m):
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def sac_for(service, client=None):
    rate = ServiceRate.objects.filter(service=service).first()
    if rate and rate.sac:
        return rate.sac
    if service.category == "INCOME_TAX" and client is not None and client.constitution == "INDIVIDUAL":
        return INDIVIDUAL_TAX_SAC
    return SAC_BY_CATEGORY.get(service.category, BillingSettings.get().default_sac)


# ── what is already billed ──────────────────────────────────────────────────

def live_lines():
    return InvoiceLine.objects.exclude(invoice__status=Invoice.Status.CANCELLED)


def unbilled_time(client, upto, extra_only=False):
    from apps.work.models import TimeEntry

    qs = (TimeEntry.objects.filter(client=client, billable=True, approved=True, date__lte=upto)
          .exclude(invoice_lines__in=live_lines()).select_related("task__service", "user"))
    if extra_only:
        qs = qs.filter(kind=TimeEntry.Kind.EXTRA)
    return qs.order_by("date", "pk")


def unbilled_tasks(client, upto):
    """Completed work of a per-assignment client not yet on an invoice."""
    from apps.work.models import Stage, Task

    return (Task.objects.filter(client=client, stage=Stage.COMPLETED, completed_at__date__lte=upto)
            .exclude(invoice_lines__in=live_lines()).select_related("service").order_by("completed_at"))


# ── drafts ──────────────────────────────────────────────────────────────────

def suggest_lines(client, y, m):
    """Lines proposed for `client` for month y-m, by its billing basis. Each: dict for InvoiceLine + 'entries'."""
    cfg = BillingSettings.get()
    start, end = month_bounds(y, m)
    label = start.strftime("%B %Y")
    basis = client.billing_basis
    lines = []
    if basis in ("RETAINER", "RETAINER_EXTRA") and client.monthly_fee:
        lines.append(dict(description=f"Professional fees — retainer for {label}", sac=cfg.default_sac,
                          quantity=Decimal("1"), rate=money(client.monthly_fee), entries=[], task=None))
    if basis in ("HOURLY", "RETAINER_EXTRA"):
        rate = money(client.hourly_rate or cfg.standard_hourly_rate)
        groups = defaultdict(list)
        for e in unbilled_time(client, end, extra_only=(basis == "RETAINER_EXTRA")):
            groups[e.task.service if e.task_id else None].append(e)
        for service, entries in groups.items():
            hours = (Decimal(sum(e.minutes for e in entries)) / 60).quantize(Decimal("0.01"))
            what = service.name if service else "Professional services"
            extra = " (additional time)" if basis == "RETAINER_EXTRA" else ""
            lines.append(dict(description=f"{what}{extra} — {hours} hours up to {end:%d-%m-%Y}",
                              sac=sac_for(service, client) if service else cfg.default_sac,
                              quantity=hours, rate=rate, entries=entries, task=None))
    if basis == "ASSIGNMENT":
        for t in unbilled_tasks(client, end):
            fee = getattr(ServiceRate.objects.filter(service=t.service).first(), "fee", None) or ZERO
            lines.append(dict(description=f"{t.service.name} — {t.period_label}", sac=sac_for(t.service, client),
                              quantity=Decimal("1"), rate=money(fee), entries=[], task=t))
    return lines


def default_registration(client):
    return client.gst_registrations.filter(is_active=True).order_by("pk").first()


@transaction.atomic
def create_draft(client, y, m, user, lines=None, invoice_date=None):
    """A DRAFT invoice for client and month (lines suggested unless given). Returns the invoice, or None when
    there is nothing to bill."""
    lines = suggest_lines(client, y, m) if lines is None else lines
    if not lines:
        return None
    cfg = BillingSettings.get()
    inv = Invoice(client=client, gst_registration=default_registration(client), billing_month=f"{y}-{m:02d}",
                  date=invoice_date or timezone.localdate(), created_by=user)
    inv.fill_parties()
    inv.save()
    for i, ln in enumerate(lines, start=1):
        line = InvoiceLine.objects.create(
            invoice=inv, description=ln["description"][:255], sac=ln.get("sac", ""), quantity=ln["quantity"],
            rate=ln["rate"], gst_rate=cfg.gst_rate, task=ln.get("task"), order=i * 10,
            is_reimbursement=ln.get("is_reimbursement", False))
        if ln.get("entries"):
            line.time_entries.set(ln["entries"])
    inv.recalculate()
    inv.save()
    return inv


def monthly_drafts(y, m, user):
    """Drafts for every active client that has something to bill for the month and no invoice for it yet.
    Returns (created, skipped_existing)."""
    from apps.clients.models import Client

    period = f"{y}-{m:02d}"
    created, existing = [], 0
    for c in Client.objects.filter(status="ACTIVE").order_by("name"):
        if c.invoices.filter(billing_month=period).exclude(status=Invoice.Status.CANCELLED).exists():
            existing += 1
            continue
        inv = create_draft(c, y, m, user)
        if inv:
            created.append(inv)
    return created, existing


# ── issue / cancel ──────────────────────────────────────────────────────────

def issue_problems(inv):
    problems = []
    if inv.status != Invoice.Status.DRAFT:
        problems.append("Only a draft can be issued.")
    lines = list(inv.lines.all())
    if not lines:
        problems.append("Add at least one line.")
    if any(l.amount <= 0 for l in lines):
        problems.append("Every line needs an amount above zero.")
    if any(not l.sac and not l.is_reimbursement for l in lines) and inv.supplier_gstin:
        problems.append("Every fee line needs a SAC (Rule 46(g)).")
    if inv.date > timezone.localdate():
        problems.append("The invoice date cannot be in the future.")
    fy = fy_of(inv.date)
    last = (Invoice.objects.filter(fy=fy, seq__isnull=False).exclude(pk=inv.pk)
            .order_by("-seq").values_list("date", flat=True).first())
    if last and inv.date < last:
        problems.append(f"The last invoice of {fy} is dated {last:%d-%m-%Y}; an invoice cannot be dated earlier "
                        "(the serial numbers must run in date order).")
    reg = inv.gst_registration
    if reg and reg.client_id != inv.client_id:
        problems.append("The GSTIN chosen is not this client's.")
    return problems


@transaction.atomic
def issue(inv, user):
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    problems = issue_problems(inv)
    if problems:
        raise ValidationError(problems)
    cfg = BillingSettings.get()
    inv.fill_parties()  # recipient and tax fixed from the masters as they stand today
    inv.recalculate()
    fy = fy_of(inv.date)
    seq = (Invoice.objects.filter(fy=fy).aggregate(m=Max("seq"))["m"] or 0) + 1
    inv.fy, inv.seq = fy, seq
    inv.number = cfg.number_for(fy, seq)
    inv.due_date = inv.date + timedelta(days=cfg.payment_days)
    inv.status = Invoice.Status.ISSUED
    inv.issued_by, inv.issued_at = user, timezone.now()
    inv.save()
    return inv


@transaction.atomic
def cancel(inv, user, reason):
    inv.refresh_from_db()
    if inv.status != Invoice.Status.ISSUED:
        raise ValidationError("Only an issued invoice can be cancelled.")
    if not (reason or "").strip():
        raise ValidationError("Give the reason for cancelling.")
    if inv.allocations.filter(receipt__cancelled=False).exists():
        raise ValidationError("Money received is allocated to this invoice. Cancel or re-allocate the receipt first.")
    inv.status = Invoice.Status.CANCELLED
    inv.cancel_reason = reason.strip()[:200]
    inv.cancelled_at = timezone.now()
    inv.save()
    return inv


# ── receipts ────────────────────────────────────────────────────────────────

def open_invoices(client):
    out = []
    for inv in (client.invoices.filter(status=Invoice.Status.ISSUED).order_by("date", "seq")
                .prefetch_related("allocations__receipt")):
        if inv.balance > 0:
            out.append(inv)
    return out


@transaction.atomic
def record_receipt(client, user, amount, tds=ZERO, day=None, mode="BANK", reference="", notes="", allocations=None):
    """Record money received. `allocations` = {invoice_pk: amount}; None → oldest invoices first (FIFO).
    Whatever is not allocated stays on account against the client."""
    amount, tds = money(amount), money(tds)
    if amount < 0 or tds < 0 or amount + tds <= 0:
        raise ValidationError("Enter the amount received (and TDS, if any).")
    day = day or timezone.localdate()
    cfg = BillingSettings.get()
    fy = fy_of(day)
    seq = (Receipt.objects.filter(fy=fy).aggregate(m=Max("seq"))["m"] or 0) + 1
    number = f"{cfg.receipt_prefix}{fy_short(fy)}/{seq:0{cfg.number_digits}d}"
    r = Receipt.objects.create(client=client, date=day, fy=fy, seq=seq, number=number, amount=amount, tds=tds,
                               mode=mode, reference=reference, notes=notes, created_by=user)
    allocate(r, allocations)
    return r


def allocate(receipt, allocations=None):
    receipt.allocations.all().delete()
    left = receipt.settled
    invoices = {i.pk: i for i in open_invoices(receipt.client)}
    if allocations:
        for pk, amt in allocations.items():
            amt = money(amt)
            if amt <= 0:
                continue
            inv = invoices.get(int(pk))
            if inv is None:
                raise ValidationError("An invoice chosen is not an open invoice of this client.")
            if amt > inv.balance:
                raise ValidationError(f"{inv.number}: more than its balance of ₹{inv.balance}.")
            if amt > left:
                raise ValidationError("The allocations add up to more than the amount received plus TDS.")
            ReceiptAllocation.objects.create(receipt=receipt, invoice=inv, amount=amt)
            left -= amt
        return
    for inv in invoices.values():  # oldest first
        if left <= 0:
            break
        amt = min(left, inv.balance)
        ReceiptAllocation.objects.create(receipt=receipt, invoice=inv, amount=amt)
        left -= amt


@transaction.atomic
def cancel_receipt(receipt, reason):
    receipt.refresh_from_db()
    if receipt.cancelled:
        raise ValidationError("Already cancelled.")
    if not (reason or "").strip():
        raise ValidationError("Give the reason for cancelling.")
    receipt.cancelled = True
    receipt.cancel_reason = reason.strip()[:200]
    receipt.save()
    receipt.allocations.all().delete()


def apply_on_account(client):
    """Allocate money held on account (unallocated receipts) to open invoices, oldest first."""
    done = ZERO
    for r in client.receipts.filter(cancelled=False).order_by("date", "seq"):
        left = r.on_account
        for inv in open_invoices(client):
            if left <= 0:
                break
            amt = min(left, inv.balance)
            alloc, created = ReceiptAllocation.objects.get_or_create(receipt=r, invoice=inv, defaults={"amount": amt})
            if not created:
                alloc.amount += amt
                alloc.save()
            left -= amt
            done += amt
    return done


# ── outstanding, profitability ──────────────────────────────────────────────

def bucket_of(days):
    for lo, hi, label in AGE_BUCKETS:
        if days >= lo and (hi is None or days <= hi):
            return label
    return AGE_BUCKETS[0][2]


def outstanding(today=None):
    """Per client: balances by age (days since invoice date), on-account money and the net due."""
    today = today or timezone.localdate()
    rows = {}
    for inv in (Invoice.objects.filter(status=Invoice.Status.ISSUED, date__lte=today)
                .select_related("client").prefetch_related("allocations__receipt")):
        bal = inv.balance
        if bal <= 0:
            continue
        row = rows.setdefault(inv.client_id, dict(client=inv.client, buckets={b[2]: ZERO for b in AGE_BUCKETS},
                                                  total=ZERO, overdue=ZERO, invoices=[], on_account=ZERO))
        row["buckets"][bucket_of((today - inv.date).days)] += bal
        row["total"] += bal
        if inv.due_date and inv.due_date < today:
            row["overdue"] += bal
        row["invoices"].append(inv)
    for r in Receipt.objects.filter(cancelled=False).select_related("client").prefetch_related("allocations"):
        if r.on_account > 0:
            row = rows.setdefault(r.client_id, dict(client=r.client, buckets={b[2]: ZERO for b in AGE_BUCKETS},
                                                    total=ZERO, overdue=ZERO, invoices=[], on_account=ZERO))
            row["on_account"] += r.on_account
    out = sorted(rows.values(), key=lambda x: (-x["total"], x["client"].name))
    for row in out:
        row["bucket_list"] = [row["buckets"][b[2]] for b in AGE_BUCKETS]
        row["net"] = row["total"] - row["on_account"]
    totals = dict(bucket_list=[sum((r["buckets"][b[2]] for r in out), ZERO) for b in AGE_BUCKETS],
                  total=sum((r["total"] for r in out), ZERO), overdue=sum((r["overdue"] for r in out), ZERO),
                  on_account=sum((r["on_account"] for r in out), ZERO))
    totals["net"] = totals["total"] - totals["on_account"]
    return out, totals


def client_balance(client):
    due = sum((i.balance for i in client.invoices.filter(status=Invoice.Status.ISSUED)), ZERO)
    on_acc = sum((r.on_account for r in client.receipts.filter(cancelled=False)), ZERO)
    return due, on_acc


def profitability(start, end):
    """Per client for start..end: fees billed (taxable value of issued invoices), hours, cost of time
    (hours × each person's cost rate), margin. Staff without a cost rate are counted in hours, flagged."""
    from apps.work.models import TimeEntry

    rows = {}

    def row(client):
        return rows.setdefault(client.pk, dict(client=client, billed=ZERO, minutes=0, cost=ZERO, uncosted=0,
                                               received=ZERO))

    for inv in Invoice.objects.filter(status=Invoice.Status.ISSUED, date__range=(start, end)).select_related("client"):
        row(inv.client)["billed"] += inv.taxable_value
    for e in (TimeEntry.objects.filter(date__range=(start, end), client__isnull=False)
              .select_related("client", "user")):
        r = row(e.client)
        r["minutes"] += e.minutes
        if e.user.cost_rate_per_hour:
            r["cost"] += money(Decimal(e.minutes) / 60 * e.user.cost_rate_per_hour)
        else:
            r["uncosted"] += e.minutes
    for r in Receipt.objects.filter(cancelled=False, date__range=(start, end)).select_related("client"):
        row(r.client)["received"] += r.settled
    out = []
    for r in rows.values():
        r["margin"] = r["billed"] - r["cost"]
        r["margin_pct"] = round(r["margin"] * 100 / r["billed"], 1) if r["billed"] else None
        r["hours"] = round(r["minutes"] / 60, 2)
        r["per_hour"] = money(r["billed"] * 60 / r["minutes"]) if r["minutes"] else None
        out.append(r)
    out.sort(key=lambda x: (x["margin"], x["client"].name))
    totals = {k: sum((r[k] for r in out), ZERO) for k in ("billed", "cost", "margin", "received")}
    totals["hours"] = round(sum(r["minutes"] for r in out) / 60, 2)
    totals["margin_pct"] = round(totals["margin"] * 100 / totals["billed"], 1) if totals["billed"] else None
    return out, totals


# ── register (GSTR-1 working) ───────────────────────────────────────────────

def register(start, end):
    invs = list(Invoice.objects.filter(date__range=(start, end)).exclude(status=Invoice.Status.DRAFT)
                .select_related("client").prefetch_related("lines").order_by("date", "seq"))
    issued = [i for i in invs if i.status == Invoice.Status.ISSUED]
    b2b = [i for i in issued if i.recipient_gstin and i.tax_type != Invoice.TaxType.NONE]
    unreg = [i for i in issued if not i.recipient_gstin and i.tax_type != Invoice.TaxType.NONE]
    b2cl = [i for i in unreg if i.tax_type == Invoice.TaxType.INTER and i.total > B2CL_LIMIT]
    b2cs = defaultdict(lambda: dict(taxable=ZERO, igst=ZERO, cgst=ZERO, sgst=ZERO))
    for i in unreg:
        if i in b2cl:
            continue
        for ln in i.lines.all():
            if ln.is_reimbursement:
                continue
            key = (i.place_of_supply, "Inter-state" if i.tax_type == Invoice.TaxType.INTER else "Intra-state", ln.gst_rate)
            b2cs[key]["taxable"] += ln.amount
    for (pos, kind, rate), v in b2cs.items():
        if kind == "Inter-state":
            v["igst"] = money(v["taxable"] * rate / 100)
        else:
            v["cgst"] = v["sgst"] = money(v["taxable"] * rate / 200)
    sac = defaultdict(lambda: dict(taxable=ZERO, igst=ZERO, cgst=ZERO, sgst=ZERO, rate=ZERO, qty=ZERO))
    for i in issued:
        if i.tax_type == Invoice.TaxType.NONE:
            continue
        for ln in i.lines.all():
            if ln.is_reimbursement:
                continue
            v = sac[(ln.sac, ln.gst_rate)]
            v["taxable"] += ln.amount
            v["qty"] += ln.quantity
            if i.tax_type == Invoice.TaxType.INTER:
                v["igst"] += money(ln.amount * ln.gst_rate / 100)
            else:
                v["cgst"] += money(ln.amount * ln.gst_rate / 200)
                v["sgst"] += money(ln.amount * ln.gst_rate / 200)
    numbered = [i for i in invs if i.seq]
    docs = None
    if numbered:
        docs = dict(first=numbered[0].number, last=numbered[-1].number, total=len(numbered),
                    cancelled=sum(1 for i in numbered if i.status == Invoice.Status.CANCELLED))
    return dict(all=invs, b2b=b2b, b2cl=b2cl, b2cs=dict(b2cs), sac=dict(sac), docs=docs)


# ── amount in words (Indian system) ─────────────────────────────────────────

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _three(n):
    h, rest = divmod(n, 100)
    parts = [_ONES[h] + " Hundred"] if h else []
    if rest:
        parts.append(_two(rest))
    return " ".join(parts)


def number_words(n):
    n = int(n)
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append(number_words(crore) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if n:
        parts.append(_three(n))
    return " ".join(parts)


def amount_in_words(amount):
    amount = money(amount)
    rupees = int(amount)
    paise = int((amount - rupees) * 100)
    text = f"Rupees {number_words(rupees)}"
    if paise:
        text += f" and {_two(paise)} Paise"
    return text + " Only"


def unbilled_summary():
    """Approved billable time not yet billed, per client (for the billing home page)."""
    from apps.work.models import TimeEntry

    rows = defaultdict(int)
    for cid, minutes in (TimeEntry.objects.filter(billable=True, approved=True, client__isnull=False)
                         .exclude(invoice_lines__in=live_lines()).values_list("client_id", "minutes")):
        rows[cid] += minutes
    return rows


