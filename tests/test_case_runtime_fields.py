from automation.case_runtime_fields import runtime_template, resolve_runtime_request


def test_envelope_is_dynamic_but_business_fields_and_intentional_faults_are_unchanged():
    raw = {'transport':'mqtt','caseType':'single','expectedStatus':'success', 'review':{'status':'confirmed'},
           'request':{'serialNo':'example','uuid':'sample','time':1700000000000,'data':{'uuid':'business','time':1}},
           'expectedResponse':{'serialNo':'example','uuid':'sample','code':'000000'}}
    normalized = runtime_template(raw)
    assert normalized['request']['uuid'] == '{{uuid}}'
    assert normalized['request']['time'] == '{{time_ms}}'
    assert normalized['request']['data'] == raw['request']['data']
    assert 'review' not in normalized
    assert runtime_template(normalized) == normalized
    first = resolve_runtime_request(normalized['request'], {'uuid':'actual-device'})
    second = resolve_runtime_request(normalized['request'], {'uuid':'actual-device'})
    assert first['serialNo'] != second['serialNo']
    assert first['uuid'] == 'actual-device' and isinstance(first['time'], int)
    raw['expectedStatus'] = 'failure'
    assert runtime_template(raw) == raw
    raw['generation'] = {'kind':'negative','path':['uuid']}
    assert runtime_template(raw)['request']['uuid'] == 'sample'
    assert runtime_template(raw)['request']['serialNo'] == '{{serialNo}}'


def test_missing_device_is_not_replaced_by_example_uuid():
    import pytest
    with pytest.raises(ValueError, match='UUID'):
        resolve_runtime_request({'uuid':'{{uuid}}'})
    with pytest.raises(ValueError, match='运行时参数'):
        resolve_runtime_request({'uuid':'{{uuid}}'}, ['invalid'])


def test_case_decoration_parses_catalog_once(monkeypatch):
    from automation import feature_execution as module
    from automation.protocol_catalog_service import empty_document
    original = module.ProtocolCatalog.from_dict
    calls = []
    def parse(value):
        calls.append(1)
        return original(value)
    monkeypatch.setattr(module.ProtocolCatalog, 'from_dict', parse)
    cases = [{'id':f'getConfig.{i}'} for i in range(50)]
    module.decorate_cases(empty_document(), '001', 'mqtt', {}, cases)
    assert len(calls) == 1


def test_misspelt_serial_envelope_is_fixed_without_rewriting_business_or_fault_data():
    raw = {'transport':'mqtt', 'caseType':'single', 'expectedStatus':'success', 'request':{'scerialNo':'sample','data':{'scerialNo':'business'}}}
    fixed = runtime_template(raw)
    assert fixed['request']['serialNo'] == '{{serialNo}}' and 'scerialNo' not in fixed['request']
    assert fixed['request']['data'] == raw['request']['data']
    raw['expectedStatus'] = 'failure'
    assert runtime_template(raw) == raw
