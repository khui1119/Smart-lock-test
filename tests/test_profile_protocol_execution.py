"""Protocol type declarations restrict sending, without granting new execution rights."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation import ble_runtime, device_profile_service, protocol_catalog_service
from automation.device_profiles import DeviceProfileCatalog


def profile_catalog(types):
    document = json.loads((Path(__file__).resolve().parents[1] / "profiles/device_profiles.json").read_text(encoding="utf-8"))
    if types is not None:
        for record in document["profiles"]:
            record["published"]["protocolTypes"] = types
    return DeviceProfileCatalog.from_document(document, strict=True)


@pytest.mark.parametrize("types,allowed", [(None, True), (["mqtt", "ble"], True), (["ble"], False)])
def test_mqtt_type_declaration_checked_before_transport(types, allowed):
    calls = []
    result = device_profile_service.run_mqtt_case_with_profile(
        {"modelId": "001", "caseId": "getConfig.sysInfo"},
        lambda request: calls.append(request) or {"ok": True},
        profile_catalog=profile_catalog(types),
        protocol_catalog_document=protocol_catalog_service.empty_document(),
    )
    assert bool(calls) is allowed
    if not allowed:
        assert result["sent"] is False
        assert result["eligibility"]["source"] == "profile-protocol-types"


@pytest.mark.parametrize("types,allowed", [(None, True), (["mqtt", "ble"], True), (["mqtt"], False)])
def test_ble_type_declaration_uses_server_broadcast_identity(monkeypatch, types, allowed):
    catalog = profile_catalog(types)
    monkeypatch.setattr(ble_runtime, "load_device_profile_catalog", lambda **_: catalog)
    monkeypatch.setattr(protocol_catalog_service, "explicit_binding_for_model", lambda *_: None)
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "offline-type-check", SimpleNamespace(manufacturer_id=2))
    calls = []
    monkeypatch.setattr(ble_runtime, "run_ble_visual_case", lambda request: calls.append(request) or {"ok": True})
    result = ble_runtime.run_ble_visual_case_with_profile({
        "sessionId": "offline-type-check", "modelId": "002", "caseId": "devInfo.queryVersion",
    })
    assert bool(calls) is allowed
    assert result["eligibility"]["modelId"] == "001"
    if not allowed:
        assert result["sent"] is False
        assert result["eligibility"]["source"] == "profile-protocol-types"
