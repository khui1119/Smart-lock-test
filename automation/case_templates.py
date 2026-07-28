from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable, Mapping


def build_ble_switch_cases(specs: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build paired BLE off/on configuration cases from compact field specifications."""
    cases: dict[str, dict[str, Any]] = {}
    for spec in specs:
        name = str(spec["name"])
        tag = int(spec["tag"])
        off_id = f"config.{name}Off"
        on_id = f"config.{name}On"
        common = {
            "command": 0x07,
            "category": str(spec.get("category") or "设备配置"),
            "dangerous": bool(spec.get("dangerous", True)),
        }
        cases[off_id] = {
            **common,
            "tlv": [{"tag": tag, "value": int(spec.get("offValue", 0))}],
            "title": str(spec["offTitle"]),
            "orderBeforeCaseId": on_id,
        }
        cases[on_id] = {
            **common,
            "tlv": [{"tag": tag, "value": int(spec.get("onValue", 1))}],
            "title": str(spec["onTitle"]),
        }
    return cases


def build_mqtt_alarm_cases(specs: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build MQTT alarm monitor cases while preserving supplied match values."""
    return {
        f"event.alarm.{name}": {
            "direction": "event",
            "cmd": "alarm",
            "data": deepcopy(dict(match_data)),
        }
        for name, match_data in specs.items()
    }
