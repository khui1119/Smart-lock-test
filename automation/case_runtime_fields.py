"""Runtime MQTT envelope values, without touching business data or intentional faults."""
from copy import deepcopy
import time
import uuid


def runtime_template(draft):
    result = deepcopy(draft)
    if result.get('transport') != 'mqtt' or result.get('direction') == 'event' or result.get('protocolLink') or result.get('protocolLinks'):
        return result
    steps = result.get('workflowSteps', []) if result.get('caseType') == 'workflow' else [result]
    changed = False
    for step in steps:
        if step.get('protocolLink'):
            continue
        request = step.get('request')
        if not isinstance(request, dict):
            continue
        generation = step.get('generation', result.get('generation', {}))
        if step.get('expectedStatus') == 'failure' and not generation:
            continue
        target = generation.get('path', [])
        # A misspelt document envelope must not be sent as a business field.
        if 'scerialNo' in request and 'serialNo' not in request and target not in (['serialNo'], ['scerialNo']):
            request['serialNo'] = request.pop('scerialNo')
            changed = True
        for name in ('serialNo', 'uuid', 'time'):
            if name not in request or target == [name]:
                continue
            value = request[name]
            if isinstance(value, str) and value.startswith('{{'):
                continue
            marker = '{{time_ms}}' if name == 'time' and str(value).isdigit() and len(str(value)) == 13 else '{{' + name + '}}'
            request[name] = marker
            changed = True
            response = step.get('expectedResponse')
            if isinstance(response, dict) and name in response and response[name] == value:
                if name == 'time':
                    response.pop(name)
                else:
                    response[name] = marker
    if changed:
        result.pop('review', None)
    return result


def resolve_runtime_request(request, context=None):
    if context is not None and not isinstance(context, dict):
        raise ValueError("运行时参数必须是对象")
    context = context or {}
    result = deepcopy(request)
    if not isinstance(result, dict):
        return result
    now = time.time()
    for key, marker in (('serialNo', '{{serialNo}}'), ('uuid', '{{uuid}}'), ('time', '{{time}}'), ('time', '{{time_ms}}')):
        if result.get(key) != marker:
            continue
        if key == 'uuid':
            if not str(context.get('uuid', '')).strip():
                raise ValueError('请填写当前测试设备 UUID')
            result[key] = str(context['uuid']).strip()
        elif key == 'serialNo':
            result[key] = str(context.get('serialNo') or uuid.uuid4().hex)
        else:
            result[key] = int(now * 1000) if marker == '{{time_ms}}' else int(now)
    return result
