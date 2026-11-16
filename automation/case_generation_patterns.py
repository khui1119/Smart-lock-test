"""Evidence-based case expansion; never invent a failure code or enable execution."""
from copy import deepcopy
import hashlib
import json
import re
from automation.protocol_success_responses import response_outcome
from automation.protocol_parameter_values import feature_parameters, declared_values, matches_type


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _declared_code(code, rows):
    for row in rows:
        text = str(row.get('code', ''))
        if str(code) == text:
            return True
        bounds = re.fullmatch(r'(\d+)-(\d+)', text)
        if bounds and str(code).isdigit() and int(bounds[1]) <= int(code) <= int(bounds[2]):
            return True
    return False


def _paths(value, name, prefix=()):
    if isinstance(value, dict):
        for key, child in value.items():
            path = (*prefix, key)
            if key == name:
                yield path
            yield from _paths(child, name, path)
    elif isinstance(value, list) and value:
        yield from _paths(value[0], name, (*prefix, 0))


def _change(request, path, value=None, remove=False):
    result = deepcopy(request)
    target = result
    for key in path[:-1]:
        target = target[key]
    if remove:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return result


def _leaves(value, prefix=()):
    if isinstance(value, dict) and value:
        for name, child in value.items():
            yield from _leaves(child, (*prefix, name))
    else:
        yield prefix, value


def operation_request(request):
    """Replace only recognized image samples; leave other omissions unresolved."""
    def visit(value, key='', parent=None):
        if isinstance(value, dict):
            return {k: visit(v, k, value) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(v, key, parent) for v in value]
        image = 'base64' in key.lower() and 'feature' not in key.lower()
        image = image or (key == 'code' and isinstance(parent, dict) and str(parent.get('type')) == '300'
                          and str((parent.get('extra') or {}).get('faceType')) == '0')
        if image and isinstance(value, str) and (not value or '...' in value or '…' in value):
            return '{{base64}}'
        return value
    return visit(deepcopy(request))


def expand_case_drafts(protocol, drafts, reviewed=()):
    """Add coverage and mutation drafts; learn only reviewed, unchanged-contract rules."""
    result = deepcopy(drafts)
    gaps = []
    meta = protocol.get('metadata', {})
    features = meta.get('features', [])
    if not features:
        return result, {}
    details = meta.get('mqttDetails', {})
    used = {item['caseId'] for item in result}
    for draft in result:
        feature = next((f for f in features if f.get('id') == draft.get('featureId')), {})
        if draft.get('expectedStatus') == 'unknown' and draft.get('request') is not None:
            outcome, _ = response_outcome(draft.get('expectedResponse'), feature.get('resultCodes', []))
            if outcome:
                draft['expectedStatus'] = outcome
        if draft.get('title') == feature.get('label') and draft.get('expectedStatus') == 'success':
            request = draft.get('request')
            command = request.get('data', {}) if isinstance(request, dict) else {}
            command = command.get('command') if isinstance(command, dict) else None
            draft['title'] += ' · 正常成功' + (f' · command={command}' if command is not None else '')
    def add(feature, kind, request, suffix, *, response=None, status='unknown', requirements=(), path=(), source='', fingerprint=''):
        key = _digest([feature['id'], kind, suffix, list(path)])
        ident = f"draft.case.{_digest([protocol['revisionId'], protocol['transport']])}.{key}"
        if ident in used:
            return
        used.add(ident)
        candidate = {'caseId': ident, 'title': f"{feature.get('label') or feature['id']} · {suffix}",
            'category': re.sub(r'^\s*(?:[一二三四五六七八九十]+|\d+)[、.．\s]+', '', (feature.get('categoryPath') or [feature.get('label') or feature['id']])[-1]),
            'caseType': 'single', 'status': 'draft', 'executable': False, 'passOnReceipt': False,
            'transport': protocol['transport'], 'adapterId': protocol['adapterId'], 'protocolVersion': protocol['version'],
            'protocolRevisionId': protocol['revisionId'], 'sourceReference': protocol['sourceReference'],
            'featureId': feature['id'], 'request': deepcopy(request), 'expectedResponse': deepcopy(response), 'expectedStatus': status,
            'reviewRequirements': list(requirements), 'requiresSpecification': bool(requirements),
            'generation': {'kind': kind, 'rule': suffix, 'path': list(path), 'source': source or feature.get('source') or protocol['sourceReference'],
                           'contractFingerprint': fingerprint}}
        if kind == 'negative' or kind == 'boundary' and any(label in suffix for label in ('低于下界', '超过上界')):
            from automation.case_result_codes import parameter_error_code
            code = parameter_error_code(feature.get('resultCodes', []))
            if code:
                candidate.update(expectedResponse={'code': code}, expectedStatus='failure',
                                 reviewRequirements=[], requiresSpecification=False)
                candidate['generation']['expectedCodeMatch'] = 'range' if '-' in code else 'exact'
                candidate['generation']['expectedCodeMeaning'] = '参数异常'
        topic_rows = details.get('topics', {})
        original = next((d for d in result if d.get('featureId') == feature['id'] and not d.get('generation')), {})
        for side in ('request', 'response'):
            topic = topic_rows.get(f"{feature['id']}.{side}", {})
            shared_key = ('event' if feature.get('interfaceType') == '主动上报' else 'command') + side.title()
            value = topic.get('value') or original.get(side + 'Topic') or topic_rows.get(shared_key, {}).get('value')
            if value:
                candidate[side + 'Topic'] = value
        # A reviewed correction becomes reusable only for the same field/rule and exact contract.
        learned = [old for old in reviewed if old.get('review', {}).get('status') == 'confirmed'
                   and old.get('transport') == protocol['transport'] and old.get('adapterId') == protocol['adapterId']
                   and old.get('featureId') == feature['id'] and old.get('generation', {}).get('kind') == kind
                   and old.get('generation', {}).get('rule') == suffix
                   and old.get('generation', {}).get('path') == list(path)
                   and fingerprint and old.get('generation', {}).get('contractFingerprint') == fingerprint
                   and not old.get('requiresSpecification') and not old.get('reviewRequirements')]
        # Do not resolve conflicting reviews, copy device IDs, or copy arbitrary reply data.
        expectations = {json.dumps([old.get('expectedResponse'), old.get('expectedStatus')], sort_keys=True) for old in learned}
        if len(expectations) == 1 and kind in {'negative', 'boundary'}:
            old = learned[-1]
            reply = old.get('expectedResponse')
            if (isinstance(reply, dict) and set(reply) == {'code'} and _declared_code(reply['code'], feature.get('resultCodes', []))
                    and old.get('expectedStatus') not in (None, '', 'unknown')
                    and old.get('request') == request):
                candidate.update(expectedResponse=deepcopy(reply), expectedStatus=old['expectedStatus'],
                                 reviewRequirements=[], requiresSpecification=False)
                candidate['generation']['reviewedSource'] = old['caseId']
                candidate['generation']['expectedCodeMatch'] = 'range' if re.fullmatch(r'\d{6}-\d{6}', str(reply['code'])) else 'exact'
        if candidate.get('expectedStatus') in ('success', 'OK') and candidate.get('expectedResponse') and meta.get('responseSchema'):
            from automation.protocol_schema_evidence import example_schema
            candidate['responseContract'] = {'schema': example_schema(meta, candidate, 'response'),
                                             'source': 'published-parameter-definitions'}
        result.append(candidate)
        return candidate

    for feature in features:
        ident = feature['id']
        related = [d for d in result if d.get('featureId') == ident]
        own_rows = feature_parameters(protocol, feature, related)
        for row in own_rows:
            if not re.search(r'(?:仅|只)支持', row.get('description', '')):
                continue
            values = declared_values(row)
            for case in related:
                data = (case.get('request') or {}).get('data')
                name = row.get('name', '').removeprefix('data.')
                if values and isinstance(data, dict) and name in data and data[name] not in values and case.get('expectedStatus') in ('success', 'OK'):
                    case.update(requiresSpecification=True, reviewRequirements=['此示例取值不在文档当前支持范围内'])
        selector = next((row for row in own_rows if row.get('configurationQuery')), None)
        if selector:
            for case in related:
                if case.get('expectedStatus') not in ('success', 'OK') or not isinstance(case.get('request'), dict):
                    continue
                value = case['request'].get('data')
                if value in selector['enum']:
                    case['title'] = f"{feature.get('label', ident)} · data={json.dumps(value, ensure_ascii=False)}"
                else:
                    case['requiresSpecification'] = True
                    case['reviewRequirements'] = ['请求示例的配置名不在当前配置清单中，保留为原文参考']
        fingerprint = _digest({'id': ident, 'parameters': [{k: v for k, v in r.items() if k != 'source'} for r in own_rows],
            'codes': [{k: v for k, v in r.items() if k != 'source'} for r in feature.get('resultCodes', [])],
            'kind': feature.get('interfaceType')})
        if feature.get('interfaceType') == '主动上报':
            if protocol['transport'] != 'mqtt':
                gaps.append({'featureId': ident, 'title': feature.get('label', ident), 'reasons': ['此上报需要对应协议的监听执行器']})
                continue
            from automation.imported_mqtt_events import event_definition, event_issue
            request, reply, contract = event_definition(protocol, feature)
            used.difference_update(d['caseId'] for d in result if d.get('featureId') == ident)
            result = [d for d in result if d.get('featureId') != ident]
            add(feature, 'coverage', request, '监听上报', response=reply, status='success', fingerprint=fingerprint)
            candidate = result[-1]
            candidate.update(direction='event', eventContract=contract)
            candidate.pop('responseContract', None)
            if reason := event_issue(candidate):
                candidate.update(requiresSpecification=True, reviewRequirements=[reason])
            continue
        if not related:
            for i, op in enumerate(feature.get('operationVariants') or [{}], 1):
                request = operation_request(op.get('request'))
                if isinstance(request, dict) and isinstance(request.get('data'), list):
                    original = request['data']
                    request['data'] = [row for row in original if not re.search(r'\.\.\.|…', json.dumps(row))]
                    if len(request['data']) != len(original):
                        gaps.append({'featureId': ident, 'title': feature.get('label', ident),
                                     'reasons': ['部分数组示例仍含省略数据；完整条目单独生成，未推测不明确的图片或特征类型']})
                    if not request['data']:
                        request = None
                response = op.get('expectedResponse')
                status = op.get('expectedStatus') or response_outcome(response, feature.get('resultCodes', []))[0]
                # A complete published operation is evidence even when it was omitted from examples.
                complete = (isinstance(request, dict) and isinstance(response, dict) and response.get('code') is not None
                            and status in ('success', 'failure') and not re.search(r'\.\.\.|…', json.dumps(request)))
                add(feature, 'normal' if complete else 'coverage', request,
                    f'正常成功 · 操作 {i}' if complete and status == 'success' else f'操作 {i}',
                    response={'code': response['code']} if complete else response,
                    status=status if complete else 'unknown',
                    requirements=[] if complete else ['请求示例仍有省略内容或缺少明确预期'])
                if complete:
                    candidate = result[-1]
                    candidate['responseExample'] = deepcopy(response)
                    for side in ('request', 'response'):
                        if op.get(side + 'Topic'):
                            candidate[side + 'Topic'] = op[side + 'Topic']
                    related.append(candidate)
        is_config = bool(re.search(r'配置.*(修改|设置)|set.*config', feature.get('label', '') + ident, re.I))
        base = next((d for d in related if isinstance(d.get('request'), dict) and d.get('expectedStatus') in ('success', 'OK') and not d.get('requiresSpecification')), None)
        missing_envelope = False
        if not base and is_config and details.get('configurationFields'):
            # Still enumerate documented fields when no usable success request was imported.
            base = next((d for d in related if isinstance(d.get('request'), dict)), None)
            if not base:
                missing_envelope = True
                base = {'request': {'cmd': feature.get('command') or ident, 'data': {}}}
        if not base or protocol['transport'] != 'mqtt':
            continue
        request = base['request']
        # Split documented compound data into visible, independently reviewable cases.
        data = request.get('data', {} if is_config else None)
        if is_config and isinstance(data, dict):
            inventory = details.get('configurationFields', [])
            samples = {'.'.join(path): value for path, value in _leaves(data) if path}
            rows = {r['path']: r for r in inventory if r.get('path') and r.get('scope', ident) == ident}
            # Keep undocumented sample fields visible as candidates, never label them supported.
            for name in samples:
                rows.setdefault(name, {'path': name, 'writable': None})
            if inventory:
                for original in related:
                    payload = original.get('request', {}).get('data')
                    if original.get('expectedStatus') not in ('success', 'OK') or not isinstance(payload, dict):
                        continue
                    invalid = [name for name, sample in _leaves(payload) if not (definition := rows.get('.'.join(name)))
                               or definition.get('writable') is not True or definition.get('conditional')
                               or definition.get('conflict')]
                    if invalid:
                        original.update(requiresSpecification=True,
                            reviewRequirements=['整组示例含不可修改、未声明或待明确字段；使用逐项配置用例'])
            network_fields = ('ip', 'mask', 'gateway', 'dns')
            network_description = rows.get('net.dhcp', {}).get('description', '')
            static_network = (not missing_envelope and rows.get('net.dhcp', {}).get('writable') is True
                and re.search(r'dhcp\s*(?:为|=)\s*1[^；;]*静态', network_description, re.I)
                and all(re.search(r'(?<![A-Za-z0-9_])' + field + r'(?![A-Za-z0-9_])', network_description) for field in network_fields)
                and all(rows.get('net.' + field, {}).get('writable') is True
                        and not rows['net.' + field].get('conditional')
                        and not rows['net.' + field].get('conflict') for field in network_fields))
            if static_network:
                response = base.get('expectedResponse')
                if base.get('expectedStatus') in ('success', 'OK') and isinstance(response, dict) and 'code' in response:
                    network = {'dhcp': 1, **{field: '{{localNetwork.' + field + '}}' for field in network_fields}}
                    candidate = add(feature, 'coverage', {**request, 'data': {'net': network}},
                        '静态网络配置（IP、掩码、网关、DNS）', response={'code': response['code']}, status='success',
                        path=('data', 'net'), source=rows['net.dhcp'].get('source'), fingerprint=_digest([fingerprint, network_description]))
                    if candidate is not None:
                        candidate['configurationTest'] = {'path': ['net'], 'values': [], 'restore': True,
                            'reconnect': True, 'runtimeNetwork': True,
                            'coveredFields': ['net.dhcp', *['net.' + field for field in network_fields]]}
                        candidate['dangerous'] = True
                else:
                    static_network = False
            for name, row in rows.items():
                if row.get('writable') is False:
                    continue
                if static_network and name in {'net.' + field for field in network_fields}:
                    continue
                path = tuple(name.split('.'))
                value = row.get('default', samples.get(name))
                if name in ('mqtt.addr', 'mqtt.address', 'mqtt.host', 'mqtt.ip', 'mqtt.port'):
                    value = '{{' + {'addr': 'mqttAddress', 'address': 'mqttAddress', 'host': 'mqttHost', 'ip': 'mqttHost',
                                    'port': 'mqttPort'}[path[-1]] + '}}'
                from automation.protocol_config_inventory import configuration_options
                options = configuration_options(row)
                if value is None and options:
                    value = options[0]
                requirements = []
                if missing_envelope:
                    requirements.append('缺少完整请求示例，请补充公共报文字段')
                if row.get('writable') is not True:
                    requirements.append('配置清单未说明此字段是否可修改')
                if value is None:
                    requirements.append('补充此配置项的有效测试值')
                if row.get('conditional'):
                    requirements.append('确认当前型号/版本适用条件：' + row.get('description', ''))
                if row.get('conflict'):
                    requirements.append(row['conflict'])
                requirements.extend(note for note in row.get('notes', []) if '重启' not in note)
                group_rows = [r for r in rows.values() if r['path'].split('.')[0] == path[0]]
                dependencies = [r.get('description', '') for r in group_rows if re.search(r'必须传入|不可为空|必须同时|配合', r.get('description', ''))]
                if dependencies and not re.search(r'(?:为|传入|=)\s*' + re.escape(str(value)) + r'[^；;]*无[须需]传入其余参数', row.get('description', '')):
                    requirements.append('配套参数需补齐：' + '；'.join(dict.fromkeys(dependencies)))
                response = base.get('expectedResponse')
                # Envelope IDs and returned data from the all-fields example are not field expectations.
                expected = {'code': response['code']} if base.get('expectedStatus') in ('success', 'OK') and isinstance(response, dict) and 'code' in response else None
                if expected is None:
                    requirements.append('补充配置修改成功的预期回复')
                values = list(dict.fromkeys([value, *options])) if not isinstance(value, (dict, list)) else [value]
                for selected in values:
                    chosen = deepcopy(selected)
                    for key in reversed(path):
                        chosen = {key: chosen}
                    suffix = '配置字段 ' + name + ('' if selected == value else ' · 值=' + json.dumps(selected))
                    candidate = add(feature, 'coverage', {**request, 'data': chosen}, suffix,
                        response=expected, status='success' if expected else 'unknown', requirements=requirements,
                        path=('data', *path), source=row.get('source'), fingerprint=_digest([fingerprint, row]))
                    if candidate is None:
                        continue
                    candidate['configurationTest'] = {'path': list(path), 'values': options,
                        'restore': bool(options), 'reconnect': path[0] in ('mqtt', 'net') or any('重启' in note for note in row.get('notes', [])),
                        'source': row.get('source', '')}
                    if options:
                        label = ('开启' if selected in (1, True) else '关闭') if set(options) == {0, 1} and re.search(r'开关|[01]\s*[开关]|是否', row.get('description', '')) else '取值'
                        candidate['title'] = f"{feature.get('label', ident)} · {name} · {label}={json.dumps(selected)}"
                    if path[0] == 'net' or any('重启' in note for note in row.get('notes', [])) or re.search(r'密码|火警', row.get('description', '')):
                        candidate['dangerous'] = True
        for row in own_rows:
            name = row.get('name', '').removeprefix('data.')
            paths = list(_paths(request.get('data'), name, ('data',))) if name != 'data' else [('data',)] if 'data' in request else []
            # Ambiguous nested field names are not silently matched to the wrong object.
            if len(paths) != 1:
                continue
            path = paths[0]
            values = declared_values(row)
            success = base.get('expectedResponse')
            if isinstance(success, dict) and success.get('code') is not None:
                for value in values:
                    if any(d.get('expectedStatus') in ('success', 'OK') and not d.get('requiresSpecification')
                           and (d.get('request') or {}).get('data') == _change(request, path, value).get('data') for d in related):
                        continue
                    # Existing successful branches retain their own conditional data.
                    if len(path) == 2 and path[0] == 'data' and any(isinstance((d.get('request') or {}).get('data'), dict)
                            and d['request']['data'].get(path[1]) == value and d.get('expectedStatus') in ('success', 'OK') for d in related):
                        continue
                    variant = _change(request, path, value)
                    for conditional in own_rows:
                        condition = re.search(r'\b' + re.escape(name) + r'\s*[=＝]\s*(-?\d+)\s*时', conditional.get('description', ''))
                        field = conditional.get('name', '').removeprefix('data.')
                        if condition and str(value) == condition[1] and re.search(r'base64', field, re.I) and isinstance(variant.get('data'), dict):
                            target = variant['data']
                            for part in field.split('.')[:-1]:
                                target = target.setdefault(part, {})
                            target[field.split('.')[-1]] = '{{base64}}'
                    add(feature, 'normal', variant,
                        f'{name}={json.dumps(value, ensure_ascii=False)}',
                        response={'code': success['code']}, status='success', path=(*path, str(value)),
                        source=row.get('source'), fingerprint=fingerprint)
            if values and row.get('type') in ('integer', 'string'):
                invalid_enum = max(values) + 1 if row['type'] == 'integer' else '__invalid_enum__'
                while invalid_enum in values:
                    invalid_enum += '_'
                add(feature, 'negative', _change(request, path, invalid_enum), f'{name} 枚举外取值',
                    requirements=['从协议确认非法枚举值的预期结果码'], path=path,
                    source=row.get('source'), fingerprint=fingerprint)
            if row.get('required') is True:
                add(feature, 'negative', _change(request, path, remove=True), f'缺少必填字段 {name}',
                    requirements=['从协议确认缺少此字段的错误码及前置条件'], path=path, source=row.get('source'), fingerprint=fingerprint)
            invalid = {'string': 123, 'integer': 'not-a-number', 'number': 'not-a-number', 'boolean': 'not-a-boolean', 'array': {}, 'object': []}
            sample = request
            for key in path: sample = sample[key]
            if row.get('type') in invalid and not matches_type(sample, row['type']):
                gaps.append({'featureId': ident, 'title': feature.get('label', ident) + ' · ' + name,
                             'reasons': ['参数表类型与成功请求示例不一致，未推断类型或边界异常']})
                continue
            if row.get('type') in invalid:
                add(feature, 'negative', _change(request, path, invalid[row['type']]), f'{name} 类型错误',
                    requirements=['从协议确认字段类型错误的预期结果码'], path=path, source=row.get('source'), fingerprint=fingerprint)
            desc = row.get('description', '')
            bounds = re.search(r'范围\s*([\[(])\s*(-?\d+)\s*[,，]\s*(-?\d+)\s*([\])])', desc)
            if bounds and row.get('type') == 'integer' and not re.search(r'时|不返回|仅|如果', desc):
                low = int(bounds[2]) + (bounds[1] == '(')
                high = int(bounds[3]) - (bounds[4] == ')')
                if low <= high:
                    for value, label in ((low, '下边界'), (high, '上边界'), (low - 1, '低于下界'), (high + 1, '超过上界')):
                        success = base.get('expectedResponse')
                        valid = low <= value <= high and isinstance(success, dict) and success.get('code') is not None
                        add(feature, 'boundary', _change(request, path, value), f'{name} {label}（{value}）',
                            response={'code': success['code']} if valid else None, status='success' if valid else 'unknown',
                            requirements=[] if valid else ['核对边界场景的预期回复及数据条件'], path=(*path, label), source=row.get('source'), fingerprint=fingerprint)
    complete = []
    for candidate in result:
        reasons = candidate.get('reviewRequirements') or []
        if candidate.get('requiresSpecification') or reasons or candidate.get('expectedStatus') in (None, 'unknown') or candidate.get('request') is None or candidate.get('expectedResponse') is None:
            gaps.append({'featureId': candidate.get('featureId'), 'title': candidate.get('title') or candidate.get('featureId') or '协议示例',
                         'reasons': reasons or ['缺少明确的请求、预期或执行条件']})
        else:
            complete.append(candidate)
    result = complete
    counts = {kind: sum((d.get('generation', {}).get('kind') or 'normal') == kind for d in result)
              for kind in ('normal', 'negative', 'boundary', 'coverage', 'reference')}
    counts['learned'] = sum(bool(d.get('generation', {}).get('reviewedSource')) for d in result)
    return result, {**counts, 'coverageGaps': gaps, 'features': len(features), 'coveredFeatures': len({d.get('featureId') for d in result if d.get('featureId')}),
                    'total': len(result), 'needsSpecification': sum(bool(d.get('requiresSpecification')) for d in result)}
