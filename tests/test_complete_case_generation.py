from automation.case_generation_patterns import expand_case_drafts
from automation.protocol_case_generator import generate_case_drafts
from automation.protocol_parameter_values import declared_values
from test_case_generation_patterns import source


def test_complete_generation_uses_valid_and_invalid_bounds_and_reports_gaps():
    protocol = source()
    cases, summary = expand_case_drafts(protocol, generate_case_drafts(protocol), builtin_presets={}, complete_only=True)
    assert all(not case.get('reviewRequirements') and case['expectedResponse'] for case in cases)
    boundaries = {case['request']['data']['size']: case for case in cases if case.get('generation', {}).get('kind') == 'boundary'}
    assert set(boundaries) == {0, 1, 100, 101}
    assert boundaries[1]['expectedStatus'] == boundaries[100]['expectedStatus'] == 'success'
    assert boundaries[0]['expectedResponse'] == {'code': '200000-299999'}
    assert any(gap['featureId'] == 'heartbeat' for gap in summary['coverageGaps'])
    assert summary['needsSpecification'] == 0


def test_documented_enum_preserves_sibling_fields_without_product_constants():
    protocol = source()
    row = protocol['metadata']['mqttDetails']['requestParameters'][0]
    row.update(enum=[4, 8], description='')
    cases, _ = expand_case_drafts(protocol, generate_case_drafts(protocol), builtin_presets={}, complete_only=True)
    variants = [case for case in cases if '正常取值' in case['title']]
    assert {case['request']['data']['size'] for case in variants} == {4, 8}
    assert not any(case.get('generation', {}).get('kind') == 'boundary' for case in cases)
    assert declared_values({'type': 'integer', 'description': '枚举：[ ]'}) == []
    assert declared_values({'type': 'integer', 'enum': [True, 1, '2']}) == [1]


def test_conflicting_type_and_ambiguous_error_code_do_not_generate_false_failures():
    protocol = source()
    protocol['metadata']['mqttDetails']['requestParameters'][0]['type'] = 'array'
    protocol['metadata']['features'][0]['resultCodes'] = [{'code': '100000', 'meaning': '未知错误'}]
    cases, summary = expand_case_drafts(protocol, generate_case_drafts(protocol), builtin_presets={}, complete_only=True)
    assert all(case['expectedStatus'] == 'success' for case in cases)
    assert any('类型与成功请求' in ' '.join(gap['reasons']) for gap in summary['coverageGaps'])
