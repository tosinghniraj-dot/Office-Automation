"""
Import of past work from MyTask (or any Excel / CSV register of completed work).

MyTask exports differ by version and by the columns chosen when exporting, so nothing here depends on one fixed
layout:
  1. Upload  — the file is read (first sheet of .xlsx, or .csv). The heading row is found automatically within the
               first 15 rows, and each heading is matched to a field by its usual names (File No / Client Code,
               Task / Work / Activity, Completed On / Completion Date, ARN / Acknowledgement No., ...).
  2. Mapping — the proposed mapping is shown and can be corrected column by column.
  3. Preview — every row is checked: client found by File No., then PAN, then exact name; dates read in Indian
               formats (dd-mm-yyyy, dd/mm/yy, 05-Apr-2025, Excel dates); service and staff matched by name.
               Rows already imported (same client, work, period, dates and ARN) are shown as duplicates.
  4. Import  — saved as one batch; a Partner can remove the whole batch if it went wrong.

Nothing here creates or changes live tasks, reminders or allocation.
"""
import csv
import io
import re
import secrets
import threading
import time
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.core.india import clean_code
from apps.history.models import HistoryRecord, ImportBatch

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50000
PREVIEW_SECONDS = 1800
HEADER_SCAN = 15

# key, label, required, usual headings (compared after removing everything but letters and digits)
FIELDS = [
    ("file_no", "File No.", False, ["fileno", "filenumber", "clientcode", "clientid", "code", "fileref", "clientno"]),
    ("client_name", "Client name", False, ["clientname", "client", "name", "party", "partyname", "assessee",
                                           "assesseename", "customer", "customername", "company"]),
    ("pan", "PAN", False, ["pan", "panno", "pannumber", "clientpan"]),
    ("work", "Work / task", True, ["task", "taskname", "work", "activity", "service", "servicename", "job",
                                   "jobname", "assignment", "particulars", "description", "taskdescription",
                                   "compliance", "returntype", "type"]),
    ("period", "Period", False, ["period", "taskperiod", "month", "quarter", "fy", "financialyear", "ay",
                                 "assessmentyear", "year", "periodicity", "returnperiod"]),
    ("due_date", "Due date", False, ["duedate", "due", "targetdate", "deadline", "statutoryduedate", "duedt"]),
    ("completed_on", "Completed on", False, ["completedon", "completiondate", "completeddate", "dateofcompletion",
                                             "donedate", "closedon", "closeddate", "filedon", "filingdate",
                                             "dateoffiling", "enddate", "actualdate", "completed"]),
    ("status", "Status", False, ["status", "taskstatus", "stage", "state", "currentstatus"]),
    ("staff_name", "Done by", False, ["assignedto", "staff", "staffname", "employee", "employeename", "doneby",
                                      "completedby", "user", "username", "member", "allottedto", "handledby",
                                      "responsible", "executive"]),
    ("arn", "ARN / acknowledgement", False, ["arn", "arnno", "acknowledgement", "acknowledgementno",
                                             "acknowledgementnumber", "ackno", "acknumber", "srn", "challanno",
                                             "tokenno", "receiptno", "filingreference", "referenceno", "refno"]),
    ("hours", "Hours", False, ["hours", "timespent", "hrs", "duration", "timetaken", "totalhours"]),
    ("remarks", "Remarks", False, ["remarks", "remark", "notes", "note", "comments", "comment", "narration"]),
]
FIELD_KEYS = [f[0] for f in FIELDS]
LABELS = {f[0]: f[1] for f in FIELDS}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], start=1)}

_pending = {}
_lock = threading.Lock()


class HistoryImportError(ValueError):
    pass


def _norm(h):
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, datetime):
        return v.strftime("%d-%m-%Y")
    if isinstance(v, date):
        return v.strftime("%d-%m-%Y")
    return re.sub(r"\s+", " ", str(v)).strip()


# ── reading the file ───────────────────────────────────────────────────────────

def read_table(raw, filename):
    """(headers, rows) — rows are lists of raw cell values after the heading row."""
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise HistoryImportError("Choose an .xlsx or .csv file smaller than 10 MB.")
    name = (filename or "").lower()
    if name.endswith(".csv"):
        text = raw.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        table = list(csv.reader(io.StringIO(text), dialect))
    elif name.endswith((".xlsx", ".xlsm")):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if sum(i.file_size for i in z.infolist()) > 20 * MAX_BYTES:
                    raise ValueError
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                ws = wb.worksheets[0]
                table = []
                for r in ws.iter_rows(values_only=True):
                    table.append(list(r))
                    if len(table) > MAX_ROWS + HEADER_SCAN:
                        break
            finally:
                wb.close()
        except Exception:
            raise HistoryImportError("The Excel file could not be read. Save it again as .xlsx (or export as CSV) "
                                     "and retry.") from None
    elif name.endswith(".xls"):
        raise HistoryImportError("Old .xls files cannot be read. Open the file in Excel and 'Save As' .xlsx or CSV.")
    else:
        raise HistoryImportError("Choose an .xlsx or .csv file.")
    if len(table) > MAX_ROWS + HEADER_SCAN:
        raise HistoryImportError(f"At most {MAX_ROWS:,} rows in one file. Split it by year and import each part.")
    head_at, best = None, 0
    for i, row in enumerate(table[:HEADER_SCAN]):
        score = len({k for k in (_guess(c) for c in row) if k})
        if score > best:
            head_at, best = i, score
    if head_at is None or best < 2:
        raise HistoryImportError("No heading row was found in the first 15 rows. The file needs a row of column "
                                 "headings such as Client Name, Task, Period, Completed On.")
    width = max((len(r) for r in table[head_at:]), default=0)
    headers = [_text(h) or f"Column {i + 1}" for i, h in enumerate(list(table[head_at]) + [None] * width)][:width]
    rows = [list(r) + [None] * (width - len(r)) for r in table[head_at + 1:]]
    rows = [(head_at + 2 + i, r) for i, r in enumerate(rows) if any(_text(c) for c in r)]
    return headers, rows


def _guess(heading):
    h = _norm(heading)
    if not h:
        return None
    for key, _label, _req, names in FIELDS:
        if h in names:
            return key
    return None


def suggest_mapping(headers):
    """{field key: column index}; exact usual names first, then headings that contain one."""
    mapping = {}
    for i, h in enumerate(headers):
        key = _guess(h)
        if key and key not in mapping:
            mapping[key] = i
    for i, h in enumerate(headers):
        if i in mapping.values():
            continue
        n = _norm(h)
        for key, _label, _req, names in FIELDS:
            if key not in mapping and any(len(x) >= 4 and x in n for x in names):
                mapping[key] = i
                break
    return mapping


# ── parsing values ───────────────────────────────────────────────────────────────

def parse_date(v):
    """date or None; raises ValueError for text that is not a date. Day first, as in India."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and 20000 < v < 80000:  # Excel serial date
        return date(1899, 12, 30) + timedelta(days=int(v))
    s = str(v).strip()
    if not s or s in ("-", "--", "NA", "N/A", "na"):
        return None
    s = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?(\s*[AaPp][Mm])?$", "", s)  # drop a time part
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{2}|\d{4})", s)
    if m:
        y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        return date(y, int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})[-/. ]?([A-Za-z]{3})[A-Za-z]*[-/., ]+(\d{2}|\d{4})", s)
    if m and m[2].lower() in MONTHS:
        y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        return date(y, MONTHS[m[2].lower()], int(m[1]))
    m = re.fullmatch(r"([A-Za-z]{3})[A-Za-z]*[ -](\d{1,2}),?[ -](\d{4})", s)
    if m and m[1].lower() in MONTHS:
        return date(int(m[3]), MONTHS[m[1].lower()], int(m[2]))
    raise ValueError(s)


def parse_hours(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return Decimal(str(round(v, 2)))
    s = str(v).strip().lower()
    m = re.fullmatch(r"(\d{1,3}):(\d{2})(:\d{2})?", s)  # 2:30 = 2.5 hours
    if m:
        return (Decimal(m[1]) + Decimal(m[2]) / 60).quantize(Decimal("0.01"))
    try:
        return Decimal(re.sub(r"[^0-9.]", "", s)).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError(s)


class Matcher:
    """Finds clients, services and staff once per import."""

    def __init__(self):
        from apps.accounts.models import User
        from apps.clients.models import Client
        from apps.compliance.models import Service

        clients = list(Client.objects.only("pk", "file_no", "name", "pan"))
        self.by_file = {c.file_no.upper(): c for c in clients if c.file_no}
        self.by_pan = {c.pan.upper(): c for c in clients if c.pan}
        self.by_name = {}
        for c in clients:
            self.by_name.setdefault(_norm(c.name), c)
        self.services = [(s, _norm(s.name), _norm(s.code), _norm(s.form_name)) for s in Service.objects.all()]
        self.staff = {}
        for u in User.objects.all():
            for key in {_norm(u.get_full_name()), _norm(u.username), _norm(u.first_name)}:
                if key:
                    self.staff.setdefault(key, u)

    def client(self, file_no, pan, name):
        return (self.by_file.get(clean_code(file_no)) or self.by_pan.get(clean_code(pan))
                or self.by_name.get(_norm(name)))

    def service(self, work):
        w = _norm(work)
        if not w:
            return None
        for s, name, code, form in self.services:  # exact name, code or form
            if w in (name, code) or (form and w == form):
                return s
        best = None
        for s, name, code, form in self.services:  # longest service name / form found inside the work text
            for k in (name, form):
                if k and len(k) >= 5 and k in w and (best is None or len(k) > best[0]):
                    best = (len(k), s)
        return best[1] if best else None

    def person(self, name):
        return self.staff.get(_norm(name))


# ── preview and commit ────────────────────────────────────────────────────────────

def stash(raw, filename, user):
    headers, rows = read_table(raw, filename)
    token = secrets.token_urlsafe(16)
    with _lock:
        now = time.monotonic()
        for k in [k for k, p in _pending.items() if now - p["at"] > PREVIEW_SECONDS]:
            _pending.pop(k)
        _pending[token] = dict(at=now, user_id=user.pk, raw=raw, name=filename[:200])
    return token, headers, rows


def load(token, user):
    with _lock:
        p = _pending.get(token)
    if not p or p["user_id"] != user.pk or time.monotonic() - p["at"] > PREVIEW_SECONDS:
        raise HistoryImportError("The upload has expired. Choose the file again.")
    headers, rows = read_table(p["raw"], p["name"])
    return p, headers, rows


def clean_mapping(data, headers):
    """Mapping from a submitted form: field key → column index (or absent)."""
    mapping = {}
    for key in FIELD_KEYS:
        try:
            i = int(data.get(f"col_{key}", ""))
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(headers):
            mapping[key] = i
    return mapping


def mapping_errors(mapping):
    errors = []
    if "work" not in mapping:
        errors.append("Choose the column that holds the work / task.")
    if not {"file_no", "client_name", "pan"} & set(mapping):
        errors.append("Choose at least one of File No., Client name or PAN, so the client can be found.")
    if "completed_on" not in mapping and "due_date" not in mapping and "period" not in mapping:
        errors.append("Choose at least one of Period, Due date or Completed on.")
    used = [i for i in mapping.values()]
    if len(used) != len(set(used)):
        errors.append("One column is chosen for two fields.")
    return errors


def build(rows, mapping):
    """Parse every row: [(row_no, record dict | None, error, client)]"""
    m = Matcher()
    existing = set(HistoryRecord.objects.values_list("fingerprint", flat=True))
    seen, out = set(), []
    for row_no, cells in rows:
        v = {k: cells[i] for k, i in mapping.items()}
        rec = {k: _text(v.get(k)) for k in ("file_no", "client_name", "pan", "work", "period", "status",
                                               "staff_name", "arn", "remarks")}
        rec["file_no"] = clean_code(rec["file_no"])[:20]
        error = ""
        try:
            rec["due_date"] = parse_date(v.get("due_date"))
        except (ValueError, TypeError):
            rec["due_date"], error = None, f"Due date '{_text(v.get('due_date'))}' is not a date."
        try:
            rec["completed_on"] = parse_date(v.get("completed_on"))
        except (ValueError, TypeError):
            rec["completed_on"] = None
            error = error or f"Completed on '{_text(v.get('completed_on'))}' is not a date."
        try:
            rec["hours"] = parse_hours(v.get("hours"))
            if rec["hours"] is not None and not (0 <= rec["hours"] < 10000):
                raise ValueError
        except (ValueError, TypeError):
            rec["hours"], error = None, error or f"Hours '{_text(v.get('hours'))}' is not a number."
        if not rec["work"]:
            error = error or "No work / task in this row."
        elif not (rec["file_no"] or rec["client_name"] or rec["pan"]):
            error = error or "No client in this row."
        for d in ("due_date", "completed_on"):
            if rec[d] and not (date(1990, 1, 1) <= rec[d] <= date(2100, 12, 31)):
                error = error or f"{LABELS[d]} {rec[d]:%d-%m-%Y} is out of range."
        client = m.client(rec["file_no"], rec["pan"], rec["client_name"])
        rec["client_id"] = client.pk if client else None
        if client:
            rec["file_no"] = rec["file_no"] or client.file_no
            rec["client_name"] = rec["client_name"] or client.name
        svc = m.service(rec["work"])
        rec["service_id"] = svc.pk if svc else None
        person = m.person(rec["staff_name"])
        rec["staff_id"] = person.pk if person else None
        rec["fingerprint"] = HistoryRecord.make_fingerprint(rec["file_no"], rec["client_name"], rec["work"],
                                                            rec["period"], rec["due_date"], rec["completed_on"],
                                                            rec["arn"])
        duplicate = rec["fingerprint"] in existing or rec["fingerprint"] in seen
        seen.add(rec["fingerprint"])
        out.append(dict(row=row_no, rec=None if error else rec, error=error, duplicate=duplicate and not error,
                        client=client, service=svc, staff=person, show=rec))
    return out


def summary(parsed):
    ok = [p for p in parsed if p["rec"] and not p["duplicate"]]
    return dict(total=len(parsed), ok=len(ok), errors=sum(1 for p in parsed if p["error"]),
                duplicates=sum(1 for p in parsed if p["duplicate"]),
                unmatched=sum(1 for p in ok if not p["client"]),
                no_service=sum(1 for p in ok if not p["service"]))


@transaction.atomic
def commit(token, mapping, user, source="MyTask"):
    p, headers, rows = load(token, user)
    if mapping_errors(mapping):
        raise HistoryImportError(" ".join(mapping_errors(mapping)))
    parsed = build(rows, mapping)
    s = summary(parsed)
    if not s["ok"]:
        raise HistoryImportError("Nothing new to import.")
    batch = ImportBatch.objects.create(
        file_name=p["name"], source=source[:40] or "MyTask", imported_by=user, rows_read=s["total"],
        mapping={LABELS[k]: headers[i] for k, i in mapping.items()}, rows_duplicate=s["duplicates"],
        rows_unmatched=s["unmatched"])
    keep = ("client_id", "file_no", "client_name", "work", "service_id", "period", "due_date", "completed_on",
            "status", "staff_name", "staff_id", "arn", "hours", "remarks", "fingerprint")
    objs = []
    for item in parsed:
        if not item["rec"] or item["duplicate"]:
            continue
        r = item["rec"]
        objs.append(HistoryRecord(batch=batch, **{k: r[k] for k in keep}))
        for f, n in (("client_name", 200), ("work", 200), ("period", 60), ("status", 60), ("staff_name", 120),
                     ("arn", 80)):
            setattr(objs[-1], f, (getattr(objs[-1], f) or "")[:n])
    HistoryRecord.objects.bulk_create(objs, batch_size=500, ignore_conflicts=True)
    batch.rows_imported = batch.records.count()
    batch.save(update_fields=["rows_imported"])
    with _lock:
        _pending.pop(token, None)
    return batch


def relink(user=None):
    """Match records saved without a client (e.g. clients added after the import). Returns how many were linked."""
    m = Matcher()
    linked = 0
    for r in HistoryRecord.objects.filter(client__isnull=True):
        c = m.client(r.file_no, "", r.client_name)
        if c:
            r.client = c
            r.save(update_fields=["client"])
            linked += 1
    return linked
