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
                "name": f"锁 {index}",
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
    monkeypatch.setattr(ble_multi_device_runtime, "_wait_for_hello", lambda _connection, _timeout: {"type": "hello"})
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
    assert "authKeyHex" not in json.dumps(session.payload(0))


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
        lambda connection, _timeout: None if connection.port == "COM2" else {"type": "hello"},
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


def test_multi_device_report_contains_summary_and_individual_reports(tmp_path, monkeypatch):
    prepared, config = ble_multi_device_runtime.build_ble_multi_device_config(_body(2))
    session = ble_multi_device_runtime.BleMultiDeviceSession("ABC237", prepared, config)
    session.state = "completed"
    session.finished_at = time.time()
    session.child_sessions = []
    # Build deterministic completed child records without exposing authentication keys.
    records = []
    for item in prepared:
        records.append({
            "id": item["id"], "kind": "ble-performance", "testType": "stress", "status": "completed",
            "config": item["config"], "elapsedSeconds": 1,
            "summary": {"commandSent": 10, "commandSucceeded": 10, "commandFailed": 0, "maxRttMs": 20},
            "evaluation": {"passed": True, "message": "通过", "checks": []},
            "events": [], "transmitted": [], "error": None,
        })
    monkeypatch.setattr(session, "_device_records", lambda: records)
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": session.record()})

    assert len(result["deviceReports"]) == 2
    html = (tmp_path / result["html"].split("\\")[-1]).read_text(encoding="utf-8")
    markdown = (tmp_path / result["markdown"].split("\\")[-1]).read_text(encoding="utf-8")
    assert "设备对比" in html
    assert "锁 1" in html and "LOCK-2" in html
    assert "设备对比" in markdown
    assert "authKey" not in html
