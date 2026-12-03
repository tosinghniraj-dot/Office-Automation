from django.db import migrations


def load(apps, schema_editor):
    from apps.compliance.catalogue import load_default_services

    load_default_services(apps.get_model("compliance", "Service"))


class Migration(migrations.Migration):
    dependencies = [("compliance", "0001_initial")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
