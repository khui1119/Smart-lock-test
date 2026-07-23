from __future__ import annotations

from typing import Any

import ble_protocol
from automation.ble_case_data import (
    BLE_PHYSICAL_PASSWORD,
    ble_query_credential,
    ble_whitelist_record,
    hex_text,
)


def build_ble_physical_presets(base_presets: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    password = BLE_PHYSICAL_PASSWORD
    presets = {
        "whitelist.queryPhysicalPassword": {
            "command": 0x13,
            "dataHex": ble_query_credential(password, 0x00),
            "category": "白名单",
            "title": "查询机械臂测试密码",
            "internal": True,
        },
        "control.door.physical": {
            "command": 0x06,
            "tlv": [{"tag": 0x01, "value": 0x01}],
            "category": "远程控制",
            "title": "远程开关门",
            "physicalScenario": "bleRemoteDoor",
            "orderAfterCaseId": "control.unlock",
            "postDelayMs": 2000,
        },
        "whitelist.addPassword.physical": {
            "command": 0x10,
            "dataHex": ble_whitelist_record(password, 0x00, 0x00, "Robot"),
            "category": "白名单",
            "title": "新增密码并验证",
            "physicalScenario": "mqttPasswordDoor",
            "physicalPasswords": [password],
            "protocolCaseId": "whitelist.addPassword",
            "postDelayMs": 1500,
        },
        "whitelist.deletePassword.physical": {
            "command": 0x11,
            "dataHex": _delete_password_data(password),
            "category": "白名单",
            "title": "删除密码并验证失效",
            "physicalScenario": "mqttPasswordRejected",
            "physicalPasswords": [password],
            "protocolCaseId": "whitelist.deletePassword",
            "postDelayMs": 1000,
        },
        "config.autoLockOn.physical": _configuration_case(
            base_presets,
            "config.autoLockOn",
            title="开启自动关锁并验证",
            scenario="mqttAutoLock",
            physical_data={"doorInfo": {"lock": 1, "openTimeout": 10}},
        ),
        "config.autoLockOff.physical": _configuration_case(
            base_presets,
            "config.autoLockOff",
            title="关闭自动关锁并验证",
            scenario="mqttAutoLock",
            physical_data={"doorInfo": {"lock": 0, "openTimeout": 10}},
        ),
        "config.keyboardOff.physical": _configuration_case(
            base_presets,
            "config.keyboardOff",
            title="关闭键盘并验证无上报",
            scenario="mqttPasswordSilent",
            extra={"silencePolicy": "all", "silenceTimeout": 5},
        ),
        "config.keyboardOn.physical": _configuration_case(
            base_presets,
            "config.keyboardOn",
            title="开启键盘并验证开关门",
            scenario="mqttPasswordDoor",
        ),
        "config.openTimeout15s.physical": _configuration_case(
            base_presets,
            "config.openTimeout15s",
            title="设置 15 秒开门超时并验证",
            scenario="mqttOpenTimeout",
            physical_data={"doorInfo": {"openTimeout": 15}},
        ),
    }
    presets.update(_digit_presets())
    return presets


def _configuration_case(
    base_presets: dict[str, dict[str, Any]],
    protocol_case_id: str,
    *,
    title: str,
    scenario: str,
    physical_data: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        **base_presets[protocol_case_id],
        "title": title,
        "physicalScenario": scenario,
        "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
        **({"physicalData": physical_data} if physical_data else {}),
        "protocolCaseId": protocol_case_id,
        **(extra or {}),
    }


def _digit_presets() -> dict[str, dict[str, Any]]:
    data_hex = ble_protocol.ONE_KEY_UNLOCK_DATA.hex().upper()
    return {
        f"control.oneKeyUnlock.digit{digit}.physical": {
            "command": ble_protocol.ONE_KEY_UNLOCK_COMMAND,
            "dataHex": data_hex,
            "category": "远程控制",
            "title": f"数字 {digit} 一键开锁",
            "physicalScenario": "mqttBleOneKeyUnlock",
            "physicalDigit": str(digit),
            "orderAfterCaseId": "control.lock",
            "orderOffset": digit + 1,
            "postDelayMs": 2000,
        }
        for digit in range(10)
    }


def _delete_password_data(password: str) -> str:
    encoded = hex_text(password)
    return f"00{len(bytes.fromhex(encoded)):02X}{encoded}"
