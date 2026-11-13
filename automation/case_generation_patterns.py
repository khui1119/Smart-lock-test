"""Evidence-based case expansion; never invent a failure code or enable execution."""
from copy import deepcopy
import hashlib
import json
import re
from automation.protocol_success_responses import response_outcome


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


def expand_case_drafts(protocol, drafts, reviewed=(), builtin_presets=None, *, resolve_codes=True, complete_only=False):
    """Add coverage and mutation drafts; learn only reviewed, unchanged-contract rules."""
    result = deepcopy(drafts)
    gaps = []
    meta = protocol.get('metadata', {})
    features = meta.get('features', [])
    if not features:
        return result, {}
    details = meta.get('mqttDetails', {})
    parameters = details.get('requestParameters', [])
    used = {item['caseId'] for item in result}
    counts = {'normal': len(result), 'negative': 0, 'boundary': 0, 'coverage': 0, 'reference': 0, 'learned': 0}
    for draft in result:
        feature = next((f for f in features if f.get('id') == draft.get('featureId')), {})
        if draft.get('expectedStatus') == 'unknown' and draft.get('request') is not None:
            outcome, _ = response_outcome(draft.get('expectedResponse'), feature.get('resultCodes', []))
            if outcome:
                draft['expectedStatus'] = outcome
        if resolve_codes and draft.get('title') == feature.get('label') and draft.get('expectedStatus') == 'success':
            request = draft.get('request')
            command = request.get('data', {}) if isinstance(request, dict) else {}
            command = command.get('command') if isinstance(command, dict) else None
            draft['title'] += ' · 正常成功' + (f' · command={command}' if command is not None else '')
    if builtin_presets is None:
        from automation.cases import COMMAND_PRESETS
        builtin_presets = COMMAND_PRESETS if protocol['transport'] == 'mqtt' else {}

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
        if resolve_codes and (kind == 'negative' or kind == 'boundary' and any(label in suffix for label in ('低于下界', '超过上界'))):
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
                counts['learned'] += 1
        result.append(candidate)
        counts[kind] += 1

    for feature in features:
        ident = feature['id']
        related = [d for d in result if d.get('featureId') == ident]
        own_rows = [r for r in parameters if r.get('scope') == ident]
        fingerprint = _digest({'id': ident, 'parameters': [{k: v for k, v in r.items() if k != 'source'} for r in own_rows],
            'codes': [{k: v for k, v in r.items() if k != 'source'} for r in feature.get('resultCodes', [])],
            'kind': feature.get('interfaceType')})
        if feature.get('interfaceType') == '主动上报':
            samples = feature.get('documentExamples', {}).get('request', [])
            add(feature, 'coverage', None, '主动上报与平台回复核对',
                response=next((r.get('value') for r in samples if r.get('value')), None),
                requirements=['补充触发上报的前置条件及监听步骤；不把设备上报当成下发指令'])
            continue
        if not related:
            for i, op in enumerate(feature.get('operationVariants') or [{}], 1):
                add(feature, 'coverage', op.get('request'), f'未覆盖操作 {i}', response=op.get('expectedResponse'),
                    requirements=['补充或核对完整请求、预期结果及操作前置条件'])
        is_config = bool(re.search(r'配置.*(修改|设置)|set.*config', feature.get('label', '') + ident, re.I))
        base = next((d for d in related if isinstance(d.get('request'), dict) and d.get('expectedStatus') in ('success', 'OK')), None)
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
            for name, row in rows.items():
                if row.get('writable') is False:
                    continue
                path = tuple(name.split('.'))
                value = row.get('default', samples.get(name))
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
                requirements.extend(row.get('notes', []))
                group_rows = [r for r in rows.values() if r['path'].split('.')[0] == path[0]]
                dependencies = [r.get('description', '') for r in group_rows if re.search(r'必须传入|不可为空|必须同时|配合', r.get('description', ''))]
                if dependencies:
                    requirements.append('配套参数需补齐：' + '；'.join(dict.fromkeys(dependencies)))
                nested = deepcopy(value)
                for key in reversed(path):
                    nested = {key: nested}
                response = base.get('expectedResponse')
                # Envelope IDs and returned data from the all-fields example are not field expectations.
                expected = {'code': response['code']} if base.get('expectedStatus') in ('success', 'OK') and isinstance(response, dict) and 'code' in response else None
                if expected is None:
                    requirements.append('补充配置修改成功的预期回复')
                add(feature, 'coverage', {**request, 'data': nested}, '配置字段 ' + name,
                    response=expected, status='success' if expected else 'unknown', requirements=requirements,
                    path=('data', *path), source=row.get('source'), fingerprint=_digest([fingerprint, row]))
        elif isinstance(data, dict) and len(data) > 1:
            for name, value in data.items():
                add(feature, 'coverage', {**request, 'data': {name: deepcopy(value)}}, f'单独设置 {name}',
                    requirements=['确认该字段允许单独发送，并填写对应预期回复'], path=('data', name), fingerprint=fingerprint)
        elif isinstance(data, list) and len(data) > 1 and all(isinstance(v, str) for v in data):
            for value in data:
                add(feature, 'coverage', {**request, 'data': [value]}, f'单独查询 {value}',
                    requirements=['填写该查询项的预期回复'], path=('data', value), fingerprint=fingerprint)
        for row in own_rows:
            name = row.get('name', '').removeprefix('data.')
            paths = list(_paths(request.get('data'), name, ('data',))) if name != 'data' else [('data',)] if 'data' in request else []
            # Ambiguous nested field names are not silently matched to the wrong object.
            if len(paths) != 1:
                continue
            path = paths[0]
            if complete_only:
                from automation.protocol_parameter_values import declared_values
                values = declared_values(row)
                success = base.get('expectedResponse')
                if isinstance(success, dict) and success.get('code') is not None:
                    for value in values:
                        if _change(request, path, value) == request:
                            continue
                        add(feature, 'normal', _change(request, path, value),
                            f'{name} 正常取值 {json.dumps(value, ensure_ascii=False)}',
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
            from automation.protocol_parameter_values import matches_type
            if complete_only and row.get('type') in invalid and not matches_type(sample, row['type']):
                gaps.append({'featureId': ident, 'title': feature.get('label', ident) + ' · ' + name,
                             'reasons': ['参数表类型与成功请求示例不一致，未推断类型或边界异常']})
                continue
            if row.get('type') in invalid and (not complete_only or matches_type(sample, row['type'])):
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
                        valid = complete_only and low <= value <= high and isinstance(success, dict) and success.get('code') is not None
                        add(feature, 'boundary', _change(request, path, value), f'{name} {label}（{value}）',
                            response={'code': success['code']} if valid else None, status='success' if valid else 'unknown',
                            requirements=[] if valid else ['核对边界场景的预期回复及数据条件'], path=(*path, label), source=row.get('source'), fingerprint=fingerprint)
            elif row.get('type') == 'integer' and not complete_only:
                for value in (-1, 0, 1):
                    add(feature, 'boundary', _change(request, path, value), f'{name} 数值边界候选（{value}）',
                        requirements=['文档未提取到明确范围，请确认该值是否合法及预期码'], path=(*path, value), source=row.get('source'), fingerprint=fingerprint)
        # Borrow test intent only; vendor-specific literal requests/codes never cross protocols.
        references = [(key, value) for key, value in builtin_presets.items() if value.get('cmd') == ident and value.get('allowInvalid')]
        if references:
            add(feature, 'reference', deepcopy(request), '参考已有异常用例完善测试条件',
                requirements=['参考已有异常场景，为当前协议填写实际异常输入和预期码'],
                source='已有用例：' + '、'.join(key for key, _ in references[:8]))
    for old in reviewed:
        if (old.get('caseType') != 'workflow' or old.get('review', {}).get('status') != 'confirmed'
                or old.get('adapterId') != protocol['adapterId'] or old.get('transport') != protocol['transport']
                or old.get('protocolRevisionId') == protocol['revisionId'] or old.get('protocolLinks')
                or any('protocolLink' in step for step in old.get('workflowSteps', []))):
            continue
        clone = deepcopy(old)
        clone.pop('review', None)
        clone.update(caseId=f"draft.case.{_digest([protocol['revisionId'], old['caseId']])}.workflow", protocolVersion=protocol['version'],
                     protocolRevisionId=protocol['revisionId'], sourceReference=protocol['sourceReference'],
                     title=old['title'] + ' · 历史流程参考', requiresSpecification=True,
                     reviewRequirements=['核对新版本每步请求、Topic、关联变量及回查/清理条件'],
                     generation={'kind': 'reference', 'source': old['caseId']})
        result.append(clone)
        counts['reference'] += 1
    if complete_only:
        complete = []
        for candidate in result:
            reasons = candidate.get('reviewRequirements') or []
            if candidate.get('requiresSpecification') or reasons or candidate.get('expectedStatus') in (None, 'unknown') or candidate.get('request') is None or candidate.get('expectedResponse') is None:
                gaps.append({'featureId': candidate.get('featureId'), 'title': candidate['title'],
                             'reasons': reasons or ['缺少明确的请求、预期或执行条件']})
            else:
                complete.append(candidate)
        result = complete
        counts = {kind: sum((d.get('generation', {}).get('kind') or 'normal') == kind for d in result)
                  for kind in ('normal', 'negative', 'boundary', 'coverage', 'reference')}
        counts['learned'] = sum(bool(d.get('generation', {}).get('reviewedSource')) for d in result)
    return result, {**counts, 'coverageGaps': gaps, 'features': len(features), 'coveredFeatures': len({d.get('featureId') for d in result if d.get('featureId')}),
                    'total': len(result), 'needsSpecification': sum(bool(d.get('requiresSpecification')) for d in result)}
