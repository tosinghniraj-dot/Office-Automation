"""
Due-date engine: turns the service catalogue + each client's services into dated compliance items.

Periods follow the Indian financial year (April–March):
    monthly      key "2026-04"  label "Apr 2026"
    quarterly    key "2026-Q1"  label "Q1 (Apr–Jun) FY 2026-27"     (year = FY start year)
    half-yearly  key "2026-H1"  label "H1 (Apr–Sep) FY 2026-27"
    annual       key "2026"     label "FY 2026-27"

Nothing is stored here: the calendar is computed on demand. Phase 2 stores a task per item.
"""
import calendar
import re
from dataclasses import dataclass, field
from datetime import date

from apps.core.india import QRMP_3B_GROUP, fy_label, fy_start_year

MONTH_ABBR = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
Q12_MONTHS = {4, 5, 7, 8, 10, 11, 1, 2}  # PMT-06: first two months of each quarter


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    key: str
    label: str


@dataclass
class DueItem:
    client_service: object
    period: Period
    due_date: date
    statutory_date: date
    extension: object = None
    tags: list = field(default_factory=list)

    @property
    def client(self):
        return self.client_service.client

    @property
    def service(self):
        return self.client_service.service

    def days_left(self, today):
        return (self.due_date - today).days


def month_end(y, m):
    return date(y, m, calendar.monthrange(y, m)[1])


def add_months(y, m, n):
    idx = y * 12 + (m - 1) + n
    return idx // 12, idx % 12 + 1


def day_in_month(y, m, day):
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def _month_period(y, m):
    return Period(date(y, m, 1), month_end(y, m), f"{y}-{m:02d}", f"{MONTH_ABBR[m]} {y}")


def periods_in_fy(frequency, fy):
    """All periods of a service frequency within the financial year starting in April of `fy`."""
    months = [(fy, m) for m in range(4, 13)] + [(fy + 1, m) for m in range(1, 4)]
    if frequency == "MONTHLY":
        return [_month_period(y, m) for y, m in months]
    if frequency == "MONTHLY_Q12":
        return [_month_period(y, m) for y, m in months if m in Q12_MONTHS]
    if frequency == "QUARTERLY":
        out = []
        for q in range(4):
            (y1, m1), (y3, m3) = months[q * 3], months[q * 3 + 2]
            out.append(Period(date(y1, m1, 1), month_end(y3, m3), f"{fy}-Q{q + 1}",
                              f"Q{q + 1} ({MONTH_ABBR[m1]}–{MONTH_ABBR[m3]}) {fy_label(fy)}"))
        return out
    if frequency == "HALF_YEARLY":
        return [
            Period(date(fy, 4, 1), date(fy, 9, 30), f"{fy}-H1", f"H1 (Apr–Sep) {fy_label(fy)}"),
            Period(date(fy, 10, 1), date(fy + 1, 3, 31), f"{fy}-H2", f"H2 (Oct–Mar) {fy_label(fy)}"),
        ]
    if frequency == "ANNUAL":
        return [Period(date(fy, 4, 1), date(fy + 1, 3, 31), str(fy), fy_label(fy))]
    return []  # EVENT


_KEY_RE = re.compile(r"^(\d{4})(?:-(\d{2})|-Q([1-4])|-H([12]))?$")


def parse_period_key(key):
    """Validate a period key and return (kind, fy_or_year, n)."""
    m = _KEY_RE.match((key or "").strip().upper())
    if not m:
        raise ValueError("Use 2026-04 (month), 2026-Q1 (quarter), 2026-H1 (half-year) or 2026 (financial year).")
    year, month, q, h = m.groups()
    if month:
        if not 1 <= int(month) <= 12:
            raise ValueError("Month must be 01–12.")
        return "MONTH", int(year), int(month)
    if q:
        return "QUARTER", int(year), int(q)
    if h:
        return "HALF", int(year), int(h)
    return "YEAR", int(year), None


def statutory_due_date(service, period, state_code=""):
    """Due date by the catalogue rule (before any extension)."""
    offset, day = service.due_month_offset, service.due_day
    if period.end.month == 3 and service.year_end_month_offset is not None:
        offset, day = service.year_end_month_offset, service.year_end_due_day
    if service.qrmp_state_day:
        day = 22 if QRMP_3B_GROUP.get(state_code, "B") == "A" else 24
    y, m = add_months(period.end.year, period.end.month, offset)
    return day_in_month(y, m, day)


def find_extension(service, period, state_code, overrides):
    """overrides: dict {(service_id, period_key): [DueDateOverride, ...]}. A state-specific one wins."""
    candidates = overrides.get((service.pk, period.key), [])
    specific = [o for o in candidates if o.state and o.state == state_code]
    general = [o for o in candidates if not o.state]
    return (specific or general or [None])[0]


def load_overrides():
    from apps.compliance.models import DueDateOverride

    out = {}
    for o in DueDateOverride.objects.all():
        out.setdefault((o.service_id, o.period_key), []).append(o)
    return out


def due_items(client_services, start, end, overrides=None):
    """Every compliance item of the given client services whose (extended) due date is in [start, end]."""
    if overrides is None:
        overrides = load_overrides()
    items = []
    # Annual items fall due in the next FY, and extensions can push items later; look two FYs back.
    fys = range(fy_start_year(start) - 2, fy_start_year(end) + 1)
    for cs in client_services:
        svc = cs.service
        if svc.frequency == "EVENT" or not svc.is_active:
            continue
        reg = cs.gst_registration
        state = reg.state_code if reg else (cs.client.state or "")
        for fy in fys:
            for period in periods_in_fy(svc.frequency, fy):
                if period.end < cs.effective_from:
                    continue
                if cs.effective_to and period.start > cs.effective_to:
                    continue
                if reg is not None:
                    if reg.registered_on and period.end < reg.registered_on:
                        continue
                    if not reg.is_active and reg.cancelled_on and period.start > reg.cancelled_on:
                        continue
                stat = statutory_due_date(svc, period, state)
                ext = find_extension(svc, period, state, overrides)
                due = ext.due_date if ext else stat
                if start <= due <= end:
                    items.append(DueItem(cs, period, due, stat, ext))
    items.sort(key=lambda i: (i.due_date, i.client.name, i.service.sort_order))
    return items


# ── Suggested services for a new client ──────────────────────────────────────

def suggested_service_codes(client):
    """[(service_code, gst_registration or None)] the firm normally handles for this kind of client.
    Shown as pre-ticked suggestions; staff confirm before anything is saved."""
    from apps.clients.models import Constitution

    out = []
    c = client.constitution
    if client.is_company:
        out += [("ITR_AUDIT", None), ("STAT_AUDIT", None), ("ACC_FIN", None), ("AOC4", None),
                ("MGT7", None), ("DPT3", None)]
        if client.tax_audit_applicable:
            out.append(("TAR", None))
    elif c == Constitution.LLP:
        out += [("LLP11", None), ("LLP8", None), ("ACC_FIN", None)]
        out += [("TAR", None), ("ITR_AUDIT", None)] if client.tax_audit_applicable else [("ITR_NA", None)]
    else:
        if c not in (Constitution.INDIVIDUAL,):
            out.append(("ACC_FIN", None))
        out += [("TAR", None), ("ITR_AUDIT", None)] if client.tax_audit_applicable else [("ITR_NA", None)]
    if client.tan:
        out += [("TDS_PAY", None), ("TDS_26Q", None)]
    for reg in client.gst_registrations.filter(is_active=True):
        if reg.scheme == "MONTHLY":
            out += [("GSTR1_M", reg), ("GSTR3B_M", reg), ("GSTR9", reg)]
        elif reg.scheme == "QRMP":
            out += [("GSTR1_Q", reg), ("GSTR3B_Q", reg), ("PMT06", reg), ("GSTR9", reg)]
        elif reg.scheme == "COMPOSITION":
            out += [("CMP08", reg), ("GSTR4", reg)]
    return out
