from copy import deepcopy

from automation.case_generation_patterns import expand_case_drafts
from automation.protocol_case_generator import generate_case_drafts
from test_protocol_case_generator import _published


def source():
    p = _published([{'featureId': 'read', 'request': {'data': {'size': 2}},
                     'expectedResponse': {'code': '000000'}, 'expectedStatus': 'success'}]).to_dict()
    p['metadata']['features'] = [
        {'id': 'read', 'label': '查询', 'interfaceType': '指令', 'resultCodes': [{'code': '000000', 'meaning': '成功'}, {'code': '200000-299999', 'meaning': '参数异常'}]},
        {'id': 'heartbeat', 'label': '心跳', 'interfaceType': '主动上报', 'documentExamples': {'request': [{'value': {'state': 1}}]}},
    ]
    p['metadata']['mqttDetails'] = {'requestParameters': [{'scope': 'read', 'name': 'size', 'type': 'integer', 'required': True, 'description': '范围(0,100]', 'source': 'spec'}]}
    return p


def test_expands_missing_events_invalid_parameters_and_documented_boundaries_without_guessing_codes():
    p = source()
    drafts, summary = expand_case_drafts(p, generate_case_drafts(p))
    assert summary['coveredFeatures'] == 1 and summary['boundary'] == 4
    assert summary['negative'] == 2
    assert drafts[0]['expectedStatus'] == 'success'
    for draft in drafts[1:]:
        assert draft['executable'] is False
        if draft.get('generation', {}).get('expectedCodeMatch') == 'range':
            assert draft['expectedResponse'] == {'code': '200000-299999'}
            assert draft['expectedStatus'] == 'failure' and not draft['reviewRequirements']
        else:
            assert draft['expectedStatus'] == 'success' and not draft['reviewRequirements']
    assert any(gap['featureId'] == 'heartbeat' for gap in summary['coverageGaps'])
    assert {d['request']['data']['size'] for d in drafts if d.get('generation', {}).get('kind') == 'boundary'} == {0, 1, 100, 101}
    assert drafts == expand_case_drafts(p, generate_case_drafts(p))[0]


def test_reviewed_correction_is_reused_only_for_same_rule_input_and_unchanged_contract():
    p = source()
    drafts, _ = expand_case_drafts(p, generate_case_drafts(p))
    learned = next(d for d in drafts if '缺少必填' in d['title'])
    learned.update(expectedResponse={'code': '200001'}, expectedStatus='failure', requiresSpecification=False,
                   reviewRequirements=[], review={'status': 'confirmed'})
    newer = deepcopy(p); newer['revisionId'] = 'revision2'
    result, summary = expand_case_drafts(newer, generate_case_drafts(newer), [learned])
    assert summary['learned'] == 1
    reused = next(d for d in result if d.get('generation', {}).get('reviewedSource'))
    assert reused['expectedResponse'] == {'code': '200001'} and not reused['reviewRequirements']
    assert reused['caseId'] != learned['caseId'] and 'review' not in reused
    newer['metadata']['mqttDetails']['requestParameters'][0]['description'] = '范围[2,10]'
    assert expand_case_drafts(newer, generate_case_drafts(newer), [learned])[1]['learned'] == 0
    learned['review'] = {}
    assert expand_case_drafts(p, generate_case_drafts(p), [learned])[1]['learned'] == 0


def test_generator_has_one_complete_mode_without_speculative_reference_cases():
    p = source()
    p['metadata']['mqttDetails']['requestParameters'][0]['description'] = ''
    result, summary = expand_case_drafts(p, generate_case_drafts(p))
    assert summary['reference'] == 0 and summary['boundary'] == 0
    assert all(not case.get('reviewRequirements') for case in result)


def test_missing_or_ambiguous_error_codes_are_not_guessed():
    for codes in ([], [{'code':'100000','meaning':'未知错误'}],
                  [{'code':'200001','meaning':'参数异常'},{'code':'200002','meaning':'参数错误'}]):
        p=source()
        p['metadata']['features'][0]['resultCodes']=codes
        drafts,summary=expand_case_drafts(p,generate_case_drafts(p))
        assert not any(d.get('generation',{}).get('kind')=='negative' for d in drafts)
        assert summary['coverageGaps']


def test_reviewed_range_keeps_range_matching():
    p=source()
    drafts,_=expand_case_drafts(p,generate_case_drafts(p))
    learned=next(d for d in drafts if d.get('generation',{}).get('kind')=='negative')
    learned['review']={'status':'confirmed'}
    fresh,_=expand_case_drafts(p,generate_case_drafts(p),[learned])
    reused=next(d for d in fresh if d['caseId']==learned['caseId'])
    assert reused['generation']['expectedCodeMatch']=='range'


def test_complete_operation_recovers_missing_example_and_runtime_image():
    p = source()
    feature = p['metadata']['features'][0]
    ident = feature['id']
    baseline = deepcopy(p['examples'][0])
    p['examples'] = []
    feature['operationVariants'] = [{**baseline, 'expectedStatus': 'success',
        'request': {'uuid': 'sample', 'serialNo': 'sample', 'data': [
            {'keyId': '12345678901234', 'type': '300', 'extra': {'faceType': '0'}, 'code': 'abc...'},
            {'keyId': '12345678901234', 'type': '103', 'code': '123456'}]}}]
    result, summary = expand_case_drafts(p, [])
    normal = next(d for d in result if d['featureId'] == ident and d['expectedStatus'] == 'success')
    assert normal['request']['data'][0]['code'] == '{{base64}}'
    assert normal['request']['data'][1]['code'] == '123456'
    assert not normal.get('review') and not normal['reviewRequirements']
    feature['operationVariants'][0]['request']['data'][0]['extra']['faceType'] = 'unknown'
    result, summary = expand_case_drafts(p, [])
    normal = next(d for d in result if d['featureId'] == ident and d['expectedStatus'] == 'success')
    assert len(normal['request']['data']) == 1
    assert any('省略' in str(gap) for gap in summary['coverageGaps'])
