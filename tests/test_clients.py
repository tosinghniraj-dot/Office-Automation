import io

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook

from apps.clients.importer import COLUMNS, import_clients
from apps.clients.models import Client, GSTRegistration
from apps.compliance.models import ClientService, Service

from . import helpers as h


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append([c[0] for c in COLUMNS])
    for r in rows:
        ws.append([r.get(c[1], "") for c in COLUMNS])
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile("clients.xlsx", buf.getvalue())


class ClientRuleTests(TestCase):
    def test_pan_must_match_constitution(self):
        with self.assertRaises(ValidationError) as cm:
            h.client(constitution="PVT_LTD", pan="ABCPE1234F")
        self.assertIn("pan", cm.exception.message_dict)

    def test_gstin_pan_must_match_client(self):
        c = h.client()
        r = GSTRegistration(client=c, gstin=h.gstin("21", "ABCPX9999F"))
        with self.assertRaises(ValidationError) as cm:
            r.full_clean()
        self.assertIn("gstin", cm.exception.message_dict)

    def test_cin_only_for_companies(self):
        with self.assertRaises(ValidationError):
            h.client(cin="U74999OR2020PTC012345")

    def test_duplicate_pan_blocked_for_companies(self):
        h.client(file_no="C1", name="A Pvt Ltd", constitution="PVT_LTD", pan="AAACA1234A")
        with self.assertRaises(ValidationError):
            h.client(file_no="C2", name="A Pvt Ltd again", constitution="PVT_LTD", pan="AAACA1234A")

    def test_gst_service_needs_matching_scheme(self):
        c = h.client()
        r = h.reg(c, scheme="QRMP")
        cs = ClientService(client=c, service=Service.objects.get(code="GSTR3B_M"), gst_registration=r,
                           effective_from="2026-04-01")
        with self.assertRaises(ValidationError) as cm:
            cs.full_clean()
        self.assertIn("service", cm.exception.message_dict)

    def test_client_level_service_rejects_gstin(self):
        c = h.client()
        r = h.reg(c)
        cs = ClientService(client=c, service=Service.objects.get(code="ITR_NA"), gst_registration=r,
                           effective_from="2026-04-01")
        with self.assertRaises(ValidationError):
            cs.full_clean()


class ImportTests(TestCase):
    def setUp(self):
        self.u = h.user("partner", role="PARTNER")
        good_gstin = h.gstin("21", "ABCPE1234F")
        self.rows = [
            {"file_no": "m3", "name": "Maa Test Traders", "constitution": "Proprietor", "pan": "abcpe1234f",
             "gstin": good_gstin, "scheme": "Monthly", "tax_audit": "No"},
            {"file_no": "B13", "name": "Bad Pan Pvt Ltd", "constitution": "Pvt Ltd", "pan": "ABCPE1234F"},
            {"file_no": "X1", "name": "Odd", "constitution": "Spaceship"},
            {"file_no": "L1", "name": "Test LLP", "constitution": "LLP", "pan": "AAAFL1234L", "llpin": "AAB-1234",
             "state": "Chhattisgarh"},
        ]

    def test_check_only_saves_nothing(self):
        res = import_clients(xlsx(self.rows), self.u, check_only=True)
        self.assertEqual(len(res.created), 2)
        self.assertEqual(len(res.errors), 2)
        self.assertFalse(res.saved)
        self.assertEqual(Client.objects.count(), 0)

    def test_import_and_rerun_skips_existing(self):
        res = import_clients(xlsx(self.rows), self.u, check_only=False)
        self.assertEqual(len(res.created), 2)
        m3 = Client.objects.get(file_no="M3")
        self.assertEqual(m3.state, "21")  # taken from GSTIN
        self.assertEqual(m3.gst_registrations.count(), 1)
        self.assertEqual(Client.objects.get(file_no="L1").state, "22")
        res2 = import_clients(xlsx(self.rows), self.u, check_only=False)
        self.assertEqual(len(res2.created), 0)
        self.assertEqual(len(res2.skipped), 2)

    def test_csv_import(self):
        csv = "File No,Client Name,Constitution,PAN\nH1,Singh HUF,HUF,ABCHS1234K\n"
        res = import_clients(SimpleUploadedFile("c.csv", csv.encode()), self.u, check_only=False)
        self.assertEqual(len(res.created), 1)
        self.assertEqual(Client.objects.get(file_no="H1").constitution, "HUF")

    def test_bad_header(self):
        with self.assertRaises(ValueError):
            import_clients(SimpleUploadedFile("c.csv", b"Foo,Bar\n1,2\n"), self.u)
