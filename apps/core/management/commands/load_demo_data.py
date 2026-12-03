"""Fictitious demo data for trying the app or training staff. Never run this on the live office database."""
import secrets
from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, Skill, User
from apps.clients.models import Client, ClientContact, ClientGroup, DigitalSignature, GSTRegistration
from apps.compliance.engine import suggested_service_codes
from apps.compliance.models import ClientService, Service
from apps.core.india import gstin_check_char

STAFF = [
    # username, first, last, role, level, skills
    ("demo.partner", "Demo", "Partner", Role.PARTNER, 5, []),
    ("demo.manager", "Meera", "Demo", Role.MANAGER, 4, ["GST", "Income Tax", "Audit", "ROC / MCA"]),
    ("demo.senior", "Rahul", "Demo", Role.SENIOR, 3, ["GST", "TDS / TCS", "Income Tax", "Accounting"]),
    ("demo.accounts", "Anita", "Demo", Role.ACCOUNTANT, 2, ["Accounting", "GST", "Payroll / Labour", "TDS / TCS"]),
    ("demo.article", "Vikas", "Demo", Role.ARTICLE, 1, ["GST", "Accounting"]),
]
CLIENTS = [
    # file, name, constitution, pan, state, gst scheme, tan, tax audit, group
    ("D1", "Demo Steel Traders", "PROPRIETORSHIP", "AAAPD1001A", "21", "MONTHLY", "", True, "Demo Family Group"),
    ("D2", "Demo Builders Private Limited", "PVT_LTD", "AAACD1002B", "22", "MONTHLY", "BBSD10021A", True, "Demo Family Group"),
    ("D3", "Demo Agro LLP", "LLP", "AAAFD1003C", "21", "QRMP", "", False, ""),
    ("D4", "Demo Kirana Stores", "PROPRIETORSHIP", "AAAPD1004D", "21", "COMPOSITION", "", False, ""),
    ("D5", "Demo & Sons", "PARTNERSHIP", "AAAFD1005E", "22", "QRMP", "BBSD10051B", False, ""),
    ("D6", "Demo Kumar (HUF)", "HUF", "AAAHD1006F", "21", "", "", False, "Demo Family Group"),
    ("D7", "Demo Sharma", "INDIVIDUAL", "AAAPD1007G", "21", "", "", False, ""),
    ("D8", "Demo Logistics Private Limited", "PVT_LTD", "AAACD1008H", "21", "MONTHLY", "BBSD10081C", True, ""),
]


class Command(BaseCommand):
    help = "Load fictitious demo clients and staff (for trying the app). Refuses to run if clients exist."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Run even if clients already exist")

    @transaction.atomic
    def handle(self, *args, **o):
        if Client.objects.exists() and not o["force"]:
            raise CommandError("Clients already exist. Demo data is only for an empty database (use --force to override).")
        password = secrets.token_urlsafe(9)
        users = {}
        for username, first, last, role, level, skills in STAFF:
            u, made = User.objects.get_or_create(username=username, defaults={
                "first_name": first, "last_name": last, "role": role, "level": level,
                "email": f"{username}@example.com"})
            if made:
                u.set_password(password)
                u.save()
                u.skills.set([Skill.objects.get_or_create(name=n)[0] for n in skills])
            users[role] = u
        today = timezone.localdate()
        fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
        staff_cycle = [users[Role.SENIOR], users[Role.ACCOUNTANT], users[Role.ARTICLE]]
        for i, (fno, name, const, pan, state, scheme, tan, audit, group) in enumerate(CLIENTS):
            c = Client(file_no=fno, name=name, constitution=const, pan=pan, state=state, tan=tan,
                       tax_audit_applicable=audit, statutory_audit_applicable=const == "PVT_LTD",
                       group=ClientGroup.objects.get_or_create(name=group)[0] if group else None,
                       partner_in_charge=users[Role.PARTNER], manager=users[Role.MANAGER],
                       city="Sambalpur" if state == "21" else "Raipur", email=f"{fno.lower()}@example.com",
                       primary_staff=[users[Role.SENIOR], users[Role.ACCOUNTANT], users[Role.ARTICLE]][i % 3],
                       monthly_fee=[5000, 15000, 4000, 1500, 3500, 2500, 2000, 12000][i], onboarded_on=fy_start - timedelta(days=400 - i * 30))
            c.full_clean()
            c.save()
            if scheme:
                first = f"{state}{pan}1Z"
                GSTRegistration.objects.create(client=c, gstin=first + gstin_check_char(first), scheme=scheme)
            ClientContact.objects.create(client=c, name=f"Contact of {name.split()[1]}", designation="Owner",
                                         mobile=f"98{i:02d}000{i:03d}"[:10], is_primary=True)
            DigitalSignature.objects.create(client=c, holder_name=f"Signatory {fno}",
                                            valid_until=today + timedelta(days=[-5, 12, 25, 200, 400, 90, 700, 3][i]))
            by_code = {s.code: s for s in Service.objects.all()}
            for code, reg in suggested_service_codes(c):
                ClientService.objects.create(client=c, service=by_code[code], gst_registration=reg,
                                             assigned_to=staff_cycle[i % 3] if i != 4 else None,
                                             reviewer=users[Role.MANAGER], effective_from=fy_start.replace(year=fy_start.year - 1))
            if i in (0, 1):
                ClientService.objects.create(client=c, service=by_code["ACC_M"], assigned_to=staff_cycle[i % 3],
                                             effective_from=fy_start)
        self.stdout.write(self.style.SUCCESS(
            f"Demo data loaded: {len(CLIENTS)} clients, {len(STAFF)} staff. "
            f"Demo staff password (all demo.* users): {password}"))
