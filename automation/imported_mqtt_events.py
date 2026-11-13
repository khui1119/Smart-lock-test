"""Published MQTT event contracts: receive, validate, and optionally acknowledge."""
from copy import deepcopy
import json
import hashlib
import re
import time

from automation.protocol_catalog import _matches
from automation.protocol_schema_evidence import example_schema, documented_envelope
from automation.protocol_success_responses import response_outcome


def event_definition(protocol, feature):
    meta = protocol.get('metadata', {})
    samples = feature.get('documentExamples', {})
    request = next((documented_envelope(s) for s in samples.get('request', []) if documented_envelope(s)), {})
    schema = deepcopy(example_schema(meta, {'featureId': feature['id']}, 'request')) if meta.get('requestSchema') else {'type': 'object'}
    # Field tables describe the payload; sample values (times, IDs, records) are not assertions.
    properties = schema.setdefault('properties', {})
    for row in meta.get('mqttDetails', {}).get('requestParameters', []):
        if row.get('scope') != feature['id'] or row.get('name') == 'data':
            continue
        path = row.get('name', '').removeprefix('data.').split('.')
        if not all(re.fullmatch(r'[A-Za-z_]\w*', part) for part in path):
            continue
        node = properties.setdefault('data', {'type': 'object', 'properties': {}})
        if node.get('type') == 'array':
            node = node.setdefault('items', {'type': 'object', 'properties': {}})
        if node.get('type') not in (None, 'object'):
            continue
        for part in path[:-1]:
            node = node.setdefault('properties', {}).setdefault(part, {'type': 'object', 'properties': {}})
        rule = {'type': row['type']} if row.get('type') in ('string', 'integer', 'number', 'boolean', 'array', 'object') else {}
        node.setdefault('properties', {})[path[-1]] = rule
        if row.get('required') is True and not re.search(r'时|如果|当|条件', row.get('description', '')):
            node.setdefault('required', []).append(path[-1])
    replies = [s['value'] for s in samples.get('response', []) if isinstance(s.get('value'), dict)
               and response_outcome(s['value'], feature.get('resultCodes', []))[0] == 'success']
    reply = deepcopy(replies[0]) if replies else {}
    for field in ('uuid', 'serialNo', 'time'):
        if field in reply:
            marker = 'time_ms' if field == 'time' and str(reply[field]).isdigit() and len(str(reply[field])) == 13 else field
            reply[field] = '{{' + marker + '}}'
    return request, reply, {'schema': schema, 'command': request.get('cmd'), 'ackRequired': feature.get('ackRequired')}


def event_issue(draft):
    contract = draft.get('eventContract')
    if not isinstance(contract, dict) or not isinstance(contract.get('schema'), dict) or not draft.get('requestTopic'):
        return '缺少上报 Topic 或字段校验规则'
    return ''


def event_verdict(draft, payload):
    errors = _matches(payload, draft['eventContract']['schema'], '上报')
    return {'passed': not errors, 'resultCategory': 'verification-mismatch' if errors else 'passed',
            'message': '；'.join(errors[:8]) if errors else '上报字段符合协议', 'mismatches': errors[:8]}


def topic_for_device(template, uuid):
    topic = str(template or '')
    for marker in ('{{uuid}}', '{#uuid}', '{#device_sn}', '{uuid}'):
        topic = topic.replace(marker, uuid)
    if not topic or any(c in topic for c in '+#\x00{}'):
        raise ValueError('上报 Topic 缺失、包含通配符或未解析变量')
    return topic


def prepare_events(request, document, drafts, profiles):
    from automation.imported_mqtt_execution import resolve_case
    uuid = str(request.get('uuid') or '').strip()
    if not uuid or any(c in uuid for c in '/+#\x00{}'):
        raise ValueError('请填写有效的当前设备 UUID')
    ids = request.get('eventCaseIds')
    if not isinstance(ids, list) or not ids or len(ids) > 100 or any(not isinstance(i, str) for i in ids):
        raise ValueError('请选择需要监听的上报用例')
    result = []
    for case_id in dict.fromkeys(ids):
        draft = resolve_case({**request, 'caseId': case_id}, document, drafts, profiles, event=True)
        draft['listenTopic'] = topic_for_device(draft['requestTopic'], uuid)
        if request.get('replyToEvents') is True and draft['eventContract'].get('ackRequired') is not False:
            reply = draft.get('expectedResponse')
            if draft['eventContract'].get('ackRequired') is not True or not isinstance(reply, dict) or reply.get('code') is None:
                raise ValueError(draft['title'] + '：尚无明确的平台回复，请先仅监听或完善用例')
            if reply.get('sign'):
                raise ValueError(draft['title'] + '：回复需要动态签名，不能发送文档固定签名')
            draft['ackTopic'] = topic_for_device(draft.get('responseTopic'), uuid)
        result.append(draft)
    for index, draft in enumerate(result):
        if any(other['listenTopic'] == draft['listenTopic'] and
               (not other['eventContract'].get('command') or not draft['eventContract'].get('command')
                or other['eventContract']['command'] == draft['eventContract']['command']) for other in result[:index]):
            raise ValueError('所选上报用例无法通过 Topic 和指令区分，请分别监听')
    return result


def handle_event(message, drafts, uuid, reply_enabled, publish, seen):
    """Never ACK retained, unrelated-device or invalid events; never invent a reply."""
    payload = message.get('payload')
    if not isinstance(payload, dict) or payload.get('uuid') != uuid or message.get('retained'):
        return None
    matches = [d for d in drafts if d['listenTopic'] == message.get('topic')
               and (not d['eventContract'].get('command') or d['eventContract']['command'] == payload.get('cmd'))]
    if len(matches) != 1:
        return None
    draft = matches[0]
    key = (draft['caseId'], hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest())
    if key in seen:
        return None
    seen.add(key)
    if len(seen) > 1000:
        seen.pop()
    verdict = event_verdict(draft, payload)
    record = {**message, 'caseId': draft['caseId'], 'eventVerdict': verdict, 'ack': None}
    if not verdict['passed']:
        return record
    if draft['eventContract'].get('ackRequired') is False:
        verdict['message'] += '；协议无需回复'
    elif not reply_enabled:
        verdict['message'] += '；本次仅校验上报，未发送平台回复'
    else:
        try:
            reply = deepcopy(draft['expectedResponse'])
            for field in ('uuid', 'serialNo', 'time'):
                if field in reply:
                    if field == 'serialNo' and not payload.get(field):
                        raise ValueError('缺少上报流水号，不能关联回复')
                    reply[field] = int(time.time() * (1000 if reply[field] == '{{time_ms}}' else 1)) if field == 'time' else payload[field]
            if '{{' in json.dumps(reply):
                raise ValueError('平台回复仍有未填写的运行时参数')
            result = publish(draft['ackTopic'], json.dumps(reply, ensure_ascii=False), qos=0, retain=False)
            if getattr(result, 'rc', 0) != 0:
                raise ValueError('平台回复发送失败')
            record['ack'] = {'topic': draft['ackTopic'], 'payload': reply}
            verdict['message'] += '；已发送协议回复'
        except Exception as exc:
            verdict.update(passed=False, resultCategory='reply-failed', message=str(exc))
    return record
