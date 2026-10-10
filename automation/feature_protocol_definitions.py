"""Resolve built-in model features to their current offline execution templates."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

import ble_protocol
import mqtt_protocol
from automation.capability_catalog import required_capabilities_for_case
from automation.case_definitions import (
    BLE_CASE_DEPENDENCIES,
    BLE_EVENT_PRESETS,
    BLE_PRESETS,
    CASE_DEPENDENCIES,
    COMMAND_PRESETS,
    ble_case_ids_for_model,
)


def _profile_cases(transport: str, model_id: str, profile: Any = None) -> list[tuple[str, dict[str, Any]]]:
    model = str(getattr(profile, "model_id", None) or model_id or "").strip().upper()
    if transport == "mqtt":
        if model not in {"001", "002"}:
            return []
        presets = COMMAND_PRESETS
    else:
        presets = {**BLE_PRESETS, **BLE_EVENT_PRESETS}
        allowed = ble_case_ids_for_model(model)
        presets = {key: value for key, value in presets.items() if key in allowed}

    if profile is None:
        return []
    selected = []
    for case_id, preset in presets.items():
        if preset.get("allowInvalid") or preset.get("caseVariant") == "abnormal" or preset.get("internal"):
            continue
        required = required_capabilities_for_case(transport, case_id)
        if all(getattr(profile.capabilities.get(item), "value", profile.capabilities.get(item)) == "supported"
               for item in required):
            selected.append((case_id, preset))
    return selected


def _mqtt_operation(case_id: str, preset: dict[str, Any]) -> dict[str, Any]:
    direction = preset.get("direction", "command")
    will = case_id.startswith("event.breakLink")
    operation = {
        "caseId": case_id,
        "label": preset.get("title") or case_id,
        "cmd": preset.get("cmd") or case_id,
        "topic": mqtt_protocol.EVENT_TOPIC if direction == "event" else mqtt_protocol.CMD_TOPIC,
        "responseTopic": None if will else mqtt_protocol.EVENT_REPLY_TOPIC if direction == "event" else mqtt_protocol.CMD_REPLY_TOPIC,
        "direction": "will" if will else direction,
        "example": True,
    }
    if preset.get("data") is None:
        operation["dataOmitted"] = True
    else:
        operation["data"] = deepcopy(preset["data"])
    if case_id in CASE_DEPENDENCIES:
        operation["dependencies"] = list(CASE_DEPENDENCIES[case_id])
    expected = {key: deepcopy(preset[key]) for key in ("expectedCode", "expectEmptyPermissionData", "resultRule") if key in preset}
    if expected:
        operation["expected"] = {**expected, "example": True}
    return operation


def _ble_operation(case_id: str, preset: dict[str, Any]) -> dict[str, Any]:
    operation: dict[str, Any] = {
        "caseId": case_id,
        "label": preset.get("title") or case_id,
        "command": int(preset["command"]),
        "commandHex": f"0x{int(preset['command']):02X}" if int(preset["command"]) >= 0 else "任意命令",
        "dataHex": str(preset.get("dataHex") or ""),
        "example": True,
    }
    if preset.get("tlv"):
        operation["tlv"] = [{**deepcopy(item), **({"tagHex": f"0x{int(item['tag']):02X}"} if "tag" in item else {})}
                              for item in preset["tlv"]]
    if case_id in BLE_CASE_DEPENDENCIES:
        operation["dependencies"] = list(BLE_CASE_DEPENDENCIES[case_id])
    for key in ("control", "steps", "orderAfterCaseId", "orderOffset"):
        if key in preset:
            operation[key] = deepcopy(preset[key])
    expected = {key: deepcopy(preset[key]) for key in ("expectedStatus", "expectedDataHex", "expectedTlvs", "responseCommand") if key in preset}
    if expected:
        operation["expectedResponse"] = {**expected, "example": True}
    return operation


def builtin_feature_definition(transport: str, feature_id: str, model_id: str, *, profile: Any = None) -> dict[str, Any]:
    """Return current supported operation templates for a built-in capability.

    Values copied from case presets are explicitly examples, not protocol defaults.
    """
    transport = str(transport or "").strip().lower()
    feature_id = str(feature_id or "").strip()
    if transport not in {"mqtt", "ble"} or not feature_id:
        return {}
    cases = [
        (case_id, preset)
        for case_id, preset in _profile_cases(transport, model_id, profile)
        if feature_id in required_capabilities_for_case(transport, case_id)
    ]
    if transport == "mqtt":
        topics = {_mqtt_operation(case_id, preset)["topic"] for case_id, preset in cases}
        response_topics = {_mqtt_operation(case_id, preset)["responseTopic"] for case_id, preset in cases}
        return {
            "mappingStatus": "已按当前型号能力匹配到内置操作" if cases else "待确认：没有匹配的当前可用内置操作",
            "requestTopic": next(iter(topics)) if len(topics) == 1 else "",
            "responseTopic": next(iter(response_topics)) if len(response_topics) == 1 and None not in response_topics else "",
            "requestParameters": {
                "protocolCommon": ["serialNo", "uuid", "cmd", "time", "sign", "data"],
                "operations": [_mqtt_operation(case_id, preset) for case_id, preset in cases],
                "protocolCommonSource": "mqtt_protocol.build_message / validate_cmd_request",
                "exampleValues": "每条 operation 的 data 是当前执行用例样例，不是协议默认值",
            },
            "responseParameters": {
                "protocolCommon": ["serialNo", "uuid", "cmd", "code", "data", "time", "sign"],
                "source": "mqtt_protocol.build_message / validate_reply",
            },
            "resultCodes": sorted(mqtt_protocol.RESULT_CODES),
        }
    return {
        "mappingStatus": "已按当前型号能力匹配到内置操作" if cases else "待确认：没有匹配的当前可用内置操作",
        "bleRequest": {
            "serviceUuid": ble_protocol.SMARTLOCK_SERVICE_UUID,
            "candidateCharacteristicUuids": sorted(ble_protocol.SMARTLOCK_CHAR_UUIDS),
            "frame": {
                "outer": {"headerHex": ble_protocol.HEADER_55AA.hex().upper(),
                          "commandHex": f"0x{ble_protocol.OUTER_BLE_CMD:02X}",
                          "dataLength": "uint16 little-endian", "data": "P3 + inner",
                          "p3Hex": ble_protocol.OUTER_P3_TRANSPARENT.hex().upper(), "bcc": "XOR"},
                "inner": {"headerHex": "", "command": "uint8", "dataLength": "uint16 little-endian",
                          "data": "HEX/TLV", "bcc": "XOR"},
            },
            "operations": [_ble_operation(case_id, preset) for case_id, preset in cases],
            "exampleValues": "每条 operation 的 HEX/TLV 值是当前执行用例样例，不是规范默认值",
        },
        "bleResponse": {
            "frame": {
                "outer": {"headerHex": ble_protocol.HEADER_55AA.hex().upper(),
                          "commandHex": f"0x{ble_protocol.OUTER_BLE_CMD:02X}", "status": "uint8",
                          "dataLength": "uint16 little-endian", "data": "P3 + inner",
                          "p3Hex": ble_protocol.OUTER_P3_TRANSPARENT.hex().upper(), "bcc": "XOR"},
                "inner": {"headerHex": "", "command": "uint8", "status": "uint8",
                          "dataLength": "uint16 little-endian", "data": "HEX/TLV", "bcc": "XOR"},
            },
            "source": "ble_protocol.parse_response / BleResponse",
            "operations": [{"caseId": case_id, "label": preset.get("title") or case_id,
                            **({"expected": _ble_operation(case_id, preset)["expectedResponse"]}
                               if "expectedResponse" in _ble_operation(case_id, preset) else {}),
                            "dynamicData": "待确认"} for case_id, preset in cases],
        },
        "resultCodes": {f"0x{code:02X}": text for code, text in sorted(ble_protocol.BLE_STATUS_TEXT.items())},
    }
