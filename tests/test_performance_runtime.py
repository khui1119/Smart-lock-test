from pathlib import Path

import pytest

import mqtt_protocol as protocol
from automation import ble_performance_runtime, performance_reporting, performance_runtime, serial_support


def test_build_ping_command_uses_validated_argument_list():
    command, config = performance_runtime.build_wifi_command(
        {
            "testType": "ping",
            "host": "192.168.1.20",
            "size": 1024,
            "count": 3000,
            "timeoutMs": 3000,
            "scenario": "固定距离基准",
        }
    )

    assert command == ["ping", "192.168.1.20", "-l", "1024", "-n", "3000", "-w", "3000"]
    assert config["scenario"] == "固定距离基准"


def test_build_iperf2_tcp_and_udp_commands(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_runtime.shutil, "which", lambda name: r"D:\T\iperf2\iperf.exe")

    tcp, _ = performance_runtime.build_wifi_command(
        {"testType": "tcp", "host": "192.168.1.20", "port": 5001, "duration": 60, "parallel": 2, "interval": 1}
    )
    udp, _ = performance_runtime.build_wifi_command(
        {"testType": "udp", "host": "192.168.1.20", "port": 5001, "duration": 60, "interval": 1, "bandwidth": "5M", "length": 1470}
    )

    assert tcp == [r"D:\T\iperf2\iperf.exe", "-c", "192.168.1.20", "-p", "5001", "-P", "2", "-t", "60", "-i", "1"]
    assert udp == [r"D:\T\iperf2\iperf.exe", "-c", "192.168.1.20", "-u", "-p", "5001", "-b", "5M", "-l", "1470", "-t", "60", "-i", "1"]


def test_build_wifi_stress_combines_tcp_and_ping(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_runtime.shutil, "which", lambda name: r"D:\T\iperf2\iperf.exe")
    command, config = performance_runtime.build_wifi_command(
        {
            "testType": "stress",
            "host": "192.168.1.20",
            "port": 5001,
            "duration": 60,
            "parallel": 4,
            "interval": 1,
            "pingSize": 1024,
            "pingCount": 60,
            "pingTimeoutMs": 3000,
        }
    )

    assert command[-8:] == ["-c", "192.168.1.20", "-p", "5001", "-P", "4", "-t", "60", "-i", "1"][-8:]
    assert config["pingCommand"] == ["ping", "192.168.1.20", "-l", "1024", "-n", "60", "-w", "3000"]


@pytest.mark.parametrize("host", ["", "192.168.1.1 & whoami", "example.com"])
def test_wifi_target_rejects_shell_or_hostname_input(host: str):
    with pytest.raises(protocol.ProtocolError, match="目标IP格式错误"):
        performance_runtime.build_wifi_command(
            {"testType": "ping", "host": host, "size": 32, "count": 1, "timeoutMs": 1000}
        )


def test_ping_summary_calculates_loss_and_percentiles_from_raw_replies():
    summary = performance_runtime.summarize_wifi_result(
        "ping",
        {"count": 4},
        [
            "来自 192.168.1.20 的回复: 字节=32 时间=1ms TTL=64",
            "来自 192.168.1.20 的回复: 字节=32 时间=2ms TTL=64",
            "请求超时。",
            "来自 192.168.1.20 的回复: 字节=32 时间=5ms TTL=64",
        ],
        0,
    )

    assert summary["received"] == 3
    assert summary["lost"] == 1
    assert summary["lossPercent"] == 25.0
    assert summary["averageMs"] == pytest.approx(8 / 3, abs=0.001)
    assert summary["p95Ms"] == 5.0


def test_ping_summary_represents_less_than_one_millisecond_as_half_millisecond():
    summary = performance_runtime.summarize_wifi_result(
        "ping",
        {"count": 1},
        ["来自 127.0.0.1 的回复: 字节=32 时间<1ms TTL=128"],
        0,
    )

    assert summary["averageMs"] == 0.5


def test_udp_summary_reads_last_iperf2_result():
    summary = performance_runtime.summarize_wifi_result(
        "udp",
        {},
        ["[  3] 0.0-10.0 sec 5.96 MBytes 5.00 Mbits/sec 0.102 ms 2/4251 (0.047%)"],
        0,
    )

    assert summary["lastRate"] == {"value": 5.0, "unit": "Mbits/sec"}
    assert summary["jitterMs"] == 0.102
    assert summary["lostDatagrams"] == 2
    assert summary["lossPercent"] == 0.047


def test_performance_report_exports_html_markdown_and_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report(
        {
            "record": {
                "kind": "wifi-performance",
                "testType": "ping",
                "status": "completed",
                "command": "ping 192.168.1.20 -n 1",
                "config": {"host": "192.168.1.20", "scenario": "基准"},
                "summary": {"lossPercent": 0},
                "rawOutput": ["reply"],
            }
        }
    )

    assert Path(result["html"]).is_file()
    assert Path(result["markdown"]).is_file()
    assert Path(result["json"]).is_file()
    assert "基准" in Path(result["html"]).read_text(encoding="utf-8")


def test_ble_command_validates_key_but_keeps_it_out_of_public_config():
    command, config = ble_performance_runtime.build_ble_performance_command(
        {
            "testType": "cycle",
            "port": "COM8",
            "baudrate": 115200,
            "target": "123456",
            "authKey": "00112233445566778899AABBCCDDEEFF",
            "scanTimeoutMs": 10000,
            "stageTimeoutMs": 10000,
            "cycles": 100,
            "cooldownMs": 1000,
            "retries": 1,
            "scenario": "固定距离",
        }
    )

    assert command["authKeyHex"] == "00112233445566778899AABBCCDDEEFF"
    assert "authKeyHex" not in config
    assert "authKey" not in config
    assert config["cycles"] == 100


def test_da16200_ttl_sends_confirmed_command_sequence(monkeypatch: pytest.MonkeyPatch):
    writes: list[bytes] = []

    class FakeConnection:
        in_waiting = 0

        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def reset_input_buffer(self): return None
        def write(self, value): writes.append(value)
        def flush(self): return None

    class FakeSerialModule:
        Serial = lambda *args, **kwargs: FakeConnection()

    monkeypatch.setattr(serial_support, "serial_modules", lambda: (FakeSerialModule, None))
    monkeypatch.setattr(serial_support, "_read_available", lambda *_args: [])
    serial_support.prepare_da16200_iperf(
        {"ttl": {"enabled": True, "port": "COM9", "baudrate": 921600}}, udp=True
    )

    assert writes == [b"dpm off\r\n", b"NET\r\n", b"iperf -s -u -I wlan0\r\n"]


def test_existing_ui_is_wrapped_by_new_application_navigation():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")

    assert 'id="protocolWorkspace"' in index
    assert 'id="wifiPerformanceTab"' in index
    assert 'id="blePerformanceTab"' in index
    assert 'id="mqttTab"' in index
    assert 'id="bleTab"' in index
    assert 'src="/performance.mjs"' in index
    assert 'postJson("/api/performance/wifi/start"' in performance
