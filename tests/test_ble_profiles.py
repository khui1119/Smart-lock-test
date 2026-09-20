from automation.ble_profiles import (
    BLE_CAPABILITY_RESOURCE_TYPE2,
    BLE_MANUFACTURER_MODELS,
    ble_device_capabilities,
    ble_firmware_profiles_payload,
    ble_firmware_resource_supported,
    ble_firmware_target,
    mqtt_firmware_targets_payload,
    normalize_ble_device_id,
)
from automation.ble_runtime import ble_resource_requires_reconnect


def test_ble_device_aliases_and_manufacturer_models_remain_consistent():
    assert normalize_ble_device_id("L001") == "001"
    assert normalize_ble_device_id("l002") == "002"
    assert normalize_ble_device_id("K004-FP") == "004_FP"
    assert normalize_ble_device_id("L006") == "L006"
    assert BLE_MANUFACTURER_MODELS[0x0002] == ("L001", 0x30)
    assert BLE_MANUFACTURER_MODELS[0x0004] == ("L002", 0x30)
    assert BLE_MANUFACTURER_MODELS[0x0015] == ("K004_FP", 0x30)


def test_ble_firmware_targets_follow_connected_device_contract():
    expected = {
        "001": {
            0: ("蓝牙固件", "0200", "0x02", True),
            1: ("WiFi 固件", "0800", "0x08", False),
            2: ("英飞凌固件", "0900", "0x09", False),
        },
        "K004": {
            0: ("蓝牙固件", "0200", "0x02", True),
            1: ("WiFi 固件", "0900", "0x09", False),
            2: ("英触摸固件", "0800", "0x08", False),
        },
        "002": {
            0: ("前锁固件", "0200", "0x02", True),
            1: ("WiFi 固件", "0900", "0x09", False),
            2: ("后锁固件", "0800", "0x08", False),
        },
        "004_FP": {
            0: ("蓝牙固件", "0200", "0x02", True),
            1: ("WiFi 固件", "0900", "0x09", False),
        },
    }
    for device_id, targets in expected.items():
        for file_type, contract in targets.items():
            target = ble_firmware_target(file_type, device_id)
            assert target is not None
            assert (
                target.label,
                target.version_data_hex,
                target.version_tag,
                target.reconnect_after_upgrade,
            ) == contract

    assert ble_firmware_target(2, "004_FP") is None
    assert ble_firmware_resource_supported(2, "004_FP") is False
    assert ble_firmware_resource_supported(1, "004_FP") is False
    assert ble_firmware_resource_supported(2, "002") is True
    assert ble_resource_requires_reconnect(0, "001") is True
    assert ble_resource_requires_reconnect(0, "004_FP") is True
    assert ble_resource_requires_reconnect(2, "002") is False


def test_ble_capabilities_follow_automatically_detected_device_type():
    assert ble_device_capabilities("L001") == frozenset({BLE_CAPABILITY_RESOURCE_TYPE2})
    assert ble_device_capabilities("L002") == frozenset({BLE_CAPABILITY_RESOURCE_TYPE2})
    assert ble_device_capabilities("K004_FP") == frozenset()


def test_ble_firmware_profiles_payload_is_frontend_ready():
    assert ble_firmware_profiles_payload() == {
        "default": {"type0": "主设备固件", "type1": "WiFi 固件", "type2": "子设备固件", "supportsType2": True, "capabilities": ["resource.type2"]},
        "001": {"type0": "蓝牙固件", "type1": "WiFi 固件", "type2": "英飞凌固件", "supportsType2": True, "capabilities": ["resource.type2"]},
        "K004": {"type0": "蓝牙固件", "type1": "WiFi 固件", "type2": "英触摸固件", "supportsType2": True, "capabilities": ["resource.type2"]},
        "002": {"type0": "前锁固件", "type1": "WiFi 固件", "type2": "后锁固件", "supportsType2": True, "capabilities": ["resource.type2"]},
        "004_FP": {"type0": "蓝牙固件", "type1": "WiFi 固件", "type2": "子设备固件", "supportsType2": False, "capabilities": []},
    }


def test_mqtt_firmware_targets_reuse_device_firmware_names_in_mqtt_type_order():
    assert mqtt_firmware_targets_payload("001") == {
        "0": {"label": "蓝牙", "versionKey": "sysInfo.version"},
        "1": {"label": "英飞凌", "versionKey": "sysInfo.subVersion1"},
        "2": {"label": "WiFi", "versionKey": "sysInfo.subVersion2"},
    }
    assert mqtt_firmware_targets_payload("002") == {
        "0": {"label": "前锁", "versionKey": "sysInfo.version"},
        "1": {"label": "后锁", "versionKey": "sysInfo.subVersion1"},
        "2": {"label": "WiFi", "versionKey": "sysInfo.subVersion2"},
    }
    assert mqtt_firmware_targets_payload("K004")["1"]["label"] == "英触摸"
    assert mqtt_firmware_targets_payload("004_FP")["1"]["label"] == "子设备"
