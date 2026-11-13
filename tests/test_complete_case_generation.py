from automation.case_generation_patterns import expand_case_drafts
from automation.protocol_case_generator import generate_case_drafts
from automation.protocol_parameter_values import declared_values
from test_case_generation_patterns import source


def test_complete_generation_uses_valid_and_invalid_bounds_and_reports_gaps():
    protocol = source()
    cases, summary = expand_case_drafts(protocol, generate_case_drafts(protocol))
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
    cases, _ = expand_case_drafts(protocol, generate_case_drafts(protocol))
    variants = [case for case in cases if case.get('generation', {}).get('kind') == 'normal']
    assert {case['request']['data']['size'] for case in variants} == {4, 8}
    assert not any(case.get('generation', {}).get('kind') == 'boundary' for case in cases)
    assert declared_values({'type': 'integer', 'description': '枚举：[ ]'}) == []
    assert declared_values({'type': 'integer', 'enum': [True, 1, '2']}) == [1]


def test_conflicting_type_and_ambiguous_error_code_do_not_generate_false_failures():
    protocol = source()
    protocol['metadata']['mqttDetails']['requestParameters'][0]['type'] = 'array'
    protocol['metadata']['features'][0]['resultCodes'] = [{'code': '100000', 'meaning': '未知错误'}]
    cases, summary = expand_case_drafts(protocol, generate_case_drafts(protocol))
    assert all(case['expectedStatus'] == 'success' for case in cases)
    assert any('类型与成功请求' in ' '.join(gap['reasons']) for gap in summary['coverageGaps'])


def test_configuration_queries_enumerate_documented_groups_including_readonly_and_preserve_envelope():
    protocol = source()
    protocol['metadata']['features'][0].update(id='querySettings', label='配置查询')
    protocol['metadata']['mqttDetails']['configurationFields'] = [
        {'path': 'display.brightness', 'writable': True}, {'path': 'device.serial', 'writable': False},
        {'path': 'display.volume', 'writable': True}, {'path': 'hidden.value', 'readable': False}]
    protocol['metadata']['mqttDetails']['requestParameters'] = [{'scope': 'querySettings', 'name': 'data', 'type': 'array', 'required': True}]
    protocol['examples'] = [{'featureId': 'querySettings', 'request': {'uuid': 'sample', 'serialNo': 'example', 'data': ''},
        'expectedResponse': {'code': '000000'}, 'expectedStatus': 'success'},
        {'featureId': 'querySettings', 'request': {'uuid': 'sample', 'serialNo': 'example', 'data': 'outdated'},
        'expectedResponse': {'code': '000000'}, 'expectedStatus': 'success'}]
    cases, summary = expand_case_drafts(protocol, generate_case_drafts(protocol))
    normal = [case for case in cases if case.get('expectedStatus') == 'success']
    assert {case['request']['data'] for case in normal} == {'', 'display', 'device'}
    assert all(case['request']['uuid'] == 'sample' for case in normal)
    assert any('配置名不在' in ' '.join(gap['reasons']) for gap in summary['coverageGaps'])
    assert any(case['request']['data'] == '__invalid_enum__' and case['expectedResponse'] == {'code': '200000-299999'} for case in cases)
    assert cases == expand_case_drafts(protocol, generate_case_drafts(protocol))[0]


def test_configuration_inventory_does_not_become_enum_for_unrelated_commands():
    protocol = source()
    protocol['metadata']['mqttDetails']['configurationFields'] = [{'path': 'display.volume'}]
    cases, _ = expand_case_drafts(protocol, generate_case_drafts(protocol))
    assert not any(case.get('generation', {}).get('kind') == 'normal' for case in cases)


def test_supported_subset_overrides_examples_and_conditional_image_is_runtime_input():
    p = source()
    p['examples'][0]['request']['data'] = {'size': 2}
    unsupported = dict(p['examples'][0], request={'data': {'size': 9}})
    p['examples'].append(unsupported)
    rows = p['metadata']['mqttDetails']['requestParameters']
    rows[0]['description'] = '2：读取 6：修改 9：旧版 12：图片（目前只支持 2 6 12）'
    rows.append({'scope':'read', 'name':'extra.imageBase64', 'type':'string', 'description':'size=12时传入图片', 'required':False})
    cases, summary = expand_case_drafts(p, generate_case_drafts(p))
    normal = [case for case in cases if case['expectedStatus'] == 'success']
    assert {case['request']['data']['size'] for case in normal} == {2, 6, 12}
    assert next(case for case in normal if case['request']['data']['size'] == 12)['request']['data']['extra']['imageBase64'] == '{{base64}}'
    assert any('当前支持范围' in str(gap) for gap in summary['coverageGaps'])
    assert declared_values({'type':'integer','description':'0：关闭 1：打开 4：恢复'}) == [0, 1, 4]


def test_supported_ranges_are_not_misread_as_discrete_values():
    for description in ('仅支持 0-5', '只支持 0 ～ 5', '当前只支持 0至5'):
        assert declared_values({'type':'integer', 'description':description}) == []
