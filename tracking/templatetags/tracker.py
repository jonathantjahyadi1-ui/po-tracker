from decimal import Decimal

from django import template

from tracking.money import format_money

register = template.Library()


@register.filter
def indo(value, decimal_places=2):
    return format_money(Decimal(0 if value is None else value), decimal_places)


@register.filter
def get(mapping, key):
    return mapping.get(key, '') if mapping else ''


@register.filter
def precise(value):
    if value is None:
        return '—'
    return (
        format(Decimal(value), 'f').rstrip('0').rstrip('.').replace('.', ',')
        if Decimal(value) % 1
        else str(int(Decimal(value)))
    )
