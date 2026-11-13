from copy import deepcopy
import pytest
from automation.generated_case_draft_service import operate, empty_document, normalize_document
from automation.protocol_catalog import CatalogError
from test_protocol_binding_gates import _bound_document


def test_supplement_generates_missing_fields_without_republishing_and_preserves_edits():
    catalog = _bound_document('mqtt')
    published = catalog['catalog']['published'][0]
    published['metadata']['features'] = [{'id':'setConfig', 'label':'配置修改', 'interfaceType':'指令'}]
    published['examples'] = [{'featureId':'setConfig', 'request':{'cmd':'setConfig','data':{'base':{'volume':3}}},
                              'expectedResponse':{'code':'000000'}, 'expectedStatus':'success'}]
    original = deepcopy(catalog)
    body = {'modelId':'001','revision':0,'reference':{k:published[k] for k in ('adapterId','transport','version')}}
    doc, _ = operate(empty_document(), 'generate', body, protocol_document=catalog)
    edited = doc['drafts'][0]
    edited['title'] = '保留人工修改'
    body.update(revision=doc['revision'], configurationSupplement={'sourceReference':published['sourceReference'], 'fields':[
        {'path':'base.volume','writable':True,'default':5,'source':'config'},
        {'path':'base.light','writable':True,'default':70,'source':'config'}]})
    updated, result = operate(doc, 'generate', body, protocol_document=catalog)
    assert catalog == original
    assert updated['drafts'][0] == edited
    cases = [d for d in updated['drafts'] if d.get('generation',{}).get('rule','').startswith('配置字段')]
    assert len(cases) == 2 and all(not d['requiresSpecification'] for d in cases)
    body.pop('configurationSupplement'); body['revision'] = updated['revision']
    again, result = operate(normalize_document(updated), 'generate', body, protocol_document=catalog)
    assert result['generatedCount'] == 0 and again['drafts'] == updated['drafts']
    deleted = cases[0]
    catalog['catalog']['recycleBin'] = [{'id': 'deleted', 'label': deleted['title'], 'deletedAt': '2026-11-13T00:00:00Z',
        'modelId': '001', 'kind': 'case', 'transport': 'mqtt', 'itemId': deleted['caseId']}]
    without_deleted = {**again, 'drafts': [item for item in again['drafts'] if item['caseId'] != deleted['caseId']]}
    regenerated, result = operate(without_deleted, 'generate', {**body, 'revision': again['revision']}, protocol_document=catalog)
    assert result['generatedCount'] == 0
    assert all(item['caseId'] != deleted['caseId'] for item in regenerated['drafts'])
    body.update(revision=again['revision'], configurationSupplement={'sourceReference':'wrong','fields':[{'path':'base.x','writable':True,'source':'x'}]})
    with pytest.raises(CatalogError, match='原文'):
        operate(again, 'generate', body, protocol_document=catalog)


def test_code_enrichment_updates_only_unchanged_candidates(monkeypatch):
    from automation import case_generation_patterns as patterns
    catalog = _bound_document('mqtt')
    published = catalog['catalog']['published'][0]
    published['metadata']['features'] = [{'id':'getConfig','label':'查询', 'interfaceType':'指令',
        'resultCodes':[{'code':'200000-299999','meaning':'参数异常'}]}]
    published['metadata']['mqttDetails'] = {'requestParameters':[
        {'scope':'getConfig','name':'size','type':'integer','required':True}]}
    published['examples'] = [{'featureId':'getConfig','title':'查询',
        'request':{'cmd':'getConfig','data':{'size':3}},
        'expectedResponse':{'code':'000000'},'expectedStatus':'success'}]
    body={'modelId':'001','revision':0,'reference':{k:published[k] for k in ('adapterId','transport','version')}}
    original=patterns.expand_case_drafts
    with monkeypatch.context() as patch:
        patch.setattr(patterns, 'expand_case_drafts', lambda *a, **kw: original(*a, **{**kw,'resolve_codes':False,'complete_only':False}))
        doc,_=operate(empty_document(),'generate',body,protocol_document=catalog)
    edited=next(d for d in doc['drafts'] if '类型错误' in d['title'])
    edited['title']='保留人工修改'
    saved=deepcopy(edited)
    body['revision']=doc['revision']
    updated,result=operate(doc,'generate',body,protocol_document=catalog)
    assert result['generatedCount']==0
    assert next(d for d in updated['drafts'] if d['caseId']==saved['caseId'])==saved
    missing=next(d for d in updated['drafts'] if '缺少必填' in d['title'])
    assert missing['expectedResponse']=={'code':'200000-299999'}
    assert not missing['requiresSpecification'] and missing['expectedStatus']=='failure'
