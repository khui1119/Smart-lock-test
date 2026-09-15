import json
import importlib
import threading
import time
from types import SimpleNamespace
from pathlib import Path

import pytest

import mqtt_protocol as protocol
from automation import ble_concurrency_runtime, ble_performance_runtime, performance_reporting, performance_runtime, serial_support
from automation.mqtt_business_concurrency import BUSINESS_SEQUENCE, matching_owned_serial, matching_pending_serial, operation_for, parse_stages, summarize_error_codes, summarize_stage
from automation.mqtt_log_format import compact_value, mqtt_log


def test_build_ping_command_uses_validated_argument_list():
    command, config = performance_runtime.build_wifi_command(
        {
            "testType": "ping",
            "host": "192.168.1.20",
            "size": 1024,
            "count": 3000,
            "timeoutMs": 3000,
            "lockWifiSsid": "test-ap",
            "scenario": "固定距离基准",
        }
    )

    assert command == ["ping", "192.168.1.20", "-l", "1024", "-n", "3000"]
    assert config["scenario"] == "固定距离基准"


def test_wifi_ssid_is_optional_without_ble_connection():
    command, config = performance_runtime.build_wifi_command(
        {"testType": "ping", "host": "192.168.1.20", "size": 32, "count": 3}
    )

    assert command == ["ping", "192.168.1.20", "-l", "32", "-n", "3"]
    assert config["lockWifiSsid"] == ""
    assert config["bleSessionId"] == ""
    assert config["wifiRssiIntervalSeconds"] == 5


def test_wifi_rssi_interval_is_validated_and_preserved():
    _command, config = performance_runtime.build_wifi_command(
        {"testType": "ping", "host": "192.168.1.20", "size": 32, "count": 3,
         "wifiRssiIntervalSeconds": 30}
    )
    assert config["wifiRssiIntervalSeconds"] == 30
    for invalid in (4, 3601):
        with pytest.raises(protocol.ProtocolError):
            performance_runtime.build_wifi_command(
                {"testType": "ping", "host": "192.168.1.20", "size": 32, "count": 3,
                 "wifiRssiIntervalSeconds": invalid}
            )


def test_wifi_ssid_is_required_with_ble_connection():
    with pytest.raises(protocol.ProtocolError, match="请填写锁端 WiFi SSID"):
        performance_runtime.build_wifi_command(
            {
                "testType": "ping", "host": "192.168.1.20", "size": 32, "count": 3,
                "bleSessionId": "ble-session-1",
            }
        )


def test_build_iperf2_tcp_and_udp_commands(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_runtime.shutil, "which", lambda name: r"D:\T\iperf2\iperf.exe")

    tcp, _ = performance_runtime.build_wifi_command(
        {"testType": "tcp", "host": "192.168.1.20", "port": 5001, "duration": 60, "parallel": 2, "interval": 1, "lockWifiSsid": "test-ap"}
    )
    udp, udp_config = performance_runtime.build_wifi_command(
        {"testType": "udp", "host": "192.168.1.20", "port": 5001, "duration": 60, "interval": 1, "bandwidth": "5M", "lockWifiSsid": "test-ap"}
    )

    assert tcp == [r"D:\T\iperf2\iperf.exe", "-c", "192.168.1.20", "-p", "5001", "-P", "2", "-t", "60", "-i", "1"]
    assert udp == [r"D:\T\iperf2\iperf.exe", "-c", "192.168.1.20", "-u", "-p", "5001", "-b", "5M", "-t", "60", "-i", "1"]
    assert "length" not in udp_config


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
            "pingCount": 999,
            "pingTimeoutMs": 3000,
            "lockWifiSsid": "test-ap",
            "deviceOutput": "TCP_RX:[Total] 0.00-60.00 30 MBytes 4 Mbits/sec",
        }
    )

    assert command[-8:] == ["-c", "192.168.1.20", "-p", "5001", "-P", "4", "-t", "60", "-i", "1"][-8:]
    assert config["pingCommand"] == ["ping", "192.168.1.20", "-l", "1024", "-n", "60"]
    assert config["deviceOutput"].startswith("TCP_RX:[Total]")


def test_mqtt_blocking_uses_generated_client_id(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_runtime.shutil, "which", lambda name: r"D:\\T\\iperf2\\iperf.exe")
    _command, config = performance_runtime.build_wifi_command(
        {
            "testType": "mqtt-blocking", "host": "192.168.1.20", "port": 5001, "duration": 10, "parallel": 1, "interval": 1,
            "pingSize": 32, "pingCount": 999, "mqttIntervalMs": 100, "mqttTimeoutMs": 15000,
            "mqtt": {"host": "broker.example", "port": 1883, "uuid": "device-uuid", "clientId": "ignored-user-value"},
            "lockWifiSsid": "test-ap",
            "deviceOutput": "TCP_RX:[Total] 0.00-10.00 6.2 MBytes 5.2 Mbits/sec",
        }
    )

    assert config["mqtt"]["clientId"].startswith("wifi-blocking-")
    assert config["mqtt"]["clientId"] != "ignored-user-value"
    assert config["pingCount"] == 10
    assert config["pingCommand"][-1] == "10"
    assert config["mqtt"]["durationSeconds"] == 10
    assert config["mqtt"]["intervalMs"] == 100
    assert config["mqtt"]["timeoutMs"] == 15000
    assert "count" not in config["mqtt"] and "inflight" not in config["mqtt"]
    assert config["deviceOutput"].startswith("TCP_RX:[Total]")
    assert [item["cmd"] for item in config["mqtt"]["operations"]] == [
        "getConfig", "getConfig", "getConfig", "getPermission", "insertPermission",
        "getPermission", "delPermission", "control", "getConfig", "control",
    ]
    assert config["mqtt"]["operations"][-2]["data"] == "doorInfo"


def test_mqtt_blocking_sends_asynchronously_for_configured_duration(monkeypatch: pytest.MonkeyPatch):
    clients = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            self.on_connect = None
            self.on_subscribe = None
            self.on_message = None
            clients.append(self)

        def connect(self, *_args, **_kwargs):
            return 0

        def subscribe(self, *_args, **_kwargs):
            if self.on_subscribe:
                self.on_subscribe(self, None, 1, [0], None)
            return (0, 1)

        def loop_start(self):
            if self.on_connect:
                self.on_connect(self, None, {}, 0, None)
            return None

        def loop_stop(self):
            return None

        def disconnect(self):
            return None

        def publish(self, *_args, **_kwargs):
            return SimpleNamespace(rc=0)

    fake_mqtt = SimpleNamespace(
        CallbackAPIVersion=SimpleNamespace(VERSION2=2),
        Client=FakeClient,
    )
    real_import_module = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name: fake_mqtt if name == "paho.mqtt.client" else real_import_module(name),
    )
    from automation.embedded_mqtt_broker import EMBEDDED_BROKER
    monkeypatch.setattr(EMBEDDED_BROKER, "trace_for_mqtt", lambda *_args, **_kwargs: {})
    session = performance_runtime.WifiPerformanceSession(
        "mqtt-blocking-async", [],
        {"testType": "mqtt-blocking", "mqtt": {
            "host": "broker", "port": 1883, "uuid": "LOCK001", "keepalive": 30,
            "durationSeconds": 0.035, "intervalMs": 5, "timeoutMs": 20,
            "operations": [performance_runtime._mqtt_blocking_operations()[0]],
        }},
    )

    session._mqtt_blocking_worker()

    summary = session.mqtt_summary
    assert len(clients) == 1
    assert 4 <= summary["sent"] <= 10
    assert summary["received"] == 0
    assert summary["timedOut"] == summary["sent"]
    assert summary["durationSeconds"] == 0.035
    assert summary["intervalMs"] == 5
    assert "peakPending" not in summary
    assert "actualSendRatePerSecond" not in summary
    assert "lateReplies" not in summary and "unmatchedReplies" not in summary
    assert "maxInflightConfigured" not in summary
    first_timeout = next(index for index, line in enumerate(session.lines) if "[MQTT][超时]" in line)
    assert sum("[MQTT][发送]" in line for line in session.lines[:first_timeout]) >= 3
    assert any("[MQTT][汇总]" in line for line in session.lines)


def test_mqtt_blocking_counts_after_timeout_reply_in_rtt_and_broker_window(monkeypatch: pytest.MonkeyPatch):
    timers: list[threading.Timer] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            self.on_connect = None
            self.on_subscribe = None
            self.on_message = None

        def connect(self, *_args, **_kwargs):
            return 0

        def subscribe(self, *_args, **_kwargs):
            self.on_subscribe(self, None, 1, [0], None)
            return (0, 1)

        def loop_start(self):
            self.on_connect(self, None, {}, 0, None)

        def loop_stop(self):
            return None

        def disconnect(self):
            return None

        def publish(self, topic, body, **_kwargs):
            request = json.loads(body)
            reply = {**request, "code": protocol.SUCCESS_CODE}
            message = SimpleNamespace(
                topic=protocol.CMD_REPLY_TOPIC,
                payload=json.dumps(reply).encode("utf-8"),
            )
            timer = threading.Timer(0.06, self.on_message, args=(self, None, message))
            timer.start()
            timers.append(timer)
            return SimpleNamespace(rc=0)

    fake_mqtt = SimpleNamespace(CallbackAPIVersion=SimpleNamespace(VERSION2=2), Client=FakeClient)
    real_import_module = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name: fake_mqtt if name == "paho.mqtt.client" else real_import_module(name),
    )
    from automation.embedded_mqtt_broker import EMBEDDED_BROKER
    monkeypatch.setattr(EMBEDDED_BROKER, "trace_for_mqtt", lambda *_args, **_kwargs: {"completeLinks": 1})
    session = performance_runtime.WifiPerformanceSession(
        "mqtt-blocking-late", [],
        {"testType": "mqtt-blocking", "mqtt": {
            "host": "broker", "port": 1883, "uuid": "LOCK001", "keepalive": 30,
            "durationSeconds": 0.001, "intervalMs": 5, "timeoutMs": 50,
            "operations": [performance_runtime._mqtt_blocking_operations()[0]],
        }},
    )

    session._mqtt_blocking_worker()
    for timer in timers:
        timer.join()

    summary = session.mqtt_summary
    assert summary["sent"] == summary["received"] == summary["timedOut"] == 1
    assert summary["lossPercent"] == 0
    assert summary["averageRttMs"] >= 50
    assert summary["brokerTrace"]["completeLinks"] == 1
    late_line = next(line for line in session.lines if "[MQTT][超时后接收]" in line)
    assert "指令=查询全部配置" in late_line and "cmd=getConfig" in late_line and "serialNo=" in late_line
    assert "RTT=" not in late_line and "code=" not in late_line


def test_mqtt_business_concurrency_config_and_stage_summary():
    command, config = performance_runtime.build_wifi_command({
        "testType": "mqtt-concurrency", "lockWifiSsid": "test-ap", "concurrencyStages": "1,2,5,10,20",
        "stageRounds": 10, "clientIntervalMs": 100, "requestTimeoutMs": 3000,
        "mqtt": {"host": "broker", "port": 1883, "uuid": "LOCK001"},
    })
    assert command == []
    assert config["stages"] == [1, 2, 5, 10, 20]
    assert config["stageRounds"] == 10
    assert "stageDurationSeconds" not in config
    assert "maxInflight" not in config and "commandWeights" not in config
    result = summarize_stage(2, 10, 11, [{"status": "success", "rttMs": 20, "code": "000000"}, {"status": "timeout"}])
    assert result["totalRequests"] == 2 and result["succeeded"] == 1 and result["lossPercent"] == 50


def test_mqtt_error_codes_retain_originating_operation_and_command():
    requests = [
        {"name": "开锁", "cmd": "control", "code": "300012", "status": "abnormal"},
        {"name": "开锁", "cmd": "control", "code": "300012", "status": "abnormal"},
        {"name": "白名单新增", "cmd": "insertPermission", "code": "300012", "status": "abnormal"},
        {"name": "设备信息", "cmd": "getConfig", "code": "000000", "status": "success"},
    ]

    codes, details = summarize_error_codes(requests)

    assert codes == {"300012": 3}
    assert details == [
        {"name": "开锁", "cmd": "control", "code": "300012", "count": 2},
        {"name": "白名单新增", "cmd": "insertPermission", "code": "300012", "count": 1},
    ]


def test_mqtt_business_sequence_keeps_permission_code_for_add_delete_query_cycle():
    add, delete, query = operation_for(2, 1), operation_for(3, 1), operation_for(4, 1)
    assert add["data"]["code"] == delete["data"]["code"] == query["data"]["code"]
    assert parse_stages("1→2→4") == [1, 2, 4]


def test_mqtt_concurrency_matches_device_truncated_reply_serial():
    assert matching_pending_serial({"f49b7978e2104bb4": {}}, "f49b7978e2") == "f49b7978e2104bb4"
    assert matching_pending_serial({"f49b7978e2104bb4": {}}, "deadbeef") is None


def test_mqtt_concurrency_resolves_truncated_reply_to_other_virtual_client():
    owners = {"f49b7978e2104bb4": "load-owner", "aabbccddeeff0011": "load-other"}

    assert matching_owned_serial(owners, "f49b7978e2") == ("f49b7978e2104bb4", "load-owner")
    assert matching_owned_serial(owners, "deadbeef") == (None, None)


def test_mqtt_concurrency_logs_distinguish_late_crossed_and_unknown_replies():
    source = (Path(__file__).resolve().parents[1] / "automation" / "mqtt_business_concurrency.py").read_text(encoding="utf-8")

    assert 'mqtt_log("迟到"' in source
    assert 'mqtt_log("未知回复"' in source
    assert 'mqtt_log("串包"' in source
    assert '"发送", 指令=operation["name"], cmd=operation["cmd"], serialNo=serial' in source
    assert '"接收", 指令=item["name"], cmd=item["cmd"], serialNo=serial' in source
    assert "client_label" in source
    assert "串包/未知回复" not in source
    assert "owner_client != client_id" in source


def test_mqtt_message_log_only_contains_instruction_cmd_and_serial():
    detail = compact_value({"value": "x" * 200}, max_chars=30)
    line = mqtt_log(
        "发送", 客户端="客户端01", 指令="查询全部配置", cmd="getConfig",
        serialNo="0123456789", code="000000", RTT="12ms", data=detail,
    )

    assert line == "[MQTT][发送] 指令=查询全部配置 | cmd=getConfig | serialNo=0123456789"
    assert all(name not in line for name in ("客户端=", "code=", "RTT=", "data=", "省略"))


def test_mqtt_blocking_device_output_is_explained_in_realtime_log():
    missing = performance_runtime._device_output_log_lines("")
    supplied = performance_runtime._device_output_log_lines("TCP_RX:[Total] 0.0-10.0 sec\n4.80 Mbits/sec")

    assert "平台只自动采集电脑端 iperf" in missing[0]
    assert supplied[0] == "[TCP][设备端] 已载入 2 行设备日志"
    assert supplied[1].startswith("[TCP][设备端] TCP_RX:[Total]")


def test_ble_concurrency_config_runs_all_selected_clients_in_one_stage():
    config = ble_concurrency_runtime.build_config({
        "ports": ["COM3", "COM4", "COM5"], "target": "LOCK001",
        "authKey": "01234567890123456789012345678901", "rssiIntervalMs": 7000,
    })
    assert config["stages"] == [3]
    assert config["deviceModel"] == "other"
    assert config["rssiIntervalMs"] == 7000


def test_ble_concurrency_rejects_more_than_three_esp32_clients():
    with pytest.raises(protocol.ProtocolError, match="1~3"):
        ble_concurrency_runtime.build_config({
            "ports": ["COM3", "COM4", "COM5", "COM6"], "target": "LOCK001",
            "authKey": "01234567890123456789012345678901",
        })


def test_ble_concurrency_limits_004_to_two_clients():
    config = ble_concurrency_runtime.build_config({
        "deviceModel": "004", "ports": ["COM3", "COM4"], "target": "LOCK004",
        "authKey": "01234567890123456789012345678901",
    })
    assert config["stages"] == [2]
    assert config["deviceModel"] == "004"

    with pytest.raises(protocol.ProtocolError, match="004请选择 1~2"):
        ble_concurrency_runtime.build_config({
            "deviceModel": "004", "ports": ["COM3", "COM4", "COM5"], "target": "LOCK004",
            "authKey": "01234567890123456789012345678901",
        })


def test_mqtt_concurrency_report_contains_stage_comparison_without_send_reply_details():
    record = {"kind": "wifi-performance", "testType": "mqtt-concurrency", "config": {"scenario": "lab", "thresholds": {}},
              "summary": {"mqtt": {"totalRequests": 1, "succeeded": 1, "timedOut": 0, "lossPercent": 0,
                                    "p95RttMs": 10, "crossedReplies": 0, "errorCodes": {"300012": 2},
                                    "errorCodeDetails": [{"name": "开锁", "cmd": "control", "code": "300012", "count": 2}],
                                    "stages": [{"concurrency": 1, "roundsCompleted": 1, "totalRequests": 1,
                                    "succeeded": 1, "timedOut": 0, "tps": 1, "averageRttMs": 10, "p95RttMs": 10,
                                    "maxRttMs": 10, "lossPercent": 0}], "requests": [{"stage": 1, "round": 1, "clientId": "load-abc", "name": "全配置", "cmd": "getConfig", "serialNo": "abc123", "sentTopic": "access_device/v1/cmd/LOCK001", "sentPayload": {"serialNo": "abc123", "uuid": "LOCK001", "cmd": "getConfig"}, "replyTopic": "access_device/v1/cmd/reply", "replyPayload": {"serialNo": "abc123", "uuid": "LOCK001", "cmd": "getConfig", "code": "000000"}, "rttMs": 10, "status": "success"}]}}}
    markdown = performance_reporting._markdown({"generatedAt": "now", "record": record})
    report_html = performance_reporting._html({"generatedAt": "now", "record": record})
    assert "阶梯结果对比" in markdown and "| 1 | 1 | 1 | 1 | 0 |" in markdown
    assert "阶梯链路耗时" in markdown
    assert "RTT（平均 / P95 / 最大）" in markdown and "平均 0.01 s<br>P95 0.01 s<br>最大 0.01 s" in markdown
    assert "阶梯结果对比" in report_html and "阶梯链路耗时" in report_html
    assert "平台到Broker 平均/P95/最大" not in report_html
    assert "链路顺序：平台→Broker→锁→锁端处理→Broker→平台" in report_html
    assert "T3-T2 是 Broker→锁、锁端处理、锁→Broker 三段的合计" in report_html
    assert "错误指令与错误码分布" in markdown
    assert "开锁（control）：300012 × 2" in markdown
    assert "开锁（control）：300012 × 2" in report_html
    assert "MQTT 并发收发明细" not in markdown
    assert "access_device/v1/cmd/LOCK001" not in markdown


def test_mqtt_concurrency_report_json_and_html_exclude_send_reply_details(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    request = {"stage": 2, "round": 3, "clientId": "load-abc", "name": "设备信息", "cmd": "getConfig", "serialNo": "abc123", "sentTopic": "access_device/v1/cmd/LOCK001", "sentPayload": {"serialNo": "abc123", "uuid": "LOCK001", "cmd": "getConfig", "data": "sysInfo"}, "replyTopic": "access_device/v1/cmd/reply", "replyPayload": {"serialNo": "abc123", "uuid": "LOCK001", "cmd": "getConfig", "code": "000000"}, "rttMs": 12, "status": "success"}
    record = {"kind": "wifi-performance", "testType": "mqtt-concurrency", "config": {"scenario": "lab", "mqtt": {"password": "secret"}, "mqttSummary": {"requests": [request]}, "thresholds": {}}, "summary": {"mqtt": {"totalRequests": 1, "succeeded": 1, "timedOut": 0, "lossPercent": 0, "averageRttMs": 12, "p95RttMs": 12, "maxRttMs": 12, "crossedReplies": 0, "stages": [{"concurrency": 2, "roundsCompleted": 1, "totalRequests": 1, "succeeded": 1, "timedOut": 0, "tps": 1, "averageRttMs": 12, "p95RttMs": 12, "maxRttMs": 12, "lossPercent": 0}], "requests": [request]}}}
    result = performance_reporting.save_performance_report({"record": record})
    html = Path(result["html"]).read_text(encoding="utf-8")
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert "MQTT 并发收发明细" not in html and "abc123" not in html
    assert "requests" not in payload["record"]["summary"]["mqtt"]
    assert "mqttSummary" not in payload["record"]["config"]
    assert payload["record"]["config"]["mqtt"]["password"] == "[REDACTED]"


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


def test_combined_wifi_summary_accepts_structured_realtime_prefixes():
    summary = performance_runtime.summarize_wifi_result(
        "stress",
        {"pingCount": 2, "parallel": 1, "interval": 1, "duration": 2},
        [
            "[PING] 来自 192.168.1.2 的回复: 字节=30 时间=1ms TTL=64",
            "[PING] 来自 192.168.1.2 的回复: 字节=30 时间=3ms TTL=64",
            "[TCP][电脑端] [  1] 0.0-2.0 sec 2.00 MBytes 8.00 Mbits/sec",
        ],
        0,
    )

    assert summary["ping"]["received"] == 2
    assert summary["ping"]["averageMs"] == 2
    assert summary["tcp"]["averageRate"] == {"value": 8.0, "unit": "Mbits/sec"}


def test_wifi_stability_summary_uses_mqtt_monitoring_only():
    summary = performance_runtime.summarize_wifi_result(
        "wifi-stability",
        {"mqttSummary": {"sent": 1, "received": 1, "timedOut": 0}},
        [],
        0,
    )

    assert "ping" not in summary
    assert summary["mqtt"]["received"] == 1


def test_wifi_stability_report_describes_passive_mqtt_monitoring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": {
        "kind": "wifi-performance", "testType": "wifi-stability", "command": "", "secondaryCommand": "",
        "config": {"scenario": "基准", "duration": 60, "mqtt": {"host": "127.0.0.1", "port": 1883, "uuid": "LOCK001", "businessMinIntervalMinutes": 30, "businessMaxIntervalMinutes": 90, "timeoutMs": 3000}, "thresholds": {"maxMqttRttMs": 1000, "maxBusinessFailureRate": 1, "maxDeviceDisconnects": 0}},
        "summary": {"mqtt": {"sent": 1, "received": 1, "timedOut": 0, "lossPercent": 0, "averageRttMs": 10, "p95RttMs": 10, "deviceDisconnectReports": 0, "deviceReconnectReports": 0, "business": {"config": {"succeeded": 1, "failed": 0}}}},
    }})

    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    assert "ping " not in markdown.lower()
    assert "MQTT 长连接监控" in markdown
    assert "配置查询平均 RTT" in markdown


def test_wifi_stability_evaluation_has_configured_thresholds():
    result = performance_reporting.evaluate_wifi_result(
        "wifi-stability",
        {"mqtt": {"averageRttMs": 10, "deviceDisconnectReports": 0, "business": {"config": {"succeeded": 1, "failed": 0}}}},
        {"maxMqttRttMs": 1000, "maxBusinessFailureRate": 1, "maxDeviceDisconnects": 0},
    )

    assert result["passed"] is True
    assert [check["name"] for check in result["checks"]] == ["配置查询平均 RTT", "配置查询失败率", "锁与 Broker 断开次数"]


def test_ping_evaluation_does_not_invent_an_unconfigured_p95_threshold():
    result = performance_reporting.evaluate_wifi_result(
        "ping",
        {"averageMs": 2, "p95Ms": 3, "lossPercent": 0},
        {"maxAverageMs": 100, "maxLossPercent": 1},
    )

    assert [check["name"] for check in result["checks"]] == ["平均时延", "丢包率"]


def test_ble_evaluation_uses_every_threshold_exposed_by_the_page():
    timing = performance_reporting.evaluate_ble_result(
        "timing",
        {"requested": 2, "succeeded": 2, "failed": 0, "metrics": {"totalMs": 1500}},
        {"maxTotalMs": 10_000, "maxFailureRate": 0},
    )
    stability = performance_reporting.evaluate_ble_result(
        "stability",
        {"querySucceeded": 2, "queryFailed": 0, "maxRttMs": 20, "disconnects": 0, "business": {}},
        {"maxFailureRate": 1, "maxQueryRttMs": 1000, "maxBusinessFailureRate": 1, "maxDisconnects": 0},
    )

    assert [check["name"] for check in timing["checks"]] == ["总连接时长", "连接失败率"]
    assert [check["name"] for check in stability["checks"]] == ["心跳失败率", "最大查询 RTT", "随机业务失败率", "断线次数"]


def test_wifi_stability_ignores_normal_client_shutdown_but_counts_broker_disconnects():
    thresholds = {"maxMqttRttMs": 1000, "maxBusinessFailureRate": 1, "maxDeviceDisconnects": 0}
    summary = {"mqtt": {"averageRttMs": 10, "clientDisconnects": 9, "deviceDisconnectReports": 0, "business": {"config": {"succeeded": 1, "failed": 0}}}}

    result = performance_reporting.evaluate_wifi_result("wifi-stability", summary, thresholds)

    assert result["passed"] is True
    assert result["checks"][-1]["name"] == "锁与 Broker 断开次数"

    summary["mqtt"]["brokerDisconnects"] = 1
    result = performance_reporting.evaluate_wifi_result("wifi-stability", summary, thresholds)

    assert result["passed"] is False


def test_wifi_session_records_startup_error_in_realtime_output(monkeypatch: pytest.MonkeyPatch):
    session = performance_runtime.WifiPerformanceSession("session", ["missing-command"], {"testType": "ping", "count": 1})
    monkeypatch.setattr(performance_runtime.subprocess, "Popen", lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("missing-command")))

    session._run()

    assert session.state == "failed"
    assert session.lines == ["[system] 测试启动或执行失败：missing-command"]


def test_wifi_stability_runtime_stops_before_probe_when_initial_mqtt_connection_fails():
    source = Path(performance_runtime.__file__).read_text(encoding="utf-8")

    assert "MQTT 初始连接失败" in source
    assert "未发送配置查询，测试已停止" in source


def test_wifi_stability_runtime_uses_no_ping_process(monkeypatch: pytest.MonkeyPatch):
    command, config = performance_runtime.build_wifi_command({
        "testType": "wifi-stability", "duration": 60,
        "businessMinIntervalMinutes": 30, "businessMaxIntervalMinutes": 90,
        "mqttProbeTimeoutMs": 3000,
        "mqtt": {"host": "127.0.0.1", "port": 1883, "uuid": "LOCK001"},
    })
    session = performance_runtime.WifiPerformanceSession("stability", command, config)

    def fake_start_mqtt() -> None:
        session.mqtt_summary = {"sent": 1, "received": 1, "timedOut": 0, "averageRttMs": 10,
                                "deviceDisconnectReports": 0, "business": {"config": {"succeeded": 1, "failed": 0}}}
        session.config["mqttSummary"] = session.mqtt_summary
        session.mqtt_thread = threading.Thread(target=lambda: None)
        session.mqtt_thread.start()

    monkeypatch.setattr(session, "_start_mqtt_stability", fake_start_mqtt)
    monkeypatch.setattr(performance_runtime.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("稳定性测试不应启动 Ping 进程"))

    session._run()

    assert session.state == "completed"
    assert session.process is None
    record = session.record()
    assert record["command"] == ""
    assert "ping" not in record["summary"]


def test_mqtt_reason_code_supports_paho_v2_reason_code_objects():
    class ReasonCode:
        value = 0

    assert performance_runtime._mqtt_reason_code_value(ReasonCode()) == 0
    assert performance_runtime._mqtt_reason_code_value(5) == 5


def test_wifi_stability_uses_random_client_id_and_shared_serial_matching():
    command, config = performance_runtime.build_wifi_command({
        "testType": "wifi-stability", "duration": 60,
        "businessMinIntervalMinutes": 30, "businessMaxIntervalMinutes": 90, "mqttProbeTimeoutMs": 100, "mqtt": {"host": "192.168.1.5", "port": 1883, "uuid": "1167EA"}, "lockWifiSsid": "test-ap",
    })
    source = Path(performance_runtime.__file__).read_text(encoding="utf-8")

    assert command == []
    assert "host" not in config and "pingSize" not in config and "pingCount" not in config
    assert config["mqtt"]["clientId"].startswith("wifi-stability-")
    assert config["mqtt"]["clientId"] != config["mqtt"]["uuid"]
    assert config["mqtt"]["businessMinIntervalMinutes"] == 30
    assert config["mqtt"]["businessMaxIntervalMinutes"] == 90
    assert "protocol.serial_matches(serial, reply_serial)" in source
    assert 'mqtt_log("消息"' not in source


def test_wifi_stability_rejects_reversed_random_business_interval():
    with pytest.raises(protocol.ProtocolError, match="随机探测最大间隔不能小于最小间隔"):
        performance_runtime.build_wifi_command({
            "testType": "wifi-stability", "duration": 60,
            "businessMinIntervalMinutes": 90, "businessMaxIntervalMinutes": 30, "mqttProbeTimeoutMs": 100,
            "mqtt": {"host": "192.168.1.5", "port": 1883, "uuid": "1167EA"}, "lockWifiSsid": "test-ap",
        })


def test_mqtt_concurrency_waits_for_suback_and_accepts_truncated_serial():
    source = Path(performance_runtime.__file__).with_name("mqtt_business_concurrency.py").read_text(encoding="utf-8")
    assert "client.on_connect, client.on_subscribe, client.on_message" in source
    assert "subscribed.wait(setup_timeout)" in source
    assert "matching_pending_serial(pending, serial)" in source


def test_wifi_stability_report_includes_metrics_and_threshold_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": {
        "kind": "wifi-performance", "testType": "wifi-stability", "config": {"scenario": "基准", "duration": 3600, "mqtt": {"host": "127.0.0.1", "port": 1883, "uuid": "LOCK001", "businessMinIntervalMinutes": 30, "businessMaxIntervalMinutes": 90, "timeoutMs": 15000}, "thresholds": {"maxMqttRttMs": 1000, "maxBusinessFailureRate": 1, "maxDeviceDisconnects": 0}},
        "summary": {"mqtt": {"sent": 2, "received": 1, "timedOut": 1, "lossPercent": 50, "minRttMs": 8, "averageRttMs": 10, "p95RttMs": 12, "maxRttMs": 14, "deviceDisconnectReports": 0, "deviceReconnectReports": 0,
            "business": {"config": {"succeeded": 1, "failed": 0, "averageRttMs": 10, "maxRttMs": 10}, "unlock": {"succeeded": 0, "failed": 0, "averageRttMs": 0, "maxRttMs": 0}, "lock": {"succeeded": 0, "failed": 1, "averageRttMs": 0, "maxRttMs": 0}},
            "businessDetails": [{"sequence": 2, "operation": "lock", "cmd": "control", "serialNo": "abc123", "sentAt": "2026-08-17 12:00:00", "sentTopic": "access_device/v1/cmd/LOCK001", "sentPayload": {"cmd": "control", "serialNo": "abc123", "data": {"command": 2}}, "status": "timeout", "rttMs": 15000, "replyAt": None, "replyTopic": None, "replyPayload": None, "failureReason": "等待回复超过 15000 ms"}] }},
    }})

    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "WiFi 稳定性与 MQTT 长连接数据" in html
    assert "Ping" not in html
    assert "配置查询（次）" in html
    assert "阈值判定明细" in html
    assert 'class="metric-grid"' in html
    assert html.count('class="metric-card"') >= 9
    assert "<th>Ping 发送/接收（个）</th>" not in html
    assert "MQTT 定时探测汇总" in html
    assert 'class="business-group"' in html
    assert "落锁　成功 0 · 失败 1" in html
    assert "access_device/v1/cmd/LOCK001" in html
    assert "等待回复超过 15000 ms" in html


def test_mqtt_stability_business_detail_keeps_request_reply_and_failure_reason():
    detail = performance_runtime._new_mqtt_stability_business_detail(
        1, "lock", "control", "access_device/v1/cmd/LOCK001",
        {"cmd": "control", "serialNo": "abc123", "data": {"command": 2}},
    )
    performance_runtime._finish_mqtt_stability_business_detail(
        detail,
        status="failed",
        rtt_ms=123.4567,
        reply_topic="access_device/v1/cmd/reply",
        reply_payload={"cmd": "control", "serialNo": "abc123", "code": "300012"},
        failure_reason="设备返回错误码 300012",
    )

    assert detail["status"] == "failed"
    assert detail["rttMs"] == 123.457
    assert detail["sentPayload"]["data"]["command"] == 2
    assert detail["replyPayload"]["code"] == "300012"
    assert detail["failureReason"] == "设备返回错误码 300012"


def test_wifi_stability_frontend_summary_does_not_use_throughput_placeholder():
    web_root = Path(__file__).resolve().parents[1] / "web"
    source = (web_root / "performance-summary.mjs").read_text(encoding="utf-8")
    entrypoint = (web_root / "performance.mjs").read_text(encoding="utf-8")

    assert 'record?.testType === "wifi-stability"' in source
    assert "配置查询应答 ${mqtt.received" in source
    assert "锁断开 ${mqtt.deviceDisconnectReports" in source
    assert "Ping 接收" not in source
    assert 'import { wifiResultSummary } from "./performance-summary.mjs";' in entrypoint


def test_report_metric_grid_uses_compact_cards_and_paired_markdown_rows():
    headers = ["A", "B", "C", "D", "E"]
    rows = [["1", "2", "3", "4", "5"]]

    report_html = performance_reporting._metric_grid_html("Summary", headers, rows)
    markdown = performance_reporting._metric_grid_markdown(headers, rows)

    assert report_html.count('class="metric-card"') == 5
    assert '<table' not in report_html
    assert markdown[:2] == ["| 指标 | 数值 | 指标 | 数值 |", "|---|---:|---|---:|"]
    assert markdown[-1] == "| E | 5 |  |  |"


def test_wifi_report_labels_and_thresholds_include_units(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": {
        "kind": "wifi-performance", "testType": "ping", "command": "ping 192.168.1.1 -n 1",
        "config": {"scenario": "基准", "size": 32, "thresholds": {"maxAverageMs": 100, "maxLossPercent": 1}},
        "summary": {"sent": 1, "received": 1, "lost": 0, "lossPercent": 0, "minMs": 2, "averageMs": 2, "maxMs": 2, "p95Ms": 2},
    }})

    html = Path(result["html"]).read_text(encoding="utf-8")
    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    assert "平均延迟（ms）" in html
    assert "2.00 ms" in html and "1.00%" in html
    assert "包大小（Bytes）" in markdown
    assert 'class="metric-grid"' in html
    assert "| 指标 | 数值 | 指标 | 数值 |" in markdown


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


def test_parallel_tcp_summary_uses_sum_and_keeps_each_connection():
    summary = performance_runtime.summarize_wifi_result(
        "tcp",
        {"parallel": 2, "interval": 1, "duration": 10},
        [
            "[  1] 0.0- 1.0 sec 2.00 MBytes 16.0 Mbits/sec",
            "[  2] 0.0- 1.0 sec 3.00 MBytes 24.0 Mbits/sec",
            "[SUM] 0.0- 1.0 sec 5.00 MBytes 40.0 Mbits/sec",
            "[  1] 0.0-10.0 sec 18.0 MBytes 14.4 Mbits/sec",
            "[  2] 0.0-10.0 sec 22.0 MBytes 17.6 Mbits/sec",
            "[SUM] 0.0-10.0 sec 40.0 MBytes 32.0 Mbits/sec",
        ],
        0,
    )

    assert summary["aggregateSource"] == "[SUM]"
    assert summary["transfer"] == {"value": 40.0, "unit": "MBytes"}
    assert summary["averageRate"] == {"value": 32.0, "unit": "Mbits/sec"}
    assert summary["peakRate"] == {"value": 40.0, "unit": "Mbits/sec"}
    assert [item["connectionId"] for item in summary["tcpConnections"]] == ["1", "2"]


def test_wifi_stress_report_shows_sum_metrics_and_tcp_connection_details():
    tcp = performance_runtime.summarize_wifi_result(
        "tcp",
        {"parallel": 2, "interval": 1, "duration": 10},
        [
            "[  1] 0.0-10.0 sec 18.0 MBytes 14.4 Mbits/sec",
            "[  2] 0.0-10.0 sec 22.0 MBytes 17.6 Mbits/sec",
            "[SUM] 0.0-10.0 sec 40.0 MBytes 32.0 Mbits/sec",
        ],
        0,
    )
    record = {
        "kind": "wifi-performance", "testType": "stress",
        "config": {"duration": 10, "parallel": 2, "interval": 1, "pingSize": 32, "scenario": "lab"},
        "summary": {"tcp": tcp, "ping": {"sent": 1, "received": 1, "lost": 0, "lossPercent": 0}},
        "evaluation": {"message": "通过"},
    }

    markdown = performance_reporting._markdown({"generatedAt": "now", "record": record})
    report_html = performance_reporting._html({"generatedAt": "now", "record": record})

    assert "客户端发送数据（[SUM] 合计）" in markdown
    assert "各 TCP 连接明细" in markdown and "连接 1" in markdown and "连接 2" in markdown
    assert "WiFi 压测 TCP 主指标（[SUM] 合计）" in report_html
    assert "各 TCP 连接明细" in report_html and "连接 1" in report_html and "连接 2" in report_html


def test_parallel_tcp_without_sum_keeps_failed_connection_details_and_derives_aggregate():
    summary = performance_runtime.summarize_wifi_result(
        "tcp",
        {"parallel": 4, "interval": 1, "duration": 60},
        [
            "[  1] 0.00-0.00 sec  0.000 Bytes  0.000 bits/sec",
            "[  1] tcp write failed",
            "[  2] 0.00-0.01 sec 128 KBytes 119 Mbits/sec",
            "[  2] tcp write failed",
            "[  3] 0.00-1.00 sec 1.50 MBytes 12.6 Mbits/sec",
            "[  3] 0.00-60.00 sec 71.8 MBytes 10.0 Mbits/sec",
            "[  4] 0.00-0.01 sec 128 KBytes 119 Mbits/sec",
            "[  4] tcp write failed",
        ],
        0,
    )

    assert summary["aggregateSource"] == "derived-from-connections"
    assert summary["parallelConnections"] == 4
    assert summary["connectionFailures"] == 3
    assert [item["connectionId"] for item in summary["tcpConnections"]] == ["1", "2", "3", "4"]
    assert [item["status"] for item in summary["tcpConnections"]] == ["failed", "failed", "completed", "failed"]
    assert summary["transfer"]["unit"] == "Bytes"

    record = {"testType": "stress", "config": {}, "summary": {"tcp": summary}}
    headers, rows = performance_reporting._wifi_tcp_connection_rows(record)
    assert "状态" in headers
    assert rows[0][1].startswith("异常结束")


def test_tcp_device_output_completes_server_summary():
    parsed = performance_reporting._parse_tcp_device_output(
        "TCP_RX:[Total] 0.00-10.04 6.226 MBytes 5.202 Mbits/sec 192.168.1.2:60450"
    )

    assert parsed == {
        "deviceDurationSeconds": 10.04,
        "deviceReceivedData": {"value": 6.226, "unit": "MBytes"},
        "deviceAverageRate": {"value": 5.202, "unit": "Mbits/sec"},
        "devicePeakRate": {"value": 5.202, "unit": "Mbits/sec"},
        "deviceMinRate": {"value": 5.202, "unit": "Mbits/sec"},
        "deviceRateSampleCount": 1,
        "deviceRateSource": "summary-only",
        "deviceOutputParsed": True,
    }


def test_tcp_device_output_uses_interval_rows_for_device_peak_and_minimum():
    parsed = performance_reporting._parse_tcp_device_output(
        "0.00-1.00 sec 1.00 MBytes 8.00 Mbits/sec\n"
        "1.00-2.00 sec 0.50 MBytes 4.00 Mbits/sec\n"
        "TCP_RX:[Total] 0.00-2.00 1.50 MBytes 6.00 Mbits/sec"
    )

    assert parsed["deviceAverageRate"] == {"value": 6.0, "unit": "Mbits/sec"}
    assert parsed["devicePeakRate"] == {"value": 8.0, "unit": "Mbits/sec"}
    assert parsed["deviceMinRate"] == {"value": 4.0, "unit": "Mbits/sec"}
    assert parsed["deviceRateSampleCount"] == 2
    assert parsed["deviceRateSource"] == "intervals"


def test_tcp_report_rows_fall_back_to_device_summary_when_client_output_is_missing():
    record = performance_reporting._enrich_tcp_record({
        "testType": "mqtt-blocking",
        "config": {"duration": 10, "deviceOutput": "TCP_RX:[Total] 0.00-10.00 6.00 MBytes 4.80 Mbits/sec"},
        "summary": {"tcp": {}, "ping": {}, "mqtt": {}},
    })

    headers, rows = performance_reporting._wifi_tcp_rows(record)

    assert "设备端汇总单样本" in headers[2]
    assert rows[0][2] == "6.000 MBytes"
    assert rows[0][4] == "4.80 Mbits/sec"
    assert rows[0][6] == "4.80 Mbits/sec"
    assert rows[0][7] == "4.80 Mbits/sec"
    assert rows[0][8] == "4.80 Mbits/sec – 4.80 Mbits/sec"
    evaluation = performance_reporting.evaluate_wifi_result(
        "mqtt-blocking",
        record["summary"],
        {"minThroughput": 1, "maxAverageMs": 100, "maxLossPercent": 1, "maxMqttRttMs": 1000, "maxMqttLossPercent": 1},
    )
    assert next(check for check in evaluation["checks"] if "吞吐" in check["name"])["actual"] == 4.8


def test_wifi_stress_device_output_enriches_nested_tcp_summary():
    record = {
        "testType": "stress",
        "config": {"deviceOutput": "TCP_RX:[Total] 0.00-10.04 6.226 MBytes 5.202 Mbits/sec"},
        "summary": {"tcp": {"averageRate": {"value": 5.3, "unit": "Mbits/sec"}}, "ping": {}},
    }

    enriched = performance_reporting._enrich_tcp_record(record)

    assert enriched["summary"]["tcp"]["deviceDurationSeconds"] == 10.04
    assert enriched["summary"]["tcp"]["deviceReceivedData"] == {"value": 6.226, "unit": "MBytes"}
    assert enriched["summary"]["tcp"]["deviceAverageRate"] == {"value": 5.202, "unit": "Mbits/sec"}


def test_mqtt_blocking_device_output_enriches_nested_tcp_summary():
    record = {
        "testType": "mqtt-blocking",
        "config": {"deviceOutput": "TCP_RX:[Total] 0.00-10.04 6.226 MBytes 5.202 Mbits/sec"},
        "summary": {"tcp": {}, "ping": {}, "mqtt": {}},
    }

    enriched = performance_reporting._enrich_tcp_record(record)

    assert enriched["summary"]["tcp"]["deviceDurationSeconds"] == 10.04
    assert enriched["summary"]["tcp"]["deviceReceivedData"] == {"value": 6.226, "unit": "MBytes"}


def test_mqtt_blocking_report_shows_device_tcp_and_mqtt_reply_metrics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": {
        "kind": "wifi-performance", "testType": "mqtt-blocking", "command": "iperf -P 1",
        "secondaryCommand": "ping 192.168.1.2", "config": {
            "scenario": "lab", "host": "192.168.1.2", "port": 5001, "parallel": 1,
            "duration": 10, "interval": 1, "pingSize": 32, "pingCount": 10,
            "mqtt": {"host": "192.168.1.5", "port": 1883, "uuid": "LOCK001",
                     "durationSeconds": 10, "intervalMs": 100, "timeoutMs": 15000},
            "deviceOutput": "TCP_RX:[Total] 0.00-10.04 6.226 MBytes 5.202 Mbits/sec",
        },
        "summary": {
            "tcp": {"durationSeconds": 10, "transfer": {"value": 6.2, "unit": "MBytes"},
                    "averageRate": {"value": 5.2, "unit": "Mbits/sec"}},
            "ping": {"sent": 10, "received": 10, "lost": 0, "lossPercent": 0, "averageMs": 3},
            "mqtt": {"sent": 10, "received": 9, "timedOut": 1, "lossPercent": 10,
                     "averageRttMs": 120, "p95RttMs": 180, "maxRttMs": 200,
                     "durationSeconds": 10, "intervalMs": 100},
            "wifiRssi": {"available": False, "samples": 0, "intervalSeconds": 5},
        },
        "evaluation": {"message": "失败"},
    }})

    report = json.loads(Path(result["json"]).read_text(encoding="utf-8"))["record"]
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert report["summary"]["tcp"]["deviceDurationSeconds"] == 10.04
    assert "设备接收时长（s）" in html
    assert "MQTT 业务回复数据" in html
    assert "超时（条）" in html
    assert "前置测试条件" in html
    assert '<h3>TCP</h3>' in html and "持续时长（s）" in html
    assert '<h3>Ping</h3>' in html and "数据长度（Bytes）" in html
    assert '<h3>MQTT</h3>' in html and "消息间隔（ms）" in html
    assert html.count('class="precondition-group"') == 3
    assert html.index('<h3>TCP</h3>') < html.index('<h3>Ping</h3>') < html.index('<h3>MQTT</h3>')
    assert "单条应答超时（s）" in html
    assert ">15<" in html
    assert html.index("前置测试条件") < html.index("执行指令")
    assert html.index("前置测试条件") < html.index("MQTT 消息堵塞 TCP 主指标")
    assert html.index("前置测试条件") < html.index("MQTT 业务回复数据")
    assert "实际发送速率（条/s）" not in html
    assert "峰值待回复（条）" not in html
    assert "迟到回复（条）" not in html
    assert "未知回复（条）" not in html
    assert "最大在途" not in html


@pytest.mark.parametrize("test_type,config,expected_label,result_title", [
    ("ping", {"host": "192.168.1.2", "size": 30, "count": 10}, "Ping · 目标 IP", "Ping 测试数据"),
    ("tcp", {"host": "192.168.1.2", "port": 5001, "parallel": 4, "duration": 60, "interval": 1}, "TCP · 并行连接数", "TCP 主指标"),
    ("udp", {"host": "192.168.1.2", "port": 5001, "bandwidth": "5M", "duration": 60, "interval": 1}, "UDP · 目标带宽", "UDP 测试数据"),
    ("stress", {"host": "192.168.1.2", "port": 5001, "parallel": 4, "duration": 60, "interval": 1, "pingSize": 30, "pingCount": 60}, "Ping · 发送次数", "WiFi 压测 TCP 主指标"),
    ("mqtt-blocking", {"host": "192.168.1.2", "port": 5001, "parallel": 1, "duration": 60, "interval": 1, "pingSize": 30, "pingCount": 60, "mqtt": {"host": "192.168.1.5", "port": 1883, "uuid": "LOCK001", "durationSeconds": 60, "intervalMs": 100, "timeoutMs": 15000}}, "MQTT · 消息间隔（ms）", "MQTT 消息堵塞 TCP 主指标"),
    ("wifi-stability", {"duration": 3600, "mqtt": {"host": "192.168.1.5", "port": 1883, "uuid": "LOCK001", "businessMinIntervalMinutes": 30, "businessMaxIntervalMinutes": 90, "timeoutMs": 15000}}, "MQTT · 随机探测间隔（分钟）", "WiFi 稳定性与 MQTT 长连接数据"),
    ("mqtt-concurrency", {"mqtt": {"host": "192.168.1.5", "port": 1883, "uuid": "LOCK001"}, "stages": [1, 2, 5], "stageRounds": 10, "clientIntervalMs": 100, "requestTimeoutMs": 15000}, "MQTT · 并发阶梯", "统计信息"),
])
def test_each_wifi_report_puts_its_preconditions_before_results(test_type: str, config: dict, expected_label: str, result_title: str):
    record = {
        "kind": "wifi-performance", "testType": test_type,
        "config": {"scenario": "lab", **config}, "summary": {},
        "evaluation": {"message": "失败"},
    }

    html = performance_reporting._html({"generatedAt": "now", "record": record})

    assert "前置测试条件" in html
    category, label = expected_label.split(" · ", 1)
    assert f"<h3>{category}</h3>" in html and label in html
    assert html.index("前置测试条件") < html.index(result_title)


def test_udp_device_output_accepts_space_after_interval_dash():
    parsed = performance_reporting._parse_udp_device_output(
        "UDP_RX:[ No ] [Interval] [Transfer] [Bandwidth]\n"
        "UDP_RX:[Total] 0.00- 5.00 3.111 MBytes 5.221 Mbits/sec 192.168.1.2:54119"
    )

    assert parsed["deviceDurationSeconds"] == 5.0
    assert parsed["receivedData"] == {"value": 3.111, "unit": "MBytes"}
    assert parsed["deviceAverageRate"] == {"value": 5.221, "unit": "Mbits/sec"}


def test_wifi_report_includes_client_server_and_ping_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report(
        {
            "record": {
                "kind": "wifi-performance",
                "testType": "tcp",
                "summary": {
                    "durationSeconds": 10,
                    "transfer": {"value": 6.2, "unit": "MBytes"},
                    "averageRate": {"value": 5.2, "unit": "Mbits/sec"},
                },
                "command": "iperf -c 192.168.1.3 -p 5001 -t 10",
                "config": {
                    "host": "192.168.1.3",
                    "duration": 10,
                    "scenario": "固定距离",
                    "deviceOutput": "TCP_RX:[Total] 0.00-10.04 6.226 MBytes 5.202 Mbits/sec",
                },
            }
        }
    )

    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "客户端（电脑 iperf）统计信息" in html
    assert "服务端（设备端）统计信息" in html
    assert "6.226 MBytes" in html


def test_ble_timing_report_includes_each_sample_and_average(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    metrics_a = {"scanMs": 130, "connectMs": 270, "serviceMs": 750, "notifyMs": 100, "authMs": 300, "totalMs": 1550}
    metrics_b = {"scanMs": 590, "connectMs": 1250, "serviceMs": 690, "notifyMs": 100, "authMs": 300, "totalMs": 2930}
    result = performance_reporting.save_performance_report(
        {
            "record": {
                "kind": "ble-performance",
                "testType": "timing",
                "config": {"scenario": "固定距离", "thresholds": {}},
                "summary": {"requested": 2, "succeeded": 2, "failed": 0, "metrics": {key: (metrics_a[key] + metrics_b[key]) / 2 for key in metrics_a}},
                "events": [{"type": "sample", "sample": 1, "metrics": metrics_a}, {"type": "sample", "sample": 2, "metrics": metrics_b}],
            }
        }
    )

    assert Path(result["html"]).name.startswith("固定距离_BLE 连接时长_")
    html = Path(result["html"]).read_text(encoding="utf-8")
    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    assert "每轮详细数据" in html
    assert "0.13 s" in html and "0.59 s" in html
    assert "平均扫描发现（s）" in html
    assert "平均连接准备总时长（s）" in html
    assert "状态查询 RTT" not in html
    assert "扫描到连接成功" not in html
    assert "每轮详细数据" in markdown
    assert "| 1 | 0.13 s" in markdown
    assert "状态查询 RTT" not in markdown


@pytest.mark.parametrize("test_type,specific,expected_label", [
    ("timing", {"samples": 5}, "连接样本数 · 样本数"),
    ("stability", {"durationSeconds": 86_400, "queryIntervalMs": 5_000, "businessMinIntervalMinutes": 30, "businessMaxIntervalMinutes": 90, "autoReconnect": True}, "长连接 · 随机业务间隔（分钟）"),
    ("cycle", {"cycles": 100, "cooldownMs": 1_000, "retries": 1}, "循环连接 · 循环次数"),
    ("stress", {"durationSeconds": 3_600, "autoReconnect": True}, "连续压测 · 持续时长（分钟）"),
    ("parametersweep", {"durationSeconds": 3_600, "autoReconnect": True}, "参数组合 · MTU（Bytes）"),
])
def test_each_single_esp32_ble_report_puts_preconditions_before_results(test_type: str, specific: dict, expected_label: str):
    config = {
        "scenario": "固定距离", "port": "COM3", "baudrate": 115200, "target": "LOCK001",
        "scanTimeoutMs": 10_000, "stageTimeoutMs": 15_000, "rssiIntervalMs": 5_000,
        "txPowerDbm": 3, "authKeyHex": "00112233445566778899AABBCCDDEEFF", **specific,
    }
    record = {
        "kind": "ble-performance", "testType": test_type, "config": config,
        "summary": {}, "events": [], "evaluation": {"message": "失败"},
    }

    html = performance_reporting._html({"generatedAt": "now", "record": record})
    markdown = performance_reporting._markdown({"generatedAt": "now", "record": record})

    assert "前置测试条件" in html and "前置测试条件" in markdown
    category, label = expected_label.split(" · ", 1)
    assert f"<h3>{category}</h3>" in html and label in html
    assert f"### {category}" in markdown and label in markdown
    assert html.index("前置测试条件") < html.index("统计信息")
    assert '<h3>ESP32</h3>' in html and "串口" in html
    assert '<h3>门锁</h3>' in html and '<h3>BLE</h3>' in html and "RSSI 采集间隔（s）" in html
    assert "00112233445566778899AABBCCDDEEFF" not in html


def test_ble_multi_client_report_preconditions_describe_single_concurrent_run():
    record = {
        "kind": "ble-performance", "testType": "ble-concurrency",
        "config": {
            "scenario": "固定距离", "ports": ["COM3", "COM4", "COM5"], "stages": [3],
            "baudrate": 115200, "target": "LOCK001", "scanTimeoutMs": 10_000,
            "stageTimeoutMs": 15_000, "rssiIntervalMs": 5_000, "txPowerDbm": 3,
            "stageDurationSeconds": 60, "queryIntervalMs": 1_000,
        },
        "summary": {}, "events": [], "evaluation": {"message": "失败"},
    }

    html = performance_reporting._html({"generatedAt": "now", "record": record})

    assert "前置测试条件" in html
    assert "COM3 / COM4 / COM5" in html
    assert '<h3>并发压测</h3>' in html and "并发客户端数" in html and ">3<" in html
    assert "并发阶梯" not in html and "每档持续时长" not in html
    assert html.index("前置测试条件") < html.index("统计信息")


def test_ble_concurrency_report_exposes_connection_rtt_reliability_and_capacity():
    client = {"port": "COM3", "status": "completed", "connectionMetrics": {"totalMs": 320},
              "querySucceeded": 299, "queryFailed": 1, "minRttMs": 18, "averageRttMs": 25,
              "p95RttMs": 42, "maxRttMs": 80, "disconnects": 0, "reconnects": 0}
    stage = {"concurrency": 1, "clientsSucceeded": 1, "clientsFailed": 0, "clientsStopped": 0,
             "rounds": [{"attempt": 1, "clients": [client]}]}
    record = {"kind": "ble-performance", "testType": "ble-concurrency", "config": {"scenario": "响应性能"},
              "summary": {"stages": [stage], "requestedConcurrentClients": 1, "verifiedConcurrentClients": 1,
                          "clientsSucceeded": 1, "clientsFailed": 0, "clientsStopped": 0,
                          "querySent": 300, "querySucceeded": 299, "queryFailed": 1,
                          "minConnectionTotalMs": 320, "averageConnectionTotalMs": 320, "maxConnectionTotalMs": 320,
                          "minRttMs": 18, "averageRttMs": 25, "p95RttMs": 42, "maxRttMs": 80,
                          "concurrentOverlapMs": 300000, "heartbeatTransactionsPerSecond": 1,
                          "businessSent": 300, "businessSucceeded": 300, "businessFailed": 0,
                          "businessMinRttMs": 20, "businessAverageRttMs": 30, "businessP95RttMs": 50,
                          "businessMaxRttMs": 70, "businessTransactionsPerSecond": 1, "businessFailureRate": 0,
                          "instructionStats": [
                              {"operation": "all-config", "name": "查询全部配置", "sent": 75,
                               "succeeded": 75, "failed": 0, "failureRate": 0,
                               "averageRttMs": 28, "maxRttMs": 52, "failureReasons": []},
                              {"operation": "device-info", "name": "查询设备信息", "sent": 75,
                               "succeeded": 74, "failed": 1, "failureRate": 1.333,
                               "averageRttMs": 31, "maxRttMs": 70,
                               "failureReasons": [{"code": "13", "count": 1}]},
                              {"operation": "lock", "name": "关锁", "sent": 75,
                               "succeeded": 75, "failed": 0, "failureRate": 0,
                               "averageRttMs": 30, "maxRttMs": 60, "failureReasons": []},
                              {"operation": "unlock", "name": "开锁", "sent": 75,
                               "succeeded": 75, "failed": 0, "failureRate": 0,
                               "averageRttMs": 29, "maxRttMs": 58, "failureReasons": []},
                          ],
                          "lossPercent": 0.333, "disconnects": 0, "reconnects": 0},
              "evaluation": {"message": "通过", "checks": []}}
    html = performance_reporting._html({"generatedAt": "now", "record": record})
    markdown = performance_reporting._markdown({"generatedAt": "now", "record": record})

    for text in (html, markdown):
        assert "请求/稳定并发客户端数" in text
        assert "连接准备最短/平均/最长" in text
        assert "心跳 RTT 最短/平均/P95/最长" in text
        assert "业务指令发送/成功/失败" in text
        assert "心跳发送/成功/失败（次）" in text
        assert "业务发送/成功/失败（次）" in text
        assert "业务指令 RTT 最短/平均/P95/最长" in text
        assert "各业务指令发送/成功/失败" in text
        assert "各业务指令平均/最长 RTT" in text
        assert "指令统计" in text
        for command_name in ("查询全部配置", "查询设备信息", "关锁", "开锁"):
            assert command_name in text
        assert "BLE 错误 13 × 1" in text
        assert "锁内部资源遥测" not in text
        assert "锁 MCU、内存和蓝牙栈内部占用" not in text
        assert "固件版本" not in text
        assert "初始连接失败" not in text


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
    assert Path(result["html"]).name.startswith("基准_Ping_")
    assert "基准" in Path(result["html"]).read_text(encoding="utf-8")


def test_wifi_suite_report_filename_contains_all_filled_scenarios(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    records = [
        {
            "kind": "wifi-performance",
            "testType": "ping",
            "config": {"scenario": "近距离"},
            "summary": {},
        },
        {
            "kind": "wifi-performance",
            "testType": "tcp",
            "config": {
                "scenario": "隔墙",
                "deviceOutput": "TCP_RX:[Total] 0.00-10.04 6.226 MBytes 5.202 Mbits/sec",
            },
            "summary": {},
        },
        {
            "kind": "wifi-performance",
            "testType": "udp",
            "config": {
                "scenario": "远距离",
                "deviceOutput": "UDP_RX:[Total] 0.00- 5.00 3.111 MBytes 5.221 Mbits/sec 192.168.1.2:54119",
            },
            "summary": {},
        },
    ]

    result = performance_reporting.save_performance_report(
        {
            "record": {
                "kind": "wifi-performance-suite",
                "testType": "wifi-suite",
                "config": {"scenario": "Ping、TCP、UDP综合测试"},
                "records": records,
            }
        }
    )

    assert Path(result["html"]).name.startswith(
        "近距离_隔墙_远距离_WiFi Ping、TCP、UDP 综合测试_"
    )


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


def test_ble_session_timeout_signals_stop_and_red_led():
    writes: list[dict] = []

    class FakeConnection:
        is_open = True

        def write(self, value: bytes) -> None:
            writes.append(json.loads(value.decode("utf-8")))

        def flush(self) -> None:
            return None

    session = ble_performance_runtime.BlePerformanceSession(
        "session-1",
        {"command": "run", "testType": "timing"},
        {"testType": "timing"},
        connection=FakeConnection(),
    )

    session._signal_failure_to_firmware()

    assert writes == [
        {"command": "stop", "id": "session-1"},
        {"command": "led", "color": "red"},
    ]


def test_ble_session_ids_are_six_character_random_alphanumeric_values(monkeypatch: pytest.MonkeyPatch):
    values = iter("A2B3C4")
    monkeypatch.setattr(ble_performance_runtime.secrets, "choice", lambda _alphabet: next(values))
    with ble_performance_runtime._BLE_PERFORMANCE_LOCK:
        assert ble_performance_runtime._new_ble_session_id() == "A2B3C4"


def test_ble_poll_includes_redacted_transmitted_commands():
    session = ble_performance_runtime.BlePerformanceSession("123456", {}, {"testType": "timing"})
    session.transmitted.append({"command": "run", "id": "123456"})
    payload = session.payload(0, 0)

    assert payload["transmittedCursor"] == 1
    assert payload["transmitted"] == [{"command": "run", "id": "123456"}]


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
    assert 'event.summary?.metrics || event.summary?.averageMetrics' in performance
    assert "成功样本的平均值" in index


# ---- ble_performance_runtime host-side behaviours ----


def test_ble_session_quiesce_sends_stop_and_drains_until_ack():
    writes: list[dict] = []
    lines = [b'{"type":"some-old-event"}\n', b'{"type":"ack","command":"stop"}\n']

    class FakeConnection:
        is_open = True

        def write(self, value: bytes) -> None:
            writes.append(json.loads(value.decode("utf-8")))

        def flush(self) -> None:
            return None

        def readline(self) -> bytes:
            return lines.pop(0) if lines else b""

    session = ble_performance_runtime.BlePerformanceSession(
        "s", {}, {"testType": "timing"}, connection=FakeConnection(),
    )
    session._quiesce_firmware()

    # Stop command must be sent; stale old-session lines are silently consumed.
    assert writes[0] == {"command": "stop"}
    assert len(lines) == 0  # both lines consumed


def test_ble_session_quiesce_returns_after_ack_quiet():
    """After the stop ack the method returns once the UART has been quiet for 0.6 s."""
    writes: list[dict] = []
    lines: list[bytes] = [b'{"type":"ack","command":"stop"}\n']

    class FakeConnection:
        is_open = True

        def write(self, value: bytes) -> None:
            writes.append(json.loads(value.decode("utf-8")))

        def flush(self) -> None:
            return None

        def readline(self) -> bytes:
            return lines.pop(0) if lines else b""

    session = ble_performance_runtime.BlePerformanceSession(
        "s2", {}, {"testType": "cycle"}, connection=FakeConnection(),
    )
    session._quiesce_firmware()

    assert writes == [{"command": "stop"}]


def test_build_stability_command_forwards_heartbeat_interval_fields():
    command, config = ble_performance_runtime.build_ble_performance_command(
        {
            "testType": "stability",
            "port": "COM3", "baudrate": 115200,
            "target": "AABBCC",
            "authKey": "00112233445566778899AABBCCDDEEFF",
            "scanTimeoutMs": 10000, "stageTimeoutMs": 15000,
            "durationSeconds": 600,
            "queryIntervalMs": 3000,
            "rssiIntervalMs": 2000,
            "businessMinIntervalMinutes": 30,
            "businessMaxIntervalMinutes": 90,
            "businessTrafficEnabled": True,
            "autoReconnect": False,
        }
    )
    assert command["testType"] == "stability"
    assert command["durationSeconds"] == 600
    assert command["queryIntervalMs"] == 3000  # now heartbeat interval
    assert command["rssiIntervalMs"] == 2000
    assert command["businessMinIntervalMs"] == 1800000
    assert command["businessMaxIntervalMs"] == 5400000
    assert command["businessTrafficEnabled"] is True
    assert config["businessMinIntervalMinutes"] == 30
    assert config["businessMaxIntervalMinutes"] == 90
    assert command["autoReconnect"] is False


def test_build_stability_command_rejects_reversed_business_interval_range():
    with pytest.raises(protocol.ProtocolError, match="最大间隔不能小于最小间隔"):
        ble_performance_runtime.build_ble_performance_command(
            {
                "testType": "stability",
                "port": "COM3",
                "target": "AABBCC",
                "authKey": "00112233445566778899AABBCCDDEEFF",
                "businessMinIntervalMinutes": 90,
                "businessMaxIntervalMinutes": 30,
            }
        )


def test_stability_evaluation_includes_random_business_failure_rate():
    result = performance_reporting.evaluate_ble_result(
        "stability",
        {
            "querySucceeded": 10,
            "queryFailed": 0,
            "disconnects": 0,
            "business": {
                "config": {"succeeded": 2, "failed": 0},
                "unlock": {"succeeded": 1, "failed": 1},
                "lock": {"succeeded": 2, "failed": 0},
            },
        },
        {"maxFailureRate": 1, "maxBusinessFailureRate": 10, "maxDisconnects": 0},
    )
    business_check = next(item for item in result["checks"] if "随机业务" in item["name"])
    assert business_check["actual"] == pytest.approx(100 / 6)
    assert business_check["passed"] is False


def test_build_stress_command_uses_response_driven_continuous_pressure():
    command, config = ble_performance_runtime.build_ble_performance_command(
        {
            "testType": "stress",
            "port": "COM4", "baudrate": 115200,
            "target": "DDEEFF",
            "authKey": "00112233445566778899AABBCCDDEEFF",
            "durationSeconds": 1800,
        }
    )
    assert command["testType"] == "stress"
    assert command["durationSeconds"] == 1800
    assert "startIntervalMs" not in command and "minIntervalMs" not in command and "stepEvery" not in command
    assert "startIntervalMs" not in config and "minIntervalMs" not in config and "stepEvery" not in config
    assert "allowActuator" not in command
    assert config["thresholds"] == {}


def test_build_ble_command_forwards_supported_tx_power_and_rejects_unsupported_power():
    body = {
        "testType": "timing", "port": "COM4", "target": "DDEEFF",
        "authKey": "00112233445566778899AABBCCDDEEFF", "txPowerDbm": -9,
    }
    command, config = ble_performance_runtime.build_ble_performance_command(body)
    assert command["txPowerDbm"] == -9
    assert config["txPowerDbm"] == -9
    body["txPowerDbm"] = -24
    command, config = ble_performance_runtime.build_ble_performance_command(body)
    assert command["txPowerDbm"] == -24
    assert config["txPowerDbm"] == -24
    body["txPowerDbm"] = 20
    command, config = ble_performance_runtime.build_ble_performance_command(body)
    assert command["txPowerDbm"] == 20
    assert config["txPowerDbm"] == 20
    for value in range(-24, 21):
        body["txPowerDbm"] = value
        command, config = ble_performance_runtime.build_ble_performance_command(body)
        assert command["txPowerDbm"] == config["txPowerDbm"] == value
        assert command["requireConnectionTxPower"] is True
        assert "actualTxPowerDbm" not in command and "actualTxPowerDbm" not in config
    for value in (-25, 21, -9.5, True, None, "", "nan"):
        body["txPowerDbm"] = value
        with pytest.raises(protocol.ProtocolError, match="txPowerDbm"):
            ble_performance_runtime.build_ble_performance_command(body)


def test_ble_concurrency_uses_the_same_tx_power_levels_as_single_lock_tests():
    body = {
        "ports": ["COM3"], "target": "LOCK001",
        "authKey": "01234567890123456789012345678901", "txPowerDbm": 20,
    }
    assert ble_concurrency_runtime.build_config(body)["txPowerDbm"] == 20
    for value in range(-24, 21):
        body["txPowerDbm"] = value
        assert ble_concurrency_runtime.build_config(body)["txPowerDbm"] == value
    for value in (-25, 21, True, 2.5):
        body["txPowerDbm"] = value
        with pytest.raises(protocol.ProtocolError, match="txPowerDbm"):
            ble_concurrency_runtime.build_config(body)


def test_ble_tx_power_input_exposes_custom_integer_range_and_feedback():
    source = (Path(__file__).resolve().parents[1] / "web" / "performance.mjs").read_text(encoding="utf-8")
    assert 'type: "number", min: "-24", max: "20", step: "1"' in source
    assert 'input.reportValidity()' in source
    assert 'onPowerEvent: showBleTxPower' in source
    assert '门锁 → ESP32' in source


def test_lock_wifi_rssi_summary_uses_lock_scan_values_only():
    summary = performance_runtime._summarize_lock_wifi_rssi([
        {"rssiDbm": -62.0}, {"rssiDbm": -58.0}, {"error": "SSID not found"},
    ])
    assert summary == {
        "samples": 2, "source": "lock-ble-wifi-scan", "available": True,
        "rssiDbmMin": -62.0, "rssiDbmAverage": -60.0, "rssiDbmMax": -58.0,
    }


def test_wifi_rssi_sampling_runs_at_start_periodically_and_at_end(monkeypatch):
    session = performance_runtime.WifiPerformanceSession(
        "rssi-test", [],
        {"testType": "ping", "lockWifiSsid": "test-ap", "bleSessionId": "ble-1",
         "wifiRssiIntervalSeconds": 0.01},
    )
    stages = []

    def fake_sample(stage):
        stages.append(stage)

    monkeypatch.setattr(session, "_sample_lock_wifi_rssi", fake_sample)
    session._start_lock_wifi_rssi_sampling()
    time.sleep(0.04)
    session._stop_lock_wifi_rssi_sampling()

    assert stages[0] == "开始"
    assert "周期" in stages
    assert stages[-1] == "结束"


def test_wifi_record_includes_rssi_sampling_interval(monkeypatch):
    session = performance_runtime.WifiPerformanceSession(
        "rssi-record", [], {"testType": "ping", "count": 1, "lockWifiSsid": "test-ap",
                             "bleSessionId": "ble-1", "wifiRssiIntervalSeconds": 30}
    )
    session.exit_code = 0
    monkeypatch.setattr(performance_reporting, "evaluate_wifi_result", lambda *_args: {})
    record = session.record()
    assert record["summary"]["wifiRssi"]["intervalSeconds"] == 30


def test_wifi_without_ble_session_skips_rssi_sampling_and_report_field(monkeypatch):
    session = performance_runtime.WifiPerformanceSession(
        "no-ble-rssi", [], {"testType": "ping", "count": 1, "wifiRssiIntervalSeconds": 30}
    )
    session.exit_code = 0
    monkeypatch.setattr(performance_reporting, "evaluate_wifi_result", lambda *_args: {})

    session._start_lock_wifi_rssi_sampling()
    session._stop_lock_wifi_rssi_sampling()
    record = session.record()

    assert session.lock_wifi_rssi_samples == []
    assert "wifiRssi" not in record["summary"]
    assert performance_reporting._wifi_rssi_text(record) == ""
    assert "锁端 WiFi RSSI" not in performance_reporting._wifi_sections_html([record])


def test_wifi_command_keeps_selected_ble_session(monkeypatch):
    monkeypatch.setattr(performance_runtime, "_iperf_executable", lambda _body: "iperf")

    _command, built = performance_runtime.build_wifi_command({
        "testType": "ping", "host": "192.168.1.1", "size": 32, "count": 3,
        "lockWifiSsid": "test-ap", "bleSessionId": "ble-session-1",
    })

    assert built["bleSessionId"] == "ble-session-1"


def test_performance_report_titles_and_rssi_are_specific(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    ping = {"kind": "wifi-performance", "testType": "ping", "command": "ping 192.168.1.1 -n 1",
            "config": {"scenario": "baseline", "thresholds": {"maxAverageMs": 100, "maxLossPercent": 1}},
            "summary": {"sent": 1, "received": 1, "lossPercent": 0, "averageMs": 2, "p95Ms": 2,
                        "wifiRssi": {"available": True, "intervalSeconds": 5, "samples": 3,
                                     "rssiDbmMin": -63, "rssiDbmAverage": -60, "rssiDbmMax": -58}}}
    result = performance_reporting.save_performance_report({"record": ping})
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "Ping 测试报告" in html
    assert "锁端 WiFi RSSI（BLE 扫描）" in html
    assert "-63" in html and "-60" in html and "-58" in html
    assert "采集间隔（秒）" in html and "有效样本数" in html
    assert performance_reporting._performance_report_title({"kind": "wifi-performance-suite"}) == "WiFi Ping、TCP、UDP 综合测试报告"


def test_build_parameter_sweep_uses_firmware_camel_case_and_safe_read_only_ladder():
    command, config = ble_performance_runtime.build_ble_performance_command(
        {
            "testType": "parameterSweep", "port": "COM4", "target": "DDEEFF",
            "authKey": "00112233445566778899AABBCCDDEEFF", "durationSeconds": 60,
        }
    )
    assert command["testType"] == "parameterSweep"
    assert "startIntervalMs" not in command and "minIntervalMs" not in command and "stepEvery" not in command
    assert config["testType"] == "parametersweep"
    assert command["autoReconnect"] is True
    assert "allowActuator" not in command


def test_parameter_sweep_watchdog_reserves_all_twenty_groups():
    assert ble_performance_runtime._command_watchdog_seconds(
        {"testType": "parametersweep", "durationSeconds": 60}, 55.0
    ) == 2300.0


def test_cycle_watchdogs_cover_all_rounds_and_long_cooldown():
    config = {"testType": "cycle", "cycles": 3, "retries": 1, "cooldownMs": 60_000}

    assert ble_performance_runtime._command_watchdog_seconds(config, 55.0) == 515.0
    assert ble_performance_runtime._activity_watchdog_seconds(config, 55.0) == 65.0


def test_timing_watchdog_covers_warmup_and_every_sample():
    assert ble_performance_runtime._command_watchdog_seconds(
        {"testType": "timing", "samples": 3}, 55.0
    ) == 226.5


def test_ble_progress_timeout_message_contains_last_stage_and_wait_time():
    message = ble_performance_runtime._watchdog_error_message(
        {"testType": "cycle"},
        last_event_type="progress",
        last_stage="cycle-cooldown",
        silent_seconds=65.2,
        limit_seconds=65.0,
        command_expired=False,
    )

    assert "模式=cycle" in message
    assert "最后事件=progress" in message
    assert "最后阶段=cycle-cooldown" in message
    assert "已静默65.2秒" in message


def test_host_summarizes_raw_stress_events_without_firmware_calculation():
    summary = performance_reporting.summarize_ble_performance_events("stress", {}, [
        {"type": "query-result", "sequence": 1, "operation": "all-config", "success": True, "rttMs": 30, "elapsedMs": 1000, "requestBytes": 33, "responseBytes": 80},
        {"type": "query-result", "sequence": 2, "operation": "unlock", "success": False, "rttMs": 1000, "elapsedMs": 2000, "requestBytes": 33, "responseBytes": 0, "errorCode": 19},
        {"type": "rssi", "value": -55}, {"type": "rssi", "value": -65},
        {"type": "disconnect", "reason": 8, "category": "remote-or-link"},
        {"type": "reconnect", "success": True, "elapsedMs": 320, "consecutiveFailures": 0},
    ])
    assert summary["querySent"] == 2
    assert summary["commandSent"] == 2 and summary["commandSucceeded"] == 1 and summary["commandFailed"] == 1
    assert summary["instructionStats"] == [
        {"operation": "all-config", "name": "查询全部配置", "sent": 1, "succeeded": 1, "failed": 0, "failureRate": 0.0, "averageRttMs": 30.0, "maxRttMs": 30.0, "failureReasons": []},
        {"operation": "unlock", "name": "开锁", "sent": 1, "succeeded": 0, "failed": 1, "failureRate": 100.0, "averageRttMs": None, "maxRttMs": None, "failureReasons": [{"code": "19", "count": 1}]},
    ]
    assert summary["lossPercent"] == 50.0
    assert summary["averageRttMs"] == 30.0
    assert summary["downlinkThroughputKbps"] == 0.264
    assert summary["uplinkThroughputKbps"] == 0.32
    assert summary["rssiAverage"] == -60.0
    assert summary["disconnectReasons"] == [{"code": 8, "category": "remote-or-link"}]
    assert summary["averageReconnectMs"] == 320.0


def test_host_summarizes_stability_connection_and_heartbeat_response_time():
    summary = performance_reporting.summarize_ble_performance_events("stability", {
        "querySent": 4, "querySucceeded": 3, "queryFailed": 1, "dataDurationMs": 4000,
    }, [
        {"type": "sample", "sample": 1, "metrics": {"scanMs": 100, "connectMs": 80,
         "serviceMs": 60, "notifyMs": 20, "authMs": 40, "totalMs": 300}},
        {"type": "query-result", "operation": "heartbeat", "success": True, "rttMs": 20,
         "elapsedMs": 1000, "requestBytes": 13, "responseBytes": 13},
        {"type": "query-result", "operation": "heartbeat", "success": True, "rttMs": 40,
         "elapsedMs": 2000, "requestBytes": 13, "responseBytes": 13},
        {"type": "query-result", "operation": "heartbeat", "success": False, "rttMs": 1000,
         "elapsedMs": 3000, "requestBytes": 13, "responseBytes": 0},
        {"type": "query-result", "operation": "heartbeat", "success": True, "rttMs": 30,
         "elapsedMs": 4000, "requestBytes": 13, "responseBytes": 13},
    ])

    assert summary["connectionMetrics"]["totalMs"] == 300
    assert summary["querySent"] == 4
    assert summary["querySucceeded"] == 3 and summary["queryFailed"] == 1
    assert summary["failureRate"] == 25
    assert (summary["minRttMs"], summary["averageRttMs"], summary["p95RttMs"], summary["maxRttMs"]) == (20, 30, 40, 40)
    assert summary["heartbeatTransactionsPerSecond"] == 1
    assert summary["downlinkBytes"] == 52 and summary["uplinkBytes"] == 39


def test_host_summarizes_stability_business_workload_separately_from_heartbeats():
    summary = performance_reporting.summarize_ble_performance_events("stability", {"dataDurationMs": 4000}, [
        {"type": "query-result", "operation": "heartbeat", "success": True, "rttMs": 20, "elapsedMs": 1000},
        {"type": "query-result", "operation": "all-config", "success": True, "rttMs": 30, "elapsedMs": 1500},
        {"type": "query-result", "operation": "device-info", "success": False, "rttMs": 1000, "elapsedMs": 2500},
        {"type": "query-result", "operation": "all-config", "success": True, "rttMs": 50, "elapsedMs": 3500},
    ])

    assert summary["querySent"] == 1
    assert summary["businessSent"] == 3
    assert summary["businessSucceeded"] == 2
    assert summary["businessFailed"] == 1
    assert summary["businessFailureRate"] == pytest.approx(33.333)
    assert (summary["businessMinRttMs"], summary["businessAverageRttMs"], summary["businessP95RttMs"], summary["businessMaxRttMs"]) == (30, 40, 50, 50)
    assert summary["businessTransactionsPerSecond"] == .75


def test_ble_concurrency_evaluation_requires_capacity_connection_rtt_reliability_and_no_disconnects():
    summary = {"requestedConcurrentClients": 3, "verifiedConcurrentClients": 3, "clientsFailed": 0,
               "initialConnectionFailures": 0, "maxConnectionTotalMs": 800, "p95RttMs": 60,
               "lossPercent": 0, "businessFailureRate": 0, "disconnects": 0}
    evaluation = performance_reporting.evaluate_ble_result("ble-concurrency", summary, {})
    assert evaluation["passed"]
    assert [item["name"] for item in evaluation["checks"]] == [
        "客户端失败数", "稳定并发客户端数", "最慢连接准备总时长",
        "最差客户端心跳 P95 RTT", "心跳失败率", "业务指令失败率", "断线次数",
    ]


def test_serial_port_listing_deduplicates_windows_device_names(monkeypatch: pytest.MonkeyPatch):
    class Port:
        def __init__(self, device, serial_number):
            self.device = device
            self.description = "USB serial"
            self.hwid = serial_number
            self.vid = 1
            self.pid = 2
            self.serial_number = serial_number

    class ListPorts:
        @staticmethod
        def comports():
            return [Port("COM3", "first"), Port("com3", "duplicate"), Port("COM6", "second")]

    monkeypatch.setattr(serial_support, "serial_modules", lambda: (object(), ListPorts))
    payload = serial_support.list_serial_ports()

    assert [item["device"] for item in payload["ports"]] == ["COM3", "COM6"]
    assert payload["ports"][0]["serialNumber"] == "first"


def test_host_repairs_uart_merged_operation_field_in_ble_stress_event():
    summary = performance_reporting.summarize_ble_performance_events("stress", {}, [
        {"type": "query-result", "sequencoperation": "lock", "success": True,
         "rttMs": 40, "elapsedMs": 100, "requestBytes": 16, "responseBytes": 18},
    ])
    assert summary["commandSent"] == 1
    assert summary["instructionStats"][0]["operation"] == "lock"
    assert summary["repairedUartEvents"] == 1


def test_ble_rssi_uses_final_firmware_summary_when_uart_samples_are_missing():
    summary = performance_reporting.summarize_ble_performance_events("timing", {
        "requested": 2, "succeeded": 2, "failed": 0,
        "rssiSamples": 4, "rssiSum": -253, "rssiMin": -68, "rssiAverage": -63.25, "rssiMax": -59,
    }, [{"type": "result", "status": "completed"}])

    assert summary["rssiSamples"] == 4
    assert summary["rssiMin"] == -68
    assert summary["rssiAverage"] == -63.25
    assert summary["rssiMax"] == -59


def test_ble_rssi_uses_complete_firmware_counters_when_some_uart_samples_are_missing():
    summary = performance_reporting.summarize_ble_performance_events("stability", {
        "rssiSamples": 4, "rssiSum": -250, "rssiMin": -66, "rssiMax": -59,
    }, [{"type": "rssi", "value": -66}, {"type": "rssi", "value": -64}])

    assert summary["rssiSamples"] == 4
    assert summary["rssiAverage"] == -62.5


def test_stress_report_has_ladder_disconnect_and_parameter_sweep_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(performance_reporting, "REPORT_ROOT", tmp_path)
    result = performance_reporting.save_performance_report({"record": {
        "kind": "ble-performance", "testType": "parametersweep", "config": {"scenario": "固定距离", "thresholds": {}},
        "summary": {"querySucceeded": 1, "queryFailed": 0, "maxRttMs": 30, "lossPercent": 0},
        "events": [
            {"type": "query-result", "sequence": 1, "operation": "all-config", "success": True, "rttMs": 30, "requestBytes": 33, "responseBytes": 80},
            {"type": "disconnect", "reason": 8, "category": "remote-or-link"},
            {"type": "sweep-result", "group": 1, "requestedMtu": 23, "actualMtu": 23, "requestedConnectionIntervalMs": 20, "summary": {"querySucceeded": 1, "queryFailed": 0, "maxRttMs": 30}},
        ],
    }})
    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "指令统计" in markdown and "阶梯查询明细" not in markdown and "档位(ms)" not in markdown
    assert "断链原因" in markdown and "BLE 链路参数组合对比" in markdown
    assert "指令发送" in html and "查询全部配置" in html and "RSSI 最弱/平均/最强" in html
    assert "请求/实际连接间隔" in html
