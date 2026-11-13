from copy import deepcopy
import pytest
from automation.generated_case_draft_service import empty_document, operate
from automation.protocol_catalog import CatalogError
from test_protocol_binding_gates import _bound_document


def setup():
    protocol = _bound_document('mqtt')
    published = protocol['catalog']['published'][0]
    published['examples'] = [
        {'request': {'cmd': 'read'}, 'expectedResponse': {'code': '000000'}, 'expectedStatus': 'success'},
        {'request': {'cmd': 'read'}, 'expectedResponse': None, 'expectedStatus': 'unknown'},
    ]
    doc, _ = operate(empty_document(), 'generate', {'revision': 0, 'modelId': '001',
        'reference': {k: published[k] for k in ('adapterId', 'transport', 'version')}}, protocol_document=protocol)
    return protocol, doc


def test_batch_rechecks_readiness_and_keeps_unknown_and_foreign_cases_unreviewed():
    protocol, doc = setup()
    _, listing = operate(doc, 'list', {}, protocol_document=protocol)
    assert [check['ready'] for check in listing['reviewChecks']] == [True, False]
    body = {'revision': doc['revision'], 'modelId': '001', 'transport': 'mqtt', 'caseIds': [d['caseId'] for d in doc['drafts']] + ['foreign'], 'reviewer': 'forged'}
    updated, result = operate(doc, 'review-batch', body, protocol_document=protocol, reviewer='local')
    assert len(result['batchReview']['reviewed']) == 1 and len(result['batchReview']['skipped']) == 2
    assert updated['drafts'][0]['review']['reviewer'] == 'local'
    assert 'review' not in updated['drafts'][1]
    assert all(d['executable'] is False for d in updated['drafts'])
    with pytest.raises(CatalogError, match='其他页面修改'):
        operate(updated, 'review-batch', body, protocol_document=protocol, reviewer='local')
    with pytest.raises(CatalogError, match='服务端审核人'):
        operate(doc, 'review-batch', body, protocol_document=protocol)


def test_batch_cannot_confirm_candidates_or_stale_protocol_versions():
    protocol, doc = setup()
    doc['drafts'][0]['requiresSpecification'] = True
    doc['drafts'][0]['reviewRequirements'] = ['补充错误码']
    body = {'revision': doc['revision'], 'modelId': '001', 'transport': 'mqtt', 'caseIds': [doc['drafts'][0]['caseId']]}
    _, result = operate(doc, 'review-batch', body, protocol_document=protocol, reviewer='local')
    assert not result['batchReview']['reviewed']
    assert '补充错误码' in result['batchReview']['skipped'][0]['reason']
    doc['drafts'][0].update(requiresSpecification=False, reviewRequirements=[])
    protocol = deepcopy(protocol); protocol['catalog']['published'][0]['revisionId'] = 'changed'
    _, result = operate(doc, 'review-batch', body, protocol_document=protocol, reviewer='local')
    assert not result['batchReview']['reviewed']


def test_cloud_batch_identity_is_server_owned_and_drafts_are_private(tmp_path):
    from automation.cloud_hub import Hub
    hub = Hub(tmp_path)
    try:
        hub.add_user('reviewer', 'synthetic-test-password')
        protocol, doc = setup()
        hub.content.put(0, 'protocol-catalog', protocol)
        hub.content.put(1, 'generated-case-drafts', doc)
        result = hub.content.generated_case_draft_api(1, 'review-batch', {
            'revision': doc['revision'], 'modelId': '001', 'transport': 'mqtt',
            'caseIds': [doc['drafts'][0]['caseId']], 'reviewer': 'forged',
        })
        assert result['drafts'][0]['review']['reviewer'] == 'user:1'
        assert hub.content.generated_case_draft_api(2, 'list', {})['drafts'] == []
    finally:
        hub.db.close()


def test_regeneration_preserves_saved_legacy_expectations_and_manual_edits():
    from automation.protocol_case_generator import generate_case_drafts
    protocol, _ = setup()
    published = protocol['catalog']['published'][0]
    published['metadata']['features'] = [{'id': 'read', 'label': '查询', 'resultCodes': [{'code': '000000', 'meaning': '成功'}]}]
    published['examples'] = [{'featureId': 'read', 'request': {'cmd': 'read'}, 'expectedResponse': {'code': '000000'}, 'expectedStatus': 'unknown'}]
    legacy = {**empty_document(), 'drafts': [{**d, 'modelId': '001'} for d in generate_case_drafts(published)]}
    body = {'revision': 0, 'modelId': '001', 'reference': {k: published[k] for k in ('adapterId', 'transport', 'version')}}
    updated, response = operate(legacy, 'generate', body, protocol_document=protocol)
    assert response['generatedCount'] == 0 and response['updatedExpectations'] == 0
    assert updated['drafts'][0]['expectedStatus'] == 'unknown'
    legacy['drafts'][0]['title'] = '人工修改'
    updated, response = operate(legacy, 'generate', body, protocol_document=protocol)
    assert response['updatedExpectations'] == 0
    assert updated['drafts'][0]['title'] == '人工修改' and updated['drafts'][0]['expectedStatus'] == 'unknown'


def test_danger_marker_is_model_scoped_and_preserves_case_content_and_review():
    protocol, doc = setup()
    body = {'revision':doc['revision'], 'modelId':'001','transport':'mqtt','caseId':doc['drafts'][0]['caseId'],'dangerous':True}
    updated, _ = operate(doc, 'mark-dangerous', body, protocol_document=protocol, profiles={'001':object()})
    assert updated['drafts'] == doc['drafts']
    assert list(updated['dangerousCases'].values()) == [True]
    _, listing = operate(updated, 'list', {}, protocol_document=protocol)
    assert listing['dangerousCases'] == updated['dangerousCases']
    with pytest.raises(CatalogError, match='布尔值'):
        operate(doc, 'mark-dangerous', {**body,'dangerous':'false'}, protocol_document=protocol)
    with pytest.raises(CatalogError, match='已发布型号'):
        operate(doc, 'mark-dangerous', body, protocol_document=protocol, profiles={})
