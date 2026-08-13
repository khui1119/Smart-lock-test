from automation import consistency_runtime
from automation.ble_runtime import ble_preset_for_request


def test_consistency_switch_reader_extracts_tlv_value():
    result = {"received": [{"payload": {"tlv": [{"tag": "0x02", "valueHex": "01"}]}}]}

    assert consistency_runtime._ble_switch_value(result, "0x02") == 1


def test_consistency_mqtt_reader_extracts_door_configuration():
    result = {"received": [{"payload": {"data": {"doorInfo": {"sound": 1}}}}]}

    assert consistency_runtime._mqtt_value(result, "doorInfo", "sound") == 1


def test_consistency_tlv_reader_supports_little_endian_multi_byte_values():
    result = {"received": [{"payload": {"tlv": [{"tag": "0x15", "valueHex": "1400"}]}}]}

    assert consistency_runtime._ble_tlv_value(result, "0x15") == 20


def test_open_timeout_ble_preset_uses_requested_seconds():
    preset = ble_preset_for_request("config.openTimeout20s", {"openTimeoutSeconds": 37})

    assert preset["tlv"] == [{"tag": 0x15, "valueHex": "2500"}]


def test_consistency_catalog_only_contains_positive_bidirectional_cases():
    cases = consistency_runtime.list_consistency_cases()

    assert {item["id"] for item in cases} >= {"config.openTimeout20", "config.soundOff", "config.soundOn"}
    assert all(item["category"] == "配置设置" and item["defaultSelected"] for item in cases)


def test_consistency_case_runs_ble_and_mqtt_write_directions(monkeypatch):
    session = consistency_runtime.ConsistencySession("test", {"bleSessionId": "ble", "uuid": "device", "timeout": 1})
    calls = []

    def fake_ble(case_id, *, open_timeout_seconds=None):
        calls.append(("ble", case_id, open_timeout_seconds))
        value = "1400" if case_id == "config.queryOpenTimeout" else ""
        return {"ok": True, "received": [{"payload": {"status": "0x00", "tlv": [{"tag": "0x15", "valueHex": value}]}}]}

    def fake_mqtt(session_id, cmd, data, case_id):
        calls.append(("mqtt", cmd, data, case_id))
        payload = {"code": "000000"}
        if cmd == "getConfig":
            payload["data"] = {"doorInfo": {"openTimeout": 20}}
        return {"ok": True, "received": [{"payload": payload}]}

    monkeypatch.setattr(session, "_run_ble", fake_ble)
    monkeypatch.setattr(session, "_run_mqtt", fake_mqtt)
    case = next(item for item in consistency_runtime.CONSISTENCY_CASES if item.id == "config.openTimeout20")

    result = session._run_case(case, "mqtt")

    assert result["passed"] is True
    assert [item["name"] for item in result["directions"]] == ["BLE 写入", "MQTT 写入"]
    assert calls == [
        ("ble", "config.openTimeout20s", 20),
        ("ble", "config.queryOpenTimeout", None),
        ("mqtt", "getConfig", "doorInfo", "getConfig.doorInfo"),
        ("mqtt", "setConfig", {"doorInfo": {"openTimeout": 20}}, "setConfig.openTimeout"),
        ("mqtt", "getConfig", "doorInfo", "getConfig.doorInfo"),
        ("ble", "config.queryOpenTimeout", None),
    ]


def test_consistency_uses_configurable_open_timeout(monkeypatch):
    session = consistency_runtime.ConsistencySession("test", {"bleSessionId": "ble", "uuid": "device", "openTimeoutSeconds": 37})
    seen = []
    monkeypatch.setattr(session, "_run_ble", lambda case_id, **kwargs: seen.append((case_id, kwargs)) or {"ok": True, "received": [{"payload": {"status": "0x00", "tlv": [{"tag": "0x15", "valueHex": "2500"}]}}]})
    monkeypatch.setattr(session, "_run_mqtt", lambda *_args: {"ok": True, "received": [{"payload": {"code": "000000", "data": {"doorInfo": {"openTimeout": 37}}}}]})
    case = next(item for item in consistency_runtime.CONSISTENCY_CASES if item.id == "config.openTimeout20")

    result = session._run_case(case, "mqtt")

    assert result["passed"] is True
    assert result["expected"] == 37
    assert result["title"] == "配置开门超时时间（37 秒）"
    assert seen[0] == ("config.openTimeout20s", {"open_timeout_seconds": 37})
