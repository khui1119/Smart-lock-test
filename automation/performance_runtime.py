from __future__ import annotations

import ipaddress
import json
import locale
import math
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol

from automation.mqtt_log_format import mqtt_log


def _mqtt_blocking_operations() -> list[dict[str, Any]]:
    """Safe, response-driven business sequence used by MQTT load testing."""
    pressure_code = f"8{uuid.uuid4().int % 100_000:05d}"
    return [
        {"name": "查询全部配置", "cmd": "getConfig", "data": None},
        {"name": "查询设备信息", "cmd": "getConfig", "data": "sysInfo"},
        {"name": "查询门锁配置", "cmd": "getConfig", "data": "doorInfo"},
        {"name": "查询白名单", "cmd": "getPermission", "data": {"page": 0, "size": 5}},
        {"name": "新增压测白名单", "cmd": "insertPermission", "data": {"type": 0, "code": pressure_code, "repeat": 0}},
        {"name": "查询压测白名单", "cmd": "getPermission", "data": {"page": 0, "size": 5, "code": pressure_code}},
        {"name": "删除压测白名单", "cmd": "delPermission", "data": {"type": 0, "code": pressure_code}},
        {"name": "开锁", "cmd": "control", "data": {"command": 1}},
        {"name": "查询门锁状态", "cmd": "getConfig", "data": "doorInfo"},
        {"name": "落锁", "cmd": "control", "data": {"command": 2}},
    ]


_BANDWIDTH_PATTERN = re.compile(r"^[1-9]\d*(?:\.\d+)?[KMG]?$", re.IGNORECASE)
_PING_RTT_PATTERN = re.compile(r"(?:time|时间)([=<])\s*(\d+(?:\.\d+)?)\s*ms", re.IGNORECASE)
_IPERF_RATE_PATTERN = re.compile(r"([0-9.]+)\s+([KMG]?bits/sec)", re.IGNORECASE)
_IPERF_INTERVAL_PATTERN = re.compile(r"([0-9.]+)-([0-9.]+)\s+sec", re.IGNORECASE)
_IPERF_TRANSFER_PATTERN = re.compile(r"([0-9.]+)\s+([KMG]?Bytes)", re.IGNORECASE)
_IPERF_TCP_SAMPLE_PATTERN = re.compile(
    r"^\s*\[\s*(?P<stream>SUM|\d+)\s*\]\s+"
    r"(?P<start>[0-9.]+)\s*-\s*(?P<end>[0-9.]+)\s+sec\s+"
    r"(?P<transfer>[0-9.]+)\s+(?P<transfer_unit>[KMG]?Bytes)\s+"
    r"(?P<rate>[0-9.]+)\s+(?P<rate_unit>[KMG]?bits/sec)",
    re.IGNORECASE,
)
_IPERF_UDP_PATTERN = re.compile(
    r"([0-9.]+)\s*ms\s+(\d+)\s*/\s*(\d+)\s*\(([0-9.]+)%\)",
    re.IGNORECASE,
)
_WIFI_SIGNAL_PATTERN = re.compile(r"^\s*(?:Signal|信号)\s*:\s*(\d+)\s*%\s*$", re.IGNORECASE | re.MULTILINE)
_MQTT_STABILITY_INSTRUCTIONS = {"config": "查询全部配置", "unlock": "开锁", "lock": "落锁"}


def _device_output_log_lines(value: Any, maximum_lines: int = 100) -> list[str]:
    lines = [line.strip() for line in str(value or "").splitlines() if line.strip()]
    if not lines:
        return ["[TCP][设备端] 未填写设备端日志；平台只自动采集电脑端 iperf，设备端输出需粘贴后用于报告统计"]
    shown = lines[:maximum_lines]
    result = [f"[TCP][设备端] 已载入 {len(lines)} 行设备日志"]
    result.extend(f"[TCP][设备端] {line}" for line in shown)
    if len(lines) > maximum_lines:
        result.append(f"[TCP][设备端] 其余 {len(lines) - maximum_lines} 行已省略")
    return result


def _float_value(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _mqtt_reason_code_value(reason_code: Any) -> int:
    """Normalize paho-mqtt v1 ints and v2 ReasonCode objects."""
    value = getattr(reason_code, "value", reason_code)
    return int(value)


def _integer(body: dict[str, Any], key: str, minimum: int, maximum: int) -> int:
    try:
        value = int(str(body.get(key)))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError(f"{key} 必须是整数") from exc
    if not minimum <= value <= maximum:
        raise protocol.ProtocolError(f"{key} 必须在 {minimum}~{maximum} 之间")
    return value


def _ipv4(body: dict[str, Any]) -> str:
    value = str(body.get("host") or "").strip()
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise protocol.ProtocolError("目标IP格式错误") from exc
    if address.version != 4:
        raise protocol.ProtocolError("首版仅支持IPv4目标")
    return str(address)


def _iperf_executable(body: dict[str, Any]) -> str:
    configured = str(body.get("iperfPath") or "").strip()
    executable = configured or shutil.which("iperf")
    if not executable:
        raise protocol.ProtocolError("未找到iperf2，请安装iperf2或配置iperfPath")
    if configured and not shutil.which(configured):
        from pathlib import Path

        if not Path(configured).is_file():
            raise protocol.ProtocolError("iperfPath文件不存在")
    return executable


def build_wifi_command(body: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    test_type = str(body.get("testType") or "").strip().lower()
    scenario = str(body.get("scenario") or "").strip()
    if test_type != "mqtt-concurrency":
        host = _ipv4(body)
    lock_wifi_ssid = str(body.get("lockWifiSsid") or "").strip()
    ble_session_id = str(body.get("bleSessionId") or "").strip()
    if ble_session_id and not lock_wifi_ssid:
        raise protocol.ProtocolError("请填写锁端 WiFi SSID，用于 BLE 扫描采集 RSSI")
    if test_type == "mqtt-concurrency":
        from automation.mqtt_business_concurrency import parse_stages
        broker = body.get("mqtt") or {}
        broker_host = str(broker.get("host") or "").strip()
        device_uuid = str(broker.get("uuid") or "").strip()
        if not broker_host or not device_uuid:
            raise protocol.ProtocolError("MQTT 业务并发压力测试需要填写 Broker 地址和设备 UUID")
        command = []
        config = {
            "mqtt": {"host": broker_host, "port": _integer({"port": broker.get("port", 1883)}, "port", 1, 65535),
                     "username": str(broker.get("username") or ""), "password": str(broker.get("password") or ""),
                     "uuid": device_uuid, "keepalive": _integer({"keepalive": broker.get("keepalive", 30)}, "keepalive", 5, 65535)},
            "stages": parse_stages(body.get("concurrencyStages")),
            "stageRounds": _integer(body, "stageRounds", 1, 10_000),
            "clientIntervalMs": _integer(body, "clientIntervalMs", 0, 60_000),
            "requestTimeoutMs": _integer(body, "requestTimeoutMs", 100, 60_000),
        }
    if test_type == "ping":
        size = _integer(body, "size", 0, 65500)
        count = _integer(body, "count", 1, 100000)
        command = ["ping", host, "-l", str(size), "-n", str(count)]
        config = {"host": host, "size": size, "count": count}
    elif test_type == "wifi-stability":
        duration = _integer(body, "duration", 10, 604_800)
        ping_size = _integer(body, "pingSize", 0, 65_500)
        broker = body.get("mqtt") or {}
        broker_host = str(broker.get("host") or "").strip()
        if not broker_host:
            raise protocol.ProtocolError("WiFi 稳定性测试需要填写 MQTT 地址")
        mqtt_config = {
            "host": broker_host,
            "port": _integer({"port": broker.get("port", 1883)}, "port", 1, 65535),
            "username": str(broker.get("username") or ""),
            "password": str(broker.get("password") or ""),
            "clientId": f"wifi-stability-{uuid.uuid4().hex[:8]}",
            "uuid": str(broker.get("uuid") or "").strip(),
            "keepalive": _integer({"keepalive": broker.get("keepalive", 30)}, "keepalive", 5, 65535),
            "businessMinIntervalMinutes": _integer({"businessMinIntervalMinutes": body.get("businessMinIntervalMinutes", 30)}, "businessMinIntervalMinutes", 1, 10_080),
            "businessMaxIntervalMinutes": _integer({"businessMaxIntervalMinutes": body.get("businessMaxIntervalMinutes", 90)}, "businessMaxIntervalMinutes", 1, 10_080),
            "timeoutMs": _integer(body, "mqttProbeTimeoutMs", 100, 60_000),
        }
        if mqtt_config["businessMaxIntervalMinutes"] < mqtt_config["businessMinIntervalMinutes"]:
            raise protocol.ProtocolError("随机业务最大间隔不能小于最小间隔")
        if not mqtt_config["uuid"]:
            raise protocol.ProtocolError("WiFi 稳定性测试需要填写设备 UUID")
        count = max(1, duration)
        command = ["ping", host, "-l", str(ping_size), "-n", str(count)]
        config = {"host": host, "duration": duration, "pingSize": ping_size, "pingCount": count,
                  "pingCommand": command, "mqtt": mqtt_config}
    elif test_type in {"tcp", "udp", "stress", "mqtt-blocking"}:
        port = _integer(body, "port", 1, 65535)
        duration = _integer(body, "duration", 1, 86400)
        interval = _integer(body, "interval", 1, 60)
        command = [_iperf_executable(body), "-c", host]
        if test_type == "udp":
            bandwidth = str(body.get("bandwidth") or "").strip().upper()
            if not _BANDWIDTH_PATTERN.fullmatch(bandwidth):
                raise protocol.ProtocolError("bandwidth格式错误，例如5M或500K")
            # Let iperf2 choose its default UDP datagram size instead of
            # exposing a caller-forced packet length in the UI.
            command.extend(["-u", "-p", str(port), "-b", bandwidth])
            config = {
                "host": host,
                "port": port,
                "bandwidth": bandwidth,
                "duration": duration,
                "interval": interval,
            }
        else:
            parallel = _integer(body, "parallel", 1, 32)
            command.extend(["-p", str(port), "-P", str(parallel)])
            config = {
                "host": host,
                "port": port,
                "parallel": parallel,
                "duration": duration,
                "interval": interval,
            }
        command.extend(["-t", str(duration), "-i", str(interval)])
        if test_type in {"stress", "mqtt-blocking"}:
            ping_size = _integer(body, "pingSize", 0, 65500)
            # Windows ping sends about once per second. Keep its run time aligned
            # with the TCP/MQTT test even when an old browser value is submitted.
            ping_count = duration
            config.update(
                {
                    "pingSize": ping_size,
                    "pingCount": ping_count,
                    "pingCommand": [
                        "ping",
                        host,
                        "-l",
                        str(ping_size),
                        "-n",
                        str(ping_count),
                    ],
                }
            )
        if test_type == "mqtt-blocking":
            broker = body.get("mqtt") or {}
            broker_host = str(broker.get("host") or "").strip()
            if not broker_host:
                raise protocol.ProtocolError("MQTT堵塞压测需要填写 MQTT 地址")
            mqtt_port = _integer({"port": broker.get("port", 1883)}, "port", 1, 65535)
            mqtt_interval = _integer(body, "mqttIntervalMs", 1, 60000)
            mqtt_timeout = _integer(body, "mqttTimeoutMs", 100, 60000)
            mqtt_config = {
                "host": broker_host,
                "port": mqtt_port,
                "username": str(broker.get("username") or ""),
                "clientId": f"wifi-blocking-{uuid.uuid4().hex[:8]}",
                "uuid": str(broker.get("uuid") or "").strip(),
                "keepalive": _integer({"keepalive": broker.get("keepalive", 30)}, "keepalive", 5, 65535),
                "operations": _mqtt_blocking_operations(),
                "durationSeconds": duration,
                "intervalMs": mqtt_interval,
                "timeoutMs": mqtt_timeout,
            }
            if not mqtt_config["uuid"]:
                raise protocol.ProtocolError("MQTT堵塞压测需要填写设备 UUID")
            mqtt_config["password"] = str(broker.get("password") or "")
            config["mqtt"] = mqtt_config
    elif test_type != "mqtt-concurrency":
        raise protocol.ProtocolError("仅支持 ping、tcp、udp、stress、mqtt-blocking、wifi-stability")
    thresholds = body.get("thresholds") or {}
    config["thresholds"] = thresholds if isinstance(thresholds, dict) else {}
    config["scenario"] = scenario
    config["lockWifiSsid"] = lock_wifi_ssid
    config["bleSessionId"] = ble_session_id
    if test_type in {"tcp", "udp", "stress", "mqtt-blocking"}:
        config["deviceOutput"] = str(body.get("deviceOutput") or "")
    config["wifiRssiIntervalSeconds"] = _integer(
        {"wifiRssiIntervalSeconds": body.get("wifiRssiIntervalSeconds", 5)},
        "wifiRssiIntervalSeconds",
        5,
        3600,
    )
    return command, {"testType": test_type, **config}


def _decode_line(raw: bytes) -> str:
    preferred = locale.getpreferredencoding(False) or "utf-8"
    for encoding in (preferred, "utf-8", "gb18030"):
        try:
            return raw.decode(encoding).rstrip("\r\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").rstrip("\r\n")


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[index], 3)


def _lock_wifi_rssi_snapshot(ssid: str, session_id: str = "") -> dict[str, Any]:
    """Read target AP RSSI from lock-side WiFi scan through active BLE."""
    from automation.ble_runtime import BLE_SESSIONS, BLE_SESSIONS_LOCK, run_ble_visual_case
    with BLE_SESSIONS_LOCK:
        if session_id:
            session = BLE_SESSIONS.get(session_id)
            sessions = [session] if session and session.status().get("connected") and session.status().get("authenticated") else []
        else:
            sessions = [item for item in BLE_SESSIONS.values() if item.status().get("connected") and item.status().get("authenticated")]
    if len(sessions) != 1:
        return {"source": "lock-ble-wifi-scan", "available": False, "error": "请先在 WiFi 性能页面连接并认证 BLE 门锁"}
    session_id = sessions[0].session_id
    try:
        run_ble_visual_case({"caseId": "wifi.scanOn", "sessionId": session_id, "ble": {"headerMode": "none"}, "timeout": 8})
        time.sleep(2)
        result = run_ble_visual_case({"caseId": "wifi.list", "sessionId": session_id, "ble": {"headerMode": "none"}, "timeout": 12})
        wifi_list = next((message.get("payload", {}).get("wifiList") for message in result.get("received") or [] if isinstance(message, dict) and isinstance(message.get("payload", {}).get("wifiList"), list)), [])
        matched = [item for item in wifi_list if str(item.get("ssid") or "") == ssid]
        if not matched:
            return {"source": "lock-ble-wifi-scan", "available": False, "ssid": ssid, "error": "锁端扫描列表未找到目标 SSID"}
        best = max(matched, key=lambda item: _float_value(item.get("rssi"), -999) or -999)
        return {"source": "lock-ble-wifi-scan", "available": True, "ssid": ssid, "rssiDbm": _float_value(best.get("rssi")), "bssid": best.get("bssid")}
    except Exception as exc:
        return {"source": "lock-ble-wifi-scan", "available": False, "ssid": ssid, "error": str(exc)}
    finally:
        try:
            run_ble_visual_case({"caseId": "wifi.scanOff", "sessionId": session_id, "ble": {"headerMode": "none"}, "timeout": 8})
        except Exception:
            pass


def _summarize_lock_wifi_rssi(samples: list[dict[str, Any]]) -> dict[str, Any]:
    values = [_float_value(item.get("rssiDbm")) for item in samples]
    values = [value for value in values if value is not None]
    if not values:
        errors = [str(item.get("error")) for item in samples if item.get("error")]
        return {"samples": 0, "source": "lock-ble-wifi-scan", "available": False, "error": errors[-1] if errors else "未采集到锁端 WiFi RSSI"}
    return {
        "samples": len(values), "source": "lock-ble-wifi-scan", "available": True,
        "rssiDbmMin": min(values), "rssiDbmAverage": round(sum(values) / len(values), 2), "rssiDbmMax": max(values),
    }


def _empty_mqtt_stability_summary() -> dict[str, Any]:
    return {"sent": 0, "received": 0, "timedOut": 0, "lossPercent": 100.0,
            "business": {name: {"succeeded": 0, "failed": 0, "averageRttMs": 0, "maxRttMs": 0} for name in ("config", "unlock", "lock")},
            "businessDetails": [],
            "clientConnects": 0, "clientDisconnects": 0,
            "deviceConnectReports": 0, "deviceDisconnectReports": 0, "deviceReconnectReports": 0,
            "consecutiveFailures": 0, "maxConsecutiveFailures": 0,
            "averageReconnectMs": None, "maxReconnectMs": None,
            "minRttMs": None, "averageRttMs": None, "maxRttMs": None, "p95RttMs": None}


def _new_mqtt_stability_business_detail(
    sequence: int,
    operation: str,
    command_name: str,
    topic: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "sequence": sequence,
        "operation": operation,
        "cmd": command_name,
        "serialNo": str(payload.get("serialNo") or ""),
        "sentAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sentTopic": topic,
        "sentPayload": dict(payload),
        "status": "pending",
        "rttMs": None,
        "replyAt": None,
        "replyTopic": None,
        "replyPayload": None,
        "failureReason": None,
    }


def _finish_mqtt_stability_business_detail(
    detail: dict[str, Any],
    *,
    status: str,
    rtt_ms: float | None = None,
    reply_topic: str | None = None,
    reply_payload: dict[str, Any] | None = None,
    failure_reason: str | None = None,
) -> None:
    detail.update({
        "status": status,
        "rttMs": round(rtt_ms, 3) if rtt_ms is not None else None,
        "replyAt": time.strftime("%Y-%m-%d %H:%M:%S") if reply_payload is not None else None,
        "replyTopic": reply_topic,
        "replyPayload": dict(reply_payload) if reply_payload is not None else None,
        "failureReason": failure_reason,
    })


def summarize_wifi_result(test_type: str, config: dict[str, Any], lines: list[str], exit_code: int) -> dict[str, Any]:
    if test_type == "ping":
        samples = [
            float(match.group(2)) / 2 if match.group(1) == "<" else float(match.group(2))
            for line in lines
            for match in [_PING_RTT_PATTERN.search(line)]
            if match
        ]
        requested = int(config["count"])
        received = len(samples)
        return {
            "exitCode": exit_code,
            "sent": requested,
            "received": received,
            "lost": max(0, requested - received),
            "lossPercent": round(max(0, requested - received) * 100 / requested, 3),
            "minMs": min(samples) if samples else None,
            "averageMs": round(sum(samples) / received, 3) if samples else None,
            "maxMs": max(samples) if samples else None,
            "p50Ms": _percentile(samples, 0.50),
            "p95Ms": _percentile(samples, 0.95),
            "p99Ms": _percentile(samples, 0.99),
            "statistics": {
                "sent": requested,
                "received": received,
                "lost": max(0, requested - received),
                "lossPercent": round(max(0, requested - received) * 100 / requested, 3),
                "minMs": min(samples) if samples else None,
                "maxMs": max(samples) if samples else None,
                "averageMs": round(sum(samples) / received, 3) if samples else None,
            },
        }
    if test_type in {"stress", "mqtt-blocking"}:
        ping_lines = [
            line.removeprefix("[ping] ").removeprefix("[PING] ")
            for line in lines
            if line.startswith(("[ping] ", "[PING] "))
        ]
        iperf_lines = [
            line.removeprefix("[iperf] ").removeprefix("[TCP][电脑端] ")
            for line in lines
            if line.startswith(("[iperf] ", "[TCP][电脑端] "))
        ]
        result = {
            "exitCode": exit_code,
            "ping": summarize_wifi_result("ping", {"count": config["pingCount"]}, ping_lines, exit_code),
            "tcp": summarize_wifi_result("tcp", config, iperf_lines, exit_code),
        }
        if test_type == "mqtt-blocking":
            result["mqtt"] = config.get("mqttSummary") or {
                "sent": 0, "received": 0, "timedOut": 0, "lossPercent": 100.0,
                "minRttMs": None, "averageRttMs": None, "maxRttMs": None, "p95RttMs": None,
            }
        return result
    if test_type == "wifi-stability":
        # WiFi stability runs Ping as the primary process, so its output is not
        # prefixed with [ping] (that prefix is only used by dual-process tests).
        ping_lines = [line.removeprefix("[ping] ") for line in lines]
        return {"exitCode": exit_code,
                "ping": summarize_wifi_result("ping", {"count": config["pingCount"]}, ping_lines, exit_code),
                "mqtt": config.get("mqttSummary") or _empty_mqtt_stability_summary()}
    if test_type == "tcp":
        samples = []
        for index, line in enumerate(lines):
            match = _IPERF_TCP_SAMPLE_PATTERN.search(line)
            if not match:
                continue
            samples.append({
                "index": index,
                "connectionId": match.group("stream").upper(),
                "startSec": float(match.group("start")),
                "endSec": float(match.group("end")),
                "transfer": {"value": float(match.group("transfer")), "unit": match.group("transfer_unit")},
                "rate": {"value": float(match.group("rate")), "unit": match.group("rate_unit")},
            })
        connection_ids = sorted({item["connectionId"] for item in samples if item["connectionId"] != "SUM"}, key=int)
        sum_samples = [item for item in samples if item["connectionId"] == "SUM"]
        primary = sum_samples or (samples if len(connection_ids) <= 1 else [])
        if samples:
            interval_seconds = max(0.001, float(config.get("interval") or 1))
            expected_duration = max(0.0, float(config.get("duration") or 0))
            failed_ids = {
                match.group(1)
                for line in lines
                for match in [re.search(r"\[\s*(\d+)\s*\]\s+tcp write failed", line, re.IGNORECASE)]
                if match
            }
            stream_details = []
            stream_finals = []
            for connection_id in connection_ids:
                items = [item for item in samples if item["connectionId"] == connection_id]
                stream_final = max(items, key=lambda item: (item["endSec"] - item["startSec"], item["endSec"], item["index"]))
                stream_finals.append(stream_final)
                stream_intervals = [
                    item for item in items
                    if interval_seconds * 0.5 <= item["endSec"] - item["startSec"] <= interval_seconds * 1.25
                ]
                stream_rates = stream_intervals or [stream_final]
                duration = stream_final["endSec"] - stream_final["startSec"]
                completed = connection_id not in failed_ids and (not expected_duration or duration >= expected_duration * 0.9)
                stream_details.append({
                    "connectionId": connection_id,
                    "status": "completed" if completed else "failed",
                    "failureReason": None if completed else ("tcp write failed" if connection_id in failed_ids else "未达到配置时长"),
                    "durationSeconds": duration,
                    "transfer": stream_final["transfer"],
                    "averageRate": stream_final["rate"],
                    "peakRate": max(stream_rates, key=lambda item: item["rate"]["value"])["rate"],
                    "minRate": min(stream_rates, key=lambda item: item["rate"]["value"])["rate"],
                })
            if not primary and stream_finals:
                byte_factors = {"BYTES": 1.0, "KBYTES": 1024.0, "MBYTES": 1024.0 ** 2, "GBYTES": 1024.0 ** 3}
                rate_factors = {"BITS/SEC": 0.000001, "KBITS/SEC": 0.001, "MBITS/SEC": 1.0, "GBITS/SEC": 1000.0}
                total_bytes = sum(
                    item["transfer"]["value"] * byte_factors.get(str(item["transfer"]["unit"]).upper(), 1.0)
                    for item in stream_finals
                )
                duration = max((item["endSec"] - item["startSec"] for item in stream_finals), default=0.0)
                grouped_rates: dict[tuple[float, float], float] = {}
                for item in samples:
                    sample_duration = item["endSec"] - item["startSec"]
                    if interval_seconds * 0.5 <= sample_duration <= interval_seconds * 1.25:
                        key = (item["startSec"], item["endSec"])
                        grouped_rates[key] = grouped_rates.get(key, 0.0) + item["rate"]["value"] * rate_factors.get(str(item["rate"]["unit"]).upper(), 1.0)
                aggregate_intervals = [
                    {"startSec": key[0], "endSec": key[1], "value": round(value, 6), "unit": "Mbits/sec"}
                    for key, value in sorted(grouped_rates.items())
                ]
                average_mbps = total_bytes * 8 / duration / 1_000_000 if duration else 0.0
                rates = [item["value"] for item in aggregate_intervals]
                return {
                    "exitCode": exit_code,
                    "aggregateSource": "derived-from-connections",
                    "parallelConnections": len(connection_ids),
                    "lastRate": {"value": round(average_mbps, 3), "unit": "Mbits/sec"},
                    "intervals": aggregate_intervals,
                    "averageRate": {"value": round(average_mbps, 3), "unit": "Mbits/sec"},
                    "peakRate": {"value": max(rates), "unit": "Mbits/sec"} if rates else None,
                    "minRate": {"value": min(rates), "unit": "Mbits/sec"} if rates else None,
                    "durationSeconds": duration,
                    "statisticsIntervalSeconds": interval_seconds,
                    "transfer": {"value": round(total_bytes, 3), "unit": "Bytes"},
                    "tcpConnections": stream_details,
                    "connectionFailures": sum(1 for item in stream_details if item["status"] == "failed"),
                }
            final = max(primary, key=lambda item: (item["endSec"] - item["startSec"], item["endSec"], item["index"]))
            interval_samples = [item for item in primary if item["endSec"] - item["startSec"] <= interval_seconds * 1.25]
            rate_samples = interval_samples or [final]
            return {
                "exitCode": exit_code,
                "aggregateSource": "[SUM]" if sum_samples else "single-connection",
                "parallelConnections": len(connection_ids),
                "lastRate": final["rate"],
                "intervals": [{
                    "startSec": item["startSec"], "endSec": item["endSec"],
                    "value": item["rate"]["value"], "unit": item["rate"]["unit"],
                } for item in interval_samples],
                "averageRate": final["rate"],
                "peakRate": max(rate_samples, key=lambda item: item["rate"]["value"])["rate"],
                "minRate": min(rate_samples, key=lambda item: item["rate"]["value"])["rate"],
                "durationSeconds": final["endSec"] - final["startSec"],
                "statisticsIntervalSeconds": interval_seconds,
                "transfer": final["transfer"],
                "tcpConnections": stream_details,
                "connectionFailures": sum(1 for item in stream_details if item["status"] == "failed"),
            }
    rate_matches = [
        {"value": float(match.group(1)), "unit": match.group(2)}
        for line in lines
        for match in [_IPERF_RATE_PATTERN.search(line)]
        if match
    ]
    intervals = []
    for line in lines:
        interval = _IPERF_INTERVAL_PATTERN.search(line)
        rate = _IPERF_RATE_PATTERN.search(line)
        if interval and rate:
            intervals.append({"startSec": float(interval.group(1)), "endSec": float(interval.group(2)), "value": float(rate.group(1)), "unit": rate.group(2)})
    rates = [item["value"] for item in intervals]
    unit = rate_matches[-1]["unit"] if rate_matches else "Mbits/sec"
    duration_seconds = max((item["endSec"] for item in intervals), default=None)
    transfers = []
    for line in lines:
        transfer = _IPERF_TRANSFER_PATTERN.search(line)
        if transfer:
            transfers.append({"value": float(transfer.group(1)), "unit": transfer.group(2)})
    summary: dict[str, Any] = {
        "exitCode": exit_code,
        "lastRate": rate_matches[-1] if rate_matches else None,
        "intervals": intervals,
        "averageRate": {"value": round(sum(rates) / len(rates), 3), "unit": unit} if rates else (rate_matches[-1] if rate_matches else None),
        "peakRate": {"value": max(rates), "unit": unit} if rates else None,
        "minRate": {"value": min(rates), "unit": unit} if rates else None,
        "durationSeconds": duration_seconds,
        "statisticsIntervalSeconds": duration_seconds,
        "transfer": transfers[-1] if transfers else None,
    }
    if test_type == "udp":
        udp_matches = [match for line in lines for match in [_IPERF_UDP_PATTERN.search(line)] if match]
        if udp_matches:
            last = udp_matches[-1]
            summary.update(
                {
                    "jitterMs": float(last.group(1)),
                    "lostDatagrams": int(last.group(2)),
                    "totalDatagrams": int(last.group(3)),
                    "lossPercent": float(last.group(4)),
                    "lostDatagrams": int(last.group(2)),
                    "sentDatagrams": int(last.group(3)),
                    "receivedDatagrams": max(0, int(last.group(3)) - int(last.group(2))),
                }
            )
    return summary


@dataclass
class WifiPerformanceSession:
    session_id: str
    command: list[str]
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    lines: list[str] = field(default_factory=list)
    state: str = "starting"
    error: str | None = None
    exit_code: int | None = None
    process: subprocess.Popen[bytes] | None = None
    secondary_process: subprocess.Popen[bytes] | None = None
    finished_at: float | None = None
    stop_requested: bool = False
    mqtt_thread: threading.Thread | None = None
    mqtt_stop: threading.Event = field(default_factory=threading.Event)
    mqtt_summary: dict[str, Any] = field(default_factory=dict)
    lock_wifi_rssi_samples: list[dict[str, Any]] = field(default_factory=list)
    wifi_rssi_thread: threading.Thread | None = None
    wifi_rssi_stop: threading.Event = field(default_factory=threading.Event)
    wifi_rssi_sampling_started: bool = False
    start_barrier: threading.Barrier | None = None
    run_started_at: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> None:
        threading.Thread(target=self._run, name=f"wifi-performance-{self.session_id}", daemon=True).start()

    def _run(self) -> None:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            if self.start_barrier is not None:
                self.start_barrier.wait(timeout=15.0)
            self.run_started_at = time.time()
            test_type = self.config["testType"]
            if test_type == "mqtt-concurrency":
                with self.lock:
                    self.state = "running"
                    self.lines.extend([
                        "========== MQTT 业务并发压力测试 ==========",
                        mqtt_log(
                            "启动",
                            Broker=f"{self.config['mqtt'].get('host')}:{self.config['mqtt'].get('port')}",
                            并发阶梯="→".join(str(value) for value in self.config.get("stages") or []),
                            每档轮数=self.config.get("stageRounds"),
                        ),
                    ])
                self._start_lock_wifi_rssi_sampling()
                from automation.mqtt_business_concurrency import MqttBusinessConcurrencyRunner
                mqtt_config = self.config["mqtt"]
                runner_config = {
                    **mqtt_config, "stages": self.config["stages"],
                    "stageRounds": self.config["stageRounds"],
                    "intervalMs": self.config["clientIntervalMs"],
                    "timeoutMs": self.config["requestTimeoutMs"],
                }
                runner = MqttBusinessConcurrencyRunner(runner_config, self._append_line, self.mqtt_stop)
                self.mqtt_summary = runner.run()
                from automation.embedded_mqtt_broker import EMBEDDED_BROKER
                requests = list(self.mqtt_summary.get("requests") or [])
                sent_times = {str(item.get("serialNo")): int(item["sentAtUtcUs"]) for item in requests if item.get("serialNo") and item.get("sentAtUtcUs")}
                self.mqtt_summary["brokerTrace"] = EMBEDDED_BROKER.trace_for_mqtt(
                    mqtt_config, [item.get("serialNo") for item in requests], sent_times
                )
                for stage in self.mqtt_summary.get("stages") or []:
                    stage_serials = [item.get("serialNo") for item in requests if item.get("stage") == stage.get("concurrency")]
                    stage["brokerTrace"] = EMBEDDED_BROKER.trace_for_mqtt(mqtt_config, stage_serials, sent_times)
                self.config["mqttSummary"] = self.mqtt_summary
                with self.lock:
                    self.exit_code = 0
                    self.state = "stopped" if self.stop_requested else "completed"
                return
            if test_type == "mqtt-blocking":
                mqtt_config = self.config.get("mqtt") or {}
                with self.lock:
                    self.lines.extend([
                        "========== MQTT 消息堵塞压测 ==========",
                        f"[TCP][电脑端][启动] {subprocess.list2cmdline(self.command)}",
                        f"[PING][启动] {subprocess.list2cmdline(self.config['pingCommand'])}",
                        mqtt_log(
                            "启动",
                            Broker=f"{mqtt_config.get('host')}:{mqtt_config.get('port')}",
                            持续秒数=mqtt_config.get("durationSeconds"),
                            发送间隔=f"{mqtt_config.get('intervalMs')}ms",
                            应答超时=f"{mqtt_config.get('timeoutMs')}ms",
                        ),
                        *_device_output_log_lines(self.config.get("deviceOutput")),
                    ])
            self.process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            with self.lock:
                self.state = "running"
            self._start_lock_wifi_rssi_sampling()
            if test_type == "mqtt-blocking":
                self._start_mqtt_blocking()
            elif test_type == "wifi-stability":
                self._start_mqtt_stability()
            if test_type in {"stress", "mqtt-blocking"}:
                self.secondary_process = subprocess.Popen(
                    self.config["pingCommand"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                readers = [
                    threading.Thread(target=self._capture, args=(self.process, "iperf"), daemon=True),
                    threading.Thread(target=self._capture, args=(self.secondary_process, "ping"), daemon=True),
                ]
                for reader in readers:
                    reader.start()
                for reader in readers:
                    reader.join()
                codes = [self.process.wait(), self.secondary_process.wait()]
                self.exit_code = next((code for code in codes if code != 0), 0)
                if test_type == "mqtt-blocking":
                    with self.lock:
                        self.lines.append(f"[系统][进程结束] TCP退出码={codes[0]} | Ping退出码={codes[1]}")
            else:
                self._capture(self.process, "")
                self.exit_code = self.process.wait()
            if test_type == "mqtt-blocking":
                if self.mqtt_thread:
                    response_timeout = float((self.config.get("mqtt") or {}).get("timeoutMs") or 3000) / 1000.0
                    drain_timeout = response_timeout * 2 + 2
                    self.mqtt_thread.join(timeout=drain_timeout)
                self.mqtt_stop.set()
                if self.mqtt_thread and self.mqtt_thread.is_alive():
                    self.mqtt_thread.join(timeout=2)
            elif test_type == "wifi-stability":
                self.mqtt_stop.set()
                if self.mqtt_thread:
                    self.mqtt_thread.join(timeout=2)
            with self.lock:
                self.state = "stopped" if self.stop_requested else ("completed" if self.exit_code == 0 else "failed")
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.lines.append(f"[system] 测试启动或执行失败：{exc}")
                self.state = "failed"
        finally:
            self._stop_lock_wifi_rssi_sampling()
            self.finished_at = time.time()

    def _append_line(self, line: str) -> None:
        with self.lock:
            self.lines.append(line)

    def _capture(self, process: subprocess.Popen[bytes], label: str) -> None:
        assert process.stdout is not None
        for raw_line in iter(process.stdout.readline, b""):
            line = _decode_line(raw_line)
            if line:
                with self.lock:
                    display_label = {"iperf": "TCP][电脑端", "ping": "PING"}.get(label, label)
                    self.lines.append(f"[{display_label}] {line}" if display_label else line)

    def _sample_lock_wifi_rssi(self, stage: str) -> None:
        sample = _lock_wifi_rssi_snapshot(str(self.config.get("lockWifiSsid") or ""), str(self.config.get("bleSessionId") or ""))
        sample["elapsedSeconds"] = round(time.time() - self.created_at, 3)
        sample["stage"] = stage
        with self.lock:
            self.lock_wifi_rssi_samples.append(sample)
            if sample.get("available"):
                self.lines.append(
                    f"[lock-wifi-rssi] {stage}：SSID={sample.get('ssid') or '-'} RSSI={sample.get('rssiDbm'):.1f} dBm"
                )
            else:
                self.lines.append(f"[lock-wifi-rssi] {stage}未采集：{sample.get('error') or '未知错误'}")

    def _start_lock_wifi_rssi_sampling(self) -> None:
        if not self.config.get("lockWifiSsid") or not self.config.get("bleSessionId"):
            return
        self.wifi_rssi_sampling_started = True
        self.wifi_rssi_stop.clear()
        self._sample_lock_wifi_rssi("开始")
        self.wifi_rssi_thread = threading.Thread(
            target=self._lock_wifi_rssi_sampling_worker,
            name=f"wifi-rssi-{self.session_id}",
            daemon=True,
        )
        self.wifi_rssi_thread.start()

    def _lock_wifi_rssi_sampling_worker(self) -> None:
        interval = max(0.01, float(self.config.get("wifiRssiIntervalSeconds") or 5))
        while not self.wifi_rssi_stop.wait(interval):
            self._sample_lock_wifi_rssi("周期")

    def _stop_lock_wifi_rssi_sampling(self) -> None:
        if not self.wifi_rssi_sampling_started:
            return
        self.wifi_rssi_stop.set()
        if self.wifi_rssi_thread and self.wifi_rssi_thread.is_alive():
            self.wifi_rssi_thread.join(timeout=30)
        if not self.wifi_rssi_thread or not self.wifi_rssi_thread.is_alive():
            self._sample_lock_wifi_rssi("结束")
        else:
            self._append_line("[lock-wifi-rssi] 周期采集尚未结束，跳过结束节点采集")
        self.wifi_rssi_sampling_started = False

    def stop(self) -> None:
        with self.lock:
            self.stop_requested = True
            process = self.process
            secondary_process = self.secondary_process
        for candidate in (process, secondary_process):
            if candidate and candidate.poll() is None:
                candidate.terminate()
                try:
                    candidate.wait(timeout=0.75)
                except subprocess.TimeoutExpired:
                    candidate.kill()
        self.mqtt_stop.set()
        self.wifi_rssi_stop.set()

    def _start_mqtt_blocking(self) -> None:
        self.mqtt_thread = threading.Thread(target=self._mqtt_blocking_worker, name=f"mqtt-blocking-{self.session_id}", daemon=True)
        self.mqtt_thread.start()

    def _start_mqtt_stability(self) -> None:
        self.mqtt_thread = threading.Thread(target=self._mqtt_stability_worker, name=f"mqtt-stability-{self.session_id}", daemon=True)
        self.mqtt_thread.start()

    def _mqtt_stability_worker(self) -> None:
        cfg = self.config.get("mqtt") or {}
        result = _empty_mqtt_stability_summary()
        rtts: list[float] = []
        reconnect_times: list[float] = []
        pending: dict[str, dict[str, Any]] = {}
        business_rtts: dict[str, list[float]] = {"config": [], "unlock": [], "lock": []}
        guard = threading.Lock()
        connected = threading.Event()
        subscribed = threading.Event()
        subscription_count = [0]
        device_was_disconnected = [False]
        initial_connection_failed = threading.Event()
        last_disconnect = [None]
        try:
            with self.lock:
                self.lines.append(f"[mqtt] 正在连接 {cfg.get('host')}:{cfg.get('port')}，Client ID={cfg.get('clientId')}")
            import importlib
            mqtt = importlib.import_module("paho.mqtt.client")
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cfg.get("clientId") or f"wifi-stability-{self.session_id}")
            if cfg.get("username"):
                client.username_pw_set(cfg["username"], cfg.get("password") or None)
            def on_connect(_client, _userdata, _flags, reason_code, _properties=None):
                if _mqtt_reason_code_value(reason_code) != 0:
                    result["consecutiveFailures"] += 1
                    result["maxConsecutiveFailures"] = max(result["maxConsecutiveFailures"], result["consecutiveFailures"])
                    with self.lock:
                        self.lines.append(f"[mqtt] MQTT 连接被 Broker 拒绝，原因码={reason_code}")
                    initial_connection_failed.set()
                    return
                result["clientConnects"] += 1
                if last_disconnect[0] is not None:
                    reconnect_times.append((time.monotonic() - last_disconnect[0]) * 1000)
                    last_disconnect[0] = None
                result["consecutiveFailures"] = 0
                connected.set()
                _client.subscribe(protocol.CMD_REPLY_TOPIC, qos=1)
                _client.subscribe(protocol.EVENT_TOPIC, qos=1)
                with self.lock:
                    self.lines.append("[mqtt] 已连接 MQTT，订阅命令应答主题")
            def on_disconnect(_client, _userdata, _flags, _reason_code, _properties=None):
                result["clientDisconnects"] += 1
                result["consecutiveFailures"] += 1
                result["maxConsecutiveFailures"] = max(result["maxConsecutiveFailures"], result["consecutiveFailures"])
                last_disconnect[0] = time.monotonic()
                connected.clear()
                with self.lock:
                    self.lines.append(f"[mqtt] MQTT 已断开，原因码={_reason_code}")
            def on_connect_fail(_client, _userdata):
                result["consecutiveFailures"] += 1
                result["maxConsecutiveFailures"] = max(result["maxConsecutiveFailures"], result["consecutiveFailures"])
                with self.lock:
                    self.lines.append("[mqtt] 无法连接 MQTT Broker：请检查地址、端口、网络和认证信息")
                initial_connection_failed.set()
            def on_subscribe(_client, _userdata, _mid, reason_codes, _properties=None):
                subscription_count[0] += 1
                if subscription_count[0] >= 2:
                    subscribed.set()
                with self.lock:
                    self.lines.append(f"[mqtt] 已订阅主题（{subscription_count[0]}/2）")
            def on_message(_client, _userdata, message):
                try:
                    payload = json.loads(message.payload.decode("utf-8", errors="replace"))
                except Exception as exc:
                    with self.lock:
                        self.lines.append(f"[mqtt] 收到非 JSON 应答，忽略：{exc}")
                    return
                reply_serial = payload.get("serialNo") if isinstance(payload, dict) else None
                event_cmd = str(payload.get("cmd") or "") if isinstance(payload, dict) else ""
                event_uuid = str(payload.get("uuid") or "") if isinstance(payload, dict) else ""
                if message.topic == protocol.EVENT_TOPIC and event_uuid == cfg["uuid"]:
                    if event_cmd == "connect":
                        result["deviceConnectReports"] += 1
                        if device_was_disconnected[0]:
                            result["deviceReconnectReports"] += 1
                            device_was_disconnected[0] = False
                        with self.lock:
                            self.lines.append("[device] 锁上报已连接 Broker")
                    elif event_cmd in {"disconnect", "breakLink", "offline"}:
                        result["deviceDisconnectReports"] += 1
                        device_was_disconnected[0] = True
                        with self.lock:
                            self.lines.append(f"[device] 锁上报与 Broker 断开 cmd={event_cmd}")
                with self.lock:
                    source = "[device]" if message.topic == protocol.EVENT_TOPIC and event_uuid == cfg["uuid"] else "[mqtt]"
                    if source == "[mqtt]":
                        self.lines.append(mqtt_log("消息", 指令=event_cmd or "-", cmd=event_cmd or "-", serialNo=reply_serial or "-"))
                    else:
                        self.lines.append(f"{source} 收到消息 cmd={event_cmd or '-'} serialNo={reply_serial or '-'}")
                with guard:
                    request_serial = next((serial for serial in pending if protocol.serial_matches(serial, reply_serial)), None)
                    request = pending.pop(request_serial, None) if request_serial else None
                if request is not None:
                    result["received"] += 1
                    rtt_ms = (time.monotonic() - request["started"]) * 1000
                    rtts.append(rtt_ms)
                    operation = request["operation"]
                    success = payload.get("code") == protocol.SUCCESS_CODE and event_uuid == cfg["uuid"] and event_cmd == request["cmd"]
                    result["business"][operation]["succeeded" if success else "failed"] += 1
                    if success: business_rtts[operation].append(rtt_ms)
                    failure_reason = None
                    if not success:
                        if payload.get("code") != protocol.SUCCESS_CODE:
                            failure_reason = f"设备返回错误码 {payload.get('code') or '-'}"
                        elif event_uuid != cfg["uuid"]:
                            failure_reason = f"回复 UUID 不匹配：{event_uuid or '-'}"
                        else:
                            failure_reason = f"回复指令不匹配：期望 {request['cmd']}，实际 {event_cmd or '-'}"
                    _finish_mqtt_stability_business_detail(
                        request["detail"],
                        status="success" if success else "failed",
                        rtt_ms=rtt_ms,
                        reply_topic=message.topic,
                        reply_payload=payload,
                        failure_reason=failure_reason,
                    )
                    with self.lock:
                        instruction = _MQTT_STABILITY_INSTRUCTIONS.get(operation, operation)
                        self.lines.append(mqtt_log("接收", 指令=instruction, cmd=event_cmd, serialNo=payload.get("serialNo")))
            client.on_connect, client.on_disconnect, client.on_connect_fail, client.on_subscribe, client.on_message = on_connect, on_disconnect, on_connect_fail, on_subscribe, on_message
            client.connect_async(cfg["host"], cfg["port"], keepalive=cfg.get("keepalive", 30))
            client.reconnect_delay_set(min_delay=1, max_delay=10)
            client.loop_start()
            initial_deadline = time.monotonic() + max(5.0, cfg["timeoutMs"] / 1000.0)
            while not connected.is_set() and not initial_connection_failed.is_set() and time.monotonic() < initial_deadline:
                time.sleep(0.05)
            if not connected.is_set() or not subscribed.wait(timeout=max(1.0, cfg["timeoutMs"] / 1000.0)):
                reason = "MQTT 初始连接失败" if initial_connection_failed.is_set() else "MQTT 订阅应答主题失败" if connected.is_set() else "MQTT 初始连接超时"
                result["error"] = reason
                result["lossPercent"] = 100.0
                with self.lock:
                    self.error = f"{reason}：未发送随机业务，测试已停止"
                    self.lines.append(f"[mqtt] {reason}：未发送随机业务，停止本轮测试")
                    self.mqtt_summary = result
                    self.config["mqttSummary"] = result
                    process = self.process
                self.mqtt_stop.set()
                if process and process.poll() is None:
                    process.terminate()
                client.disconnect()
                client.loop_stop()
                return
            deadline = time.monotonic() + self.config["duration"]
            minimum_seconds = cfg["businessMinIntervalMinutes"] * 60
            interval_span = (cfg["businessMaxIntervalMinutes"] - cfg["businessMinIntervalMinutes"]) * 60
            next_business = time.monotonic() + minimum_seconds + (secrets.randbelow(interval_span + 1) if interval_span else 0)
            operations = (
                ("config", "getConfig", None),
                ("unlock", "control", {"command": 1}),
                ("lock", "control", {"command": 2}),
            )
            config_queries_since_actuator = 2
            while time.monotonic() < deadline and not self.mqtt_stop.is_set():
                now = time.monotonic()
                if connected.is_set() and now >= next_business:
                    operation_index = secrets.randbelow(len(operations))
                    if operation_index > 0 and config_queries_since_actuator < 2:
                        operation_index = 0
                    operation, command_name, command_data = operations[operation_index]
                    message = protocol.cmd_request(command_name, cfg["uuid"], command_data)
                    serial_no = str(message.payload["serialNo"])
                    command_topic = protocol.command_topic(cfg["uuid"])
                    detail = _new_mqtt_stability_business_detail(
                        len(result["businessDetails"]) + 1,
                        operation,
                        command_name,
                        command_topic,
                        message.payload,
                    )
                    result["businessDetails"].append(detail)
                    with guard: pending[serial_no] = {"started": time.monotonic(), "operation": operation, "cmd": command_name, "detail": detail}
                    client.publish(command_topic, json.dumps(message.payload, ensure_ascii=False, separators=(",", ":")), qos=0)
                    result["sent"] += 1
                    with self.lock:
                        instruction = _MQTT_STABILITY_INSTRUCTIONS.get(operation, operation)
                        self.lines.append(mqtt_log("发送", 指令=instruction, cmd=command_name, serialNo=serial_no))
                    timeout = time.monotonic() + cfg["timeoutMs"] / 1000
                    while time.monotonic() < timeout and not self.mqtt_stop.is_set():
                        with guard: waiting = serial_no in pending
                        if not waiting: break
                        time.sleep(0.01)
                    with guard:
                        if serial_no in pending:
                            request = pending.pop(serial_no); result["timedOut"] += 1
                            result["business"][request["operation"]]["failed"] += 1
                            _finish_mqtt_stability_business_detail(
                                request["detail"],
                                status="timeout",
                                rtt_ms=cfg["timeoutMs"],
                                failure_reason=f"等待回复超过 {cfg['timeoutMs']} ms",
                            )
                            with self.lock:
                                instruction = _MQTT_STABILITY_INSTRUCTIONS.get(request["operation"], request["operation"])
                                self.lines.append(mqtt_log("超时", 指令=instruction, cmd=request["cmd"], serialNo=serial_no))
                    if operation == "config":
                        config_queries_since_actuator = min(2, config_queries_since_actuator + 1)
                    else:
                        config_queries_since_actuator = 0
                    next_business = time.monotonic() + minimum_seconds + (secrets.randbelow(interval_span + 1) if interval_span else 0)
                else:
                    self.mqtt_stop.wait(min(0.25, max(0.01, next_business - now)))
            client.disconnect()
            client.loop_stop()
        except Exception as exc:
            result["error"] = str(exc)
            with self.lock:
                self.lines.append(f"[mqtt] MQTT 工作线程失败：{exc}")
        result["lossPercent"] = round((result["sent"] - result["received"]) * 100 / result["sent"], 3) if result["sent"] else 0.0
        if rtts: result.update({"minRttMs": round(min(rtts), 3), "averageRttMs": round(sum(rtts) / len(rtts), 3), "maxRttMs": round(max(rtts), 3), "p95RttMs": _percentile(rtts, .95)})
        for operation, values in business_rtts.items():
            if values:
                result["business"][operation]["averageRttMs"] = round(sum(values) / len(values), 3)
                result["business"][operation]["maxRttMs"] = round(max(values), 3)
        if reconnect_times: result.update({"averageReconnectMs": round(sum(reconnect_times) / len(reconnect_times), 3), "maxReconnectMs": round(max(reconnect_times), 3)})
        with self.lock:
            self.mqtt_summary = result; self.config["mqttSummary"] = result

    def _mqtt_blocking_worker(self) -> None:
        cfg = self.config.get("mqtt") or {}
        result = {
            "sent": 0, "received": 0, "timedOut": 0, "publishFailed": 0,
            "cancelled": 0,
            "lossPercent": 0.0, "minRttMs": None, "averageRttMs": None,
            "maxRttMs": None, "p95RttMs": None,
            "durationSeconds": float(cfg.get("durationSeconds") or self.config.get("duration") or 1),
            "intervalMs": int(cfg.get("intervalMs") or 1),
        }
        rtts: list[float] = []
        trace_serials: list[str] = []
        trace_sent_times: dict[str, int] = {}
        client = None
        pending: dict[str, dict[str, Any]] = {}
        timed_out_requests: dict[str, dict[str, Any]] = {}
        lock = threading.Lock()
        connected = threading.Event()
        subscribed = threading.Event()
        try:
            import importlib
            mqtt = importlib.import_module("paho.mqtt.client")
            timeout_seconds = max(0.001, float(cfg["timeoutMs"]) / 1000.0)
            interval_seconds = max(0.001, float(cfg["intervalMs"]) / 1000.0)
            duration_seconds = max(0.001, float(cfg.get("durationSeconds") or self.config.get("duration") or 1))
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=cfg.get("clientId") or f"wifi-blocking-{self.session_id}",
            )
            if cfg.get("username"):
                client.username_pw_set(cfg.get("username"), cfg.get("password") or None)

            def on_message(_client, _userdata, message):
                try:
                    payload = json.loads(message.payload.decode("utf-8", errors="replace"))
                except Exception:
                    return
                serial = str(payload.get("serialNo") or "") if isinstance(payload, dict) else ""
                now = time.monotonic()
                with lock:
                    rtt_ms = None
                    timed_out_serial = None
                    request_serial = next(
                        (candidate for candidate in pending if protocol.serial_matches(candidate, serial)),
                        None,
                    )
                    request = pending.pop(request_serial, None) if request_serial else None
                    if request is not None:
                        rtt_ms = (now - request["started"]) * 1000
                        rtts.append(rtt_ms)
                        result["received"] += 1
                    else:
                        timed_out_serial = next(
                            (candidate for candidate in timed_out_requests if protocol.serial_matches(candidate, serial)),
                            None,
                        )
                    if request is None and timed_out_serial is not None:
                        request = timed_out_requests.pop(timed_out_serial)
                        rtt_ms = (now - request["started"]) * 1000
                        rtts.append(rtt_ms)
                        result["received"] += 1
                    elif request is None:
                        rtt_ms = None
                with self.lock:
                    if request is not None and timed_out_serial is None:
                        self.lines.append(mqtt_log(
                            "接收", 序号=f"#{request['sequence']:05d}", 指令=request["name"],
                            cmd=request["cmd"], serialNo=serial,
                        ))
                    elif request is not None and timed_out_serial is not None:
                        self.lines.append(mqtt_log(
                            "超时后接收", 序号=f"#{request['sequence']:05d}", 指令=request["name"],
                            cmd=request["cmd"], serialNo=serial,
                        ))
                    else:
                        self.lines.append(mqtt_log(
                            "未知回复", 指令="-", cmd=payload.get("cmd"), serialNo=serial or "-",
                        ))

            def expire_pending(now: float) -> None:
                expired: list[tuple[str, dict[str, Any]]] = []
                with lock:
                    for serial, request in list(pending.items()):
                        if now - request["started"] >= timeout_seconds:
                            expired.append((serial, pending.pop(serial)))
                            timed_out_requests[serial] = request
                    result["timedOut"] += len(expired)
                if expired:
                    with self.lock:
                        for serial, request in expired:
                            self.lines.append(mqtt_log(
                                "超时", 序号=f"#{request['sequence']:05d}", 指令=request["name"],
                                cmd=request["cmd"], serialNo=serial,
                            ))

            def on_connect(connected_client, _userdata, _flags, reason_code, _properties=None):
                if int(getattr(reason_code, "value", reason_code)) == 0:
                    connected.set()
                    connected_client.subscribe(protocol.CMD_REPLY_TOPIC, qos=0)

            def on_subscribe(_client, _userdata, _mid, reason_codes, _properties=None):
                if not reason_codes or all(int(getattr(code, "value", code)) < 128 for code in reason_codes):
                    subscribed.set()

            client.on_connect = on_connect
            client.on_subscribe = on_subscribe
            client.on_message = on_message
            client.connect(cfg["host"], cfg["port"], keepalive=cfg.get("keepalive", 30))
            client.loop_start()
            setup_timeout = min(10.0, timeout_seconds + 2.0)
            if not connected.wait(setup_timeout):
                raise protocol.ProtocolError("MQTT 连接 Broker 超时，未开始发送压测消息")
            if not subscribed.wait(setup_timeout):
                raise protocol.ProtocolError("MQTT 回复主题订阅确认超时，未开始发送压测消息")
            with self.lock:
                self.lines.append(mqtt_log("状态", 状态="Broker已连接、回复主题已订阅", 订阅主题=protocol.CMD_REPLY_TOPIC))
            operations = list(cfg.get("operations") or [])
            if not operations:
                raise protocol.ProtocolError("MQTT 堵塞压测没有可执行业务指令")

            sent_index = 0
            sending_started = time.monotonic()
            send_deadline = sending_started + duration_seconds
            next_send_at = sending_started
            while not self.mqtt_stop.is_set():
                now = time.monotonic()
                if now >= send_deadline:
                    break
                expire_pending(now)
                if now >= next_send_at:
                    operation = operations[sent_index % len(operations)]
                    message = protocol.cmd_request(operation["cmd"], cfg["uuid"], operation.get("data"))
                    serial_no = str(message.payload["serialNo"])
                    started = time.monotonic()
                    trace_serials.append(serial_no)
                    trace_sent_times[serial_no] = time.time_ns() // 1000
                    with lock:
                        pending[serial_no] = {
                            "started": started, "sequence": sent_index + 1,
                            "name": operation["name"], "cmd": operation["cmd"],
                            "data": operation.get("data"),
                        }
                    publish_info = client.publish(
                        protocol.command_topic(cfg["uuid"]),
                        json.dumps(message.payload, ensure_ascii=False, separators=(",", ":")),
                        qos=0,
                    )
                    result["sent"] += 1
                    sent_index += 1
                    with self.lock:
                        self.lines.append(mqtt_log(
                            "发送", 序号=f"#{sent_index:05d}", 指令=operation["name"],
                            cmd=operation["cmd"], serialNo=serial_no,
                        ))
                    if getattr(publish_info, "rc", 0):
                        with lock:
                            pending.pop(serial_no, None)
                            result["publishFailed"] += 1
                        with self.lock:
                            self.lines.append(mqtt_log(
                                "发布失败", 序号=f"#{sent_index:05d}", 指令=operation["name"],
                                cmd=operation["cmd"], serialNo=serial_no,
                            ))
                    next_send_at = started + interval_seconds
                    continue
                time.sleep(min(0.005, max(0.0005, next_send_at - now)))

            while not self.mqtt_stop.is_set():
                now = time.monotonic()
                expire_pending(now)
                with lock:
                    if not pending:
                        break
                time.sleep(0.005)

            late_observation_deadline = time.monotonic() + timeout_seconds
            while not self.mqtt_stop.is_set() and time.monotonic() < late_observation_deadline:
                with lock:
                    if result["received"] + result["publishFailed"] >= result["sent"]:
                        break
                time.sleep(min(0.01, max(0.001, timeout_seconds / 10)))

            if self.mqtt_stop.is_set():
                with lock:
                    result["cancelled"] = len(pending)
                    pending.clear()
            missing_replies = max(0, result["sent"] - result["received"])
            result["lossPercent"] = round(missing_replies * 100 / result["sent"], 3) if result["sent"] else 100.0
            if rtts:
                result.update({
                    "minRttMs": round(min(rtts), 3),
                    "averageRttMs": round(sum(rtts) / len(rtts), 3),
                    "maxRttMs": round(max(rtts), 3),
                    "p95RttMs": _percentile(rtts, 0.95),
                })
        except Exception as exc:
            result["error"] = str(exc)
            with self.lock:
                self.lines.append(mqtt_log("错误", 原因=str(exc)))
        finally:
            if client is not None:
                try:
                    client.disconnect()
                    client.loop_stop()
                except Exception:
                    pass
        with self.lock:
            from automation.embedded_mqtt_broker import EMBEDDED_BROKER
            result["brokerTrace"] = EMBEDDED_BROKER.trace_for_mqtt(
                cfg, trace_serials, trace_sent_times
            )
            self.lines.append(mqtt_log(
                "汇总", 发送=result["sent"], 接收=result["received"], 超时=result["timedOut"],
                发布失败=result["publishFailed"], 丢失率=f"{result['lossPercent']}%",
            ))
            self.mqtt_summary = result
            self.config["mqttSummary"] = result

    def payload(self, cursor: int = 0) -> dict[str, Any]:
        with self.lock:
            cursor = max(0, min(cursor, len(self.lines)))
            new_lines = self.lines[cursor:]
            payload = {
                "ok": True,
                "sessionId": self.session_id,
                "state": self.state,
                "cursor": len(self.lines),
                "lines": new_lines,
                "error": self.error,
                "command": subprocess.list2cmdline(self.command),
                "secondaryCommand": subprocess.list2cmdline(self.config["pingCommand"])
                if self.config["testType"] in {"stress", "mqtt-blocking"}
                else "",
                "config": self.config,
            }
            if self.state in {"completed", "failed", "stopped"}:
                payload["record"] = self.record()
            return payload

    def record(self) -> dict[str, Any]:
        elapsed = (self.finished_at or time.time()) - self.created_at
        summary = ({"mqtt": self.mqtt_summary} if self.config["testType"] == "mqtt-concurrency"
                   else summarize_wifi_result(self.config["testType"], self.config, list(self.lines), self.exit_code or 0))
        if self.config.get("lockWifiSsid") and self.config.get("bleSessionId"):
            summary["wifiRssi"] = _summarize_lock_wifi_rssi(list(self.lock_wifi_rssi_samples))
            summary["wifiRssi"]["intervalSeconds"] = self.config.get("wifiRssiIntervalSeconds", 5)
        from automation.performance_reporting import evaluate_wifi_result
        return {
            "id": self.session_id,
            "kind": "wifi-performance",
            "testType": self.config["testType"],
            "command": subprocess.list2cmdline(self.command),
            "secondaryCommand": subprocess.list2cmdline(self.config["pingCommand"])
            if self.config["testType"] in {"stress", "mqtt-blocking"}
            else "",
            "config": self.config,
            "elapsedSeconds": round(elapsed, 3),
            "summary": summary,
            "evaluation": evaluate_wifi_result(self.config["testType"], summary, self.config.get("thresholds")),
            "error": self.error,
            "events": list(self.mqtt_summary.get("stages") or []) if self.config["testType"] == "mqtt-concurrency" else [],
        }


_WIFI_SESSIONS: dict[str, WifiPerformanceSession] = {}
_WIFI_SESSIONS_LOCK = threading.Lock()
_WIFI_START_LOCK = threading.Lock()


def start_wifi_performance(body: dict[str, Any]) -> dict[str, Any]:
    command, config = build_wifi_command(body)
    session_id = uuid.uuid4().hex
    with _WIFI_START_LOCK:
        from automation.wifi_multi_device_runtime import wifi_multi_device_active

        if wifi_multi_device_active():
            raise protocol.ProtocolError("已有多设备 WiFi 性能测试正在运行，请先停止当前测试")
        with _WIFI_SESSIONS_LOCK:
            if any(item.state in {"starting", "running"} for item in _WIFI_SESSIONS.values()):
                raise protocol.ProtocolError("已有WiFi性能测试正在运行，请先停止当前测试")
            session = WifiPerformanceSession(session_id, command, config)
            _WIFI_SESSIONS[session_id] = session
    session.start()
    return {"ok": True, "sessionId": session_id, "command": subprocess.list2cmdline(command), "config": config}


def poll_wifi_performance(body: dict[str, Any]) -> dict[str, Any]:
    session_id = str(body.get("sessionId") or "").strip()
    cursor = _integer({"cursor": body.get("cursor", 0)}, "cursor", 0, 10_000_000)
    with _WIFI_SESSIONS_LOCK:
        session = _WIFI_SESSIONS.get(session_id)
    if not session:
        raise protocol.ProtocolError("WiFi性能测试会话不存在")
    return session.payload(cursor)


def stop_wifi_performance(body: dict[str, Any]) -> dict[str, Any]:
    session_id = str(body.get("sessionId") or "").strip()
    with _WIFI_SESSIONS_LOCK:
        session = _WIFI_SESSIONS.get(session_id)
    if not session:
        raise protocol.ProtocolError("WiFi性能测试会话不存在")
    session.stop()
    return {"ok": True, "sessionId": session_id, "state": "stopping"}
