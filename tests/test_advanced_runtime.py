from pathlib import Path

from automation import advanced_runtime


def test_permission_entries_supports_protocol_content_field():
    result = {"published": {"payload": {"serialNo": "abc"}}, "received": [{"payload": {"serialNo": "abc", "code": "000000", "data": {"content": [{"type": 0, "code": "123456"}], "total": 1}}}]}
    assert advanced_runtime._permission_entries(result) == [{"type": 0, "code": "123456"}]


def test_mqtt_reply_matching_ignores_other_serials():
    result = {"published": {"payload": {"serialNo": "wanted"}}, "received": [{"payload": {"serialNo": "other", "code": "000000"}}, {"payload": {"serialNo": "wanted", "code": "300008"}}]}
    assert advanced_runtime._reply_payload(result)["code"] == "300008"


def test_lock_state_event_requires_uuid_alarm_type_and_value():
    item = {
        "topic": "access_device/v1/event",
        "receivedAt": 1.25,
        "payload": {"uuid": "LOCK001", "cmd": "alarm", "data": {"type": "1", "value": 1}},
    }
    assert advanced_runtime._lock_state_event_matches(item, "lock001", "1")
    assert not advanced_runtime._lock_state_event_matches(item, "OTHER", "1")
    assert not advanced_runtime._lock_state_event_matches(item, "LOCK001", "0")


def test_event_items_excludes_retained_and_other_devices():
    result = {"received": [
        {"payload": {"uuid": "LOCK001", "cmd": "alarm"}},
        {"payload": {"uuid": "OTHER", "cmd": "alarm"}},
        {"retain": True, "payload": {"uuid": "LOCK001", "cmd": "alarm"}},
    ]}
    assert len(advanced_runtime._event_items(result, "alarm", "LOCK001")) == 1


def test_advanced_report_writes_all_formats(tmp_path, monkeypatch):
    monkeypatch.setattr(advanced_runtime, "ADVANCED_REPORT_ROOT", tmp_path)
    result = advanced_runtime.save_advanced_report({"summary": {"total": 1, "passed": 1, "failed": 0}, "records": [{"category": "配置", "name": "异常未改写", "status": "成功", "message": "未改写", "elapsedMs": 12}]})
    assert all(Path(result[key]).is_file() for key in ("json", "markdown", "html"))
    assert "智能锁高级自动化测试报告" in Path(result["html"]).read_text(encoding="utf-8")


def test_start_without_ble_when_ble_groups_unselected(monkeypatch):
    created = []
    monkeypatch.setattr(advanced_runtime.AdvancedAutomationSession, "start", lambda self: created.append(self))
    result = advanced_runtime.start_advanced_session({"uuid": "LOCK001", "modelId": "001", "broker": {"host": "broker"}, "items": {"permission": True, "config": True, "bleSession": False, "bleResource": False, "report": False, "idempotency": False}}, lambda request: {})
    assert result["ok"] is True
    assert created[0].body["uuid"] == "LOCK001"


def test_integrated_mqtt_group_uses_existing_batch_session(monkeypatch):
    seen = []
    monkeypatch.setattr(advanced_runtime.AdvancedAutomationSession, "_config_boundaries", lambda self: self.add("配置", "异常值", True, "通过"))
    result = advanced_runtime.run_integrated_advanced_case({
        "advancedGroup": "config", "uuid": "LOCK001", "broker": {"host": "broker"},
        "mqttSessionId": "existing", "timeout": 1,
    }, lambda request: seen.append(request) or {})
    assert result["advancedOk"] is True
    assert result["advancedSummary"] == {"total": 1, "passed": 1, "failed": 0}


def test_integrated_concurrent_query_preserves_exchange_details(monkeypatch):
    monkeypatch.setattr(advanced_runtime, "run_mqtt_concurrent_queries", lambda request, messages, mqtt: {
        "ok": False, "elapsedMs": 125,
        "summary": {"requested": 2, "received": 1, "missing": 1, "duplicate": 0, "unrelated": 0},
        "failureReasons": ["getPermission 超时"], "ignoredReplies": [],
        "published": [{"topic": message.topic, "payload": message.payload} for message in messages],
        "results": [{"cmd": "getConfig", "ok": True}, {"cmd": "getPermission", "ok": False, "failureReason": "getPermission 超时"}],
    })

    result = advanced_runtime.run_integrated_advanced_case({
        "advancedGroup": "concurrentQuery", "uuid": "LOCK001", "broker": {"host": "broker"},
        "mqttSessionId": "existing", "timeout": 1,
    }, lambda request: {})

    assert result["advancedOk"] is False
    detail = result["advancedRecords"][0]["details"]
    assert detail["results"][1]["failureReason"] == "getPermission 超时"
    assert result["published"]["payload"]["requests"]
    assert result["received"][0]["payload"]["results"][1]["failureReason"] == "getPermission 超时"


def test_integrated_ble_group_requires_existing_session(monkeypatch):
    monkeypatch.setattr(advanced_runtime, "require_ble_session", lambda session_id: object() if session_id == "ble1" else None)
    monkeypatch.setattr(advanced_runtime.AdvancedAutomationSession, "_ble_resource_errors", lambda self: self.add("BLE", "资源异常", True, "通过"))
    result = advanced_runtime.run_integrated_advanced_case({"advancedGroup": "bleResource", "bleSessionId": "ble1"}, lambda request: {})
    assert result["advancedOk"] is True
    assert result["received"][0]["payload"]["status"] == "0x00"
