"""Execute server-owned reviewed MQTT cases, with exact topic and envelope correlation."""
from copy import deepcopy
import re
import base64

import mqtt_protocol
from automation.case_result_codes import matches_code
from automation.case_runtime_fields import resolve_runtime_request
from automation.catalog_recycle import require_active
from automation.generated_case_draft_service import _validate_review


def resolve_case(request, protocol_document, drafts_document, profiles):
    model_id = str(request.get('modelId') or '')
    resolution = profiles.resolve_model(model_id)
    if resolution.blocked or resolution.profile is None:
        raise ValueError('请选择已发布型号')
    if resolution.profile.protocol_types is not None and 'mqtt' not in resolution.profile.protocol_types:
        raise ValueError('当前型号未关联 MQTT')
    draft = next((d for d in drafts_document.get('drafts', [])
                  if d.get('caseId') == request.get('caseId') and d.get('modelId') == model_id), None)
    if not draft or draft.get('transport') != 'mqtt' or draft.get('review', {}).get('status') != 'confirmed':
        raise ValueError('用例不存在、型号不匹配或尚未审核；未发送')
    require_active(protocol_document, model_id, 'case', 'mqtt', draft['caseId'])
    if draft.get('featureId'):
        require_active(protocol_document, model_id, 'feature', 'mqtt', draft['featureId'])
    _validate_review(draft, protocol_document)
    if draft.get('protocolLink') or draft.get('protocolLinks') or draft.get('reviewRequired'):
        raise ValueError('关联协议流程需要专用执行器或重新审核')
    if draft.get('caseType') != 'single' or not isinstance(draft.get('request'), dict):
        raise ValueError('当前导入协议执行器支持单条 MQTT 请求；流程和主动上报须配置专用执行步骤')
    binding = next(b for b in protocol_document['catalog']['bindings'] if b['modelId'] == model_id
                   and b['reference'].get('transport') == 'mqtt')
    if binding.get('supportedFeatures', {}).get(draft.get('featureId')) == 'unsupported':
        raise ValueError('当前型号不支持此协议功能')
    published = next(p for p in protocol_document['catalog']['published'] if p['revisionId'] == draft['protocolRevisionId'])
    feature = next((f for f in published.get('metadata', {}).get('features', []) if f.get('id') == draft.get('featureId')), {})
    if feature.get('interfaceType') == '主动上报':
        raise ValueError('主动上报不可作为下发指令执行')
    return deepcopy(draft)


def prepare_case(request, protocol_document, drafts_document, profiles):
    draft = resolve_case(request, protocol_document, drafts_document, profiles)
    device_uuid = str(request.get('uuid') or '').strip()
    if not device_uuid or any(char in device_uuid for char in '/+#\x00{}'):
        raise ValueError('请填写有效的当前设备 UUID')
    payload = resolve_runtime_request(draft['request'], {'uuid': device_uuid, 'serialNo': mqtt_protocol.serial_no()})
    # The caller cannot inject a request body, topic, expected result or a review record.
    if not payload.get('serialNo') or payload.get('uuid') != device_uuid:
        raise ValueError('请求必须使用当前设备 UUID 和可关联的 serialNo，请修正用例运行时字段')
    if draft['request'].get('serialNo') != '{{serialNo}}' or draft['request'].get('uuid') != '{{uuid}}':
        raise ValueError('请求必须使用动态流水号和当前设备 UUID')
    payload = materialize_images(payload, request.get('testImages') or {}, draft.get('expectedStatus') == 'failure')
    if payload.get('sign'):
        raise ValueError('此用例需要签名；请先配置可验证的动态签名规则，不能发送文档中的固定签名')
    def topic(value):
        value = str(value or '')
        for marker in ('{{uuid}}', '{#uuid}', '{#device_sn}', '{uuid}'):
            value = value.replace(marker, device_uuid)
        if not value or any(char in value for char in '+#\x00{}'):
            raise ValueError('请求/回复 Topic 缺失、包含通配符或未解析变量')
        return value
    request_topic, response_topic = topic(draft.get('requestTopic')), topic(draft.get('responseTopic'))
    expected = draft.get('expectedResponse')
    if not isinstance(expected, dict) or expected.get('code') is None:
        raise ValueError('执行需要明确的预期 Code')
    return draft, mqtt_protocol.MqttMessage(request_topic, payload), response_topic


def materialize_images(payload, snapshot, allow_invalid=False):
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('images', {}), dict):
        raise ValueError('测试图片参数无效')
    images = snapshot.get('images', {})
    names, index = list(images), 0

    def pick(name=None):
        nonlocal index
        if not name and snapshot.get('mode') == 'sequence':
            if index >= len(names):
                raise ValueError('本条请求需要更多测试图片')
            name = names[index]
            index += 1
        name = name or snapshot.get('defaultName')
        value = images.get(name)
        if not isinstance(value, str) or len(value) > 14 * 1024 * 1024:
            raise ValueError('请上传本用例需要的测试图片（单张最多 10 MB）')
        try:
            raw = base64.b64decode(value, validate=True)
        except ValueError as exc:
            raise ValueError('测试图片 Base64 无效') from exc
        if not raw or len(raw) > 10 * 1024 * 1024 or not (raw.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')) or raw[:4] == b'RIFF' and raw[8:12] == b'WEBP'):
            raise ValueError('测试图片必须是 JPG、PNG 或 WebP')
        return value

    def visit(value, key='', parent=None):
        marker = re.fullmatch(r'\{\{base64(?::([^{}]+))?\}\}', value) if isinstance(value, str) else None
        if marker:
            return pick(marker[1])
        image_field = 'base64' in key.lower() and 'feature' not in key.lower()
        face = key == 'code' and isinstance(parent, dict) and str(parent.get('type')) == '300' and str((parent.get('extra') or {}).get('faceType')) == '0'
        if not allow_invalid and (image_field or face) and (value is None or isinstance(value, str)):
            if snapshot.get('defaultName') or snapshot.get('mode') == 'sequence' or not value or not re.fullmatch(r'[A-Za-z0-9+/]+={0,2}', value):
                return pick()
        if isinstance(value, dict):
            return {name: visit(child, name, value) for name, child in value.items()}
        if isinstance(value, list):
            return [visit(child, key, parent) for child in value]
        if isinstance(value, str) and re.search(r'\{\{[^{}]+\}\}', value):
            raise ValueError('请求仍有未填入的运行时参数：' + key)
        return value

    return visit(payload)


def judge_reply(draft, message, result):
    reply = result.get('primaryReply')
    payload = reply.get('payload') if isinstance(reply, dict) else None
    if not isinstance(payload, dict):
        return {'passed': False, 'resultCategory': 'no-reply', 'code': '', 'message': '未收到与本次请求关联的回复'}
    expected = deepcopy(draft['expectedResponse'])
    for name in ('uuid', 'serialNo'):
        if expected.get(name) == '{{' + name + '}}':
            expected[name] = message.payload.get(name)
    def subset(wanted, actual):
        if isinstance(wanted, dict):
            return isinstance(actual, dict) and all(key in actual and subset(value, actual[key]) for key, value in wanted.items())
        if isinstance(wanted, list):
            return isinstance(actual, list) and len(wanted) == len(actual) and all(subset(a, b) for a, b in zip(wanted, actual))
        if isinstance(wanted, bool) or isinstance(actual, bool):
            return type(wanted) is type(actual) and wanted == actual
        return wanted == actual
    code = expected.pop('code')
    passed = matches_code(code, payload.get('code'), draft.get('generation', {}).get('expectedCodeMatch')) and subset(expected, payload)
    return {'passed': passed, 'resultCategory': 'passed' if passed else 'verification-mismatch',
            'code': payload.get('code'), 'message': '回复符合已审核预期' if passed else '回复 Code 或数据不符合已审核预期'}


def run_case(request, protocol_document, drafts_document, profiles, execute):
    draft, message, reply_topic = prepare_case(request, protocol_document, drafts_document, profiles)
    clean = {key: request[key] for key in ('broker', 'timeout', 'mqttSessionId', 'uuid') if key in request}
    clean['direction'] = 'command'
    result = execute(clean, message, reply_topic)
    result['generatedVerdict'] = judge_reply(draft, message, result)
    result['protocolRevision'] = {'revisionId': draft['protocolRevisionId'], 'version': draft['protocolVersion'], 'caseId': draft['caseId']}
    return result
