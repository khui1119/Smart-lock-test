from pathlib import Path

import pytest

import mqtt_protocol as protocol
from automation import advanced_runtime


def mqtt_result(request, code="000000", data=None, received=None):
    serial = f"serial-{request['caseId']}"
    return {
        "ok": True,
        "published": {"topic": "cmd", "payload": {"serialNo": serial, "cmd": request["cmd"], "data": request["data"]}},
        "received": received if received is not None else [{"topic": "reply", "payload": {"serialNo": serial, "cmd": request["cmd"], "code": code, "data": data}}],
    }


def test_permission_entries_supports_protocol_content_field():
    result = {"published": {"payload": {"serialNo": "abc"}}, "received": [{"payload": {"serialNo": "abc", "code": "000000", "data": {"content": [{"type": 0, "code": "123456"}], "total": 1}}}]}
    assert advanced_runtime._permission_entries(result) == [{"type": 0, "code": "123456"}]


def test_mqtt_reply_matching_ignores_other_serials():
    result = {"published": {"payload": {"serialNo": "wanted"}}, "received": [{"payload": {"serialNo": "other", "code": "000000"}}, {"payload": {"serialNo": "wanted", "code": "300008"}}]}
    assert advanced_runtime._reply_payload(result)["code"] == "300008"


def test_lock_state_event_requires_uuid_alarm_type_and_value():
    item = {"topic": "access_device/v1/event", "receivedAt": 1.25, "payload": {"uuid": "LOCK001", "cmd": "alarm", "data": {"type": "1", "value": 1}}}
    assert advanced_runtime._lock_state_event_matches(item, "lock001", "1")
    assert not advanced_runtime._lock_state_event_matches(item, "OTHER", "1")
    assert not advanced_runtime._lock_state_event_matches(item, "LOCK001", "0")


def test_event_items_excludes_retained_and_other_devices():
    result = {"received": [{"payload": {"uuid": "LOCK001", "cmd": "alarm"}}, {"payload": {"uuid": "OTHER", "cmd": "alarm"}}, {"retain": True, "payload": {"uuid": "LOCK001", "cmd": "alarm"}}]}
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
    result = advanced_runtime.run_integrated_advanced_case({"advancedGroup": "config", "uuid": "LOCK001", "broker": {"host": "broker"}, "mqttSessionId": "existing", "timeout": 1}, lambda request: seen.append(request) or {})
    assert result["advancedOk"] is True
    assert result["advancedSummary"] == {"total": 1, "passed": 1, "failed": 0}


def test_permission_workflow_reuses_normal_page_size():
    seen = []

    def executor(request):
        seen.append(request)
        serial = f"serial-{len(seen)}"
        return {
            "ok": True,
            "elapsedMs": 12,
            "published": {"topic": "cmd", "payload": {"serialNo": serial, "cmd": request["cmd"], "data": request["data"]}},
            "received": [{"topic": "reply", "payload": {"serialNo": serial, "cmd": request["cmd"], "code": "000000", "data": {"content": [], "total": 0}}}],
        }

    session = advanced_runtime.AdvancedAutomationSession("test", {"uuid": "LOCK001"}, executor)

    assert session._all_permissions() == []
    assert seen[0]["data"] == {"page": 0, "size": 5}


def test_permission_capacity_is_a_target_and_allows_larger_device_capacity(monkeypatch):
    monkeypatch.setattr(advanced_runtime.time, "sleep", lambda _seconds: None)

    def executor(request):
        data = request.get("data") or {}
        reply_data = {"content": [{"type": 0, "code": data["code"]}], "total": 1} if request["cmd"] == "getPermission" and data.get("code") else None
        return mqtt_result(request, data=reply_data)

    session = advanced_runtime.AdvancedAutomationSession(
        "test", {"uuid": "LOCK001", "permissionCapacity": 1}, executor,
    )
    monkeypatch.setattr(session, "_all_permissions", lambda: [])

    session._permission_boundaries()

    capacity = next(item for item in session.records if item["name"] == "容量目标与上限响应")
    assert capacity["status"] == "成功"
    assert "设备密码容量高于填写值" in capacity["message"]


def test_password_capacity_does_not_count_other_permission_types(monkeypatch):
    monkeypatch.setattr(advanced_runtime.time, "sleep", lambda _seconds: None)
    seen = []

    def executor(request):
        seen.append(request)
        data = request.get("data") or {}
        reply_data = {"content": [{"type": 0, "code": data["code"]}], "total": 1} if request["cmd"] == "getPermission" and data.get("code") else None
        return mqtt_result(request, data=reply_data)

    existing = [{"type": 1, "code": "fingerprint-1"}]
    session = advanced_runtime.AdvancedAutomationSession(
        "test", {"uuid": "LOCK001", "permissionCapacity": 2}, executor,
    )
    monkeypatch.setattr(session, "_all_permissions", lambda: existing)

    session._permission_boundaries()

    inserted_codes = [
        request["data"].get("code")
        for request in seen
        if request["cmd"] == "insertPermission"
    ]
    assert "800000" in inserted_codes


def test_config_boundaries_retry_after_break_link_and_skip_accepted_time_string(monkeypatch):
    seen = []
    offline_queries = 0
    lock_status = 1

    def executor(request):
        nonlocal offline_queries, lock_status
        seen.append(request["caseId"])
        if request["cmd"] == "getConfig":
            if offline_queries:
                offline_queries -= 1
                return mqtt_result(request, received=[])
            return mqtt_result(request, data={"doorInfo": {"sound": 1, "lockStatus": lock_status}})
        if request["caseId"] == "setConfig.invalidType":
            offline_queries = 1
            lock_status = 0
            serial = f"serial-{request['caseId']}"
            return mqtt_result(request, received=[{"topic": "event", "payload": {"serialNo": serial, "uuid": "LOCK001", "cmd": "breakLink"}}])
        return mqtt_result(request)

    monkeypatch.setattr(advanced_runtime.time, "sleep", lambda _seconds: None)
    session = advanced_runtime.AdvancedAutomationSession("test", {"uuid": "LOCK001"}, executor)

    session._config_boundaries()

    assert all(item["status"] == "成功" for item in session.records)
    assert "setConfig.sysTimeString" not in seen
    assert "breakLink 后已重连回查" in session.records[0]["message"]


def test_report_validation_uses_actual_lock_state_event_values(monkeypatch):
    seen = []

    def executor(request):
        if request["cmd"] == "getConfig":
            return mqtt_result(request, data={"doorInfo": {"lockStatus": 1}})
        expected = request["waitForEvent"]
        seen.append((request["data"]["command"], expected["data"]["value"]))
        serial = f"serial-{request['caseId']}"
        return mqtt_result(request, received=[
            {"topic": "reply", "payload": {"serialNo": serial, "cmd": "control", "code": "000000"}},
            {"topic": "event", "payload": {"serialNo": "event", "uuid": "LOCK001", **expected}},
        ])

    monkeypatch.setattr(advanced_runtime.time, "sleep", lambda _seconds: None)
    session = advanced_runtime.AdvancedAutomationSession("test", {"uuid": "LOCK001"}, executor)

    session._report_validation()

    assert seen == [(1, "0"), (2, "1")]
    assert all(item["status"] == "成功" for item in session.records)


def test_control_idempotency_accepts_already_in_target_reply_and_checks_state(monkeypatch):
    lock_status = 1
    auto_lock = 1
    control_counts = {1: 0, 2: 0}
    auto_lock_changes = []

    def executor(request):
        nonlocal lock_status, auto_lock
        if request["cmd"] == "getConfig":
            return mqtt_result(request, data={"doorInfo": {"lockStatus": lock_status, "sound": 2, "lock": auto_lock}})
        if request["cmd"] == "setConfig" and "lock" in (request.get("data") or {}).get("doorInfo", {}):
            auto_lock = request["data"]["doorInfo"]["lock"]
            auto_lock_changes.append(auto_lock)
            return mqtt_result(request)
        if request["cmd"] == "control":
            command = request["data"]["command"]
            control_counts[command] += 1
            lock_status = 0 if command == 1 else 1
            codes = {1: ["000000", "300012"], 2: ["300012", "000000"]}
            return mqtt_result(request, code=codes[command][control_counts[command] - 1])
        return mqtt_result(request)

    monkeypatch.setattr(advanced_runtime.time, "sleep", lambda _seconds: None)
    session = advanced_runtime.AdvancedAutomationSession("test", {"uuid": "LOCK001"}, executor)

    session._idempotency()

    assert [item["status"] for item in session.records] == ["成功", "成功", "成功"]
    assert auto_lock_changes == [0, 1]


def test_integrated_workflow_reports_real_transport_commands(monkeypatch):
    def run_config(self):
        result = self.mqtt("getConfig.doorInfo", "getConfig", "doorInfo")
        self.add("配置", "查询", True, "通过", result)

    def executor(request):
        return {
            "ok": True,
            "elapsedMs": 18,
            "published": {"topic": "access_device/v1/cmd/LOCK001", "payload": {"serialNo": "1234567890", "cmd": request["cmd"], "data": request["data"]}},
            "received": [{"topic": "access_device/v1/cmd/reply", "payload": {"serialNo": "1234567890", "cmd": request["cmd"], "code": "000000"}}],
        }

    monkeypatch.setattr(advanced_runtime.AdvancedAutomationSession, "_config_boundaries", run_config)
    result = advanced_runtime.run_integrated_advanced_case({"advancedGroup": "config", "uuid": "LOCK001", "broker": {"host": "broker"}, "mqttSessionId": "existing", "timeout": 1}, executor)

    assert result["actualCommands"] == ["getConfig"]
    assert result["published"]["payload"]["workflowId"] == "advanced.config"
    assert result["published"]["payload"]["requests"][0]["payload"]["cmd"] == "getConfig"
    assert result["received"][0]["payload"]["cmd"] == "getConfig"
    assert result["advancedSteps"][0]["caseId"] == "getConfig.doorInfo"


def test_integrated_concurrent_query_is_removed_from_protocol_automation():
    with pytest.raises(protocol.ProtocolError, match="未知的集成自动化测试项"):
        advanced_runtime.run_integrated_advanced_case({"advancedGroup": "concurrentQuery", "uuid": "LOCK001", "broker": {"host": "broker"}}, lambda request: {})


def test_integrated_ble_group_requires_existing_session(monkeypatch):
    monkeypatch.setattr(advanced_runtime, "require_ble_session", lambda session_id: object() if session_id == "ble1" else None)
    monkeypatch.setattr(advanced_runtime.AdvancedAutomationSession, "_ble_resource_errors", lambda self: self.add("BLE", "资源异常", True, "通过"))
    result = advanced_runtime.run_integrated_advanced_case({"advancedGroup": "bleResource", "bleSessionId": "ble1"}, lambda request: {})
    assert result["advancedOk"] is True
    assert result["actualCommands"] == []
    assert result["published"]["topic"] == "高级流程未发送设备请求"
    assert result["received"][0]["topic"] == "集成自动化子项"
