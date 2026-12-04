"""
Indian statutory identifiers and reference data.

Validation rules
----------------
PAN    AAAAA9999A. The 4th character shows the holder's status (Income-tax Department scheme):
       P Individual, H HUF, F Firm / LLP, C Company, T Trust, A AOP, B BOI,
       L Local authority, J Artificial juridical person, G Government.
GSTIN  2-digit state code + PAN + entity number (1-9, A-Z) + 'Z' (default) + check character.
       The check character uses the GSTN mod-36 algorithm and is verified here, so a mistyped
       GSTIN is caught at entry instead of at the time of filing.
TAN    AAAA99999A.
CIN    L/U + 5-digit industry code + 2-letter state + 4-digit year + 3-letter type + 6-digit number.
LLPIN  AAA-9999.
"""
import re
from datetime import date

from django.core.exceptions import ValidationError

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z0-9]{10}[1-9A-Z][A-Z0-9][0-9A-Z]$")
TAN_RE = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")
CIN_RE = re.compile(r"^[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$")
LLPIN_RE = re.compile(r"^[A-Z]{3}-[0-9]{4}$")
MOBILE_RE = re.compile(r"^[6-9][0-9]{9}$")
PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")

GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

PAN_STATUS = {
    "P": "Individual",
    "H": "HUF",
    "F": "Firm / LLP",
    "C": "Company",
    "T": "Trust",
    "A": "Association of Persons",
    "B": "Body of Individuals",
    "L": "Local Authority",
    "J": "Artificial Juridical Person",
    "G": "Government",
}

# GST state codes (as used in GSTIN). 3B group: QRMP taxpayers file quarterly GSTR-3B by the
# 22nd (group "A") or the 24th (group "B") of the month after the quarter, by state of registration.
STATES = [
    # code, name, QRMP 3B group
    ("01", "Jammu and Kashmir", "B"),
    ("02", "Himachal Pradesh", "B"),
    ("03", "Punjab", "B"),
    ("04", "Chandigarh", "B"),
    ("05", "Uttarakhand", "B"),
    ("06", "Haryana", "B"),
    ("07", "Delhi", "B"),
    ("08", "Rajasthan", "B"),
    ("09", "Uttar Pradesh", "B"),
    ("10", "Bihar", "B"),
    ("11", "Sikkim", "B"),
    ("12", "Arunachal Pradesh", "B"),
    ("13", "Nagaland", "B"),
    ("14", "Manipur", "B"),
    ("15", "Mizoram", "B"),
    ("16", "Tripura", "B"),
    ("17", "Meghalaya", "B"),
    ("18", "Assam", "B"),
    ("19", "West Bengal", "B"),
    ("20", "Jharkhand", "B"),
    ("21", "Odisha", "B"),
    ("22", "Chhattisgarh", "A"),
    ("23", "Madhya Pradesh", "A"),
    ("24", "Gujarat", "A"),
    ("26", "Dadra and Nagar Haveli and Daman and Diu", "A"),
    ("27", "Maharashtra", "A"),
    ("29", "Karnataka", "A"),
    ("30", "Goa", "A"),
    ("31", "Lakshadweep", "A"),
    ("32", "Kerala", "A"),
    ("33", "Tamil Nadu", "A"),
    ("34", "Puducherry", "A"),
    ("35", "Andaman and Nicobar Islands", "A"),
    ("36", "Telangana", "A"),
    ("37", "Andhra Pradesh", "A"),
    ("38", "Ladakh", "B"),
    ("97", "Other Territory", "B"),
]
STATE_CHOICES = [(c, f"{c} – {n}") for c, n, _ in STATES]
STATE_NAMES = {c: n for c, n, _ in STATES}
QRMP_3B_GROUP = {c: g for c, _, g in STATES}


def clean_code(value):
    """Upper-case and strip spaces; empty stays empty."""
    return re.sub(r"\s+", "", (value or "")).upper()


def gstin_check_char(first14):
    total = 0
    for i, ch in enumerate(first14):
        product = GST_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return GST_CHARS[(36 - total % 36) % 36]


def validate_pan(value):
    v = clean_code(value)
    if not PAN_RE.match(v):
        raise ValidationError("PAN must be 10 characters in the form AAAAA9999A.", code="pan")
    if v[3] not in PAN_STATUS:
        raise ValidationError(f"The 4th character of a PAN ('{v[3]}') is not a valid holder status.", code="pan")


def validate_gstin(value):
    v = clean_code(value)
    if not GSTIN_RE.match(v):
        raise ValidationError("GSTIN must be 15 characters: state code + PAN + entity no. + Z + check digit.", code="gstin")
    if v[:2] not in STATE_NAMES:
        raise ValidationError(f"'{v[:2]}' is not a valid GST state code.", code="gstin")
    if gstin_check_char(v[:14]) != v[14]:
        raise ValidationError("GSTIN check digit does not match — please re-check the number.", code="gstin")


def validate_tan(value):
    if not TAN_RE.match(clean_code(value)):
        raise ValidationError("TAN must be 10 characters in the form AAAA99999A.", code="tan")


def validate_cin(value):
    if not CIN_RE.match(clean_code(value)):
        raise ValidationError("CIN must be 21 characters, e.g. U74999OR2020PTC012345.", code="cin")


def validate_llpin(value):
    if not LLPIN_RE.match(clean_code(value)):
        raise ValidationError("LLPIN must be in the form AAA-9999.", code="llpin")


def validate_mobile(value):
    v = re.sub(r"[\s-]", "", value or "")
    if v.startswith("+91"):
        v = v[3:]
    if not MOBILE_RE.match(v):
        raise ValidationError("Enter a 10-digit Indian mobile number.", code="mobile")


def validate_pincode(value):
    if not PINCODE_RE.match((value or "").strip()):
        raise ValidationError("PIN code must be 6 digits.", code="pincode")


# ── Financial year helpers ───────────────────────────────────────────────────

def fy_start_year(d: date) -> int:
    """Year in which the financial year containing `d` starts (April–March)."""
    return d.year if d.month >= 4 else d.year - 1


def fy_label(start_year: int) -> str:
    return f"FY {start_year}-{str(start_year + 1)[-2:]}"


# ── Indian number formatting ─────────────────────────────────────────────────

def indian_format(n, decimals=0):
    """12345678.5 -> '1,23,45,678' (or with decimals). None -> ''."""
    if n is None or n == "":
        return ""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return str(n)
    neg = n < 0
    s = f"{abs(n):.{decimals}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts) + "," + tail
    out = whole + ("." + frac if frac else "")
    return ("-" if neg else "") + out
