import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_URI = (ROOT / "web" / "performance-summary.mjs").as_uri()


def render_summary(record: dict) -> str:
    script = (
        f'import {{ wifiResultSummary }} from {json.dumps(MODULE_URI)};'
        f'console.log(wifiResultSummary({json.dumps(record, ensure_ascii=False)}));'
    )
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def test_mqtt_concurrency_completion_uses_concurrency_metrics_not_throughput():
    text = render_summary({
        "testType": "mqtt-concurrency",
        "evaluation": {"message": "失败"},
        "summary": {"mqtt": {
            "totalRequests": 50,
            "succeeded": 45,
            "timedOut": 5,
            "tps": 8.2,
            "lossPercent": 10,
            "p95RttMs": 1200,
            "crossedReplies": 0,
        }},
    })

    assert text == "失败：请求 50，成功 45，超时 5，TPS 8.2，丢失 10%，P95 RTT 1200 ms，串包 0"
    assert "吞吐" not in text


def test_each_wifi_completion_type_avoids_placeholder_throughput():
    records = [
        {"testType": "ping", "summary": {"sent": 10, "received": 9, "lossPercent": 10}},
        {"testType": "tcp", "summary": {}},
        {"testType": "udp", "summary": {}},
        {"testType": "stress", "summary": {"tcp": {}, "ping": {}}},
        {"testType": "mqtt-blocking", "summary": {"tcp": {}, "mqtt": {"sent": 10, "received": 0, "timedOut": 10}}},
        {"testType": "wifi-stability", "summary": {"mqtt": {}}},
        {"testType": "unknown", "summary": {}},
    ]

    texts = [render_summary(record) for record in records]

    assert all("吞吐 -" not in text for text in texts)
    assert "未解析到吞吐数据" in texts[1]
    assert "未解析到吞吐数据" in texts[2]
    assert "未解析到 TCP 吞吐数据" in texts[3]
    assert "未解析到 TCP 吞吐数据" in texts[4]


def test_wifi_stability_completion_uses_config_probe_and_disconnect_metrics():
    text = render_summary({
        "testType": "wifi-stability",
        "evaluation": {"message": "通过"},
        "summary": {"mqtt": {
            "sent": 3,
            "received": 2,
            "timedOut": 1,
            "deviceDisconnectReports": 1,
            "brokerDisconnects": 0,
        }},
    })

    assert text == "通过：配置查询应答 2/3，超时 1；锁断开 1 次，Broker 异常断开 0 次"
    assert "Ping" not in text


def test_tcp_completion_uses_device_average_rate_when_pc_rate_is_missing():
    text = render_summary({
        "testType": "tcp",
        "evaluation": {"message": "通过"},
        "summary": {"deviceAverageRate": {"value": 9.3, "unit": "Mbits/sec"}},
    })

    assert text == "通过：吞吐 9.3 Mbps"
