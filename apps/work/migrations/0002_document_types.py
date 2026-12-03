from django.db import migrations


def forwards(apps, schema_editor):
    from apps.compliance.catalogue import load_document_types

    load_document_types(apps.get_model("work", "DocumentType"), apps.get_model("compliance", "Service"))


class Migration(migrations.Migration):
    dependencies = [("work", "0001_initial"), ("compliance", "0004_work_defaults")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
