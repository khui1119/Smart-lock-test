from __future__ import annotations

from typing import Any

import mqtt_protocol as protocol


DEFAULT_BLE_AUTH_KEY = "01234567890123456789012345678901"

MQTT_CONNECTION_PARAMETER_SCHEMA: tuple[dict[str, Any], ...] = (
    {"key": "host", "label": "MQTT 地址", "required": True},
    {"key": "port", "label": "MQTT 端口", "required": True, "default": 1883},
    {"key": "username", "label": "用户名", "required": False},
    {"key": "password", "label": "密码", "required": False, "sensitive": True},
    {"key": "uuid", "label": "设备 UUID", "required": False},
    {"key": "modelId", "label": "已发布型号", "required": False},
    {"key": "timeout", "label": "等待回复秒数", "required": False},
)

BLE_CONNECTION_PARAMETER_SCHEMA: tuple[dict[str, Any], ...] = (
    {"key": "keyword", "label": "设备 SN/名称", "required": False},
    {"key": "address", "label": "扫描到的设备", "required": False},
    {"key": "authKey", "label": "认证秘钥", "required": True, "sensitive": True, "default": DEFAULT_BLE_AUTH_KEY},
    {"key": "timeout", "label": "等待回复秒数", "required": True, "default": 8},
)


def connection_parameter_schema() -> dict[str, list[dict[str, Any]]]:
    return {
        "mqtt": [dict(item) for item in MQTT_CONNECTION_PARAMETER_SCHEMA],
        "ble": [dict(item) for item in BLE_CONNECTION_PARAMETER_SCHEMA],
    }


def _integer(value: Any, *, name: str, default: int, minimum: int, maximum: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise protocol.ProtocolError(f"{name}必须为 {minimum}~{maximum} 的整数")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError(f"{name}必须为 {minimum}~{maximum} 的整数") from exc
    if not minimum <= parsed <= maximum:
        raise protocol.ProtocolError(f"{name}必须为 {minimum}~{maximum} 的整数")
    return parsed


def normalize_mqtt_connection(
    value: Any,
    *,
    require_host: bool = False,
    require_uuid: bool = False,
) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise protocol.ProtocolError("MQTT 连接参数必须是对象")
    normalized = dict(value)
    normalized.update(
        {
            "host": str(value.get("host") or "").strip(),
            "port": _integer(value.get("port"), name="MQTT 端口", default=1883, minimum=1, maximum=65535),
            "username": str(value.get("username") or ""),
            "password": str(value.get("password") or ""),
            "uuid": str(value.get("uuid") or "").strip(),
        }
    )
    if "keepalive" in value:
        normalized["keepalive"] = _integer(
            value.get("keepalive"), name="MQTT Keep Alive", default=30, minimum=1, maximum=65535
        )
    if require_host and not normalized["host"]:
        raise protocol.ProtocolError("请填写 MQTT 地址")
    if require_uuid and not normalized["uuid"]:
        raise protocol.ProtocolError("请填写设备 UUID")
    return normalized


def normalize_ble_connection(value: Any) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise protocol.ProtocolError("BLE 连接参数必须是对象")
    normalized = dict(value)
    normalized.update(
        {
            "address": str(value.get("address") or "").strip(),
            "scanSn": str(value.get("scanSn") or value.get("snSearch") or "").strip(),
            "authKey": str(value.get("authKey") or DEFAULT_BLE_AUTH_KEY).strip(),
            "timeout": _integer(value.get("timeout"), name="BLE 等待回复秒数", default=8, minimum=1, maximum=60),
            "scanTimeout": _integer(value.get("scanTimeout"), name="BLE 扫描超时秒数", default=8, minimum=1, maximum=60),
        }
    )
    if not normalized["address"] and not normalized["scanSn"]:
        raise protocol.ProtocolError("请先输入设备 SN/名称，或扫描并选择设备")
    return normalized
