"""Small helpers to write the audit trail from views."""
from datetime import date, datetime
from decimal import Decimal

from django.db import models

from apps.core.models import ActivityLog


def _plain(value):
    if isinstance(value, models.Model):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (list, tuple, set)) or hasattr(value, "all"):
        items = value.all() if hasattr(value, "all") else value
        return ", ".join(str(v) for v in items)
    if value is None:
        return ""
    return value if isinstance(value, (int, float, bool, str)) else str(value)


SECRET_FIELDS = {"password", "cost_rate_per_hour"}


def form_changes(form):
    """{field: [old, new]} for the fields the user actually changed. Confidential fields are masked."""
    out = {}
    for name in form.changed_data:
        old = form.initial.get(name)
        new = form.cleaned_data.get(name)
        if name in SECRET_FIELDS:
            out[name] = ["•••", "•••"]
        else:
            out[name] = [_plain(old), _plain(new)]
    return out


def log(user, action, obj=None, changes=None, note="", model=None):
    ActivityLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        model=model or (obj._meta.verbose_name.title() if obj is not None else ""),
        object_id=str(obj.pk) if obj is not None and obj.pk is not None else "",
        object_repr=str(obj)[:200] if obj is not None else "",
        changes=changes or {},
        note=note[:255],
    )
