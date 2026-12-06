"""Phase 4 — invoices (Rule 46 numbering, GST), receipts, outstanding, profitability, register."""
from datetime import date, datetime, timezone as dt_tz
from decimal import Decimal
from io import BytesIO

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.billing import services
from apps.billing.models import BillingSettings, Invoice, InvoiceLine, Receipt, ServiceRate, fy_of
from apps.core.models import FirmProfile
from apps.work.models import Stage, Task, TimeEntry

from . import helpers as h
from .test_work import EngineBase

D = Decimal


def firm(state="21"):
    f = FirmProfile.get()
    f.gstin, f.state, f.pan = h.gstin(state, "AAAFN1234C"), state, "AAAFN1234C"
    f.save()
    return f


class BillingBase(EngineBase):
    def setUp(self):
        super().setUp()
        firm()
        self.c.monthly_fee = D("10000")
        self.c.save()

    def draft(self, client=None, month=(2026, 11), day=date(2026, 11, 30)):
        return services.create_draft(client or self.c, *month, self.partner, invoice_date=day)

    def issued(self, **kw):
        return services.issue(self.draft(**kw), self.partner)


class AmountWordsTests(EngineBase):
    def test_indian_system(self):
        self.assertEqual(services.amount_in_words(D("11800")), "Rupees Eleven Thousand Eight Hundred Only")
        self.assertEqual(services.amount_in_words(D("12345678.50")),
                         "Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight and Fifty Paise Only")
        self.assertEqual(fy_of(date(2027, 3, 31)), "2026-27")
        self.assertEqual(fy_of(date(2027, 4, 1)), "2027-28")


class InvoiceTests(BillingBase):
    def test_retainer_draft_same_state_cgst_sgst(self):
        inv = self.draft()
        self.assertEqual(inv.status, "DRAFT")
        self.assertEqual(inv.number, "")
        self.assertEqual(inv.tax_type, Invoice.TaxType.INTRA)
        self.assertEqual(inv.recipient_gstin, self.reg.gstin)
        self.assertEqual((inv.taxable_value, inv.cgst, inv.sgst, inv.igst, inv.total),
                         (D("10000"), D("900"), D("900"), D("0"), D("11800")))
        self.assertIn("November 2026", inv.lines.get().description)

    def test_other_state_igst_and_unregistered_uses_address_state(self):
        other = h.client(file_no="M9", name="Delhi Client", pan="ABCPD1234F", monthly_fee=D("5000"))
        r = h.reg(other, state="07")
        inv = self.draft(client=other)
        self.assertEqual((inv.tax_type, inv.place_of_supply, inv.igst), (Invoice.TaxType.INTER, "07", D("900")))
        r.is_active = False
        r.save()
        other.state = "21"
        other.save()
        inv2 = self.draft(client=other, month=(2026, 10))
        self.assertEqual((inv2.recipient_gstin, inv2.place_of_supply, inv2.tax_type), ("", "21", Invoice.TaxType.INTRA))

    def test_unregistered_firm_issues_without_gst(self):
        f = FirmProfile.get()
        f.gstin = ""
        f.save()
        inv = self.draft()
        self.assertEqual((inv.tax_type, inv.total), (Invoice.TaxType.NONE, D("10000")))

    def test_issue_numbers_gap_free_per_fy_and_locks(self):
        BillingSettings.objects.update(invoice_prefix="NSC/")
        a = self.issued()
        b = self.issued(month=(2026, 10))
        self.assertEqual((a.number, b.number), ("NSC/26-27/0001", "NSC/26-27/0002"))
        self.assertLessEqual(len(a.number), 16)
        self.assertEqual(a.due_date, date(2026, 12, 15))
        services.cancel(a, self.partner, "Wrong amount")
        c = self.issued(month=(2026, 9))
        self.assertEqual(c.number, "NSC/26-27/0003")  # cancelled number stays used
        with self.assertRaises(ValidationError):
            services.issue(a, self.partner)
        # next year starts again
        old = self.draft(month=(2026, 3), day=date(2026, 3, 31))
        self.assertEqual(services.issue(old, self.partner).number, "NSC/25-26/0001")

    def test_cannot_date_before_last_issued_or_issue_empty(self):
        self.issued()
        earlier = self.draft(month=(2026, 10), day=date(2026, 11, 10))
        with self.assertRaises(ValidationError) as e:
            services.issue(earlier, self.partner)
        self.assertIn("cannot be dated earlier", " ".join(e.exception.messages))
        empty = Invoice.objects.create(client=self.c, date=date(2026, 11, 30))
        self.assertIn("Add at least one line.", services.issue_problems(empty))

    def test_reimbursement_outside_gst(self):
        inv = self.draft()
        InvoiceLine.objects.create(invoice=inv, description="ROC filing fee paid", quantity=1, rate=D("600"),
                                   is_reimbursement=True)
        inv.recalculate()
        self.assertEqual((inv.taxable_value, inv.cgst, inv.reimbursements, inv.total),
                         (D("10000"), D("900"), D("600"), D("12400")))

    def test_hourly_time_billed_once_and_released_on_cancel(self):
        self.c.billing_basis = "HOURLY"
        self.c.hourly_rate = D("2000")
        self.c.save()
        TimeEntry.objects.create(user=self.rahul, client=self.c, date=date(2026, 11, 5), minutes=90, approved=True)
        TimeEntry.objects.create(user=self.rahul, client=self.c, date=date(2026, 11, 6), minutes=30, approved=False)
        inv = self.draft()
        line = inv.lines.get()
        self.assertEqual((line.quantity, line.rate, line.amount), (D("1.50"), D("2000"), D("3000")))
        self.assertIsNone(self.draft(month=(2026, 11)))  # nothing left to bill
        services.issue(inv, self.partner)
        services.cancel(inv, self.partner, "Re-bill")
        self.assertEqual(services.unbilled_time(self.c, date(2026, 11, 30)).count(), 1)

    def test_assignment_client_completed_work_at_standard_fee(self):
        self.c.billing_basis = "ASSIGNMENT"
        self.c.save()
        self.run_engine()
        t = Task.objects.get(client_service=self.cs_3b, period_key="2026-11")
        Task.objects.filter(pk=t.pk).update(stage=Stage.COMPLETED,
                                            completed_at=datetime(2026, 11, 20, 10, tzinfo=dt_tz.utc))
        ServiceRate.objects.create(service=t.service, sac="998231", fee=D("1500"))
        inv = self.draft()
        line = inv.lines.get()
        self.assertEqual((line.task, line.rate, line.sac), (t, D("1500"), "998231"))

    def test_monthly_drafts_skip_existing(self):
        created, existing = services.monthly_drafts(2026, 11, self.partner)
        self.assertEqual((len(created), existing), (1, 0))
        created, existing = services.monthly_drafts(2026, 11, self.partner)
        self.assertEqual((len(created), existing), (0, 1))


class ReceiptTests(BillingBase):
    def test_fifo_allocation_tds_and_on_account(self):
        a = self.issued(month=(2026, 10), day=date(2026, 11, 1))
        b = self.issued(month=(2026, 11), day=date(2026, 11, 30))
        r = services.record_receipt(self.c, self.partner, D("12600"), tds=D("1000"), day=date(2026, 12, 2))
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((a.balance, b.balance), (D("0"), D("10000")))
        self.assertTrue(r.number.startswith("RCT/26-27/"))
        services.record_receipt(self.c, self.partner, D("11000"), day=date(2026, 12, 3))
        self.assertEqual(services.client_balance(self.c), (D("0"), D("1000")))
        with self.assertRaises(ValidationError):
            services.cancel(a, self.partner, "x")  # money allocated

    def test_manual_allocation_and_cancel_reopens(self):
        a = self.issued(month=(2026, 10), day=date(2026, 11, 1))
        b = self.issued(month=(2026, 11), day=date(2026, 11, 30))
        r = services.record_receipt(self.c, self.partner, D("5000"), allocations={b.pk: D("5000")})
        self.assertEqual((a.balance, b.balance), (D("11800"), D("6800")))
        with self.assertRaises(ValidationError):
            services.record_receipt(self.c, self.partner, D("100"), allocations={b.pk: D("200")})
        services.cancel_receipt(r, "Cheque bounced")
        self.assertEqual(b.balance, D("11800"))

    def test_outstanding_ageing(self):
        self.issued(month=(2026, 7), day=date(2026, 8, 1))
        self.issued(month=(2026, 11), day=date(2026, 11, 30))
        rows, totals = services.outstanding(date(2026, 12, 5))
        self.assertEqual(rows[0]["buckets"]["0–30 days"], D("11800"))
        self.assertEqual(rows[0]["buckets"]["91–180 days"], D("11800"))
        self.assertEqual((totals["total"], totals["overdue"]), (D("23600"), D("11800")))


class ProfitabilityAndRegisterTests(BillingBase):
    def test_profitability_uses_cost_rate(self):
        self.rahul.cost_rate_per_hour = D("500")
        self.rahul.save()
        TimeEntry.objects.create(user=self.rahul, client=self.c, date=date(2026, 11, 5), minutes=600)
        TimeEntry.objects.create(user=self.anita, client=self.c, date=date(2026, 11, 5), minutes=60)
        self.issued()
        rows, totals = services.profitability(date(2026, 4, 1), date(2027, 3, 31))
        r = rows[0]
        self.assertEqual((r["billed"], r["cost"], r["margin"], r["uncosted"]), (D("10000"), D("5000"), D("5000"), 60))
        self.assertEqual(r["margin_pct"], D("50.0"))

    def test_register_b2b_b2cs_sac_docs(self):
        a = self.issued()
        walkin = h.client(file_no="W1", name="Walk-in", pan="ABCPW1234F", monthly_fee=D("2000"), state="21")
        services.issue(self.draft(client=walkin), self.partner)
        services.cancel(a, self.partner, "duplicate")
        self.issued(month=(2026, 10))
        data = services.register(date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual(len(data["b2b"]), 1)
        self.assertEqual(data["b2cs"][("21", "Intra-state", D("18.00"))]["taxable"], D("2000"))
        self.assertEqual(data["docs"]["total"], 3)
        self.assertEqual(data["docs"]["cancelled"], 1)
        self.assertEqual(data["sac"][("998222", D("18.00"))]["taxable"], D("12000"))


class BillingPageTests(BillingBase):
    def test_pages_permissions_and_flow(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("billing:invoice_new"), {"client": self.c.pk, "month": "2026-11"})
        inv = Invoice.objects.get()
        self.assertRedirects(r, reverse("billing:invoice", args=[inv.pk]))
        for name, args in (("billing:invoices", []), ("billing:invoice", [inv.pk]), ("billing:invoice_print", [inv.pk]),
                           ("billing:receipts", []), ("billing:receipt_new", []), ("billing:outstanding", [])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        # a manager cannot issue, see profitability or settings
        self.assertEqual(self.client.post(reverse("billing:invoice_issue", args=[inv.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("billing:profitability")).status_code, 403)
        self.assertEqual(self.client.get(reverse("billing:settings")).status_code, 403)
        # edit the draft: change the fee, add a line
        line = inv.lines.get()
        data = {"date": "2026-11-30", "gst_registration": self.reg.pk, "billing_month": "2026-11", "notes": "",
                "lines-TOTAL_FORMS": 2, "lines-INITIAL_FORMS": 1, "lines-MIN_NUM_FORMS": 0, "lines-MAX_NUM_FORMS": 1000,
                "lines-0-id": line.pk, "lines-0-invoice": inv.pk, "lines-0-description": line.description,
                "lines-0-sac": "998222", "lines-0-quantity": "1", "lines-0-rate": "12000", "lines-0-gst_rate": "18",
                "lines-1-description": "Certification", "lines-1-sac": "998222", "lines-1-quantity": "1",
                "lines-1-rate": "3000", "lines-1-gst_rate": "18"}
        self.client.post(reverse("billing:invoice", args=[inv.pk]), data)
        inv.refresh_from_db()
        self.assertEqual(inv.total, D("17700"))
        # partner issues
        self.client.force_login(self.partner)
        self.client.post(reverse("billing:invoice_issue", args=[inv.pk]))
        inv.refresh_from_db()
        self.assertEqual(inv.status, "ISSUED")
        r = self.client.get(reverse("billing:invoice_print", args=[inv.pk]))
        self.assertContains(r, "TAX INVOICE")
        self.assertContains(r, "Rupees Seventeen Thousand Seven Hundred Only")
        self.assertContains(r, inv.number)
        self.assertEqual(self.client.post(reverse("billing:invoice_delete", args=[inv.pk])).status_code, 403)
        # receipt from the page
        r = self.client.post(reverse("billing:receipt_new"), {"client": self.c.pk, "date": "2026-12-04",
                                                               "amount": "15930", "tds": "1770", "mode": "BANK"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Receipt.objects.get().allocations.get().invoice, inv)
        for name in ("billing:profitability", "billing:settings", "billing:outstanding"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("clients:detail", args=[self.c.pk])).status_code, 200)
        # Excel files open
        from openpyxl import load_workbook

        for url in (reverse("billing:register"), reverse("billing:outstanding") + "?format=xlsx"):
            wb = load_workbook(BytesIO(self.client.get(url).content))
            self.assertTrue(wb.sheetnames)
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("billing:invoices")).status_code, 403)

    def test_settings_save_and_prefix_rule(self):
        self.client.force_login(self.partner)
        base = {"invoice_prefix": "NSC/", "receipt_prefix": "RCT/", "number_digits": 4, "gst_rate": "18",
                "default_sac": "998222", "standard_hourly_rate": "1500", "payment_days": 15, "signatory": "Partner",
                "bank_details": "", "terms": ""}
        r = self.client.post(reverse("billing:settings"), dict(base, invoice_prefix="NIRAJSINGH/"))
        self.assertEqual(r.status_code, 200)  # too long: 16 characters at most
        r = self.client.post(reverse("billing:settings"), dict(base, invoice_prefix="NS#"))
        self.assertEqual(r.status_code, 200)
        r = self.client.post(reverse("billing:settings"), dict(base, invoice_prefix="NS-"))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(BillingSettings.get().invoice_prefix, "NS-")
