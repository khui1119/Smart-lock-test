from copy import deepcopy

import pytest

from automation.imported_case_closure import closure_plan
from automation.imported_mqtt_execution import run_case
from test_imported_mqtt_execution import context


def fixture(resource='Config', action='set', negative=False):
    request, document, drafts, profiles = context()
    main = drafts['drafts'][0]
    query = deepcopy(main)
    main.update(featureId=action + resource, expectedStatus='failure' if negative else 'success',
                expectedResponse={'code': '200000' if negative else '000000'})
    main['request'].update(cmd=action + resource, data={'base': {'volume': 7}})
    query.update(caseId=main['caseId'] + '.query', featureId='get' + resource, title='查询' + resource)
    query['request'].update(cmd='get' + resource, data='base' if resource == 'Config' else {'page': 0, 'size': 10})
    if resource != 'Config':
        identity = resource[0].lower() + resource[1:] + 'Id'
        main['request']['data'] = [{identity: 'test-object', 'name': 'new'}]
        if action in ('del', 'delete'):
            main['request']['data'] = ['test-object']
        query['responseExample'] = {'code': '000000', 'data': {'content': [{identity: 'sample', 'name': 'sample'}]}}
    drafts['drafts'].append(query)
    published = document['catalog']['published'][0]
    published['metadata']['features'] = [
        {'id': row['featureId'], 'command': row['featureId'], 'label': row['title'], 'interfaceType': '指令'}
        for row in (main, query)]
    published['examples'] = [{key: deepcopy(row[key]) for key in
                              ('featureId', 'request', 'expectedResponse', 'requestTopic', 'responseTopic')} for row in (main, query)]
    if resource != 'Config':
        published['metadata']['mqttDetails']['requestParameters'].append({'scope': query['featureId'], 'name': identity, 'type': 'string'})
    return request, document, drafts, profiles


def simulator(before, after, main_code='000000'):
    calls = []
    def execute(body, message, topic):
        payload = deepcopy(message.payload)
        calls.append(payload)
        reading = payload['cmd'].startswith('get')
        data = before if len(calls) == 1 else after
        reply = {'code': '000000' if reading else main_code, 'data': deepcopy(data) if reading else {}}
        return {'ok': True, 'published': {'topic': message.topic, 'payload': payload},
                'primaryReply': {'payload': reply}, 'received': [{'topic': topic, 'payload': reply}], 'elapsedMs': 1}
    return calls, execute


@pytest.mark.parametrize('negative,after,expected', [
    (False, {'base': {'volume': 7}}, True),
    (False, {'base': {'volume': 2}}, False),
    (False, {'base': {}}, False),
    (True, {'base': {'volume': 2}}, True),
    (True, {'base': {'volume': 7}}, False),
])
def test_config_reads_before_and_after_and_does_not_trust_success_code(negative, after, expected):
    args = fixture(negative=negative)
    calls, execute = simulator({'base': {'volume': 2}}, after, '200000' if negative else '000000')
    result = run_case(*args, execute=execute)
    assert [row['cmd'] for row in calls] == ['getConfig', 'setConfig', 'getConfig']
    assert len({row['serialNo'] for row in calls}) == 3
    assert result['generatedVerdict']['passed'] is expected
    assert result['protocolVerdict']['passed']
    assert len(result['preparations']) == len(result['verifications']) == 1
    assert result['elapsedMs'] == 3


@pytest.mark.parametrize('fault', ['unreviewed', 'unsupported', 'recycled', 'wrong-version', 'changed-command', 'changed-topic', 'extra-operation'])
def test_query_authorization_and_original_readonly_routing_are_enforced(fault):
    args = fixture()
    request, document, drafts, _ = args
    query = drafts['drafts'][1]
    if fault == 'unreviewed': query.pop('review')
    if fault == 'unsupported': document['catalog']['bindings'][0]['supportedFeatures'] = {'getConfig': 'unsupported'}
    if fault == 'recycled': document['catalog']['recycleBin'] = [{'id': 'deleted-query', 'label': '查询', 'deletedAt': '2026-11-13', 'modelId': '001', 'kind': 'case', 'transport': 'mqtt', 'itemId': query['caseId']}]
    if fault == 'wrong-version': query['protocolRevisionId'] = 'other'
    if fault == 'changed-command': query['request']['cmd'] = 'clearUser'
    if fault == 'changed-topic': query['requestTopic'] = 'untrusted/topic'
    if fault == 'extra-operation': query['request']['operation'] = 'write'
    calls, execute = simulator({'base': {'volume': 2}}, {'base': {'volume': 7}})
    result = run_case(*args, execute=execute)
    assert result['generatedVerdict']['resultCategory'] == 'manual-verification'
    assert not any(row['cmd'].startswith('get') or row['cmd'] == 'clearUser' for row in calls)


def test_missing_baseline_blocks_mutation_and_records_attempt():
    calls, execute = simulator({}, {})
    result = run_case(*fixture(), execute=execute)
    assert len(calls) == 1 and calls[0]['cmd'] == 'getConfig'
    assert result['mainRequestExecuted'] is False
    assert result['generatedVerdict']['resultCategory'] == 'manual-verification'


@pytest.mark.parametrize('resource,action,before,after,passed', [
    ('User', 'insert', [], [{'userId': 'test-object', 'name': 'new'}], True),
    ('User', 'insert', [], [], False),
    ('Key', 'modify', [{'keyId': 'test-object', 'name': 'old'}], [{'keyId': 'test-object', 'name': 'new'}], True),
    ('User', 'del', [{'userId': 'test-object'}], [], True),
    ('User', 'del', [{'userId': 'test-object'}], [{'userId': 'test-object'}], False),
])
def test_entity_closure_compares_actual_identity_and_fields(resource, action, before, after, passed):
    args = fixture(resource, action)
    calls, execute = simulator({'content': before, 'total': len(before)}, {'content': after, 'total': len(after)})
    result = run_case(*args, execute=execute)
    assert result['generatedVerdict']['passed'] is passed
    assert len(calls) == 3
    identity = resource[0].lower() + resource[1:] + 'Id'
    assert calls[0]['data'][identity] == calls[-1]['data'][identity] == 'test-object'


def test_entity_negative_must_not_change_state():
    args = fixture('User', 'modify', negative=True)
    calls, execute = simulator({'content': [{'userId': 'test-object', 'name': 'old'}], 'total': 1},
                              {'content': [{'userId': 'test-object', 'name': 'new'}], 'total': 1}, '200000')
    result = run_case(*args, execute=execute)
    assert result['protocolVerdict']['passed'] and not result['generatedVerdict']['passed']


def test_entity_precondition_does_not_create_or_delete_data():
    calls, execute = simulator({'content': [], 'total': 0}, {})
    result = run_case(*fixture('User', 'del'), execute=execute)
    assert len(calls) == 1 and result['mainRequestExecuted'] is False
    assert '目标对象不存在' in result['generatedVerdict']['message']


def test_unknown_operations_are_not_reported_as_functional_success():
    args = fixture('Door', 'control')
    calls, execute = simulator({}, {})
    result = run_case(*args, execute=execute)
    assert result['protocolVerdict']['passed']
    assert result['generatedVerdict']['resultCategory'] == 'manual-verification'
    assert len(calls) == 1


def test_plan_uses_generic_protocol_resource_instead_of_model_name():
    args = fixture('Widget', 'modify')
    assert closure_plan(args[2]['drafts'][0], args[1], args[2])['identity'] == 'widgetId'


def test_config_query_requires_the_selected_group_not_just_success_code():
    request, document, drafts, profiles = fixture()
    request['caseId'] = drafts['drafts'][1]['caseId']
    _, execute = simulator({'other': {}}, {})
    result = run_case(request, document, drafts, profiles, execute)
    assert result['protocolVerdict']['passed'] and not result['generatedVerdict']['passed']
    assert result['generatedVerdict']['resultStage'] == '查询数据'


def test_missing_object_counts_do_not_prove_absence():
    calls, execute = simulator({'content': []}, {})
    result = run_case(*fixture('User', 'insert'), execute=execute)
    assert result['mainRequestExecuted'] is False and len(calls) == 1
    assert '总数' in result['generatedVerdict']['message']


def test_reply_code_failure_is_not_overridden_by_functional_check():
    calls, execute = simulator({'base': {'volume': 2}}, {'base': {'volume': 7}}, '200000')
    result = run_case(*fixture(), execute=execute)
    assert len(calls) == 2 and not result['generatedVerdict']['passed']


def test_reports_and_browser_keep_manual_verification_out_of_passed_and_failed():
    from automation.result_diagnostics import summarize_results
    from test_ble_empty_query_results import run_judgement
    record = {'status': '待人工验证', 'resultCategory': 'manual-verification'}
    summary = summarize_results([record])
    assert summary['passed'] == summary['failed'] == 0 and summary['manualVerification'] == 1
    assert run_judgement("verdictStatus({passed:false,resultCategory:'manual-verification'})") == '待人工验证'


def test_frontend_preserves_authoritative_closure_verdict_without_legacy_code_rules():
    from test_ble_empty_query_results import run_judgement
    records = run_judgement("""(() => {
      state.protocol='mqtt'; state.records=[];
      buildSentSummary = sent => sent; buildReceivedSummary = rows => rows;
      buildMqttTimeline = () => []; maskBroker = x => x;
      expectedReplyTopic = () => 'reply'; deviceProfileManager = {evaluateCase:()=>({})};
      appendResultRecord = record => state.records.push(record);
      for (const verdict of [{passed:true,code:'OK',message:'闭环通过'},
        {passed:false,resultCategory:'verification-mismatch',resultStage:'回查',message:'值不符'},
        {passed:false,resultCategory:'manual-verification',message:'待验证'}]) {
        addRecord({id:'draft.case.test'}, {generated:true,cmd:'setConfig'}, {payload:{}},
          {generatedVerdict:verdict, protocolVerdict:{passed:true},
           preparations:[{result:{}}], verifications:[{result:{}}]});
      }
      return state.records;
    })()""")
    assert [r['status'] for r in records] == ['成功', '失败', '待人工验证']
    assert records[1]['resultStage'] == '回查'


def test_transport_exception_after_mutation_preserves_main_and_readback_evidence():
    calls, original = simulator({'base': {'volume': 2}}, {})
    def execute(*args):
        if len(calls) == 2:
            raise RuntimeError('offline transport failed')
        return original(*args)
    result = run_case(*fixture(), execute=execute)
    assert result['protocolVerdict']['passed'] and not result['generatedVerdict']['passed']
    assert result['verifications'][0]['result']['error'] == '回查传输异常：RuntimeError'
