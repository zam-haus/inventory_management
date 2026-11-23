"""{% logbook_kinds %}: when to use which kind of logbook entry (models/logbook.py, KIND_HELP), in the entry dialog
and on the help page."""
from django import template

from ..models.logbook import KIND_HELP

register = template.Library()


@register.inclusion_tag("inventory/logbook_kinds.html")
def logbook_kinds():
    return {"kinds": [(kind.value, kind.label, text) for kind, text in KIND_HELP.items()]}


@register.simple_tag
def logbook_kind_texts():
    """[(kind, text)] for the line under the kind's field that tells what the chosen kind is for."""
    return [(kind.value, text) for kind, text in KIND_HELP.items()]
