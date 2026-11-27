from django import template

from ..models import ImportedResult

register = template.Library()


@register.simple_tag
def open_test_results():
    """How many results of test devices wait for someone (no asset found, or to be checked)."""
    return ImportedResult.objects.filter(state__in=ImportedResult.OPEN_STATES).count()
