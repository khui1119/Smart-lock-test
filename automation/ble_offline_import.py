"""Import an ESP32 recording without creating any hardware session."""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

from mqtt_protocol import ProtocolError
from automation.performance_reporting import evaluate_ble_result, summarize_ble_performance_events, save_performance_report

MAX_FILE_BYTES = 16 * 1024 * 1024
TEST_TYPES = {"timing", "stability", "cycle", "stress", "parametersweep"}
SECRET_FIELDS = {"authkey", "authkeyhex", "password", "token", "secret", "ap_password"}


def _clean(value: Any, depth: int = 0) -> Any:
    if depth > 12:
        raise ProtocolError("离线文件结构嵌套过深")
    if isinstance(value, dict):
        return {key: _clean(item, depth + 1) for key, item in value.items() if key.lower() not in SECRET_FIELDS}
    if isinstance(value, list):
        return [_clean(item, depth + 1) for item in value]
    if isinstance(value, (int, float)) and (not math.isfinite(value) or abs(value) > 1e18):
        raise ProtocolError("离线文件包含无效数值")
    return value


def _object(line: str, number: int) -> dict[str, Any]:
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        raise ProtocolError(f"离线文件第 {number} 行不是有效 JSON") from None
    if not isinstance(value, dict):
        raise ProtocolError(f"离线文件第 {number} 行必须为 JSON 对象")
    return _clean(value)


def import_ble_record(body: dict[str, Any]) -> dict[str, Any]:
    content = body.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ProtocolError("请选择非空的 .bleperf.jsonl 文件")
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise ProtocolError("离线文件不能超过 16 MiB")
    lines = content.lstrip("\ufeff").splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    manifest = _object(lines[0], 1)
    if manifest.get("type") != "manifest" or manifest.get("format") != "bleperf" or type(manifest.get("version")) is not int or manifest["version"] not in (1, 2):
        raise ProtocolError("不支持的离线文件格式或版本（需要 bleperf v1/v2）")
    if manifest["version"] == 2:
        return _import_batch(body, lines, manifest)
    session_id = manifest.get("id")
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 63:
        raise ProtocolError("离线文件缺少有效会话 ID")
    test_type = str(manifest.get("testType") or "").lower()
    if test_type not in TEST_TYPES:
        raise ProtocolError("离线文件测试类型不支持")
    config = manifest.get("config")
    if not isinstance(config, dict) or not isinstance(config.get("target"), str) or not config["target"].strip():
        raise ProtocolError("离线文件缺少目标锁配置")
    thresholds = config.get("thresholds", {})
    if not isinstance(thresholds, dict) or any(type(v) not in (int, float) or v < 0 for v in thresholds.values()):
        raise ProtocolError("离线文件阈值必须为非负数值")
    config = {**config, "testType": test_type, "source": "offline", "transport": "ESP32 脱机文件", "thresholds": thresholds}
    config.pop("port", None)
    config.pop("baudrate", None)
    config["scenario"] = str(config.get("scenario") or "ESP32 脱机测试")
    events: list[dict[str, Any]] = []
    final: dict[str, Any] | None = None
    truncated = False
    missing_events = False
    last_index = 0
    for number, line in enumerate(lines[1:], 2):
        if not line.strip():
            continue
        if len(events) >= 150_000:
            raise ProtocolError("离线文件事件过多")
        try:
            event = _object(line, number)
        except ProtocolError:
            # A power loss can leave only the last JSON line partially written.
            if number == len(lines) and not content.endswith(("\n", "\r")) and final is None:
                truncated = True
                break
            raise
        if final is not None:
            raise ProtocolError("最终结果之后还有事件，文件可能拼接了多次测试")
        if event.get("id") != session_id or not isinstance(event.get("type"), str) or event["type"] == "manifest":
            raise ProtocolError(f"离线文件第 {number} 行事件归属错误")
        if "eventIndex" in event:
            index = event["eventIndex"]
            if type(index) is not int or index <= last_index:
                raise ProtocolError("离线文件事件序号重复或倒序")
            missing_events |= index != last_index + 1
            last_index = index
        else:
            last_index += 1
        if event["type"] == "result":
            if event.get("status") not in {"completed", "failed", "stopped"} or not isinstance(event.get("summary"), dict):
                raise ProtocolError("离线文件最终结果格式错误")
            final = event
        events.append(event)
    status = final["status"] if final else "interrupted"
    firmware_summary = final["summary"] if final else {}
    try:
        summary = summarize_ble_performance_events(test_type, firmware_summary, events)
        summary["connectionTxPowerRequired"] = True
        summary.setdefault("requestedTxPowerDbm", config.get("txPowerDbm"))
        evaluation = evaluate_ble_result(test_type, summary, thresholds)
    except (TypeError, ValueError, AttributeError, OverflowError):
        raise ProtocolError("离线文件事件或统计字段格式错误") from None
    complete = final is not None and not truncated and not missing_events and not firmware_summary.get("storageError")
    reason = ""
    if not complete:
        reason = "记录不完整：异常断电、写入中断或存储失败，不能判通过"
    elif status == "stopped":
        reason = "测试已停止，保留已完成数据，不能判通过"
    elif status == "failed":
        reason = "固件报告测试失败"
    if reason:
        evaluation["passed"] = False
        evaluation["message"] = reason
    evaluation["checks"].append({"name": "脱机测试完整完成", "actual": int(complete and status == "completed"), "operator": ">=", "limit": 1, "passed": complete and status == "completed"})
    summary["recordComplete"] = complete
    summary["recordStatus"] = status
    elapsed = final.get("elapsedMs") if final else None
    if type(elapsed) not in (int, float):
        elapsed = max((item.get("recordElapsedMs", item.get("elapsedMs", 0)) for item in events
                       if type(item.get("recordElapsedMs", item.get("elapsedMs", 0))) in (int, float)), default=0)
    record = {
        "id": session_id, "kind": "ble-performance", "testType": test_type,
        "status": status, "config": config, "summary": summary, "evaluation": evaluation,
        "events": events, "transmitted": [], "error": reason,
        "elapsedSeconds": round(max(0, elapsed) / 1000, 3),
        "offline": {"formatVersion": 1, "firmware": str(manifest.get("firmware") or "未知"),
                    "startedAt": manifest.get("startedAt"), "importedAt": datetime.now().isoformat(timespec="seconds"),
                    "complete": complete, "truncatedTail": truncated, "missingEvents": missing_events},
    }
    return {"ok": True, "record": record}


def _import_batch(body: dict[str, Any], lines: list[str], manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate v2's global stream, then feed each device through the v1 importer."""
    batch_id = manifest.get("id")
    config = manifest.get("config")
    targets = config.get("targets") if isinstance(config, dict) else None
    test_type = str(manifest.get("testType") or "").lower()
    if not isinstance(batch_id, str) or not 1 <= len(batch_id) <= 63 or test_type not in TEST_TYPES:
        raise ProtocolError("批量脱机文件缺少有效 ID 或测试类型")
    if not isinstance(targets, list) or not 2 <= len(targets) <= 3 or any(not isinstance(x, str) or not x.strip() or any(c.isspace() or c in ',;，；' for c in x) or len(x.encode("utf-8")) > 32 for x in targets) or len({x.casefold() for x in targets}) != len(targets):
        raise ProtocolError("批量脱机目标必须是 2~3 个唯一 SN")
    if not isinstance(config, dict) or config.get("wifiDuringTest") not in ("off", False, 0):
        raise ProtocolError("批量脱机测试必须关闭 Wi-Fi")
    rows = []
    expected = 1
    missing_events = False
    finals: dict[int, dict[str, Any]] = {}
    batch_final = None
    truncated = False
    for number, line in enumerate(lines[1:], 2):
        if not line.strip(): continue
        if batch_final is not None:
            raise ProtocolError("批次最终结果之后还有事件")
        if len(rows) + len(finals) >= 150_000:
            raise ProtocolError("离线文件事件过多")
        try:
            event = _object(line, number)
        except ProtocolError:
            if number == len(lines) and not body["content"].endswith(("\n", "\r")):
                truncated = True
                break
            raise
        if event.get("id") != batch_id or not isinstance(event.get("type"), str) or event["type"] == "manifest":
            raise ProtocolError("批量事件归属错误")
        if type(event.get("eventIndex")) is not int or event["eventIndex"] < expected:
            raise ProtocolError("批量事件序号重复或倒序")
        missing_events |= event["eventIndex"] != expected
        expected = event["eventIndex"] + 1
        if event.get("type") == "result":
            if batch_final is not None: raise ProtocolError("批次最终结果重复")
            if event.get("status") not in {"completed", "failed", "stopped"} or not isinstance(event.get("summary"), dict):
                raise ProtocolError("批次最终结果格式错误")
            batch_final = event
        elif event.get("type") == "device-result":
            di, target = event.get("deviceIndex"), event.get("target")
            if type(di) is not int or di not in range(len(targets)) or target != targets[di] or di in finals:
                raise ProtocolError("设备终态的设备索引或目标错误")
            if event.get("status") not in {"completed", "failed", "stopped"} or not isinstance(event.get("summary"), dict):
                raise ProtocolError("设备终态格式错误")
            finals[di] = event
        else:
            di, target = event.get("deviceIndex"), event.get("target")
            if type(di) is not int or di not in range(len(targets)) or target != targets[di] or di in finals:
                raise ProtocolError("设备事件的设备索引或目标错误")
            rows.append(event)
    incomplete = batch_final is None or missing_events or truncated or set(finals) != set(range(len(targets)))
    children = []
    for di, target in enumerate(targets):
        child_id = f"{batch_id[:60]}-{di}"
        child_events = [e for e in rows if e["deviceIndex"] == di]
        converted = []
        for e in child_events:
            converted.append({**{k: v for k, v in e.items() if k not in {"deviceIndex", "target", "eventIndex", "id"}}, "id": child_id})
        terminal = finals.get(di)
        if terminal:
            converted.append({"type": "result", "id": child_id, "status": terminal["status"], "summary": terminal["summary"], "elapsedMs": terminal.get("elapsedMs")})
        child_manifest = {"type":"manifest", "format":"bleperf", "version":1, "id":child_id, "firmware":manifest.get("firmware"), "startedAt":manifest.get("startedAt"), "testType":test_type, "config":{**config, "target":target, "source":"offline", "batchId":batch_id}}
        child = import_ble_record({"content": "\n".join(json.dumps(x, ensure_ascii=False) for x in [child_manifest, *converted]) + "\n"})["record"]
        child["deviceIndex"], child["target"] = di, target
        children.append(child)
    status = batch_final["status"] if batch_final else "interrupted"
    batch_summary = batch_final["summary"] if batch_final else {}
    complete = not incomplete and not batch_summary.get("storageError") and all(c["offline"]["complete"] for c in children)
    batch_finished = complete and status == "completed"
    if not batch_finished:
        for child in children:
            child["evaluation"]["passed"] = False
            child["evaluation"]["message"] = "批次未完整完成，不能判通过"
            child["error"] = child["evaluation"]["message"]
            child["evaluation"]["checks"].append({"name": "批次完整完成", "actual": 0, "operator": ">=", "limit": 1, "passed": False})
            if not complete:
                child["offline"]["complete"] = False
                child["summary"]["recordComplete"] = False
    failed = [c for c in children if c["status"] != "completed" or not c["evaluation"].get("passed")]
    passed = batch_finished and not failed
    summary = {"devicesTotal": len(children), "devicesCompleted": sum(c["status"] == "completed" for c in children), "devicesPassed": len(children)-len(failed), "devicesFailed": len(failed), "devices": [{"target":c["target"],"status":c["status"],"summary":c["summary"],"passed":c["evaluation"].get("passed",False)} for c in children], "storageError": bool(batch_summary.get("storageError"))}
    batch_config = {**config, "target": targets[0], "targets": targets, "source": "offline", "scenario": str(config.get("scenario") or "ESP32 脱机测试"), "sourceTestType": test_type, "deviceCount": len(targets), "parallelDeviceCount": len(targets), "sharedRadio": True}
    record = {"id":batch_id,"kind":"ble-performance","testType":"ble-multi","status":status,"config":batch_config,"summary":summary,"evaluation":{"passed":passed,"message":"通过" if passed else "批量脱机记录不完整或存在失败设备","checks":[]},"records":children,"events":[],"transmitted":[],"error":"" if passed else "批量脱机测试不能判通过","elapsedSeconds":max((c["elapsedSeconds"] for c in children), default=0),"offline":{"formatVersion":2,"complete":complete,"truncatedTail":truncated,"missingEvents":missing_events,"startedAt":manifest.get("startedAt"),"firmware":str(manifest.get("firmware") or "未知")}}
    return {"ok": True, "record": record}


def generate_ble_offline_report(body: dict[str, Any]) -> dict[str, Any]:
    """Validate the selected file and save reports in one request; no live state."""
    if "files" in body:
        from automation.ble_scenario_report import generate_scenario_report
        return generate_scenario_report(body["files"])
    record = import_ble_record(body)["record"]
    result = save_performance_report({"record": record})
    devices = []
    if record.get("testType") == "ble-multi":
        for child in record.get("records") or []:
            child_result = save_performance_report({"record": child})
            devices.append({"target": child.get("target") or (child.get("config") or {}).get("target"), **child_result})
    return {**result, "scenario": record["config"]["scenario"],
            "testType": record["testType"], "evaluation": record["evaluation"], "devices": devices}
