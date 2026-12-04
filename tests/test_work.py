"""Phase 2 — the work engine: task creation, the In-Out trigger, reminders, allocation, leave, time, audit chain."""
from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Skill, StaffLeave
from apps.core.models import ActivityLog, OfficeSettings
from apps.work import automation, workflow
from apps.work.allocation import allocate, rank_candidates, reallocate_for_leave
from apps.work.models import DocumentType, InOutEntry, OutgoingMessage, Stage, Task, TimeEntry

from . import helpers as h

TODAY = date(2026, 12, 4)


class EngineBase(TestCase):
    def setUp(self):
        self.partner = h.user("partner", role="PARTNER", email="p@example.com")
        self.manager = h.user("manager", role="MANAGER", level=4)
        self.rahul = h.user("rahul", role="SENIOR", level=3)
        self.anita = h.user("anita", role="ACCOUNTANT", level=2)
        gst = Skill.objects.get(name="GST")
        tds = Skill.objects.get(name="TDS / TCS")
        self.rahul.skills.set([gst, tds])
        self.anita.skills.set([tds])
        self.c = h.client(email="client@example.com", partner_in_charge=self.partner, manager=self.manager,
                          primary_staff=self.anita, tan="BBSM12345A")
        self.reg = h.reg(self.c)
        self.cs_3b = h.subscribe(self.c, "GSTR3B_M", self.reg)
        self.cs_tds = h.subscribe(self.c, "TDS_PAY")
        self.cs_adv = h.subscribe(self.c, "ADV_TAX")

    def run_engine(self, today=TODAY):
        return automation.run(today=today, force=True, backup=False)


class AutomationTests(EngineBase):
    def test_tasks_created_once_with_right_stage(self):
        first = self.run_engine()
        self.assertGreaterEqual(first["tasks_created"], 3)
        self.assertEqual(self.run_engine()["tasks_created"], 0)  # idempotent
        t3b = Task.objects.get(client_service=self.cs_3b, period_key="2026-11")
        self.assertEqual(t3b.due_date, date(2026, 12, 20))
        self.assertEqual(t3b.stage, Stage.WAITING)
        adv = Task.objects.get(client_service=self.cs_adv)
        self.assertEqual(adv.stage, Stage.RECEIVED)  # advance tax needs nothing from the client
        self.assertTrue(adv.reminders_stopped)
        # nothing before the task start date (1st of the month of the first run)
        self.assertFalse(Task.objects.filter(due_date__lt=date(2026, 12, 1)).exists())

    def test_allocation_prefers_skill_and_explains(self):
        self.run_engine()
        t3b = Task.objects.get(client_service=self.cs_3b, period_key="2026-11")
        self.assertEqual(t3b.assigned_to, self.rahul)  # only Rahul has GST
        self.assertIn("Score", t3b.allocation_reason)
        tds = Task.objects.get(client_service=self.cs_tds, period_key="2026-11")
        self.assertEqual(tds.assigned_to, self.anita)  # skill + usually handles the client
        names = [r["user"] for r in rank_candidates(tds) if not r["eligible"]]
        self.assertIn(self.partner, names)  # partners only by override

    def test_due_date_extension_syncs_open_task(self):
        from apps.compliance.models import DueDateOverride

        self.run_engine()
        DueDateOverride.objects.create(service=self.cs_3b.service, period_key="2026-11",
                                       due_date=date(2026, 12, 27), reference="Notification 99/2026-CT")
        self.assertEqual(self.run_engine()["due_dates_changed"], 1)
        self.assertEqual(Task.objects.get(client_service=self.cs_3b, period_key="2026-11").due_date, date(2026, 12, 27))

    def test_reminders_queued_held_and_deduplicated(self):
        self.run_engine()  # TDS for Nov is due 7 Dec: 3 days left, reminder day 3
        msgs = OutgoingMessage.objects.filter(kind=OutgoingMessage.Kind.REMINDER)
        self.assertEqual(msgs.count(), 1)
        m = msgs.get()
        self.assertEqual((m.status, m.channel, m.to), (OutgoingMessage.Status.HELD, "EMAIL", "client@example.com"))
        self.run_engine()
        self.assertEqual(msgs.count(), 1)
        self.run_engine(TODAY + timedelta(days=2))  # 1 day left: next reminder
        self.assertEqual(msgs.count(), 2)

    def test_no_reminders_when_client_switched_off(self):
        self.c.reminders_enabled = False
        self.c.save()
        self.run_engine()
        self.assertFalse(OutgoingMessage.objects.filter(client=self.c).exists())

    def test_overdue_and_escalation(self):
        self.run_engine()
        self.run_engine(date(2026, 12, 12))  # TDS due 7 Dec, 5 days late
        self.assertTrue(OutgoingMessage.objects.filter(kind=OutgoingMessage.Kind.OVERDUE).exists())
        esc = OutgoingMessage.objects.get(kind=OutgoingMessage.Kind.ESCALATION)
        self.assertEqual(esc.staff, self.partner)


class InOutTriggerTests(EngineBase):
    def test_data_received_moves_task_stops_reminders_and_acknowledges(self):
        self.run_engine()
        tds = Task.objects.get(client_service=self.cs_tds, period_key="2026-11")
        reminder = OutgoingMessage.objects.get(task=tds, kind=OutgoingMessage.Kind.REMINDER)
        entry = InOutEntry.objects.create(client=self.c, document_type=DocumentType.objects.get(name__startswith="Salary"),
                                          recorded_by=self.anita)
        moved = workflow.process_inout(entry, self.anita)
        self.assertEqual(moved, [tds])
        tds.refresh_from_db()
        reminder.refresh_from_db()
        self.assertEqual(tds.stage, Stage.RECEIVED)
        self.assertTrue(tds.reminders_stopped)
        self.assertEqual(reminder.status, OutgoingMessage.Status.CANCELLED)
        self.assertTrue(OutgoingMessage.objects.filter(kind=OutgoingMessage.Kind.ACK, client=self.c).exists())
        self.assertIn("Moved forward", entry.result)
        # the GST return was not touched: salary data is not for GST
        self.assertEqual(Task.objects.get(client_service=self.cs_3b, period_key="2026-11").stage, Stage.WAITING)

    def test_view_records_entry(self):
        self.run_engine()
        self.client.force_login(self.anita)
        doc = DocumentType.objects.get(name__startswith="Sales register")
        r = self.client.post(reverse("work:inout_create"), {
            "client": self.c.pk, "direction": "IN", "mode": "WHATSAPP", "document_type": doc.pk, "period_key": "2026-11"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Task.objects.get(client_service=self.cs_3b, period_key="2026-11").stage, Stage.RECEIVED)


class WorkflowTests(EngineBase):
    def setUp(self):
        super().setUp()
        self.run_engine()
        self.task = Task.objects.get(client_service=self.cs_3b, period_key="2026-11")
        workflow.mark_received(self.task, self.rahul)

    def test_full_flow_with_review_and_standard_time(self):
        t = self.task
        self.assertEqual(t.reviewer, self.manager)
        workflow.start(t, self.rahul)
        with self.assertRaises(workflow.WorkflowError):
            workflow.complete(t, self.rahul, "AA2112260012345")  # must go through review
        workflow.send_for_review(t, self.rahul)
        with self.assertRaises(workflow.WorkflowError):
            workflow.complete(t, self.manager, "")  # ARN required for a statutory return
        workflow.complete(t, self.manager, "AA2112260012345")
        t.refresh_from_db()
        self.assertEqual(t.stage, Stage.COMPLETED)
        entry = TimeEntry.objects.get(task=t, kind=TimeEntry.Kind.STANDARD)
        self.assertEqual((entry.user, entry.minutes), (self.rahul, 60))
        self.assertGreaterEqual(t.events.count(), 4)

    def test_other_staff_cannot_start(self):
        with self.assertRaises(workflow.WorkflowError):
            workflow.start(self.task, self.anita)

    def test_extra_time_through_view(self):
        workflow.start(self.task, self.rahul)
        self.client.force_login(self.rahul)
        self.client.post(reverse("work:task_action", args=[self.task.pk]), {"action": "extra", "minutes": "30"})
        self.assertEqual(TimeEntry.objects.get(task=self.task).minutes, 30)


class LeaveAndOverrideTests(EngineBase):
    def test_leave_moves_unlocked_work_only(self):
        self.run_engine()
        tds = Task.objects.get(client_service=self.cs_tds, period_key="2026-11")
        adv = Task.objects.get(client_service=self.cs_adv)
        allocate(adv, self.partner, override_user=self.anita, reason="Knows the client's advance tax working")
        self.assertTrue(adv.allocation_locked)
        leave = StaffLeave.objects.create(user=self.anita, start=TODAY, end=TODAY + timedelta(days=10))
        moved, locked = reallocate_for_leave(leave, self.partner, today=TODAY)
        tds.refresh_from_db()
        adv.refresh_from_db()
        self.assertIn(tds, moved)
        self.assertEqual(tds.assigned_to, self.rahul)
        self.assertEqual(locked, [adv])
        self.assertEqual(adv.assigned_to, self.anita)

    def test_leave_already_over_moves_nothing(self):
        self.run_engine()
        tds = Task.objects.get(client_service=self.cs_tds, period_key="2026-11")
        before = tds.assigned_to
        leave = StaffLeave.objects.create(user=before, start=TODAY - timedelta(days=10), end=TODAY - timedelta(days=1))
        self.assertEqual(reallocate_for_leave(leave, self.partner, today=TODAY), ([], []))
        tds.refresh_from_db()
        self.assertEqual(tds.assigned_to, before)


class TimeAndAccessTests(EngineBase):
    def test_approved_time_is_locked(self):
        e = TimeEntry.objects.create(user=self.anita, client=self.c, minutes=45, description="Ledger scrutiny")
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("work:time_edit", args=[e.pk])).status_code, 200)
        self.client.force_login(self.partner)
        self.client.post(reverse("work:approvals"), {"ids": [e.pk]})
        e.refresh_from_db()
        self.assertTrue(e.approved)
        self.client.force_login(self.anita)
        self.assertEqual(self.client.get(reverse("work:time_edit", args=[e.pk])).status_code, 403)

    def test_future_time_refused(self):
        self.client.force_login(self.anita)
        r = self.client.post(reverse("work:time_add"), {
            "date": (timezone.localdate() + timedelta(days=2)).isoformat(), "hours": 1, "mins": 0, "billable": "on"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(TimeEntry.objects.exists())

    def test_pages_render_and_are_protected(self):
        self.run_engine()
        task = Task.objects.first()
        pages = ["work:my", "work:tasks", "work:inout", "work:inout_create", "work:timesheet", "work:time_add",
                 "work:doctypes", "clients:custom_fields", "connect"]
        editor_pages = ["work:outbox", "work:leave", "work:task_create"]
        partner_pages = ["work:approvals", "work:office_settings"]
        self.client.force_login(self.partner)
        for name in pages + editor_pages + partner_pages:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(task.get_absolute_url()).status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get(reverse("clients:detail", args=[self.c.pk]) + "?tab=work").status_code, 200)
        self.client.force_login(self.anita)
        for name in pages:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name in editor_pages + partner_pages:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.get(task.get_absolute_url()).status_code, 200)


class AuditChainTests(TestCase):
    def test_chain_detects_tampering(self):
        u = h.user("partner", role="PARTNER")
        for i in range(3):
            ActivityLog.objects.create(user=u, action="OTHER", model="Test", note=f"entry {i}", changes={"n": [i, i + 1]})
        ok, n, _ = ActivityLog.verify_chain()
        self.assertTrue(ok)
        self.assertEqual(n, 3)
        middle = ActivityLog.objects.order_by("pk")[1]
        ActivityLog.objects.filter(pk=middle.pk).update(note="edited quietly")
        ok, _, bad = ActivityLog.verify_chain()
        self.assertFalse(ok)
        self.assertEqual(bad.pk, middle.pk)


class SettingsTests(TestCase):
    def test_first_run_sets_start_date_and_switch_off_is_respected(self):
        cfg = OfficeSettings.get()
        cfg.automation_enabled = False
        cfg.save()
        self.assertIn("skipped", automation.run(today=TODAY, backup=False))
        automation.run(today=TODAY, force=True, backup=False)
        self.assertEqual(OfficeSettings.get().task_start_date, date(2026, 12, 1))
