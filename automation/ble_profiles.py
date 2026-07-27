from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class BleFirmwareTarget:
    label: str
    version_data_hex: str
    version_tag: str
    reconnect_after_upgrade: bool


BLE_DEVICE_ALIASES = {
    "001": "001",
    "L001": "001",
    "002": "002",
    "L002": "002",
    "004_FP": "004_FP",
    "K004_FP": "004_FP",
}

BLE_MANUFACTURER_MODELS = {
    0x0002: ("L001", 0x30),
    0x0003: ("K004", 0x30),
    0x0004: ("L002", 0x30),
    0x0013: ("L006", 0x31),
    0x0015: ("K004_FP", 0x30),
}

DEFAULT_BLE_FIRMWARE_TARGETS = {
    0: BleFirmwareTarget("主设备固件", "0200", "0x02", True),
    1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
    2: BleFirmwareTarget("子设备固件", "0800", "0x08", False),
}

BLE_FIRMWARE_TARGETS = {
    "001": {
        0: BleFirmwareTarget("蓝牙固件", "0200", "0x02", True),
        1: BleFirmwareTarget("WiFi 固件", "0800", "0x08", False),
        2: BleFirmwareTarget("英飞凌固件", "0900", "0x09", False),
    },
    "K004": {
        0: BleFirmwareTarget("蓝牙固件", "0200", "0x02", True),
        1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
        2: BleFirmwareTarget("英触摸固件", "0800", "0x08", False),
    },
    "002": {
        0: BleFirmwareTarget("前锁固件", "0200", "0x02", True),
        1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
        2: BleFirmwareTarget("后锁固件", "0800", "0x08", False),
    },
    "004_FP": {
        0: BleFirmwareTarget("蓝牙固件", "0200", "0x02", True),
        1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
    },
}


def normalize_ble_device_id(device_type: str) -> str:
    normalized = str(device_type or "").strip().upper().replace("-", "_")
    return BLE_DEVICE_ALIASES.get(normalized, normalized)


def ble_firmware_target(file_type: int, device_type: str = "") -> BleFirmwareTarget | None:
    resource_type = int(file_type)
    device_id = normalize_ble_device_id(device_type)
    if device_id in BLE_FIRMWARE_TARGETS:
        return BLE_FIRMWARE_TARGETS[device_id].get(resource_type)
    return DEFAULT_BLE_FIRMWARE_TARGETS.get(resource_type)


def ble_firmware_resource_label(file_type: int, device_type: str) -> str:
    target = ble_firmware_target(file_type, device_type)
    if target:
        return target.label
    return {0: "主设备固件", 1: "WiFi 固件", 2: "子设备固件"}.get(int(file_type), "固件")


def ble_firmware_resource_supported(file_type: int, device_type: str) -> bool:
    return ble_firmware_target(file_type, device_type) is not None


def ble_firmware_profiles_payload() -> dict[str, dict[str, Any]]:
    profiles = {"default": _frontend_profile(DEFAULT_BLE_FIRMWARE_TARGETS)}
    profiles.update(
        (device_id, _frontend_profile(targets))
        for device_id, targets in BLE_FIRMWARE_TARGETS.items()
    )
    return profiles


def _frontend_profile(targets: dict[int, BleFirmwareTarget]) -> dict[str, Any]:
    type_zero = targets.get(0, DEFAULT_BLE_FIRMWARE_TARGETS[0])
    type_one = targets.get(1, DEFAULT_BLE_FIRMWARE_TARGETS[1])
    type_two = targets.get(2)
    return {
        "type0": type_zero.label,
        "type1": type_one.label,
        "type2": type_two.label if type_two else DEFAULT_BLE_FIRMWARE_TARGETS[2].label,
        "supportsType2": type_two is not None,
    }


def ble_firmware_target_payload(file_type: int, device_type: str = "") -> dict[str, Any] | None:
    target = ble_firmware_target(file_type, device_type)
    return asdict(target) if target else None
