from django.db import migrations


def forwards(apps, schema_editor):
    from apps.compliance.catalogue import apply_work_defaults, load_default_services

    Service = apps.get_model("compliance", "Service")
    had_ptax = Service.objects.filter(code="PTAX").exists()
    load_default_services(Service)
    if not had_ptax:  # state-specific rule: installed switched off until the office sets it
        Service.objects.filter(code="PTAX").update(is_active=False)
    apply_work_defaults(Service, apps.get_model("accounts", "Skill"))


class Migration(migrations.Migration):
    dependencies = [
        ("compliance", "0003_service_data_needed_from_client_and_more"),
        ("accounts", "0002_skill_user_failed_logins_user_level_and_more"),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
