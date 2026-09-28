"""Explicit protocol versions never fall through to the legacy wire codec."""

from types import SimpleNamespace

from automation import ble_runtime, device_profile_service, performance_runtime, protocol_catalog_service


def _bound_document(transport):
    document = protocol_catalog_service.empty_document()
    fields = {"adapterId": "sample", "transport": transport, "displayName": "Sample", "version": "2",
              "requestSchema": {"type": "object"}, "responseSchema": {"type": "object"}}
    if transport == "mqtt":
        source = "sample.md section 1"
        fields["mqttDetails"] = {
            "topics": {"commandRequest": {"value": "cmd/{uuid}", "source": source},
                       "commandResponse": {"value": "cmd/reply", "source": source},
                       "eventRequest": {"value": "event/{uuid}", "source": source, "status": "confirmed"},
                       "eventResponse": {"value": "event/reply", "source": source, "status": "confirmed"}},
            "requestParameters": [{"scope": "common", "name": "cmd", "type": "string", "source": source}],
            "responseParameters": [{"scope": "common", "name": "code", "type": "string", "source": source}],
            "resultCodes": [{"scope": "common", "code": "000000", "meaning": "success", "source": source}],
        }
    evidence = {key: {"status": "confirmed", "source": "sample.md section 1"} for key in fields}
    document, imported = protocol_catalog_service.operate(document, "import", {
        "revision": 0, "sourceReference": "sample.md", "targetModelId": "001", "fields": fields,
        "fieldEvidence": evidence, "examples": [{"request": {}, "expectedResponse": {}}],
    }, model_ids={"001"})
    document, confirmed = protocol_catalog_service.operate(document, "confirm", {
        "revision": 1, "draftId": imported["draftId"], "confirmed": True,
    })
    document, published = protocol_catalog_service.operate(document, "publish", {
        "revision": 2, "draftId": imported["draftId"], "confirmationId": confirmed["confirmationId"],
    }, model_ids={"001"})
    document, _ = protocol_catalog_service.operate(document, "bind", {
        "revision": 3, "modelId": "001", "reference": published["reference"],
    }, model_ids={"001"})
    return document


def test_mqtt_bound_version_blocks_before_transport_and_other_model_remains_legacy():
    document = _bound_document("mqtt")
    sent = []
    result = device_profile_service.run_mqtt_case_with_profile(
        {"caseId": "getConfig.sysInfo", "modelId": "001"},
        lambda request: sent.append(request) or {"ok": True},
        protocol_catalog_document=document,
    )
    assert result["sent"] is False and result["eligibility"]["source"] == "protocol-binding"
    assert result["eligibility"]["protocolReference"]["version"] == "2"
    assert sent == []
    assert device_profile_service.mqtt_case_eligibility(
        {"caseId": "getConfig.sysInfo", "modelId": "002"}, protocol_catalog_document=document,
    )["sendAllowed"] is True


def test_ble_binding_uses_broadcast_identity_and_never_calls_transport(monkeypatch):
    document = _bound_document("ble")
    original = protocol_catalog_service.explicit_binding_for_model
    monkeypatch.setattr(protocol_catalog_service, "explicit_binding_for_model",
                        lambda model, transport: original(model, transport, document))
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "bound-ble", SimpleNamespace(manufacturer_id=2))
    monkeypatch.setattr(ble_runtime, "run_ble_visual_case",
                        lambda _request: (_ for _ in ()).throw(AssertionError("transport called")))
    result = ble_runtime.run_ble_visual_case_with_profile({
        "caseId": "wifi.list", "sessionId": "bound-ble", "modelId": "002",
    })
    assert result["sent"] is False
    assert result["eligibility"]["modelId"] == "001"
    assert result["eligibility"]["source"] == "protocol-binding"


def test_wifi_rssi_sampling_stops_when_protocol_gate_blocks(monkeypatch):
    session = SimpleNamespace(session_id="rssi-gate", status=lambda: {"connected": True, "authenticated": True})
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "rssi-gate", session)
    calls = []
    def blocked(request):
        calls.append(request["caseId"])
        return {"ok": False, "sent": False, "error": "协议版本没有适配器"}
    monkeypatch.setattr(ble_runtime, "run_ble_visual_case_with_profile", blocked)
    result = performance_runtime._lock_wifi_rssi_snapshot("offline-ssid", "rssi-gate")
    assert result["available"] is False and "没有适配器" in result["error"]
    assert calls == ["wifi.scanOn"]
