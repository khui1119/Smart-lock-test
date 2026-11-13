"""Configuration tables are the inventory; JSON examples are only sample values."""
import json
import re


def configuration_fields(source, text):
    from automation.protocol_document_import import _markdown_tables
    result = []
    for table in _markdown_tables(text.splitlines()):
        headers = [h.strip().lower() for h in table['headers']]
        name = next((headers.index(h) for h in ('mqtt配置项', '配置项', '配置字段', 'configuration field') if h in headers), None)
        if name is None or '类型' not in headers:
            continue
        for row in table['rows']:
            cells = row['cells']
            path = cells[name].strip().strip('`').removeprefix('data.')
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', path):
                continue
            desc = '；'.join(cells[i] for i, h in enumerate(headers) if h in ('说明', '描述', '备注', '附加说明', '读写', '权限'))
            blocked = bool(re.search(r'不可修改|不能修改|只读|自定义无效|暂不支持|read.?only', desc, re.I))
            conditional = blocked and bool(re.search(r'(?:国际版|部分型号|其他型号).*支持', desc))
            kind = cells[headers.index('类型')].strip().lower()
            kind = {'int': 'integer', 'float': 'number', 'double': 'number', 'bool': 'boolean'}.get(kind, kind)
            item = {'path': path, 'type': kind, 'description': desc, 'writable': not blocked or conditional,
                    'conditional': conditional, 'source': source + '#配置项-' + path}
            if '默认值' in headers:
                raw = cells[headers.index('默认值')].strip().strip('`')
                try:
                    value = json.loads(raw)
                except (ValueError, TypeError):
                    value = raw if kind == 'string' and re.fullmatch(r'[A-Za-z0-9_./:-]+', raw) else None
                if value is not None:
                    item['default'] = value
                    if kind == 'integer' and (not isinstance(value, int) or isinstance(value, bool)):
                        item['conflict'] = '文档类型为整数，但默认值不是整数'
            # Carry dependencies and restart notes forward, including notes outside the table.
            item['notes'] = list(dict.fromkeys(line.strip() for line in text.splitlines()
                if path in line and not line.lstrip().startswith('|') and re.search(r'重启|必须|不可为空', line)))
            result.append(item)
    return result


def attach_configuration_fields(extracted, documents):
    fields = extracted['fields']
    inventory = []
    for source, text in documents:
        inventory.extend(configuration_fields(source, text))
    if inventory:
        fields.setdefault('mqttDetails', {})['configurationFields'] = inventory
    return extracted
