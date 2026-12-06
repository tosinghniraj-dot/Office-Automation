"""Excel template and import for the vault (same rules as the GST Reco App's vault import).

The template lists the saved logins with blank Password cells. Fill passwords only where they are new or have
changed: a blank password leaves the saved one as it is. The import is checked in full and shown for review;
nothing is saved until the Partner confirms. Formulas, macros, unknown clients or portals, duplicates and
oversized files are refused.
"""
import io
from datetime import timedelta
import threading
import time
import zipfile

from django.db import transaction
from django.utils import timezone

from apps.vault import crypto, keyring
from apps.vault.models import Credential, Portal

SHEET = "Credentials"
HEADERS = ("File No.", "Client name", "Portal code", "Label", "Login ID", "Password", "Registered mobile",
           "Registered email")
MAX_ROWS = 5000
MAX_BYTES = 5 * 1024 * 1024
PREVIEW_SECONDS = 600

_pending = {}
_lock = threading.Lock()


class ImportError_(ValueError):
    pass


def template(user):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    from apps.vault.access import clients_for

    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
    for cred in (Credential.objects.filter(client__in=clients_for(user)).select_related("client", "portal")
                 .order_by("client__file_no", "portal__order")):
        ws.append([cred.client.file_no, cred.client.name, cred.portal.code, cred.label, cred.login_id, None,
                   cred.registered_mobile, cred.registered_email])
    for letter, width in zip("ABCDEFGH", (10, 34, 14, 18, 26, 22, 18, 30)):
        ws.column_dimensions[letter].width = width
        ws.column_dimensions[letter].number_format = "@"  # text: passwords and mobiles stay as typed
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.number_format = "@"
    dv = DataValidation(type="list", formula1=f"=Portals!$A$2:$A${Portal.objects.count() + 1}", allow_blank=False)
    ws.add_data_validation(dv)
    dv.add(f"C2:C{MAX_ROWS + 1}")
    ps = wb.create_sheet("Portals")
    ps.append(["Portal code", "Portal", "Login ID is usually"])
    for p in Portal.objects.filter(is_active=True):
        ps.append([p.code, p.name, p.login_hint])
    note = wb.create_sheet("Read me")
    for line in ("Fill the Password column only for new or changed passwords; a blank password keeps the saved one.",
                 "One row per client, portal and label. Label only when a client has two logins on one portal "
                 "(e.g. two GSTINs).",
                 "No formulas. Banking credentials are not kept in the vault.",
                 "After importing, delete this file and empty the Recycle Bin: it holds passwords in plain text."):
        note.append([line])
    note.column_dimensions["A"].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _read(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise ImportError_("Import an .xlsx file smaller than 5 MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > 25 * MAX_BYTES or any("vbaproject" in i.filename.lower() for i in infos):
                raise ValueError
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            ws = wb[SHEET]
            rows = ws.iter_rows(max_col=len(HEADERS))
            if tuple(_text(c.value) for c in next(rows)) != HEADERS:
                raise ValueError
            out = []
            for number, cells in enumerate(rows, start=2):
                if number > MAX_ROWS + 1:
                    raise ValueError
                if any(getattr(c, "data_type", None) == "f" for c in cells):
                    raise ValueError
                values = [c.value for c in cells] + [None] * (len(HEADERS) - len(cells))
                if any(v not in (None, "") for v in values):
                    out.append((number, values))
            return out
        finally:
            wb.close()
    except Exception:
        raise ImportError_("Use the 'Credentials' sheet of the vault template: at most 5,000 rows, plain values, "
                           "no formulas or macros.") from None


def preview(raw, user):
    from apps.vault.access import clients_for

    keyring.require_key()
    rows = _read(raw)
    clients = {c.file_no.upper(): c for c in clients_for(user)}
    portals = {p.code.lower(): p for p in Portal.objects.filter(is_active=True)}
    seen, review, changes = set(), [], []
    for number, v in rows:
        file_no, _name, code, label, login, password, mobile, email = (v + [None] * 8)[:8]
        file_no, code, label, login = _text(file_no).upper(), _text(code).lower(), _text(label), _text(login)
        password = "" if password is None else (password if isinstance(password, str) else _text(password))
        mobile, email = _text(mobile), _text(email)
        client, portal, error = clients.get(file_no), portals.get(code), ""
        if not client:
            error = "File No. is not a client you can see (or not active)."
        elif not portal:
            error = "Unknown portal code — see the Portals sheet."
        elif (file_no, code, label) in seen:
            error = "Same client, portal and label twice in the file."
        elif not login or len(login) > 150:
            error = "Enter the login ID (at most 150 characters)."
        elif len(password) > 256 or len(mobile) > 20 or len(email) > 120:
            error = "A value is too long."
        seen.add((file_no, code, label))
        existing = None
        if not error:
            existing = Credential.objects.filter(client=client, portal=portal, label=label).first()
            if not existing and not password:
                error = "A new login needs its password."
        if error:
            action = "—"
        elif not existing:
            action = "Add new login"
        elif password:
            action = "Replace password" + (" and details" if (login, mobile, email) != (existing.login_id,
                                                                                    existing.registered_mobile,
                                                                                    existing.registered_email) else "")
        elif (login, mobile, email) != (existing.login_id, existing.registered_mobile, existing.registered_email):
            action = "Update details (password unchanged)"
        else:
            action = "No change"
        review.append(dict(row=number, file_no=file_no, client=client.name if client else "", portal=portal.name
                           if portal else code, label=label, action=action, error=error))
        if not error and action != "No change":
            probe = Credential(client=client, portal=portal, label=label)
            changes.append(dict(client_id=client.pk, portal_id=portal.pk, label=label, login=login, mobile=mobile,
                                email=email, secret=keyring.encrypt(probe, password) if password else None))
    valid = bool(changes) and not any(r["error"] for r in review)
    token = None
    with _lock:
        now = time.monotonic()
        for k in [k for k, p in _pending.items() if now - p["at"] > PREVIEW_SECONDS]:
            _pending.pop(k)
        if valid:
            token = keyring.random_token()
            _pending[token] = dict(at=now, user_id=user.pk, changes=changes)
    return dict(token=token, valid=valid, rows=review, count=len(changes))


@transaction.atomic
def commit(token, user):
    keyring.require_key()
    with _lock:
        p = _pending.pop(token, None)
    if not p or p["user_id"] != user.pk or time.monotonic() - p["at"] > PREVIEW_SECONDS:
        raise ImportError_("The preview has expired. Choose the file again.")
    added = changed = 0
    for ch in p["changes"]:
        cred = Credential.objects.filter(client_id=ch["client_id"], portal_id=ch["portal_id"], label=ch["label"]).first()
        if cred is None:
            cred = Credential(client_id=ch["client_id"], portal_id=ch["portal_id"], label=ch["label"])
            added += 1
        else:
            changed += 1
        cred.login_id, cred.registered_mobile, cred.registered_email = ch["login"], ch["mobile"], ch["email"]
        if ch["secret"] is not None:
            crypto.open_sealed(keyring.require_key(), ch["secret"], cred.context)  # still the same key and record
            if cred.pk and cred.secret:
                cred.previous_secret, cred.previous_until = cred.secret, timezone.now() + timedelta(days=30)
            cred.secret = ch["secret"]
            cred.changed_at, cred.changed_by = timezone.now(), user
            cred.status, cred.status_at = Credential.Status.UNKNOWN, timezone.now()
        cred.save()
    return added, changed
