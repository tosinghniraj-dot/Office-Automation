"""Chain the audit entries recorded before hashing existed (Phase 1), oldest first."""
import hashlib
import json

from django.db import migrations


def forwards(apps, schema_editor):
    ActivityLog = apps.get_model("core", "ActivityLog")
    prev = ""
    for e in ActivityLog.objects.order_by("pk").iterator():
        payload = json.dumps({
            "at": e.at.isoformat(), "user": e.user_id, "action": e.action, "model": e.model,
            "object_id": e.object_id, "object_repr": e.object_repr, "changes": e.changes,
            "note": e.note, "prev": prev,
        }, sort_keys=True, ensure_ascii=False, default=str)
        e.prev_hash = prev
        e.hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        e.save(update_fields=["prev_hash", "hash"])
        prev = e.hash


class Migration(migrations.Migration):
    dependencies = [("core", "0002_officesettings_alter_activitylog_options_and_more")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
