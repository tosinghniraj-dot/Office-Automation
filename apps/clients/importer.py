"""
Bulk import of the client list from Excel / CSV (e.g. a list exported from MyTask or Tally).

Rules
  * Each row is checked with exactly the same validations as the Add Client screen.
  * A row whose File No. already exists is skipped (never overwritten).
  * Rows with errors are reported with the row number and reason; valid rows are imported.
  * "Check only" runs every check inside a transaction that is rolled back, so nothing is saved.
"""
import csv
import io
import re
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from apps.clients.models import Client, ClientGroup, Constitution, GSTRegistration
from apps.core.india import STATE_NAMES, STATES, clean_code

COLUMNS = [
    # header, key, required, note
    ("File No", "file_no", True, "Office file number, e.g. M3. Must be unique."),
    ("Client Name", "name", True, "Legal name"),
    ("Constitution", "constitution", True, "Individual, Proprietorship, HUF, Partnership, LLP, Pvt Ltd, Public Ltd, OPC, Trust, Society, AOP"),
    ("PAN", "pan", False, "10 characters"),
    ("GSTIN", "gstin", False, "15 characters; PAN inside must match"),
    ("GST Scheme", "scheme", False, "Monthly / QRMP / Composition (default Monthly)"),
    ("TAN", "tan", False, ""),
    ("CIN", "cin", False, "Companies only"),
    ("LLPIN", "llpin", False, "LLPs only"),
    ("Trade Name", "trade_name", False, ""),
    ("City", "city", False, ""),
    ("State", "state", False, "State name or GST state code; taken from GSTIN if blank"),
    ("PIN Code", "pincode", False, "6 digits"),
    ("Email", "email", False, ""),
    ("Mobile", "mobile", False, "10 digits"),
    ("Group", "group", False, "Client group; created if new"),
    ("Tax Audit", "tax_audit", False, "Yes / No"),
    ("Status", "status", False, "Active / Prospect / Inactive (default Active)"),
]
HEADER_TO_KEY = {re.sub(r"[^a-z]", "", h.lower()): k for h, k, _, _ in COLUMNS}

CONSTITUTION_WORDS = [
    (r"one\s*person|^opc$", Constitution.OPC),
    (r"section\s*8", Constitution.SECTION8),
    (r"pvt|private", Constitution.PVT_LTD),
    (r"public|ltd|limited", Constitution.PUBLIC_LTD),
    (r"llp", Constitution.LLP),
    (r"partner|firm", Constitution.PARTNERSHIP),
    (r"propriet", Constitution.PROPRIETORSHIP),
    (r"huf|hindu", Constitution.HUF),
    (r"trust", Constitution.TRUST),
    (r"society", Constitution.SOCIETY),
    (r"aop|boi|association|body", Constitution.AOP),
    (r"gov|local", Constitution.GOVT),
    (r"individual|person", Constitution.INDIVIDUAL),
]
SCHEME_WORDS = [(r"qrmp|quarter", "QRMP"), (r"compos", "COMPOSITION"), (r"month|regular|normal", "MONTHLY")]
STATUS_WORDS = [(r"prospect", "PROSPECT"), (r"inactive|left|closed", "INACTIVE"), (r"active", "ACTIVE")]
STATE_BY_NAME = {n.lower(): c for c, n, _ in STATES}


def _match(words, value, default=""):
    v = (value or "").strip().lower()
    if not v:
        return default
    for pattern, code in words:
        if re.search(pattern, v):
            return code
    return None


def _state(value):
    v = (value or "").strip()
    if not v:
        return ""
    if v.isdigit():
        v = v.zfill(2)
        return v if v in STATE_NAMES else None
    return STATE_BY_NAME.get(v.lower())


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def read_rows(uploaded):
    """Yield (row_number, {key: value}) from an .xlsx or .csv upload."""
    name = uploaded.name.lower()
    if name.endswith(".csv"):
        text = uploaded.read().decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
    else:
        wb = load_workbook(uploaded, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
    if not rows:
        return
    keys = [HEADER_TO_KEY.get(re.sub(r"[^a-z]", "", (h or "").lower())) for h in rows[0]]
    if "file_no" not in keys or "name" not in keys:
        raise ValueError("The first row must hold the column headings — at least 'File No' and 'Client Name'. "
                         "Download the template to see the layout.")
    for i, r in enumerate(rows[1:], start=2):
        rec = {k: _cell(v) for k, v in zip(keys, r) if k}
        if any(rec.values()):
            yield i, rec


@dataclass
class ImportResult:
    created: list = field(default_factory=list)   # (row, client str)
    skipped: list = field(default_factory=list)   # (row, reason)
    errors: list = field(default_factory=list)    # (row, file_no, [messages])
    saved: bool = False

    @property
    def total(self):
        return len(self.created) + len(self.skipped) + len(self.errors)


def _messages(exc):
    if hasattr(exc, "message_dict"):
        out = []
        for f, msgs in exc.message_dict.items():
            label = f.replace("_", " ").upper() if f in ("pan", "gstin", "tan", "cin", "llpin") else f.replace("_", " ").capitalize()
            out += [m if f == "__all__" else f"{label}: {m}" for m in msgs]
        return out
    return list(getattr(exc, "messages", [str(exc)]))


def import_clients(uploaded, user, check_only=True):
    result = ImportResult()
    with transaction.atomic():
        for row, rec in read_rows(uploaded):
            file_no = clean_code(rec.get("file_no"))
            if not file_no or not rec.get("name"):
                result.errors.append((row, file_no, ["File No and Client Name are required."]))
                continue
            if Client.objects.filter(file_no=file_no).exists():
                result.skipped.append((row, f"File No {file_no} already exists — not changed."))
                continue
            problems = []
            constitution = _match(CONSTITUTION_WORDS, rec.get("constitution"))
            if not constitution:
                problems.append(f"Constitution '{rec.get('constitution', '')}' not recognised.")
            scheme = _match(SCHEME_WORDS, rec.get("scheme"), "MONTHLY")
            if scheme is None:
                problems.append(f"GST scheme '{rec.get('scheme')}' not recognised.")
            status = _match(STATUS_WORDS, rec.get("status"), "ACTIVE")
            if status is None:
                problems.append(f"Status '{rec.get('status')}' not recognised.")
            state = _state(rec.get("state"))
            if state is None:
                problems.append(f"State '{rec.get('state')}' not recognised.")
            gstin = clean_code(rec.get("gstin"))
            if not state and len(gstin) >= 2 and gstin[:2] in STATE_NAMES:
                state = gstin[:2]
            if problems:
                result.errors.append((row, file_no, problems))
                continue
            group = None
            if rec.get("group"):
                group = ClientGroup.objects.get_or_create(name=rec["group"].strip())[0]
            client = Client(
                file_no=file_no, name=rec["name"].strip(), trade_name=rec.get("trade_name", ""),
                constitution=constitution, status=status, group=group,
                pan=clean_code(rec.get("pan")), tan=clean_code(rec.get("tan")), cin=clean_code(rec.get("cin")),
                llpin=clean_code(rec.get("llpin")), city=rec.get("city", ""), state=state or "",
                pincode=rec.get("pincode", ""), email=rec.get("email", ""), mobile=re.sub(r"\D", "", rec.get("mobile", ""))[-10:],
                tax_audit_applicable=(rec.get("tax_audit", "").strip().lower() in ("y", "yes", "true", "1")),
                created_by=user,
            )
            sid = transaction.savepoint()
            try:
                client.full_clean()
                client.save()
                if gstin:
                    reg = GSTRegistration(client=client, gstin=gstin, scheme=scheme)
                    reg.full_clean()
                    reg.save()
            except ValidationError as exc:
                transaction.savepoint_rollback(sid)
                result.errors.append((row, file_no, _messages(exc)))
                continue
            transaction.savepoint_commit(sid)
            result.created.append((row, str(client)))
        if check_only:
            transaction.set_rollback(True)
        else:
            result.saved = True
    return result


def template_workbook():
    wb = Workbook()
    ws = wb.active
    ws.title = "Clients"
    ws.append([h for h, _, _, _ in COLUMNS])
    ws.append(["M3", "Maa Example Traders", "Proprietorship", "ABCPE1234F", "", "Monthly", "", "", "",
               "Example Traders", "Sambalpur", "Odisha", "768001", "", "", "", "No", "Active"])
    bold, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0B1B36")
    for i, (h, _, req, _) in enumerate(COLUMNS, start=1):
        c = ws.cell(row=1, column=i)
        c.font, c.fill = bold, fill
        ws.column_dimensions[get_column_letter(i)].width = max(12, len(h) + 4)
    ws.freeze_panes = "A2"
    notes = wb.create_sheet("Instructions")
    notes.append(["Column", "Required", "What to enter"])
    for h, _, req, note in COLUMNS:
        notes.append([h, "Yes" if req else "", note])
    notes.append([])
    notes.append(["Delete the sample row before importing. Rows whose File No already exists are skipped."])
    notes.column_dimensions["A"].width = 16
    notes.column_dimensions["C"].width = 90
    for c in notes[1]:
        c.font = Font(bold=True)
    return wb
