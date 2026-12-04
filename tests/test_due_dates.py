from datetime import date

from django.test import TestCase

from apps.compliance.engine import due_items, parse_period_key, periods_in_fy, statutory_due_date, suggested_service_codes
from apps.compliance.models import DueDateOverride, Service

from . import helpers as h


def period(freq, fy, key):
    return next(p for p in periods_in_fy(freq, fy) if p.key == key)


class StatutoryDueDateTests(TestCase):
    def due(self, code, key, state=""):
        s = Service.objects.get(code=code)
        fy = int(key[:4]) if "-Q" in key or "-H" in key or len(key) == 4 else (int(key[:4]) if int(key[5:]) >= 4 else int(key[:4]) - 1)
        return statutory_due_date(s, period(s.frequency, fy, key), state)

    def test_gst_monthly(self):
        self.assertEqual(self.due("GSTR1_M", "2026-04"), date(2026, 5, 11))
        self.assertEqual(self.due("GSTR3B_M", "2026-04"), date(2026, 5, 20))
        self.assertEqual(self.due("GSTR3B_M", "2027-02"), date(2027, 3, 20))

    def test_gstr3b_qrmp_by_state(self):
        self.assertEqual(self.due("GSTR3B_Q", "2026-Q1", "22"), date(2026, 7, 22))  # Chhattisgarh – group A
        self.assertEqual(self.due("GSTR3B_Q", "2026-Q1", "21"), date(2026, 7, 24))  # Odisha – group B
        self.assertEqual(self.due("GSTR1_Q", "2026-Q4"), date(2027, 4, 13))

    def test_pmt06_only_first_two_months(self):
        keys = [p.key for p in periods_in_fy("MONTHLY_Q12", 2026)]
        self.assertEqual(keys, ["2026-04", "2026-05", "2026-07", "2026-08", "2026-10", "2026-11", "2027-01", "2027-02"])
        self.assertEqual(self.due("PMT06", "2026-05"), date(2026, 6, 25))

    def test_tds_year_end_rules(self):
        self.assertEqual(self.due("TDS_PAY", "2026-06"), date(2026, 7, 7))
        self.assertEqual(self.due("TDS_PAY", "2027-03"), date(2027, 4, 30))
        self.assertEqual(self.due("TDS_26Q", "2026-Q1"), date(2026, 7, 31))
        self.assertEqual(self.due("TDS_26Q", "2026-Q3"), date(2027, 1, 31))
        self.assertEqual(self.due("TDS_26Q", "2026-Q4"), date(2027, 5, 31))
        self.assertEqual(self.due("TCS_RET", "2026-Q4"), date(2027, 5, 15))

    def test_annual_and_half_yearly(self):
        self.assertEqual(self.due("ITR_NA", "2025"), date(2026, 7, 31))
        self.assertEqual(self.due("TAR", "2025"), date(2026, 9, 30))
        self.assertEqual(self.due("ITR_AUDIT", "2025"), date(2026, 10, 31))
        self.assertEqual(self.due("GSTR9", "2025"), date(2026, 12, 31))
        self.assertEqual(self.due("AOC4", "2025"), date(2026, 10, 30))
        self.assertEqual(self.due("MGT7", "2025"), date(2026, 11, 29))
        self.assertEqual(self.due("LLP11", "2025"), date(2026, 5, 30))
        self.assertEqual(self.due("MSME1", "2026-H1"), date(2026, 10, 31))
        self.assertEqual(self.due("MSME1", "2026-H2"), date(2027, 4, 30))  # 31 clamps to 30 April

    def test_advance_tax(self):
        self.assertEqual(self.due("ADV_TAX", "2026-Q1"), date(2026, 6, 15))
        self.assertEqual(self.due("ADV_TAX", "2026-Q4"), date(2027, 3, 15))

    def test_period_keys(self):
        self.assertEqual(parse_period_key("2026-Q2"), ("QUARTER", 2026, 2))
        self.assertEqual(parse_period_key("2026-04"), ("MONTH", 2026, 4))
        self.assertEqual(parse_period_key("2025"), ("YEAR", 2025, None))
        for bad in ("2026-13", "2026-Q5", "26-04", "2026/04"):
            with self.assertRaises(ValueError):
                parse_period_key(bad)


class CalendarTests(TestCase):
    def setUp(self):
        self.c = h.client()
        self.r = h.reg(self.c, state="21", scheme="MONTHLY")

    def test_items_in_window_and_extension(self):
        cs = h.subscribe(self.c, "GSTR3B_M", self.r)
        items = due_items([cs], date(2026, 5, 1), date(2026, 5, 31))
        self.assertEqual([(i.period.key, i.due_date) for i in items], [("2026-04", date(2026, 5, 20))])
        svc = Service.objects.get(code="GSTR3B_M")
        DueDateOverride.objects.create(service=svc, period_key="2026-04", due_date=date(2026, 5, 27), reference="Test order")
        items = due_items([cs], date(2026, 5, 1), date(2026, 5, 31))
        self.assertEqual(items[0].due_date, date(2026, 5, 27))
        self.assertEqual(items[0].statutory_date, date(2026, 5, 20))

    def test_state_specific_extension_wins(self):
        cs = h.subscribe(self.c, "GSTR3B_M", self.r)
        svc = Service.objects.get(code="GSTR3B_M")
        DueDateOverride.objects.create(service=svc, period_key="2026-04", due_date=date(2026, 5, 25), reference="All")
        DueDateOverride.objects.create(service=svc, period_key="2026-04", state="21", due_date=date(2026, 5, 30), reference="Odisha")
        DueDateOverride.objects.create(service=svc, period_key="2026-04", state="22", due_date=date(2026, 6, 5), reference="CG")
        items = due_items([cs], date(2026, 5, 1), date(2026, 6, 30))
        self.assertEqual(items[0].due_date, date(2026, 5, 30))

    def test_extension_moves_item_into_next_month(self):
        cs = h.subscribe(self.c, "GSTR3B_M", self.r)
        svc = Service.objects.get(code="GSTR3B_M")
        DueDateOverride.objects.create(service=svc, period_key="2026-04", due_date=date(2026, 6, 2), reference="X")
        self.assertEqual([i.period.key for i in due_items([cs], date(2026, 6, 1), date(2026, 6, 30))], ["2026-04", "2026-05"])

    def test_effective_from_and_cancelled_gstin(self):
        cs = h.subscribe(self.c, "GSTR1_M", self.r, effective_from=date(2026, 6, 1))
        self.assertEqual(due_items([cs], date(2026, 5, 1), date(2026, 6, 30)), [])  # May period ends before start
        self.r.is_active, self.r.cancelled_on = False, date(2026, 7, 15)
        self.r.save()
        keys = [i.period.key for i in due_items([cs], date(2026, 7, 1), date(2026, 10, 31))]
        self.assertEqual(keys, ["2026-06", "2026-07"])  # no return after the month of cancellation

    def test_annual_item_falls_in_next_fy(self):
        cs = h.subscribe(self.c, "ITR_NA", effective_from=date(2025, 4, 1))
        items = due_items([cs], date(2026, 7, 1), date(2026, 7, 31))
        self.assertEqual([(i.period.label, i.due_date) for i in items], [("FY 2025-26", date(2026, 7, 31))])

    def test_suggestions(self):
        codes = [(c, r) for c, r in suggested_service_codes(self.c)]
        self.assertIn(("GSTR1_M", self.r), codes)
        self.assertIn(("GSTR3B_M", self.r), codes)
        self.assertIn(("ITR_NA", None), codes)
        co = h.client(file_no="C1", name="Test Pvt Ltd", constitution="PVT_LTD", pan="AAACT1234Q", tan="BBST12345A")
        q = h.reg(co, state="22", scheme="QRMP")
        codes = {c for c, _ in suggested_service_codes(co)}
        self.assertTrue({"AOC4", "MGT7", "ITR_AUDIT", "TDS_PAY", "GSTR3B_Q", "PMT06"} <= codes)
        self.assertNotIn("ITR_NA", codes)
