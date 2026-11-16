from copy import deepcopy
import json

import pytest

from automation.cloud_hub import Hub
from automation.cloud_model_transfer import apply_import, merge_documents, plan_import
from automation.protocol_catalog_service import empty_document
from test_protocol_feature_drafts import _published_catalog


def bundle():
    return {'schemaVersion': 1, 'documents': {
        'profiles': {'schemaVersion': 1, 'profiles': []},
        'protocol-catalog': empty_document(),
        'generated-case-drafts': {'schemaVersion': 1, 'revision': 0, 'drafts': []},
        'builtin-case-overrides': {'version': 1, 'drafts': []},
        'cases-mqtt': {'cases': [], 'hiddenCaseIds': []},
        'cases-ble': {'cases': [], 'hiddenCaseIds': []},
    }}


def test_import_preserves_other_owners_and_accounts_and_is_idempotent(tmp_path):
    hub = Hub(tmp_path)
    try:
        hub.add_user('admin', 'test-only', 'admin')
        hub.add_user('other', 'test-only', 'user')
        hub.content.put(2, 'generated-case-drafts', {'keep': 'other-account'})
        hub.content.put(1, 'preferences', {'keep': 'connection-settings'})
        accounts = [dict(row) for row in hub.db.execute('SELECT * FROM users')]
        data = bundle()
        planned = plan_import(hub.content, data, 1)
        assert hub.content.get(0, 'protocol-catalog') is None
        backup = apply_import(hub.content, planned)
        assert backup.is_file()
        assert not plan_import(hub.content, data, 1)
        assert hub.content.get(2, 'generated-case-drafts') == {'keep': 'other-account'}
        assert hub.content.get(1, 'preferences') == {'keep': 'connection-settings'}
        assert [dict(row) for row in hub.db.execute('SELECT * FROM users')] == accounts
    finally:
        hub.db.close()


def test_mid_import_failure_rolls_back_all_documents_and_retains_encrypted_backup(tmp_path, monkeypatch):
    hub = Hub(tmp_path)
    try:
        hub.content.put(0, 'profiles', {'keep': 'original'})
        hub.content.put(1, 'generated-case-drafts', {'keep': 'old'})
        before = [dict(row) for row in hub.db.execute('SELECT * FROM cloud_documents ORDER BY owner,name')]
        put = hub.content.put
        def fail(owner, name, value, **kwargs):
            if name == 'generated-case-drafts':
                raise RuntimeError('simulated write failure')
            put(owner, name, value, **kwargs)
        monkeypatch.setattr(hub.content, 'put', fail)
        with pytest.raises(RuntimeError):
            apply_import(hub.content, [(0, 'profiles', {'large': 'x' * 600000}),
                                       (1, 'generated-case-drafts', {'new': True})])
        after = [dict(row) for row in hub.db.execute('SELECT * FROM cloud_documents ORDER BY owner,name')]
        assert before == after
        backup = next((tmp_path / 'import-backups').glob('*/documents.json'))
        assert 'original' not in backup.read_text(encoding='utf-8')
        assert len(json.loads(backup.read_text(encoding='utf-8'))['rows']) == 2
    finally:
        hub.db.close()


def test_published_version_conflict_is_not_overwritten_and_remote_drafts_remain():
    incoming, _ = _published_catalog()
    existing = deepcopy(incoming)
    existing['catalog']['published'][0]['sourceReference'] = 'different-original-document'
    with pytest.raises(ValueError, match='版本冲突'):
        merge_documents(existing, incoming, 'protocol-catalog')
    remote = empty_document()
    remote['catalog']['protocolTypes'].append({'id': 'remote', 'displayName': 'Remote'})
    result = merge_documents(remote, incoming, 'protocol-catalog')
    assert any(row['id'] == 'remote' for row in result['catalog']['protocolTypes'])
    assert len(result['catalog']['published']) == 1
