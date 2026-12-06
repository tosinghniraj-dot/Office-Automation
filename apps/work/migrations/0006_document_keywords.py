from django.db import migrations


def forwards(apps, schema_editor):
    from apps.compliance.catalogue import DOCUMENT_KEYWORDS

    DocumentType = apps.get_model("work", "DocumentType")
    for name, words in DOCUMENT_KEYWORDS.items():
        DocumentType.objects.filter(name=name, keywords="").update(keywords=words)


class Migration(migrations.Migration):
    dependencies = [("work", "0005_client_mail_reading")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
