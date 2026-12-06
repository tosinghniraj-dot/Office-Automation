"""
Phase 4 — Revenue: GST invoices, receipts, outstanding and client profitability.

BillingSettings  numbering, standard rate, bank details and terms (one record).
Invoice          a tax invoice (or a bill, while the firm has no GSTIN). A DRAFT has no number and can be changed;
                 on ISSUE it takes the next number of its financial-year series and the recipient details are fixed,
                 as Rule 46 of the CGST Rules requires. An issued invoice is never edited or deleted — it can only be
                 CANCELLED (the number stays used, so the series has no gaps).
InvoiceLine      one line: professional fees (taxable) or a reimbursement as pure agent (outside the value of
                 supply under Rule 33 of the CGST Rules, so no GST).
Receipt          money received from a client (with TDS deducted by the client), allocated to invoices.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.india import STATE_CHOICES, STATE_NAMES

TWO = Decimal("0.01")
ZERO = Decimal("0")
SERIES_RE = re.compile(r"^[A-Za-z0-9/-]*$")


def money(value):
    return Decimal(value or 0).quantize(TWO, rounding=ROUND_HALF_UP)


def fy_of(day):
    """'2026-27' for any date from 1 Apr 2026 to 31 Mar 2027."""
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def fy_short(fy):
    return f"{fy[2:4]}-{fy[-2:]}"  # '2026-27' → '26-27'


class BillingSettings(models.Model):
    invoice_prefix = models.CharField(
        max_length=8, default="NSC/", blank=True,
        help_text="Start of every invoice number, e.g. NSC/ → NSC/26-27/0001. Letters, digits, '/' and '-' only "
                  "(Rule 46(b): at most 16 characters in all).")
    receipt_prefix = models.CharField(max_length=8, default="RCT/", blank=True)
    number_digits = models.PositiveSmallIntegerField(default=4, help_text="Running number width, e.g. 4 → 0001")
    gst_rate = models.DecimalField("GST rate (%)", max_digits=5, decimal_places=2, default=Decimal("18.00"))
    default_sac = models.CharField(
        "Default SAC", max_length=8, default="998222",
        help_text="Used when a service has no SAC of its own. 998222 = accounting and bookkeeping services.")
    standard_hourly_rate = models.DecimalField(
        "Standard hourly rate (₹)", max_digits=10, decimal_places=2, default=Decimal("1500.00"),
        help_text="For time billed to hourly clients without their own rate.")
    payment_days = models.PositiveSmallIntegerField("Payment due in (days)", default=15)
    bank_details = models.TextField(blank=True, help_text="Printed on the invoice, e.g. bank, A/c no., IFSC, UPI ID")
    terms = models.TextField(
        blank=True, default="Payment within the due date is requested. TDS, if deducted, may kindly be deposited "
                            "and the certificate shared.")
    signatory = models.CharField(max_length=80, default="Partner", help_text="Printed under the firm's name")

    class Meta:
        verbose_name = verbose_name_plural = "billing settings"

    def __str__(self):
        return "Billing settings"

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()

    def clean(self):
        errors = {}
        for f in ("invoice_prefix", "receipt_prefix"):
            if not SERIES_RE.match(getattr(self, f) or ""):
                errors[f] = "Only letters, digits, '/' and '-'."
        if not 3 <= self.number_digits <= 6:
            errors["number_digits"] = "3 to 6."
        if len(self.number_for("2026-27", 1)) > 16:
            errors["invoice_prefix"] = "Too long: invoice numbers may have at most 16 characters (Rule 46(b))."
        if not (ZERO <= self.gst_rate <= Decimal("28")):
            errors["gst_rate"] = "0 to 28."
        if errors:
            raise ValidationError(errors)

    def number_for(self, fy, seq, prefix=None):
        prefix = self.invoice_prefix if prefix is None else prefix
        return f"{prefix}{fy_short(fy)}/{seq:0{self.number_digits}d}"


class Invoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        ISSUED = "ISSUED", "Issued"
        CANCELLED = "CANCELLED", "Cancelled"

    class TaxType(models.TextChoices):
        INTRA = "INTRA", "CGST + SGST (same state)"
        INTER = "INTER", "IGST (other state)"
        NONE = "NONE", "No GST (firm not registered)"

    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="invoices")
    gst_registration = models.ForeignKey(
        "clients.GSTRegistration", null=True, blank=True, on_delete=models.PROTECT, related_name="invoices",
        verbose_name="Bill to GSTIN", help_text="Blank = the client is billed without a GSTIN (unregistered).")
    date = models.DateField("Invoice date", default=timezone.localdate)
    billing_month = models.CharField(max_length=7, blank=True, help_text="e.g. 2026-11: the month these fees are for")
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.DRAFT, db_index=True)
    # numbering (on issue)
    fy = models.CharField(max_length=7, blank=True, db_index=True)
    seq = models.PositiveIntegerField(null=True, blank=True)
    number = models.CharField(max_length=16, blank=True, db_index=True)
    # recipient and tax, fixed on issue (Rule 46)
    recipient_name = models.CharField(max_length=200, blank=True)
    recipient_address = models.TextField(blank=True)
    recipient_gstin = models.CharField(max_length=15, blank=True)
    recipient_state = models.CharField(max_length=2, choices=STATE_CHOICES, blank=True)
    place_of_supply = models.CharField(max_length=2, choices=STATE_CHOICES, blank=True)
    supplier_gstin = models.CharField(max_length=15, blank=True)
    supplier_state = models.CharField(max_length=2, choices=STATE_CHOICES, blank=True)
    tax_type = models.CharField(max_length=5, choices=TaxType.choices, default=TaxType.INTRA)
    # totals
    taxable_value = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    cgst = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    sgst = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    igst = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    reimbursements = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    round_off = models.DecimalField(max_digits=6, decimal_places=2, default=ZERO)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    notes = models.TextField(blank=True, help_text="Printed on the invoice")
    cancel_reason = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    issued_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    tally_exported_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-date", "-seq", "-pk"]
        constraints = [models.UniqueConstraint(fields=["fy", "seq"], condition=models.Q(seq__isnull=False),
                                               name="uniq_invoice_fy_seq")]

    def __str__(self):
        return f"{self.number or 'Draft'} · {self.client.name}"

    def get_absolute_url(self):
        return reverse("billing:invoice", args=[self.pk])

    @property
    def is_draft(self):
        return self.status == self.Status.DRAFT

    @property
    def tone(self):
        if self.status == self.Status.DRAFT:
            return "amber"
        if self.status == self.Status.CANCELLED:
            return "grey"
        return "green" if self.balance <= 0 else "blue"

    @property
    def tax_total(self):
        return self.cgst + self.sgst + self.igst

    @property
    def place_of_supply_name(self):
        return STATE_NAMES.get(self.place_of_supply, "")

    @property
    def recipient_state_name(self):
        return STATE_NAMES.get(self.recipient_state, "")

    @property
    def received(self):
        return sum((a.amount for a in self.allocations.filter(receipt__cancelled=False)), ZERO)

    @property
    def balance(self):
        return ZERO if self.status != self.Status.ISSUED else self.total - self.received

    # ── recipient, tax type, totals ─────────────────────────────────────────

    def fill_parties(self):
        """Recipient, place of supply and tax type, from the masters (drafts only)."""
        from apps.core.models import FirmProfile

        firm = FirmProfile.get()
        self.supplier_gstin = firm.gstin or ""
        self.supplier_state = (firm.gstin[:2] if firm.gstin else firm.state) or ""
        c = self.client
        self.recipient_name = c.name
        reg = self.gst_registration
        if reg:
            self.recipient_gstin = reg.gstin
            self.recipient_state = reg.gstin[:2]
            self.recipient_address = getattr(reg, "address", "") or self._client_address()
            # place of supply, services to a registered person: location of the recipient (s. 12(2)(a) IGST Act)
            self.place_of_supply = reg.gstin[:2]
        else:
            self.recipient_gstin = ""
            self.recipient_state = c.state or ""
            self.recipient_address = self._client_address()
            # unregistered: the recipient's address on record, else the location of the supplier (s. 12(2)(b))
            self.place_of_supply = c.state or self.supplier_state
        if not self.supplier_gstin:
            self.tax_type = self.TaxType.NONE
        elif self.place_of_supply and self.place_of_supply != self.supplier_state:
            self.tax_type = self.TaxType.INTER
        else:
            self.tax_type = self.TaxType.INTRA

    def _client_address(self):
        c = self.client
        parts = [c.address.strip(), " ".join(p for p in (c.city, c.pincode) if p)]
        return "\n".join(p for p in parts if p)

    def recalculate(self):
        lines = list(self.lines.all())
        taxable = sum((money(l.amount) for l in lines if not l.is_reimbursement), ZERO)
        reimb = sum((money(l.amount) for l in lines if l.is_reimbursement), ZERO)
        self.cgst = self.sgst = self.igst = ZERO
        if self.tax_type != self.TaxType.NONE:
            for rate in {l.gst_rate for l in lines if not l.is_reimbursement}:
                base = sum((money(l.amount) for l in lines if not l.is_reimbursement and l.gst_rate == rate), ZERO)
                if self.tax_type == self.TaxType.INTER:
                    self.igst += money(base * rate / 100)
                else:
                    half = money(base * rate / 200)
                    self.cgst += half
                    self.sgst += half
        exact = taxable + self.cgst + self.sgst + self.igst + reimb
        self.taxable_value, self.reimbursements = taxable, reimb
        self.total = exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        self.round_off = self.total - exact

    def tax_lines(self):
        """[(label, rate, amount)] for the print-out."""
        rates = sorted({l.gst_rate for l in self.lines.all() if not l.is_reimbursement})
        out = []
        for rate in rates:
            base = sum((money(l.amount) for l in self.lines.all() if not l.is_reimbursement and l.gst_rate == rate), ZERO)
            if self.tax_type == self.TaxType.INTER:
                out.append(("IGST", rate, money(base * rate / 100)))
            elif self.tax_type == self.TaxType.INTRA:
                out += [("CGST", rate / 2, money(base * rate / 200)), ("SGST", rate / 2, money(base * rate / 200))]
        return out


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    description = models.CharField(max_length=255)
    sac = models.CharField("SAC", max_length=8, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1"))
    rate = models.DecimalField(max_digits=12, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO, editable=False)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("18.00"))
    is_reimbursement = models.BooleanField(
        "Reimbursement (pure agent)", default=False,
        help_text="Government fees or other amounts paid on the client's behalf as pure agent — no GST (Rule 33).")
    task = models.ForeignKey("work.Task", null=True, blank=True, on_delete=models.SET_NULL, related_name="invoice_lines")
    time_entries = models.ManyToManyField("work.TimeEntry", blank=True, related_name="invoice_lines",
                                          help_text="The time billed on this line (so it is not billed twice).")
    order = models.PositiveSmallIntegerField(default=10)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.description

    def save(self, *args, **kwargs):
        self.amount = money(Decimal(self.quantity or 0) * Decimal(self.rate or 0))
        if self.is_reimbursement:
            self.gst_rate = ZERO
        super().save(*args, **kwargs)


class ServiceRate(models.Model):
    """SAC and standard fee of a service in the catalogue, for invoices."""

    service = models.OneToOneField("compliance.Service", on_delete=models.CASCADE, related_name="billing_rate")
    sac = models.CharField("SAC", max_length=8, blank=True)
    fee = models.DecimalField("Standard fee per assignment (₹)", max_digits=12, decimal_places=2, null=True, blank=True,
                              help_text="Proposed on drafts for per-assignment clients when the work is completed.")

    def __str__(self):
        return f"{self.service} · {self.sac}"


class Receipt(models.Model):
    class Mode(models.TextChoices):
        BANK = "BANK", "Bank transfer (NEFT / RTGS / IMPS)"
        UPI = "UPI", "UPI"
        CHEQUE = "CHEQUE", "Cheque"
        CASH = "CASH", "Cash"
        OTHER = "OTHER", "Other"

    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="receipts")
    date = models.DateField(default=timezone.localdate)
    fy = models.CharField(max_length=7, db_index=True)
    seq = models.PositiveIntegerField()
    number = models.CharField(max_length=16)
    amount = models.DecimalField("Amount received (₹)", max_digits=14, decimal_places=2)
    tds = models.DecimalField("TDS deducted by the client (₹)", max_digits=14, decimal_places=2, default=ZERO)
    mode = models.CharField(max_length=6, choices=Mode.choices, default=Mode.BANK)
    reference = models.CharField(max_length=80, blank=True, help_text="UTR / cheque no. / UPI ref.")
    notes = models.CharField(max_length=255, blank=True)
    cancelled = models.BooleanField(default=False)
    cancel_reason = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    tally_exported_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-date", "-seq"]
        constraints = [models.UniqueConstraint(fields=["fy", "seq"], name="uniq_receipt_fy_seq")]

    def __str__(self):
        return f"{self.number} · {self.client.name}"

    @property
    def settled(self):
        """Amount received + TDS: what the client has discharged."""
        return self.amount + self.tds

    @property
    def allocated(self):
        return sum((a.amount for a in self.allocations.all()), ZERO)

    @property
    def on_account(self):
        return self.settled - self.allocated


class ReceiptAllocation(models.Model):
    receipt = models.ForeignKey(Receipt, on_delete=models.CASCADE, related_name="allocations")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="allocations")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["receipt", "invoice"], name="uniq_allocation")]


class TallySettings(models.Model):
    """Ledger and voucher-type names exactly as they are in the firm's own Tally company."""

    class PartyName(models.TextChoices):
        NAME = "NAME", "Client name"
        NAME_FILE = "NAME_FILE", "Client name (File No.)"

    party_name = models.CharField(
        "Party ledger name", max_length=10, choices=PartyName.choices, default=PartyName.NAME,
        help_text="How client ledgers are named in Tally. Must match existing ledgers, or Tally creates none "
                  "and refuses the voucher.")
    party_group = models.CharField(max_length=60, default="Sundry Debtors")
    sales_voucher_type = models.CharField(max_length=60, default="Sales")
    receipt_voucher_type = models.CharField(max_length=60, default="Receipt")
    fees_ledger = models.CharField("Professional fees ledger", max_length=100, default="Professional Fees")
    fees_group = models.CharField(max_length=60, default="Sales Accounts")
    cgst_ledger = models.CharField("CGST ledger", max_length=100, default="Output CGST")
    sgst_ledger = models.CharField("SGST ledger", max_length=100, default="Output SGST")
    igst_ledger = models.CharField("IGST ledger", max_length=100, default="Output IGST")
    reimbursement_ledger = models.CharField(
        max_length=100, default="Reimbursement of Expenses",
        help_text="Amounts recovered as pure agent (Rule 33) — usually the ledger to which the payment was debited.")
    reimbursement_group = models.CharField(max_length=60, default="Loans & Advances (Asset)")
    round_off_ledger = models.CharField(max_length=100, default="Round Off")
    round_off_group = models.CharField(max_length=60, default="Indirect Expenses")
    bank_ledger = models.CharField(
        "Bank ledger", max_length=100, default="Bank Account",
        help_text="Receipts by bank transfer, UPI and cheque are debited here.")
    cash_ledger = models.CharField(max_length=100, default="Cash")
    tds_ledger = models.CharField("TDS receivable ledger", max_length=100, default="TDS Receivable")
    tds_group = models.CharField(max_length=60, default="Loans & Advances (Asset)")

    class Meta:
        verbose_name = verbose_name_plural = "Tally settings"

    def __str__(self):
        return "Tally settings"

    @classmethod
    def get(cls):
        obj = cls.objects.order_by("pk").first()
        return obj or cls.objects.create()

    def party_ledger(self, client):
        if self.party_name == self.PartyName.NAME_FILE and client.file_no:
            return f"{client.name} ({client.file_no})"
        return client.name


class TallyExport(models.Model):
    """One XML file given out for Tally, so the office knows what has already gone in."""

    at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    date_from = models.DateField()
    date_to = models.DateField()
    what = models.CharField(max_length=60)
    invoices = models.PositiveIntegerField(default=0)
    receipts = models.PositiveIntegerField(default=0)
    ledgers = models.PositiveIntegerField(default=0)
    included_earlier = models.BooleanField(default=False)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"Tally export {self.date_from:%d-%m-%Y} to {self.date_to:%d-%m-%Y}"
