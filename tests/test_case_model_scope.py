from types import SimpleNamespace

import pytest

from automation import builtin_case_overrides, custom_case_catalog, device_profile_service, ble_runtime
from automation.generated_case_draft_service import empty_document, operate
from automation.protocol_catalog import CatalogError
from automation.cloud_hub import Hub, HubError, HubHandler
from test_protocol_binding_gates import _bound_document


def test_manual_catalog_keeps_legacy_cases_unassigned_and_saves_model_id(monkeypatch, tmp_path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "cases.json")
    result = custom_case_catalog.save_custom_case_catalog({"protocol": "mqtt", "catalog": {"cases": [
        {"id": "custom.mqtt.legacy", "title": "legacy", "cmd": "read"},
        {"id": "custom.mqtt.002", "title": "model 002", "cmd": "read", "modelId": "002"},
    ]}})
    cases = result["catalog"]["cases"]
    assert [item["modelId"] for item in cases] == ["", "002"]
    assert custom_case_catalog.matching_custom_case("mqtt", cases[0]["id"], "001") is None
    assert custom_case_catalog.matching_custom_case("mqtt", cases[1]["id"], "002")["modelId"] == "002"


def test_mqtt_manual_model_gate_blocks_unassigned_and_mismatch_without_transport(monkeypatch, tmp_path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "cases.json")
    custom_case_catalog.save_custom_case_catalog({"protocol": "mqtt", "catalog": {"cases": [
        {"id": "custom.mqtt.read", "title": "read", "cmd": "read", "modelId": "001"},
        {"id": "custom.mqtt.old", "title": "old", "cmd": "read"},
    ]}})
    for case_id, model in (("custom.mqtt.old", "001"), ("custom.mqtt.read", "002")):
        result = device_profile_service.mqtt_case_eligibility({"caseId": case_id, "modelId": model,
                                                               "cmd": "read", "data": None})
        assert result["sendAllowed"] is False
        assert result["source"] == "manual-case-model"


def test_ble_custom_execution_requires_saved_case_model_to_match_broadcast(monkeypatch, tmp_path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "cases.json")
    case = custom_case_catalog.save_custom_case_catalog({"protocol": "ble", "catalog": {"cases": [
        {"id": "custom.ble.read", "title": "read", "command": "07", "dataHex": "1600", "modelId": "002"},
    ]}})["catalog"]["cases"][0]
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "offline", SimpleNamespace(manufacturer_id=0x0002))
    monkeypatch.setattr(ble_runtime, "run_ble_visual_case", lambda _request: pytest.fail("blocked case reached transport"))
    request = {"caseId": case["id"], "modelId": "002", "sessionId": "offline", "customBlePreset": case}
    result = ble_runtime.run_ble_visual_case_with_profile(request)
    assert result["sent"] is False and result["status"] == "blocked"
    assert "不匹配" in result["error"]


def test_ble_cloud_executor_catalog_is_used_only_when_trusted_context_is_set(monkeypatch, tmp_path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "empty-local-cases.json")
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "offline", SimpleNamespace(manufacturer_id=0x0002))
    case = {"id": "custom.ble.cloud", "modelId": "001", "title": "cloud case", "caseType": "single", "command": 7,
            "dataHex": "1600", "expectedStatus": "0x00", "expectedDataHex": ""}
    request = {"caseId": case["id"], "modelId": "001", "sessionId": "offline",
               "customBlePreset": case, "_cloudCustomCaseCatalog": {"cases": [case], "hiddenCaseIds": []},
               "_trustedCloudCatalog": True}
    assert ble_runtime.ble_case_eligibility(request)["sendAllowed"] is True
    request["_trustedCloudCatalog"] = False
    assert ble_runtime.ble_case_eligibility(request)["sendAllowed"] is False


def test_cloud_ble_dispatch_checks_user_catalog_before_executor_dispatch(tmp_path):
    hub = Hub(tmp_path)
    try:
        hub.add_user("case-owner", "synthetic-test-password")
        hub.content.put(1, "cases-ble", {"version": 1, "cases": [
            {"id": "custom.ble.saved", "modelId": "002", "title": "saved", "caseType": "single",
             "command": 7, "dataHex": "1600", "expectedStatus": "0x00", "expectedDataHex": ""},
        ], "hiddenCaseIds": []})
        handler = object.__new__(HubHandler)
        handler.server = SimpleNamespace(hub=hub)
        with pytest.raises(HubError, match="型号不匹配"):
            handler.managed_api(1, "/api/ble/run", "POST", {
                "caseId": "custom.ble.saved", "modelId": "001", "customBlePreset": {"command": 7},
            })
    finally:
        hub.db.close()


def test_builtin_override_draft_is_model_scoped_and_does_not_change_preset(monkeypatch, tmp_path):
    from automation.cases import COMMAND_PRESETS
    monkeypatch.setattr(builtin_case_overrides, "PATH", tmp_path / "overrides.json")
    before = COMMAND_PRESETS["getConfig.sysInfo"]["data"]
    saved = builtin_case_overrides.save_draft({
        "transport": "mqtt", "modelId": "001", "caseId": "getConfig.sysInfo",
        "request": {"data": "changed"}, "expected": {"code": "000000"},
    })
    assert saved["draft"]["status"] == "pending-review"
    assert builtin_case_overrides.list_drafts()["drafts"] == [saved["draft"]]
    assert COMMAND_PRESETS["getConfig.sysInfo"]["data"] == before
    with pytest.raises(ValueError, match="型号"):
        builtin_case_overrides.save_draft({
            "transport": "mqtt", "modelId": "999", "caseId": "getConfig.sysInfo",
            "request": {}, "expected": {},
        })


def test_cloud_builtin_override_drafts_are_private_per_user(tmp_path):
    hub = Hub(tmp_path)
    try:
        hub.add_user("override-owner", "synthetic-test-password")
        body = {"transport": "ble", "modelId": "001", "caseId": "config.queryAlerts",
                "request": {"dataHex": "1601"}, "expected": {"status": "0x00"}}
        saved = hub.content.builtin_case_override_api(1, body)
        assert saved["draft"]["status"] == "pending-review"
        assert hub.content.builtin_case_override_api(1, None)["drafts"] == [saved["draft"]]
        assert hub.content.builtin_case_override_api(2, None)["drafts"] == []
    finally:
        hub.db.close()


def test_generated_drafts_are_scoped_by_model_and_legacy_drafts_cannot_be_reviewed():
    protocol = _bound_document("mqtt")
    reference = protocol["catalog"]["published"][0]
    protocol["catalog"]["bindings"].append({"modelId": "002", "reference": {**reference, "kind": "published"},
                                               "supportedFeatures": {}})
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    document, first = operate(empty_document(), "generate", {"revision": 0, "reference": selected, "modelId": "001"}, protocol_document=protocol)
    document, second = operate(document, "generate", {"revision": 1, "reference": selected, "modelId": "002"}, protocol_document=protocol)
    assert second["generatedCount"] == 1
    assert {(item["modelId"], item["caseId"]) for item in second["drafts"]} == {
        ("001", first["drafts"][0]["caseId"]), ("002", first["drafts"][0]["caseId"]),
    }
    legacy = {**first["drafts"][0]}
    legacy.pop("modelId")
    with pytest.raises(CatalogError, match="待分配型号"):
        operate({"schemaVersion": 1, "revision": 0, "drafts": [legacy]}, "review",
                {"revision": 0, "caseId": legacy["caseId"]}, protocol_document=protocol, reviewer="local")
