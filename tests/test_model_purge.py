from copy import deepcopy
import json

import pytest

from automation.cloud_hub import Hub
from automation.device_profiles import load_device_profile_catalog
from automation.model_purge import cleanup_documents
from automation.protocol_catalog import ProtocolCatalog, import_draft
from automation.protocol_catalog_service import operate, local_api
from test_protocol_binding_gates import _bound_document


def fixture(shared=False):
    protocol = _bound_document('mqtt')
    published = protocol['catalog']['published'][0]
    catalog, _ = import_draft(ProtocolCatalog.from_dict(protocol['catalog']),
        source_reference=published['sourceReference'], fields={}, field_evidence={}, target_model_id='001')
    protocol['catalog'] = catalog.to_dict()
    if shared:
        protocol['catalog']['bindings'].append({**deepcopy(protocol['catalog']['bindings'][0]), 'modelId': '002'})
    profiles = load_device_profile_catalog()
    protocol, _ = operate(protocol, 'recycle', {'revision': protocol['revision'], 'confirmed': True,
        'kind': 'model', 'modelId': '001', 'label': '001'},
        profiles={p.model_id: p for p in profiles.list_published()})
    flag = lambda model: json.dumps([model, 'mqtt', 'same-case'])
    generated = {'schemaVersion': 1, 'revision': 3, 'drafts': [
        {'modelId': model, 'caseId': 'same-case', 'protocolRevisionId': published['revisionId'],
         'review': {'status': 'confirmed'}} for model in ('001', '002') if shared or model == '001'],
        'dangerousCases': {flag('001'): True, flag('002'): False},
        'configurationSupplements': {json.dumps([model, published['revisionId']]): {'fields': []} for model in ('001', '002')}}
    return {(0, 'protocol-catalog'): protocol, (0, 'profiles'): profiles.to_dict(),
        (2, 'generated-case-drafts'): generated,
        (3, 'builtin-case-overrides'): {'version': 1, 'drafts': [{'modelId': m, 'caseId': 'same'} for m in ('001', '002')]},
        (0, 'cases-mqtt'): {'version': 1, 'cases': [{'id': m, 'modelId': m} for m in ('001', '002')], 'hiddenCaseIds': ['001', '002']},
        (4, 'cases-ble'): {'version': 1, 'cases': [{'id': 'private', 'modelId': '001'}], 'hiddenCaseIds': []}}


@pytest.mark.parametrize('shared', [False, True])
def test_cleanup_is_model_scoped_in_all_accounts_and_retains_shared_protocols(shared):
    documents = fixture(shared)
    before = deepcopy(documents)
    changes = cleanup_documents(documents, '001')
    assert documents == before
    catalog = changes[(0, 'protocol-catalog')]['catalog']
    assert not catalog['drafts']
    assert all(b['modelId'] != '001' for b in catalog['bindings'])
    assert bool(catalog['published']) is shared
    assert all(not any((r.get(s) or {}).get('modelId') == '001' for s in ('draft', 'published'))
               for r in changes[(0, 'profiles')]['profiles'])
    assert changes[(2, 'generated-case-drafts')]['revision'] == 4
    for (owner, name), document in changes.items():
        if name in ('generated-case-drafts', 'builtin-case-overrides'):
            assert all(row['modelId'] == '002' for row in document['drafts'])
        if name.startswith('cases-'):
            assert all(row['modelId'] == '002' for row in document['cases'])
    assert all(json.loads(k)[0] == '002' for k in changes[(2, 'generated-case-drafts')]['dangerousCases'])
    assert all(json.loads(k)[0] == '002' for k in changes[(2, 'generated-case-drafts')]['configurationSupplements'])


def test_another_models_saved_reference_protects_an_unbound_protocol():
    documents = fixture()
    published = documents[(0, 'protocol-catalog')]['catalog']['published'][0]
    documents[(4, 'cases-ble')]['cases'].append({'id': 'other', 'modelId': '002',
        'workflowSteps': [{'protocolLink': {'source': {**published, 'kind': 'published'}}}]})
    changes = cleanup_documents(documents, '001')
    assert changes[(0, 'protocol-catalog')]['catalog']['published'] == [published]


@pytest.mark.parametrize('fail', [False, True])
def test_cloud_purge_is_atomic_across_all_accounts(tmp_path, monkeypatch, fail):
    hub = Hub(tmp_path)
    try:
        documents = fixture(shared=True)
        for (owner, name), value in documents.items():
            hub.content.put(owner, name, value)
        original_put = hub.content.put
        writes = []
        def put(*args, **kwargs):
            writes.append(args[:2])
            if fail and len(writes) == 2:
                raise OSError('模拟写入失败')
            return original_put(*args, **kwargs)
        monkeypatch.setattr(hub.content, 'put', put)
        protocol = documents[(0, 'protocol-catalog')]
        body = {'revision': protocol['revision'], 'id': protocol['catalog']['recycleBin'][0]['id'], 'confirmed': True}
        if fail:
            with pytest.raises(OSError, match='模拟写入失败'):
                hub.content.protocol_api('purge', body)
            for (owner, name), value in documents.items():
                assert hub.content.get(owner, name) == value
            monkeypatch.setattr(hub.content, 'put', original_put)
        response = hub.content.protocol_api('purge', body)
        assert response['catalog']['recycleBin'][0]['permanent']
        assert response['catalog']['published']
        assert hub.content.get(4, 'cases-ble')['cases'] == []
        assert hub.content.get(3, 'builtin-case-overrides')['drafts'] == [{'modelId': '002', 'caseId': 'same'}]
        assert hub.content.get(2, 'generated-case-drafts')['drafts'][0]['modelId'] == '002'
    finally:
        hub.db.close()


def test_local_purge_can_retry_after_partial_private_file_failure(tmp_path, monkeypatch):
    from pathlib import Path
    documents = fixture()
    paths = {'profiles': tmp_path / 'profiles/device_profiles.json',
             'protocol-catalog': tmp_path / 'profiles/protocol_catalog.json',
             'generated-case-drafts': tmp_path / 'config/generated_case_drafts.json',
             'builtin-case-overrides': tmp_path / 'config/builtin_case_overrides.json'}
    for (_, name), document in documents.items():
        if name in paths:
            paths[name].parent.mkdir(exist_ok=True)
            paths[name].write_text(json.dumps(document), encoding='utf-8')
    custom_path = tmp_path / 'config/custom_cases.json'
    custom_path.write_text(json.dumps({'version': 1, 'mqtt': documents[(0, 'cases-mqtt')], 'ble': documents[(4, 'cases-ble')]}), encoding='utf-8')
    protocol = documents[(0, 'protocol-catalog')]
    body = {'revision': protocol['revision'], 'id': protocol['catalog']['recycleBin'][0]['id'], 'confirmed': True}
    replace = Path.replace
    def fail_once(source, target):
        if target == paths['generated-case-drafts']:
            raise OSError('模拟磁盘故障')
        return replace(source, target)
    monkeypatch.setattr(Path, 'replace', fail_once)
    with pytest.raises(OSError, match='模拟磁盘故障'):
        local_api('purge', body, path=paths['protocol-catalog'])
    assert json.loads(paths['protocol-catalog'].read_text(encoding='utf-8')) == protocol
    monkeypatch.setattr(Path, 'replace', replace)
    response = local_api('purge', body, path=paths['protocol-catalog'])
    assert response['catalog']['recycleBin'][0]['permanent']
    assert not response['catalog']['bindings']
    assert not response['catalog']['published']
    assert not json.loads(paths['generated-case-drafts'].read_text(encoding='utf-8'))['drafts']
    assert json.loads(custom_path.read_text(encoding='utf-8'))['mqtt']['cases'] == [{'id': '002', 'modelId': '002'}]
