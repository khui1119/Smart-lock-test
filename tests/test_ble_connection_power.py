"""Offline connection-power contract: no serial port or BLE device is opened."""
import json
from types import SimpleNamespace

import pytest

from automation import ble_concurrency_runtime as concurrency
from automation import ble_multi_device_runtime as multi
from automation import ble_performance_runtime as runtime
from automation import performance_reporting as reporting


def body():
    return {"testType": "timing", "port": "COM4", "target": "LOCK",
            "authKey": "00112233445566778899AABBCCDDEEFF", "txPowerDbm": -23}


@pytest.mark.parametrize("sn", ["000004", "000000", "001234567890123456789", "1E04"])
def test_reports_preserve_text_device_identifiers(sn):
    record = {"kind": "ble-performance", "testType": "timing", "config": {"target": sn}}
    headers, rows = reporting._ble_precondition_rows(record)
    assert rows[0][headers.index("门锁 · 目标 SN/名称")] == sn
    assert reporting._ble_multi_device_values(record)[0] == sn
    assert reporting._wifi_multi_device_values({"config": {"deviceSn": sn}})[0] == sn
    payload = {"generatedAt": "2026-09-10", "record": record}
    assert sn in reporting._html(payload)
    assert sn in reporting._markdown(payload)
    assert reporting._report_scalar(4) == "4"
    assert reporting._report_scalar(1.234) == "1.23"


def power(actual=-24, success=True):
    return {"type": "tx-power", "scope": "connection", "requestedTxPowerDbm": -23,
            "actualTxPowerDbm": actual, "success": success, "connHandle": 1}


class Connection:
    is_open = True

    def __init__(self, events):
        self.events = events
        self.writes = []

    def write(self, raw):
        self.writes.append(json.loads(raw))

    def flush(self):
        pass

    def reset_input_buffer(self):
        pass

    def readline(self):
        if not self.events:
            raise OSError("offline UART disconnected")
        return json.dumps(self.events.pop(0)).encode()

    def close(self):
        self.is_open = False


def run_session(monkeypatch, events, capable=True):
    command, config = runtime.build_ble_performance_command(body())
    connection = Connection(events)
    session = runtime.BlePerformanceSession(
        "POWER1", command, config, connection=connection, firmware_ready=True,
        firmware_info={"capabilities": {"connectionTxPower": capable}},
    )
    monkeypatch.setattr(session, "_quiesce_firmware", lambda: None)
    session._run()
    return session, connection


def test_old_firmware_is_blocked_before_run(monkeypatch):
    session, connection = run_session(monkeypatch, [], capable=False)
    assert session.state == "failed"
    assert "ESP32_BLE_1.0.10" in session.error
    assert not any(item["command"] == "run" for item in connection.writes)
    assert not session.record()["evaluation"]["passed"]


@pytest.mark.parametrize("events,verified", [([], False), ([power()], True), ([power(None, False)], False),
                                            ([power(None, False), power()], False)])
def test_completed_requires_verified_readback(monkeypatch, events, verified):
    result = {"type": "result", "status": "completed", "summary": {
        "requested": 1, "succeeded": 1, "failed": 0, "metrics": {"totalMs": 10}}}
    session, _ = run_session(monkeypatch, [*events, result])
    assert (session.state == "completed") is verified
    assert session.record()["evaluation"]["passed"] is verified
    assert session.summary.get("actualTxPowerDbm") == (-24 if verified else None)


def test_uart_failure_keeps_power_evidence(monkeypatch):
    session, _ = run_session(monkeypatch, [power()])
    assert session.state == "failed"
    assert session.summary["actualTxPowerDbm"] == -24
    assert session.summary["txPowerApplications"] == [power()]


@pytest.mark.parametrize("actual", [None, True, 21, -25, "-24", float("nan")])
def test_invalid_readback_cannot_pass(actual):
    summary = reporting.summarize_ble_performance_events("timing", {}, [power(actual)])
    assert summary["txPowerVerified"] is False
    assert summary["actualTxPowerDbm"] is None


def test_multi_device_propagates_custom_power():
    request = body()
    request["devices"] = [dict(port=f"COM{i}", target=f"LOCK{i}", authKey=request["authKey"]) for i in (1, 2)]
    prepared, _ = multi.build_ble_multi_device_config(request)
    assert all(item["command"]["txPowerDbm"] == -23 for item in prepared)
    assert all(item["command"]["requireConnectionTxPower"] for item in prepared)


@pytest.mark.parametrize("capable", [True, False])
def test_concurrency_gates_firmware_and_keeps_earlier_failed_readback(monkeypatch, capable):
    config = concurrency.build_config({**body(), "ports": ["COM4"]})
    events = [power(None, False), power(), {"type": "result", "status": "completed", "summary": {
        "txPowerVerified": True, "actualTxPowerDbm": -24}}]
    for event in events:
        event["id"] = "POWER1"
    connection = Connection([])
    original_write = connection.write
    def write(raw):
        original_write(raw)
        command = connection.writes[-1]
        if command["command"] == "stop":
            connection.events.append({"type": "ack", "command": "stop"})
        if command["command"] == "run":
            connection.events.extend(events)
    connection.write = write
    monkeypatch.setattr(concurrency, "serial_modules", lambda: (SimpleNamespace(Serial=lambda **kwargs: connection), None))
    monkeypatch.setattr(concurrency, "_wait_for_hello", lambda *_: {"capabilities": {"connectionTxPower": capable}})
    session = concurrency.BleConcurrencySession("POWER1", config)
    output = []
    session._run_board("COM4", 1, output)
    assert output[0]["status"] == "failed"
    assert output[0].get("actualTxPowerDbm") is None
    assert any(item["command"] == "run" for item in connection.writes) is capable
    if capable:
        assert all(item.get("type") == "ack" and item.get("command") == "stop" for item in connection.events)
        assert output[0]["error"] == "ESP32 未确认连接发射功率"
        assert len(output[0]["txPowerApplications"]) == 2


@pytest.mark.parametrize("actual,verified,expected", [(-24, True, "-24"), (0, True, "0"), (9, False, "未验证")])
def test_single_multi_and_concurrency_hide_power_without_mutating_evidence(actual, verified, expected):
    summary = {"actualTxPowerDbm": actual, "txPowerVerified": verified}
    record = {"testType": "timing", "config": body(), "summary": summary}
    headers, rows = reporting._ble_precondition_rows(record)
    assert not any("功率" in header or "RSSI 方向" in header for header in headers)
    assert len(reporting._ble_multi_device_values(record)) == 8
    concurrent = {"testType": "ble-concurrency", "summary": {"stages": [{"clients": [{"port": "COM4", **summary}]}]}}
    assert "功率" not in reporting._concurrency_details_html(concurrent)
    assert "功率" not in "\n".join(reporting._concurrency_details_markdown(concurrent))
    for text in (reporting._ble_multi_details_html({"records": [record]}),
                 "\n".join(reporting._ble_multi_details_markdown({"records": [record]}))):
        assert "连接功率" not in text and "不是 ESP32 发射功率" not in text
    assert summary == {"actualTxPowerDbm": actual, "txPowerVerified": verified}
