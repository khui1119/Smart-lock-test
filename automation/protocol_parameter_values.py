"""Finite values explicitly stated for one parameter; never a list of product constants."""
import json
import re


def matches_type(value, kind):
    if kind == 'integer': return type(value) is int
    if kind == 'number': return type(value) in (int, float)
    return isinstance(value, {'string': str, 'boolean': bool, 'array': list, 'object': dict}.get(kind, type(None)))


def declared_values(row):
    values = row.get('enum')
    if not isinstance(values, list):
        values = row.get('allowedValues')
    if isinstance(values, list):
        return [value for value in values if matches_type(value, row.get('type'))]
    description = str(row.get('description') or '')
    match = re.search(r'(?:枚举值?|允许值|可选值|取值)\s*[:：]\s*(\[[^\]\n]+\])', description)
    if match:
        try:
            return declared_values({**row, 'enum': json.loads(match[1])})
        except ValueError:
            return []
    # Numeric value/meaning lists, not digits appearing in a condition or prose.
    if row.get('type') == 'integer':
        pairs = re.findall(r'(?:^|[；;\n]|<br\s*/?>)\s*(-?\d+)\s*[:：=]\s*[^；;\n<]+', description)
        if len(set(pairs)) > 1:
            return list(dict.fromkeys(int(value) for value in pairs))
    return []
