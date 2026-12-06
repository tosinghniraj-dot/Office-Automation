"""Template helpers available in every template (registered as builtins in settings)."""
from django import template
from django.utils import timezone

from apps.core.india import indian_format

register = template.Library()


@register.filter
def inr(value, decimals=0):
    """Indian digit grouping: 341250 -> 3,41,250."""
    return indian_format(value, int(decimals))


@register.simple_tag(takes_context=True)
def nav_active(context, *prefixes):
    """'active' when the current URL name starts with one of the prefixes, e.g. 'clients:'."""
    match = getattr(context.get("request"), "resolver_match", None)
    if not match:
        return ""
    name = f"{match.namespace}:{match.url_name}" if match.namespace else match.url_name
    return "active" if any(name == p or (p.endswith((":", "_")) and name.startswith(p)) for p in prefixes) else ""


@register.filter
def due_tone(days):
    """Colour for 'days left' chips: overdue red, within 3 days amber, otherwise blue/grey."""
    if days is None:
        return "grey"
    if days < 0:
        return "red"
    if days <= 3:
        return "amber"
    if days <= 7:
        return "blue"
    return "grey"


@register.filter
def due_words(days):
    if days is None:
        return ""
    if days < 0:
        return f"{-days} day{'s' if days != -1 else ''} past due date"
    if days == 0:
        return "Due today"
    if days == 1:
        return "Due tomorrow"
    return f"In {days} days"


@register.simple_tag
def today():
    return timezone.localdate()


@register.filter
def get_item(d, key):
    if hasattr(d, "get"):
        return d.get(key)
    if isinstance(d, (list, tuple)) and isinstance(key, int) and -len(d) <= key < len(d):
        return d[key]
    return None


@register.simple_tag(takes_context=True)
def query_replace(context, **kwargs):
    """Keep current GET filters while changing one (pagination links)."""
    q = context["request"].GET.copy()
    for k, v in kwargs.items():
        q[k] = v
    return q.urlencode()


@register.filter
def days_left_tone(item, today_):
    return due_tone(item.days_left(today_))


@register.filter
def days_left_words(item, today_):
    return due_words(item.days_left(today_))


@register.filter
def make_list_words(value):
    return value.split()


@register.filter
def field(form, name):
    """Bound field by name: {{ form|field:'pan' }}."""
    return form[name]


@register.filter
def hm(minutes):
    """Minutes as '1 h 35 min'."""
    from apps.work.timefmt import hm as _hm

    return _hm(minutes or 0)


@register.filter
def stage_tone(stage):
    from apps.work.models import STAGE_TONE

    return STAGE_TONE.get(stage, "grey")
