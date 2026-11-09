import copy
import pytest

from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import empty_document, operate, local_api
from automation.device_profiles import load_device_profile_catalog
from automation.device_profile_service import device_profile_catalog_payload
from automation.catalog_recycle import is_deleted
from automation.feature_execution import require_builtin_review, decorate_cases


@pytest.fixture
def profiles():
    return {p.model_id: p for p in load_device_profile_catalog().list_published()}


def recycle(document, profiles, **target):
    return operate(document, "recycle", {"revision": document["revision"], "confirmed": True,
        "modelId": "001", "label": "测试项目", **target}, profiles=profiles, model_ids=set(profiles))[0]


def test_model_cascade_masks_only_selected_model_and_restore_keeps_all_definitions(profiles):
    original = empty_document()
    document = recycle(original, profiles, kind="model")
    assert original == empty_document()
    assert is_deleted(document, "001", "feature", "mqtt", "configuration.read")
    assert is_deleted(document, "001", "case", "ble", "anything")
    assert not is_deleted(document, "002")
    payload = device_profile_catalog_payload(load_device_profile_catalog(), document)
    assert not any(p["modelId"] == "001" for p in payload["profiles"] + payload["templates"])
    with pytest.raises(CatalogError, match="回收站"):
        require_builtin_review(document, "001", "mqtt", "getConfig.sysInfo")
    restored, _ = operate(document, "restore", {"revision": document["revision"], "id": document["catalog"]["recycleBin"][0]["id"], "confirmed": True})
    assert restored["catalog"] == original["catalog"]


def test_case_recycle_persists_and_blocks_stale_execution_without_touching_other_models(tmp_path):
    path = tmp_path / "protocol.json"
    deleted = local_api("recycle", {"revision": 0, "confirmed": True, "kind": "case", "modelId": "001",
        "transport": "mqtt", "itemId": "getConfig.sysInfo", "label": "查询配置"}, path=path)
    assert local_api("list", path=path)["catalog"] == deleted["catalog"]
    with pytest.raises(CatalogError, match="回收站"):
        require_builtin_review(deleted, "001", "mqtt", "getConfig.sysInfo")
    require_builtin_review(deleted, "002", "mqtt", "getConfig.sysInfo")
    presets, cases = decorate_cases(deleted, "001", "mqtt", {"getConfig.sysInfo": {}}, [{"id": "getConfig.sysInfo"}])
    assert not presets and not cases
    with pytest.raises(CatalogError, match="其他页面"):
        local_api("restore", {"revision": 0, "confirmed": True, "id": deleted["catalog"]["recycleBin"][0]["id"]}, path=path)


def test_confirmation_required_and_unknown_model_rejected(profiles):
    with pytest.raises(CatalogError, match="明确确认"):
        operate(empty_document(), "recycle", {"revision": 0, "kind": "model", "modelId": "001"}, profiles=profiles)
    with pytest.raises(CatalogError, match="现有型号"):
        recycle(empty_document(), profiles, kind="model", modelId="NO_SUCH_MODEL")


def test_feature_delete_blocks_shared_readback_and_can_be_restored(profiles):
    document = recycle(empty_document(), profiles, kind="feature", transport="mqtt", itemId="configuration.read",
                       source={"kind": "builtin", "adapterId": "overseas-lock-mqtt", "version": "legacy"})
    assert document["catalog"]["recycleBin"][0]["operationIds"]
    with pytest.raises(CatalogError):
        require_builtin_review(document, "001", "mqtt", "setConfig.someSetting")
    with pytest.raises(CatalogError, match="回收站"):
        operate(document, "feature-definition", {"modelId": "001", "transport": "mqtt", "featureId": "configuration.read"}, profiles=profiles, model_ids=set(profiles))
    require_builtin_review(document, "002", "mqtt", "setConfig.someSetting")


def test_model_restore_keeps_individually_deleted_children_deleted(profiles):
    document = recycle(empty_document(), profiles, kind="case", transport="ble", itemId="case-a")
    child = copy.deepcopy(document["catalog"]["recycleBin"][0])
    document = recycle(document, profiles, kind="model")
    with pytest.raises(CatalogError, match="回收站"):
        operate(document, "restore", {"revision": document["revision"], "id": child["id"], "confirmed": True})
    document, _ = operate(document, "restore", {"revision": document["revision"], "id": document["catalog"]["recycleBin"][1]["id"], "confirmed": True})
    assert document["catalog"]["recycleBin"] == [child]


@pytest.mark.parametrize("model_id", ["001", ""])
def test_draft_delete_restore_preserves_content_and_revokes_confirmation(profiles, model_id):
    from automation.protocol_catalog import ProtocolCatalog, import_draft
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual:test",
        fields={"displayName": "离线草稿", "transport": "mqtt"}, field_evidence={}, target_model_id=model_id)
    original = empty_document()
    original["catalog"] = catalog.to_dict()
    original["catalog"]["drafts"][0]["confirmationId"] = "old-confirmation"
    before = copy.deepcopy(original)
    deleted = recycle(original, profiles, kind="draft", itemId=draft_id, modelId="wrong-client-model")
    assert original == before
    assert deleted["catalog"]["drafts"] == []
    assert deleted["catalog"]["published"] == before["catalog"]["published"]
    assert deleted["catalog"]["bindings"] == before["catalog"]["bindings"]
    entry = deleted["catalog"]["recycleBin"][0]
    assert entry["modelId"] == model_id
    for action in ("validate", "edit", "confirm", "publish"):
        with pytest.raises(CatalogError, match="草稿不存在"):
            operate(deleted, action, {"draftId": draft_id, "revision": deleted["revision"], "confirmed": True,
                "fields": {}, "fieldEvidence": {}, "confirmationId": "old-confirmation"}, profiles=profiles)
    with pytest.raises(CatalogError, match="其他页面"):
        operate(deleted, "restore", {"revision": 0, "confirmed": True, "id": entry["id"]})
    restored, _ = operate(deleted, "restore", {"revision": deleted["revision"], "confirmed": True, "id": entry["id"]})
    expected = copy.deepcopy(before["catalog"]["drafts"][0]); expected["confirmationId"] = ""
    assert restored["catalog"]["drafts"] == [expected]
    assert not restored["catalog"].get("recycleBin")
    with pytest.raises(CatalogError, match="不存在"):
        recycle(restored, profiles, kind="draft", itemId="published-or-missing-id")


def test_restoring_draft_does_not_overwrite_new_draft(profiles):
    from automation.protocol_catalog import ProtocolCatalog, import_draft
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual:test", fields={}, field_evidence={})
    document = empty_document(); document["catalog"] = catalog.to_dict()
    deleted = recycle(document, profiles, kind="draft", itemId=draft_id)
    newer, _ = import_draft(ProtocolCatalog.from_dict(deleted["catalog"]), source_reference="manual:test", fields={}, field_evidence={})
    deleted["catalog"] = newer.to_dict()
    with pytest.raises(CatalogError, match="不能覆盖"):
        operate(deleted, "restore", {"revision": deleted["revision"], "confirmed": True, "id": newer.recycle_bin[0]["id"]})


def purge(document, entry_id):
    return operate(document, 'purge', {'revision':document['revision'], 'id':entry_id, 'confirmed':True})[0]


def test_permanent_case_delete_survives_reload_and_cannot_restore(tmp_path):
    path = tmp_path / 'catalog.json'
    doc = local_api('recycle', {'revision':0, 'confirmed':True, 'kind':'case', 'modelId':'001',
        'transport':'mqtt', 'itemId':'getConfig.sysInfo', 'label':'配置'}, path=path)
    entry_id = doc['catalog']['recycleBin'][0]['id']
    with pytest.raises(CatalogError, match='明确确认'):
        local_api('purge', {'revision':doc['revision'], 'id':entry_id}, path=path)
    with pytest.raises(CatalogError, match='其他页面'):
        local_api('purge', {'revision':0, 'confirmed':True, 'id':entry_id}, path=path)
    deleted = local_api('purge', {'revision':doc['revision'], 'confirmed':True, 'id':entry_id}, path=path)
    assert local_api('list', path=path)['catalog'] == deleted['catalog']
    assert deleted['catalog']['recycleBin'][0]['permanent'] is True
    for action in ('restore', 'purge'):
        with pytest.raises(CatalogError, match='彻底删除'):
            operate(deleted, action, {'revision':deleted['revision'], 'confirmed':True, 'id':entry_id})
    with pytest.raises(CatalogError, match='彻底删除'):
        require_builtin_review(deleted, '001', 'mqtt', 'getConfig.sysInfo')
    require_builtin_review(deleted, '002', 'mqtt', 'getConfig.sysInfo')
    presets, cases = decorate_cases(deleted, '001', 'mqtt', {'getConfig.sysInfo':{}}, [{'id':'getConfig.sysInfo'}])
    assert not presets and not cases


def test_purged_draft_discards_recovery_content(profiles):
    from automation.protocol_catalog import ProtocolCatalog, import_draft
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference='manual:erase-me', fields={}, field_evidence={})
    document = empty_document(); document['catalog'] = catalog.to_dict()
    deleted = recycle(document, profiles, kind='draft', itemId=draft_id)
    entry_id = deleted['catalog']['recycleBin'][0]['id']
    deleted = purge(deleted, entry_id)
    assert not deleted['catalog'].get('recycleBin')
    assert not deleted['catalog']['drafts']
    assert 'erase-me' not in str(deleted)
    with pytest.raises(CatalogError, match='不存在'):
        operate(deleted, 'restore', {'revision':deleted['revision'], 'confirmed':True, 'id':entry_id})


def test_purging_model_discards_owned_drafts_and_prevents_child_restore(profiles):
    from automation.protocol_catalog import ProtocolCatalog, import_draft
    catalog = ProtocolCatalog()
    for model in ('001', '002', ''):
        catalog, _ = import_draft(catalog, source_reference='manual:'+model, fields={}, field_evidence={}, target_model_id=model)
    document = empty_document(); document['catalog'] = catalog.to_dict()
    document = recycle(document, profiles, kind='case', transport='ble', itemId='devInfo.queryStatus')
    child_id = document['catalog']['recycleBin'][0]['id']
    document = recycle(document, profiles, kind='model')
    deleted = purge(document, document['catalog']['recycleBin'][-1]['id'])
    assert all(row['permanent'] for row in deleted['catalog']['recycleBin'])
    assert {d['targetModelId'] for d in deleted['catalog']['drafts']} == {'002', ''}
    assert is_deleted(deleted, '001') and not is_deleted(deleted, '002')
    with pytest.raises(CatalogError, match='彻底删除'):
        operate(deleted, 'restore', {'revision':deleted['revision'], 'confirmed':True, 'id':child_id})


def test_purged_feature_keeps_readback_guard(profiles):
    document = recycle(empty_document(), profiles, kind='feature', transport='mqtt', itemId='configuration.read',
        source={'kind':'builtin','adapterId':'overseas-lock-mqtt','version':'legacy'})
    deleted = purge(document, document['catalog']['recycleBin'][0]['id'])
    assert deleted['catalog']['recycleBin'][0]['operationIds']
    with pytest.raises(CatalogError):
        require_builtin_review(deleted, '001', 'mqtt', 'setConfig.someSetting')
