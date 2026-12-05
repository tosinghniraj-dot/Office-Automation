"""Phase 4.5 — credential vault and office HTTPS. Only invented passwords are used here."""
import io
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import ActivityLog
from apps.vault import crypto, importer, keyring
from apps.vault.crypto import VaultError
from apps.vault.models import Credential, Portal, VaultAccess, VaultKey

from . import helpers as h
from .test_work import EngineBase

PHRASE = "blue mango falls on tuesday"
FAKE_PW = "Inv3nted#Pass-01"


def fake_dpapi(data, decrypt=False):  # reversible stand-in for Windows DPAPI on the test machine
    return bytes(b ^ 0x5A for b in data)


class VaultBase(EngineBase):
    def setUp(self):
        super().setUp()
        keyring.lock()
        self.gst = Portal.objects.get(code="gst")
        self.it = Portal.objects.get(code="income-tax")
        self.other = h.client(file_no="Z9", name="Unassigned Client", pan="ABCPZ1234F")

    def tearDown(self):
        keyring.lock()
        super().tearDown()

    def ready(self):
        keyring.setup(self.partner, PHRASE)
        return self.add(self.c, self.gst, FAKE_PW)

    def add(self, client, portal, pw, label=""):
        cred = Credential(client=client, portal=portal, label=label, login_id="testlogin")
        keyring.set_password(cred, pw, self.partner)
        cred.save()
        return cred


class CryptoAndKeyTests(VaultBase):
    def test_setup_unlock_lock_and_recovery(self):
        with self.assertRaises(VaultError):
            keyring.setup(self.partner, "short")
        with self.assertRaises(VaultError):
            keyring.setup(self.manager, PHRASE)
        cred = self.ready()
        rec = VaultKey.objects.get()
        self.assertNotIn(FAKE_PW.encode(), bytes(cred.secret))
        self.assertIsNone(rec.dpapi_blob)  # not Windows here
        keyring.lock(self.partner)
        with self.assertRaises(VaultError):
            keyring.decrypt(cred)
        with self.assertRaises(VaultError):
            keyring.unlock(self.partner, passphrase="wrong passphrase here")
        keyring.unlock(self.partner, passphrase=PHRASE)
        self.assertEqual(keyring.decrypt(cred), FAKE_PW)

    @mock.patch.object(crypto, "dpapi_available", lambda: True)
    @mock.patch.object(crypto, "dpapi", fake_dpapi)
    def test_daily_unlock_with_partner_password_on_windows(self):
        cred = self.ready()
        keyring.lock()
        with self.assertRaises(VaultError):
            keyring.unlock(self.partner, password="not-it")
        keyring.unlock(self.partner, password="Str0ng-pass!")
        self.assertEqual(keyring.decrypt(cred), FAKE_PW)
        with self.assertRaises(VaultError):
            keyring.unlock(self.manager, password="Str0ng-pass!")

    def test_password_bound_to_its_client_and_portal(self):
        cred = self.ready()
        moved = Credential(client=self.other, portal=self.gst, login_id="x", secret=cred.secret)
        with self.assertRaises(VaultError):
            keyring.decrypt(moved)

    def test_unlock_ends_after_12_hours_and_passphrase_change(self):
        self.ready()
        keyring._lease["since"] = timezone.now() - timedelta(hours=13)
        self.assertFalse(keyring.status()["unlocked"])
        keyring.change_passphrase(self.partner, PHRASE, "a brand new recovery sentence")
        with self.assertRaises(VaultError):
            keyring.unlock(self.partner, passphrase=PHRASE)
        keyring.unlock(self.partner, passphrase="a brand new recovery sentence")

    def test_previous_password_kept_30_days(self):
        cred = self.ready()
        keyring.set_password(cred, "Second#Pass-02", self.partner)
        cred.save()
        self.assertEqual(keyring.decrypt(cred, cred.previous_secret), FAKE_PW)
        Credential.objects.update(previous_until=timezone.now() - timedelta(days=1))
        self.assertEqual(keyring.purge_old_previous(), 1)

    def test_banking_portal_refused(self):
        with self.assertRaises(ValidationError):
            Portal(code="sbi", name="SBI net banking").full_clean()


class VaultPageTests(VaultBase):
    def reveal(self, cred, reason="GSTR-3B Nov", secure=True, **extra):
        return self.client.post(reverse("vault:reveal", args=[cred.pk]), {"reason": reason, "action": "VIEW"},
                                secure=secure, **extra)

    def test_assigned_staff_reveal_with_reason_and_log(self):
        cred = self.ready()
        theirs = self.add(self.other, self.gst, "Other#Pass-03")
        self.client.force_login(self.anita)  # primary staff of self.c only
        r = self.client.get(reverse("vault:home"), secure=True)
        self.assertContains(r, self.c.name)
        self.assertNotContains(r, self.other.name)
        self.assertNotContains(r, FAKE_PW)
        self.assertEqual(self.reveal(cred, reason="").status_code, 400)
        r = self.reveal(cred)
        self.assertEqual(r.json()["password"], FAKE_PW)
        self.assertIn("no-store", r["Cache-Control"])
        a = VaultAccess.objects.get(action="VIEW")
        self.assertEqual((a.user, a.client, a.reason), (self.anita, self.c, "GSTR-3B Nov"))
        self.assertEqual(self.reveal(theirs).status_code, 403)  # not assigned
        self.assertTrue(VaultAccess.objects.filter(action="DENIED", user=self.anita).exists())
        # never in the audit trail or any page
        self.assertFalse(ActivityLog.objects.filter(note__contains=FAKE_PW).exists())

    def test_plain_http_from_network_refused_but_server_pc_allowed(self):
        cred = self.ready()
        self.client.force_login(self.partner)
        r = self.reveal(cred, secure=False, REMOTE_ADDR="192.168.1.20")
        self.assertEqual(r.status_code, 403)
        self.assertIn("HTTPS", r.json()["error"])
        self.assertEqual(self.reveal(cred, secure=False, REMOTE_ADDR="127.0.0.1").status_code, 200)

    def test_locked_vault_refuses_and_partner_signout_locks(self):
        cred = self.ready()
        self.client.force_login(self.partner)
        self.client.post(reverse("vault:unlock"), {"passphrase": PHRASE}, secure=True)
        self.assertTrue(keyring.status()["unlocked"])
        self.client.post(reverse("logout"), secure=True)
        self.assertFalse(keyring.status()["unlocked"])
        self.client.force_login(self.anita)
        self.assertEqual(self.reveal(cred).status_code, 423)

    def test_add_update_reject_and_permissions(self):
        keyring.setup(self.partner, PHRASE)
        self.client.force_login(self.anita)
        data = {"client": self.c.pk, "portal": self.it.pk, "label": "", "login_id": "ABCPE1234F",
                "password": FAKE_PW, "registered_mobile": "9876543210", "registered_email": "", "notes": ""}
        self.client.post(reverse("vault:add"), data, secure=True)
        cred = Credential.objects.get(portal=self.it)
        self.assertEqual(keyring.decrypt(cred), FAKE_PW)
        self.assertEqual(cred.mobile_hint, "••••••3210")
        r = self.client.post(reverse("vault:add"), dict(data, client=self.other.pk), secure=True)
        self.assertEqual(r.status_code, 200)  # not a client she can choose
        r = self.client.post(reverse("vault:edit", args=[cred.pk]), dict(data, notes="password is abc"), secure=True)
        self.assertContains(r, "Do not write passwords")
        self.client.post(reverse("vault:edit", args=[cred.pk]), dict(data, password="", registered_mobile="9000000001"),
                         secure=True)
        cred.refresh_from_db()
        self.assertEqual((keyring.decrypt(cred), cred.registered_mobile), (FAKE_PW, "9000000001"))
        self.client.post(reverse("vault:mark", args=[cred.pk]), {"status": "REJECTED", "next": "https://evil.example/"},
                         secure=True)
        cred.refresh_from_db()
        self.assertEqual(cred.status, "REJECTED")
        for name in ("vault:log", "vault:import", "vault:portals", "vault:template"):
            self.assertEqual(self.client.get(reverse(name), secure=True).status_code, 403, name)
        self.assertEqual(self.client.post(reverse("vault:delete", args=[cred.pk]), secure=True).status_code, 403)
        self.client.force_login(self.partner)
        for name in ("vault:home", "vault:log", "vault:import", "vault:portals", "vault:passphrase", "connect"):
            self.assertEqual(self.client.get(reverse(name), secure=True).status_code, 200, name)
        r = self.client.get(reverse("vault:log") + f"?user={self.anita.pk}", secure=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(reverse("clients:detail", args=[self.c.pk]), secure=True).status_code, 200)

    def test_excel_import_preview_and_commit(self):
        from openpyxl import load_workbook

        cred = self.ready()
        wb = load_workbook(io.BytesIO(importer.template(self.partner)))
        ws = wb[importer.SHEET]
        self.assertEqual(ws.cell(2, 5).value, "testlogin")
        self.assertIsNone(ws.cell(2, 6).value)  # passwords never in the template
        ws.append([self.c.file_no, self.c.name, "income-tax", "", "ABCPE1234F", "New#Pass-04", "", ""])
        ws.append([self.other.file_no, "", "traces", "", "DELX12345A", "", "", ""])  # new without password
        buf = io.BytesIO()
        wb.save(buf)
        result = importer.preview(buf.getvalue(), self.partner)
        self.assertFalse(result["valid"])
        self.assertIn("A new login needs its password.", [r["error"] for r in result["rows"]])
        ws.delete_rows(4)
        ws.append([self.c.file_no, "", "mca", "", "user@x", "=1+1", "", ""])
        buf = io.BytesIO()
        wb.save(buf)
        with self.assertRaises(importer.ImportError_):
            importer.preview(buf.getvalue(), self.partner)  # formula refused
        ws.delete_rows(4)
        buf = io.BytesIO()
        wb.save(buf)
        result = importer.preview(buf.getvalue(), self.partner)
        self.assertTrue(result["valid"])
        self.assertEqual(importer.commit(result["token"], self.partner), (1, 0))
        self.assertEqual(keyring.decrypt(Credential.objects.get(portal=self.it)), "New#Pass-04")
        self.assertEqual(keyring.decrypt(cred), FAKE_PW)  # blank password kept the saved one
        with self.assertRaises(importer.ImportError_):
            importer.commit(result["token"], self.partner)  # used once


class TlsTests(VaultBase):
    def test_name_constrained_ca_and_server_certificate(self):
        from cryptography import x509

        from apps.core import tls

        with tempfile.TemporaryDirectory() as d:
            crt, key, ca = tls.ensure_certificates(d, ["192.168.1.10"], "Test & Co.")
            ca_cert = x509.load_pem_x509_certificate(Path(ca).read_bytes())
            nc = ca_cert.extensions.get_extension_for_class(x509.NameConstraints)
            self.assertTrue(nc.critical)
            server = x509.load_pem_x509_certificate(Path(crt).read_bytes())
            ips = [str(i) for i in server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                   .get_values_for_type(x509.IPAddress)]
            self.assertIn("192.168.1.10", ips)
            server.verify_directly_issued_by(ca_cert)
            first = tls.fingerprint(ca)
            tls.ensure_certificates(d, ["192.168.1.11"])  # renewal keeps the same CA
            self.assertEqual(tls.fingerprint(ca), first)
        self.assertEqual(self.client.get(reverse("office_certificate")).status_code, 404)

    @override_settings(VAULT_REQUIRE_HTTPS=False)
    def test_setting_can_relax_https_for_a_hosted_proxy(self):
        from apps.vault.access import is_safe_channel

        req = mock.Mock(META={"REMOTE_ADDR": "10.0.0.5"})
        req.is_secure.return_value = False
        self.assertTrue(is_safe_channel(req))
