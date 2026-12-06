"""
Default service catalogue loaded on first install (and by `python manage.py seed_services`).

Due dates are the normal statutory dates. They are DEFAULTS: every rule can be edited on the
Service Catalogue page, and any extension by CBIC / CBDT / MCA is recorded as a Due Date Extension
with its notification reference. Verify the catalogue against the latest notifications before relying
on it, particularly for income-tax items: the Income-tax Act, 2025 applies from 1 April 2026 and
renumbers several forms, so form names are given in general terms here.

Fields: code, name, category, frequency, level, gst_schemes, month_offset, day,
        year_end_offset, year_end_day, qrmp_state_day, statutory, form, law_reference, notes
"""

SERVICES = [
    # ── GST (per GSTIN) ──────────────────────────────────────────────────────
    ("GSTR1_M", "GSTR-1 (monthly)", "GST", "MONTHLY", "GSTIN", "MONTHLY", 1, 11, None, None, False, True,
     "GSTR-1", "Sec. 37 CGST Act; Rule 59", "Outward supplies — 11th of next month."),
    ("GSTR1_Q", "GSTR-1 (quarterly – QRMP)", "GST", "QUARTERLY", "GSTIN", "QRMP", 1, 13, None, None, False, True,
     "GSTR-1", "Sec. 37 CGST Act; Rule 59", "QRMP taxpayers — 13th of month after the quarter (IFF optional for months 1–2)."),
    ("GSTR3B_M", "GSTR-3B (monthly)", "GST", "MONTHLY", "GSTIN", "MONTHLY", 1, 20, None, None, False, True,
     "GSTR-3B", "Sec. 39 CGST Act; Rule 61", "Summary return with tax payment — 20th of next month."),
    ("GSTR3B_Q", "GSTR-3B (quarterly – QRMP)", "GST", "QUARTERLY", "GSTIN", "QRMP", 1, 22, None, None, True, True,
     "GSTR-3B", "Sec. 39 CGST Act; Rule 61; proviso to Rule 61(5)",
     "22nd (Group A states) or 24th (Group B states) of month after the quarter — worked out from the GSTIN."),
    ("PMT06", "GST payment PMT-06 (QRMP, months 1–2)", "GST", "MONTHLY_Q12", "GSTIN", "QRMP", 1, 25, None, None, False, True,
     "PMT-06", "Sec. 39(7) CGST Act; Rule 61(1)", "Monthly tax payment for the first two months of the quarter — 25th."),
    ("CMP08", "CMP-08 (composition, quarterly)", "GST", "QUARTERLY", "GSTIN", "COMPOSITION", 1, 18, None, None, False, True,
     "CMP-08", "Sec. 10 CGST Act; Rule 62", "Statement-cum-challan — 18th of month after the quarter."),
    ("GSTR4", "GSTR-4 (composition, annual)", "GST", "ANNUAL", "GSTIN", "COMPOSITION", 1, 30, None, None, False, True,
     "GSTR-4", "Sec. 39(2) CGST Act; Rule 62", "Annual return for composition taxpayers — 30 April."),
    ("GSTR9", "GSTR-9 annual return", "GST", "ANNUAL", "GSTIN", "MONTHLY,QRMP", 9, 31, None, None, False, True,
     "GSTR-9", "Sec. 44 CGST Act; Rule 80", "31 December after the FY. Optional below the notified turnover limit."),
    ("GSTR9C", "GSTR-9C reconciliation statement", "GST", "ANNUAL", "GSTIN", "MONTHLY,QRMP", 9, 31, None, None, False, True,
     "GSTR-9C", "Sec. 44 CGST Act; Rule 80(3)", "Self-certified reconciliation where turnover exceeds the notified limit."),

    # ── Income tax (per client) ──────────────────────────────────────────────
    ("ADV_TAX", "Advance tax instalment", "INCOME_TAX", "QUARTERLY", "CLIENT", "", 0, 15, None, None, False, True,
     "Challan", "Advance tax provisions", "15 June, 15 September, 15 December, 15 March."),
    ("ITR_NA", "Income-tax return (non-audit)", "INCOME_TAX", "ANNUAL", "CLIENT", "", 4, 31, None, None, False, True,
     "ITR", "Return of income — non-audit cases", "31 July after the FY (default; check the year's notification)."),
    ("TAR", "Tax audit report", "AUDIT", "ANNUAL", "CLIENT", "", 6, 30, None, None, False, True,
     "Tax audit report", "Tax audit provisions", "30 September after the FY (one month before the ITR due date)."),
    ("ITR_AUDIT", "Income-tax return (audit cases)", "INCOME_TAX", "ANNUAL", "CLIENT", "", 7, 31, None, None, False, True,
     "ITR", "Return of income — audit cases / companies", "31 October after the FY."),
    ("ITR_TP", "Income-tax return (transfer pricing cases)", "INCOME_TAX", "ANNUAL", "CLIENT", "", 8, 30, None, None, False, True,
     "ITR", "Return of income — TP report cases", "30 November after the FY."),

    # ── TDS / TCS (per client with TAN) ──────────────────────────────────────
    ("TDS_PAY", "TDS / TCS deposit", "TDS", "MONTHLY", "CLIENT", "", 1, 7, 1, 30, False, True,
     "Challan", "TDS/TCS deposit rules", "7th of next month; tax deducted in March — 30 April."),
    ("TDS_24Q", "TDS return – salary (quarterly)", "TDS", "QUARTERLY", "CLIENT", "", 1, 31, 2, 31, False, True,
     "TDS statement (salary)", "TDS statement rules", "31 July, 31 October, 31 January, 31 May."),
    ("TDS_26Q", "TDS return – non-salary (quarterly)", "TDS", "QUARTERLY", "CLIENT", "", 1, 31, 2, 31, False, True,
     "TDS statement (non-salary)", "TDS statement rules", "31 July, 31 October, 31 January, 31 May."),
    ("TCS_RET", "TCS return (quarterly)", "TDS", "QUARTERLY", "CLIENT", "", 1, 15, 2, 15, False, True,
     "TCS statement", "TCS statement rules", "15 July, 15 October, 15 January, 15 May."),
    ("TDS_CERT_SAL", "TDS certificate to employees (annual)", "TDS", "ANNUAL", "CLIENT", "", 2, 15, None, None, False, True,
     "Salary TDS certificate", "TDS certificate rules", "15 June after the FY."),

    # ── ROC / MCA (per client) ───────────────────────────────────────────────
    ("AOC4", "AOC-4 financial statements", "ROC", "ANNUAL", "CLIENT", "", 7, 30, None, None, False, True,
     "AOC-4", "Sec. 137 Companies Act, 2013", "30 days from the AGM. Default assumes AGM on 30 September → 30 October."),
    ("MGT7", "MGT-7 / MGT-7A annual return", "ROC", "ANNUAL", "CLIENT", "", 8, 29, None, None, False, True,
     "MGT-7 / MGT-7A", "Sec. 92 Companies Act, 2013", "60 days from the AGM. Default assumes AGM on 30 September → 29 November."),
    ("DPT3", "DPT-3 return of deposits", "ROC", "ANNUAL", "CLIENT", "", 3, 30, None, None, False, True,
     "DPT-3", "Rule 16 Companies (Acceptance of Deposits) Rules", "30 June after the FY."),
    ("MSME1", "MSME-1 half-yearly return", "ROC", "HALF_YEARLY", "CLIENT", "", 1, 31, None, None, False, True,
     "MSME-1", "Sec. 405 Companies Act; MSME order", "31 October (Apr–Sep) and 30 April (Oct–Mar), where MSME dues exceed 45 days."),
    ("LLP11", "LLP Form 11 annual return", "ROC", "ANNUAL", "CLIENT", "", 2, 30, None, None, False, True,
     "Form 11", "Sec. 35 LLP Act, 2008", "30 May after the FY."),
    ("LLP8", "LLP Form 8 statement of account & solvency", "ROC", "ANNUAL", "CLIENT", "", 7, 30, None, None, False, True,
     "Form 8", "Sec. 34 LLP Act, 2008", "30 October after the FY."),

    # ── Audit & accounting (internal targets; edit to suit the office) ───────
    ("STAT_AUDIT", "Statutory audit (Companies Act)", "AUDIT", "ANNUAL", "CLIENT", "", 5, 31, None, None, False, False,
     "Audit report", "Sec. 143 Companies Act, 2013", "Internal target 31 August, so that the AGM can be held by 30 September."),
    ("ACC_FIN", "Accounts finalisation", "ACCOUNTING", "ANNUAL", "CLIENT", "", 5, 31, None, None, False, False,
     "", "", "Internal target 31 August after the FY."),
    ("ACC_M", "Monthly accounting / bookkeeping", "ACCOUNTING", "MONTHLY", "CLIENT", "", 1, 10, None, None, False, False,
     "", "", "Internal target: books up to date by the 10th of next month (before GST returns)."),

    # ── Labour laws (per client) ─────────────────────────────────────────────
    ("PF", "PF ECR filing & payment", "LABOUR", "MONTHLY", "CLIENT", "", 1, 15, None, None, False, True,
     "ECR", "EPF Scheme, 1952", "15th of next month."),
    ("ESI", "ESI contribution", "LABOUR", "MONTHLY", "CLIENT", "", 1, 15, None, None, False, True,
     "ESI challan", "ESI (Central) Regulations", "15th of next month."),
    ("PTAX", "Professional tax (employer)", "LABOUR", "MONTHLY", "CLIENT", "", 1, 31, None, None, False, True,
     "PT return / challan", "State Professional Tax Act",
     "STATE-SPECIFIC — the due date and periodicity differ by state. Set this rule for your state before "
     "switching the service on (it is installed switched off)."),

    # ── As and when ──────────────────────────────────────────────────────────
    ("CMA", "CMA data / project report", "OTHER", "EVENT", "CLIENT", "", 1, 1, None, None, False, False,
     "", "", "Bank loan proposals and renewals."),
    ("CERT", "Certification work", "OTHER", "EVENT", "CLIENT", "", 1, 1, None, None, False, False,
     "", "", "Net worth, turnover, 15CB and other certificates."),
]


def load_default_services(Service, update=False):
    """Create the default services. Existing services are left as the office has edited them unless
    update=True. Returns (created, updated)."""
    created = updated = 0
    for order, row in enumerate(SERVICES, start=1):
        (code, name, category, freq, level, schemes, offset, day, ye_off, ye_day, qrmp, statutory,
         form, law, notes) = row
        values = dict(
            name=name, category=category, frequency=freq, level=level, gst_schemes=schemes,
            due_month_offset=offset, due_day=day, year_end_month_offset=ye_off, year_end_due_day=ye_day,
            qrmp_state_day=qrmp, is_statutory=statutory, form_name=form, law_reference=law,
            description=notes, sort_order=order * 10,
        )
        obj = Service.objects.filter(code=code).first()
        if obj is None:
            Service.objects.create(code=code, **values)
            created += 1
        elif update:
            for k, v in values.items():
                setattr(obj, k, v)
            obj.save()
            updated += 1
    return created, updated


# ── Work defaults (Phase 2) ─────────────────────────────────────────────────
# code: (standard minutes, skill, minimum level, client data needed?, reminder days, documents needed)
SKILLS = ["GST", "Income Tax", "TDS / TCS", "ROC / MCA", "Audit", "Accounting", "Payroll / Labour"]
_GST_DOCS = "Sales register / sales invoices\nPurchase register / purchase invoices\nCredit and debit notes"
_ANNUAL = "30,15,7,3,0"
WORK_DEFAULTS = {
    "GSTR1_M": (45, "GST", 1, True, "7,3,1,0", "Sales register / sales invoices\nCredit and debit notes"),
    "GSTR1_Q": (45, "GST", 1, True, "7,3,1,0", "Sales register / sales invoices\nCredit and debit notes"),
    "GSTR3B_M": (60, "GST", 2, True, "7,3,1,0", _GST_DOCS),
    "GSTR3B_Q": (60, "GST", 2, True, "7,3,1,0", _GST_DOCS),
    "PMT06": (30, "GST", 1, True, "5,2,0", _GST_DOCS),
    "CMP08": (30, "GST", 1, True, "7,3,0", "Sales register / sales invoices"),
    "GSTR4": (90, "GST", 2, True, _ANNUAL, "Sales register / sales invoices\nPurchase register / purchase invoices"),
    "GSTR9": (240, "GST", 3, True, _ANNUAL, "Trial balance / books of account\nSales register / sales invoices\nPurchase register / purchase invoices"),
    "GSTR9C": (300, "GST", 4, False, "", "Trial balance / books of account"),
    "ADV_TAX": (45, "Income Tax", 3, False, "", "Trial balance / books of account"),
    "ITR_NA": (120, "Income Tax", 2, True, _ANNUAL, "Bank statement\nInvestment and deduction proofs\nForm 16 / income details"),
    "TAR": (600, "Audit", 4, True, _ANNUAL, "Trial balance / books of account\nBank statement"),
    "ITR_AUDIT": (180, "Income Tax", 3, False, "", "Trial balance / books of account"),
    "ITR_TP": (240, "Income Tax", 4, False, "", "Trial balance / books of account"),
    "TDS_PAY": (30, "TDS / TCS", 1, True, "3,1,0", "Salary / payroll data\nPayments liable to TDS (vendor bills)"),
    "TDS_24Q": (90, "TDS / TCS", 2, True, "10,5,2,0", "Salary / payroll data"),
    "TDS_26Q": (90, "TDS / TCS", 2, True, "10,5,2,0", "Payments liable to TDS (vendor bills)"),
    "TCS_RET": (60, "TDS / TCS", 2, True, "10,5,2,0", "TCS collection details"),
    "TDS_CERT_SAL": (60, "TDS / TCS", 1, False, "", ""),
    "AOC4": (90, "ROC / MCA", 3, False, "", "Signed financial statements and AGM details"),
    "MGT7": (90, "ROC / MCA", 3, True, "15,7,3,0", "Director / partner / shareholder details"),
    "DPT3": (60, "ROC / MCA", 2, True, "15,7,3,0", "Loan and deposit details"),
    "MSME1": (45, "ROC / MCA", 2, True, "10,5,2,0", "MSME vendor dues statement"),
    "LLP11": (45, "ROC / MCA", 2, True, "15,7,3,0", "Director / partner / shareholder details"),
    "LLP8": (60, "ROC / MCA", 2, False, "", "Signed financial statements and AGM details"),
    "STAT_AUDIT": (1200, "Audit", 4, True, _ANNUAL, "Trial balance / books of account\nBank statement"),
    "ACC_FIN": (600, "Accounting", 3, True, _ANNUAL, "Trial balance / books of account\nBank statement"),
    "ACC_M": (240, "Accounting", 1, True, "5,2,0", "Bank statement\nSales register / sales invoices\nPurchase register / purchase invoices"),
    "PF": (30, "Payroll / Labour", 1, True, "3,1,0", "Salary / payroll data"),
    "ESI": (30, "Payroll / Labour", 1, True, "3,1,0", "Salary / payroll data"),
    "PTAX": (30, "Payroll / Labour", 1, True, "3,1,0", "Salary / payroll data"),
    "CMA": (480, "Accounting", 3, True, "", "Trial balance / books of account\nBank statement"),
    "CERT": (60, "Audit", 3, True, "", ""),
}

# Documents clients send, and the work each one moves forward (In-Out register)
DOCUMENT_TYPES = [
    ("Sales register / sales invoices", ["GSTR1_M", "GSTR1_Q", "GSTR3B_M", "GSTR3B_Q", "PMT06", "CMP08", "GSTR4", "ACC_M"]),
    ("Purchase register / purchase invoices", ["GSTR3B_M", "GSTR3B_Q", "PMT06", "GSTR4", "ACC_M"]),
    ("Credit and debit notes", ["GSTR1_M", "GSTR1_Q"]),
    ("Bank statement", ["ACC_M", "ACC_FIN", "ITR_NA", "TAR", "STAT_AUDIT", "CMA"]),
    ("Salary / payroll data", ["TDS_PAY", "TDS_24Q", "PF", "ESI", "PTAX"]),
    ("Payments liable to TDS (vendor bills)", ["TDS_PAY", "TDS_26Q"]),
    ("TCS collection details", ["TCS_RET"]),
    ("Trial balance / books of account", ["ACC_FIN", "TAR", "STAT_AUDIT", "GSTR9", "CMA"]),
    ("Investment and deduction proofs", ["ITR_NA"]),
    ("Form 16 / income details", ["ITR_NA"]),
    ("Director / partner / shareholder details", ["MGT7", "LLP11"]),
    ("Loan and deposit details", ["DPT3"]),
    ("MSME vendor dues statement", ["MSME1"]),
    ("Signed financial statements and AGM details", ["AOC4", "LLP8"]),
    ("Other documents / correspondence", []),
]


# words in a client's email subject / file names that suggest each document (Client mail, Phase 3.6)
DOCUMENT_KEYWORDS = {
    "Sales register / sales invoices": "sales, sale, outward, gstr1, gstr-1, sales register",
    "Purchase register / purchase invoices": "purchase, purchases, inward, 2b, gstr2b, gstr-2b, purchase register",
    "Credit and debit notes": "credit note, debit note, cn, dn",
    "Bank statement": "bank, statement, passbook, bank statement",
    "Salary / payroll data": "salary, salaries, payroll, wages, pay sheet",
    "Payments liable to TDS (vendor bills)": "tds, vendor, contractor, rent bill, professional fees",
    "TCS collection details": "tcs",
    "Trial balance / books of account": "trial balance, tally, ledger, books, backup",
    "Investment and deduction proofs": "80c, 80d, investment, deduction, proof, lic, ppf, elss",
    "Form 16 / income details": "form 16, form16, salary certificate, interest certificate",
    "Director / partner / shareholder details": "director, din, shareholder, partner details, kyc",
    "Loan and deposit details": "loan, deposit, unsecured",
    "MSME vendor dues statement": "msme, udyam",
    "Signed financial statements and AGM details": "signed, agm, balance sheet, audited",
}


def apply_work_defaults(Service, Skill):
    """Fill the Phase 2 work fields of the default services. Services whose work fields the office has
    already changed are left alone (only rows still at the field defaults are filled)."""
    skills = {name: Skill.objects.get_or_create(name=name)[0] for name in SKILLS}
    n = 0
    for code, (minutes, skill, level, data, days, docs) in WORK_DEFAULTS.items():
        svc = Service.objects.filter(code=code).first()
        if svc is None or svc.required_skill_id or svc.documents_needed or svc.standard_minutes != 60:
            continue
        svc.standard_minutes = minutes
        svc.required_skill = skills[skill]
        svc.min_level = level
        svc.data_needed_from_client = data
        svc.reminder_days = days
        svc.documents_needed = docs
        svc.save()
        n += 1
    return n


def load_document_types(DocumentType, Service):
    n = 0
    for order, (name, codes) in enumerate(DOCUMENT_TYPES, start=1):
        dt, created = DocumentType.objects.get_or_create(name=name, defaults={"order": order * 10})
        if created:
            dt.services.set(Service.objects.filter(code__in=codes))
            n += 1
    return n
