from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class BleFirmwareTarget:
    label: str
    version_data_hex: str
    version_tag: str
    reconnect_after_upgrade: bool


@dataclass(frozen=True)
class BleDeviceProfile:
    firmware_targets: Mapping[int, BleFirmwareTarget]
    capabilities: frozenset[str] = frozenset()


BLE_CAPABILITY_RESOURCE_TYPE2 = "resource.type2"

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

DEFAULT_BLE_DEVICE_PROFILE = BleDeviceProfile(
    firmware_targets=DEFAULT_BLE_FIRMWARE_TARGETS,
    capabilities=frozenset({BLE_CAPABILITY_RESOURCE_TYPE2}),
)

BLE_DEVICE_PROFILES = {
    "001": BleDeviceProfile(
        firmware_targets={
            0: BleFirmwareTarget("蓝牙固件", "0200", "0x02", True),
            1: BleFirmwareTarget("WiFi 固件", "0800", "0x08", False),
            2: BleFirmwareTarget("英飞凌固件", "0900", "0x09", False),
        },
        capabilities=frozenset({BLE_CAPABILITY_RESOURCE_TYPE2}),
    ),
    "K004": BleDeviceProfile(
        firmware_targets={
            0: BleFirmwareTarget("蓝牙固件", "0200", "0x02", True),
            1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
            2: BleFirmwareTarget("英触摸固件", "0800", "0x08", False),
        },
        capabilities=frozenset({BLE_CAPABILITY_RESOURCE_TYPE2}),
    ),
    "002": BleDeviceProfile(
        firmware_targets={
            0: BleFirmwareTarget("前锁固件", "0200", "0x02", True),
            1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
            # The rear lock reboots after a type-2 upgrade.  The runtime must
            # complete its disconnect/scan/authentication wait before querying
            # the new version or sending any subsequent command.
            2: BleFirmwareTarget("后锁固件", "0800", "0x08", True),
        },
        capabilities=frozenset({BLE_CAPABILITY_RESOURCE_TYPE2}),
    ),
    "004_FP": BleDeviceProfile(
        firmware_targets={
            0: BleFirmwareTarget("蓝牙固件", "0200", "0x02", True),
            1: BleFirmwareTarget("WiFi 固件", "0900", "0x09", False),
        },
    ),
}

BLE_FIRMWARE_TARGETS = {
    device_id: profile.firmware_targets
    for device_id, profile in BLE_DEVICE_PROFILES.items()
}

MQTT_FIRMWARE_RESOURCE_TYPES = {0: 0, 1: 2, 2: 1}
MQTT_FIRMWARE_VERSION_KEYS = {
    0: "sysInfo.version",
    1: "sysInfo.subVersion1",
    2: "sysInfo.subVersion2",
}


def normalize_ble_device_id(device_type: str) -> str:
    normalized = str(device_type or "").strip().upper().replace("-", "_")
    return BLE_DEVICE_ALIASES.get(normalized, normalized)


def ble_device_profile(device_type: str = "") -> BleDeviceProfile:
    device_id = normalize_ble_device_id(device_type)
    return BLE_DEVICE_PROFILES.get(device_id, DEFAULT_BLE_DEVICE_PROFILE)


def ble_device_capabilities(device_type: str = "") -> frozenset[str]:
    return ble_device_profile(device_type).capabilities


def ble_firmware_target(file_type: int, device_type: str = "") -> BleFirmwareTarget | None:
    resource_type = int(file_type)
    return ble_device_profile(device_type).firmware_targets.get(resource_type)


def ble_firmware_resource_label(file_type: int, device_type: str) -> str:
    target = ble_firmware_target(file_type, device_type)
    if target:
        return target.label
    return {0: "主设备固件", 1: "WiFi 固件", 2: "子设备固件"}.get(int(file_type), "固件")


def mqtt_firmware_targets_payload(device_type: str = "") -> dict[str, dict[str, str]]:
    """Return MQTT upgrade labels in protocol type=0/1/2 order."""
    targets: dict[str, dict[str, str]] = {}
    for mqtt_type, resource_type in MQTT_FIRMWARE_RESOURCE_TYPES.items():
        label = ble_firmware_resource_label(resource_type, device_type)
        targets[str(mqtt_type)] = {
            "label": label.removesuffix("固件").strip(),
            "versionKey": MQTT_FIRMWARE_VERSION_KEYS[mqtt_type],
        }
    return targets


def ble_firmware_resource_supported(file_type: int, device_type: str) -> bool:
    return ble_firmware_target(file_type, device_type) is not None


def ble_firmware_profiles_payload() -> dict[str, dict[str, Any]]:
    profiles = {"default": _frontend_profile(DEFAULT_BLE_DEVICE_PROFILE)}
    profiles.update(
        (device_id, _frontend_profile(profile))
        for device_id, profile in BLE_DEVICE_PROFILES.items()
    )
    return profiles


def _frontend_profile(profile: BleDeviceProfile) -> dict[str, Any]:
    targets = profile.firmware_targets
    type_zero = targets.get(0, DEFAULT_BLE_FIRMWARE_TARGETS[0])
    type_one = targets.get(1, DEFAULT_BLE_FIRMWARE_TARGETS[1])
    type_two = targets.get(2)
    return {
        "type0": type_zero.label,
        "type1": type_one.label,
        "type2": type_two.label if type_two else DEFAULT_BLE_FIRMWARE_TARGETS[2].label,
        "supportsType2": type_two is not None,
        "capabilities": sorted(profile.capabilities),
    }


def ble_firmware_target_payload(file_type: int, device_type: str = "") -> dict[str, Any] | None:
    target = ble_firmware_target(file_type, device_type)
    return asdict(target) if target else None
