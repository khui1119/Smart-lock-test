from copy import deepcopy
import json

import pytest

from automation.cloud_hub import Hub
from automation.generated_case_draft_service import empty_document, operate
from automation.management_queries import ManagementIndex, ManagementCache
from test_protocol_binding_gates import _bound_document
from test_cloud_transport import cloud, browser, call, login


def documents(hub, count=45):
    protocol = _bound_document('mqtt')
    reference = protocol['catalog']['published'][0]
    _, result = operate(empty_document(), 'generate', {'revision': 0, 'modelId': '001',
        'reference': {k: reference[k] for k in ('adapterId', 'transport', 'version')}}, protocol_document=protocol)
    original = result['drafts'][0]
    drafts = [{**deepcopy(original), 'caseId': f'page-{i}', 'title': f'分页用例 {i}',
               'request': {'large': 'x' * 5000}, 'reviewRequirements': ['预期待补充']} for i in range(count)]
    return {'profiles': hub.profiles() if hasattr(hub, 'profiles') else hub.content.profiles(),
            'protocol-catalog': protocol, 'generated-case-drafts': {'schemaVersion': 1, 'revision': 1, 'drafts': drafts}}


def test_lists_page_on_server_and_detail_is_loaded_separately(tmp_path):
    hub = Hub(tmp_path)
    try:
        index = ManagementIndex(documents(hub))
        q = {'modelId': '001', 'transport': 'mqtt', 'q': '分页用例', 'pageSize': '20'}
        pages = [index.dispatch('cases', {**q, 'page': str(n)}) for n in (1, 2, 3)]
        assert [len(p['items']) for p in pages] == [20, 20, 5]
        assert all(p['total'] == 45 for p in pages)
        ids = [row['id'] for p in pages for row in p['items']]
        assert len(set(ids)) == 45
        assert ids == [f'page-{i}' for i in range(45)]
        assert all('request' not in row['raw'] and 'expectedResponse' not in row['raw'] for p in pages for row in p['items'])
        assert len(json.dumps(pages[0])) < 25000
        detail = index.dispatch('case', {**q, 'caseId': 'page-20', 'kind': 'generated'})
        assert detail['item']['raw']['request']['large'] == 'x' * 5000
        assert index.dispatch('cases', {**q, 'q': '分页用例 44'})['total'] == 1
        assert index.dispatch('cases', {**q, 'modelId': '002'})['total'] == 0
        assert index.dispatch('cases', {**q, 'transport': 'ble'})['total'] == 0
        assert index.dispatch('cases', {**q, 'review': 'reviewed'})['total'] == 0
        assert index.dispatch('cases', {**q, 'page': '999'})['page'] == 3
        assert index.dispatch('cases', {**q, 'pageSize': '999'})['pageSize'] == 100
        with pytest.raises(ValueError):
            index.dispatch('cases', {**q, 'page': 'invalid'})
    finally:
        hub.db.close()


def test_management_index_does_not_run_execution_closure_checks(tmp_path, monkeypatch):
    hub = Hub(tmp_path)
    try:
        def unexpected(*args, **kwargs):
            raise AssertionError('list must not calculate execution closure')
        monkeypatch.setattr('automation.imported_case_closure.closure_plan', unexpected)
        index = ManagementIndex(documents(hub, 150))
        first = index.dispatch('cases', {'modelId': '001', 'transport': 'mqtt', 'q': '分页用例'})
        monkeypatch.setattr('automation.generated_case_draft_service._validate_review', unexpected)
        second = index.dispatch('cases', {'modelId': '001', 'transport': 'mqtt', 'q': '分页用例', 'page': 2})
        assert first['total'] == second['total'] == 150
        assert len(second['items']) == 20
    finally:
        hub.db.close()


def test_cloud_read_model_invalidates_on_personal_and_shared_writes(tmp_path):
    hub = Hub(tmp_path)
    try:
        fixture = documents(hub, 3)
        hub.content.put(0, 'protocol-catalog', fixture['protocol-catalog'])
        hub.content.put(1, 'generated-case-drafts', fixture['generated-case-drafts'])
        q = {'modelId': '001', 'transport': 'mqtt', 'q': '分页用例'}
        assert hub.content.management_query(1, 'cases', q)['total'] == 3
        assert hub.content.management_query(2, 'cases', q)['total'] == 0
        new = deepcopy(fixture['generated-case-drafts'])
        new['drafts'][0]['title'] = '新的名称'
        new['revision'] += 1
        hub.content.put(1, 'generated-case-drafts', new)
        assert hub.content.management_query(1, 'cases', q)['total'] == 2
        # Shared tombstones invalidate every owner's cached index.
        protocol = fixture['protocol-catalog']
        protocol['catalog']['recycleBin'] = [{'modelId': '001', 'kind': 'model', 'id': 'deleted', 'label': 'test', 'deletedAt': '2026-11-16T00:00:00Z'}]
        hub.content.put(0, 'protocol-catalog', protocol)
        assert hub.content.management_query(1, 'cases', q)['total'] == 0
    finally:
        hub.db.close()


def test_protocol_navigation_omits_examples_and_evidence(tmp_path):
    hub = Hub(tmp_path)
    try:
        index = ManagementIndex(documents(hub))
        summary = index.dispatch('navigation', {})
        assert 'capabilityCatalog' not in summary and 'templates' not in summary
        p = summary['catalog']['published'][0]
        assert set(p['metadata']) <= {'displayName'}
        assert 'examples' not in p and 'fieldEvidence' not in p
        page = index.dispatch('protocols', {'modelId': '001', 'transport': 'mqtt'})
        assert page['total'] == 1
        detail = index.dispatch('protocol', {'kind': 'published', **{k: p[k] for k in ('adapterId', 'transport', 'version')}})
        assert detail['item'] == index.catalog['published'][0]
    finally:
        hub.db.close()


def test_management_http_stays_authenticated_and_cloud_owned(cloud):
    hub, url = cloud
    client = browser()
    assert call(client, url + '/api/management/context')[0] == 401
    login(client, url)
    status, body, _ = call(client, url + '/api/management/cases?modelId=001&transport=mqtt&pageSize=5')
    assert status == 200
    assert len(json.loads(body)['items']) == 5
    assert not hub.jobs


def test_read_model_cache_is_bounded_and_responses_cannot_mutate_it(tmp_path):
    hub = Hub(tmp_path)
    try:
        fixture = documents(hub, 1)
        cache = ManagementCache()
        first = cache.query(1, 'a', lambda: fixture, 'navigation', {})
        first['catalog']['published'].clear()
        assert cache.query(1, 'a', lambda: None, 'navigation', {})['catalog']['published']
        for owner in range(2, 12):
            cache.query(owner, 'a', lambda: fixture, 'navigation', {})
        assert len(cache.entries) == 8 and 1 not in cache.entries
    finally:
        hub.db.close()
