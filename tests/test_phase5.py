"""Phase 5 — MyTask work-history import and Tally XML export. All data here is invented."""
import csv
import io
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.billing import services, tally
from apps.billing.models import Invoice, Receipt, TallyExport, TallySettings
from apps.history import importer
from apps.history.models import HistoryRecord, ImportBatch

from . import helpers as h
from .test_billing import BillingBase
from .test_work import EngineBase

D = Decimal


def xlsx(rows):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


MYTASK = [
    ["MyTask — Completed tasks report"],  # title rows above the headings, as exports often have
    ["Generated on 01/12/2026"],
    [],
    ["Sr", "Client Code", "Client Name", "Task Name", "Period", "Due Date", "Completed On", "Assigned To",
     "ARN No.", "Remarks"],
    [1, "M3", "Maa Test Traders", "GSTR-3B", "Oct-2025", "20/11/2025", date(2025, 11, 18), "Anita", "AA2111250000001",
     ""],
    [2, "m3 ", "", "GSTR-1", "Oct-2025", "11-11-2025", "13-Nov-2025", "rahul", "", "late — data received late"],
    [3, "X99", "Unknown Party", "Income Tax Return", "AY 2025-26", "", "2025-10-15", "", "", ""],
    [4, "M3", "Maa Test Traders", "TDS Return", "Q2", "31/10/2025", "32/10/2025", "", "", ""],
]


class HistoryImportTests(EngineBase):
    def test_headings_found_and_mapped(self):
        headers, rows = importer.read_table(xlsx(MYTASK), "export.xlsx")
        self.assertEqual(headers[1], "Client Code")
        self.assertEqual(rows[0][0], 5)  # row number in the sheet
        m = importer.suggest_mapping(headers)
        self.assertEqual({k: headers[i] for k, i in m.items()}, {
            "file_no": "Client Code", "client_name": "Client Name", "work": "Task Name", "period": "Period",
            "due_date": "Due Date", "completed_on": "Completed On", "staff_name": "Assigned To", "arn": "ARN No.",
            "remarks": "Remarks"})

    def test_indian_dates(self):
        p = importer.parse_date
        self.assertEqual(p("05/04/2025"), date(2025, 4, 5))
        self.assertEqual(p("05-04-25"), date(2025, 4, 5))
        self.assertEqual(p("5-Apr-2025"), date(2025, 4, 5))
        self.assertEqual(p("05 April 2025 10:30 AM"), date(2025, 4, 5))
        self.assertEqual(p("2025-04-05"), date(2025, 4, 5))
        self.assertEqual(p(45752), date(2025, 4, 5))
        self.assertIsNone(p("NA"))
        with self.assertRaises(ValueError):
            p("32/10/2025")
        self.assertEqual(importer.parse_hours("2:30"), D("2.50"))

    def test_preview_commit_duplicates_and_undo(self):
        token, headers, rows = importer.stash(xlsx(MYTASK), "export.xlsx", self.partner)
        mapping = importer.suggest_mapping(headers)
        parsed = importer.build(rows, mapping)
        s = importer.summary(parsed)
        self.assertEqual((s["total"], s["ok"], s["errors"], s["unmatched"]), (4, 3, 1, 1))
        first = parsed[0]
        self.assertEqual((first["client"], first["staff"], first["service"].code), (self.c, self.anita, "GSTR3B_M"))
        self.assertEqual(parsed[1]["client"], self.c)  # lower-case file no. with spaces
        self.assertEqual(parsed[1]["rec"]["completed_on"], date(2025, 11, 13))
        self.assertIn("not a date", parsed[3]["error"])
        batch = importer.commit(token, mapping, self.partner)
        self.assertEqual((batch.rows_imported, batch.rows_unmatched), (3, 1))
        late = HistoryRecord.objects.get(work="GSTR-1")
        self.assertFalse(late.on_time)
        # same file again: everything already there
        token, headers, rows = importer.stash(xlsx(MYTASK), "export.xlsx", self.partner)
        self.assertEqual(importer.summary(importer.build(rows, mapping))["duplicates"], 3)
        with self.assertRaises(importer.HistoryImportError):
            importer.commit(token, mapping, self.partner)
        # client added later → match again
        other = h.client(file_no="X99", name="Unknown Party", pan="ABCPX1234F")
        self.assertEqual(importer.relink(), 1)
        self.assertEqual(other.history.count(), 1)
        batch.delete()
        self.assertEqual(HistoryRecord.objects.count(), 0)

    def test_csv_and_bad_files(self):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["File No", "Work", "Completed Date"])
        w.writerow(["M3", "Accounts finalisation", "31.07.2025"])
        headers, rows = importer.read_table(buf.getvalue().encode(), "x.csv")
        parsed = importer.build(rows, importer.suggest_mapping(headers))
        self.assertEqual(parsed[0]["rec"]["completed_on"], date(2025, 7, 31))
        for raw, name in ((b"abc", "x.xls"), (b"abc", "x.pdf"), (b"not a zip", "x.xlsx"),
                          (xlsx([["a", "b"], [1, 2]]), "x.xlsx")):
            with self.assertRaises(importer.HistoryImportError):
                importer.read_table(raw, name)
        self.assertTrue(importer.mapping_errors({"period": 0}))

    def test_pages_and_permissions(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("history:import")).status_code, 403)
        self.assertEqual(self.client.get(reverse("history:list")).status_code, 200)
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("history:list")).status_code, 403)
        self.client.force_login(self.partner)
        up = SimpleUploadedFile("mytask.xlsx", xlsx(MYTASK))
        r = self.client.post(reverse("history:import"), {"file": up, "source": "MyTask"})
        self.assertContains(r, "Client Code")
        self.assertContains(r, "Import 3 records")
        token = r.context["token"]
        data = {"token": token, "source": "MyTask", "step": "commit"}
        data.update({f"col_{k}": i for k, i in r.context["mapping"].items()})
        r = self.client.post(reverse("history:import"), data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(HistoryRecord.objects.count(), 3)
        for name in ("history:list", "history:batches"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        r = self.client.get(reverse("history:export"))
        self.assertEqual(r["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.client.force_login(self.anita)  # staff see the client's history on the client page
        r = self.client.get(reverse("clients:detail", args=[self.c.pk]))
        self.assertContains(r, "AA2111250000001")
        self.client.force_login(self.partner)
        batch = ImportBatch.objects.get()
        self.client.post(reverse("history:batch_delete", args=[batch.pk]))
        self.assertFalse(ImportBatch.objects.exists())


class TallyTests(BillingBase):
    def entries(self, xml):
        root = ET.fromstring(xml)
        return {v.findtext("VOUCHERNUMBER"): [(e.findtext("LEDGERNAME"), D(e.findtext("AMOUNT")))
                                              for e in v.findall("ALLLEDGERENTRIES.LIST")]
                for v in root.iter("VOUCHER")}

    def test_sales_and_receipt_vouchers(self):
        inv = self.issued()
        r = services.record_receipt(self.c, self.partner, D("10800"), tds=D("1000"), day=date(2026, 12, 5))
        invoices, receipts, _h, _c = tally.select(date(2026, 4, 1), date(2027, 3, 31))
        self.assertEqual((len(invoices), len(receipts)), (1, 1))
        xml = tally.vouchers_xml(invoices, receipts)
        self.assertEqual(tally.check_balanced(xml), [])
        e = self.entries(xml)
        self.assertEqual(e[inv.number], [(self.c.name, D("-11800.00")), ("Professional Fees", D("10000.00")),
                                         ("Output CGST", D("900.00")), ("Output SGST", D("900.00"))])
        self.assertEqual(e[r.number], [("Bank Account", D("-10800.00")), ("TDS Receivable", D("-1000.00")),
                                       (self.c.name, D("11800.00"))])
        root = ET.fromstring(xml)
        sale = next(v for v in root.iter("VOUCHER") if v.findtext("VOUCHERNUMBER") == inv.number)
        self.assertEqual(sale.findtext("DATE"), "20261130")
        self.assertEqual(sale.findtext("PARTYGSTIN"), self.reg.gstin)
        bill = sale.find("ALLLEDGERENTRIES.LIST/BILLALLOCATIONS.LIST")
        self.assertEqual((bill.findtext("NAME"), bill.findtext("BILLTYPE")), (inv.number, "New Ref"))
        rec = next(v for v in root.iter("VOUCHER") if v.findtext("VOUCHERNUMBER") == r.number)
        self.assertEqual([b.findtext("BILLTYPE") for b in rec.iter("BILLALLOCATIONS.LIST")], ["Agst Ref"])
        # once exported, the next export leaves them out
        tally.mark_exported(invoices, receipts)
        self.assertEqual(tally.select(date(2026, 4, 1), date(2027, 3, 31))[:2], ([], []))
        self.assertEqual(len(tally.select(date(2026, 4, 1), date(2027, 3, 31), include_earlier=True)[0]), 1)

    def test_round_off_on_account_names_and_cancelled(self):
        ts = TallySettings.get()
        ts.party_name = ts.PartyName.NAME_FILE
        ts.save()
        self.c.monthly_fee = D("1001")
        self.c.save()
        inv = self.issued()  # 1001 + 180.18 = 1181.18 → 1181, round off -0.18
        self.assertEqual(inv.round_off, D("-0.18"))
        services.record_receipt(self.c, self.partner, D("2000"), day=date(2026, 12, 6), mode="CASH",
                                allocations={inv.pk: D("0")})  # all on account
        xml = tally.vouchers_xml(*tally.select(date(2026, 4, 1), date(2027, 3, 31))[:2])
        self.assertEqual(tally.check_balanced(xml), [])
        e = self.entries(xml)
        party = f"{self.c.name} ({self.c.file_no})"
        self.assertIn(("Round Off", D("-0.18")), e[inv.number])
        self.assertEqual(e[inv.number][0], (party, D("-1181.00")))
        rec = [v for k, v in e.items() if k != inv.number][0]
        self.assertEqual(rec[0], ("Cash", D("-2000.00")))
        self.assertIn(b"On Account", xml)
        tally.mark_exported(*tally.select(date(2026, 4, 1), date(2027, 3, 31))[:2])
        services.cancel(inv, self.partner, "Raised in error")
        self.assertEqual([i.pk for i in tally.select(date(2026, 4, 1), date(2027, 3, 31))[2]], [inv.pk])
        # a cancelled invoice never exported goes as a cancelled voucher
        second = self.issued(month=(2026, 10), day=date(2026, 11, 30))
        services.cancel(second, self.partner, "Duplicate")
        xml = tally.vouchers_xml(tally.select(date(2026, 4, 1), date(2027, 3, 31))[0], [])
        self.assertIn(b"<ISCANCELLED>Yes</ISCANCELLED>", xml)

    def test_ledgers_and_page(self):
        self.issued()
        xml, n = tally.ledgers_xml([self.c])
        root = ET.fromstring(xml)
        names = [l.get("NAME") for l in root.iter("LEDGER")]
        self.assertIn(self.c.name, names)
        party = next(l for l in root.iter("LEDGER") if l.get("NAME") == self.c.name)
        self.assertEqual((party.findtext("PARENT"), party.findtext("ISBILLWISEON"), party.findtext("PARTYGSTIN")),
                         ("Sundry Debtors", "Yes", self.reg.gstin))
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("billing:tally")).status_code, 200)
        self.assertEqual(self.client.get(reverse("billing:tally_settings")).status_code, 403)
        r = self.client.post(reverse("billing:tally"), {"what": "vouchers", "date_from": "2026-04-01",
                                                        "date_to": "2027-03-31"})
        self.assertEqual(r["Content-Type"], "application/xml; charset=utf-8")
        self.assertTrue(Invoice.objects.get().tally_exported_at)
        r = self.client.post(reverse("billing:tally"), {"what": "vouchers", "date_from": "2026-04-01",
                                                        "date_to": "2027-03-31"})
        self.assertEqual(r.status_code, 302)  # nothing new
        r = self.client.post(reverse("billing:tally"), {"what": "ledgers", "date_from": "2026-04-01",
                                                        "date_to": "2027-03-31", "firm_ledgers": "on"})
        self.assertIn(b"Output IGST", r.content)
        self.assertEqual(TallyExport.objects.count(), 2)
        self.client.force_login(self.partner)
        data = {f.name: getattr(TallySettings.get(), f.name) for f in TallySettings._meta.fields if f.name != "id"}
        data["fees_ledger"] = "Audit & Professional Fees"
        self.client.post(reverse("billing:tally_settings"), data)
        self.assertEqual(TallySettings.get().fees_ledger, "Audit & Professional Fees")
