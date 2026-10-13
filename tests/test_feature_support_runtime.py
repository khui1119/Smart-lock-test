from dataclasses import replace
from types import SimpleNamespace

import pytest

from automation import ble_runtime, device_profile_service
from automation.device_profiles import CapabilityStatus, load_device_profile_catalog
from automation.feature_execution import decorate_cases, effective_profile, prepare_mqtt
from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import empty_document
from test_feature_revisions import feature, publish, call


@pytest.fixture
def profiles():
    return {p.model_id: p for p in load_device_profile_catalog(strict=True).list_published()}


def test_published_support_is_scoped_and_keeps_unrelated_capability_unknown(profiles):
    body, definition = feature(empty_document(), profiles)
    document, _ = publish(empty_document(), profiles, body, definition)
    profile = replace(profiles["001"], capabilities={**profiles["001"].capabilities,
                      "configuration.read": CapabilityStatus.UNKNOWN, "unrelated": CapabilityStatus.UNKNOWN})
    effective = effective_profile(document, profile, "mqtt")
    assert effective.capabilities["configuration.read"] == CapabilityStatus.SUPPORTED
    assert effective.capabilities["unrelated"] == CapabilityStatus.UNKNOWN
    assert profile.capabilities["configuration.read"] == CapabilityStatus.UNKNOWN
    assert effective_profile(document, profile, "ble") is profile
    _, cases = decorate_cases(document, "001", "mqtt", {}, [{"id": "getConfig"}])
    assert cases[0]["protocolCapabilities"] == {"configuration.read": "supported"}


@pytest.mark.parametrize("transport", ["mqtt", "ble"])
def test_unsupported_publication_blocks_transport_and_shared_readback(monkeypatch, profiles, transport):
    body, definition = feature(empty_document(), profiles, transport)
    definition["supportStatus"] = "unsupported"
    document, _ = publish(empty_document(), profiles, body, definition)
    case_id = definition["operationVariants"][0]["id"]
    calls = []
    if transport == "mqtt":
        result = device_profile_service.run_mqtt_case_with_profile(
            {"modelId": "001", "caseId": case_id, "cmd": "getConfig"},
            lambda request: calls.append(request), protocol_catalog_document=document)
        related = "setConfig.soundOn"
    else:
        from automation import protocol_catalog_service
        monkeypatch.setattr(protocol_catalog_service, "local_api", lambda *args, **kwargs: document)
        monkeypatch.setattr(ble_runtime, "run_ble_visual_case", lambda request: calls.append(request))
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS["feature-offline-test"] = SimpleNamespace(manufacturer_id=profiles["001"].manufacturer_id)
        try:
            result = ble_runtime.run_ble_visual_case_with_profile({"sessionId": "feature-offline-test", "caseId": case_id})
        finally:
            with ble_runtime.BLE_SESSIONS_LOCK:
                ble_runtime.BLE_SESSIONS.pop("feature-offline-test", None)
        related = "control.unlock"
    assert result["sent"] is False and not calls
    _, cases = decorate_cases(document, "001", transport, {}, [{"id": related}])
    assert cases[0]["needsProtocolReview"]
    assert not decorate_cases(document, "002", transport, {}, [{"id": related}])[1][0]["needsProtocolReview"]


def test_loaded_name_snapshot_survives_rollback_and_forged_revision_is_rejected(profiles):
    body, definition = feature(empty_document(), profiles)
    definition["operationVariants"][0]["label"] = "历史审核名称"
    document, published = publish(empty_document(), profiles, body, definition)
    reference = {"revisionId": published["featureRelease"]["revisionId"]}
    document, _ = call(document, "rollback-feature", {**body, "revision": document["revision"], "revisionId": ""}, profiles)
    _, selected = prepare_mqtt({"caseId": "getConfig", "protocolRevision": reference}, document, "001")
    assert selected["operation"]["label"] == "历史审核名称"
    with pytest.raises(CatalogError):
        prepare_mqtt({"caseId": "getConfig", "protocolRevision": {"revisionId": "forged"}}, document, "001")


def test_ble_preview_pending_fields_have_the_same_shape_as_ui_contract():
    from automation.ble_frame_preview import preview_frames
    frames = preview_frames({"commandHex": "0x07", "dataHex": "0300"}, {"commandHex": "0x07", "statusHex": "0x00"})
    assert frames["requestFrame"]["hex"]
    assert frames["requestFrame"]["pending"] == []
    assert isinstance(frames["responseFrame"]["pending"], list)
    assert "待确认" not in frames["requestFrame"]["hex"]
    assert not frames["responseFrame"]["hex"]


def test_feature_publication_cannot_silently_drop_builtin_operations(profiles):
    body, definition = feature(empty_document(), profiles, "ble", "configuration.auto_unlock")
    assert len(definition["operationVariants"]) > 1
    definition["operationVariants"].pop()
    document, saved = call(empty_document(), "save-feature-draft", {**body, "revision": 0, "definition": definition}, profiles)
    with pytest.raises(CatalogError, match="功能操作增删"):
        call(document, "confirm-feature", {**body, "revision": document["revision"], "draftId": saved["draftId"], "confirmed": True}, profiles)
