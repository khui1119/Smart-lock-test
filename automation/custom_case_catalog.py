"""Persistent user-defined MQTT and BLE test-case catalogs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from threading import RLock
from typing import Any

import mqtt_protocol as protocol

from automation.runtime_paths import data_path


CATALOG_PATH = data_path("config", "custom_cases.json")
MAX_CASES_PER_PROTOCOL = 500
_PROTOCOLS = {"mqtt", "ble"}
_HEX_PATTERN = re.compile(r"^[0-9A-Fa-f]*$")
_LOCK = RLock()


def _empty_section() -> dict[str, list[Any]]:
    return {"cases": [], "hiddenCaseIds": []}


def _empty_catalog() -> dict[str, Any]:
    return {"version": 1, "mqtt": _empty_section(), "ble": _empty_section()}


def _text(value: Any, label: str, maximum: int) -> str:
    text = str(value or "").strip()
    if not text or len(text) > maximum:
        raise protocol.ProtocolError(f"{label}必须为 1~{maximum} 位非空字符串")
    return text


def _hex(value: Any, label: str, *, allow_empty: bool = True) -> str:
    text = str(value or "").replace(" ", "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) % 2 or not _HEX_PATTERN.fullmatch(text):
        raise protocol.ProtocolError(f"{label}必须是偶数位 HEX 字符串")
    return text.upper()


def _mqtt_step(step: Any) -> dict[str, Any]:
    if not isinstance(step, dict):
        raise protocol.ProtocolError("MQTT 闭环步骤格式错误")
    expected = str(step.get("expectedCode") or "000000")
    if not re.fullmatch(r"\d{6}", expected):
        raise protocol.ProtocolError("MQTT 预期 code 必须是 6 位数字")
    return {
        **step,
        "label": _text(step.get("label") or "步骤", "步骤名称", 80),
        "phase": "cleanup" if step.get("phase") == "cleanup" else "main",
        "cmd": _text(step.get("cmd"), "MQTT cmd", 64),
        "expectedCode": expected,
    }


def _ble_command(value: Any) -> int:
    try:
        if isinstance(value, int) and not isinstance(value, bool):
            command = value
        elif isinstance(value, str):
            command = int(value.strip().lower().removeprefix("0x"), 16)
        else:
            raise ValueError("invalid command type")
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("BLE 命令字必须是 00~FF HEX") from exc
    if not 0 <= command <= 0xFF:
        raise protocol.ProtocolError("BLE 命令字必须是 00~FF HEX")
    return command


def _ble_status(value: Any) -> str:
    try:
        status = int(str(value or "0x00").strip().lower().removeprefix("0x"), 16)
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("BLE 预期状态必须是 00~FF HEX") from exc
    if not 0 <= status <= 0xFF:
        raise protocol.ProtocolError("BLE 预期状态必须是 00~FF HEX")
    return f"0x{status:02X}"


def _ble_step(step: Any) -> dict[str, Any]:
    if not isinstance(step, dict):
        raise protocol.ProtocolError("BLE 闭环步骤格式错误")
    command = _ble_command(step.get("command"))
    return {
        **step,
        "label": _text(step.get("label") or "步骤", "步骤名称", 80),
        "phase": "cleanup" if step.get("phase") == "cleanup" else "main",
        "command": command,
        "dataHex": _hex(step.get("dataHex"), "BLE dataHex"),
        "expectedStatus": _ble_status(step.get("expectedStatus")),
        "expectedDataHex": _hex(step.get("expectedDataHex"), "BLE 预期回复 dataHex"),
    }


def _normalize_case(protocol_name: str, item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise protocol.ProtocolError("自定义用例格式错误")
    prefix = f"custom.{protocol_name}."
    case_id = _text(item.get("id"), "用例 ID", 120)
    if not case_id.startswith(prefix):
        raise protocol.ProtocolError(f"{protocol_name.upper()} 自定义用例 ID 前缀错误")
    normalized = {
        **item,
        "id": case_id,
        "title": _text(item.get("title"), "用例名称", 80),
        "category": _text(item.get("category") or "自定义协议", "用例分类", 40),
        "caseType": "workflow" if item.get("caseType") == "workflow" else "single",
        "dangerous": bool(item.get("dangerous")),
        "allowInvalid": bool(item.get("allowInvalid")),
        "runOrder": int(item.get("runOrder") or 90000),
        # Missing IDs on pre-model catalogs are deliberately kept unassigned.
        "modelId": str(item.get("modelId") or "").strip(),
    }
    normalized["suites"] = ["protocol"]
    if protocol_name == "mqtt":
        if normalized["caseType"] == "workflow":
            steps = [_mqtt_step(step) for step in item.get("workflowSteps") or []]
            if sum(step["phase"] == "main" for step in steps) < 2:
                raise protocol.ProtocolError("MQTT 逻辑闭环至少需要两个主流程步骤")
            normalized["workflowSteps"] = steps
        else:
            normalized.update(_mqtt_step({**item, "label": item.get("title"), "phase": "main"}))
    else:
        capabilities = [
            _text(value, "BLE 能力标识", 80)
            for value in item.get("requiredCapabilities") or []
            if str(value or "").strip()
        ]
        normalized["requiredCapabilities"] = list(dict.fromkeys(capabilities))
        if normalized["caseType"] == "workflow":
            steps = [_ble_step(step) for step in item.get("workflowSteps") or []]
            if sum(step["phase"] == "main" for step in steps) < 2:
                raise protocol.ProtocolError("BLE 逻辑闭环至少需要两个主流程步骤")
            normalized["workflowSteps"] = steps
        else:
            normalized.update(_ble_step({**item, "label": item.get("title"), "phase": "main"}))
    return normalized


def _normalize_section(protocol_name: str, section: Any) -> dict[str, Any]:
    if not isinstance(section, dict):
        section = {}
    cases = section.get("cases") or []
    if not isinstance(cases, list) or len(cases) > MAX_CASES_PER_PROTOCOL:
        raise protocol.ProtocolError(f"{protocol_name.upper()} 自定义用例最多 {MAX_CASES_PER_PROTOCOL} 条")
    normalized_cases = [_normalize_case(protocol_name, item) for item in cases]
    ids = [item["id"] for item in normalized_cases]
    if len(ids) != len(set(ids)):
        raise protocol.ProtocolError(f"{protocol_name.upper()} 自定义用例 ID 重复")
    hidden = [str(value) for value in section.get("hiddenCaseIds") or [] if str(value or "").strip()]
    return {"cases": normalized_cases, "hiddenCaseIds": list(dict.fromkeys(hidden))}


def _read_catalog() -> dict[str, Any]:
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty_catalog()
    except (OSError, ValueError, TypeError) as exc:
        raise protocol.ProtocolError(f"自定义用例库读取失败：{exc}") from exc
    if not isinstance(raw, dict):
        raise protocol.ProtocolError("自定义用例库格式错误")
    return {
        "version": 1,
        "mqtt": _normalize_section("mqtt", raw.get("mqtt")),
        "ble": _normalize_section("ble", raw.get("ble")),
    }


def load_custom_case_catalog(body: dict[str, Any]) -> dict[str, Any]:
    protocol_name = str(body.get("protocol") or "").lower()
    if protocol_name not in _PROTOCOLS:
        raise protocol.ProtocolError("自定义用例协议仅支持 mqtt 或 ble")
    with _LOCK:
        catalog = _read_catalog()
    return {"ok": True, "protocol": protocol_name, "catalog": catalog[protocol_name], "path": str(CATALOG_PATH)}


def save_custom_case_catalog(body: dict[str, Any]) -> dict[str, Any]:
    protocol_name = str(body.get("protocol") or "").lower()
    if protocol_name not in _PROTOCOLS:
        raise protocol.ProtocolError("自定义用例协议仅支持 mqtt 或 ble")
    section = _normalize_section(protocol_name, body.get("catalog"))
    with _LOCK:
        catalog = _read_catalog()
        catalog[protocol_name] = section
        CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = CATALOG_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(CATALOG_PATH)
    return {"ok": True, "protocol": protocol_name, "catalog": section, "path": str(CATALOG_PATH)}


def matching_custom_case(protocol_name: str, case_id: str, model_id: str) -> dict[str, Any] | None:
    """Return a custom case only when its saved model assignment matches."""
    catalog = load_custom_case_catalog({"protocol": protocol_name})["catalog"]
    if case_id in catalog["hiddenCaseIds"]:
        return None
    return next((item for item in catalog["cases"]
                 if item["id"] == case_id and item.get("modelId") == str(model_id or "").strip()
                 and bool(item.get("modelId"))), None)
