"""Stable public case-catalog imports.

Large protocol definitions live in ``case_definitions``. Existing callers keep
importing this module so later catalog splits do not spread through the runner.
"""

from automation.case_definitions import (
    BLE_CASE_DEPENDENCIES,
    BLE_EVENT_PRESETS,
    BLE_PASSWORD_VARIANT_CASES,
    BLE_PRESETS,
    BLE_RESOURCE_FILE_TYPES,
    BLE_SUITE_PROTOCOL,
    CASE_DEPENDENCIES,
    CASE_META,
    CASE_RUN_ORDER,
    COMMAND_PRESETS,
    DANGEROUS_PRESETS,
    MQTT_SUITE_PROTOCOL,
    SAFE_BATCH_PRESETS,
    UPGRADE_ABNORMAL_TYPE_VARIANTS,
    UPGRADE_TYPE_NAMES,
    ble_firmware_resource_label,
    ble_firmware_resource_supported,
    is_dangerous_ble_preset,
    list_ble_cases,
    list_cases,
    mqtt_case_suites,
    normalize_ble_device_id,
    permission_data,
    physical_permission_preset,
)

__all__ = [
    "BLE_CASE_DEPENDENCIES",
    "BLE_EVENT_PRESETS",
    "BLE_PASSWORD_VARIANT_CASES",
    "BLE_PRESETS",
    "BLE_RESOURCE_FILE_TYPES",
    "BLE_SUITE_PROTOCOL",
    "CASE_DEPENDENCIES",
    "CASE_META",
    "CASE_RUN_ORDER",
    "COMMAND_PRESETS",
    "DANGEROUS_PRESETS",
    "MQTT_SUITE_PROTOCOL",
    "SAFE_BATCH_PRESETS",
    "UPGRADE_ABNORMAL_TYPE_VARIANTS",
    "UPGRADE_TYPE_NAMES",
    "ble_firmware_resource_label",
    "ble_firmware_resource_supported",
    "is_dangerous_ble_preset",
    "list_ble_cases",
    "list_cases",
    "mqtt_case_suites",
    "normalize_ble_device_id",
    "permission_data",
    "physical_permission_preset",
]
