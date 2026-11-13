from __future__ import annotations

from pathlib import Path

import ble_protocol
import pytest

from automation.ble_runtime import (
    ble_case_eligibility,
    build_ble_message,
    run_ble_visual_case_with_profile,
)
from automation.case_definitions import (
    BLE_EVENT_PRESETS,
    BLE_PRESETS,
    SUPPORTED_BLE_CASE_IDS,
    list_ble_cases,
)
from automation.device_profile_service import mqtt_case_eligibility


ROOT = Path(__file__).resolve().parents[1]


def test_ble_catalog_is_exactly_the_confirmed_protocol_scope():
    assert {item["id"] for item in list_ble_cases()} == set(SUPPORTED_BLE_CASE_IDS)
    assert not (set(BLE_EVENT_PRESETS) & set(SUPPORTED_BLE_CASE_IDS))


def test_sn_and_auth_key_are_query_only():
    assert BLE_PRESETS["config.querySn"]["tlv"] == [{"tag": 0x01, "valueHex": ""}]
    assert BLE_PRESETS["config.queryAuthKey"]["tlv"] == [{"tag": 0x0F, "valueHex": ""}]
    assert not any("setSn" in case_id or "setAuthKey" in case_id for case_id in BLE_PRESETS)


def test_confirmed_mutations_use_documented_tlv_shapes():
    assert BLE_PRESETS["config.setBleAdvertise"]["tlv"] == [
        {"tag": 0x08, "valueHex": "E803D007"}
    ]
    assert BLE_PRESETS["bind.bindApp"]["tlv"] == [{"tag": 0x01, "value": 0x22}]
    assert BLE_PRESETS["bind.unbindApp"]["tlv"] == [{"tag": 0x01, "value": 0x20}]


@pytest.mark.parametrize(
    "case_id",
    ["control.unlock", "net.configWifiMqtt", "custom.ble.saved", "event.alarm"],
)
def test_removed_ble_cases_are_rejected_before_transport(case_id, monkeypatch, tmp_path):
    from automation import custom_case_catalog
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "custom_cases.json")
    request = {
        "caseId": case_id,
        "cmd": "06",
        "customBlePreset": {"command": "06", "dataHex": "010101"},
    }
    eligibility = ble_case_eligibility(request)
    assert eligibility["sendAllowed"] is False
    assert eligibility["source"] == "server-allowlist"
    with pytest.raises(ble_protocol.ProtocolError, match="不受支持"):
        build_ble_message(request)
    result = run_ble_visual_case_with_profile(request)
    assert result["sent"] is False
    assert result["eligibility"]["source"] == "server-allowlist"


@pytest.mark.parametrize("model_id", ["004", "K004", "004_FP", "K004_FP"])
def test_removed_mqtt_models_are_rejected_before_transport(model_id):
    result = mqtt_case_eligibility({"caseId": "getConfig.sysInfo", "modelId": model_id})
    assert result["sendAllowed"] is False
    assert result["source"] == "server-allowlist"


def test_mqtt_selector_uses_published_protocol_types_but_consistency_keeps_hardware_scope():
    manager = ROOT.joinpath("web", "device-profile-manager.mjs").read_text(encoding="utf-8")
    consistency = ROOT.joinpath("web", "consistency.mjs").read_text(encoding="utf-8")
    assert "effectiveProtocolTypes(profile, protocolCatalog.catalog || {}).includes('mqtt')" in manager
    assert '["001", "002"].includes(model)' in consistency


def test_ble_custom_entry_and_model_scoped_resource_controls_are_available():
    app = ROOT.joinpath("web", "app.js").read_text(encoding="utf-8")
    assert 'fields.bleOpenCustomCaseDialog.classList.toggle("hidden", mqttMode)' in app
    assert 'state.cases = [...state.bleSourceCases, ...customCases, ...generatedAutomationCases(' in app
    assert '!type1Case || !deviceProfileManager.evaluateCase(type1Case).sendAllowed' in app
    assert '!type2Case || !deviceProfileManager.evaluateCase(type2Case).sendAllowed' in app
