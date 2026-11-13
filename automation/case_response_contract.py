"""Separate documented response examples from executable response assertions."""
from copy import deepcopy

from automation.case_result_codes import matches_code
from automation.case_runtime_fields import runtime_template
from automation.protocol_schema_evidence import example_schema
from automation.protocol_catalog import _matches


def use_document_contract(draft, protocol):
    """Convert only unchanged imported examples; never loosen a custom assertion."""
    if (draft.get('transport') != 'mqtt' or draft.get('caseType') != 'single'
            or draft.get('responseContract') or draft.get('generation')
            or draft.get('completionNotes') or draft.get('protocolLink') or draft.get('protocolLinks')
            or draft.get('variant', {}).get('kind') != 'explicit-example'):
        return draft
    index = draft.get('variant', {}).get('index')
    examples = protocol.get('examples', [])
    if type(index) is not int or not 1 <= index <= len(examples):
        return draft
    example = examples[index - 1]
    feature = next((row for row in protocol.get('metadata', {}).get('features', [])
                    if row.get('id') == draft.get('featureId')), {})
    if feature.get('interfaceType') != '指令' or example.get('featureId') != draft.get('featureId'):
        return draft
    baseline = runtime_template({**deepcopy(example), 'transport': 'mqtt', 'caseType': 'single'})
    response = draft.get('expectedResponse')
    if (draft.get('request') != baseline.get('request') or response != baseline.get('expectedResponse')
            or not isinstance(response, dict) or response.get('code') is None):
        return draft
    schema = example_schema(protocol['metadata'], example, 'response')
    if not schema:
        return draft
    result = deepcopy(draft)
    result['responseExample'] = deepcopy(response)
    result['expectedResponse'] = {'code': response['code']}
    result['responseContract'] = {'schema': deepcopy(schema), 'source': 'published-parameter-definitions'}
    result.pop('review', None)
    return result


def compare_response(draft, payload, request=None):
    if not isinstance(payload, dict):
        return {'passed': False, 'resultCategory': 'no-reply', 'code': '', 'message': '未收到与本次请求关联的回复'}
    expected = deepcopy(draft['expectedResponse'])
    for name in ('uuid', 'serialNo'):
        if expected.get(name) == '{{' + name + '}}':
            expected[name] = (request or {}).get(name)
    code = expected.pop('code')
    errors = []
    if not matches_code(code, payload.get('code'), draft.get('generation', {}).get('expectedCodeMatch')):
        errors.append('回复.code：不符合预期结果码')
    contract = draft.get('responseContract')
    if contract:
        errors.extend(_matches(payload, contract['schema'], '回复'))

    def compare(wanted, actual, path):
        if isinstance(wanted, dict):
            if not isinstance(actual, dict): return path + '：预期对象'
            for key, value in wanted.items():
                if key not in actual: return path + '.' + key + '：缺少预期字段'
                mismatch = compare(value, actual[key], path + '.' + key)
                if mismatch: return mismatch
        elif isinstance(wanted, list):
            if not isinstance(actual, list): return path + '：预期数组'
            if len(wanted) != len(actual): return path + '：数组长度与预期不符'
            for index, (left, right) in enumerate(zip(wanted, actual)):
                mismatch = compare(left, right, f'{path}[{index}]')
                if mismatch: return mismatch
        elif wanted != actual or (isinstance(wanted, bool) != isinstance(actual, bool)):
            return path + '：与明确预期值不符'
        return ''

    mismatch = compare(expected, payload, '回复')
    if mismatch: errors.append(mismatch)
    return {'passed': not errors, 'resultCategory': 'verification-mismatch' if errors else 'passed',
            'code': payload.get('code'), 'message': '；'.join(errors[:8]) if errors else '回复符合已审核预期',
            'mismatches': errors[:8]}
