"""Execute server-owned reviewed MQTT cases, with exact topic and envelope correlation."""
from copy import deepcopy
import re
import base64
import time

import mqtt_protocol
from automation.case_runtime_fields import resolve_runtime_request
from automation.catalog_recycle import require_active


def execution_issue(draft):
    """One eligibility rule for catalog display and actual imported execution."""
    if draft.get('protocolLink') or draft.get('protocolLinks') or draft.get('reviewRequired'):
        return '关联流程需要专用执行器或重新审核'
    if draft.get('transport') != 'mqtt' or draft.get('caseType') != 'single' or not isinstance(draft.get('request'), dict):
        return '此用例需要流程、监听或 BLE 专用执行器'
    if draft.get('review', {}).get('status') != 'confirmed':
        return '请先在用例管理审核此用例'
    if draft.get('requiresSpecification') or draft.get('reviewRequirements'):
        return '请求、预期或执行条件尚未完整'
    if draft.get('direction') == 'event':
        from automation.imported_mqtt_events import event_issue
        return event_issue(draft)
    if not isinstance(draft.get('expectedResponse'), dict) or draft['expectedResponse'].get('code') is None or not draft.get('requestTopic') or not draft.get('responseTopic'):
        return '缺少预期 Code 或 Topic'
    if draft['request'].get('serialNo') != '{{serialNo}}' or draft['request'].get('uuid') != '{{uuid}}':
        return '请使用当前设备 UUID 和动态流水号'
    if draft['request'].get('sign'):
        return '此用例需要动态签名规则'
    return ''


def resolve_case(request, protocol_document, drafts_document, profiles, *, event=False):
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
    from automation.generated_case_draft_service import _validate_review
    _validate_review(draft, protocol_document)
    if reason := execution_issue(draft):
        raise ValueError(reason)
    binding = next(b for b in protocol_document['catalog']['bindings'] if b['modelId'] == model_id
                   and b['reference'].get('transport') == 'mqtt')
    if binding.get('supportedFeatures', {}).get(draft.get('featureId')) == 'unsupported':
        raise ValueError('当前型号不支持此协议功能')
    published = next(p for p in protocol_document['catalog']['published'] if p['revisionId'] == draft['protocolRevisionId'])
    feature = next((f for f in published.get('metadata', {}).get('features', []) if f.get('id') == draft.get('featureId')), {})
    if (feature.get('interfaceType') == '主动上报') != event or (draft.get('direction') == 'event') != event:
        raise ValueError('主动上报只能监听，下发指令只能通过执行入口发送')
    return deepcopy(draft)


def prepare_case(request, protocol_document, drafts_document, profiles, *, network_provider=None, mqtt_addresses_provider=None):
    draft = resolve_case(request, protocol_document, drafts_document, profiles)
    device_uuid = str(request.get('uuid') or '').strip()
    if not device_uuid or any(char in device_uuid for char in '/+#\x00{}'):
        raise ValueError('请填写有效的当前设备 UUID')
    if request.get('crudRunId'):
        from automation.imported_crud import crud_links, linked_data
        links = crud_links(protocol_document, drafts_document)
        link = links.get((draft['modelId'], draft['caseId']))
        if link:
            creator = resolve_case({**request, 'caseId': link['creator']}, protocol_document, drafts_document, profiles)
            for dependency in link['dependencies']:
                resolve_case({**request, 'caseId': dependency}, protocol_document, drafts_document, profiles)
            data, targets = linked_data(draft, link, creator, request['crudRunId'])
            for parent_id in link.get('parents', []):
                parent = resolve_case({**request, 'caseId': parent_id}, protocol_document, drafts_document, profiles)
                parent_link = links[(draft['modelId'], parent_id)]
                _, parent_rows = linked_data(parent, parent_link, parent, request['crudRunId'])
                from automation.imported_crud import records
                name = parent_link['identity']
                replacements = {old[name]: new[name] for old, new in zip(records(parent['request'].get('data'), name), parent_rows)}
                for row in (data if isinstance(data, list) else [data]):
                    if isinstance(row, dict) and isinstance(row.get(name), str) and row.get(name) in replacements:
                        row[name] = replacements[row[name]]
                for row in targets:
                    if isinstance(row.get(name), str) and row.get(name) in replacements:
                        row[name] = replacements[row[name]]
            draft['request']['data'] = data
            draft['_crud'] = {**link, 'targets': targets}
    payload = resolve_runtime_request(draft['request'], {'uuid': device_uuid, 'serialNo': mqtt_protocol.serial_no()})
    from automation.configuration_runtime import configuration_request
    from automation.imported_case_closure import operation
    published = next(p for p in protocol_document['catalog']['published'] if p['revisionId'] == draft['protocolRevisionId'])
    feature = next((f for f in published.get('metadata', {}).get('features', []) if f['id'] == draft.get('featureId')), {})
    action, resource = operation(feature)
    if resource.lower() == 'config' and action in ('set', 'modify', 'update'):
        payload = configuration_request(payload, draft, request, network_provider, mqtt_addresses_provider)
    # The caller cannot inject a request body, topic, expected result or a review record.
    payload = materialize_images(payload, request.get('testImages') or {}, draft.get('expectedStatus') == 'failure')
    def topic(value):
        value = str(value or '')
        for marker in ('{{uuid}}', '{#uuid}', '{#device_sn}', '{uuid}'):
            value = value.replace(marker, device_uuid)
        if not value or any(char in value for char in '+#\x00{}'):
            raise ValueError('请求/回复 Topic 缺失、包含通配符或未解析变量')
        return value
    request_topic, response_topic = topic(draft.get('requestTopic')), topic(draft.get('responseTopic'))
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
    from automation.case_response_contract import compare_response
    return compare_response(draft, payload, message.payload)


def run_case(request, protocol_document, drafts_document, profiles, execute, *, network_provider=None, mqtt_addresses_provider=None):
    from automation.imported_case_closure import closure_plan, select_values, verify_state, subset_errors
    draft, message, reply_topic = prepare_case(request, protocol_document, drafts_document, profiles,
        network_provider=network_provider, mqtt_addresses_provider=mqtt_addresses_provider)
    clean = {key: request[key] for key in ('broker', 'timeout', 'mqttSessionId', 'uuid') if key in request}
    clean['direction'] = 'command'
    plan = closure_plan(draft, protocol_document, drafts_document)
    preparations, verifications = [], []
    config_test = draft.get('configurationTest') or {}
    if config_test and plan['kind'] != 'config':
        raise ValueError('配置闭环缺少同版本已审核的配置查询用例；未发送修改请求')
    linked = draft.get('_crud')
    if linked and linked['stage'] in (1, 4):
        creator = resolve_case({**request, 'caseId': linked['creator']}, protocol_document, drafts_document, profiles)
        creator['request']['data'] = linked['targets']
        plan = closure_plan(creator, protocol_document, drafts_document)
        if plan['kind'] != 'entity':
            raise ValueError('缺少可按对象 ID 回查的已审核查询，不能执行联动')
        plan['action'] = 'get' if linked['stage'] == 1 else 'clear'
        if linked['stage'] == 1:
            baseline = resolve_case({**request, 'caseId': plan['queries'][0]}, protocol_document, drafts_document, profiles)
            if any(draft.get(key) != baseline.get(key) for key in ('requestTopic', 'responseTopic', 'featureId')) or draft['request'].get('cmd') != baseline['request'].get('cmd'):
                raise ValueError('查询用例与已声明只读接口不一致，不能联动')
            plan['queries'] = [draft['caseId']]
    if linked and plan['kind'] != 'entity':
        raise ValueError('当前接口缺少明确的对象查询结构，不能执行联动')

    def read_state(steps, retry=False):
        state = {} if plan['kind'] == 'config' else []
        for case_id in plan['queries']:
            targets = plan.get('ids', [None])
            for target in targets:
                query_request = {key: value for key, value in request.items() if key != 'crudRunId'}
                query_request['caseId'] = case_id
                query, query_message, query_topic = prepare_case(query_request, protocol_document, drafts_document, profiles)
                # The query's example values are not the expected state after this mutation.
                query['expectedResponse'] = {'code': query['expectedResponse']['code']}
                query_data = query_message.payload.get('data')
                if plan['kind'] == 'entity':
                    query_data = {key: query_data[key] for key in ('page', 'size')}
                    query_data[plan['identity']] = target
                collected = []
                for page_index in range(20):
                    query_message.payload['data'] = deepcopy(query_data)
                    query_message.payload['serialNo'] = mqtt_protocol.serial_no()
                    for attempt in range(12 if retry else 1):
                        query_message.payload['serialNo'] = mqtt_protocol.serial_no()
                        try:
                            answer = execute({**clean, 'timeout': min(float(clean.get('timeout', 5)), 5)} if retry else clean, query_message, query_topic)
                        except Exception as exc:
                            answer = {'ok': False, 'error': '回查传输异常：' + type(exc).__name__, 'received': []}
                        steps.append({'label': ('读取原状态' if steps is preparations else '回查实际结果') + ' · ' + query['title'],
                                      'built': {'topic': query_message.topic, 'payload': deepcopy(query_message.payload)},
                                      'result': deepcopy(answer)})
                        verdict = judge_reply(query, query_message, answer)
                        if verdict['passed'] or verdict.get('resultCategory') != 'no-reply' or not retry:
                            break
                        if attempt < 11:
                            time.sleep(1)
                    if not verdict['passed']:
                        raise ValueError('回查请求失败：' + verdict['message'])
                    data = answer['primaryReply']['payload'].get('data')
                    if plan['kind'] == 'config':
                        if not isinstance(data, dict):
                            raise ValueError('配置回查缺少 data 对象')
                        state.update(data)
                        break
                    if not isinstance(data, dict) or not isinstance(data.get('content'), list):
                        raise ValueError('对象回查缺少 data.content 列表')
                    rows = data['content']
                    identity = plan['identity']
                    if any(not isinstance(row, dict) or row.get(identity) != target for row in rows):
                        raise ValueError('对象回查未按目标 ID 返回，不能确认结果')
                    collected.extend(rows)
                    total = data.get('total')
                    if type(total) is not int or total < 0 or total < len(collected):
                        raise ValueError('对象回查缺少有效总数，不能证明查询完整')
                    if len(collected) == total:
                        state.extend(collected)
                        break
                    if not rows or page_index == 19:
                        raise ValueError('对象回查分页不完整，不能确认结果')
                    query_data['page'] += 1
        if plan['kind'] == 'entity' and len({row[plan['identity']] for row in state}) != len(state):
            raise ValueError('对象回查包含重复 ID，不能确认结果')
        return state

    def write_configuration(data, steps, label):
        payload = deepcopy(message.payload)
        payload.update(data=deepcopy(data), serialNo=mqtt_protocol.serial_no())
        mutation = mqtt_protocol.MqttMessage(message.topic, payload)
        try:
            answer = execute(clean, mutation, reply_topic)
        except Exception as exc:
            answer = {'ok': False, 'error': type(exc).__name__}
        steps.append({'label': label, 'built': {'topic': mutation.topic, 'payload': deepcopy(payload)}, 'result': deepcopy(answer)})
        verdict = judge_reply(draft, mutation, answer)
        actual = read_state(steps, retry=bool(config_test.get('reconnect')))
        errors = subset_errors(data, actual)
        ack_missing_during_reconnect = config_test.get('reconnect') and verdict.get('resultCategory') == 'no-reply'
        if (not verdict['passed'] and not ack_missing_during_reconnect) or errors:
            raise ValueError(label + '失败：' + ('；'.join(errors) if errors else verdict['message']))
        return actual

    if linked and linked['stage'] == 4:
        seed = run_case({**request, 'caseId': linked['creator']}, protocol_document, drafts_document, profiles, execute)
        preparations.append({'label': '清空前重新新增测试对象', 'result': seed})
        if not seed.get('generatedVerdict', {}).get('passed'):
            return {'ok': False, 'mainRequestExecuted': False, 'preparations': preparations, 'verifications': [],
                    'generatedVerdict': {'passed': False, 'resultCategory': 'manual-verification',
                        'resultStage': '准备', 'message': '清空前新增失败，未发送清空请求', 'code': ''}}
    before = None
    restore_data = None
    config_write_attempted = False
    functional_override = None
    communication_recovered = False
    result = {'ok': False, 'mainRequestExecuted': False}
    if plan['kind'] in ('config', 'entity'):
        try:
            before = read_state(preparations)
            if plan['kind'] == 'config':
                selector = message.payload.get('data')
                if config_test.get('runtimeNetwork') and before.get('net', {}).get('dhcp') == 2:
                    selector = {'net': {'dhcp': 2}}
                original = select_values(selector, before)
                if not plan['negative'] and config_test.get('restore'):
                    restore_data = original
                    if config_test.get('runtimeNetwork'):
                        if original['net']['dhcp'] == 2:
                            restore_data = {'net': {'dhcp': 2}}
                        elif original['net']['dhcp'] != 1:
                            raise ValueError('设备原网络模式不在已声明的 1/2 范围内，无法恢复')
                        else:
                            import ipaddress
                            old = original['net']
                            ipaddress.IPv4Interface(f"{old['ip']}/{old['mask']}")
                            for field in ('gateway', 'dns'):
                                ipaddress.IPv4Address(old[field])
                values = config_test.get('values', [])
                path = config_test.get('path', [])
                if not plan['negative'] and len(values) >= 2 and path:
                    target = message.payload['data']
                    baseline = original
                    try:
                        for key in path:
                            target = target[key]
                            baseline = baseline[key]
                    except (KeyError, TypeError):
                        raise ValueError('配置字段与用例联动定义不一致，请重新生成或编辑用例') from None
                    if target not in values:
                        raise ValueError('用例目标值不在已声明配置取值中')
                    if config_test.get('restore') and baseline not in values:
                        raise ValueError('设备原值不在文档声明的取值中，无法确认可恢复；请核对协议版本')
                if not plan['negative'] and len(values) >= 2 and path and original == message.payload.get('data'):
                    alternate = deepcopy(next(value for value in values if value != target))
                    for key in reversed(path):
                        alternate = {key: alternate}
                    config_write_attempted = True
                    write_configuration(alternate, preparations, '准备相反配置状态')
            elif not plan['negative']:
                existing = {row[plan['identity']] for row in before}
                if plan['action'] in ('insert', 'add', 'create') and existing:
                    raise ValueError('新增目标已存在，请先准备不存在的测试对象')
                if plan['action'] in ('modify', 'update', 'del', 'delete') and existing != set(plan['ids']):
                    raise ValueError('目标对象不存在，无法验证修改或删除效果')
        except ValueError as exc:
            result['generatedVerdict'] = {'passed': False, 'resultCategory': 'manual-verification',
                'resultStage': '准备', 'message': str(exc) + '；未发送主请求', 'code': ''}
    if 'generatedVerdict' not in result:
        if linked and linked['stage'] == 1:
            result = deepcopy(preparations[-1]['result'])
            actual = preparations[-1]['built']
            message = mqtt_protocol.MqttMessage(actual['topic'], actual['payload'])
        else:
            config_write_attempted = plan['kind'] == 'config'
            try:
                result = execute(clean, message, reply_topic)
            except Exception as exc:
                result = {'ok': False, 'error': '主请求传输异常：' + type(exc).__name__}
            result.setdefault('published', {'topic': message.topic, 'payload': deepcopy(message.payload)})
        result['protocolVerdict'] = judge_reply(draft, message, result)
        verdict = result['generatedVerdict'] = deepcopy(result['protocolVerdict'])
        if verdict['passed'] and plan['kind'] == 'manual':
            verdict.update(passed=False, resultCategory='manual-verification', resultStage='功能验证', message=plan['summary'])
        elif verdict['passed'] and plan['kind'] == 'read' and plan.get('resource', '').lower() == 'config' and draft.get('expectedStatus') != 'failure':
            data = result['primaryReply']['payload'].get('data')
            group = message.payload.get('data')
            if not isinstance(data, dict) or not data or isinstance(group, str) and group and group not in data:
                verdict.update(passed=False, resultCategory='verification-mismatch', resultStage='查询数据', message='配置查询未返回所请求的配置分组')
        elif verdict['passed'] and linked and linked['stage'] == 1:
            existing = {row[plan['identity']] for row in before}
            passed = existing == set(plan['ids'])
            verdict.update(passed=passed, resultCategory='passed' if passed else 'verification-mismatch',
                           resultStage='查询', message='已查到本轮新增的全部对象' if passed else '未查到本轮新增的全部对象')
        elif verdict['passed'] and before is not None:
            try:
                after = read_state(verifications, retry=plan['kind'] == 'config' and bool(config_test.get('reconnect')))
                communication_recovered = True
                errors = verify_state(plan, message.payload.get('data'), before, after)
                verdict.update(passed=not errors, resultCategory='verification-mismatch' if errors else 'passed',
                    resultStage='回查', message='；'.join(errors[:8]) if errors else '闭环通过：应答符合预期，实际状态回查一致')
            except (ValueError, OSError) as exc:
                verdict.update(passed=False, resultCategory='verification-mismatch', resultStage='回查', message=str(exc))
    if (plan['kind'] == 'config' and config_test.get('reconnect') and config_write_attempted
            and result.get('protocolVerdict', {}).get('resultCategory') == 'no-reply'):
        try:
            actual = read_state(verifications, retry=True)
            communication_recovered = True
            errors = verify_state(plan, message.payload.get('data'), before, actual)
            functional_override = {'passed': not errors, 'resultCategory': 'verification-mismatch' if errors else 'passed',
                'resultStage': '重连回查', 'message': '；'.join(errors) if errors else '重连后配置值正确；主请求未收到应答'}
        except ValueError as exc:
            functional_override = {'passed': False, 'resultCategory': 'verification-mismatch', 'message': str(exc)}
    if restore_data is not None and config_write_attempted:
        try:
            write_configuration(restore_data, verifications, '恢复测试前配置')
            result['configurationRestoration'] = {'passed': True}
        except ValueError as exc:
            functional_override = None
            result['configurationRestoration'] = {'passed': False, 'message': str(exc)}
            result['generatedVerdict'].update(passed=False, resultCategory='verification-mismatch', resultStage='恢复', message=str(exc))
            result.update(stopBatch=True, error='配置恢复未通过回查，已停止后续测试')
    elif plan['kind'] == 'config' and config_test.get('reconnect') and config_write_attempted and not communication_recovered and not result.get('generatedVerdict', {}).get('passed'):
        result.update(stopBatch=True, error='配置修改后通信或回查未通过，已停止后续测试')
    result.update(preparations=preparations, verifications=verifications,
                  functionalVerification={'kind': plan['kind'], 'summary': plan['summary'], 'verdict': deepcopy(functional_override or result['generatedVerdict'])})
    result['elapsedMs'] = result.get('elapsedMs', 0) + sum(step['result'].get('elapsedMs', 0) for step in preparations + verifications)
    result['protocolRevision'] = {'revisionId': draft['protocolRevisionId'], 'version': draft['protocolVersion'], 'caseId': draft['caseId']}
    return result
