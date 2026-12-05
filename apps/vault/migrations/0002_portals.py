from django.db import migrations

PORTALS = [
    ("income-tax", "Income Tax e-filing", "https://eportal.incometax.gov.in/iec/foservices/#/login", "PAN", 10),
    ("gst", "GST portal", "https://services.gst.gov.in/services/login", "GST username", 20),
    ("traces", "TRACES (deductor)", "https://www.tdscpc.gov.in/app/login.xhtml", "User ID + TAN", 30),
    ("mca", "MCA V3", "https://www.mca.gov.in/content/mca/global/en/foportal/fologin.html", "User ID / email", 40),
    ("epfo", "EPFO employer", "https://unifiedportal-emp.epfindia.gov.in/epfo/", "Establishment user ID", 50),
    ("esic", "ESIC employer", "https://www.esic.gov.in/", "Employer code", 60),
    ("pt", "Professional Tax (state)", "", "Registration / user ID", 70),
    ("ewaybill", "e-Way Bill / e-Invoice", "https://ewaybillgst.gov.in/", "User name", 80),
    ("icegate", "ICEGATE", "https://www.icegate.gov.in/", "ICEGATE ID", 90),
    ("dgft", "DGFT", "https://www.dgft.gov.in/", "IEC user", 100),
    ("udyam", "Udyam", "https://udyamregistration.gov.in/", "Udyam no. / Aadhaar", 110),
]


def add(apps, schema_editor):
    Portal = apps.get_model("vault", "Portal")
    for code, name, url, hint, order in PORTALS:
        Portal.objects.get_or_create(code=code, defaults=dict(name=name, url=url, login_hint=hint, order=order))


class Migration(migrations.Migration):
    dependencies = [("vault", "0001_initial")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
