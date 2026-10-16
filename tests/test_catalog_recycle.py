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
