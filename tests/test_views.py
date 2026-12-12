from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client, DigitalSignature
from apps.core.models import ActivityLog

from . import helpers as h


class AccessTests(TestCase):
    def setUp(self):
        self.partner = h.user("partner", role="PARTNER")
        self.manager = h.user("manager", role="MANAGER", cost_rate_per_hour=500)
        self.staff = h.user("article", role="ARTICLE")
        self.c = h.client()

    def test_anonymous_is_sent_to_login(self):
        for url in ("/", reverse("clients:list"), reverse("clients:detail", args=[self.c.pk]), reverse("compliance:calendar")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertTrue(r["Location"].startswith(reverse("login")))
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)

    def test_staff_can_read_but_not_change(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("clients:detail", args=[self.c.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("clients:create")).status_code, 403)
        self.assertEqual(self.client.post(reverse("clients:update", args=[self.c.pk]), {}).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts:create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("activity_log")).status_code, 403)

    def test_manager_edits_clients_but_not_staff(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("clients:create"), {
            "file_no": "b13", "name": "Bikash Test Enterprises", "constitution": "PROPRIETORSHIP",
            "status": "ACTIVE", "pan": "abcpb1234k", "billing_basis": "RETAINER", "reminders_enabled": "on",
        })
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        c = Client.objects.get(file_no="B13")
        self.assertEqual(c.pan, "ABCPB1234K")
        self.assertTrue(ActivityLog.objects.filter(action="CREATE", object_id=str(c.pk)).exists())
        self.assertEqual(self.client.get(reverse("accounts:create")).status_code, 403)
        # deleting a client is Partner-only
        r = self.client.post(reverse("clients:delete", args=[c.pk]))
        self.assertTrue(Client.objects.filter(pk=c.pk).exists())

    def test_update_writes_changes_to_audit_trail(self):
        self.client.force_login(self.partner)
        data = {"file_no": "M3", "name": "Maa Test Traders (renamed)", "constitution": "PROPRIETORSHIP",
                "status": "ACTIVE", "pan": "ABCPE1234F", "billing_basis": "RETAINER", "reminders_enabled": "on"}
        self.client.post(reverse("clients:update", args=[self.c.pk]), data)
        log = ActivityLog.objects.get(action="UPDATE")
        self.assertEqual(log.changes["name"], ["Maa Test Traders", "Maa Test Traders (renamed)"])
        self.assertEqual(self.client.get(reverse("activity_log")).status_code, 200)

    def test_cost_rate_only_for_partner(self):
        url = reverse("accounts:detail", args=[self.manager.pk])
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(url), "Cost per hour")
        self.client.force_login(self.partner)
        self.assertContains(self.client.get(url), "Cost per hour")

    def test_partner_creates_staff(self):
        self.client.force_login(self.partner)
        r = self.client.post(reverse("accounts:create"), {
            "first_name": "Komal", "last_name": "Test", "username": "komal", "role": "ACCOUNTANT", "level": "2",
            "min_daily_hours": "7", "password1": "Komal#2026x", "password2": "Komal#2026x",
        })
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self.client.login(username="komal", password="Komal#2026x"))

    def test_partner_cannot_lock_self_out(self):
        self.client.force_login(self.partner)
        r = self.client.post(reverse("accounts:update", args=[self.partner.pk]), {
            "first_name": "P", "username": "partner", "role": "PARTNER", "level": "5", "min_daily_hours": "7",
        })
        self.assertEqual(r.status_code, 200)
        self.partner.refresh_from_db()
        self.assertTrue(self.partner.is_active)


class PagesRenderTests(TestCase):
    """Every page opens without error, with data in it."""

    def setUp(self):
        self.partner = h.user("partner", role="PARTNER")
        self.client.force_login(self.partner)
        self.c = h.client(manager=self.partner)
        self.r = h.reg(self.c, scheme="QRMP")
        today = timezone.localdate()
        h.subscribe(self.c, "GSTR3B_Q", self.r, assigned_to=self.partner)
        h.subscribe(self.c, "ACC_M", effective_from=date(2025, 4, 1))
        DigitalSignature.objects.create(client=self.c, holder_name="Test Holder", valid_until=today + timedelta(days=10))

    def test_pages(self):
        cs = self.c.services.first()
        urls = [
            "/", "/?scope=mine", reverse("search") + "?q=Maa", reverse("search") + "?q=zz",
            reverse("clients:list"), reverse("clients:list") + "?status=&q=M3", reverse("clients:create"),
            reverse("clients:detail", args=[self.c.pk]), reverse("clients:update", args=[self.c.pk]),
            reverse("clients:delete", args=[self.c.pk]), reverse("clients:import"), reverse("clients:dsc_register"),
            reverse("clients:dsc_register") + "?show=all", reverse("clients:gst_create", args=[self.c.pk]),
            reverse("clients:gst_update", args=[self.c.pk, self.r.pk]), reverse("clients:contact_create", args=[self.c.pk]),
            reverse("clients:dsc_create", args=[self.c.pk]),
            reverse("accounts:list"), reverse("accounts:create"), reverse("accounts:detail", args=[self.partner.pk]),
            reverse("accounts:update", args=[self.partner.pk]), reverse("accounts:set_password", args=[self.partner.pk]),
            reverse("accounts:password_change"),
            reverse("compliance:calendar"), reverse("compliance:calendar") + "?view=week&staff=me",
            reverse("compliance:calendar") + "?month=2026-07", reverse("compliance:services"),
            reverse("compliance:service_create"), reverse("compliance:overrides"), reverse("compliance:override_create"),
            reverse("compliance:cs_create", args=[self.c.pk]), reverse("compliance:cs_suggest", args=[self.c.pk]),
            reverse("compliance:cs_update", args=[self.c.pk, cs.pk]), reverse("compliance:cs_delete", args=[self.c.pk, cs.pk]),
            reverse("activity_log"), reverse("firm_settings"),
        ]
        for url in urls:
            r = self.client.get(url)
            self.assertIn(r.status_code, (200, 302), url)
            if r.status_code == 302:
                self.assertIn(self.c.get_absolute_url(), r["Location"], url)  # single search hit goes to client

    def test_downloads(self):
        for url in (reverse("clients:export"), reverse("clients:import_template"), reverse("compliance:calendar_export")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertTrue(r["Content-Type"].startswith("application/vnd.openxmlformats"), url)

    def test_suggest_creates_services(self):
        r = self.client.post(reverse("compliance:cs_suggest", args=[self.c.pk]), {
            "effective_from": "2026-04-01", "pick": ["dummy"],
        })
        self.assertEqual(r.status_code, 302)
        page = self.client.get(reverse("compliance:cs_suggest", args=[self.c.pk]))
        keys = [o["key"] for o in page.context["options"]]
        self.client.post(reverse("compliance:cs_suggest", args=[self.c.pk]), {"effective_from": "2026-04-01", "pick": keys})
        self.assertEqual(self.c.services.count(), 2 + len(keys))

    def test_duplicate_service_is_reported(self):
        r = self.client.post(reverse("compliance:cs_create", args=[self.c.pk]), {
            "service": self.c.services.get(service__code="GSTR3B_Q").service_id, "gst_registration": self.r.pk,
            "effective_from": "2026-04-01",
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already set up")


class LoginSecurityTests(TestCase):
    def setUp(self):
        self.u = h.user("komal")

    def test_lockout_after_five_wrong_passwords(self):
        url = reverse("login")
        for _ in range(5):
            self.client.post(url, {"username": "komal", "password": "wrong-one"})
        self.u.refresh_from_db()
        self.assertIsNotNone(self.u.locked_until)
        # even the right password is refused while locked
        r = self.client.post(url, {"username": "Komal", "password": "Str0ng-pass!"})
        self.assertContains(r, "locked")
        self.assertNotIn("_auth_user_id", self.client.session)
        # after the lock expires, the right password works and the counter resets
        type(self.u).objects.filter(pk=self.u.pk).update(locked_until=timezone.now() - timedelta(minutes=1))
        r = self.client.post(url, {"username": "komal", "password": "Str0ng-pass!"})
        self.assertEqual(r.status_code, 302)
        self.u.refresh_from_db()
        self.assertIsNone(self.u.locked_until)

    def test_security_headers(self):
        r = self.client.get(reverse("login"))
        self.assertIn("script-src 'self'", r["Content-Security-Policy"])
        self.assertNotIn("<script>", r.content.decode())


class ErrorPageTests(TestCase):
    """The 404/403 pages must render for a signed-out visitor on an open path (base.html links to the signed-in
    user's profile, which cannot be reversed for AnonymousUser and used to turn the 404 into a 500)."""

    def _get(self, exc):
        from unittest import mock

        from django.test import Client as HttpClient

        with mock.patch("apps.core.views._ca_path", side_effect=exc):
            return HttpClient(raise_request_exception=False).get(reverse("office_certificate"))

    def test_signed_out_404_on_open_path(self):
        from django.http import Http404

        r = self._get(Http404("nope"))
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "Page not found", status_code=404)
        self.assertContains(r, reverse("login"), status_code=404)

    def test_signed_out_403_on_open_path(self):
        from django.core.exceptions import PermissionDenied

        r = self._get(PermissionDenied("Not for you."))
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "Not for you.", status_code=403)

    def test_signed_in_404_keeps_app_shell(self):
        self.client.force_login(h.user("partner", role="PARTNER"))
        r = self.client.get("/no-such-page/")
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, reverse("accounts:password_change"), status_code=404)
