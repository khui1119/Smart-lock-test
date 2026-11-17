"""Read back imported mutations using reviewed queries from the same protocol version."""
from copy import deepcopy
import re


def operation(feature):
    command = str(feature.get('command') or feature.get('id') or '')
    match = re.fullmatch(r'(get|query|read|set|insert|add|create|modify|update|del|delete|clear)([A-Z].*)', command)
    if match:
        return match[1], match[2]
    if re.search(r'查询|读取', feature.get('label', '')) or command in ('read', 'query', 'get'):
        return 'read', ''
    return '', ''


def closure_plan(draft, document, drafts):
    """No guessed command, topic, result code, or unreviewed query is executable."""
    manual = {'kind': 'manual', 'summary': '仅校验应答；功能效果待人工验证'}
    if draft.get('caseType') != 'single' or not isinstance(draft.get('request'), dict):
        return manual
    protocol = next((p for p in document.get('catalog', {}).get('published', [])
                     if p.get('revisionId') == draft.get('protocolRevisionId')), {})
    features = {f['id']: f for f in protocol.get('metadata', {}).get('features', [])}
    feature = features.get(draft.get('featureId'), {})
    action, resource = operation(feature)
    request_command = draft.get('request', {}).get('cmd')
    if request_command and request_command != (feature.get('command') or feature.get('id')):
        return manual
    if draft.get('direction') == 'event':
        return {'kind': 'event', 'summary': '校验实际上报字段'}
    if action in ('get', 'query', 'read'):
        return {'kind': 'read', 'resource': resource, 'summary': '校验查询应答及已声明的数据断言'}
    if not resource or action not in ('set', 'insert', 'add', 'create', 'modify', 'update', 'del', 'delete', 'clear'):
        return manual
    queries = [d for d in drafts.get('drafts', []) if isinstance(d.get('request'), dict) and d.get('caseType') == 'single'
               and d.get('modelId') == draft.get('modelId')
               and d.get('protocolRevisionId') == draft.get('protocolRevisionId')
               and d.get('expectedStatus') in ('success', 'OK') and d.get('review', {}).get('status') == 'confirmed'
               and operation(features.get(d.get('featureId'), {})) in [('get', resource), ('query', resource), ('read', resource)]]
    queries = [q for q in queries if any(
        example.get('featureId') == q.get('featureId')
        and example.get('requestTopic') == q.get('requestTopic')
        and example.get('responseTopic') == q.get('responseTopic')
        and isinstance(example.get('request'), dict)
        and example['request'].get('cmd') == q.get('request', {}).get('cmd')
        and {k: v for k, v in example['request'].items() if k not in ('data', 'uuid', 'serialNo', 'time')}
        == {k: v for k, v in q['request'].items() if k not in ('data', 'uuid', 'serialNo', 'time')}
        for example in protocol.get('examples', []))]
    if not queries:
        return {**manual, 'summary': '缺少同版本已审核查询用例；功能效果待人工验证'}
    data = draft.get('request', {}).get('data')
    negative = draft.get('expectedStatus') == 'failure'
    if resource.lower() == 'config':
        def has_value(value):
            return any(has_value(child) for child in value.values()) if isinstance(value, dict) else True
        if not isinstance(data, dict) or not data or not negative and not has_value(data):
            return {**manual, 'summary': '无法确定需回查的配置字段；功能效果待人工验证'}
        selected = []
        for group in data:
            query = next((q for q in queries if q.get('request', {}).get('data') == group), None)
            query = query or next((q for q in queries if q.get('request', {}).get('data') == ''), None)
            if not query:
                return {**manual, 'summary': '缺少对应配置分组的已审核查询；功能效果待人工验证'}
            if query['caseId'] not in selected:
                selected.append(query['caseId'])
        return {'kind': 'config', 'queries': selected, 'negative': negative,
                'summary': '查询原值 → 修改 → 回查' + ('确认原值未变' if negative else '逐字段比较')}
    # Entity identity must occur in the query definition and returned records.
    identity = resource[0].lower() + resource[1:] + 'Id'
    for query in queries:
        sample = query.get('responseExample') or query.get('expectedResponse') or {}
        if not isinstance(sample.get('data'), dict):
            continue
        content = sample['data'].get('content')
        if not isinstance(content, list) or not content or not isinstance(content[0], dict) or identity not in content[0]:
            continue
        params = [p for p in protocol.get('metadata', {}).get('mqttDetails', {}).get('requestParameters', [])
                  if p.get('scope') == query.get('featureId')]
        names = {p.get('name') for p in params}
        if identity not in names or any(p.get('required') is True and p.get('name') not in {identity, 'page', 'size'} for p in params):
            continue
        query_data = query.get('request', {}).get('data')
        if not isinstance(query_data, dict) or not all(type(query_data.get(k)) is int for k in ('page', 'size')):
            continue
        if action in ('del', 'delete') and isinstance(data, dict) and identity + 's' in data:
            data = data[identity + 's']
        records = data if isinstance(data, list) else [data]
        ids = [row.get(identity) if isinstance(row, dict) else row for row in records]
        if action == 'clear' or not ids or len(ids) > 20 or any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
            continue
        return {'kind': 'entity', 'queries': [query['caseId']], 'identity': identity,
                'ids': ids, 'action': action, 'negative': negative,
                'summary': '按对象 ID 查询原状态 → 执行 → 回查' + ('确认未改变' if negative else '确认对象及字段')}
    return {**manual, 'summary': '缺少明确的对象标识或查询结构；功能效果待人工验证'}


def closure_preview(draft, document, drafts):
    """Show each send/reply exchange in the executor's saved closure plan."""
    plan = closure_plan(draft, document, drafts)
    queries = [row for case_id in plan.get('queries', []) for row in drafts.get('drafts', [])
               if row.get('caseId') == case_id and row.get('modelId') == draft.get('modelId')]
    config = draft.get('configurationTest') or {}
    steps = []
    notes = ['返回内容为预期模板；标注“运行时”的值在执行时确定。',
             '流水号、设备 UUID 和时间使用当前执行参数。']

    def exchange(title, row, description='', *, data=None, expected_data=None, condition='', main=False):
        request = deepcopy(row.get('request'))
        response = deepcopy(row.get('expectedResponse'))
        if data is not None and isinstance(request, dict):
            request['data'] = deepcopy(data)
        if expected_data is not None and isinstance(response, dict):
            response['data'] = deepcopy(expected_data)
        steps.append({'title': title, 'description': description, 'condition': condition, 'isMain': main,
                      'requestTopic': row.get('requestTopic', ''), 'responseTopic': row.get('responseTopic', ''),
                      'request': request, 'expectedResponse': response})

    def original_values(value, path='data'):
        if isinstance(value, dict) and value:
            return {key: original_values(child, path + '.' + key) for key, child in value.items()}
        return f'运行时读取的原值（{path}）'

    target = draft.get('request', {}).get('data')
    original = original_values(target)

    def query_exchanges(title, expected, description, condition=''):
        for query in queries:
            query = {**query, 'expectedResponse': {'code': query['expectedResponse']['code']}}
            if plan['kind'] == 'config':
                group = query.get('request', {}).get('data')
                fields = {group: expected[group]} if isinstance(expected, dict) and group in expected else expected
                exchange(title, query, description, expected_data=fields, condition=condition)
            else:
                for identity in plan['ids']:
                    data = {key: query['request']['data'][key] for key in ('page', 'size')}
                    data[plan['identity']] = identity
                    records = [expected] if isinstance(expected, dict) else expected
                    response_data = {'content': '运行时读取的目标对象列表', 'total': '运行时读取的目标对象总数'}
                    if isinstance(records, list):
                        content = [row for row in records if isinstance(row, dict) and row.get(plan['identity']) == identity]
                        response_data = {'content': content, 'total': len(content)}
                    exchange(title, query, description, data=data, expected_data=response_data, condition=condition)

    if draft.get('configurationTest') and plan['kind'] != 'config':
        notes.append('缺少可用的配置查询闭环，执行器会阻止发送修改请求。')
        return {'kind': plan['kind'], 'summary': plan['summary'], 'steps': [], 'notes': notes}
    if plan['kind'] in ('config', 'entity'):
        query_exchanges('查询原状态', original, '保存实际返回的原状态；查询失败时停止。')
    if plan['kind'] == 'config' and not plan['negative'] and len(config.get('values', [])) >= 2 and config.get('path'):
        value = target
        try:
            for key in config['path']:
                value = value[key]
            alternatives = [item for item in config['values'] if item != value]
            if value not in config['values'] or not alternatives:
                raise ValueError
            alternate = deepcopy(alternatives[0])
            for key in reversed(config['path']):
                alternate = {key: alternate}
            condition = '仅当设备原值已等于本条目标值时执行'
            exchange('准备不同的配置值', draft, data=alternate, condition=condition)
            query_exchanges('回查准备值', alternate, '核对准备值已生效。', condition)
        except (KeyError, TypeError, ValueError):
            notes.append('配置字段或目标值与声明范围不一致，执行前需核对用例。')
    exchange('接收设备上报' if plan['kind'] == 'event' else '执行本条请求', draft,
             '按本条用例的预期结果校验回复。', main=True)
    if plan['kind'] == 'config':
        query_exchanges('回查配置', original if plan['negative'] else target,
                        '异常请求后，目标字段应与原值一致。' if plan['negative'] else '逐字段核对配置与本次目标值一致。')
        if not plan['negative'] and config.get('restore'):
            exchange('恢复原配置', draft, '发送开始时读取的原值。', data=original)
            query_exchanges('回查恢复结果', original, '核对原配置已恢复；失败时停止后续测试。')
        elif not plan['negative']:
            notes.append('此用例执行后保留修改值。')
    elif plan['kind'] == 'entity':
        expected = target
        if plan['negative']:
            expected = original
        elif plan['action'] in ('del', 'delete', 'clear'):
            expected = []
        query_exchanges('回查对象', expected,
                        '按目标 ID 核对原状态未改变。' if plan['negative'] else '按目标 ID 核对对象及字段；删除后应查询不到目标。')
        notes.append('对象查询按目标 ID 和实际总数分页，最多查询 20 页。')
    if config.get('runtimeNetwork'):
        notes.append('静态网络参数每次执行时从测试电脑读取；恢复报文按原 DHCP/静态模式确定。')
    if config.get('reconnect'):
        notes.append('配置影响连接时等待通信恢复，再回查配置。')
    return {'kind': plan['kind'], 'summary': plan['summary'], 'steps': steps, 'notes': notes}


def subset_errors(expected, actual, path='data'):
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [path + '：预期对象']
        return [error for key, value in expected.items() for error in
                ([path + '.' + key + '：缺少字段'] if key not in actual else subset_errors(value, actual[key], path + '.' + key))]
    if expected != actual or (isinstance(expected, bool) != isinstance(actual, bool)):
        return [path + '：回查值与预期不符']
    return []


def select_values(template, data):
    if isinstance(template, dict):
        if not isinstance(data, dict) or any(key not in data for key in template):
            raise ValueError('原配置缺少待修改字段，无法建立回查基线')
        if not template:
            return deepcopy(data)
        return {key: select_values(value, data[key]) for key, value in template.items()}
    return deepcopy(data)


def verify_state(plan, request_data, before, after):
    if plan['kind'] == 'config':
        expected = select_values(request_data, before) if plan['negative'] else request_data
        return subset_errors(expected, after)
    identity = plan['identity']
    old = {row[identity]: row for row in before}
    new = {row[identity]: row for row in after}
    if plan['negative']:
        return [] if old == new else ['对象状态：异常请求执行前后不一致']
    if plan['action'] in ('del', 'delete', 'clear'):
        return ['对象状态：删除后仍能查询到目标对象'] if new else []
    rows = request_data if isinstance(request_data, list) else [request_data]
    return [error for row in rows for error in subset_errors(row, new.get(row[identity]), '对象')]
