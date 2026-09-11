from __future__ import annotations

import sys
import threading
import time

import pytest

import mqtt_protocol as protocol
from automation import performance_reporting, wifi_multi_device_runtime


def _body(count: int = 2, test_type: str = "ping") -> dict:
    body = {
        "testType": test_type,
        "iperfPath": sys.executable,
        "host": "192.168.1.10",
        "size": 32,
        "count": 2,
        "scenario": "多锁同步网络性能测试",
        "thresholds": {"maxAverageMs": 100, "maxLossPercent": 1},
        "devices": [
            {"sn": f"LOCK-{index}", "host": f"192.168.1.{index + 10}"}
            for index in range(1, count + 1)
        ],
    }
    if test_type == "mqtt-concurrency":
        body.update({
            "concurrencyStages": "1,2",
            "stageRounds": 1,
            "clientIntervalMs": 0,
            "requestTimeoutMs": 1000,
            "mqtt": {"host": "127.0.0.1", "port": 1883, "username": "", "password": "secret", "uuid": "base"},
        })
    return body


def test_build_wifi_multi_accepts_up_to_fifty_and_disables_shared_ble_rssi():
    for count in (1, 5, 50):
        prepared, config = wifi_multi_device_runtime.build_wifi_multi_device_config(_body(count))
        assert len(prepared) == count
        assert config["deviceCount"] == count
        assert config["sourceTestType"] == "ping"
        assert not config["wifiRssi"]["available"]
        assert all(not item["config"]["bleSessionId"] for item in prepared)
        assert all(not item["config"]["lockWifiSsid"] for item in prepared)


def test_build_wifi_multi_rejects_fifty_one_and_duplicate_device_fields():
    with pytest.raises(protocol.ProtocolError, match="1~50"):
        wifi_multi_device_runtime.build_wifi_multi_device_config(_body(51))

    body = _body(2)
    body["devices"][1]["sn"] = "lock-1"
    with pytest.raises(protocol.ProtocolError, match="SN/UUID 重复"):
        wifi_multi_device_runtime.build_wifi_multi_device_config(body)

    body = _body(2)
    body["devices"][1]["host"] = body["devices"][0]["host"]
    with pytest.raises(protocol.ProtocolError, match="目标 IP 重复"):
        wifi_multi_device_runtime.build_wifi_multi_device_config(body)


def test_mqtt_wifi_multi_uses_each_device_sn_as_uuid_and_redacts_parent_password():
    prepared, config = wifi_multi_device_runtime.build_wifi_multi_device_config(_body(2, "mqtt-concurrency"))
    assert [item["config"]["mqtt"]["uuid"] for item in prepared] == ["LOCK-1", "LOCK-2"]
    assert [item["uuid"] for item in prepared] == ["LOCK-1", "LOCK-2"]
    assert "password" not in wifi_multi_device_runtime._public_config(prepared[0]["config"])["mqtt"]
    assert "password" not in str(config)

    legacy = _body(1, "mqtt-concurrency")
    legacy["devices"][0] = {"uuid": "LEGACY-LOCK"}
    legacy_prepared, _ = wifi_multi_device_runtime.build_wifi_multi_device_config(legacy)
    assert legacy_prepared[0]["sn"] == "LEGACY-LOCK"
    assert legacy_prepared[0]["config"]["mqtt"]["uuid"] == "LEGACY-LOCK"

    mismatched = _body(1, "mqtt-concurrency")
    mismatched["devices"][0]["uuid"] = "OLD-SEPARATE-UUID"
    mismatched_prepared, _ = wifi_multi_device_runtime.build_wifi_multi_device_config(mismatched)
    assert mismatched_prepared[0]["config"]["mqtt"]["uuid"] == "LOCK-1"


def test_wifi_stability_multi_does_not_require_target_ips():
    body = _body(2, "wifi-stability")
    body.update({
        "duration": 60,
        "businessMinIntervalMinutes": 30,
        "businessMaxIntervalMinutes": 90,
        "mqttProbeTimeoutMs": 3000,
        "mqtt": {"host": "127.0.0.1", "port": 1883, "uuid": "base"},
    })
    body["devices"] = [{"sn": "LOCK-1"}, {"sn": "LOCK-2"}]

    prepared, config = wifi_multi_device_runtime.build_wifi_multi_device_config(body)

    assert [item["config"]["mqtt"]["uuid"] for item in prepared] == ["LOCK-1", "LOCK-2"]
    assert all("host" not in item["config"] for item in prepared)
    assert all(item["command"] == [] for item in prepared)
    assert [item["host"] for item in prepared] == ["", ""]
    assert config["sourceTestType"] == "wifi-stability"


def test_wifi_multi_session_releases_children_at_shared_barrier(monkeypatch):
    starts: list[float] = []

    class FakeChild:
        def __init__(self, session_id, command, config, start_barrier):
            self.session_id = session_id
            self.command = command
            self.config = config
            self.start_barrier = start_barrier
            self.state = "starting"
            self.error = None
            self.run_started_at = None
            self.process = None

        def start(self):
            def run():
                self.start_barrier.wait(timeout=2)
                self.run_started_at = time.time()
                starts.append(self.run_started_at)
                self.state = "completed"
            threading.Thread(target=run, daemon=True).start()

        def payload(self, cursor):
            return {"cursor": 1, "lines": ["完成"] if cursor == 0 else []}

        def record(self):
            return {
                "id": self.session_id,
                "kind": "wifi-performance",
                "testType": "ping",
                "config": self.config,
                "summary": {"averageMs": 10, "lossPercent": 0},
                "evaluation": {"passed": True, "message": "通过", "checks": []},
                "error": None,
            }

        def stop(self):
            self.state = "stopped"

    monkeypatch.setattr(wifi_multi_device_runtime, "WifiPerformanceSession", FakeChild)
    prepared, config = wifi_multi_device_runtime.build_wifi_multi_device_config(_body(3))
    session = wifi_multi_device_runtime.WifiMultiDeviceSession("ABC234", prepared, config)
    session.start()
    session.thread.join(timeout=3)

    assert session.state == "completed"
    assert len(starts) == 3
    assert (max(starts) - min(starts)) * 1000 < 100
    record = session.record()
    assert record["summary"]["devicesPassed"] == 3
    assert record["summary"]["syncStartSpreadMs"] is not None


def test_wifi_multi_report_contains_all_devices_in_one_summary(tmp_path, monkeypatch):
    prepared, config = wifi_multi_device_runtime.build_wifi_multi_device_config(_body(2))
    session = wifi_multi_device_runtime.WifiMultiDeviceSession("ABC235", prepared, config)
    session.state = "completed"
    session.finished_at = time.time()
    records = [
        {
            "id": item["id"], "kind": "wifi-performance", "testType": "ping", "status": "completed",
            "config": item["config"], "elapsedSeconds": 1,
            "summary": {"averageMs": 10, "lossPercent": 0, "sent": 2, "received": 2},
            "evaluation": {"passed": True, "message": "通过", "checks": []}, "error": None,
        }
        for item in prepared
    ]
    monkeypatch.setattr(session, "_device_records", lambda: records)
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": session.record()})

    assert "deviceReports" not in result
    assert result["html"].split("\\")[-1].startswith(
        "多锁同步网络性能测试_多锁 WiFi 性能并行测试 · Ping_"
    )
    html = (tmp_path / result["html"].split("\\")[-1]).read_text(encoding="utf-8")
    assert "设备对比" in html
    assert "LOCK-1" in html and "LOCK-2" in html
    assert "设备 SN / UUID" in html
    assert "设备 UUID" not in html
    assert "同时测试多台可能会影响性能" in html
    assert "LOCK-1 · 平均时延" in html
    assert "100.00 ms" in html and "1.00%" in html
    assert "<td>通过</td><td>=</td><td>通过</td>" not in html
    assert len(list(tmp_path.iterdir())) == 3
