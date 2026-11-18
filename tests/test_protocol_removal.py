from copy import deepcopy
import json

import pytest

from automation.cloud_hub import Hub
from automation.device_profiles import load_device_profile_catalog
from automation.feature_execution import require_builtin_review
from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import local_api
from test_protocol_binding_gates import _bound_document


def documents(shared=False):
    protocol = _bound_document('mqtt')
    ble = _bound_document('ble')
    for key in ('drafts', 'published', 'bindings'):
        protocol['catalog'][key].extend(ble['catalog'][key])
    if shared:
        protocol['catalog']['bindings'].append({**deepcopy(protocol['catalog']['bindings'][0]), 'modelId': '002'})
    revision = protocol['catalog']['published'][0]['revisionId']
    rows = [{'modelId': model, 'transport': transport, 'caseId': model + transport,
             'protocolRevisionId': (ble['catalog']['published'][0]['revisionId'] if transport == 'ble'
                 else revision if model == '001' or shared else 'other-revision'), 'review': {'status': 'confirmed'}}
            for model, transport in [('001', 'mqtt'), ('001', 'ble'), ('002', 'mqtt')]]
    return {(0, 'profiles'): load_device_profile_catalog().to_dict(),
        (0, 'protocol-catalog'): protocol,
        (2, 'generated-case-drafts'): {'revision': 1, 'drafts': deepcopy(rows),
            'dangerousCases': {json.dumps([r['modelId'], r['transport'], r['caseId']]): True for r in rows},
            'configurationSupplements': {json.dumps(['001', revision]): {'fields': []}}},
        (3, 'builtin-case-overrides'): {'version': 1, 'drafts': deepcopy(rows)},
        (4, 'cases-mqtt'): {'version': 1, 'cases': [{'id': 'a', 'modelId': '001'}, {'id': 'b', 'modelId': '002'}], 'hiddenCaseIds': []},
        (4, 'cases-ble'): {'version': 1, 'cases': [{'id': 'ble', 'modelId': '001'}], 'hiddenCaseIds': []}}


@pytest.mark.parametrize('shared', [False, True])
@pytest.mark.parametrize('action', ['delete-protocol', 'clear-protocols'])
def test_cloud_protocol_removal_keeps_model_other_transport_and_shared_data(tmp_path, shared, action):
    hub = Hub(tmp_path)
    try:
        source = documents(shared)
        for (owner, name), document in source.items():
            hub.content.put(owner, name, document)
        protocol = source[(0, 'protocol-catalog')]
        reference = protocol['catalog']['bindings'][0]['reference']
        response = hub.content.protocol_api(action, {'revision': protocol['revision'], 'confirmed': True,
            'modelId': '001', 'transport': 'mqtt', 'reference': reference})
        assert hub.content.profiles() == source[(0, 'profiles')]
        assert bool([p for p in response['catalog']['published'] if p['transport'] == 'mqtt']) is shared
        assert len([p for p in response['catalog']['published'] if p['transport'] == 'ble']) == 1
        assert len([b for b in response['catalog']['bindings'] if b['modelId'] == '001']) == 1
        for owner, name in [(2, 'generated-case-drafts'), (3, 'builtin-case-overrides')]:
            assert [(r['modelId'], r['transport']) for r in hub.content.get(owner, name)['drafts']] == [('001', 'ble'), ('002', 'mqtt')]
        assert hub.content.get(4, 'cases-mqtt')['cases'] == [{'id': 'b', 'modelId': '002'}]
        assert hub.content.get(4, 'cases-ble') == source[(4, 'cases-ble')]
        assert hub.content.get(2, 'generated-case-drafts')['configurationSupplements'] == {}
        assert all(json.loads(key)[:2] != ['001', 'mqtt'] for key in hub.content.get(2, 'generated-case-drafts')['dangerousCases'])
        with pytest.raises(CatalogError, match='重新导入'):
            require_builtin_review(response, '001', 'mqtt', 'getConfig.sysInfo')
        require_builtin_review(response, '001', 'ble', 'getConfig.sysInfo')
        require_builtin_review(response, '002', 'mqtt', 'getConfig.sysInfo')
        # Same version can be imported again once the old unshared definition is gone.
        if shared:
            rebound = hub.content.protocol_api('bind', {'revision': response['revision'], 'modelId': '001', 'reference': reference})
        else:
            old = protocol['catalog']['published'][0]
            imported = hub.content.protocol_api('import', {'revision': response['revision'], 'targetModelId': '001',
                'sourceReference': old['sourceReference'], 'fields': old['metadata'],
                'fieldEvidence': old['fieldEvidence'], 'examples': old['examples']})
            confirmed = hub.content.protocol_api('confirm', {'revision': imported['revision'],
                'draftId': imported['draftId'], 'confirmed': True})
            published = hub.content.protocol_api('publish', {'revision': confirmed['revision'],
                'draftId': imported['draftId'], 'confirmationId': confirmed['confirmationId']})
            rebound = hub.content.protocol_api('bind', {'revision': published['revision'], 'modelId': '001', 'reference': published['reference']})
        require_builtin_review(rebound, '001', 'mqtt', 'getConfig.sysInfo')
        assert not any(row['kind'] == 'protocol' for row in rebound['catalog'].get('recycleBin', []))
    finally:
        hub.db.close()


@pytest.mark.parametrize('permanent', [False, True])
def test_deleted_model_can_be_recreated_without_old_bindings_or_reviews(tmp_path, permanent):
    hub = Hub(tmp_path)
    try:
        for (owner, name), document in documents(shared=True).items():
            hub.content.put(owner, name, document)
        current = hub.content.protocol_api('list', {})
        recycled = hub.content.protocol_api('recycle', {'revision': current['revision'], 'confirmed': True,
            'kind': 'model', 'modelId': '001', 'label': '001'})
        if permanent:
            recycled = hub.content.protocol_api('purge', {'revision': recycled['revision'], 'confirmed': True,
                'id': recycled['catalog']['recycleBin'][0]['id']})
        reset = hub.content.protocol_api('reset-model', {'revision': recycled['revision'], 'confirmed': True, 'modelId': '001'})
        assert not any(row['modelId'] == '001' for row in reset['catalog'].get('recycleBin', []))
        assert not any(row['modelId'] == '001' for row in reset['catalog']['bindings'])
        hub.content.profile_api('/api/device-profiles/001/publish', {'draft': {'modelId': '001',
            'templateId': 'BLANK_PROFILE', 'templateVersion': '1', 'protocolTypes': ['mqtt']}}, 'test')
        assert hub.content.profile_api('/api/device-profiles', {}, 'test')['profiles']
        assert all(row['modelId'] == '002' for row in hub.content.get(2, 'generated-case-drafts')['drafts'])
        assert reset['catalog']['published']  # Other model's shared protocol survived.
    finally:
        hub.db.close()


def test_cloud_removal_failure_rolls_back_all_documents(tmp_path, monkeypatch):
    hub = Hub(tmp_path)
    try:
        source = documents()
        for (owner, name), document in source.items():
            hub.content.put(owner, name, document)
        original_put = hub.content.put
        calls = []
        def fail(*args, **kwargs):
            calls.append(args)
            if len(calls) == 2:
                raise OSError('synthetic write failure')
            return original_put(*args, **kwargs)
        monkeypatch.setattr(hub.content, 'put', fail)
        with pytest.raises(OSError):
            hub.content.protocol_api('clear-protocols', {'revision': source[(0, 'protocol-catalog')]['revision'],
                'confirmed': True, 'modelId': '001', 'transport': 'mqtt'})
        for (owner, name), original in source.items():
            assert hub.content.get(owner, name) == original
    finally:
        hub.db.close()


def test_local_clear_and_recreation_use_the_same_cleanup(tmp_path):
    source = documents()
    paths = {'profiles': tmp_path / 'profiles/device_profiles.json',
        'protocol-catalog': tmp_path / 'profiles/protocol_catalog.json',
        'generated-case-drafts': tmp_path / 'config/generated_case_drafts.json',
        'builtin-case-overrides': tmp_path / 'config/builtin_case_overrides.json'}
    for (_, name), document in source.items():
        if name in paths:
            paths[name].parent.mkdir(exist_ok=True)
            paths[name].write_text(json.dumps(document), encoding='utf-8')
    custom = tmp_path / 'config/custom_cases.json'
    custom.write_text(json.dumps({'version': 1, 'mqtt': source[(4, 'cases-mqtt')], 'ble': source[(4, 'cases-ble')]}), encoding='utf-8')
    cleared = local_api('clear-protocols', {'revision': source[(0, 'protocol-catalog')]['revision'],
        'confirmed': True, 'modelId': '001', 'transport': 'mqtt'}, path=paths['protocol-catalog'])
    assert json.loads(paths['profiles'].read_text(encoding='utf-8')) == source[(0, 'profiles')]
    assert [row['transport'] for row in cleared['catalog']['published']] == ['ble']
    assert json.loads(custom.read_text(encoding='utf-8'))['mqtt']['cases'] == [{'id': 'b', 'modelId': '002'}]
    recycled = local_api('recycle', {'revision': cleared['revision'], 'confirmed': True,
        'kind': 'model', 'modelId': '001', 'label': '001'}, path=paths['protocol-catalog'])
    reset = local_api('reset-model', {'revision': recycled['revision'], 'confirmed': True,
        'modelId': '001'}, path=paths['protocol-catalog'])
    assert not reset['catalog'].get('recycleBin')
    assert all((row.get('published') or {}).get('modelId') != '001'
        for row in json.loads(paths['profiles'].read_text(encoding='utf-8'))['profiles'])


def test_shared_definition_referenced_only_by_another_accounts_case_is_protected(tmp_path):
    hub = Hub(tmp_path)
    try:
        source = documents(shared=False)
        reference = source[(0, 'protocol-catalog')]['catalog']['bindings'][0]['reference']
        revision = source[(0, 'protocol-catalog')]['catalog']['published'][0]['revisionId']
        source[(2, 'generated-case-drafts')]['drafts'][-1]['protocolRevisionId'] = revision
        for (owner, name), document in source.items():
            hub.content.put(owner, name, document)
        removed = hub.content.protocol_api('delete-protocol', {'revision': source[(0, 'protocol-catalog')]['revision'],
            'confirmed': True, 'modelId': '001', 'transport': 'mqtt', 'reference': reference})
        assert any(item['revisionId'] == revision for item in removed['catalog']['published'])
        with pytest.raises(CatalogError, match='其他型号或用例'):
            hub.content.protocol_api('delete-protocol', {'revision': removed['revision'],
                'confirmed': True, 'transport': 'mqtt', 'reference': reference})
    finally:
        hub.db.close()


def test_deleting_builtin_protocol_hides_legacy_features_and_cases_only_for_that_transport(tmp_path):
    from automation.management_queries import ManagementIndex
    hub = Hub(tmp_path)
    try:
        response = hub.content.protocol_api('delete-protocol', {'revision': 0, 'confirmed': True,
            'modelId': '001', 'transport': 'mqtt', 'reference': {'kind': 'builtin',
                'adapterId': 'overseas-lock-mqtt', 'transport': 'mqtt', 'version': 'legacy'}})
        index = ManagementIndex({'profiles': hub.content.profiles(), 'protocol-catalog': response})
        assert index.protocol_entries({'modelId': '001', 'transport': 'mqtt'})['total'] == 0
        assert index.features({'modelId': '001', 'transport': 'mqtt'})['total'] == 0
        assert index.case_rows('001', 'mqtt') == []
        assert index.case_rows('001', 'ble')
        assert index.case_rows('002', 'mqtt')
    finally:
        hub.db.close()
