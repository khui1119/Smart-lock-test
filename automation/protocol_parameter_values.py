"""Finite values explicitly stated for one parameter; never a list of product constants."""
import json
import re
from copy import deepcopy


def feature_parameters(protocol, feature, examples):
    """Normalize parameter facts once, including selectors from a configuration inventory."""
    details = protocol.get('metadata', {}).get('mqttDetails', {})
    rows = [deepcopy(row) for row in details.get('requestParameters', []) if row.get('scope') == feature['id']]
    label = feature.get('label', '') + ' ' + feature['id']
    samples = [case.get('request', {}).get('data') for case in examples
               if isinstance(case.get('request'), dict) and case.get('expectedStatus') in ('success', 'OK')]
    if not re.search(r'配置.*(?:查询|读取)|(?:查询|读取).*配置|(?:get|query).*config', label, re.I) or not any(isinstance(value, str) for value in samples):
        return rows
    groups = list(dict.fromkeys(row['path'].split('.')[0] for row in details.get('configurationFields', [])
        if re.fullmatch(r'[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+', row.get('path', ''))
        and row.get('readable') is not False and row.get('scope') in (None, '', feature['id'])))
    if not groups:
        return rows
    row = next((row for row in rows if row.get('name') == 'data'), {'scope': feature['id'], 'name': 'data'})
    row.update(type='string', enum=([''] if '' in samples else []) + groups, configurationQuery=True,
               source='协议配置清单一级分组；查询接口的单项字符串请求')
    return [item for item in rows if item.get('name') != 'data'] + [row]


def matches_type(value, kind):
    if kind == 'integer': return type(value) is int
    if kind == 'number': return type(value) in (int, float)
    return isinstance(value, {'string': str, 'boolean': bool, 'array': list, 'object': dict}.get(kind, type(None)))


def declared_values(row):
    description = str(row.get('description') or '')
    if row.get('type') == 'integer':
        supported = re.search(r'(?:目前|当前)?(?:仅|只)支持\s*[:：]?\s*(-?\d+(?:[\s、,，/]+-?\d+)*)', description)
        if supported:
            if re.match(r'\s*[-~～至]', description[supported.end():]):
                return []
            return list(dict.fromkeys(int(value) for value in re.findall(r'-?\d+', supported[1])))
    values = row.get('enum')
    if not isinstance(values, list):
        values = row.get('allowedValues')
    if isinstance(values, list):
        return [value for value in values if matches_type(value, row.get('type'))]
    match = re.search(r'(?:枚举值?|允许值|可选值|取值)\s*[:：]\s*(\[[^\]\n]+\])', description)
    if match:
        try:
            return declared_values({**row, 'enum': json.loads(match[1])})
        except ValueError:
            return []
    # Numeric value/meaning lists, not digits appearing in a condition or prose.
    if row.get('type') == 'integer':
        pairs = re.findall(r'(?:^|[\s；;]|<br\s*/?>)\s*(-?\d+)\s*[:：=]\s*', description)
        if len(set(pairs)) > 1:
            return list(dict.fromkeys(int(value) for value in pairs))
    return []
