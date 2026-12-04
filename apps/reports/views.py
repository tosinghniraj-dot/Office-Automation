from datetime import date, timedelta

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from apps.reports.daily import daily_figures, monthly_figures
from apps.work.timefmt import hm

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _need_editor(user):
    if not user.can_edit_masters:
        raise PermissionDenied("Reports are for the Partner and Managers.")


def daily(request):
    _need_editor(request.user)
    try:
        day = date.fromisoformat(request.GET["day"])
    except (KeyError, ValueError):
        day = timezone.localdate()
    f = daily_figures(day)
    return render(request, "reports/daily.html", {"f": f, "prev": day - timedelta(days=1),
                                                  "next": day + timedelta(days=1), "today": timezone.localdate()})


def _month(request):
    today = timezone.localdate()
    try:
        y, m = (int(x) for x in request.GET["month"].split("-"))
        return y, m
    except (KeyError, ValueError):
        return today.year, today.month


def monthly(request):
    _need_editor(request.user)
    y, m = _month(request)
    f = monthly_figures(y, m)
    prev = (f["start"] - timedelta(days=1)).strftime("%Y-%m")
    nxt = (f["end"] + timedelta(days=1)).strftime("%Y-%m")
    if request.GET.get("format") == "xlsx":
        return _monthly_xlsx(f)
    return render(request, "reports/monthly.html", {"f": f, "prev": prev, "next": nxt})


def _monthly_xlsx(f):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([f"Monthly report {f['start']:%B %Y}"])
    ws["A1"].font = Font(bold=True, size=13)
    for row in (["Completed", f["completed"]], ["On time", f["on_time"]], ["On-time %", f["on_time_pct"]],
                ["Due in the month", f["due_in_month"]], ["Still open", f["still_open"]],
                ["Hours logged", round(f["minutes"] / 60, 2)], ["Billable hours", round(f["billable_minutes"] / 60, 2)]):
        ws.append(row)
    for title, rows, head in (("By area", f["by_area"], "Area"), ("By staff", f["by_staff"], "Staff")):
        s = wb.create_sheet(title)
        cols = [head, "Completed", "On time", "On-time %"] + (["Hours", "Billable hours"] if head == "Staff" else [])
        s.append(cols)
        for c in s[1]:
            c.font = Font(bold=True)
        for key, r in rows:
            line = [str(key or "Not allocated"), r["done"], r["on_time"], r["pct"]]
            if head == "Staff":
                line += [round(r["minutes"] / 60, 2), round(r["billable"] / 60, 2)]
            s.append(line)
    s = wb.create_sheet("Open")
    s.append(["Due", "Client", "Work", "Period", "Stage", "Allocated to"])
    for c in s[1]:
        c.font = Font(bold=True)
    for t in f["open_list"]:
        s.append([t.due_date, t.client.name, t.service.name, t.period_label, t.get_stage_display(), str(t.assigned_to or "")])
    for sheet in wb.worksheets:
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = max(12, min(45, max(len(str(c.value or "")) for c in col) + 2))
    resp = HttpResponse(content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="monthly-report-{f["start"]:%Y-%m}.xlsx"'
    wb.save(resp)
    return resp
