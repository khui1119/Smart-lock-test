from __future__ import annotations

import json
import threading
import time

import pytest

import mqtt_protocol as protocol
from automation import ble_multi_device_runtime, ble_performance_runtime, performance_reporting


def _body(device_count: int = 2) -> dict:
    return {
        "testType": "stress",
        "baudrate": 115200,
        "scanTimeoutMs": 1000,
        "stageTimeoutMs": 1000,
        "rssiIntervalMs": 5000,
        "txPowerDbm": 9,
        "durationSeconds": 1,
        "scenario": "多锁同步压测",
        "thresholds": {"maxFailureRate": 1, "maxQueryRttMs": 1000},
        "devices": [
            {
                "port": f"COM{index}",
                "target": f"LOCK-{index}",
                "authKey": "01234567890123456789012345678901",
            }
            for index in range(1, device_count + 1)
        ],
    }


def test_build_multi_device_config_accepts_one_to_five_and_redacts_keys():
    for count in range(1, 6):
        prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(count))
        assert len(prepared) == count
        assert config["deviceCount"] == count
        assert config["sourceTestType"] == "stress"
        assert "authKey" not in json.dumps(config)
        assert all("authKeyHex" in item["command"] for item in prepared)
        assert {item["command"]["txPowerDbm"] for item in prepared} == {9}
        assert {item["config"]["txPowerDbm"] for item in prepared} == {9}


def test_build_multi_device_config_rejects_six_duplicate_ports_and_targets():
    with pytest.raises(protocol.ProtocolError, match="1~5"):
        ble_multi_device_runtime.build_ble_multi_device_config(_body(6))

    body = _body(2)
    body["devices"][1]["port"] = "com1"
    with pytest.raises(protocol.ProtocolError, match="串口重复"):
        ble_multi_device_runtime.build_ble_multi_device_config(body)

    body = _body(2)
    body["devices"][1]["target"] = "lock-1"
    with pytest.raises(protocol.ProtocolError, match="目标锁重复"):
        ble_multi_device_runtime.build_ble_multi_device_config(body)


class _FakeConnection:
    def __init__(self, port: str):
        self.port = port
        self.is_open = True
        self.dtr = None
        self.rts = None
        self.lines: list[bytes] = []
        self.writes: list[dict] = []

    def reset_input_buffer(self):
        return None

    def write(self, raw: bytes):
        payload = json.loads(raw.decode().strip())
        self.writes.append(payload)
        if payload.get("command") == "run":
            self.lines.append(json.dumps({
                "id": payload["id"], "type": "tx-power", "scope": "connection",
                "requestedTxPowerDbm": payload.get("txPowerDbm", 9),
                "actualTxPowerDbm": 9, "success": True,
            }).encode())
            self.lines.append(json.dumps({
                "id": payload["id"],
                "type": "result",
                "status": "completed",
                "summary": {"querySent": 2, "querySucceeded": 2, "queryFailed": 0, "maxRttMs": 10},
            }).encode())

    def flush(self):
        return None

    def readline(self):
        if self.lines:
            return self.lines.pop(0)
        time.sleep(0.005)
        return b""

    def close(self):
        self.is_open = False


def test_multi_device_session_uses_independent_ports_and_barrier(monkeypatch):
    connections: list[_FakeConnection] = []

    class SerialModule:
        @staticmethod
        def Serial(**kwargs):
            connection = _FakeConnection(kwargs["port"])
            connections.append(connection)
            return connection

    monkeypatch.setattr(ble_multi_device_runtime, "serial_modules", lambda: (SerialModule, None))
    monkeypatch.setattr(ble_multi_device_runtime, "_wait_for_hello", lambda _connection, _timeout: {"type": "hello", "capabilities": {"connectionTxPower": True}})
    monkeypatch.setattr(ble_performance_runtime.BlePerformanceSession, "_quiesce_firmware", lambda _self: None)
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(3))
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC234", prepared, config)
    session.start()
    session.thread.join(timeout=5)

    assert session.state == "completed"
    record = session.record()
    assert record["summary"]["devicesTotal"] == 3
    assert record["summary"]["devicesPassed"] == 3
    assert record["summary"]["devicesFailed"] == 0
    assert record["summary"]["syncStartSpreadMs"] is not None
    assert {connection.port for connection in connections} == {"COM1", "COM2", "COM3"}
    assert all(not connection.is_open for connection in connections)
    run_commands = [
        payload
        for connection in connections
        for payload in connection.writes
        if payload.get("command") == "run"
    ]
    assert len(run_commands) == 3
    assert all("authKeyHex" in payload for payload in run_commands)
    assert {payload["txPowerDbm"] for payload in run_commands} == {9}
    assert all(child["summary"]["requestedTxPowerDbm"] == 9 for child in record["records"])
    assert all("txPowerDbm" not in child["summary"] for child in record["records"])
    assert "authKeyHex" not in json.dumps(session.payload(0))


def test_two_device_terminal_payload_contains_exportable_record(tmp_path, monkeypatch):
    connections: list[_FakeConnection] = []

    class SerialModule:
        @staticmethod
        def Serial(**kwargs):
            connection = _FakeConnection(kwargs["port"])
            connections.append(connection)
            return connection

    monkeypatch.setattr(ble_multi_device_runtime, "serial_modules", lambda: (SerialModule, None))
    monkeypatch.setattr(ble_multi_device_runtime, "_wait_for_hello", lambda _connection, _timeout: {"type": "hello", "capabilities": {"connectionTxPower": True}})
    monkeypatch.setattr(ble_performance_runtime.BlePerformanceSession, "_quiesce_firmware", lambda _self: None)
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(2))
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC238", prepared, config)
    session.start()
    session.thread.join(timeout=5)

    payload = session.payload(0)
    assert payload["state"] == "completed"
    assert payload["record"]["summary"]["devicesTotal"] == 2
    assert len(payload["record"]["records"]) == 2
    report = performance_reporting.save_performance_report({"record": payload["record"]})
    assert "deviceReports" not in report
    assert report["html"].split("\\")[-1].startswith(
        "多锁同步压测_多锁 BLE 性能并行测试 · BLE 连续业务压力测试_"
    )
    assert (tmp_path / report["html"].split("\\")[-1]).is_file()
    assert len(list(tmp_path.iterdir())) == 3


def test_multi_device_preflight_failure_closes_opened_ports(monkeypatch):
    connections: list[_FakeConnection] = []

    class SerialModule:
        @staticmethod
        def Serial(**kwargs):
            connection = _FakeConnection(kwargs["port"])
            connections.append(connection)
            return connection

    monkeypatch.setattr(ble_multi_device_runtime, "serial_modules", lambda: (SerialModule, None))
    monkeypatch.setattr(
        ble_multi_device_runtime,
        "_wait_for_hello",
        lambda connection, _timeout: None if connection.port == "COM2" else {"type": "hello", "capabilities": {"connectionTxPower": True}},
    )
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(3))
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC235", prepared, config)
    session.start()
    session.thread.join(timeout=5)

    assert session.state == "failed"
    assert "COM2" in (session.error or "")
    assert connections
    assert all(not connection.is_open for connection in connections)


def test_stop_stops_every_child_session():
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(2))
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC236", prepared, config)
    calls: list[str] = []

    class Child:
        state = "running"

        def stop(self):
            calls.append("stop")

    session.child_sessions = [Child(), Child()]  # type: ignore[list-item]
    session.stop()
    assert session.stop_event.is_set()
    assert calls == ["stop", "stop"]


def test_injected_ble_sessions_wait_at_shared_barrier(monkeypatch):
    barrier = threading.Barrier(2)
    starts: list[float] = []

    class Connection(_FakeConnection):
        def write(self, raw: bytes):
            payload = json.loads(raw.decode().strip())
            if payload.get("command") == "run":
                starts.append(time.time())
                self.lines.append(json.dumps({"id": payload["id"], "type": "result", "status": "completed", "summary": {}}).encode())

    monkeypatch.setattr(ble_performance_runtime.BlePerformanceSession, "_quiesce_firmware", lambda _self: None)
    sessions = [
        ble_performance_runtime.BlePerformanceSession(
            f"ABC23{index}",
            {"command": "run", "testType": "stress"},
            {"testType": "stress", "scanTimeoutMs": 1000, "stageTimeoutMs": 1000, "durationSeconds": 1, "txPowerDbm": 9, "actualTxPowerDbm": 9},
            connection=Connection(f"COM{index}"),
            firmware_ready=True,
            start_barrier=barrier,
        )
        for index in (1, 2)
    ]
    for session in sessions:
        session.start()
    for session in sessions:
        session.thread.join(timeout=3)
    assert len(starts) == 2
    assert (max(starts) - min(starts)) * 1000 < 100


def test_multi_device_report_contains_all_devices_in_one_summary(tmp_path, monkeypatch):
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(2))
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC237", prepared, config)
    session.state = "completed"
    session.finished_at = time.time()
    session.child_sessions = []
    # Build deterministic completed child records without exposing authentication keys.
    records = []
    for item in prepared:
        summary = {
            "commandSent": 10, "commandSucceeded": 10, "commandFailed": 0,
            "querySent": 10, "querySucceeded": 10, "queryFailed": 0,
            "maxRttMs": 20, "requestedTxPowerDbm": 9,
            "rssiMin": -65, "rssiAverage": -60, "rssiMax": -55,
        }
        records.append({
            "id": item["id"], "kind": "ble-performance", "testType": "stress", "status": "completed",
            "config": item["config"], "elapsedSeconds": 1,
            "summary": summary,
            "evaluation": performance_reporting.evaluate_ble_result("stress", summary, item["config"]["thresholds"]),
            "events": [], "transmitted": [], "error": None,
        })
    monkeypatch.setattr(session, "_device_records", lambda: records)
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": session.record()})

    assert "deviceReports" not in result
    html = (tmp_path / result["html"].split("\\")[-1]).read_text(encoding="utf-8")
    markdown = (tmp_path / result["markdown"].split("\\")[-1]).read_text(encoding="utf-8")
    assert "设备对比" in html
    assert "LOCK-1" in html and "LOCK-2" in html
    assert "设备对比" in markdown
    assert "authKey" not in html
    assert "ESP32 发射功率 配置/设备上报（dBm）" not in html
    assert "接收 RSSI 是 ESP32 接收到门锁信号的强度" not in html
    assert "LOCK-1 · 指令失败率" in markdown
    assert "LOCK-1 | 通过 | = | 通过" not in markdown
    assert "1.00%" in markdown and "1.00 s" in markdown
    assert len(list(tmp_path.iterdir())) == 3


def test_timing_multi_report_uses_every_configured_result_threshold(tmp_path, monkeypatch):
    body = _body(2)
    body.update({"testType": "timing", "samples": 2, "thresholds": {"maxTotalMs": 10_000, "maxFailureRate": 0}})
    body.pop("durationSeconds", None)
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(body)
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC239", prepared, config)
    session.state = "completed"
    session.finished_at = time.time()
    records = []
    for item in prepared:
        summary = {"requested": 2, "succeeded": 2, "failed": 0, "metrics": {"totalMs": 1500}}
        events = [
            {"type": "sample", "sample": 1, "metrics": {"scanMs": 20, "connectMs": 200, "serviceMs": 700, "notifyMs": 100, "authMs": 300, "totalMs": 1400}},
            {"type": "sample", "sample": 2, "metrics": {"scanMs": 40, "connectMs": 220, "serviceMs": 800, "notifyMs": 100, "authMs": 300, "totalMs": 1600}},
        ]
        records.append({
            "id": item["id"], "kind": "ble-performance", "testType": "timing", "status": "completed",
            "config": item["config"], "elapsedSeconds": 1, "summary": summary,
            "evaluation": performance_reporting.evaluate_ble_result("timing", summary, item["config"]["thresholds"]),
            "events": events, "transmitted": [], "error": None,
        })
    monkeypatch.setattr(session, "_device_records", lambda: records)
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)

    result = performance_reporting.save_performance_report({"record": session.record()})
    markdown = (tmp_path / result["markdown"].split("\\")[-1]).read_text(encoding="utf-8")
    html = (tmp_path / result["html"].split("\\")[-1]).read_text(encoding="utf-8")
    assert "LOCK-1 · 总连接时长" in markdown and "10.00 s" in markdown
    assert "LOCK-1 · 连接失败率" in markdown and "0.00%" in markdown
    assert "最低/平均/峰值连接时长（ms）" in markdown and "1400 / 1500 / 1600" in markdown
    assert "每轮详细数据对比" in markdown and "每轮详细数据对比" in html
    assert "| LOCK-1 | COM1 | 1 |" in markdown and "| LOCK-2 | COM2 | 2 |" in markdown
    assert "ESP32 发射功率 配置/设备上报（dBm）" not in markdown
