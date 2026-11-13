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
    body.update(revision=again['revision'], configurationSupplement={'sourceReference':'wrong','fields':[{'path':'base.x','writable':True,'source':'x'}]})
    with pytest.raises(CatalogError, match='原文'):
        operate(again, 'generate', body, protocol_document=catalog)
