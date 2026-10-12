"""Resolve built-in feature operations to editable request and reply examples."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

import ble_protocol
import mqtt_protocol
from automation.capability_catalog import required_capabilities_for_case
from automation.case_definitions import BLE_EVENT_PRESETS, BLE_PRESETS, CASE_META, COMMAND_PRESETS, ble_case_ids_for_model
from automation.ble_case_data import BLE_TEST_PASSWORD_TOKENS, hex_text


# Some MQTT read capabilities are fields returned by a single configuration
# query. Keep these relationships exact: labels or model names are not evidence.
_MQTT_CASE_ALIASES = {
    "battery.level.read": {"getConfig.sysInfo"},
    "firmware.main.version.read": {"getConfig.sysInfo"},
    "firmware.subdevice1.version.read": {"getConfig.sysInfo"},
    "configuration.device_time.read": {"getConfig.sysInfo"},
    "door.state.read": {"getConfig.doorInfo"},
    "lock.state.read": {"getConfig.doorInfo"},
}
_MQTT_COMMAND_ALIASES = {
    "configuration.write": "setConfig",
    "remote_control.command": "control",
    "firmware.upgrade.command": "upgradeFirmware",
}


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
    return [(case_id, preset) for case_id, preset in presets.items()
            if not (preset.get("allowInvalid") or preset.get("caseVariant") == "abnormal" or preset.get("internal"))
            and all(getattr(profile.capabilities.get(item), "value", profile.capabilities.get(item)) == "supported"
                    for item in required_capabilities_for_case(transport, case_id))]


def _mqtt_variant(case_id: str, preset: dict[str, Any]) -> dict[str, Any]:
    event = preset.get("direction", "command") == "event"
    cmd = preset.get("cmd") or case_id
    def variables(value):
        if isinstance(value, list):
            return [variables(item) for item in value]
        if isinstance(value, dict):
            result = {key: variables(item) for key, item in value.items()}
            if "clientId" in result:
                result["clientId"] = "${uuid}_client"
            return result
        return {"__NOW__": "${time}", "__FIRMWARE_URL__": "${firmwareUrl}",
                "__FIRMWARE_MD5__": "${firmwareMd5}"}.get(value, value) if isinstance(value, str) else value

    data = variables(deepcopy(preset.get("data")))
    # Match materializeMqttTestData: only six-digit password credentials of
    # built-in permission commands are replaced at run time.
    if cmd in {"insertPermission", "getPermission", "delPermission"}:
        for entry in (data if isinstance(data, list) else [data]):
            if (isinstance(entry, dict) and type(entry.get("type", 0)) is int and entry.get("type", 0) == 0
                    and isinstance(entry.get("code"), str) and len(entry["code"]) == 6
                    and entry["code"].isascii() and entry["code"].isdigit()):
                entry["code"] = f"${{testPassword.{entry['code']}}}"

    label = (CASE_META.get(case_id) or (None, None))[1] or preset.get("title") or case_id
    if event:
        # These UI cases monitor device events; their match filters are not
        # messages that the platform sends to the lock.
        expected = {"uuid": "${uuid}", "cmd": cmd}
        checks = {}
        if isinstance(data, dict):
            expected["data"] = {key: value for key, value in data.items() if value != "__ABSENT__"}
            absent = [f"data.{key}" for key, value in data.items() if value == "__ABSENT__"]
            if absent:
                checks["absentFields"] = absent
        if preset.get("resultRule"):
            checks["resultRule"] = preset["resultRule"]
        return {"id": case_id, "label": label, "requestTopic": "", "responseTopic": mqtt_protocol.EVENT_TOPIC,
                "request": None, "expectedResponse": expected, **({"checks": checks} if checks else {})}
    request = {"serialNo": "${serialNo}", "uuid": "${uuid}", "cmd": cmd,
               "time": "${time}", "sign": ""}
    if data is not None:
        request["data"] = data
    expected = {"serialNo": "${serialNo}", "uuid": "${uuid}", "cmd": cmd}
    pending = []
    if "expectedCode" not in preset:
        pending.append("expectedResponse.code")
    else:
        expected["code"] = preset["expectedCode"]
    if cmd in {"getConfig", "getPermission"}:
        pending.append("expectedResponse.data")
    return {"id": case_id, "label": label,
            "requestTopic": mqtt_protocol.CMD_TOPIC,
            "responseTopic": mqtt_protocol.CMD_REPLY_TOPIC,
            "request": request, "expectedResponse": expected, "pendingFields": pending}


def _ble_variant(case_id: str, preset: dict[str, Any]) -> dict[str, Any]:
    label = preset.get("title") or case_id
    direction = str(preset.get("direction") or "command").lower()
    try:
        command = int(preset["command"])
    except (KeyError, TypeError, ValueError):
        command = None
    if command is None or command < 0 or command > 0xFF or direction == "event":
        return {"id": case_id, "label": label, "request": None, "expectedResponse": None,
                "pendingFields": ["request", "expectedResponse"]}
    password_roles = [role for role, token in BLE_TEST_PASSWORD_TOKENS.items()
                      if hex_text(token) in str(preset.get("dataHex", ""))]
    dynamic = bool(preset.get("requiresDeviceSn") or preset.get("networkConnectTimeout") or
                   preset.get("resourceFlow") or case_id.startswith(("net.", "resource.", "upgradeFirmware.")) or
                   case_id.startswith(("config.setTime", "config.setBleAdvertise", "config.openTimeout")) or
                   any("password" in str(item).lower() for item in preset.get("tlv", [])) or
                   preset.get("control") is not None)
    data_hex = None
    if not dynamic:
        try:
            frame = ble_protocol.build_case_request(preset, {})
            data_hex = frame.data.hex().upper()
            for role in password_roles:
                data_hex = data_hex.replace(hex_text(BLE_TEST_PASSWORD_TOKENS[role]),
                                            f"${{testPassword.{role}.hex}}")
        except Exception:
            dynamic = True
    pending = ["request.dataHex"] if dynamic or password_roles else []
    expected: dict[str, Any] = {}
    ordinary_reply = preset.get("control") is None and not preset.get("resourceFlow")
    response_command = preset.get("responseCommand")
    if response_command is not None and int(response_command) >= 0:
        expected["commandHex"] = f"0x{int(response_command):02X}"
    elif ordinary_reply:
        expected["commandHex"] = f"0x{command:02X}"
    if "expectedStatus" in preset:
        expected["statusHex"] = str(preset["expectedStatus"])
    elif ordinary_reply:
        expected["statusHex"] = "0x00"
    if "expectedDataHex" in preset:
        expected["dataHex"] = preset["expectedDataHex"]
    elif "expectedTlvs" in preset:
        expected["tlvs"] = deepcopy(preset["expectedTlvs"])
    elif expected:
        pending.append("expectedResponse.dataHex")
    if not expected:
        pending.append("expectedResponse")
    return {"id": case_id, "label": label,
            "request": {"commandHex": f"0x{command:02X}",
                        **({"dataHex": data_hex} if data_hex is not None else {})},
            "expectedResponse": expected, **({"pendingFields": pending} if pending else {})}


def builtin_feature_definition(transport: str, feature_id: str, model_id: str, *, profile: Any = None) -> dict[str, Any]:
    """Return per-operation request/reply examples without protocol metadata in payloads."""
    transport = str(transport or "").strip().lower()
    feature_id = str(feature_id or "").strip()
    if transport not in {"mqtt", "ble"} or not feature_id:
        return {}
    related_cases = _MQTT_CASE_ALIASES.get(feature_id, set()) if transport == "mqtt" else set()
    related_command = _MQTT_COMMAND_ALIASES.get(feature_id) if transport == "mqtt" else None
    cases = [(case_id, preset) for case_id, preset in _profile_cases(transport, model_id, profile)
             if (feature_id in required_capabilities_for_case(transport, case_id)
                 or case_id in related_cases
                 or (related_command is not None and preset.get("cmd", case_id) == related_command))]
    variants = [_mqtt_variant(case_id, preset) if transport == "mqtt" else _ble_variant(case_id, preset)
                for case_id, preset in cases]
    result = {"mappingStatus": "已匹配内置操作" if variants else "待确认：没有匹配的内置操作",
              "operationVariants": variants}
    if transport == "mqtt" and variants:
        topics = {item["requestTopic"] for item in variants}
        replies = {item["responseTopic"] for item in variants}
        if len(topics) == 1:
            result["requestTopic"] = next(iter(topics))
        if len(replies) == 1:
            result["responseTopic"] = next(iter(replies))
    return result
