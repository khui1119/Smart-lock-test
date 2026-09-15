from __future__ import annotations

import html
import json
import math
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import mqtt_protocol as protocol
from automation.reporting import REPORT_ROOT


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(ratio * len(ordered)) - 1)], 3)


def _check(name: str, actual: Any, operator: str, limit: Any) -> dict[str, Any]:
    actual_n, limit_n = _number(actual), _number(limit)
    passed = actual_n is not None and limit_n is not None and (actual_n <= limit_n if operator == "<=" else actual_n >= limit_n)
    return {"name": name, "actual": actual, "operator": operator, "limit": limit, "passed": passed}


def _rate_mbps(value: Any) -> float | None:
    if isinstance(value, dict):
        number = _number(value.get("value"))
        unit = str(value.get("unit") or "").lower()
        if number is None:
            return None
        if unit.startswith("g"):
            return number * 1000
        if unit.startswith("k"):
            return number / 1000
        return number
    return _number(value)


def _result(checks: list[dict[str, Any]]) -> dict[str, Any]:
    passed = bool(checks) and all(item["passed"] for item in checks)
    return {"passed": passed, "checks": checks, "message": "通过" if passed else "失败"}


def evaluate_wifi_result(test_type: str, summary: dict[str, Any], thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    t = thresholds or {}
    checks: list[dict[str, Any]] = []
    if test_type == "mqtt-concurrency":
        mqtt = summary.get("mqtt") or {}
        return _result([
            _check("MQTT P95 RTT", mqtt.get("p95RttMs"), "<=", t.get("maxMqttP95RttMs", 1500)),
            _check("MQTT 丢包率", mqtt.get("lossPercent"), "<=", t.get("maxMqttLossPercent", 1)),
            _check("串包数量", mqtt.get("crossedReplies"), "<=", t.get("maxCrossedReplies", 0)),
        ])
    if test_type == "ping":
        checks.append(_check("平均时延", summary.get("averageMs"), "<=", t.get("maxAverageMs", 100)))
        if "maxP95Ms" in t:
            checks.append(_check("P95时延", summary.get("p95Ms"), "<=", t["maxP95Ms"]))
        checks.append(_check("丢包率", summary.get("lossPercent"), "<=", t.get("maxLossPercent", 1)))
    elif test_type == "tcp":
        checks.append(_check("平均吞吐量(Mbps)", _rate_mbps(summary.get("averageRate") or summary.get("lastRate") or summary.get("deviceAverageRate")), ">=", t.get("minThroughput", 0)))
        if "minPeakThroughput" in t:
            checks.append(_check("峰值吞吐量(Mbps)", _rate_mbps(summary.get("peakRate") or summary.get("lastRate") or summary.get("devicePeakRate") or summary.get("deviceAverageRate")), ">=", t["minPeakThroughput"]))
    elif test_type == "udp":
        checks.extend([
            _check("平均吞吐量(Mbps)", _rate_mbps(summary.get("averageRate") or summary.get("lastRate")), ">=", t.get("minThroughput", 0)),
            _check("抖动", summary.get("jitterMs"), "<=", t.get("maxJitterMs", 20)),
            _check("丢包率", summary.get("lossPercent"), "<=", t.get("maxLossPercent", 1)),
        ])
    elif test_type in {"stress", "mqtt-blocking"}:
        checks.extend(evaluate_wifi_result("tcp", summary.get("tcp") or {}, t)["checks"])
        checks.extend(evaluate_wifi_result("ping", summary.get("ping") or {}, t)["checks"])
        if test_type == "mqtt-blocking":
            mqtt = summary.get("mqtt") or {}
            checks.extend([
                _check("MQTT平均RTT", mqtt.get("averageRttMs"), "<=", t.get("maxMqttRttMs", 1000)),
                _check("MQTT丢失率", mqtt.get("lossPercent"), "<=", t.get("maxMqttLossPercent", 1)),
            ])
    if test_type == "wifi-stability":
        mqtt = summary.get("mqtt") or {}
        business = mqtt.get("business") or {}
        business_total = sum(float((item or {}).get("succeeded", 0) or 0) + float((item or {}).get("failed", 0) or 0) for item in business.values())
        business_failed = sum(float((item or {}).get("failed", 0) or 0) for item in business.values())
        business_failure_rate = business_failed * 100 / business_total if business_total else 0
        disconnects = float(mqtt.get("deviceDisconnectReports") or 0) + float(mqtt.get("brokerDisconnects") or 0)
        checks.extend([_check("配置查询平均 RTT", mqtt.get("averageRttMs"), "<=", t.get("maxMqttRttMs", 1000)),
                       _check("配置查询失败率", business_failure_rate, "<=", t.get("maxBusinessFailureRate", 1)),
                        _check("锁与 Broker 断开次数", disconnects, "<=", t.get("maxDeviceDisconnects", 0))])
    return _result(checks)


def evaluate_ble_result(test_type: str, summary: dict[str, Any], thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    t = thresholds or {}
    metrics = summary.get("metrics") or {}
    checks: list[dict[str, Any]] = []
    if summary.get("connectionTxPowerRequired"):
        checks.append(_check("连接发射功率已验证", int(summary.get("txPowerVerified") is True), ">=", 1))
    if test_type == "ble-concurrency":
        return _result([
            _check("客户端失败数", summary.get("clientsFailed"), "<=", t.get("maxClientFailures", 0)),
            _check("稳定并发客户端数", summary.get("verifiedConcurrentClients"), ">=", summary.get("requestedConcurrentClients", 1)),
            _check("最慢连接准备总时长", summary.get("maxConnectionTotalMs"), "<=", t.get("maxConnectionTotalMs", 10000)),
            _check("最差客户端心跳 P95 RTT", summary.get("p95RttMs"), "<=", t.get("maxHeartbeatP95RttMs", 1000)),
            _check("心跳失败率", summary.get("lossPercent"), "<=", t.get("maxFailureRate", 1)),
            _check("业务指令失败率", summary.get("businessFailureRate"), "<=", t.get("maxBusinessFailureRate", 1)),
            _check("断线次数", summary.get("disconnects", 0), "<=", t.get("maxDisconnects", 0)),
        ])
    if test_type == "timing":
        requested = float(summary.get("requested", 0) or 0)
        failed = float(summary.get("failed", 0) or 0)
        failure_rate = failed * 100 / requested if requested else 100
        checks.extend([
            _check("总连接时长", metrics.get("totalMs"), "<=", t.get("maxTotalMs", 10000)),
            _check("连接失败率", failure_rate, "<=", t.get("maxFailureRate", 0)),
        ])
    elif test_type == "stability":
        total = float(summary.get("querySucceeded", 0) or 0) + float(summary.get("queryFailed", 0) or 0)
        failure_rate = float(summary.get("failureRate", (summary.get("queryFailed", 0) or 0) * 100 / total if total else 100))
        business = summary.get("business") or {}
        business_total = sum(float((item or {}).get("succeeded", 0) or 0) + float((item or {}).get("failed", 0) or 0) for item in business.values())
        business_failed = sum(float((item or {}).get("failed", 0) or 0) for item in business.values())
        business_failure_rate = float(summary.get("businessFailureRate", business_failed * 100 / business_total if business_total else 0))
        checks.extend([
            _check("心跳失败率", failure_rate, "<=", t.get("maxFailureRate", 1)),
            _check("最大查询 RTT", summary.get("maxRttMs"), "<=", t.get("maxQueryRttMs", 1000)),
            _check("随机业务失败率", business_failure_rate, "<=", t.get("maxBusinessFailureRate", 1)),
            _check("断线次数", summary.get("disconnects"), "<=", t.get("maxDisconnects", 0)),
        ])
    elif test_type == "cycle":
        requested = float(summary.get("requested", 0) or 0)
        failed = float(summary.get("failed", 0) or 0)
        failure_rate = failed * 100 / requested if requested else 100
        average = (summary.get("averageMetrics") or {}).get("totalMs")
        checks.extend([
            _check("循环失败率", failure_rate, "<=", t.get("maxFailureRate", 1)),
            _check("平均连接时长", average, "<=", t.get("maxAverageTotalMs", 10000)),
        ])
    elif test_type in {"stress", "parametersweep"}:
        total = float(summary.get("querySucceeded", 0) or 0) + float(summary.get("queryFailed", 0) or 0)
        failure_rate = float(summary.get("failureRate", (summary.get("queryFailed", 0) or 0) * 100 / total if total else 100))
        checks.extend([
            _check("指令失败率", failure_rate, "<=", t.get("maxFailureRate", 1)),
            _check("最大指令 RTT", summary.get("maxRttMs"), "<=", t.get("maxQueryRttMs", 1000)),
        ])
    return _result(checks)


_BLE_STRESS_OPERATION_NAMES = {
    "all-config": "查询全部配置",
    "device-info": "查询设备信息",
    "whitelist-add": "新增白名单",
    "whitelist-query": "查询白名单",
    "whitelist-delete": "删除白名单",
    "unlock": "开锁",
    "lock": "落锁",
}


def _ble_instruction_stats(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for sample in samples:
        operation = str(sample.get("operation") or "unknown")
        entry = grouped.setdefault(operation, {
            "operation": operation,
            "name": _BLE_STRESS_OPERATION_NAMES.get(operation, operation),
            "sent": 0,
            "succeeded": 0,
            "failed": 0,
            "rtts": [],
            "failureCodes": {},
        })
        entry["sent"] += 1
        if sample.get("success") is True:
            entry["succeeded"] += 1
            rtt = _number(sample.get("rttMs"))
            if rtt is not None:
                entry["rtts"].append(rtt)
        else:
            entry["failed"] += 1
            raw_code = _number(sample.get("errorCode"))
            code = str(int(raw_code)) if raw_code is not None else "未报告"
            entry["failureCodes"][code] = entry["failureCodes"].get(code, 0) + 1
    result = []
    for entry in grouped.values():
        rtts = entry.pop("rtts")
        failure_codes = entry.pop("failureCodes")
        entry["failureRate"] = round(entry["failed"] * 100 / entry["sent"], 3) if entry["sent"] else 0.0
        entry["averageRttMs"] = round(sum(rtts) / len(rtts), 3) if rtts else None
        entry["maxRttMs"] = round(max(rtts), 3) if rtts else None
        entry["failureReasons"] = [
            {"code": code, "count": count}
            for code, count in sorted(failure_codes.items(), key=lambda item: item[0])
        ]
        result.append(entry)
    return result


def summarize_ble_performance_events(test_type: str, firmware_summary: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the host-side performance truth from ESP32 raw events.

    Firmware only timestamps BLE activity and reports raw counters.  This keeps
    loss, RTT, throughput, RSSI and reconnect calculations in one Python
    implementation used by UI, JSON, Markdown and HTML reports.
    """
    summary = dict(firmware_summary)
    power_events = [item for item in events if item.get("type") == "tx-power" and item.get("scope") == "connection"]
    if power_events:
        latest = power_events[-1]
        summary["requestedTxPowerDbm"] = latest.get("requestedTxPowerDbm")
        summary["actualTxPowerDbm"] = latest.get("actualTxPowerDbm")
        summary["txPowerVerified"] = all(
            item.get("success") is True
            and type(item.get("actualTxPowerDbm")) in (int, float)
            and -24 <= item["actualTxPowerDbm"] <= 20
            and item.get("requestedTxPowerDbm") == latest.get("requestedTxPowerDbm")
            for item in power_events
        )
        summary["txPowerApplications"] = power_events
    actual_power = summary.get("actualTxPowerDbm")
    if ("actualTxPowerDbm" in summary or "txPowerVerified" in summary) and (
        summary.get("txPowerVerified") is not True or type(actual_power) not in (int, float) or not -24 <= actual_power <= 20
    ):
        summary["actualTxPowerDbm"] = None
        summary["txPowerVerified"] = False
    samples: list[dict[str, Any]] = []
    repaired_events = 0
    for item in events:
        if item.get("type") != "query-result":
            continue
        if item.get("operation"):
            samples.append(item)
            continue
        # Recover the known UART-corruption form where adjacent JSON keys
        # were merged (for example, "sequencoperation": "lock").
        recovered = next(
            (value for key, value in item.items()
             if key.startswith("sequenc") and key.endswith("operation")
             and value in _BLE_STRESS_OPERATION_NAMES),
            None,
        )
        if recovered:
            repaired = dict(item)
            repaired["operation"] = recovered
            repaired["eventRepair"] = "uart-merged-operation-field"
            samples.append(repaired)
            repaired_events += 1
    if repaired_events:
        summary["repairedUartEvents"] = repaired_events
    actuator_samples = [item for item in events if item.get("type") == "actuator-result"]
    disconnects = [item for item in events if item.get("type") == "disconnect"]
    reconnects = [item for item in events if item.get("type") == "reconnect"]
    connection_samples = [item for item in events if item.get("type") == "sample" and isinstance(item.get("metrics"), dict)]
    if connection_samples:
        summary["connectionMetrics"] = dict(connection_samples[0]["metrics"])
    if test_type == "stability":
        heartbeat_samples = [item for item in samples if item.get("operation") == "heartbeat"]
        business_samples = [item for item in samples if item.get("operation") != "heartbeat"]
        succeeded_heartbeats = [item for item in heartbeat_samples if item.get("success") is True]
        heartbeat_rtts = [_number(item.get("rttMs")) for item in succeeded_heartbeats]
        heartbeat_rtts = [value for value in heartbeat_rtts if value is not None]
        if heartbeat_samples:
            sent = max(len(heartbeat_samples), int(summary.get("querySucceeded") or 0) + int(summary.get("queryFailed") or 0))
            succeeded = max(len(succeeded_heartbeats), int(summary.get("querySucceeded") or 0))
            failed = max(len(heartbeat_samples) - len(succeeded_heartbeats), int(summary.get("queryFailed") or 0))
            duration_ms = _number(summary.get("dataDurationMs")) or max((_number(item.get("elapsedMs")) or 0 for item in heartbeat_samples), default=0)
            summary.update({
                "querySent": sent, "querySucceeded": succeeded, "queryFailed": failed,
                "failureRate": round(100.0 * failed / sent, 3) if sent else 100.0,
                "lossPercent": round(100.0 * failed / sent, 3) if sent else 100.0,
                "minRttMs": round(min(heartbeat_rtts), 3) if heartbeat_rtts else None,
                "averageRttMs": round(sum(heartbeat_rtts) / len(heartbeat_rtts), 3) if heartbeat_rtts else None,
                "p95RttMs": _percentile(heartbeat_rtts, .95),
                "maxRttMs": round(max(heartbeat_rtts), 3) if heartbeat_rtts else None,
                "heartbeatTransactionsPerSecond": round(sent * 1000 / duration_ms, 3) if duration_ms else None,
                "downlinkBytes": sum(int(item.get("requestBytes") or 0) for item in heartbeat_samples),
                "uplinkBytes": sum(int(item.get("responseBytes") or 0) for item in succeeded_heartbeats),
            })
        elif _number(summary.get("heartbeatRttAverageMs")) is not None:
            summary.update({
                "minRttMs": _number(summary.get("heartbeatRttMinMs")),
                "averageRttMs": _number(summary.get("heartbeatRttAverageMs")),
                "maxRttMs": _number(summary.get("heartbeatRttMaxMs")),
            })
        if business_samples:
            succeeded_business = [item for item in business_samples if item.get("success") is True]
            business_rtts = [_number(item.get("rttMs")) for item in succeeded_business]
            business_rtts = [value for value in business_rtts if value is not None]
            elapsed_ms = _number(summary.get("dataDurationMs")) or max(
                (_number(item.get("elapsedMs")) or 0 for item in business_samples), default=0)
            summary.update({
                "businessSent": len(business_samples),
                "businessSucceeded": len(succeeded_business),
                "businessFailed": len(business_samples) - len(succeeded_business),
                "businessFailureRate": round(100.0 * (len(business_samples) - len(succeeded_business)) / len(business_samples), 3),
                "businessMinRttMs": round(min(business_rtts), 3) if business_rtts else None,
                "businessAverageRttMs": round(sum(business_rtts) / len(business_rtts), 3) if business_rtts else None,
                "businessP95RttMs": _percentile(business_rtts, .95),
                "businessMaxRttMs": round(max(business_rtts), 3) if business_rtts else None,
                "businessTransactionsPerSecond": round(len(business_samples) * 1000 / elapsed_ms, 3) if elapsed_ms else None,
                "instructionStats": _ble_instruction_stats(business_samples),
            })
    if test_type in {"stress", "parametersweep"} and samples:
        succeeded = [item for item in samples if item.get("success") is True]
        rtts = [_number(item.get("rttMs")) for item in succeeded]
        rtts = [value for value in rtts if value is not None]
        elapsed = max((_number(item.get("elapsedMs")) or 0 for item in samples), default=0)
        duration_seconds = elapsed / 1000.0
        down_bytes = sum(int(item.get("requestBytes") or 0) for item in samples)
        up_bytes = sum(int(item.get("responseBytes") or 0) for item in succeeded)
        summary.update({
            "querySent": len(samples), "querySucceeded": len(succeeded), "queryFailed": len(samples) - len(succeeded),
            "commandSent": len(samples), "commandSucceeded": len(succeeded), "commandFailed": len(samples) - len(succeeded),
            "instructionStats": _ble_instruction_stats(samples),
            "lossPercent": round(100.0 * (len(samples) - len(succeeded)) / len(samples), 3),
            "averageRttMs": round(sum(rtts) / len(rtts), 3) if rtts else None,
            "maxRttMs": round(max(rtts), 3) if rtts else None,
            "downlinkBytes": down_bytes, "uplinkBytes": up_bytes,
            "downlinkThroughputKbps": round(down_bytes * 8 / duration_seconds / 1000, 3) if duration_seconds else 0,
            "uplinkThroughputKbps": round(up_bytes * 8 / duration_seconds / 1000, 3) if duration_seconds else 0,
        })
    if test_type in {"stress", "parametersweep"} and actuator_samples:
        for action, prefix in (("unlock", "unlock"), ("lock", "lock")):
            action_rows = [item for item in actuator_samples if item.get("action") == action]
            summary[f"{prefix}Succeeded"] = sum(item.get("success") is True for item in action_rows)
            summary[f"{prefix}Failed"] = sum(item.get("success") is not True for item in action_rows)
    rssi = [_number(item.get("value")) for item in events if item.get("type") == "rssi"]
    rssi.extend(_number(item.get("scanRssi")) for item in events if item.get("type") in {"sample", "query-result", "progress"})
    rssi = [value for value in rssi if value is not None]
    firmware_rssi_samples = int(firmware_summary.get("rssiSamples") or 0)
    firmware_rssi_sum = _number(firmware_summary.get("rssiSum"))
    if firmware_rssi_samples > len(rssi) and firmware_rssi_sum is not None:
        summary.update({
            "rssiSamples": firmware_rssi_samples,
            "rssiMin": _number(firmware_summary.get("rssiMin")),
            "rssiAverage": round(firmware_rssi_sum / firmware_rssi_samples, 2),
            "rssiMax": _number(firmware_summary.get("rssiMax")),
        })
    elif rssi:
        summary.update({"rssiSamples": len(rssi), "rssiMin": min(rssi), "rssiAverage": round(sum(rssi) / len(rssi), 2), "rssiMax": max(rssi)})
    elif _number(firmware_summary.get("rssiAverage")) is not None:
        # Final firmware summary is the reliable fallback when high-volume
        # UART progress events are dropped before reaching the host.
        summary.update({
            "rssiSamples": int(firmware_summary.get("rssiSamples") or 1),
            "rssiMin": _number(firmware_summary.get("rssiMin")),
            "rssiAverage": round(_number(firmware_summary.get("rssiAverage")), 2),
            "rssiMax": _number(firmware_summary.get("rssiMax")),
        })
    elif _number(firmware_summary.get("scanRssi")) is not None:
        scan_rssi = _number(firmware_summary.get("scanRssi"))
        summary.update({"rssiSamples": 1, "rssiMin": scan_rssi, "rssiAverage": scan_rssi, "rssiMax": scan_rssi})
    if test_type in {"stress", "parametersweep"}:
        reported_disconnects = int(summary.get("disconnects") or 0)
        if summary.get("connectionLost"):
            reported_disconnects = max(reported_disconnects, 1)
        summary["disconnects"] = len(disconnects) if disconnects else reported_disconnects
        summary["disconnectReasons"] = [{"code": item.get("reason"), "category": item.get("category", "unknown")} for item in disconnects]
    if test_type in {"stress", "parametersweep"} and reconnects:
        durations = [_number(item.get("elapsedMs")) for item in reconnects if item.get("success")]
        durations = [value for value in durations if value is not None]
        summary.update({
            "reconnects": sum(1 for item in reconnects if item.get("success")),
            "reconnectFailures": sum(1 for item in reconnects if not item.get("success")),
            "maxConsecutiveReconnectFailures": max((int(item.get("consecutiveFailures") or 0) for item in reconnects), default=0),
            "averageReconnectMs": round(sum(durations) / len(durations), 3) if durations else None,
            "maxReconnectMs": round(max(durations), 3) if durations else None,
        })
    return summary


def _safe_record(record: dict[str, Any]) -> dict[str, Any]:
    clean = dict(record)
    clean.pop("status", None)
    clean.pop("rawOutput", None)
    config = dict(clean.get("config") or {})
    if "authKeyHex" in config:
        config["authKeyHex"] = "[REDACTED]"
    if isinstance(config.get("mqtt"), dict):
        mqtt_config = dict(config["mqtt"])
        if "password" in mqtt_config:
            mqtt_config["password"] = "[REDACTED]"
        config["mqtt"] = mqtt_config
    clean["config"] = config
    if not clean.get("evaluation"):
        if clean.get("kind") == "wifi-performance":
            clean["evaluation"] = evaluate_wifi_result(clean.get("testType", ""), clean.get("summary") or {}, config.get("thresholds"))
        else:
            clean["evaluation"] = evaluate_ble_result(clean.get("testType", ""), clean.get("summary") or {}, config.get("thresholds"))
    return clean


def _rows(summary: dict[str, Any], test_type: str) -> list[tuple[str, Any, str, Any]]:
    if test_type == "ping":
        return [("发送", summary.get("sent"), "接收", summary.get("received")), ("平均时延(ms)", summary.get("averageMs"), "P95(ms)", summary.get("p95Ms")), ("丢包率(%)", summary.get("lossPercent"), "最大时延(ms)", summary.get("maxMs"))]
    if test_type == "udp":
        return [("平均吞吐", summary.get("averageRate") or summary.get("lastRate"), "峰值吞吐", summary.get("peakRate")), ("抖动(ms)", summary.get("jitterMs"), "丢包率(%)", summary.get("lossPercent"))]
    if test_type == "timing":
        metrics = summary.get("metrics") or {}
        return [("成功样本", summary.get("succeeded"), "失败样本", summary.get("failed")), ("扫描(ms)", metrics.get("scanMs"), "建立连接(ms)", metrics.get("connectMs")), ("服务发现(ms)", metrics.get("serviceMs"), "订阅通知(ms)", metrics.get("notifyMs")), ("认证(ms)", metrics.get("authMs"), "连接准备总时长(ms)", metrics.get("totalMs")), ("扫描RSSI", summary.get("scanRssi"), "", "")]
    if test_type == "stability":
        return [("心跳成功", summary.get("querySucceeded"), "心跳失败", summary.get("queryFailed")), ("断线次数", summary.get("disconnects"), "重连次数", summary.get("reconnects")), ("RSSI最弱", summary.get("rssiMin"), "RSSI平均", summary.get("rssiAverage")), ("RSSI最强", summary.get("rssiMax"), "失败率(%)", summary.get("failureRate"))]
    if test_type == "cycle":
        metrics = summary.get("averageMetrics") or {}
        return [("请求轮数", summary.get("requested"), "成功轮数", summary.get("succeeded")), ("失败轮数", summary.get("failed"), "平均连接准备总时长(ms)", metrics.get("totalMs")), ("平均服务发现(ms)", metrics.get("serviceMs"), "平均认证(ms)", metrics.get("authMs"))]
    if test_type == "stress":
        return [("指令成功", summary.get("commandSucceeded", summary.get("querySucceeded")), "指令失败", summary.get("commandFailed", summary.get("queryFailed"))), ("失败率(%)", summary.get("lossPercent"), "最大 RTT(ms)", summary.get("maxRttMs")), ("断链次数", summary.get("disconnects", 0), "成功重连次数", summary.get("reconnects", 0))]
    if test_type == "ble-concurrency":
        return [("请求/稳定并发数", summary.get("requestedConcurrentClients"), "稳定并发数", summary.get("verifiedConcurrentClients")),
                ("心跳发送", summary.get("querySent"), "心跳成功/失败", f"{summary.get('querySucceeded', 0)} / {summary.get('queryFailed', 0)}"),
                ("心跳平均 RTT(ms)", summary.get("averageRttMs"), "心跳 P95/最大 RTT(ms)", f"{summary.get('p95RttMs', '-')} / {summary.get('maxRttMs', '-')}"),
                ("共同稳定在线(ms)", summary.get("concurrentOverlapMs"), "断线/重连", f"{summary.get('disconnects', 0)} / {summary.get('reconnects', 0)}")]
    if test_type == "mqtt-blocking":
        mqtt = summary.get("mqtt") or {}
        tcp, ping = summary.get("tcp") or {}, summary.get("ping") or {}
        return [("TCP平均吞吐", tcp.get("averageRate") or tcp.get("lastRate"), "TCP峰值吞吐", tcp.get("peakRate")), ("Ping平均时延(ms)", ping.get("averageMs"), "Ping丢包率(%)", ping.get("lossPercent")), ("MQTT发送", mqtt.get("sent"), "MQTT回复", mqtt.get("received")), ("MQTT丢失率(%)", mqtt.get("lossPercent"), "MQTT平均RTT(ms)", mqtt.get("averageRttMs")), ("MQTT P95 RTT(ms)", mqtt.get("p95RttMs"), "MQTT最大RTT(ms)", mqtt.get("maxRttMs"))]
    return [("平均吞吐", summary.get("averageRate") or summary.get("lastRate"), "峰值吞吐", summary.get("peakRate")), ("统计间隔数", len(summary.get("intervals") or []), "退出码", summary.get("exitCode"))]


def _markdown(payload: dict[str, Any]) -> str:
    record = payload["record"]
    config, summary, evaluation = record.get("config") or {}, record.get("summary") or {}, record.get("evaluation") or {}
    title = _performance_report_title(record)
    lines = [f"# {title}", "", f"生成时间：{payload['generatedAt']}", f"测试类型：{record.get('testType', '')}", f"测试场景：{config.get('scenario') or ''}", f"判定：{evaluation.get('message', '失败')}", "", "## 统计信息", "", "| 指标 | 数值 | 指标 | 数值 |", "|---|---:|---|---:|"]
    lines.extend("| " + " | ".join(str(item if item is not None else "-") for item in row) + " |" for row in _rows(summary, record.get("testType", "")))
    lines.extend(["", "## 阈值判定", "", "| 项目 | 实际 | 条件 | 阈值 | 结果 |", "|---|---:|:---:|---:|:---:|"])
    lines.extend(f"| {item['name']} | {item['actual']} | {item['operator']} | {item['limit']} | {'通过' if item['passed'] else '失败'} |" for item in evaluation.get("checks", []))
    return "\n".join(lines) + "\n"


def _html(payload: dict[str, Any]) -> str:
    record = _safe_record(payload["record"])
    config, summary, evaluation = record.get("config") or {}, record.get("summary") or {}, record.get("evaluation") or {}
    title = _performance_report_title(record)
    rows = "".join(f"<tr><td>{html.escape(str(a))}</td><td>{html.escape(str(b if b is not None else '-'))}</td><td>{html.escape(str(c))}</td><td>{html.escape(str(d if d is not None else '-'))}</td></tr>" for a, b, c, d in _rows(summary, record.get("testType", "")))
    checks = "".join(f"<tr><td>{html.escape(str(item['name']))}</td><td>{html.escape(str(item['actual']))}</td><td>{item['operator']}</td><td>{html.escape(str(item['limit']))}</td><td class={'ok' if item['passed'] else 'bad'}>{'通过' if item['passed'] else '失败'}</td></tr>" for item in evaluation.get("checks", []))
    verdict_class = "pass" if evaluation.get("passed") else "fail"
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>body{{max-width:1100px;margin:32px auto;padding:0 20px;font-family:Segoe UI,Microsoft YaHei,sans-serif;color:#182230}}table{{width:100%;border-collapse:collapse;margin:16px 0 28px}}th,td{{border:1px solid #d8dee8;padding:10px;text-align:left}}th{{background:#f1f4f8}}.ok,.pass{{color:#16803c;font-weight:700}}.bad,.fail{{color:#c62828;font-weight:700}}</style></head><body><h1>{html.escape(title)}</h1><p>生成时间：{html.escape(payload['generatedAt'])}</p><p>测试类型：{html.escape(str(record.get('testType','')))}　测试场景：{html.escape(str(config.get('scenario') or ''))}</p><h2>统计信息</h2><table><thead><tr><th>指标</th><th>数值</th><th>指标</th><th>数值</th></tr></thead><tbody>{rows}</tbody></table><h2>阈值判定：<span class="{verdict_class}">{html.escape(str(evaluation.get('message','失败')))}</span></h2><table><thead><tr><th>项目</th><th>实际</th><th>条件</th><th>阈值</th><th>结果</th></tr></thead><tbody>{checks}</tbody></table><h2>测试参数</h2><pre>{html.escape(json.dumps(config, ensure_ascii=False, indent=2))}</pre></body></html>'''


_REPORT_TEST_TYPES = {
    "ping": "Ping",
    "tcp": "TCP 吞吐",
    "udp": "UDP 吞吐、抖动与丢包",
    "stress": "WiFi 压测" ,
    "mqtt-blocking": "MQTT 消息堵塞",
    "mqtt-concurrency": "MQTT 业务并发压力测试",
    "wifi-stability": "WiFi 稳定性与 MQTT 长连接",
    "timing": "连接时长",
    "stability": "连接稳定性",
    "cycle": "循环连接断开",
    "ble-concurrency": "BLE 多客户端并发压力测试",
    "parametersweep": "BLE 链路参数组合压力测试",
    "ble-multi": "多锁 BLE 性能并行测试",
    "wifi-multi": "多锁 WiFi 性能并行测试",
}

_BLE_REPORT_TEST_TYPES = {
    "timing": "BLE 连接时长",
    "stability": "BLE 连接稳定性",
    "cycle": "BLE 循环连接断开",
    "stress": "BLE 连续业务压力测试",
    "parametersweep": "BLE 链路参数组合压力测试",
    "ble-concurrency": "BLE 多客户端并发压力测试",
}


def _report_test_type_name(record: dict[str, Any]) -> str:
    test_type = str(record.get("testType") or "")
    config = record.get("config") or {}
    if record.get("kind") == "wifi-performance-suite":
        return "WiFi Ping、TCP、UDP 综合测试"
    if record.get("kind") == "ble-performance":
        if test_type == "ble-multi":
            source = str(config.get("sourceTestType") or "")
            detail = _BLE_REPORT_TEST_TYPES.get(source, _REPORT_TEST_TYPES.get(source, source))
            return f"多锁 BLE 性能并行测试 · {detail}" if detail else _REPORT_TEST_TYPES[test_type]
        return _BLE_REPORT_TEST_TYPES.get(test_type, _REPORT_TEST_TYPES.get(test_type, test_type or "-"))
    if test_type == "wifi-multi":
        source = str(config.get("sourceTestType") or "")
        detail = _REPORT_TEST_TYPES.get(source, source)
        return f"多锁 WiFi 性能并行测试 · {detail}" if detail else _REPORT_TEST_TYPES[test_type]
    return _REPORT_TEST_TYPES.get(test_type, test_type or "-")


def _report_number(value: Any) -> str:
    number = _number(value)
    if number is None:
        return "-"
    return f"{number:.2f}"


def _report_time_ms(value: Any) -> str:
    number = _number(value)
    return "-" if number is None else f"{number / 1000:.2f} s"


def _mqtt_error_code_text(mqtt: dict[str, Any]) -> str:
    details = mqtt.get("errorCodeDetails") or []
    if details:
        return "；".join(
            f"{item.get('name') or '未知指令'}（{item.get('cmd') or '-'}）："
            f"{item.get('code')} × {item.get('count', 0)}"
            for item in details
        )
    error_codes = mqtt.get("errorCodes") or {}
    if not error_codes:
        return "无"
    return "；".join(f"未知指令：{code} × {count}" for code, count in error_codes.items())


def _report_rate(value: Any) -> str:
    if isinstance(value, dict):
        number = _number(value.get("value"))
        unit = str(value.get("unit") or "")
        return "-" if number is None else f"{number:.2f} {unit}".strip()
    return _report_number(value)


def _report_time_check(name: str) -> bool:
    return any(token in str(name) for token in ("时长", "RTT", "服务发现", "认证"))


def _report_check_value(item: dict[str, Any], key: str, is_ble: bool) -> str:
    value = item.get(key)
    if is_ble and _report_time_check(str(item.get("name") or "")):
        return _report_time_ms(value)
    if not isinstance(value, (int, float)):
        return str(value if value is not None else "-")
    name = str(item.get("name") or "")
    if "吞吐" in name:
        return f"{_report_number(value)} Mbps"
    if "丢包" in name or "丢失" in name or "失败率" in name:
        return f"{_report_number(value)}%"
    if "时延" in name or "RTT" in name:
        return f"{_report_number(value)} ms"
    if "次数" in name:
        return f"{_report_number(value)} 次"
    return _report_number(value)


def _base_rows(summary: dict[str, Any], test_type: str) -> list[tuple[str, Any]]:
    if test_type == "timing":
        metrics = summary.get("metrics") or {}
        return [("成功样本", summary.get("succeeded")), ("失败样本", summary.get("failed")),
                ("平均扫描发现（s）", _report_time_ms(metrics.get("scanMs"))), ("平均建立连接（s）", _report_time_ms(metrics.get("connectMs"))),
                ("平均服务发现（s）", _report_time_ms(metrics.get("serviceMs"))),
                ("平均订阅通知（s）", _report_time_ms(metrics.get("notifyMs"))), ("平均认证（s）", _report_time_ms(metrics.get("authMs"))),
                ("平均连接准备总时长（s）", _report_time_ms(metrics.get("totalMs")))]
    if test_type == "cycle":
        metrics = summary.get("averageMetrics") or {}
        return [("请求轮数", summary.get("requested")), ("成功轮数", summary.get("succeeded")),
                ("失败轮数", summary.get("failed")), ("平均总连接时长（s）", _report_time_ms(metrics.get("totalMs")))]
    if test_type == "stability":
        business = summary.get("business") or {}
        config, unlock, lock = (business.get("config") or {}), (business.get("unlock") or {}), (business.get("lock") or {})
        return [("心跳成功", summary.get("querySucceeded")), ("心跳失败", summary.get("queryFailed")),
                ("配置查询 成功/失败", f"{config.get('succeeded', 0)} / {config.get('failed', 0)}"),
                ("配置查询 平均/峰值 RTT（ms）", f"{config.get('averageRttMs', '-')} / {config.get('maxRttMs', '-') }"),
                ("开锁 成功/失败", f"{unlock.get('succeeded', 0)} / {unlock.get('failed', 0)}"),
                ("开锁 平均/峰值 RTT（ms）", f"{unlock.get('averageRttMs', '-')} / {unlock.get('maxRttMs', '-') }"),
                ("落锁 成功/失败", f"{lock.get('succeeded', 0)} / {lock.get('failed', 0)}"),
                ("落锁 平均/峰值 RTT（ms）", f"{lock.get('averageRttMs', '-')} / {lock.get('maxRttMs', '-') }"),
                ("断线次数", summary.get("disconnects")), ("重连次数", summary.get("reconnects")),
                ("RSSI 最弱", summary.get("rssiMin")), ("RSSI 平均", summary.get("rssiAverage")),
                ("RSSI 最强", summary.get("rssiMax")), ("失败率（%）", _report_number(summary.get("failureRate")))]
    if test_type in {"stress", "parametersweep"}:
        return [("指令发送", summary.get("commandSent", summary.get("querySent", summary.get("querySucceeded")))), ("指令成功", summary.get("commandSucceeded", summary.get("querySucceeded"))),
                ("指令失败", summary.get("commandFailed", summary.get("queryFailed"))), ("丢包率（%）", _report_number(summary.get("lossPercent"))),
                ("平均 RTT（ms）", _report_number(summary.get("averageRttMs"))), ("峰值 RTT（ms）", _report_number(summary.get("maxRttMs"))),
                ("下行吞吐（Kbps）", _report_number(summary.get("downlinkThroughputKbps"))), ("上行吞吐（Kbps）", _report_number(summary.get("uplinkThroughputKbps"))),
                ("RSSI 最弱/平均/最强", f"{summary.get('rssiMin', '-')} / {summary.get('rssiAverage', '-')} / {summary.get('rssiMax', '-')}"),
                ("断链次数", summary.get("disconnects", 0)), ("成功重连次数", summary.get("reconnects", 0)),
                ("平均重连（ms）", _report_number(summary.get("averageReconnectMs"))), ("最大连续重连失败", summary.get("maxConsecutiveReconnectFailures", 0)),
                ("连续应答驱动", "是")]
    if test_type == "mqtt-blocking":
        mqtt = summary.get("mqtt") or {}
        tcp, ping = summary.get("tcp") or {}, summary.get("ping") or {}
        return [("TCP 平均吞吐（Mbps）", _report_rate(tcp.get("averageRate") or tcp.get("lastRate"))),
                ("TCP 峰值吞吐（Mbps）", _report_rate(tcp.get("peakRate"))),
                ("Ping 平均时延（ms）", _report_number(ping.get("averageMs"))), ("Ping 丢包率（%）", _report_number(ping.get("lossPercent"))),
                ("MQTT 发送次数（次）", mqtt.get("sent")), ("MQTT 回复次数（次）", mqtt.get("received")),
                ("MQTT 丢失率（%）", _report_number(mqtt.get("lossPercent"))), ("MQTT 平均 RTT（ms）", _report_number(mqtt.get("averageRttMs"))),
                ("MQTT P95 RTT（ms）", _report_number(mqtt.get("p95RttMs"))), ("MQTT 最大 RTT（ms）", _report_number(mqtt.get("maxRttMs")))]
    if test_type == "mqtt-concurrency":
        mqtt = summary.get("mqtt") or {}
        return [("总请求量（条）", mqtt.get("totalRequests")), ("成功量（条）", mqtt.get("succeeded")),
                ("超时量（条）", mqtt.get("timedOut")), ("TPS（次/秒）", mqtt.get("tps")),
                ("平均/P95/最大 RTT（s）", f"{_report_time_ms(mqtt.get('averageRttMs'))} / {_report_time_ms(mqtt.get('p95RttMs'))} / {_report_time_ms(mqtt.get('maxRttMs'))}"),
                ("丢包率（%）", mqtt.get("lossPercent")),
                ("串包/重复/异常回复（条）", f"{mqtt.get('crossedReplies', 0)} / {mqtt.get('duplicateReplies', 0)} / {mqtt.get('abnormalReplies', 0)}"),
                ("错误指令与错误码分布", _mqtt_error_code_text(mqtt))]
    return _legacy_rows(summary, test_type)


def _rows(summary: dict[str, Any], test_type: str) -> list[tuple[str, Any]]:
    if test_type == "ble-multi":
        return [
            ("设备总数（台）", summary.get("devicesTotal")),
            ("通过设备（台）", summary.get("devicesPassed")),
            ("失败设备（台）", summary.get("devicesFailed")),
            *([("同步启动时间差（ms）", summary.get("syncStartSpreadMs"))] if "syncStartSpreadMs" in summary else []),
        ]
    if test_type == "ble-concurrency":
        heartbeat_rtt = (f"{_report_number(summary.get('minRttMs'))} / {_report_number(summary.get('averageRttMs'))} / "
                         f"{_report_number(summary.get('p95RttMs'))} / {_report_number(summary.get('maxRttMs'))}"
                         if _number(summary.get("averageRttMs")) is not None else "固件未上报（需 ESP32_BLE_1.1.12）")
        business_rtt = (f"{_report_number(summary.get('businessMinRttMs'))} / {_report_number(summary.get('businessAverageRttMs'))} / "
                        f"{_report_number(summary.get('businessP95RttMs'))} / {_report_number(summary.get('businessMaxRttMs'))}"
                        if _number(summary.get("businessAverageRttMs")) is not None else "固件未上报（需 ESP32_BLE_1.1.12）")
        instruction_stats = summary.get("instructionStats") or []
        instruction_counts = "\n".join(
            f"{item.get('name', item.get('operation', '-'))}：{item.get('sent', 0)} / {item.get('succeeded', 0)} / {item.get('failed', 0)}"
            for item in instruction_stats
        ) or "-"
        instruction_rtts = "\n".join(
            f"{item.get('name', item.get('operation', '-'))}：{_report_number(item.get('averageRttMs'))} / {_report_number(item.get('maxRttMs'))}"
            for item in instruction_stats
        ) or "-"
        rows = [("请求/稳定并发客户端数", f"{summary.get('requestedConcurrentClients', '-')} / {summary.get('verifiedConcurrentClients', '-') }"),
                ("客户端成功/失败/自动停止（次）", f"{summary.get('clientsSucceeded', 0)} / {summary.get('clientsFailed', 0)} / {summary.get('clientsStopped', 0)}"),
                ("共同稳定在线时长（ms）", _report_number(summary.get("concurrentOverlapMs"))),
                ("连接准备最短/平均/最长（ms）", f"{_report_number(summary.get('minConnectionTotalMs'))} / {_report_number(summary.get('averageConnectionTotalMs'))} / {_report_number(summary.get('maxConnectionTotalMs'))}"),
                ("心跳发送/成功/失败（次）", f"{summary.get('querySent', 0)} / {summary.get('querySucceeded', 0)} / {summary.get('queryFailed', 0)}"),
                ("心跳 RTT 最短/平均/P95/最长（ms）", heartbeat_rtt),
                ("心跳事务速率（次/s）", _report_number(summary.get("heartbeatTransactionsPerSecond"))),
                ("心跳失败率（%）", summary.get("lossPercent")),
                ("业务指令发送/成功/失败（次）", f"{summary.get('businessSent', 0)} / {summary.get('businessSucceeded', 0)} / {summary.get('businessFailed', 0)}"),
                ("业务指令 RTT 最短/平均/P95/最长（ms）", business_rtt),
                ("业务指令事务速率（次/s）", _report_number(summary.get("businessTransactionsPerSecond"))),
                ("业务指令失败率（%）", summary.get("businessFailureRate")),
                ("各业务指令发送/成功/失败（次）", instruction_counts),
                ("各业务指令平均/最长 RTT（ms）", instruction_rtts),
                ("断线/重连（次）", f"{summary.get('disconnects', 0)} / {summary.get('reconnects', 0)}"),
                ("BLE RSSI 最弱/平均/最强（dBm）", f"{summary.get('rssiMin', '-')} / {summary.get('rssiAverage', '-')} / {summary.get('rssiMax', '-')}")]
        return rows
    rows = _base_rows(summary, test_type)
    if "wifiRssi" in summary:
        rows.extend(_wifi_rssi_rows(summary))
    if test_type in {"timing", "cycle"}:
        rows.append(("BLE RSSI 最弱/平均/最强（dBm）", f"{summary.get('rssiMin', '-')} / {summary.get('rssiAverage', '-')} / {summary.get('rssiMax', '-')}"))
    return rows


def _legacy_rows(summary: dict[str, Any], test_type: str) -> list[tuple[str, Any]]:
    if test_type == "ping":
        return [("发送次数", summary.get("sent")), ("接收次数", summary.get("received")),
                ("平均时延（ms）", _report_number(summary.get("averageMs"))), ("P95 时延（ms）", _report_number(summary.get("p95Ms"))),
                ("丢包率（%）", _report_number(summary.get("lossPercent"))), ("最大时延（ms）", _report_number(summary.get("maxMs")))]
    if test_type == "udp":
        return [("平均吞吐（Mbps）", _report_rate(summary.get("averageRate") or summary.get("lastRate"))),
                ("峰值吞吐（Mbps）", _report_rate(summary.get("peakRate"))),
                ("抖动（ms）", _report_number(summary.get("jitterMs"))), ("丢包率（%）", _report_number(summary.get("lossPercent")))]
    return [("平均吞吐（Mbps）", _report_rate(summary.get("averageRate") or summary.get("lastRate"))),
            ("峰值吞吐（Mbps）", _report_rate(summary.get("peakRate"))),
            ("统计间隔数（次）", len(summary.get("intervals") or [])), ("退出码", summary.get("exitCode"))]


def _markdown(payload: dict[str, Any]) -> str:
    record = payload["record"]
    config, summary, evaluation = record.get("config") or {}, record.get("summary") or {}, record.get("evaluation") or {}
    title = _performance_report_title(record)
    test_type = _report_test_type_name(record)
    lines = [f"# {title}", "", f"生成时间：{payload['generatedAt']}", f"测试类型：{test_type}", f"测试场景：{config.get('scenario') or ''}", f"判定：{evaluation.get('message', '失败')}", "", "## 统计信息", "", "| 指标 | 数值 |", "|---|---:|"]
    lines.extend("| " + " | ".join(str(item if item is not None else "-") for item in row) + " |" for row in _rows(summary, record.get("testType", "")))
    is_ble = record.get("kind") == "ble-performance"
    lines.extend(["", "## 阈值判定", "", "| 项目 | 实际 | 条件 | 阈值 | 结果 |", "|---|---:|:---:|---:|:---:|"])
    lines.extend(f"| {item['name']} | {_report_check_value(item, 'actual', is_ble)} | {item['operator']} | {_report_check_value(item, 'limit', is_ble)} | {'通过' if item['passed'] else '失败'} |" for item in evaluation.get("checks", []))
    return "\n".join(lines) + "\n"


def _html(payload: dict[str, Any]) -> str:
    record = _safe_record(payload["record"])
    config, summary, evaluation = record.get("config") or {}, record.get("summary") or {}, record.get("evaluation") or {}
    title = _performance_report_title(record)
    test_type = _report_test_type_name(record)
    rows = "".join(f"<tr><td>{html.escape(str(a))}</td><td>{html.escape(str(b if b is not None else '-'))}</td></tr>" for a, b in _rows(summary, record.get("testType", "")))
    is_ble = record.get("kind") == "ble-performance"
    checks = "".join(f"<tr><td>{html.escape(str(item['name']))}</td><td>{html.escape(_report_check_value(item, 'actual', is_ble))}</td><td>{item['operator']}</td><td>{html.escape(_report_check_value(item, 'limit', is_ble))}</td><td class={'ok' if item['passed'] else 'bad'}>{'通过' if item['passed'] else '失败'}</td></tr>" for item in evaluation.get("checks", []))
    verdict_class = "pass" if evaluation.get("passed") else "fail"
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)}</title><style>body{{max-width:1100px;margin:32px auto;padding:0 20px;font-family:Segoe UI,Microsoft YaHei,sans-serif;color:#182230}}table{{width:100%;border-collapse:collapse;margin:16px 0 28px}}th,td{{border:1px solid #d8dee8;padding:10px;text-align:left}}th{{background:#f1f4f8}}.ok,.pass{{color:#16803c;font-weight:700}}.bad,.fail{{color:#c62828;font-weight:700}}@media(max-width:700px){{table{{font-size:12px}}th,td{{padding:6px}}}}</style></head><body><h1>{html.escape(title)}</h1><p>生成时间：{html.escape(payload['generatedAt'])}</p><p>测试类型：{html.escape(test_type)}　测试场景：{html.escape(str(config.get('scenario') or ''))}</p><h2>统计信息</h2><table><thead><tr><th>指标</th><th>数值</th></tr></thead><tbody>{rows}</tbody></table><h2>阈值判定：<span class="{verdict_class}">{html.escape(str(evaluation.get('message','失败')))}</span></h2><table><thead><tr><th>项目</th><th>实际</th><th>条件</th><th>阈值</th><th>结果</th></tr></thead><tbody>{checks}</tbody></table><h2>测试参数</h2><pre>{html.escape(json.dumps(config, ensure_ascii=False, indent=2))}</pre></body></html>'''


def _report_scalar(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, str):
        return value
    number = _number(value)
    if number is None:
        return str(value)
    return str(int(number)) if number.is_integer() else f"{number:.2f}"


def _wifi_rssi_rows(summary: dict[str, Any]) -> list[tuple[str, str]]:
    rssi = summary.get("wifiRssi") or {}
    if not rssi.get("available"):
        return [("锁端 WiFi RSSI", f"未采集到；{rssi.get('error') or 'BLE 扫描未返回目标 SSID'}")]
    return [
        ("锁端 WiFi RSSI 最弱/平均/最强（dBm）", f"{rssi.get('rssiDbmMin', '-')} / {rssi.get('rssiDbmAverage', '-')} / {rssi.get('rssiDbmMax', '-')}") ,
    ]
def _report_ms(value: Any) -> str:
    number = _number(value)
    return "-" if number is None else f"{number:.2f} ms"


def _report_seconds(value: Any) -> str:
    number = _number(value)
    return "-" if number is None else f"{number:.2f} s"


def _report_bytes(value: Any) -> str:
    if not isinstance(value, dict):
        return _report_scalar(value)
    number = _number(value.get("value"))
    return "-" if number is None else f"{number:.3f} {value.get('unit') or ''}".strip()


_UDP_RX_TOTAL_RE = re.compile(
    r"UDP_RX:\s*\[Total\]\s+(?P<start>[0-9.]+)\s*-\s*(?P<end>[0-9.]+)\s+"
    r"(?P<bytes>[0-9.]+)\s*(?P<byte_unit>[KMG]?Bytes)\s+"
    r"(?P<rate>[0-9.]+)\s*(?P<rate_unit>[KMG]?bits/sec)",
    re.IGNORECASE,
)

_IPERF_DEVICE_TOTAL_RE = re.compile(
    r"(?:(?:TCP|UDP)_RX\s*:\s*)?(?:\[Total\]\s*)?"
    r"(?P<start>[0-9.]+)\s*-\s*(?P<end>[0-9.]+)\s*(?:sec\s+)?"
    r"(?P<bytes>[0-9.]+)\s*(?P<byte_unit>[KMG]?Bytes)\s+"
    r"(?P<rate>[0-9.]+)\s*(?P<rate_unit>[KMG]?bits/sec)",
    re.IGNORECASE,
)


def _parse_udp_device_output(text: Any) -> dict[str, Any] | None:
    """Parse the DA16200 NET iperf UDP_RX total line pasted by the tester."""
    raw = str(text or "").replace("\u00a0", " ").replace("\u3000", " ")
    match = _UDP_RX_TOTAL_RE.search(raw)
    if not match:
        return None
    start, end = float(match.group("start")), float(match.group("end"))
    return {
        "deviceDurationSeconds": round(max(0.0, end - start), 3),
        "receivedData": {"value": float(match.group("bytes")), "unit": match.group("byte_unit")},
        "deviceAverageRate": {"value": float(match.group("rate")), "unit": match.group("rate_unit")},
        "deviceOutputParsed": True,
    }


def _parse_tcp_device_output(text: Any) -> dict[str, Any] | None:
    """Parse a DA16200 TCP iperf server summary or a normal iperf interval line."""
    raw = str(text or "").replace("\u00a0", " ").replace("\u3000", " ")
    matches = list(_IPERF_DEVICE_TOTAL_RE.finditer(raw))
    if not matches:
        return None
    match = max(
        matches,
        key=lambda item: (
            float(item.group("end")) - float(item.group("start")),
            item.start(),
        ),
    )
    start, end = float(match.group("start")), float(match.group("end"))
    duration = max(0.0, end - start)
    interval_rates = []
    for item in matches:
        item_duration = float(item.group("end")) - float(item.group("start"))
        if item is match or item_duration <= 0 or (duration and item_duration >= duration * 0.9):
            continue
        rate = _rate_mbps({"value": float(item.group("rate")), "unit": item.group("rate_unit")})
        if rate is not None:
            interval_rates.append(rate)
    average_rate = {"value": float(match.group("rate")), "unit": match.group("rate_unit")}
    average_mbps = _rate_mbps(average_rate)
    rate_samples = interval_rates or ([average_mbps] if average_mbps is not None else [])
    return {
        "deviceDurationSeconds": round(duration, 3),
        "deviceReceivedData": {"value": float(match.group("bytes")), "unit": match.group("byte_unit")},
        "deviceAverageRate": average_rate,
        "devicePeakRate": {"value": round(max(rate_samples), 6), "unit": "Mbits/sec"} if rate_samples else None,
        "deviceMinRate": {"value": round(min(rate_samples), 6), "unit": "Mbits/sec"} if rate_samples else None,
        "deviceRateSampleCount": len(rate_samples),
        "deviceRateSource": "intervals" if interval_rates else "summary-only",
        "deviceOutputParsed": True,
    }


def _enrich_udp_record(record: dict[str, Any]) -> dict[str, Any]:
    if record.get("testType") != "udp":
        return record
    clean = dict(record)
    config = dict(clean.get("config") or {})
    parsed = _parse_udp_device_output(config.get("deviceOutput"))
    if parsed is None:
        return clean
    summary = dict(clean.get("summary") or {})
    summary.update(parsed)
    sent_rate = _rate_mbps(summary.get("averageRate") or summary.get("lastRate"))
    received_rate = _rate_mbps(summary.get("deviceAverageRate"))
    if sent_rate and received_rate is not None:
        summary["estimatedLossPercent"] = round(max(0.0, (sent_rate - received_rate) * 100 / sent_rate), 3)
        summary["lossPercent"] = summary["estimatedLossPercent"]
        summary["lossSource"] = "设备端 UDP_RX 收发带宽估算"
    clean["config"] = config
    clean["summary"] = summary
    return clean


def _enrich_tcp_record(record: dict[str, Any]) -> dict[str, Any]:
    test_type = record.get("testType")
    if test_type not in {"tcp", "stress", "mqtt-blocking"}:
        return record
    clean = dict(record)
    config = dict(clean.get("config") or {})
    parsed = _parse_tcp_device_output(config.get("deviceOutput"))
    if parsed is None:
        return clean
    summary = dict(clean.get("summary") or {})
    if test_type in {"stress", "mqtt-blocking"}:
        tcp_summary = dict(summary.get("tcp") or {})
        tcp_summary.update(parsed)
        summary["tcp"] = tcp_summary
    else:
        summary.update(parsed)
    clean["config"] = config
    clean["summary"] = summary
    return clean


def _report_rate_range(summary: dict[str, Any]) -> str:
    low = _report_rate(summary.get("minRate"))
    high = _report_rate(summary.get("peakRate"))
    if low == "-":
        return high
    if high == "-":
        return low
    return f"{low} – {high}"


def _wifi_command_lines(record: dict[str, Any]) -> list[str]:
    if record.get("testType") == "wifi-stability":
        return ["MQTT 长连接监控；启动时及后续随机探测间隔发送配置查询并校验回复"]
    values = [record.get("command"), record.get("secondaryCommand")]
    lines: list[str] = []
    for value in values:
        line = str(value or "").strip()
        if line and line not in lines:
            lines.append(line)
    return lines


def _wifi_ping_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    config, summary = record.get("config") or {}, record.get("summary") or {}
    return ["发送数据包量（个）", "包大小（Bytes）", "成功接收包量（个）", "丢失数据包量（个）", "丢包率（%）", "最短延迟（ms）", "最长延迟（ms）", "平均延迟（ms）"], [[
        _report_scalar(summary.get("sent")),
        f"{_report_scalar(config.get('size'))} Bytes" if config.get("size") is not None else "-",
        _report_scalar(summary.get("received")),
        _report_scalar(summary.get("lost")),
        f"{_report_scalar(summary.get('lossPercent'))}%",
        _report_ms(summary.get("minMs")),
        _report_ms(summary.get("maxMs")),
        _report_ms(summary.get("averageMs")),
    ]]


def _wifi_tcp_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    config, root_summary = record.get("config") or {}, record.get("summary") or {}
    summary = (root_summary.get("tcp") or {}) if record.get("testType") in {"stress", "mqtt-blocking"} else root_summary
    duration = summary.get("durationSeconds") or config.get("duration")
    stats_duration = summary.get("statisticsIntervalSeconds") or duration
    has_client_metrics = bool(summary.get("transfer") or summary.get("averageRate") or summary.get("lastRate"))
    aggregate_label = "[SUM] 合计" if summary.get("aggregateSource") == "[SUM]" else "各连接推导合计"
    source_label = aggregate_label if has_client_metrics else (
        "设备端分段数据" if summary.get("deviceRateSource") == "intervals" else "设备端汇总单样本"
    )
    transfer = summary.get("transfer") or summary.get("deviceReceivedData")
    average_rate = summary.get("averageRate") or summary.get("lastRate") or summary.get("deviceAverageRate")
    peak_rate = summary.get("peakRate") or summary.get("devicePeakRate")
    min_rate = summary.get("minRate") or summary.get("deviceMinRate")
    effective_rates = {"peakRate": peak_rate, "minRate": min_rate}
    transfer_label = f"客户端发送数据（{source_label}）" if has_client_metrics else f"设备接收数据（{source_label}）"
    return ["PC测试时长（s）", "设备接收时长（s）", transfer_label, "服务端接收数据（Bytes）", f"平均吞吐量（Mbps，{source_label}）", "设备接收吞吐（Mbps）", f"峰值吞吐量（Mbps，{source_label}）", f"最低吞吐量（Mbps，{source_label}）", "波动范围（Mbps）"], [[
        f"{_report_seconds(duration)}\n（统计区间 {_report_seconds(stats_duration)}）" if duration is not None else "-",
        _report_seconds(summary.get("deviceDurationSeconds")),
        _report_bytes(transfer),
        _report_bytes(summary.get("deviceReceivedData")),
        _report_rate(average_rate),
        _report_rate(summary.get("deviceAverageRate")),
        _report_rate(peak_rate),
        _report_rate(min_rate),
        _report_rate_range(effective_rates),
    ]]


def _wifi_tcp_connection_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    root_summary = record.get("summary") or {}
    summary = (root_summary.get("tcp") or {}) if record.get("testType") in {"stress", "mqtt-blocking"} else root_summary
    rows = [[
        f"连接 {item.get('connectionId', '-')}",
        "完成" if item.get("status") != "failed" else f"异常结束：{item.get('failureReason') or '未知原因'}",
        _report_seconds(item.get("durationSeconds")),
        _report_bytes(item.get("transfer")),
        _report_rate(item.get("averageRate")),
        _report_rate(item.get("peakRate")),
        _report_rate(item.get("minRate")),
    ] for item in summary.get("tcpConnections") or []]
    return ["TCP 连接", "状态", "持续时间（s）", "传输数据量", "平均吞吐量", "峰值吞吐量", "最低吞吐量"], rows


def _wifi_udp_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    config, summary = record.get("config") or {}, record.get("summary") or {}
    actual_rate = _report_rate(summary.get("averageRate") or summary.get("lastRate"))
    requested_rate = str(config.get("bandwidth") or "-")
    transfer = _report_bytes(summary.get("sentData") or summary.get("transfer"))
    if summary.get("sentDatagrams") is not None:
        transfer = f"{transfer}\n{_report_scalar(summary.get('sentDatagrams'))} 个数据报"
    loss_value = summary.get("estimatedLossPercent", summary.get("lossPercent"))
    loss_text = f"≈ {loss_value}%（估算）" if summary.get("lossSource") else (f"≈ {loss_value}%" if loss_value is not None else "-")
    return ["测试时长（s）", "测试速率（Mbps）", "发送数据（Bytes）", "接收时长（s）", "接收数据（Bytes）", "接收速率（Mbps）", "丢包率（%）"], [[
        _report_seconds(summary.get("durationSeconds") or config.get("duration")),
        f"{requested_rate}\n（实际发送 {actual_rate}）" if actual_rate != "-" else requested_rate,
        transfer,
        _report_seconds(summary.get("deviceDurationSeconds")),
        _report_bytes(summary.get("receivedData")),
        _report_rate(summary.get("deviceAverageRate") or summary.get("receiveRate") or summary.get("averageRate") or summary.get("lastRate")),
        loss_text,
    ]]


def _wifi_summary_text(record: dict[str, Any]) -> str:
    """Create a compact client/server summary without including raw logs."""
    config, summary = record.get("config") or {}, record.get("summary") or {}
    test_type = str(record.get("testType") or "")
    if test_type == "ping":
        host = str(config.get("host") or "目标设备")
        sent = summary.get("sent", 0)
        received = summary.get("received", 0)
        lost = summary.get("lost", 0)
        loss = _report_scalar(summary.get("lossPercent"))
        return "\n".join([
            f"{host} 的 Ping 统计信息:",
            f"    数据包: 已发送 = {sent}，已接收 = {received}，丢失 = {lost} ({loss}% 丢失)，",
            "往返行程的估计时间(以毫秒为单位):",
            f"    最短 = {_report_ms(summary.get('minMs'))}，最长 = {_report_ms(summary.get('maxMs'))}，平均 = {_report_ms(summary.get('averageMs'))}",
        ])
    if test_type == "tcp":
        return "\n".join([
            "客户端（电脑 iperf）统计信息:",
            f"    测试时长 = {_report_seconds(summary.get('durationSeconds') or config.get('duration'))}",
            f"    发送数据 = {_report_bytes(summary.get('transfer'))}",
            f"    平均吞吐量 = {_report_rate(summary.get('averageRate') or summary.get('lastRate'))}",
            "服务端（设备端）统计信息:",
            f"    接收时长 = {_report_seconds(summary.get('deviceDurationSeconds'))}",
            f"    接收数据 = {_report_bytes(summary.get('deviceReceivedData'))}",
            f"    平均吞吐量 = {_report_rate(summary.get('deviceAverageRate'))}",
        ])
    if test_type == "udp":
        loss = summary.get("estimatedLossPercent", summary.get("lossPercent"))
        loss_text = f"{_report_scalar(loss)}%（估算）" if summary.get("lossSource") else f"{_report_scalar(loss)}%"
        return "\n".join([
            "客户端（电脑 iperf）统计信息:",
            f"    测试时长 = {_report_seconds(summary.get('durationSeconds') or config.get('duration'))}",
            f"    发送数据 = {_report_bytes(summary.get('transfer'))}",
            f"    平均吞吐量 = {_report_rate(summary.get('averageRate') or summary.get('lastRate'))}",
            "服务端（设备端）统计信息:",
            f"    接收时长 = {_report_seconds(summary.get('deviceDurationSeconds'))}",
            f"    接收数据 = {_report_bytes(summary.get('receivedData'))}",
            f"    平均吞吐量 = {_report_rate(summary.get('deviceAverageRate'))}",
            f"    丢包率 = {loss_text}",
        ])
    return "-"


def _wifi_rssi_text(record: dict[str, Any]) -> str:
    summary = record.get("summary") or {}
    if "wifiRssi" not in summary:
        return ""
    rssi = summary.get("wifiRssi") or {}
    if not rssi.get("available"):
        return f"锁端 WiFi RSSI：未采集到（{rssi.get('error') or 'BLE 扫描未返回目标 SSID'}）"
    return (
        "锁端 WiFi RSSI（BLE 扫描）："
        f" {rssi.get('rssiDbmMin', '-')} / {rssi.get('rssiDbmAverage', '-')} / {rssi.get('rssiDbmMax', '-')} dBm"
    )


def _performance_report_title(record: dict[str, Any]) -> str:
    if record.get("kind") == "wifi-performance-suite":
        return "WiFi Ping、TCP、UDP 综合测试报告"
    test_type = str(record.get("testType") or "")
    wifi_titles = {
        "ping": "Ping 测试报告", "tcp": "TCP 吞吐测试报告",
        "udp": "UDP 吞吐、抖动与丢包测试报告", "stress": "WiFi 压力测试报告",
        "mqtt-blocking": "MQTT 消息堵塞压测报告", "mqtt-concurrency": "MQTT 业务并发压力测试报告", "wifi-stability": "WiFi 稳定性与 MQTT 长连接测试报告",
    }
    ble_titles = {
        "timing": "蓝牙连接时长测试报告", "stability": "蓝牙连接稳定性测试报告",
        "cycle": "蓝牙循环连接断开测试报告", "stress": "蓝牙压力测试报告", "ble-concurrency": "BLE 多客户端并发压力测试报告",
        "ble-multi": "多锁 BLE 性能并行测试报告",
        "wifi-multi": "多锁 WiFi 性能并行测试报告",
        "parametersweep": "BLE 链路参数组合压力测试报告",
    }
    return (ble_titles if record.get("kind") == "ble-performance" else wifi_titles).get(
        test_type, "蓝牙性能测试报告" if record.get("kind") == "ble-performance" else "WiFi 性能测试报告"
    )


def _wifi_table_html(title: str, headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{html.escape(item)}</th>" for item in headers)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(value)).replace(chr(10), '<br>')}</td>" for value in row) + "</tr>" for row in rows)
    width_class = " report-table--wide" if len(headers) >= 7 else ""
    return f'<h2>{html.escape(title)}</h2><div class="table-wrap"><table class="report-table{width_class}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _metric_grid_html(title: str, headers: list[str], rows: list[list[str]]) -> str:
    if len(rows) != 1 or len(headers) != len(rows[0]):
        return _wifi_table_html(title, headers, rows)
    cards = "".join(
        '<div class="metric-card">'
        f'<div class="metric-label">{html.escape(str(label))}</div>'
        f'<div class="metric-value">{html.escape(str(value)).replace(chr(10), "<br>")}</div>'
        '</div>'
        for label, value in zip(headers, rows[0])
    )
    grid_class = "metric-grid metric-grid--four" if len(headers) == 4 else "metric-grid"
    return f'<h2>{html.escape(title)}</h2><div class="{grid_class}">{cards}</div>'


def _metric_grid_markdown(headers: list[str], rows: list[list[str]]) -> list[str]:
    if len(rows) != 1 or len(headers) != len(rows[0]):
        return [
            "| " + " | ".join(headers) + " |",
            "|" + "|".join("---" for _ in headers) + "|",
            *("| " + " | ".join(str(value).replace("\n", " / ") for value in row) + " |" for row in rows),
        ]
    metrics = list(zip(headers, rows[0]))
    lines = ["| 指标 | 数值 | 指标 | 数值 |", "|---|---:|---|---:|"]
    for index in range(0, len(metrics), 2):
        left_label, left_value = metrics[index]
        right_label, right_value = metrics[index + 1] if index + 1 < len(metrics) else ("", "")
        lines.append(
            f"| {left_label} | {str(left_value).replace(chr(10), ' / ')} | "
            f"{right_label} | {str(right_value).replace(chr(10), ' / ')} |"
        )
    return lines


def _precondition_groups(headers: list[str], row: list[str]) -> list[tuple[str, list[str], list[str]]]:
    groups: list[tuple[str, list[str], list[str]]] = []
    positions: dict[str, int] = {}
    for label, value in zip(headers, row):
        category, separator, metric = str(label).partition(" · ")
        if not separator:
            category, metric = "通用", category
        if category not in positions:
            positions[category] = len(groups)
            groups.append((category, [], []))
        _name, labels, values = groups[positions[category]]
        labels.append(metric)
        values.append(value)
    return groups


def _precondition_groups_html(title: str, headers: list[str], rows: list[list[str]]) -> str:
    if len(rows) != 1 or len(headers) != len(rows[0]):
        return _metric_grid_html(title, headers, rows)
    sections = []
    for category, labels, values in _precondition_groups(headers, rows[0]):
        cards = "".join(
            '<div class="metric-card">'
            f'<div class="metric-label">{html.escape(label)}</div>'
            f'<div class="metric-value">{html.escape(str(value)).replace(chr(10), "<br>")}</div>'
            '</div>'
            for label, value in zip(labels, values)
        )
        sections.append(
            '<section class="precondition-group">'
            f'<h3>{html.escape(category)}</h3><div class="metric-grid">{cards}</div>'
            '</section>'
        )
    return f'<h2>{html.escape(title)}</h2>' + "".join(sections)


def _precondition_groups_markdown(headers: list[str], rows: list[list[str]], heading_level: int = 3) -> list[str]:
    if len(rows) != 1 or len(headers) != len(rows[0]):
        return _metric_grid_markdown(headers, rows)
    lines: list[str] = []
    for category, labels, values in _precondition_groups(headers, rows[0]):
        lines.extend([f"{'#' * heading_level} {category}", ""])
        lines.extend(_metric_grid_markdown(labels, [values]))
        lines.append("")
    return lines


def _wifi_precondition_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    test_type = str(record.get("testType") or "")
    config = record.get("config") or {}
    mqtt = config.get("mqtt") or {}
    items: list[tuple[str, Any]] = []

    if test_type == "ping":
        items = [
            ("Ping · 目标 IP", config.get("host")),
            ("Ping · 数据长度（Bytes）", config.get("size")),
            ("Ping · 发送次数", config.get("count")),
        ]
    elif test_type == "tcp":
        items = [
            ("TCP · 目标 IP", config.get("host")), ("TCP · 端口", config.get("port")),
            ("TCP · 并行连接数", config.get("parallel")), ("TCP · 持续时长（s）", config.get("duration")),
            ("TCP · 统计间隔（s）", config.get("interval")),
        ]
    elif test_type == "udp":
        items = [
            ("UDP · 目标 IP", config.get("host")), ("UDP · 端口", config.get("port")),
            ("UDP · 目标带宽", config.get("bandwidth")), ("UDP · 持续时长（s）", config.get("duration")),
            ("UDP · 统计间隔（s）", config.get("interval")),
        ]
    elif test_type in {"stress", "mqtt-blocking"}:
        items = [
            ("TCP · 目标 IP", config.get("host")), ("TCP · 端口", config.get("port")),
            ("TCP · 并行连接数", config.get("parallel")), ("TCP · 持续时长（s）", config.get("duration")),
            ("TCP · 统计间隔（s）", config.get("interval")),
            ("Ping · 数据长度（Bytes）", config.get("pingSize")),
            ("Ping · 发送次数", config.get("pingCount")),
        ]
        if test_type == "mqtt-blocking":
            timeout_ms = mqtt.get("timeoutMs")
            items.extend([
                ("MQTT · Broker", f"{mqtt.get('host') or '-'}:{mqtt.get('port') or '-'}"),
                ("MQTT · 设备 UUID", mqtt.get("uuid")),
                ("MQTT · 持续时长（s）", mqtt.get("durationSeconds")),
                ("MQTT · 消息间隔（ms）", mqtt.get("intervalMs")),
                ("MQTT · 单条应答超时（s）", round(float(timeout_ms) / 1000, 3) if timeout_ms is not None else None),
            ])
    elif test_type == "wifi-stability":
        timeout_ms = mqtt.get("timeoutMs")
        items = [
            ("通用 · 测试持续时长（s）", config.get("duration")),
            ("MQTT · Broker", f"{mqtt.get('host') or '-'}:{mqtt.get('port') or '-'}"),
            ("MQTT · 设备 UUID", mqtt.get("uuid")),
            ("MQTT · 随机探测间隔（分钟）", f"{mqtt.get('businessMinIntervalMinutes') or '-'}～{mqtt.get('businessMaxIntervalMinutes') or '-'}"),
            ("MQTT · 单条应答超时（s）", round(float(timeout_ms) / 1000, 3) if timeout_ms is not None else None),
        ]
    elif test_type == "mqtt-concurrency":
        timeout_ms = config.get("requestTimeoutMs")
        items = [
            ("MQTT · Broker", f"{mqtt.get('host') or '-'}:{mqtt.get('port') or '-'}"),
            ("MQTT · 设备 UUID", mqtt.get("uuid")),
            ("MQTT · 并发阶梯", " → ".join(str(value) for value in config.get("stages") or [])),
            ("MQTT · 每档并发轮数", config.get("stageRounds")),
            ("MQTT · 每客户端发送间隔（ms）", config.get("clientIntervalMs")),
            ("MQTT · 单条应答超时（s）", round(float(timeout_ms) / 1000, 3) if timeout_ms is not None else None),
        ]

    return [name for name, _value in items], [[_report_scalar(value) for _name, value in items]] if items else []


def _scaled_number(value: Any, divisor: float) -> float | None:
    number = _number(value)
    return round(number / divisor, 3) if number is not None else None


def _ble_precondition_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    test_type = str(record.get("testType") or "")
    if test_type not in {"timing", "stability", "cycle", "stress", "parametersweep", "ble-concurrency", "ble-multi"}:
        return [], []
    config = record.get("config") or {}
    if test_type == "ble-multi":
        source_test_type = str(config.get("sourceTestType") or "")
        items = [
            ("并行测试 · 测试项", _REPORT_TEST_TYPES.get(source_test_type, source_test_type or None)),
            ("并行测试 · 设备数量", config.get("deviceCount")),
            ("ESP32 · 波特率", config.get("baudrate")),
            ("BLE · 扫描超时（s）", _scaled_number(config.get("scanTimeoutMs"), 1000)),
            ("BLE · 阶段超时（s）", _scaled_number(config.get("stageTimeoutMs"), 1000)),
            ("BLE · RSSI 采集间隔（s）", _scaled_number(config.get("rssiIntervalMs"), 1000)),
        ]
        if config.get("source") == "offline":
            items = [(name, value) for name, value in items if not name.startswith("ESP32 · ")]
            items.append(("并行测试 · 模式", "单板共享射频"))
        if source_test_type == "timing":
            items.append(("连接样本数 · 样本数", config.get("samples")))
        return [name for name, _value in items], [[_report_scalar(value) for _name, value in items]]
    ports = config.get("ports") if test_type == "ble-concurrency" else [config.get("port")]
    port_text = " / ".join(str(value) for value in ports or [] if value)
    items: list[tuple[str, Any]] = [
        ("ESP32 · 串口", port_text or None),
        ("ESP32 · 波特率", config.get("baudrate")),
        ("门锁 · 目标 SN/名称", config.get("target")),
        ("BLE · 扫描超时（s）", _scaled_number(config.get("scanTimeoutMs"), 1000)),
        ("BLE · 阶段超时（s）", _scaled_number(config.get("stageTimeoutMs"), 1000)),
        ("BLE · RSSI 采集间隔（s）", _scaled_number(config.get("rssiIntervalMs"), 1000)),
    ]
    if config.get("source") == "offline":
        items = [(name, value) for name, value in items if name not in {"ESP32 · 串口", "ESP32 · 波特率"}]
    if test_type == "timing":
        items.append(("连接样本数 · 样本数", config.get("samples")))
    elif test_type == "stability":
        items.extend([
            ("长连接 · 持续时长（分钟）", _scaled_number(config.get("durationSeconds"), 60)),
            ("长连接 · 保活/查询间隔（s）", _scaled_number(config.get("queryIntervalMs"), 1000)),
            ("长连接 · 随机业务间隔（分钟）", f"{config.get('businessMinIntervalMinutes') or '-'}～{config.get('businessMaxIntervalMinutes') or '-'}"),
            ("长连接 · 自动重连", "开启" if config.get("autoReconnect") else "关闭"),
        ])
    elif test_type == "cycle":
        items.extend([
            ("循环连接 · 循环次数", config.get("cycles")),
            ("循环连接 · 冷却时间（ms）", config.get("cooldownMs")),
            ("循环连接 · 单轮重试次数", config.get("retries")),
        ])
    elif test_type in {"stress", "parametersweep"}:
        category = "参数组合" if test_type == "parametersweep" else "连续压测"
        duration_label = "参数组合 · 每组持续时长（分钟）" if test_type == "parametersweep" else "连续压测 · 持续时长（分钟）"
        items.extend([
            (duration_label, _scaled_number(config.get("durationSeconds"), 60)),
            (f"{category} · 自动重连", "开启" if config.get("autoReconnect") else "关闭"),
        ])
        if test_type == "parametersweep":
            items.extend([
                ("参数组合 · MTU（Bytes）", "23 / 64 / 128 / 256 / 512"),
                ("参数组合 · 连接间隔（ms）", "20 / 50 / 100 / 200"),
                ("参数组合 · 总组数", 20),
            ])
    elif test_type == "ble-concurrency":
        items.extend([
            ("并发压测 · ESP32 数量", len(config.get("ports") or [])),
            ("并发压测 · 并发客户端数", (config.get("stages") or [None])[-1]),
            ("并发压测 · 单连接数据持续时长（s）", config.get("stageDurationSeconds")),
            ("并发压测 · 心跳间隔（ms）", config.get("queryIntervalMs")),
            ("并发压测 · 业务指令间隔（ms）", config.get("queryIntervalMs")),
        ])
    return [name for name, _value in items], [[_report_scalar(value) for _name, value in items]]


def _mqtt_blocking_result_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    mqtt = (record.get("summary") or {}).get("mqtt") or {}
    return ["发送（条）", "回复（条）", "超时（条）", "丢失率（%）", "平均 RTT（ms）", "P95 RTT（ms）", "最大 RTT（ms）"], [[
        _report_scalar(mqtt.get("sent")),
        _report_scalar(mqtt.get("received")),
        _report_scalar(mqtt.get("timedOut")),
        _report_scalar(mqtt.get("lossPercent")),
        _report_scalar(mqtt.get("averageRttMs")),
        _report_scalar(mqtt.get("p95RttMs")),
        _report_scalar(mqtt.get("maxRttMs")),
    ]]


def _wifi_sections_html(records: list[dict[str, Any]]) -> str:
    output: list[str] = []
    for record in records:
        test_type = str(record.get("testType") or "")
        if test_type == "ping":
            title, table = "Ping 测试数据", _wifi_ping_rows(record)
        elif test_type == "tcp":
            title, table = "TCP 主指标（并行测试取 [SUM] 合计）", _wifi_tcp_rows(record)
        elif test_type == "udp":
            title, table = "UDP 测试数据", _wifi_udp_rows(record)
        elif test_type == "stress":
            title, table = "WiFi 压测 TCP 主指标（[SUM] 合计）", _wifi_tcp_rows(record)
        elif test_type == "mqtt-blocking":
            title, table = "MQTT 消息堵塞 TCP 主指标", _wifi_tcp_rows(record)
        elif test_type == "wifi-stability":
            title, table = "WiFi 稳定性与 MQTT 长连接数据", _wifi_stability_rows(record)
        else:
            continue
        headers, rows = table
        commands = "<br>".join(html.escape(item) for item in _wifi_command_lines(record)) or "-"
        condition_headers, condition_rows = _wifi_precondition_rows(record)
        if condition_rows:
            output.append(_precondition_groups_html("前置测试条件", condition_headers, condition_rows))
        output.append(f"<p class=\"report-command\"><strong>执行指令：</strong><code>{commands}</code></p>")
        output.append(_metric_grid_html(title, headers, rows))
        if test_type == "wifi-stability":
            output.append(_wifi_stability_business_html(record))
        if test_type in {"tcp", "stress", "mqtt-blocking"}:
            detail_headers, detail_rows = _wifi_tcp_connection_rows(record)
            if detail_rows:
                output.append(_wifi_table_html("各 TCP 连接明细", detail_headers, detail_rows))
        if test_type in {"stress", "mqtt-blocking"}:
            root_summary, config = record.get("summary") or {}, record.get("config") or {}
            ping_record = {"config": {"size": config.get("pingSize")}, "summary": root_summary.get("ping") or {}}
            ping_headers, ping_rows = _wifi_ping_rows(ping_record)
            output.append(_metric_grid_html("并行 Ping 数据", ping_headers, ping_rows))
        if test_type == "mqtt-blocking":
            result_headers, result_rows = _mqtt_blocking_result_rows(record)
            output.append(_metric_grid_html("MQTT 业务回复数据", result_headers, result_rows))
            output.append(_broker_trace_html(record))
        if "wifiRssi" in (record.get("summary") or {}):
            rssi = (record.get("summary") or {}).get("wifiRssi") or {}
            output.append(_metric_grid_html("锁端 WiFi RSSI（BLE 扫描）", ["采集状态", "采集间隔（秒）", "有效样本数", "最弱（dBm）", "平均（dBm）", "最强（dBm）"], [[
                "已采集" if rssi.get("available") else f"未采集：{rssi.get('error') or '未知错误'}",
                _report_scalar(rssi.get("intervalSeconds")), _report_scalar(rssi.get("samples")),
                _report_scalar(rssi.get("rssiDbmMin")), _report_scalar(rssi.get("rssiDbmAverage")), _report_scalar(rssi.get("rssiDbmMax")),
            ]]))
        output.append(
            '<details class="report-details"><summary>查看文本摘要</summary>'
            f'<pre>{html.escape(_wifi_summary_text(record))}\n{html.escape(_wifi_rssi_text(record))}</pre></details>'
        )
    return "".join(output)


def _wifi_stability_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    summary = record.get("summary") or {}
    mqtt = summary.get("mqtt") or {}
    return ["配置查询（次）", "配置查询 RTT", "锁与 Broker 连接事件（次）"], [[
        f"发送 {_report_scalar(mqtt.get('sent'))} · 应答 {_report_scalar(mqtt.get('received'))} · 超时 {_report_scalar(mqtt.get('timedOut'))}",
        f"最短 {_report_ms(mqtt.get('minRttMs'))}\n平均 {_report_ms(mqtt.get('averageRttMs'))}\nP95 {_report_ms(mqtt.get('p95RttMs'))}\n峰值 {_report_ms(mqtt.get('maxRttMs'))}",
        f"锁断开 {_report_scalar(mqtt.get('deviceDisconnectReports'))} · 锁重连 {_report_scalar(mqtt.get('deviceReconnectReports'))}\nBroker 异常断开 {_report_scalar(mqtt.get('brokerDisconnects'))}",
    ]]


def _wifi_stability_business_html(record: dict[str, Any]) -> str:
    mqtt = ((record.get("summary") or {}).get("mqtt") or {})
    business = mqtt.get("business") or {}
    details = mqtt.get("businessDetails") or []
    section = _metric_grid_html("MQTT 定时探测汇总", ["发送（次）", "应答（次）", "超时（次）", "丢失率"], [[
        _report_scalar(mqtt.get("sent")),
        _report_scalar(mqtt.get("received")),
        _report_scalar(mqtt.get("timedOut")),
        f"{_report_scalar(mqtt.get('lossPercent'))}%",
    ]])
    operation_names = {"config": "配置查询", "unlock": "开锁", "lock": "落锁"}
    operations = [name for name in ("config", "unlock", "lock") if name in business or any(item.get("operation") == name for item in details)]
    for operation in operations:
        stats = business.get(operation) or {}
        operation_details = [item for item in details if item.get("operation") == operation]
        entries: list[str] = []
        for item in operation_details:
            status = {"success": "成功", "failed": "失败", "timeout": "超时", "pending": "未完成"}.get(str(item.get("status")), str(item.get("status") or "未知"))
            sent_payload = html.escape(json.dumps(item.get("sentPayload"), ensure_ascii=False, indent=2))
            reply_payload = "未收到回复" if item.get("replyPayload") is None else html.escape(json.dumps(item.get("replyPayload"), ensure_ascii=False, indent=2))
            failure = f'<p class="business-failure">失败原因：{html.escape(str(item.get("failureReason")))}</p>' if item.get("failureReason") else ""
            entries.append(
                '<article class="business-entry">'
                f'<h4>#{html.escape(str(item.get("sequence") or "-"))} · {html.escape(status)} · RTT {_report_ms(item.get("rttMs"))}</h4>'
                f'{failure}<div class="exchange-grid"><section><h5>发送</h5><p>时间：{html.escape(str(item.get("sentAt") or "-"))}</p>'
                f'<p>Topic：<code>{html.escape(str(item.get("sentTopic") or "-"))}</code></p><pre>{sent_payload}</pre></section>'
                f'<section><h5>返回</h5><p>时间：{html.escape(str(item.get("replyAt") or "-"))}</p>'
                f'<p>Topic：<code>{html.escape(str(item.get("replyTopic") or "-"))}</code></p><pre>{reply_payload}</pre></section></div></article>'
            )
        content = "".join(entries) or '<p class="empty-detail">无逐条收发数据；旧版报告只保留汇总统计。</p>'
        section += (
            '<details class="business-group">'
            f'<summary>{operation_names[operation]}　成功 {_report_scalar(stats.get("succeeded"))} · 失败 {_report_scalar(stats.get("failed"))}'
            f'　平均 RTT {_report_ms(stats.get("averageRttMs"))} · 峰值 RTT {_report_ms(stats.get("maxRttMs"))}</summary>'
            f'{content}</details>'
        )
    return section


def _wifi_stability_business_markdown(record: dict[str, Any]) -> list[str]:
    mqtt = ((record.get("summary") or {}).get("mqtt") or {})
    business = mqtt.get("business") or {}
    details = mqtt.get("businessDetails") or []
    lines = ["", "## MQTT 定时探测", ""]
    lines.extend(_metric_grid_markdown(
        ["发送（次）", "应答（次）", "超时（次）", "丢失率"],
        [[_report_scalar(mqtt.get("sent")), _report_scalar(mqtt.get("received")), _report_scalar(mqtt.get("timedOut")), f"{_report_scalar(mqtt.get('lossPercent'))}%"]],
    ))
    operation_names = {"config": "配置查询", "unlock": "开锁", "lock": "落锁"}
    operations = [name for name in ("config", "unlock", "lock") if name in business or any(item.get("operation") == name for item in details)]
    for operation in operations:
        stats = business.get(operation) or {}
        lines.extend(["", f"### {operation_names[operation]}：成功 {_report_scalar(stats.get('succeeded'))} · 失败 {_report_scalar(stats.get('failed'))}", ""])
        operation_details = [item for item in details if item.get("operation") == operation]
        if not operation_details:
            lines.append("无逐条收发数据；旧版报告只保留汇总统计。")
            continue
        for item in operation_details:
            status = {"success": "成功", "failed": "失败", "timeout": "超时", "pending": "未完成"}.get(str(item.get("status")), str(item.get("status") or "未知"))
            lines.extend([
                f"<details><summary>#{item.get('sequence', '-')} · {status} · RTT {_report_ms(item.get('rttMs'))}</summary>", "",
                f"- 发送时间：{item.get('sentAt') or '-'}", f"- 发送 Topic：`{item.get('sentTopic') or '-'}`",
                "```json", json.dumps(item.get("sentPayload"), ensure_ascii=False, indent=2), "```",
                f"- 返回时间：{item.get('replyAt') or '-'}", f"- 返回 Topic：`{item.get('replyTopic') or '-'}`",
                "```json", "未收到回复" if item.get("replyPayload") is None else json.dumps(item.get("replyPayload"), ensure_ascii=False, indent=2), "```",
            ])
            if item.get("failureReason"):
                lines.append(f"- 失败原因：{item.get('failureReason')}")
            lines.extend(["", "</details>", ""])
    return lines


def _threshold_sections(record: dict[str, Any]) -> tuple[str, list[str]]:
    evaluation = record.get("evaluation") or {}
    checks = evaluation.get("checks") or []
    if record.get("testType") in {"ble-multi", "wifi-multi"}:
        device_checks = []
        for child in record.get("records") or []:
            if not isinstance(child, dict):
                continue
            config = child.get("config") or {}
            device = config.get("deviceName") or config.get("deviceSn") or config.get("target") or "设备"
            for check in (child.get("evaluation") or {}).get("checks") or []:
                if not isinstance(check, dict):
                    continue
                device_check = dict(check)
                device_check["name"] = f"{device} · {check.get('name') or '判定阈值'}"
                device_checks.append(device_check)
        if device_checks:
            checks = device_checks
    is_ble = record.get("kind") == "ble-performance"
    if is_ble:
        # Validity gates still affect the verdict and JSON, not the threshold table.
        internal_checks = {"连接发射功率已验证", "脱机测试完整完成", "批次完整完成"}
        checks = [item for item in checks if str(item.get("name", "")).rsplit(" · ", 1)[-1] not in internal_checks]
    if not checks:
        return "<p>未配置判定阈值。</p>", ["未配置判定阈值。"]
    rows = "".join(
        f"<tr><td>{html.escape(str(item.get('name', '-')))}</td><td>{html.escape(_report_check_value(item, 'actual', is_ble))}</td><td>{html.escape(str(item.get('operator', '-')))}</td><td>{html.escape(_report_check_value(item, 'limit', is_ble))}</td><td class={'pass' if item.get('passed') else 'fail'}>{'通过' if item.get('passed') else '失败'}</td></tr>"
        for item in checks
    )
    html_section = f'<h2>阈值判定明细</h2><div class="table-wrap"><table><thead><tr><th>指标</th><th>实际</th><th>条件</th><th>阈值</th><th>结果</th></tr></thead><tbody>{rows}</tbody></table></div>'
    markdown = ["", "## 阈值判定明细", "", "| 指标 | 实际 | 条件 | 阈值 | 结果 |", "|---|---:|:---:|---:|:---:|"]
    markdown.extend(f"| {item.get('name', '-')} | {_report_check_value(item, 'actual', is_ble)} | {item.get('operator', '-')} | {_report_check_value(item, 'limit', is_ble)} | {'通过' if item.get('passed') else '失败'} |" for item in checks)
    return html_section, markdown


_TIMING_DETAIL_FIELDS = (
    ("扫描发现（s）", "scanMs"),
    ("建立连接（s）", "connectMs"),
    ("服务发现（s）", "serviceMs"),
    ("订阅通知（s）", "notifyMs"),
    ("认证（s）", "authMs"),
    ("连接准备总时长（s）", "totalMs"),
)

_CYCLE_DETAIL_FIELDS = (("连接准备总时长（s）", "totalMs"),)


def _ble_detail_fields(record: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    return _CYCLE_DETAIL_FIELDS if record.get("testType") == "cycle" else _TIMING_DETAIL_FIELDS


def _ble_timing_detail_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    fields = _ble_detail_fields(record)
    headers = ["轮次", *(label for label, _key in fields)]
    rows: list[list[str]] = []
    for event in record.get("events") or []:
        if not isinstance(event, dict) or event.get("type") != "sample":
            continue
        metrics = event.get("metrics") or {}
        rows.append([
            str(event.get("sample") or len(rows) + 1),
            *(_report_time_ms(metrics.get(key)) for _label, key in fields),
        ])
    return headers, rows


def _ble_timing_details_html(record: dict[str, Any]) -> str:
    headers, rows = _ble_timing_detail_rows(record)
    if not rows:
        return ""
    return _wifi_table_html("每轮详细数据", headers, rows)


def _ble_timing_details_markdown(record: dict[str, Any]) -> list[str]:
    headers, rows = _ble_timing_detail_rows(record)
    if not rows:
        return []
    lines = ["", "## 每轮详细数据", "", "| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _safe_report_record(record: dict[str, Any]) -> dict[str, Any]:
    clean = dict(record)
    clean.pop("status", None)
    clean.pop("rawOutput", None)
    config = dict(clean.get("config") or {})
    if "authKeyHex" in config:
        config["authKeyHex"] = "[REDACTED]"
    if isinstance(config.get("mqtt"), dict):
        mqtt_config = dict(config["mqtt"])
        if "password" in mqtt_config:
            mqtt_config["password"] = "[REDACTED]"
        config["mqtt"] = mqtt_config
    clean["config"] = config
    clean = _enrich_udp_record(clean)
    clean = _enrich_tcp_record(clean)
    # The pasted server log is only an input to parsing; keep reports summary-only.
    clean_config = dict(clean.get("config") or {})
    clean_config.pop("deviceOutput", None)
    if clean.get("testType") == "wifi-stability":
        clean_config.pop("mqttSummary", None)
    if clean.get("testType") == "mqtt-concurrency":
        clean_config.pop("mqttSummary", None)
        clean_summary = dict(clean.get("summary") or {})
        clean_mqtt_summary = dict(clean_summary.get("mqtt") or {})
        clean_mqtt_summary.pop("requests", None)
        clean_summary["mqtt"] = clean_mqtt_summary
        clean["summary"] = clean_summary
    clean["config"] = clean_config
    if clean.get("testType") in {"ble-multi", "wifi-multi"}:
        clean["records"] = [
            _safe_report_record(item)
            for item in clean.get("records") or []
            if isinstance(item, dict)
        ]
        clean.pop("events", None)
    elif clean.get("kind") == "ble-performance":
        clean["summary"] = summarize_ble_performance_events(
            str(clean.get("testType") or ""), clean.get("summary") or {}, clean.get("events") or []
        )
        if not clean.get("evaluation"):
            clean["evaluation"] = evaluate_ble_result(clean.get("testType", ""), clean["summary"], clean_config.get("thresholds"))
    if clean.get("kind") == "wifi-performance" and clean.get("testType") != "wifi-multi":
        clean["evaluation"] = evaluate_wifi_result(clean.get("testType", ""), clean.get("summary") or {}, clean_config.get("thresholds"))
    return clean


def _ble_multi_device_values(record: dict[str, Any]) -> list[str]:
    config = record.get("config") or {}
    summary = record.get("summary") or {}
    evaluation = record.get("evaluation") or {}
    sent = summary.get("commandSent", summary.get("querySent", summary.get("requested", summary.get("succeeded"))))
    succeeded = summary.get("commandSucceeded", summary.get("querySucceeded", summary.get("succeeded")))
    failed = summary.get("commandFailed", summary.get("queryFailed", summary.get("failed")))
    average_rtt = summary.get("averageRttMs")
    if average_rtt is None:
        average_rtt = (summary.get("metrics") or summary.get("averageMetrics") or {}).get("totalMs")
    minimum_rtt = None
    peak_rtt = summary.get("maxRttMs")
    timing_test = record.get("testType") in {"timing", "cycle"}
    if timing_test:
        totals = [
            _number((event.get("metrics") or {}).get("totalMs"))
            for event in record.get("events") or []
            if isinstance(event, dict) and event.get("type") == "sample"
        ]
        totals = [value for value in totals if value is not None]
        minimum_rtt = min(totals, default=None)
        peak_rtt = max(totals, default=None)
    latency = (
        f"{_report_scalar(minimum_rtt)} / {_report_scalar(average_rtt)} / {_report_scalar(peak_rtt)}"
        if timing_test else f"{_report_scalar(average_rtt)} / {_report_scalar(peak_rtt)}"
    )
    return [
        _report_scalar(config.get("deviceName") or config.get("target")),
        *([_report_scalar(config.get("port"))] if config.get("source") != "offline" else []),
        "通过" if evaluation.get("passed") and not record.get("error") else "失败",
        f"{_report_scalar(sent)} / {_report_scalar(succeeded)} / {_report_scalar(failed)}",
        latency,
        f"{_report_scalar(summary.get('rssiMin'))} / {_report_scalar(summary.get('rssiAverage'))} / {_report_scalar(summary.get('rssiMax'))}",
        _report_scalar(summary.get("disconnects", 0)),
        _report_scalar(record.get("error") or evaluation.get("message")),
    ]


def _ble_multi_timing_rows(record: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers: list[str] = []
    rows: list[list[str]] = []
    for child in record.get("records") or []:
        if not isinstance(child, dict) or child.get("testType") not in {"timing", "cycle"}:
            continue
        child_headers, child_rows = _ble_timing_detail_rows(child)
        config = child.get("config") or {}
        if not headers:
            headers = ["设备 SN", *(["串口"] if config.get("source") != "offline" else []), *child_headers]
        device = _report_scalar(config.get("deviceName") or config.get("target"))
        port = _report_scalar(config.get("port"))
        rows.extend([[device, *([port] if config.get("source") != "offline" else []), *row] for row in child_rows])
    return headers, rows


def _ble_multi_details_markdown(record: dict[str, Any]) -> list[str]:
    records = record.get("records") or []
    source_test_type = str((record.get("config") or {}).get("sourceTestType") or "")
    latency_header = "最低/平均/峰值连接时长（ms）" if source_test_type in {"timing", "cycle"} else "平均/峰值 RTT（ms）"
    headers = ["设备 SN", *(["串口"] if (record.get("config") or {}).get("source") != "offline" else []), "判定", "发送/成功/失败", latency_header, "接收 RSSI 最弱/平均/最强（dBm）", "断链", "说明"]
    lines = ["", "## 设备对比", "", "| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines.extend("| " + " | ".join(value.replace("\n", " / ") for value in _ble_multi_device_values(item)) + " |" for item in records)
    timing_headers, timing_rows = _ble_multi_timing_rows(record)
    if timing_rows:
        lines.extend(["", "## 每轮详细数据对比", "", "| " + " | ".join(timing_headers) + " |", "|" + "|".join("---" for _ in timing_headers) + "|"])
        lines.extend("| " + " | ".join(row) + " |" for row in timing_rows)
    for item in records:
        config = item.get("config") or {}
        lines.extend(["", f"### {config.get('deviceName') or config.get('target') or '设备'} 详细指标", "", "| 指标 | 数值 |", "|---|---:|"])
        lines.extend(f"| {name} | {value if value is not None else '-'} |" for name, value in _rows(item.get("summary") or {}, item.get("testType", "")))
    return lines


def _ble_multi_details_html(record: dict[str, Any]) -> str:
    records = record.get("records") or []
    source_test_type = str((record.get("config") or {}).get("sourceTestType") or "")
    latency_header = "最低/平均/峰值连接时长（ms）" if source_test_type in {"timing", "cycle"} else "平均/峰值 RTT（ms）"
    headers = ["设备 SN", *(["串口"] if (record.get("config") or {}).get("source") != "offline" else []), "判定", "发送/成功/失败", latency_header, "接收 RSSI 最弱/平均/最强（dBm）", "断链", "说明"]
    head = "".join(f"<th>{html.escape(value)}</th>" for value in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in _ble_multi_device_values(item)) + "</tr>"
        for item in records
    )
    details = []
    for item in records:
        config = item.get("config") or {}
        rows = "".join(
            f"<tr><td>{html.escape(str(name))}</td><td>{html.escape(str(value if value is not None else '-'))}</td></tr>"
            for name, value in _rows(item.get("summary") or {}, item.get("testType", ""))
        )
        label = config.get("deviceName") or config.get("target") or "设备"
        details.append(f'<details class="report-details"><summary>{html.escape(str(label))} 详细指标</summary><div class="table-wrap"><table><thead><tr><th>指标</th><th>数值</th></tr></thead><tbody>{rows}</tbody></table></div></details>')
    timing_headers, timing_rows = _ble_multi_timing_rows(record)
    timing_details = _wifi_table_html("每轮详细数据对比", timing_headers, timing_rows) if timing_rows else ""
    return f'<h2>设备对比</h2><div class="table-wrap"><table class="report-table--wide"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{timing_details}' + "".join(details)


def _wifi_multi_device_values(record: dict[str, Any]) -> list[str]:
    config = record.get("config") or {}
    summary = record.get("summary") or {}
    evaluation = record.get("evaluation") or {}
    test_type = str(record.get("testType") or "")
    primary = "-"
    if test_type == "ping":
        primary = f"平均 { _report_scalar(summary.get('averageMs')) } ms / 丢包 { _report_scalar(summary.get('lossPercent')) }%"
    elif test_type in {"tcp", "stress", "mqtt-blocking"}:
        primary = f"吞吐 { _report_scalar(summary.get('throughputMbps')) } Mbps"
    elif test_type == "udp":
        primary = f"吞吐 { _report_scalar(summary.get('throughputMbps')) } Mbps / 丢包 { _report_scalar(summary.get('lossPercent')) }%"
    elif test_type in {"mqtt-concurrency", "wifi-stability"}:
        mqtt = summary.get("mqtt") or {}
        primary = f"成功 { _report_scalar(mqtt.get('received')) } / 超时 { _report_scalar(mqtt.get('timedOut')) }"
    return [
        _report_scalar(config.get("deviceSn")),
        _report_scalar(config.get("host")),
        "通过" if evaluation.get("passed") and not record.get("error") else "失败",
        primary,
        _report_scalar(record.get("elapsedSeconds")),
        _report_scalar(record.get("error") or evaluation.get("message")),
    ]


def _wifi_multi_details_markdown(record: dict[str, Any]) -> list[str]:
    headers = ["设备 SN / UUID", "目标 IP", "判定", "关键指标", "耗时（s）", "说明"]
    rows = [_wifi_multi_device_values(item) for item in record.get("records") or []]
    lines = ["", "## 设备对比", "", "| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines.extend("| " + " | ".join(value.replace("\n", " / ") for value in row) + " |" for row in rows)
    lines.extend(["", "> 同时测试多台可能会影响性能。多设备模式未绑定每台锁的独立 BLE 会话，因此未采集锁端 WiFi RSSI。"])
    return lines


def _wifi_multi_details_html(record: dict[str, Any]) -> str:
    headers = ["设备 SN / UUID", "目标 IP", "判定", "关键指标", "耗时（s）", "说明"]
    head = "".join(f"<th>{html.escape(value)}</th>" for value in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in _wifi_multi_device_values(item)) + "</tr>"
        for item in record.get("records") or []
    )
    note = '<p class="report-note">同时测试多台可能会影响性能。多设备模式未绑定每台锁的独立 BLE 会话，因此未采集锁端 WiFi RSSI。</p>'
    return f'<h2>设备对比</h2>{note}<div class="table-wrap"><table class="report-table--wide"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


_safe_record = _safe_report_record


def _ble_failure_reason_text(item: dict[str, Any]) -> str:
    reasons = item.get("failureReasons") or []
    return "；".join(
        "BLE 错误 {} × {}".format(reason.get("code", "-"), reason.get("count", 0))
        for reason in reasons
    ) or "-"


def _ble_stress_details_markdown(record: dict[str, Any]) -> list[str]:
    events = record.get("events") or []
    instruction_stats = (record.get("summary") or {}).get("instructionStats") or []
    lines: list[str] = []
    if instruction_stats:
        lines.extend(["", "## 指令统计", "", "| 指令 | 标识 | 发送 | 成功 | 失败 | 失败原因 | 失败率(%) | 平均 RTT(ms) | 峰值 RTT(ms) |", "|---|---|---:|---:|---:|---|---:|---:|---:|"])
        lines.extend(
            f"| {item.get('name', '-')} | {item.get('operation', '-')} | {item.get('sent', 0)} | {item.get('succeeded', 0)} | {item.get('failed', 0)} | {_ble_failure_reason_text(item)} | {_report_number(item.get('failureRate'))} | {_report_number(item.get('averageRttMs'))} | {_report_number(item.get('maxRttMs'))} |"
            for item in instruction_stats
        )
    reasons = (record.get("summary") or {}).get("disconnectReasons") or []
    if reasons:
        lines.extend(["", "## 断链原因", "", "| 原始码 | 分类 |", "|---:|---|"])
        lines.extend(f"| {item.get('code', '-')} | {item.get('category', 'unknown')} |" for item in reasons)
    groups = [event for event in events if event.get("type") == "sweep-result"]
    if groups:
        lines.extend(["", "## BLE 链路参数组合对比", "", "| 组 | 请求 MTU | 实际 MTU | 请求/实际连接间隔(ms) | 成功 | 失败 | 峰值 RTT(ms) |", "|---:|---:|---:|---:|---:|---:|---:|"])
        for event in groups:
            result = event.get("summary") or {}
            lines.append(f"| {event.get('group', '-')} | {event.get('requestedMtu', '-')} | {event.get('actualMtu', '-')} | {event.get('requestedConnectionIntervalMs', '-')} / {event.get('actualConnectionIntervalMs', '-')} | {result.get('querySucceeded', '-')} | {result.get('queryFailed', '-')} | {_report_number(result.get('maxRttMs'))} |")
    return lines


def _compact_json(value: Any) -> str:
    return "-" if value is None else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _mqtt_concurrency_tables(stages: list[dict[str, Any]]) -> tuple[tuple[list[str], list[list[Any]]], tuple[list[str], list[list[Any]]], tuple[list[str], list[list[Any]]]]:
    result_headers = ["并发", "完成轮次", "请求", "成功", "超时", "TPS", "丢包率(%)"]
    result_rows = [[
        stage.get("concurrency"), stage.get("roundsCompleted"), stage.get("totalRequests"),
        stage.get("succeeded"), stage.get("timedOut"), stage.get("tps"), stage.get("lossPercent"),
    ] for stage in stages]
    quality_headers = ["并发", "串包", "重复回复", "异常回复", "RTT（平均 / P95 / 最大）"]
    quality_rows = [[
        stage.get("concurrency"), stage.get("crossedReplies", 0), stage.get("duplicateReplies", 0), stage.get("abnormalReplies", 0),
        f"平均 {_report_time_ms(stage.get('averageRttMs'))}\nP95 {_report_time_ms(stage.get('p95RttMs'))}\n最大 {_report_time_ms(stage.get('maxRttMs'))}",
    ] for stage in stages]
    trace_headers = ["并发", "平台→Broker T1-T0（ms）", "Broker 下行转发 T2-T1（ms）", "Broker→锁→处理→Broker T3-T2（ms）", "Broker 上行转发 T4-T3（ms）", "全链路 T4-T0（ms）"]
    trace_rows = [[
        stage.get("concurrency"),
        _trace_stat_lines((stage.get("brokerTrace") or {}).get("platformToBroker")),
        _trace_stat_lines((stage.get("brokerTrace") or {}).get("brokerDownstream")),
        _trace_stat_lines((stage.get("brokerTrace") or {}).get("lockAndNetwork")),
        _trace_stat_lines((stage.get("brokerTrace") or {}).get("brokerUpstream")),
        _trace_stat_lines((stage.get("brokerTrace") or {}).get("endToEnd")),
    ] for stage in stages]
    return (result_headers, result_rows), (quality_headers, quality_rows), (trace_headers, trace_rows)


def _ble_round_rows(stages):
    labels = {"completed": "完成", "failed": "失败", "stopped": "已停止", "cancelled": "已取消"}
    return [[stage.get("concurrency"), round_result.get("attempt"), client.get("port"),
             labels.get(client.get("status"), client.get("status")),
             _report_number((client.get("connectionMetrics") or {}).get("totalMs")),
             f"{client.get('querySent', int(client.get('querySucceeded') or 0) + int(client.get('queryFailed') or 0))} / {client.get('querySucceeded', 0)} / {client.get('queryFailed', 0)}",
             f"{_report_number(client.get('minRttMs'))} / {_report_number(client.get('averageRttMs'))} / {_report_number(client.get('p95RttMs'))} / {_report_number(client.get('maxRttMs'))}",
             f"{client.get('businessSent', int(client.get('businessSucceeded') or 0) + int(client.get('businessFailed') or 0))} / {client.get('businessSucceeded', 0)} / {client.get('businessFailed', 0)}",
             f"{_report_number(client.get('businessMinRttMs'))} / {_report_number(client.get('businessAverageRttMs'))} / {_report_number(client.get('businessP95RttMs'))} / {_report_number(client.get('businessMaxRttMs'))}",
             f"{client.get('disconnects', 0)} / {client.get('reconnects', 0)}", client.get("error") or "—"]
            for stage in stages for round_result in stage.get("rounds", []) for client in round_result.get("clients", [])]


def _concurrency_details_markdown(record: dict[str, Any]) -> list[str]:
    summary = record.get("summary") or {}
    stages = ((summary.get("mqtt") or {}).get("stages") if record.get("testType") == "mqtt-concurrency" else summary.get("stages")) or []
    if not stages: return []
    if record.get("testType") == "mqtt-concurrency":
        (result_headers, result_rows), (quality_headers, quality_rows), (trace_headers, trace_rows) = _mqtt_concurrency_tables(stages)
        lines = ["", "## 阶梯结果对比", "", "| " + " | ".join(result_headers) + " |", "|" + "|".join("---" for _ in result_headers) + "|"]
        lines.extend("| " + " | ".join(str(value).replace("\n", "<br>") for value in row) + " |" for row in result_rows)
        lines.extend(["", "## 阶梯回复质量", "", "| " + " | ".join(quality_headers) + " |", "|" + "|".join("---" for _ in quality_headers) + "|"])
        lines.extend("| " + " | ".join(str(value).replace("\n", "<br>") for value in row) + " |" for row in quality_rows)
        lines.extend(["", "## 阶梯链路耗时", "", "| " + " | ".join(trace_headers) + " |", "|" + "|".join("---" for _ in trace_headers) + "|"])
        lines.extend("| " + " | ".join(str(value).replace("\n", "<br>") for value in row) + " |" for row in trace_rows)
        lines.extend(["", "> 链路顺序：平台→Broker→锁→锁端处理→Broker→平台。T3-T2 是 Broker→锁、锁端处理、锁→Broker 三段的合计；T2-T1 与 T4-T3 只表示 Broker 内部转发耗时。"])
        return lines
    else:
        headers = ["BLE 客户端数", "客户端成功/失败/自动停止", "心跳响应成功/失败（次）", "丢包率(%)", "RSSI 最弱/平均/最强(dBm)"]
        rows = [[stage.get("concurrency"), f"{stage.get('clientsSucceeded', 0)} / {stage.get('clientsFailed', 0)} / {stage.get('clientsStopped', 0)}", f"{stage.get('querySucceeded', 0)} / {stage.get('queryFailed', 0)}", stage.get("lossPercent"), f"{stage.get('rssiMin', '-')} / {stage.get('rssiAverage', '-')} / {stage.get('rssiMax', '-')}" ] for stage in stages]
    if record.get("testType") == "ble-concurrency" and _ble_round_rows(stages):
        headers = ["并发数", "轮次", "串口", "客户端结果", "连接准备总时长（ms）", "心跳发送/成功/失败（次）", "心跳 RTT 最短/平均/P95/最长（ms）", "业务发送/成功/失败（次）", "业务 RTT 最短/平均/P95/最长（ms）", "断线/重连", "原因"]
        rows = _ble_round_rows(stages)
    lines = ["", "## 并发结果", "", "| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines.extend("| " + " | ".join(str(value) for value in row) + " |" for row in rows)
    return lines


def _concurrency_details_html(record: dict[str, Any]) -> str:
    summary = record.get("summary") or {}
    stages = ((summary.get("mqtt") or {}).get("stages") if record.get("testType") == "mqtt-concurrency" else summary.get("stages")) or []
    if not stages: return ""
    if record.get("testType") == "mqtt-concurrency":
        (result_headers, result_rows), (quality_headers, quality_rows), (trace_headers, trace_rows) = _mqtt_concurrency_tables(stages)
        return (
            _wifi_table_html("阶梯结果对比", result_headers, [[str(value) for value in row] for row in result_rows])
            + _wifi_table_html("阶梯回复质量", quality_headers, [[str(value) for value in row] for row in quality_rows])
            + _wifi_table_html("阶梯链路耗时", trace_headers, [[str(value) for value in row] for row in trace_rows])
            + "<p class=\"metric-note\">链路顺序：平台→Broker→锁→锁端处理→Broker→平台。T3-T2 是 Broker→锁、锁端处理、锁→Broker 三段的合计；T2-T1 与 T4-T3 只表示 Broker 内部转发耗时。</p>"
        )
    else:
        headers = ["BLE 客户端数", "客户端成功/失败/自动停止", "心跳响应成功/失败（次）", "丢包率(%)", "RSSI 最弱/平均/最强(dBm)"]
        rows = [[stage.get("concurrency"), f"{stage.get('clientsSucceeded', 0)} / {stage.get('clientsFailed', 0)} / {stage.get('clientsStopped', 0)}", f"{stage.get('querySucceeded', 0)} / {stage.get('queryFailed', 0)}", stage.get("lossPercent"), f"{stage.get('rssiMin', '-')} / {stage.get('rssiAverage', '-')} / {stage.get('rssiMax', '-')}" ] for stage in stages]
    if record.get("testType") == "ble-concurrency" and _ble_round_rows(stages):
        headers = ["并发数", "轮次", "串口", "客户端结果", "连接准备总时长（ms）", "心跳发送/成功/失败（次）", "心跳 RTT 最短/平均/P95/最长（ms）", "业务发送/成功/失败（次）", "业务 RTT 最短/平均/P95/最长（ms）", "断线/重连", "原因"]
        rows = _ble_round_rows(stages)
    return _wifi_table_html("并发结果", headers, [[str(value) for value in row] for row in rows])


def _broker_trace(record: dict[str, Any]) -> dict[str, Any]:
    summary = record.get("summary") or {}
    mqtt = summary.get("mqtt") or {}
    return mqtt.get("brokerTrace") or {}


def _trace_stat_text(stat: dict[str, Any] | None) -> str:
    stat = stat or {}
    if not stat.get("count"):
        return "-"
    return f"{stat.get('averageMs')} / {stat.get('p95Ms')} / {stat.get('maxMs')}"


def _trace_stat_lines(stat: dict[str, Any] | None) -> str:
    stat = stat or {}
    if not stat.get("count"):
        return "-"
    return f"平均 {stat.get('averageMs')}\nP95 {stat.get('p95Ms')}\n最大 {stat.get('maxMs')}"


def _broker_trace_markdown(record: dict[str, Any]) -> list[str]:
    trace = _broker_trace(record)
    if not trace.get("available"):
        return ["", "## 内嵌 Broker 链路耗时", "", f"未采集：{trace.get('reason') or '无可关联的内嵌 Broker 追踪数据'}"]
    metrics = [
        ("平台→Broker T1-T0", trace.get("platformToBroker")),
        ("Broker 下行转发 T2-T1", trace.get("brokerDownstream")),
        ("Broker→锁→锁端处理→Broker T3-T2", trace.get("lockAndNetwork")),
        ("Broker 上行转发 T4-T3", trace.get("brokerUpstream")),
        ("Broker 内部全程 T4-T1", trace.get("brokerObservedRtt")),
        ("全链路 T4-T0", trace.get("endToEnd")),
    ]
    lines = ["", "## 内嵌 Broker 链路耗时", "", f"完整链路：{trace.get('completeLinks', 0)} / {trace.get('requests', 0)}；缺失阶段：{trace.get('missingStages', 0)}", "", "| 阶段 | 样本 | 平均(ms) | P95(ms) | 最大(ms) |", "|---|---:|---:|---:|---:|"]
    lines.extend(f"| {name} | {(stat or {}).get('count', 0)} | {(stat or {}).get('averageMs', '-')} | {(stat or {}).get('p95Ms', '-')} | {(stat or {}).get('maxMs', '-')} |" for name, stat in metrics)
    lines.extend(["", "> 链路顺序：平台→Broker→锁→锁端处理→Broker→平台。T3-T2 是 Broker→锁、锁端处理、锁→Broker 三段的合计；T2-T1 与 T4-T3 只表示 Broker 内部转发耗时。锁端没有时间戳，无法继续拆分。"])
    return lines


def _broker_trace_html(record: dict[str, Any]) -> str:
    trace = _broker_trace(record)
    if not trace.get("available"):
        return f"<h2>内嵌 Broker 链路耗时</h2><p>未采集：{html.escape(str(trace.get('reason') or '无可关联的内嵌 Broker 追踪数据'))}</p>"
    metrics = [
        ("平台→Broker T1-T0", trace.get("platformToBroker")),
        ("Broker 下行转发 T2-T1", trace.get("brokerDownstream")),
        ("Broker→锁→锁端处理→Broker T3-T2", trace.get("lockAndNetwork")),
        ("Broker 上行转发 T4-T3", trace.get("brokerUpstream")),
        ("Broker 内部全程 T4-T1", trace.get("brokerObservedRtt")),
        ("全链路 T4-T0", trace.get("endToEnd")),
    ]
    rows = [[name, str((stat or {}).get("count", 0)), str((stat or {}).get("averageMs", "-")), str((stat or {}).get("p95Ms", "-")), str((stat or {}).get("maxMs", "-"))] for name, stat in metrics]
    return f"<h2>内嵌 Broker 链路耗时</h2><p>完整链路：{trace.get('completeLinks', 0)} / {trace.get('requests', 0)}；缺失阶段：{trace.get('missingStages', 0)}</p>" + _wifi_table_html("链路阶段统计", ["阶段", "样本", "平均(ms)", "P95(ms)", "最大(ms)"], rows) + "<p class=\"metric-note\">链路顺序：平台→Broker→锁→锁端处理→Broker→平台。T3-T2 是 Broker→锁、锁端处理、锁→Broker 三段的合计；T2-T1 与 T4-T3 只表示 Broker 内部转发耗时。锁端没有时间戳，无法继续拆分。</p>"


def _ble_stress_details_html(record: dict[str, Any]) -> str:
    events = record.get("events") or []
    instruction_stats = (record.get("summary") or {}).get("instructionStats") or []
    instruction_rows = [[
        item.get("name", "-"), item.get("operation", "-"), item.get("sent", 0), item.get("succeeded", 0),
        item.get("failed", 0), _ble_failure_reason_text(item), _report_number(item.get("failureRate")), _report_number(item.get("averageRttMs")),
        _report_number(item.get("maxRttMs")),
    ] for item in instruction_stats]
    section = _wifi_table_html("指令统计", ["指令", "标识", "发送", "成功", "失败", "失败原因", "失败率(%)", "平均 RTT(ms)", "峰值 RTT(ms)"], instruction_rows) if instruction_rows else ""
    reasons = (record.get("summary") or {}).get("disconnectReasons") or []
    if reasons:
        reason_rows = "".join(f"<tr><td>{html.escape(str(item.get('code', '-')))}</td><td>{html.escape(str(item.get('category', 'unknown')))}</td></tr>" for item in reasons)
        section += f"<h2>断链原因</h2><div class=\"table-wrap\"><table><thead><tr><th>原始码</th><th>分类</th></tr></thead><tbody>{reason_rows}</tbody></table></div>"
    groups = [event for event in events if event.get("type") == "sweep-result"]
    if groups:
        group_rows = "".join(f"<tr><td>{event.get('group', '-')}</td><td>{event.get('requestedMtu', '-')}</td><td>{event.get('actualMtu', '-')}</td><td>{event.get('requestedConnectionIntervalMs', '-')} / {event.get('actualConnectionIntervalMs', '-')}</td><td>{(event.get('summary') or {}).get('querySucceeded', '-')}</td><td>{(event.get('summary') or {}).get('queryFailed', '-')}</td><td>{_report_number((event.get('summary') or {}).get('maxRttMs'))}</td></tr>" for event in groups)
        section += f"<h2>BLE 链路参数组合对比</h2><div class=\"table-wrap\"><table><thead><tr><th>组</th><th>请求 MTU</th><th>实际 MTU</th><th>请求/实际连接间隔(ms)</th><th>成功</th><th>失败</th><th>峰值 RTT(ms)</th></tr></thead><tbody>{group_rows}</tbody></table></div>"
    return section


def _markdown(payload: dict[str, Any]) -> str:
    record = payload["record"]
    if record.get("kind") == "wifi-performance-suite":
        lines = ["# WiFi 性能综合测试报告", "", f"生成时间：{payload['generatedAt']}", "测试类型：WiFi Ping / TCP / UDP 综合测试", f"测试场景：{(record.get('config') or {}).get('scenario') or '-'}", ""]
        for item in record.get("records") or []:
            test_type = _REPORT_TEST_TYPES.get(item.get("testType"), str(item.get("testType") or "-"))
            lines.extend([f"## {test_type}", f"测试场景：{(item.get('config') or {}).get('scenario') or '-'}", ""])
            condition_headers, condition_rows = _wifi_precondition_rows(item)
            if condition_rows:
                lines.extend(["### 前置测试条件", ""])
                lines.extend(_precondition_groups_markdown(condition_headers, condition_rows, heading_level=4))
                lines.append("")
            lines.extend([f"执行指令：{'；'.join(_wifi_command_lines(item)) or '-'}", ""])
            headers, rows = (_wifi_ping_rows(item) if item.get("testType") == "ping" else _wifi_tcp_rows(item) if item.get("testType") in {"tcp", "stress"} else _wifi_udp_rows(item))
            lines.extend(_metric_grid_markdown(headers, rows))
            if item.get("testType") in {"tcp", "stress"}:
                detail_headers, detail_rows = _wifi_tcp_connection_rows(item)
                if detail_rows:
                    lines.extend(["", "### 各 TCP 连接明细", "", "| " + " | ".join(detail_headers) + " |", "|" + "|".join("---" for _ in detail_headers) + "|"])
                    lines.extend("| " + " | ".join(value.replace("\n", " / ") for value in row) + " |" for row in detail_rows)
            lines.append("")
        return "\n".join(lines) + "\n"
    record = _safe_report_record(record)
    config, summary, evaluation = record.get("config") or {}, record.get("summary") or {}, record.get("evaluation") or {}
    title = _performance_report_title(record)
    test_type_key = str(record.get("testType") or "")
    test_type = _report_test_type_name(record)
    lines = [f"# {title}", "", f"生成时间：{payload['generatedAt']}", f"测试类型：{test_type}", f"测试场景：{config.get('scenario') or '-'}"]
    if record.get("kind") == "wifi-performance":
        condition_headers, condition_rows = _wifi_precondition_rows(record)
        if condition_rows:
            lines.extend(["", "## 前置测试条件", ""])
            lines.extend(_precondition_groups_markdown(condition_headers, condition_rows, heading_level=3))
        lines.extend(["", f"执行指令：{'；'.join(_wifi_command_lines(record)) or '-'}"])
        if record.get("testType") in {"ping", "tcp", "udp", "stress", "mqtt-blocking", "wifi-stability"}:
            lines.extend(["", "## 统计信息"])
            headers, rows = (_wifi_ping_rows(record) if record.get("testType") == "ping" else _wifi_tcp_rows(record) if record.get("testType") in {"tcp", "stress", "mqtt-blocking"} else _wifi_udp_rows(record) if record.get("testType") == "udp" else _wifi_stability_rows(record))
            lines.extend(_metric_grid_markdown(headers, rows))
            if record.get("testType") == "wifi-stability":
                lines.extend(_wifi_stability_business_markdown(record))
            if record.get("testType") in {"tcp", "stress", "mqtt-blocking"}:
                detail_headers, detail_rows = _wifi_tcp_connection_rows(record)
                if detail_rows:
                    lines.extend(["", "## 各 TCP 连接明细", "", "| " + " | ".join(detail_headers) + " |", "|" + "|".join("---" for _ in detail_headers) + "|"])
                    lines.extend("| " + " | ".join(value.replace("\n", " / ") for value in row) + " |" for row in detail_rows)
            if record.get("testType") == "mqtt-blocking":
                ping_record = {"config": {"size": config.get("pingSize")}, "summary": summary.get("ping") or {}}
                ping_headers, ping_rows = _wifi_ping_rows(ping_record)
                lines.extend(["", "## 并行 Ping 数据", ""])
                lines.extend(_metric_grid_markdown(ping_headers, ping_rows))
                lines.extend(["", "## MQTT 业务回复数据", ""])
                result_headers, result_rows = _mqtt_blocking_result_rows(record)
                lines.extend(_metric_grid_markdown(result_headers, result_rows))
            if "wifiRssi" in summary:
                rssi = summary.get("wifiRssi") or {}
                lines.extend(["", "## 锁端 WiFi RSSI（BLE 扫描）", ""])
                lines.extend(_metric_grid_markdown(
                    ["采集状态", "采集间隔（秒）", "有效样本数", "最小（dBm）", "平均（dBm）", "最大（dBm）"],
                    [[
                        "已采集" if rssi.get("available") else f"未采集：{rssi.get('error') or '未知错误'}",
                        _report_scalar(rssi.get("intervalSeconds")),
                        _report_scalar(rssi.get("samples")),
                        _report_scalar(rssi.get("rssiDbmMin")),
                        _report_scalar(rssi.get("rssiDbmAverage")),
                        _report_scalar(rssi.get("rssiDbmMax")),
                    ]],
                ))
    if record.get("kind") == "ble-performance":
        condition_headers, condition_rows = _ble_precondition_rows(record)
        if condition_rows:
            lines.extend(["", "## 前置测试条件", ""])
            lines.extend(_precondition_groups_markdown(condition_headers, condition_rows, heading_level=3))
    if not (record.get("kind") == "wifi-performance" and record.get("testType") in {"ping", "tcp", "udp", "stress", "mqtt-blocking", "wifi-stability"}):
        lines.extend(["", "## 统计信息", "", "| 指标 | 数值 | 指标 | 数值 |", "|---|---:|---|---:|"])
        lines.extend("| " + " | ".join(str(item if item is not None else "-") for item in row) + " |" for row in _rows(summary, record.get("testType", "")))
    if record.get("kind") == "ble-performance" and record.get("testType") in {"timing", "cycle"}:
        lines.extend(_ble_timing_details_markdown(record))
    if record.get("kind") == "ble-performance" and record.get("testType") in {"stress", "parametersweep", "ble-concurrency"}:
        lines.extend(_ble_stress_details_markdown(record))
    if record.get("kind") == "ble-performance" and record.get("testType") == "ble-multi":
        lines.extend(_ble_multi_details_markdown(record))
    if record.get("kind") == "wifi-performance" and record.get("testType") == "wifi-multi":
        lines.extend(_wifi_multi_details_markdown(record))
    if record.get("testType") in {"mqtt-concurrency", "ble-concurrency"}:
        lines.extend(_concurrency_details_markdown(record))
    if record.get("testType") in {"mqtt-blocking", "mqtt-concurrency"}:
        lines.extend(_broker_trace_markdown(record))
    _threshold_html, threshold_markdown = _threshold_sections(record)
    lines.extend(threshold_markdown)
    lines.extend(["", f"判定：{evaluation.get('message', '失败')}"])
    return "\n".join(lines) + "\n"


def _html(payload: dict[str, Any]) -> str:
    record = payload["record"]
    suite = record.get("kind") == "wifi-performance-suite"
    if suite:
        title = _performance_report_title(record)
        scenario = str((record.get("config") or {}).get("scenario") or "-")
        sections = _wifi_sections_html([_safe_report_record(item) for item in record.get("records") or []])
        verdict = "已生成"
        test_type = "WiFi Ping / TCP / UDP 综合测试"
    else:
        record = _safe_report_record(record)
        config, summary, evaluation = record.get("config") or {}, record.get("summary") or {}, record.get("evaluation") or {}
        title = _performance_report_title(record)
        scenario = str(config.get("scenario") or "-")
        test_type_key = str(record.get("testType") or "")
        test_type = _report_test_type_name(record)
        if record.get("kind") == "wifi-performance" and record.get("testType") in {"ping", "tcp", "udp", "stress", "mqtt-blocking", "wifi-stability"}:
            sections = _wifi_sections_html([record])
        else:
            rows = "".join(f"<tr><td>{html.escape(str(a))}</td><td>{html.escape(str(b if b is not None else '-'))}</td></tr>" for a, b in _rows(summary, record.get("testType", "")))
            if record.get("kind") == "wifi-performance":
                condition_headers, condition_rows = _wifi_precondition_rows(record)
            elif record.get("kind") == "ble-performance":
                condition_headers, condition_rows = _ble_precondition_rows(record)
            else:
                condition_headers, condition_rows = [], []
            sections = _precondition_groups_html("前置测试条件", condition_headers, condition_rows) if condition_rows else ""
            sections += f'<h2>统计信息</h2><div class="table-wrap"><table><thead><tr><th>指标</th><th>数值</th></tr></thead><tbody>{rows}</tbody></table></div>'
            if record.get("testType") in {"timing", "cycle"}:
                sections += _ble_timing_details_html(record)
            if record.get("testType") in {"stress", "parametersweep", "ble-concurrency"}:
                sections += _ble_stress_details_html(record)
            if record.get("testType") == "ble-multi":
                sections += _ble_multi_details_html(record)
            if record.get("testType") == "wifi-multi":
                sections += _wifi_multi_details_html(record)
            if record.get("testType") in {"mqtt-concurrency", "ble-concurrency"}:
                sections += _concurrency_details_html(record)
            if record.get("testType") in {"mqtt-blocking", "mqtt-concurrency"}:
                sections += _broker_trace_html(record)
        threshold_html, _threshold_markdown = _threshold_sections(record)
        sections += threshold_html
        verdict = str(evaluation.get("message", "失败"))
    verdict_class = "pass" if verdict in {"通过", "已生成"} else "fail"
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)}</title><style>
body{{max-width:1200px;margin:32px auto;padding:0 24px;font-family:Segoe UI,Microsoft YaHei,sans-serif;color:#182230;background:#fff}}
h1,h2{{color:#1f6fb2}}h1{{font-size:28px;margin:0 0 24px}}h2{{font-size:20px;margin:32px 0 14px}}p{{line-height:1.6}}
code{{display:block;margin-top:6px;padding:9px 12px;border:1px solid #dbe3ec;border-radius:7px;background:#f7f9fc;white-space:pre-wrap;word-break:break-word;font-size:13px;color:#40546a}}
.report-command{{margin:18px 0 6px}}
.metric-grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:12px 0 28px}}
.metric-grid--four{{grid-template-columns:repeat(4,minmax(0,1fr))}}
.precondition-group{{margin:10px 0 24px}}
.precondition-group h3{{margin:12px 0 8px;color:#365772;font-size:16px}}
.precondition-group .metric-grid{{margin:8px 0 0}}
.metric-card{{min-width:0;padding:14px 16px;border:1px solid #dbe3ec;border-radius:9px;background:#f8fafc}}
.metric-label{{margin-bottom:7px;color:#607086;font-size:13px;line-height:1.4}}
.metric-value{{color:#142033;font-size:17px;font-weight:650;line-height:1.45;word-break:break-word}}
.report-details{{margin:8px 0 28px;padding:10px 14px;border:1px solid #dbe3ec;border-radius:8px;background:#fafbfd;color:#40546a}}
.report-details summary{{cursor:pointer;font-weight:650;color:#365772}}
.report-details pre{{margin:12px 0 2px;white-space:pre-wrap;line-height:1.55;font-family:Consolas,Microsoft YaHei,sans-serif;font-size:13px}}
.business-group{{margin:10px 0;border:1px solid #d6dee8;border-radius:9px;background:#fff}}
.business-group>summary{{padding:13px 15px;cursor:pointer;font-weight:700;color:#29465f;background:#f5f8fb;border-radius:9px}}
.business-group[open]>summary{{border-bottom:1px solid #d6dee8;border-radius:9px 9px 0 0}}
.business-entry{{margin:14px;padding:14px;border:1px solid #e0e6ed;border-radius:8px;background:#fbfcfd}}
.business-entry h4{{margin:0 0 10px;color:#243247;font-size:15px}}.business-entry h5{{margin:0 0 8px;color:#1f6fb2;font-size:14px}}
.business-entry p{{margin:5px 0;font-size:13px}}.business-entry code{{display:inline;padding:2px 5px;margin:0;font-size:12px}}
.business-entry pre{{margin:8px 0 0;padding:10px;border:1px solid #e1e7ee;border-radius:6px;background:#fff;white-space:pre-wrap;word-break:break-word;font:12px/1.5 Consolas,monospace}}
.exchange-grid{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.business-failure{{color:#c62828;font-weight:700}}.empty-detail{{padding:4px 15px 14px;color:#607086}}
.table-wrap{{overflow-x:auto;margin:12px 0 28px;border:1px solid #d6dee8;border-radius:9px}}
table{{width:100%;min-width:640px;border-collapse:separate;border-spacing:0;margin:0;font-size:14px}}
.report-table--wide{{min-width:980px}}
th,td{{padding:11px 12px;text-align:center;vertical-align:middle;white-space:pre-line;border-right:1px solid #d6dee8;border-bottom:1px solid #d6dee8}}
th:last-child,td:last-child{{border-right:0}}tbody tr:last-child td{{border-bottom:0}}th{{background:#f1f5f9;font-weight:700;white-space:normal;color:#243247}}tbody tr:nth-child(even) td{{background:#fafbfd}}
.metric-note{{margin:-12px 0 28px;padding:10px 14px;border-left:4px solid #1f6fb2;background:#f5f9fd;color:#40546a}}
.pass{{color:#16803c;font-weight:700}}.fail{{color:#c62828;font-weight:700}}
@media(max-width:760px){{body{{margin:16px auto;padding:0 12px}}h1{{font-size:23px}}h2{{font-size:18px}}.metric-grid,.metric-grid--four,.exchange-grid{{grid-template-columns:1fr 1fr;gap:8px}}.metric-card{{padding:11px 12px}}.metric-value{{font-size:15px}}th,td{{padding:8px 7px;font-size:12px}}}}
@media(max-width:440px){{.metric-grid,.metric-grid--four,.exchange-grid{{grid-template-columns:1fr}}}}
@media print{{body{{max-width:none;margin:0;padding:0 10mm}}.metric-grid{{grid-template-columns:repeat(3,1fr);gap:6px}}.metric-card{{break-inside:avoid;padding:9px 10px}}.metric-value{{font-size:13px}}.table-wrap{{overflow:visible}}table,.report-table--wide{{min-width:0;font-size:9px}}th,td{{padding:5px 4px}}}}
</style></head><body><h1>{html.escape(title)}</h1><p>生成时间：{html.escape(payload['generatedAt'])}</p><p><strong>测试类型：</strong>{html.escape(test_type)}</p><p><strong>测试场景：</strong>{html.escape(scenario)}</p>{sections}<h2>判定：<span class="{verdict_class}">{html.escape(verdict)}</span></h2></body></html>'''


def save_performance_report(body: dict[str, Any]) -> dict[str, Any]:
    record = body.get("record")
    if not isinstance(record, dict) or record.get("kind") not in {"wifi-performance", "wifi-performance-suite", "ble-performance"}:
        raise protocol.ProtocolError("性能报告记录格式错误")
    if record.get("kind") == "wifi-performance-suite":
        records = record.get("records") or []
        if not {str(item.get("testType")) for item in records}.issuperset({"ping", "tcp", "udp"}):
            raise protocol.ProtocolError("WiFi总报告必须包含Ping、TCP和UDP测试结果")
        if any(not str((item.get("config") or {}).get("scenario") or "").strip() for item in records):
            raise protocol.ProtocolError("导出总报告前，Ping、TCP、UDP的测试场景都必须填写")
        if _parse_tcp_device_output(next(item for item in records if item.get("testType") == "tcp").get("config", {}).get("deviceOutput")) is None:
            raise protocol.ProtocolError("请填写设备端结果")
        if _parse_udp_device_output(next(item for item in records if item.get("testType") == "udp").get("config", {}).get("deviceOutput")) is None:
            raise protocol.ProtocolError("请填写设备端结果")
        clean = {**record, "records": [_safe_report_record(item) for item in records]}
    else:
        if not str((record.get("config") or {}).get("scenario") or "").strip():
            raise protocol.ProtocolError("导出报告前必须填写测试场景")
        if record.get("kind") == "wifi-performance" and record.get("testType") in {"tcp", "stress", "mqtt-blocking"} and _parse_tcp_device_output((record.get("config") or {}).get("deviceOutput")) is None:
            raise protocol.ProtocolError("请填写设备端结果")
        if record.get("testType") == "udp" and _parse_udp_device_output((record.get("config") or {}).get("deviceOutput")) is None:
            raise protocol.ProtocolError("请填写设备端结果")
        clean = _safe_report_record(record)
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {"generatedAt": datetime.now().isoformat(timespec="seconds"), "record": clean}
    if clean.get("kind") == "wifi-performance-suite":
        scenarios = list(dict.fromkeys(
            str((item.get("config") or {}).get("scenario") or "").strip()
            for item in clean.get("records") or []
        ))
        scenario = "_".join(scenarios)
    else:
        scenario = str((clean.get("config") or {}).get("scenario") or "")
    scene = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f.]+', "_", scenario).strip(" _")[:80] or "未命名场景"
    report_type = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f.]+', "_", _report_test_type_name(clean)).strip(" _")[:80] or "未命名类型"
    prefix = f"{scene}_{report_type}"
    if clean.get("kind") == "ble-performance" and (clean.get("config") or {}).get("source") == "offline":
        prefix = f"{scene[:40]}_{report_type[:40]}"
        if clean["config"].get("batchId"):
            target = re.sub(r'[^\w-]', "_", str(clean["config"].get("target") or ""))[:20]
            prefix += "_" + target
        stamp += "_" + uuid4().hex[:12]
    paths = {ext: REPORT_ROOT / f"{prefix}_{stamp}.{ext}" for ext in ("json", "md", "html")}
    paths["json"].write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    paths["md"].write_text(_markdown(payload), encoding="utf-8")
    paths["html"].write_text(_html(payload), encoding="utf-8")
    return {"ok": True, "json": str(paths["json"]), "markdown": str(paths["md"]), "html": str(paths["html"]), "viewUrl": f"/reports/{quote(paths['html'].name)}", "readOnly": True}
