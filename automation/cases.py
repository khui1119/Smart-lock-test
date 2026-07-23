from __future__ import annotations

from typing import Any

BLE_RESOURCE_FILE_TYPES: dict[int, str] = {
    0: "0x00 主设备固件",
    2: "0x02 子设备固件",
    3: "0x03 开机音频",
    4: "0x04 开锁音频",
    5: "0x05 关锁音频",
    6: "0x06 MQTT Root CA",
    7: "0x07 MQTT Client Cert",
    8: "0x08 MQTT Private Key",
    9: "0x09 HTTPS Root CA",
    10: "0x0A HTTPS Client Cert",
    11: "0x0B HTTPS Private Key",
}


def normalize_ble_device_id(device_type: str) -> str:
    normalized = str(device_type or "").strip().upper().replace("-", "_")
    aliases = {
        "001": "001",
        "L001": "001",
        "002": "002",
        "L002": "002",
        "004_FP": "004_FP",
        "K004_FP": "004_FP",
    }
    return aliases.get(normalized, normalized)


def ble_firmware_resource_label(file_type: int, device_type: str) -> str:
    device_id = normalize_ble_device_id(device_type)
    labels = {
        ("001", 0): "蓝牙固件",
        ("001", 2): "英飞凌固件",
        ("002", 0): "前锁固件",
        ("002", 2): "后锁固件",
        ("004_FP", 0): "蓝牙固件",
    }
    return labels.get((device_id, int(file_type)), "主设备固件" if int(file_type) == 0 else "子设备固件")


def ble_firmware_resource_supported(file_type: int, device_type: str) -> bool:
    return not (normalize_ble_device_id(device_type) == "004_FP" and int(file_type) == 2)


def hex_text(value: str) -> str:
    return value.encode("utf-8").hex().upper()


def ble_whitelist_record(credential: str, credential_type: int = 0, source: int = 0, name: str = "") -> str:
    credential_hex = hex_text(credential)
    name_hex = hex_text(name)
    return (
        "0000000000"  # 生效时间：任意
        "0000000000"  # 失效时间：任意
        "00"  # 周重复：不限制
        "000000000000"  # 时段1：任意
        "000000000000"  # 时段2：任意
        "000000000000"  # 时段3：任意
        "0000"  # 次数：不限
        "00"  # 循环使能：不启用
        f"{credential_type:02X}"
        f"{source:02X}"
        f"{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"
        f"{len(bytes.fromhex(name_hex)):02X}{name_hex}"
    )


def ble_query_credential(credential: str = "", credential_type: int = 0xFF) -> str:
    credential_hex = hex_text(credential)
    return f"0000{credential_type:02X}{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"


def ble_access_record_filter(credential: str = "", credential_type: int = 0xFF, name: str = "") -> str:
    credential_hex = hex_text(credential)
    name_hex = hex_text(name)
    return (
        f"0000{credential_type:02X}{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"
        f"{len(bytes.fromhex(name_hex)):02X}{name_hex}"
        "0000000000"
        "0000000000"
    )


BLE_PASSWORD_PRIMARY = "TESTPWD001"
BLE_PASSWORD_UPDATED = "TESTPWD002"
BLE_PASSWORD_REPLACED = "TESTPWD003"


BLE_PRESETS: dict[str, dict[str, Any]] = {
    "devInfo.queryStatus": {"command": 0x01, "dataHex": "0100", "category": "设备信息", "title": "查询设备状态"},
    "devInfo.queryVersion": {"command": 0x01, "dataHex": "0200", "category": "设备信息", "title": "查询设备版本"},
    "devInfo.queryBindStatus": {"command": 0x01, "dataHex": "0500", "category": "设备信息", "title": "查询绑定状态"},
    "devInfo.queryLockStatus": {"command": 0x01, "dataHex": "0600", "category": "设备信息", "title": "查询锁体状态"},
    "devInfo.queryMac": {"command": 0x01, "dataHex": "0700", "category": "设备信息", "title": "查询 MAC"},
    "devInfo.querySubVersion": {"command": 0x01, "dataHex": "0800", "category": "设备信息", "title": "查询子设备版本"},
    "devInfo.querySubVersion2": {"command": 0x01, "dataHex": "0900", "category": "设备信息", "title": "查询子设备版本 2"},
    "devInfo.queryBattery": {"command": 0x01, "dataHex": "0B00", "category": "设备信息", "title": "查询电池电量"},
    "devInfo.queryReleaseTime": {"command": 0x01, "dataHex": "1000", "category": "设备信息", "title": "查询固件发布时间"},
    "devInfo.queryDoorStatus": {"command": 0x01, "dataHex": "0D00", "category": "设备信息", "title": "查询门状态"},
    "devInfo.queryAll": {"command": 0x01, "dataHex": "0100020005000600070008000B000D00", "category": "设备信息", "title": "查询常用设备信息"},
    "bind.unbindAll": {"command": 0x02, "tlv": [{"tag": 0x01, "value": 0x00}], "category": "设备绑定", "title": "解绑所有", "dangerous": True},
    "bind.registerPassword": {"command": 0x02, "tlv": [{"tag": 0x02, "value": "666555"}], "category": "设备绑定", "title": "绑定注册密码", "dangerous": True},
    "calibrate.startBolt": {"command": 0x05, "tlv": [{"tag": 0x02, "value": 0x01}], "category": "设备校准", "title": "开始锁舌校准", "dangerous": True},
    "calibrate.readLockedPosition": {"command": 0x05, "tlv": [{"tag": 0x02, "value": 0x02}], "category": "设备校准", "title": "读取关锁位置"},
    "calibrate.readUnlockedPosition": {"command": 0x05, "tlv": [{"tag": 0x02, "value": 0x03}], "category": "设备校准", "title": "读取开锁位置"},
    "calibrate.timeout10s": {"command": 0x05, "tlv": [{"tag": 0x01, "value": 10}], "category": "设备校准", "title": "设置校准超时 10 秒", "dangerous": True},
    "control.unlock": {"command": 0x06, "tlv": [{"tag": 0x01, "value": 0x01}], "category": "远程控制", "title": "远程开锁", "dangerous": True},
    "control.lock": {"command": 0x06, "tlv": [{"tag": 0x01, "value": 0x02}], "category": "远程控制", "title": "远程落锁", "dangerous": True},
    "control.cancel": {"command": 0x06, "tlv": [{"tag": 0x04, "value": 0x01}], "category": "远程控制", "title": "取消控制", "dangerous": True},
    "control.queryResult": {"command": 0x06, "tlv": [{"tag": 0x03, "valueHex": ""}], "category": "远程控制", "title": "查询控制结果"},
    "config.querySound": {"command": 0x07, "tlv": [{"tag": 0x02, "valueHex": ""}], "category": "设备配置", "title": "查询锁声音"},
    "config.querySn": {"command": 0x07, "tlv": [{"tag": 0x01, "valueHex": ""}], "category": "设备配置", "title": "查询设备 SN"},
    "config.soundOn": {"command": 0x07, "tlv": [{"tag": 0x02, "value": 0x01}], "category": "设备配置", "title": "打开锁声音", "dangerous": True},
    "config.soundOff": {"command": 0x07, "tlv": [{"tag": 0x02, "value": 0x00}], "category": "设备配置", "title": "关闭锁声音", "dangerous": True},
    "config.queryAutoUnlock": {"command": 0x07, "tlv": [{"tag": 0x03, "valueHex": ""}], "category": "设备配置", "title": "查询自动开锁"},
    "config.autoUnlockOn": {"command": 0x07, "tlv": [{"tag": 0x03, "value": 0x01}], "category": "设备配置", "title": "开启自动开锁", "dangerous": True},
    "config.autoUnlockOff": {"command": 0x07, "tlv": [{"tag": 0x03, "value": 0x00}], "category": "设备配置", "title": "关闭自动开锁", "dangerous": True},
    "config.queryAutoLock": {"command": 0x07, "tlv": [{"tag": 0x04, "valueHex": ""}], "category": "设备配置", "title": "查询自动落锁"},
    "config.autoLockOn": {"command": 0x07, "tlv": [{"tag": 0x04, "value": 0x01}], "category": "设备配置", "title": "开启自动落锁", "dangerous": True},
    "config.autoLockOff": {"command": 0x07, "tlv": [{"tag": 0x04, "value": 0x00}], "category": "设备配置", "title": "关闭自动落锁", "dangerous": True},
    "config.queryKeyboard": {"command": 0x07, "tlv": [{"tag": 0x05, "valueHex": ""}], "category": "设备配置", "title": "查询键盘启用"},
    "config.keyboardOn": {"command": 0x07, "tlv": [{"tag": 0x05, "value": 0x01}], "category": "设备配置", "title": "启用键盘", "dangerous": True},
    "config.keyboardOff": {"command": 0x07, "tlv": [{"tag": 0x05, "value": 0x00}], "category": "设备配置", "title": "禁用键盘", "dangerous": True},
    "config.setTime": {"command": 0x07, "tlv": [{"tag": 0x06, "valueHex": "00C7A56500"}], "category": "设备配置", "title": "配置设备时间", "dangerous": True},
    "config.queryTime": {"command": 0x07, "tlv": [{"tag": 0x06, "valueHex": ""}], "category": "设备配置", "title": "查询设备时间"},
    "config.setTimezoneEast8": {"command": 0x07, "tlv": [{"tag": 0x07, "value": 0x08}], "category": "设备配置", "title": "配置东八区", "dangerous": True},
    "config.queryTimezone": {"command": 0x07, "tlv": [{"tag": 0x07, "valueHex": ""}], "category": "设备配置", "title": "查询设备时区"},
    "config.queryBleAdvertise": {"command": 0x07, "tlv": [{"tag": 0x08, "valueHex": ""}], "category": "设备配置", "title": "查询蓝牙广播间隔"},
    "config.queryAlerts": {"command": 0x07, "tlv": [{"tag": 0x14, "valueHex": ""}], "category": "设备配置", "title": "查询告警开关"},
    "config.alertsOn": {"command": 0x07, "tlv": [{"tag": 0x14, "value": 0x01}], "category": "设备配置", "title": "开启告警", "dangerous": True},
    "config.alertsOff": {"command": 0x07, "tlv": [{"tag": 0x14, "value": 0x00}], "category": "设备配置", "title": "关闭告警", "dangerous": True},
    "config.queryOpenTimeout": {"command": 0x07, "tlv": [{"tag": 0x15, "valueHex": ""}], "category": "设备配置", "title": "查询开门超时时长"},
    "config.openTimeout15s": {"command": 0x07, "tlv": [{"tag": 0x15, "valueHex": "0F00"}], "category": "设备配置", "title": "配置开门超时 15 秒", "dangerous": True},
    "config.autoLockDelay30s": {"command": 0x07, "tlv": [{"tag": 0x04, "valueHex": "0130750000"}], "category": "设备配置", "title": "配置自动落锁 30 秒", "dangerous": True},
    "rssi.query": {"command": 0x08, "dataHex": "", "category": "蓝牙信号", "title": "获取蓝牙 RSSI"},
    "whitelist.addPassword": {"command": 0x10, "dataHex": ble_whitelist_record("123456", 0x00, 0x00, "Test"), "category": "白名单", "title": "添加密码白名单", "dangerous": True},
    "whitelist.addBluetooth": {"command": 0x10, "dataHex": ble_whitelist_record("1234567890", 0x02, 0x00, "BLE"), "category": "白名单", "title": "添加蓝牙白名单", "dangerous": True},
    "whitelist.addFingerprint": {"command": 0x10, "dataHex": ble_whitelist_record("", 0x03, 0x01, ""), "category": "白名单", "title": "发起指纹白名单录入", "dangerous": True},
    "whitelist.deletePassword": {"command": 0x11, "dataHex": f"00{len(hex_text('123456')) // 2:02X}{hex_text('123456')}", "category": "白名单", "title": "删除密码白名单", "dangerous": True},
    "whitelist.deleteFingerprint": {"command": 0x11, "dataHex": "0300", "category": "白名单", "title": "删除所有指纹白名单", "dangerous": True},
    "whitelist.deleteAll": {"command": 0x11, "dataHex": "FF00", "category": "白名单", "title": "删除所有白名单", "dangerous": True},
    "whitelist.updatePassword": {"command": 0x12, "dataHex": ble_whitelist_record("654321", 0x00, 0x00, "Test"), "category": "白名单", "title": "更新密码白名单", "dangerous": True},
    "whitelist.queryAll": {"command": 0x13, "dataHex": ble_query_credential("", 0xFF), "category": "白名单", "title": "查询全部白名单"},
    "whitelist.queryPassword": {"command": 0x13, "dataHex": ble_query_credential("123456", 0x00), "category": "白名单", "title": "查询密码白名单"},
    "whitelist.queryBluetooth": {"command": 0x13, "dataHex": ble_query_credential("1234567890", 0x02), "category": "白名单", "title": "查询蓝牙白名单"},
    "whitelist.queryFingerprint": {"command": 0x13, "dataHex": ble_query_credential("", 0x03), "category": "白名单", "title": "查询指纹白名单"},
    "whitelist.replacePassword": {"command": 0x18, "dataHex": f"{len(hex_text('123456')) // 2:02X}{hex_text('123456')}{ble_whitelist_record('135790', 0x00, 0x00, 'Test')}", "category": "白名单", "title": "替换密码白名单", "dangerous": True},
    "whitelist.cancelEnroll": {"command": 0x1B, "dataHex": "", "category": "白名单", "title": "取消白名单录入", "dangerous": True},
    "access.queryRecords": {"command": 0x14, "dataHex": ble_access_record_filter(), "category": "通行记录", "title": "查询通行记录"},
    "access.queryBluetoothRecords": {"command": 0x14, "dataHex": ble_access_record_filter("1234567890", 0x02), "category": "通行记录", "title": "按蓝牙凭证查询通行记录"},
    "access.deleteRecords": {"command": 0x15, "dataHex": ble_access_record_filter(), "category": "通行记录", "title": "清空通行记录", "dangerous": True},
    "net.queryWifiMqtt": {"command": 0x17, "dataHex": "", "category": "配网/MQTT", "title": "查询 WiFi 和 MQTT 配置"},
    "net.configWifiMqtt": {"command": 0x17, "tlv": [{"tag": 0x01, "value": 0x00}, {"tag": 0x02, "value": "QA-WIFI"}, {"tag": 0x03, "value": "password"}, {"tag": 0x04, "value": 0x00}, {"tag": 0x05, "value": "broker.example.com"}, {"tag": 0x06, "valueHex": "5B07"}, {"tag": 0x08, "value": "admin"}, {"tag": 0x09, "value": "password"}, {"tag": 0x0A, "value": 0x00}, {"tag": 0x0B, "valueHex": "3C00"}, {"tag": 0x0C, "value": 0x00}], "category": "配网/MQTT", "title": "配置 WiFi 和 MQTT", "dangerous": True},
    "net.configMqttHost": {"command": 0x17, "tlv": [{"tag": 0x05, "value": "broker.example.com"}, {"tag": 0x06, "valueHex": "5B07"}, {"tag": 0x08, "value": "admin"}, {"tag": 0x09, "value": "password"}, {"tag": 0x0A, "value": 0x00}], "category": "配网/MQTT", "title": "配置 MQTT 地址", "dangerous": True},
    "wifi.scanOn": {"command": 0x19, "dataHex": "01", "category": "WiFi", "title": "开启 WiFi 扫描"},
    "wifi.scanOff": {"command": 0x19, "dataHex": "00", "category": "WiFi", "title": "关闭 WiFi 扫描"},
    "wifi.list": {"command": 0x1A, "dataHex": "", "category": "WiFi", "title": "获取 WiFi 列表"},
    "wifi.listStrong": {"command": 0x1A, "dataHex": "C4", "category": "WiFi", "title": "获取 RSSI 大于 -60dBm 的 WiFi 列表"},
    "event.ack": {"command": 0x70, "dataHex": "", "category": "事件上报", "title": "事件上报应答"},
    "resource.queryResume": {"command": 0xA3, "category": "资源传输", "title": "资源传输 0：查询续传点", "dangerous": True, "control": 0},
    "resource.init": {"command": 0xA3, "category": "资源传输", "title": "资源传输 1：初始化", "dangerous": True, "control": 1},
    "resource.pushPacket": {"command": 0xA3, "category": "资源传输", "title": "资源传输 2：发送数据包", "dangerous": True, "control": 2},
    "resource.finish": {"command": 0xA3, "category": "资源传输", "title": "资源传输 3：结束校验", "dangerous": True, "control": 3},
    "restore.factoryConfig": {"command": 0xB0, "tlv": [{"tag": 0x01, "value": 0x01}], "category": "设备恢复", "title": "设备重置", "dangerous": True},
    "restore.reboot": {
        "command": 0xB0,
        "tlv": [{"tag": 0x01, "value": 0x02}],
        "category": "设备恢复",
        "title": "设备重启",
        "dangerous": True,
        "reconnectAfterCommand": True,
        "reconnectTimeout": 90,
    },
    "restore.voltageCompensation": {"command": 0xB1, "dataHex": "", "category": "设备恢复", "title": "电压补偿重新校准", "dangerous": True},
    "restore.currentCompensation": {"command": 0xB2, "dataHex": "", "category": "设备恢复", "title": "电流补偿重新校准", "dangerous": True},
    "restore.queryVoltageCurrent": {"command": 0xB3, "dataHex": "", "category": "设备恢复", "title": "查询当前电压电流"},
}

for _legacy_resource_case in ("event.ack", "resource.queryResume", "resource.init", "resource.pushPacket", "resource.finish"):
    BLE_PRESETS.pop(_legacy_resource_case, None)

for _removed_ble_case in (
    "bind.unbindAll",
    "bind.registerPassword",
    "calibrate.startBolt",
    "calibrate.timeout10s",
    "control.cancel",
    "control.queryResult",
    "whitelist.addBluetooth",
    "whitelist.addFingerprint",
    "whitelist.deleteFingerprint",
    "whitelist.deleteAll",
    "whitelist.queryAll",
    "whitelist.queryBluetooth",
    "whitelist.queryFingerprint",
    "whitelist.cancelEnroll",
    "access.queryBluetoothRecords",
    "net.configMqttHost",
    "restore.voltageCompensation",
    "restore.currentCompensation",
):
    BLE_PRESETS.pop(_removed_ble_case, None)

for _internal_ble_case in ("calibrate.readLockedPosition", "calibrate.readUnlockedPosition"):
    if _internal_ble_case in BLE_PRESETS:
        BLE_PRESETS[_internal_ble_case]["internal"] = True

BLE_PRESETS["devInfo.queryNetworkState"] = {
    "command": 0x01,
    "dataHex": "0400",
    "category": "Device info",
    "title": "Query network/MQTT state",
}
BLE_PRESETS["whitelist.addPassword"].update(
    {"dataHex": ble_whitelist_record(BLE_PASSWORD_PRIMARY, 0x00, 0x00, "Test")}
)
BLE_PRESETS["whitelist.deletePassword"].update(
    {"dataHex": f"00{len(hex_text(BLE_PASSWORD_PRIMARY)) // 2:02X}{hex_text(BLE_PASSWORD_PRIMARY)}"}
)
BLE_PRESETS["whitelist.updatePassword"].update(
    {"dataHex": ble_whitelist_record(BLE_PASSWORD_PRIMARY, 0x00, 0x00, "Upd")}
)
BLE_PRESETS["whitelist.queryPassword"].update(
    {"dataHex": ble_query_credential(BLE_PASSWORD_PRIMARY, 0x00)}
)
BLE_PRESETS["whitelist.queryUpdatedPassword"] = {
    "command": 0x13,
    "dataHex": ble_query_credential(BLE_PASSWORD_UPDATED, 0x00),
    "category": "白名单",
    "title": "查询更新后的密码白名单",
    "internal": True,
}
BLE_PRESETS["whitelist.queryReplacedPassword"] = {
    "command": 0x13,
    "dataHex": ble_query_credential(BLE_PASSWORD_REPLACED, 0x00),
    "category": "白名单",
    "title": "查询替换后的密码白名单",
    "internal": True,
}
BLE_PRESETS["whitelist.replacePassword"].update(
    {
        "dataHex": (
            f"{len(hex_text(BLE_PASSWORD_PRIMARY)) // 2:02X}{hex_text(BLE_PASSWORD_PRIMARY)}"
            f"{ble_whitelist_record(BLE_PASSWORD_REPLACED, 0x00, 0x00, 'Test')}"
        )
    }
)

BLE_PHYSICAL_PASSWORD = "123456"
BLE_PRESETS["whitelist.queryPhysicalPassword"] = {
    "command": 0x13,
    "dataHex": ble_query_credential(BLE_PHYSICAL_PASSWORD, 0x00),
    "category": "机械臂物理闭环",
    "title": "查询机械臂测试密码",
    "internal": True,
}
BLE_PRESETS["control.door.physical"] = {
    "command": 0x06,
    "tlv": [{"tag": 0x01, "value": 0x01}],
    "category": "机械臂物理闭环",
    "title": "远程开关门",
    "physicalScenario": "bleRemoteDoor",
    "postDelayMs": 2000,
    "runOrder": 7000,
}
BLE_PRESETS["whitelist.addPassword.physical"] = {
    "command": 0x10,
    "dataHex": ble_whitelist_record(BLE_PHYSICAL_PASSWORD, 0x00, 0x00, "Robot"),
    "category": "机械臂物理闭环",
    "title": "新增密码并验证",
    "physicalScenario": "mqttPasswordDoor",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "protocolCaseId": "whitelist.addPassword",
    "postDelayMs": 1500,
    "runOrder": 7010,
}
BLE_PRESETS["whitelist.deletePassword.physical"] = {
    "command": 0x11,
    "dataHex": f"00{len(hex_text(BLE_PHYSICAL_PASSWORD)) // 2:02X}{hex_text(BLE_PHYSICAL_PASSWORD)}",
    "category": "机械臂物理闭环",
    "title": "删除密码并验证失效",
    "physicalScenario": "mqttPasswordRejected",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "protocolCaseId": "whitelist.deletePassword",
    "postDelayMs": 1000,
    "runOrder": 7020,
}
BLE_PRESETS["config.autoLockOn.physical"] = {
    **BLE_PRESETS["config.autoLockOn"],
    "category": "机械臂物理闭环",
    "title": "开启自动关锁并验证",
    "physicalScenario": "mqttAutoLock",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "physicalData": {"doorInfo": {"lock": 1, "openTimeout": 10}},
    "protocolCaseId": "config.autoLockOn",
    "runOrder": 7030,
}
BLE_PRESETS["config.autoLockOff.physical"] = {
    **BLE_PRESETS["config.autoLockOff"],
    "category": "机械臂物理闭环",
    "title": "关闭自动关锁并验证",
    "physicalScenario": "mqttAutoLock",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "physicalData": {"doorInfo": {"lock": 0, "openTimeout": 10}},
    "protocolCaseId": "config.autoLockOff",
    "runOrder": 7040,
}
BLE_PRESETS["config.keyboardOff.physical"] = {
    **BLE_PRESETS["config.keyboardOff"],
    "category": "机械臂物理闭环",
    "title": "关闭键盘并验证无上报",
    "physicalScenario": "mqttPasswordSilent",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "silencePolicy": "all",
    "silenceTimeout": 5,
    "protocolCaseId": "config.keyboardOff",
    "runOrder": 7050,
}
BLE_PRESETS["config.keyboardOn.physical"] = {
    **BLE_PRESETS["config.keyboardOn"],
    "category": "机械臂物理闭环",
    "title": "开启键盘并验证开关门",
    "physicalScenario": "mqttPasswordDoor",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "protocolCaseId": "config.keyboardOn",
    "runOrder": 7060,
}
BLE_PRESETS["config.openTimeout15s.physical"] = {
    **BLE_PRESETS["config.openTimeout15s"],
    "category": "机械臂物理闭环",
    "title": "设置 15 秒开门超时并验证",
    "physicalScenario": "mqttOpenTimeout",
    "physicalPasswords": [BLE_PHYSICAL_PASSWORD],
    "physicalData": {"doorInfo": {"openTimeout": 15}},
    "protocolCaseId": "config.openTimeout15s",
    "runOrder": 7070,
}
for _digit in range(10):
    BLE_PRESETS[f"control.oneKeyUnlock.digit{_digit}.physical"] = {
        "command": 0x06,
        "dataHex": "02020500040B426C6554657374546F6F6C",
        "category": "机械臂物理闭环",
        "title": f"数字 {_digit} 一键开锁",
        "physicalScenario": "mqttBleOneKeyUnlock",
        "physicalDigit": str(_digit),
        "postDelayMs": 2000,
        "runOrder": 7100 + _digit,
    }

for _resource_type, _resource_label in BLE_RESOURCE_FILE_TYPES.items():
    BLE_PRESETS[f"resource.type{_resource_type}.full"] = {
        "command": 0xA4,
        "category": "资源传输",
        "title": f"资源传输完整流程：{_resource_label}",
        "dangerous": True,
        "resourceFlow": True,
        "fileType": _resource_type,
    }

BLE_CASE_TIMING: dict[str, dict[str, int]] = {
    "control.unlock": {"verificationDelayMs": 8000, "postDelayMs": 1000},
    "control.lock": {"verificationDelayMs": 8000, "postDelayMs": 1000},
    "control.cancel": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "calibrate.startBolt": {"verificationDelayMs": 3000, "postDelayMs": 1000},
    "calibrate.timeout10s": {"verificationDelayMs": 500, "postDelayMs": 500},
    "config.setTime": {"verificationDelayMs": 800, "postDelayMs": 300},
    "config.setTimezoneEast8": {"verificationDelayMs": 800, "postDelayMs": 300},
    "config.soundOn": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.soundOff": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.autoUnlockOn": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.autoUnlockOff": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.autoLockOn": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.autoLockOff": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.autoLockDelay30s": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.keyboardOn": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.keyboardOff": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.alertsOn": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.alertsOff": {"verificationDelayMs": 600, "postDelayMs": 300},
    "config.openTimeout15s": {"verificationDelayMs": 600, "postDelayMs": 300},
    "whitelist.addPassword": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "whitelist.addBluetooth": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "whitelist.addFingerprint": {"verificationDelayMs": 3000, "postDelayMs": 1000},
    "whitelist.deletePassword": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "whitelist.deleteFingerprint": {"verificationDelayMs": 8000, "postDelayMs": 500},
    "whitelist.deleteAll": {"verificationDelayMs": 8000, "postDelayMs": 500},
    "whitelist.updatePassword": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "whitelist.replacePassword": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "whitelist.cancelEnroll": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "access.deleteRecords": {"verificationDelayMs": 1000, "postDelayMs": 500},
    "net.configWifiMqtt": {"verificationDelayMs": 1500, "postDelayMs": 500},
    "net.configMqttHost": {"verificationDelayMs": 1500, "postDelayMs": 500},
    "wifi.scanOn": {"verificationDelayMs": 800, "postDelayMs": 500},
    "wifi.scanOff": {"verificationDelayMs": 800, "postDelayMs": 500},
}

for _timing_case, _timing in BLE_CASE_TIMING.items():
    if _timing_case in BLE_PRESETS:
        BLE_PRESETS[_timing_case].update(_timing)


BLE_EVENT_PRESETS: dict[str, dict[str, Any]] = {
    "event.any": {"command": -1, "category": "设备主动上报", "title": "任意 BLE Notify 上报", "direction": "event"},
    "event.access": {"command": 0x16, "category": "设备主动上报", "title": "通行记录上报", "direction": "event"},
    "event.alarm": {"command": 0x70, "category": "设备主动上报", "title": "事件/告警上报", "direction": "event"},
}


def permission_data(code: str, repeat: int = 0, **extra: Any) -> dict[str, Any]:
    data = {
        "type": 0,
        "code": code,
        "repeat": repeat,
    }
    data.update(extra)
    return data


PERMISSION_CODES = {
    "password": "133456",
    "effectiveTime": "654321",
    "count": "654322",
    "period": "654323",
    "week": "654324",
    "period2": "654327",
    "period3": "654328",
    "combined": "654329",
}

PERIODIC_PERMISSION_CODES = [
    PERMISSION_CODES["effectiveTime"],
    PERMISSION_CODES["count"],
    PERMISSION_CODES["period"],
    PERMISSION_CODES["period2"],
    PERMISSION_CODES["period3"],
    PERMISSION_CODES["week"],
    PERMISSION_CODES["combined"],
]

PERMISSION_PASSWORD = permission_data(PERMISSION_CODES["password"])
PERMISSION_EFFECTIVE_TIME = permission_data(
    PERMISSION_CODES["effectiveTime"],
    0,
    beginTime=1780987745,
    endTime=1780988100,
)
PERMISSION_COUNT = permission_data(
    PERMISSION_CODES["count"],
    16,
    times=3,
)
PERMISSION_PERIOD = permission_data(
    PERMISSION_CODES["period"],
    2,
    timePeriodBegin1=30600,
    timePeriodEnd1=66600,
)
PERMISSION_PERIOD_2 = permission_data(
    PERMISSION_CODES["period2"],
    4,
    timePeriodBegin2=32400,
    timePeriodEnd2=43200,
)
PERMISSION_PERIOD_3 = permission_data(
    PERMISSION_CODES["period3"],
    8,
    timePeriodBegin3=50400,
    timePeriodEnd3=61200,
)
PERMISSION_WEEK = permission_data(
    PERMISSION_CODES["week"],
    1,
    weekRepeat=127,
)
PERMISSION_COMBINED = permission_data(
    PERMISSION_CODES["combined"],
    31,
    beginTime=1780987745,
    endTime=1780988100,
    weekRepeat=127,
    timePeriodBegin1=28800,
    timePeriodEnd1=36000,
    timePeriodBegin2=43200,
    timePeriodEnd2=50400,
    timePeriodBegin3=64800,
    timePeriodEnd3=72000,
    times=3,
)


def cfg(section: str, key: str, value: Any) -> dict[str, Any]:
    return {section: {key: value}}


def physical_permission_preset(
    data: dict[str, Any],
    kind: str,
    boundary: str = "all",
) -> dict[str, Any]:
    """Create a full-flow password case for one rule boundary or a compound sequence."""
    return {
        "direction": "command",
        "cmd": "insertPermission",
        "data": dict(data),
        "physicalScenario": "mqttPasswordDoor",
        "physicalPasswords": [str(data["code"])],
        "physicalPermissionKind": kind,
        "physicalPermissionBoundary": boundary,
    }


COMMAND_PRESETS: dict[str, dict[str, Any]] = {
    "getConfig": {"direction": "command", "data": None},
    "getConfig.sysInfo": {"direction": "command", "cmd": "getConfig", "data": "sysInfo"},
    "getConfig.netInfo": {"direction": "command", "cmd": "getConfig", "data": "netInfo"},
    "getConfig.mqttInfo": {"direction": "command", "cmd": "getConfig", "data": "mqttInfo"},
    "getConfig.doorInfo": {"direction": "command", "cmd": "getConfig", "data": "doorInfo"},
    "getConfig.empty": {"direction": "command", "cmd": "getConfig", "data": "", "allowInvalid": True, "expectedCode": "000000"},
    "getConfig.unknown": {"direction": "command", "cmd": "getConfig", "data": "unknownInfo", "allowInvalid": True, "expectedCode": "000000"},
    "getConfig.invalidType": {"direction": "command", "cmd": "getConfig", "data": ["doorInfo"], "allowInvalid": True, "expectedCode": "000000"},
    "getConfig.invalidNumber": {"direction": "command", "cmd": "getConfig", "data": 1, "allowInvalid": True, "expectedCode": "000000"},
    "getConfig.invalidBool": {"direction": "command", "cmd": "getConfig", "data": True, "allowInvalid": True, "expectedCode": "000000"},
    "setConfig.openTimeout": {
        "direction": "command",
        "cmd": "setConfig",
        "data": cfg("doorInfo", "openTimeout", 5),
    },
    "setConfig.openTimeout.physical": {
        "direction": "command",
        "cmd": "setConfig",
        "data": cfg("doorInfo", "openTimeout", 5),
        "physicalScenario": "mqttOpenTimeout",
        "physicalPasswords": ["123456"],
        "physicalConfigKeys": ["doorInfo.openTimeout"],
    },
    "setConfig.openTimeout15.physical": {
        "direction": "command",
        "cmd": "setConfig",
        "data": cfg("doorInfo", "openTimeout", 15),
        "physicalScenario": "mqttOpenTimeout",
        "physicalPasswords": ["123456"],
        "physicalConfigKeys": ["doorInfo.openTimeout"],
    },
    "setConfig.autoLockOn.physical": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"lock": 1, "openTimeout": 10}},
        "physicalScenario": "mqttAutoLock",
        "physicalPasswords": ["123456"],
    },
    "setConfig.autoLockOff.physical": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"lock": 0, "openTimeout": 10}},
        "physicalScenario": "mqttAutoLock",
        "physicalPasswords": ["123456"],
    },
    "setConfig.sysTime": {"direction": "command", "cmd": "setConfig", "data": cfg("sysInfo", "sysTime", "__NOW__")},
    "setConfig.sound": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "sound", 1)},
    "setConfig.unlock": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "unlock", 1)},
    "setConfig.lock": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "lock", 1)},
    "setConfig.keyboard": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "keyboard", 1)},
    "setConfig.keyboard.physical": {
        "direction": "command",
        "cmd": "setConfig",
        "data": cfg("doorInfo", "keyboard", 1),
        "physicalScenario": "mqttPasswordDoor",
        "physicalPasswords": ["123456"],
        "physicalConfigKeys": ["doorInfo.keyboard"],
    },
    "setConfig.soundOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "sound", 0)},
    "setConfig.unlockOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "unlock", 0)},
    "setConfig.lockOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "lock", 0)},
    "setConfig.keyboardOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "keyboard", 0)},
    "setConfig.keyboardOff.physical": {
        "direction": "command",
        "cmd": "setConfig",
        "data": cfg("doorInfo", "keyboard", 0),
        "physicalScenario": "mqttPasswordSilent",
        "physicalPasswords": ["123456"],
        "physicalConfigKeys": ["doorInfo.keyboard"],
        "silencePolicy": "all",
        "silenceTimeout": 5,
    },
    "setConfig.multiSwitch": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"sound": 1, "unlock": 1, "keyboard": 1}},
    },
    "setConfig.multiSwitchOff": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"sound": 0, "unlock": 0, "keyboard": 0}},
    },
    "setConfig.emptyData": {"direction": "command", "cmd": "setConfig", "data": {}, "allowInvalid": True},
    "setConfig.invalidType": {"direction": "command", "cmd": "setConfig", "data": "doorInfo.openTimeout", "allowInvalid": True},
    "setConfig.tooDeepKey": {"direction": "command", "cmd": "setConfig", "data": {"doorInfo": {"openTimeout": {"value": 5}}}, "allowInvalid": True},
    "setConfig.dottedKey": {"direction": "command", "cmd": "setConfig", "data": {"doorInfo.openTimeout": 5}, "allowInvalid": True},
    "setConfig.emptyGroup": {"direction": "command", "cmd": "setConfig", "data": {"doorInfo": {}}, "allowInvalid": True},
    "setConfig.emptyKey": {"direction": "command", "cmd": "setConfig", "data": {"doorInfo": {"": 1}}, "allowInvalid": True},
    "setConfig.openTimeoutNegative": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "openTimeout", -1), "allowInvalid": True},
    "setConfig.openTimeoutString": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "openTimeout", "5"), "allowInvalid": True},
    "setConfig.soundInvalidValue": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "sound", 2), "allowInvalid": True},
    "setConfig.unlockInvalidValue": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "unlock", -1), "allowInvalid": True},
    "setConfig.keyboardInvalidType": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "keyboard", "1"), "allowInvalid": True},
    "setConfig.sysTimeString": {"direction": "command", "cmd": "setConfig", "data": cfg("sysInfo", "sysTime", "1783653977"), "allowInvalid": True},
    "getPermission": {"direction": "command", "data": {"page": 0, "size": 5}},
    "getPermission.byType": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 5, "type": 0}},
    "getPermission.byCode": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 5, "code": PERMISSION_CODES["password"]}},
    "getPermission.codeNotFound": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 5, "code": "NO_SUCH_PERMISSION"}},
    "getPermission.codeAndType": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 5, "code": PERMISSION_CODES["password"], "type": 0}},
    "getPermission.pageOne": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 5}},
    "getPermission.sizeOne": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 1}},
    "getPermission.pageLarge": {"direction": "command", "cmd": "getPermission", "data": {"page": 9999, "size": 5}},
    "getPermission.codeEmpty": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 5, "code": ""}},
    "getPermission.missingPage": {"direction": "command", "cmd": "getPermission", "data": {"size": 20}, "allowInvalid": True},
    "getPermission.missingSize": {"direction": "command", "cmd": "getPermission", "data": {"page": 0}, "allowInvalid": True},
    "getPermission.missingPageSize": {"direction": "command", "cmd": "getPermission", "data": {}, "allowInvalid": True},
    "getPermission.pageEmpty": {"direction": "command", "cmd": "getPermission", "data": {"page": "", "size": 20}, "allowInvalid": True},
    "getPermission.sizeEmpty": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": ""}, "allowInvalid": True},
    "getPermission.pageNegative": {"direction": "command", "cmd": "getPermission", "data": {"page": -1, "size": 5}, "allowInvalid": True},
    "getPermission.sizeZero": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 0}, "allowInvalid": True},
    "getPermission.sizeNegative": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": -1}, "allowInvalid": True},
    "getPermission.sizeLarge": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 1000}, "allowInvalid": True},
    "getPermission.typeInvalid": {
        "direction": "command",
        "cmd": "getPermission",
        "data": {"page": 0, "size": 5, "type": 99},
        "allowInvalid": True,
        "expectedCode": "000000",
        "expectEmptyPermissionData": True,
    },
    "insertPermission.password": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PASSWORD,
    },
    "insertPermission.password.duplicate": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": permission_data(PERMISSION_CODES["password"], 16, times=1),
        "allowInvalid": True,
        "expectedCode": "300007",
    },
    "insertPermission.password.physical": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": permission_data("123456", 0),
        "physicalScenario": "mqttPasswordDoor",
        "physicalPasswords": ["123456"],
    },
    "insertPermission.password.physical.789000": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": permission_data("789000", 0),
        "physicalScenario": "mqttPasswordDoor",
        "physicalPasswords": ["789000"],
    },
    "insertPermission.password.effectiveTime": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_EFFECTIVE_TIME,
    },
    "insertPermission.password.effectiveTime.physical": physical_permission_preset(PERMISSION_EFFECTIVE_TIME, "effectiveTime", "valid"),
    "insertPermission.password.effectiveTime.outside.physical": physical_permission_preset(PERMISSION_EFFECTIVE_TIME, "effectiveTime", "invalid"),
    "insertPermission.password.count": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_COUNT,
    },
    "insertPermission.password.count.physical": physical_permission_preset(PERMISSION_COUNT, "count"),
    "insertPermission.password.period": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PERIOD,
    },
    "insertPermission.password.period.physical": physical_permission_preset(PERMISSION_PERIOD, "period1", "valid"),
    "insertPermission.password.period.outside.physical": physical_permission_preset(PERMISSION_PERIOD, "period1", "invalid"),
    "insertPermission.password.period2": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PERIOD_2,
    },
    "insertPermission.password.period2.physical": physical_permission_preset(PERMISSION_PERIOD_2, "period2", "valid"),
    "insertPermission.password.period2.outside.physical": physical_permission_preset(PERMISSION_PERIOD_2, "period2", "invalid"),
    "insertPermission.password.period3": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PERIOD_3,
    },
    "insertPermission.password.period3.physical": physical_permission_preset(PERMISSION_PERIOD_3, "period3", "valid"),
    "insertPermission.password.period3.outside.physical": physical_permission_preset(PERMISSION_PERIOD_3, "period3", "invalid"),
    "insertPermission.password.week": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_WEEK,
    },
    "insertPermission.password.week.physical": physical_permission_preset(PERMISSION_WEEK, "week", "valid"),
    "insertPermission.password.week.outside.physical": physical_permission_preset(PERMISSION_WEEK, "week", "invalid"),
    "insertPermission.password.combined": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_COMBINED,
    },
    "insertPermission.password.combined.physical": physical_permission_preset(PERMISSION_COMBINED, "combined"),
    "insertPermission.empty": {"direction": "command", "cmd": "insertPermission", "data": {}, "allowInvalid": True},
    "insertPermission.missingType": {"direction": "command", "cmd": "insertPermission", "data": {"code": "777001", "repeat": 0}, "allowInvalid": True},
    "insertPermission.missingCode": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "repeat": 0}, "allowInvalid": True},
    "insertPermission.missingRepeat": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777002"}, "allowInvalid": True},
    "insertPermission.codeEmpty": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "", "repeat": 0}, "allowInvalid": True},
    "insertPermission.typeInvalid": {"direction": "command", "cmd": "insertPermission", "data": {"type": 99, "code": "777004", "repeat": 0}, "allowInvalid": True, "expectedCode": "300009"},
    "insertPermission.typeString": {"direction": "command", "cmd": "insertPermission", "data": {"type": "0", "code": "777005", "repeat": 0}, "allowInvalid": True},
    "insertPermission.repeatNegative": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777006", "repeat": -1}, "allowInvalid": True},
    "insertPermission.repeatString": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777007", "repeat": "0"}, "allowInvalid": True},
    "insertPermission.dataArray": {"direction": "command", "cmd": "insertPermission", "data": ["777008"], "allowInvalid": True},
    "insertPermission.effectiveTimeMissingEnd": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777101", "repeat": 0, "beginTime": 1780987745}},
    "insertPermission.effectiveTimeReversed": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777102", "repeat": 0, "beginTime": 1780988100, "endTime": 1780987745}},
    "insertPermission.weekMissingValue": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777103", "repeat": 1}, "allowInvalid": True},
    "insertPermission.weekOutOfRange": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777104", "repeat": 1, "weekRepeat": 128}, "allowInvalid": True},
    "insertPermission.period1MissingEnd": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777105", "repeat": 2, "timePeriodBegin1": 28800}, "allowInvalid": True},
    "insertPermission.period2MissingBegin": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777106", "repeat": 4, "timePeriodEnd2": 50400}, "allowInvalid": True},
    "insertPermission.period3InvalidType": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777107", "repeat": 8, "timePeriodBegin3": "64800", "timePeriodEnd3": 72000}, "allowInvalid": True},
    "insertPermission.countMissingTimes": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777108", "repeat": 16}, "allowInvalid": True},
    "insertPermission.countZero": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777109", "repeat": 16, "times": 0}},
    "insertPermission.combinedMissingPeriod3": {"direction": "command", "cmd": "insertPermission", "data": {key: value for key, value in PERMISSION_COMBINED.items() if key != "timePeriodEnd3"}, "allowInvalid": True},
    "delPermission": {"direction": "command", "data": {"type": 0, "code": PERMISSION_CODES["password"]}},
    "delPermission.password.physical": {
        "direction": "command",
        "cmd": "delPermission",
        "data": {"type": 0, "code": "123456"},
        "physicalScenario": "mqttPasswordRejected",
        "physicalPasswords": ["123456"],
    },
    "delPermission.notFound": {"direction": "command", "cmd": "delPermission", "data": {"type": 0, "code": "NO_SUCH_PERMISSION"}},
    "delPermission.byType": {"direction": "command", "cmd": "delPermission", "data": {"type": 0, "code": ""}},
    "delPermission.byCode": {"direction": "command", "cmd": "delPermission", "data": {"code": "755002"}},
    "delPermission.clearAll": {"direction": "command", "cmd": "delPermission", "data": {}},
    "delPermission.invalidType": {"direction": "command", "cmd": "delPermission", "data": "123456", "allowInvalid": True},
    "delPermission.batch": {"direction": "command", "cmd": "delPermission", "data": [{"type": 0, "code": "654321"}, {"type": 0, "code": "654322"}], "allowInvalid": True},
    "delPermission.missingCode": {"direction": "command", "cmd": "delPermission", "data": {"type": 0}},
    "delPermission.typeInvalid": {
        "direction": "command",
        "cmd": "delPermission",
        "data": {"type": 99, "code": "133456"},
        "allowInvalid": True,
        "expectedCode": "300010",
    },
    "control.reboot": {
        "direction": "command",
        "cmd": "control",
        "data": {"command": 0},
        "waitForEvent": {"cmd": "connect"},
        "eventTimeout": 30,
    },
    "control.open": {"direction": "command", "cmd": "control", "data": {"command": 1}},
    "control.open.physical": {
        "direction": "command",
        "cmd": "control",
        "data": {"command": 1},
        "physicalScenario": "mqttRemoteDoor",
    },
    "control.close": {"direction": "command", "cmd": "control", "data": {"command": 2}},
    "control.reset": {"direction": "command", "cmd": "control", "data": {"command": 4}},
    "control.invalidCommand": {
        "direction": "command",
        "cmd": "control",
        "data": {"command": 99},
        "allowInvalid": True,
        "expectedCode": "000000",
    },
    "control.commandNegative": {"direction": "command", "cmd": "control", "data": {"command": -1}, "allowInvalid": True},
    "control.missingCommand": {"direction": "command", "cmd": "control", "data": {}, "allowInvalid": True},
    "control.invalidType": {"direction": "command", "cmd": "control", "data": {"command": "1"}, "allowInvalid": True},
    "control.dataNull": {"direction": "command", "cmd": "control", "data": None, "allowInvalid": True},
    "control.dataArray": {"direction": "command", "cmd": "control", "data": [1], "allowInvalid": True},
    "upgradeFirmware": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvents": [
            {"cmd": "alarm", "data": {"type": 5, "value": "1"}},
            {"cmd": "connect"},
        ],
        "eventTimeout": 300,
    },
    "upgradeFirmware.subDevice1": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 1, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvent": {"cmd": "connect"},
        "eventTimeout": 300,
    },
    "upgradeFirmware.wifi": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 2, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvent": {"cmd": "connect"},
        "eventTimeout": 300,
    },
    "upgradeFirmware.busyCommand": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvents": [
            {"cmd": "alarm", "data": {"type": 5, "value": "1"}},
            {"cmd": "connect"},
        ],
        "eventTimeout": 300,
        "caseVariant": "abnormal",
        "duringUpgrade": {"cmd": "getConfig", "data": "sysInfo", "expectedCode": "100002"},
    },
    "upgradeFirmware.busyCommand.subDevice1": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 1, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvent": {"cmd": "connect"},
        "eventTimeout": 300,
        "caseVariant": "abnormal",
        "duringUpgrade": {"cmd": "getConfig", "data": "sysInfo", "expectedCode": "100002"},
    },
    "upgradeFirmware.busyCommand.wifi": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 2, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvent": {"cmd": "connect"},
        "eventTimeout": 300,
        "caseVariant": "abnormal",
        "duringUpgrade": {"cmd": "getConfig", "data": "sysInfo", "expectedCode": "100002"},
    },
    "upgradeFirmware.invalidType": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 9, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.invalidUrl": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "ftp://example.com/firmware.bin", "md5": "__FIRMWARE_MD5__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.invalidMd5": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__", "md5": "bad-md5"},
        "allowInvalid": True,
    },
    "upgradeFirmware.missingUrl": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "md5": "__FIRMWARE_MD5__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.missingType": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.missingMd5": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.typeString": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": "0", "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.urlEmpty": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "", "md5": "__FIRMWARE_MD5__"},
        "allowInvalid": True,
    },
    "upgradeFirmware.md5Empty": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__", "md5": ""},
        "allowInvalid": True,
    },
    "upgradeFirmware.dataNull": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": None,
        "allowInvalid": True,
    },
    "event.connect": {"direction": "event", "cmd": "connect", "data": {"clientId": "device-client-001"}},
    "event.alarm.doorClosed": {"direction": "event", "cmd": "alarm", "data": {"type": 0, "value": "0"}},
    "event.alarm.doorOpened": {"direction": "event", "cmd": "alarm", "data": {"type": 0, "value": "1"}},
    "event.alarm.lockOpen": {"direction": "event", "cmd": "alarm", "data": {"type": 1, "value": "1"}},
    "event.alarm.lockClosed": {"direction": "event", "cmd": "alarm", "data": {"type": 1, "value": "0"}},
    "event.alarm.falseClose": {"direction": "event", "cmd": "alarm", "data": {"type": 2}},
    "event.alarm.openTimeout": {"direction": "event", "cmd": "alarm", "data": {"type": 3}},
    "event.alarm.closeTimeout": {"direction": "event", "cmd": "alarm", "data": {"type": 4}},
    "event.alarm.upgradeSuccess": {"direction": "event", "cmd": "alarm", "data": {"type": 5, "value": "1"}},
    "event.alarm.lowBattery": {"direction": "event", "cmd": "alarm", "data": {"type": 6, "value": "VG004"}},
    "event.alarm.lowBattery.main": {"direction": "event", "cmd": "alarm", "data": {"type": 6}},
    "event.alarm.upgradeFailed": {"direction": "event", "cmd": "alarm", "data": {"type": 5, "value": "0"}},
    "event.alarm.keyboardLocked": {"direction": "event", "cmd": "alarm", "data": {"type": 7}},
    "event.alarm.motorBlocked": {"direction": "event", "cmd": "alarm", "data": {"type": 8}},
    "event.alarm.tamper": {"direction": "event", "cmd": "alarm", "data": {"type": 9}},
    "event.alarm.fingerLocked": {"direction": "event", "cmd": "alarm", "data": {"type": 10}},
    "event.access.success": {
        "direction": "event",
        "cmd": "access",
        "data": {"result": 0},
    },
    "event.access.failed": {
        "direction": "event",
        "cmd": "access",
        "data": {},
        "resultRule": "nonzero",
    },
    "event.access.password": {
        "direction": "event",
        "cmd": "access",
        "data": {"type": 0},
    },
    "event.access.noTag": {
        "direction": "event",
        "cmd": "access",
        "data": {"tag": "__ABSENT__"},
    },
    "event.access.bluetooth": {
        "direction": "event",
        "cmd": "access",
        "data": {"type": 2},
    },
    "event.access.finger": {
        "direction": "event",
        "cmd": "access",
        "data": {"type": 3},
    },
    "event.breakLink": {"direction": "event", "cmd": "breakLink", "data": {"clientId": "device-client-001"}},
    "event.breakLink.longClientId": {"direction": "event", "cmd": "breakLink", "data": {"clientId": "device-client-001-long"}},
}

UPGRADE_ABNORMAL_TYPE_VARIANTS = {
    "invalidUrl": "URL 异常",
    "invalidMd5": "MD5 异常",
    "missingUrl": "缺少 URL",
    "missingMd5": "缺少 MD5",
    "urlEmpty": "URL 为空",
    "md5Empty": "MD5 为空",
}
UPGRADE_TYPE_NAMES = {0: "前锁", 1: "后锁", 2: "WiFi 固件"}
for _suffix in UPGRADE_ABNORMAL_TYPE_VARIANTS:
    _source = COMMAND_PRESETS[f"upgradeFirmware.{_suffix}"]
    for _upgrade_type in (1, 2):
        _data = dict(_source["data"])
        _data["type"] = _upgrade_type
        COMMAND_PRESETS[f"upgradeFirmware.{_suffix}.type{_upgrade_type}"] = {
            **_source,
            "data": _data,
        }

for _preset in COMMAND_PRESETS.values():
    if _preset.get("direction", "command") == "command":
        _preset.setdefault("expectedCode", "200000" if _preset.get("allowInvalid") else "000000")


SAFE_BATCH_PRESETS = [
    "getConfig",
    "getConfig.sysInfo",
    "getConfig.netInfo",
    "getConfig.mqttInfo",
    "getConfig.doorInfo",
    "getPermission",
    "event.connect",
    "event.alarm.doorClosed",
    "event.alarm.doorOpened",
    "event.alarm.lockOpen",
    "event.alarm.lockClosed",
    "event.alarm.falseClose",
    "event.alarm.openTimeout",
    "event.alarm.closeTimeout",
    "event.alarm.upgradeSuccess",
    "event.alarm.lowBattery",
    "event.alarm.keyboardLocked",
    "event.alarm.motorBlocked",
    "event.alarm.tamper",
    "event.alarm.fingerLocked",
    "event.access.success",
    "event.access.failed",
    "event.access.bluetooth",
    "event.access.finger",
    "event.breakLink",
]

DANGEROUS_PRESETS = {
    "control.reboot",
    "control.open",
    "control.close",
    "control.reset",
    "upgradeFirmware",
    "upgradeFirmware.subDevice1",
    "upgradeFirmware.wifi",
    "upgradeFirmware.invalidType",
    "upgradeFirmware.invalidUrl",
    "upgradeFirmware.invalidMd5",
    "upgradeFirmware.missingUrl",
    "upgradeFirmware.missingType",
    "upgradeFirmware.missingMd5",
    "upgradeFirmware.typeString",
    "upgradeFirmware.urlEmpty",
    "upgradeFirmware.md5Empty",
    "upgradeFirmware.dataNull",
}
DANGEROUS_PRESETS.update(
    key for key, preset in COMMAND_PRESETS.items() if (preset.get("cmd") or key) == "upgradeFirmware"
)

MQTT_SUITE_PROTOCOL = "protocol"
MQTT_SUITE_FULL = "full"
MQTT_FULL_FLOW_REPLACEMENTS: dict[str, set[str]] = {
    "setConfig.autoLockOn.physical": {"setConfig.lock"},
    "setConfig.autoLockOff.physical": {"setConfig.lockOff"},
    "setConfig.openTimeout.physical": {"setConfig.openTimeout"},
    "setConfig.openTimeout15.physical": {"setConfig.openTimeout"},
    "setConfig.keyboard.physical": {"setConfig.keyboard"},
    "setConfig.keyboardOff.physical": {"setConfig.keyboardOff"},
    "insertPermission.password.physical": {"insertPermission.password"},
    "insertPermission.password.physical.789000": {"insertPermission.password"},
    "insertPermission.password.effectiveTime.physical": {"insertPermission.password.effectiveTime"},
    "insertPermission.password.count.physical": {"insertPermission.password.count"},
    "insertPermission.password.period.physical": {"insertPermission.password.period"},
    "insertPermission.password.period2.physical": {"insertPermission.password.period2"},
    "insertPermission.password.period3.physical": {"insertPermission.password.period3"},
    "insertPermission.password.week.physical": {"insertPermission.password.week"},
    "insertPermission.password.combined.physical": {"insertPermission.password.combined"},
    "delPermission.password.physical": {"delPermission"},
    "control.open.physical": {"control.open", "control.close"},
}
MQTT_FULL_FLOW_SUPERSEDED_PRESETS = frozenset(
    case_id
    for replaced_ids in MQTT_FULL_FLOW_REPLACEMENTS.values()
    for case_id in replaced_ids
)


def mqtt_case_suites(key: str, preset: dict[str, Any]) -> list[str]:
    if preset.get("physicalScenario"):
        return [MQTT_SUITE_FULL]
    if key in MQTT_FULL_FLOW_SUPERSEDED_PRESETS:
        return [MQTT_SUITE_PROTOCOL]
    return [MQTT_SUITE_PROTOCOL, MQTT_SUITE_FULL]

CASE_DEPENDENCIES = {}

CASE_RUN_ORDER = {
    "setConfig.autoLockOn.physical": 100,
    "setConfig.autoLockOff.physical": 101,
    "setConfig.openTimeout": 110,
    "setConfig.openTimeout.physical": 115,
    "setConfig.openTimeout15.physical": 116,
    "setConfig.soundOff": 130,
    "setConfig.sound": 131,
    "setConfig.unlockOff": 140,
    "setConfig.unlock": 141,
    "setConfig.lockOff": 151,
    "setConfig.lock": 152,
    "setConfig.keyboardOff": 160,
    "setConfig.keyboard": 161,
    "setConfig.keyboardOff.physical": 165,
    "setConfig.keyboard.physical": 166,
    "setConfig.multiSwitchOff": 170,
    "setConfig.multiSwitch": 171,
    "insertPermission.password": 300,
    "insertPermission.password.duplicate": 305,
    "insertPermission.password.physical": 307,
    "insertPermission.password.physical.789000": 308,
    "insertPermission.password.effectiveTime": 310,
    "insertPermission.password.effectiveTime.physical": 317,
    "insertPermission.password.effectiveTime.outside.physical": 318,
    "insertPermission.password.count": 320,
    "insertPermission.password.count.physical": 327,
    "insertPermission.password.period": 330,
    "insertPermission.password.period.physical": 337,
    "insertPermission.password.period.outside.physical": 338,
    "insertPermission.password.period2": 340,
    "insertPermission.password.period2.physical": 347,
    "insertPermission.password.period2.outside.physical": 348,
    "insertPermission.password.period3": 350,
    "insertPermission.password.period3.physical": 357,
    "insertPermission.password.period3.outside.physical": 358,
    "insertPermission.password.week": 360,
    "insertPermission.password.week.physical": 367,
    "insertPermission.password.week.outside.physical": 368,
    "insertPermission.password.combined": 370,
    "insertPermission.password.combined.physical": 377,
    "insertPermission.empty": 390,
    "insertPermission.missingType": 400,
    "insertPermission.missingCode": 410,
    "insertPermission.missingRepeat": 420,
    "insertPermission.codeEmpty": 430,
    "insertPermission.typeInvalid": 440,
    "insertPermission.typeString": 450,
    "insertPermission.repeatNegative": 460,
    "insertPermission.repeatString": 470,
    "insertPermission.dataArray": 480,
    "insertPermission.effectiveTimeMissingEnd": 490,
    "insertPermission.effectiveTimeReversed": 500,
    "insertPermission.weekMissingValue": 510,
    "insertPermission.weekOutOfRange": 520,
    "insertPermission.period1MissingEnd": 530,
    "insertPermission.period2MissingBegin": 540,
    "insertPermission.period3InvalidType": 550,
    "insertPermission.countMissingTimes": 560,
    "insertPermission.countZero": 570,
    "insertPermission.combinedMissingPeriod3": 580,
    "getPermission": 510,
    "getPermission.byType": 520,
    "getPermission.byCode": 530,
    "getPermission.codeAndType": 600,
    "getPermission.pageOne": 610,
    "getPermission.sizeOne": 620,
    "getPermission.pageLarge": 610,
    "getPermission.codeNotFound": 620,
    "getPermission.codeEmpty": 640,
    "getPermission.missingPage": 650,
    "getPermission.missingSize": 660,
    "getPermission.missingPageSize": 670,
    "getPermission.pageEmpty": 680,
    "getPermission.sizeEmpty": 690,
    "getPermission.pageNegative": 700,
    "getPermission.sizeZero": 710,
    "getPermission.sizeNegative": 720,
    "getPermission.sizeLarge": 730,
    "getPermission.typeInvalid": 740,
    "delPermission": 760,
    "delPermission.password.physical": 765,
    "delPermission.byType": 840,
    "delPermission.byCode": 860,
    "delPermission.clearAll": 880,
    "delPermission.batch": 890,
    "delPermission.notFound": 900,
    "delPermission.invalidType": 910,
    "delPermission.missingCode": 920,
    "delPermission.typeInvalid": 930,
    "control.commandNegative": 1010,
    "control.open.physical": 965,
    "control.dataNull": 1020,
    "control.dataArray": 1030,
    "control.reboot": 999980,
    "control.reset": 999990,
}
CASE_META = {
    "getConfig": ("配置查询", "查询全部配置"),
    "getConfig.sysInfo": ("配置查询", "查询系统信息"),
    "getConfig.netInfo": ("配置查询", "查询网络信息"),
    "getConfig.mqttInfo": ("配置查询", "查询 MQTT 信息"),
    "getConfig.doorInfo": ("配置查询", "查询门锁配置"),
    "getConfig.empty": ("配置查询", "空配置项查询"),
    "getConfig.unknown": ("配置查询", "未知配置项查询"),
    "getConfig.invalidType": ("配置查询", "配置项类型异常查询"),
    "getConfig.invalidNumber": ("配置查询", "配置项数字类型异常"),
    "getConfig.invalidBool": ("配置查询", "配置项布尔类型异常"),
    "setConfig.openTimeout": ("配置设置", "设置开门超时"),
    "setConfig.openTimeout.physical": ("配置设置", "设置 5 秒开门超时"),
    "setConfig.openTimeout15.physical": ("配置设置", "设置 15 秒开门超时"),
    "setConfig.autoLockOn.physical": ("配置设置", "开启自动关锁，关门后 1 秒内关锁"),
    "setConfig.autoLockOff.physical": ("配置设置", "关闭自动关锁，超时期间不关锁"),
    "setConfig.sysTime": ("配置设置", "设置系统时间"),
    "setConfig.sound": ("配置设置", "开启锁声音"),
    "setConfig.unlock": ("配置设置", "开启开锁开关"),
    "setConfig.lock": ("配置设置", "开启关锁开关"),
    "setConfig.keyboard": ("配置设置", "开启键盘开关"),
    "setConfig.keyboard.physical": ("配置设置", "开启键盘开关门"),
    "setConfig.soundOff": ("配置设置", "关闭锁声音"),
    "setConfig.unlockOff": ("配置设置", "关闭开锁开关"),
    "setConfig.lockOff": ("配置设置", "关闭关锁开关"),
    "setConfig.keyboardOff": ("配置设置", "关闭键盘开关"),
    "setConfig.keyboardOff.physical": ("配置设置", "关闭键盘后完全无上报"),
    "setConfig.multiSwitch": ("配置设置", "批量开启开关"),
    "setConfig.multiSwitchOff": ("配置设置", "批量关闭开关"),
    "setConfig.emptyData": ("配置设置", "空配置设置"),
    "setConfig.invalidType": ("配置设置", "配置设置 data 类型异常"),
    "setConfig.tooDeepKey": ("配置设置", "配置 key 层级异常"),
    "setConfig.dottedKey": ("配置设置", "配置点号 key 异常"),
    "setConfig.emptyGroup": ("配置设置", "配置分组为空"),
    "setConfig.emptyKey": ("配置设置", "配置 key 为空"),
    "setConfig.openTimeoutNegative": ("配置设置", "开门超时负数边界"),
    "setConfig.openTimeoutString": ("配置设置", "开门超时类型异常"),
    "setConfig.soundInvalidValue": ("配置设置", "锁声音值越界"),
    "setConfig.unlockInvalidValue": ("配置设置", "开锁开关值越界"),
    "setConfig.keyboardInvalidType": ("配置设置", "键盘开关类型异常"),
    "setConfig.sysTimeString": ("配置设置", "系统时间类型异常"),
    "getPermission": ("权限", "查询权限"),
    "getPermission.byType": ("权限", "按类型查询权限"),
    "getPermission.byCode": ("权限", "按 code 查询权限"),
    "getPermission.codeNotFound": ("权限", "按不存在 code 查询权限"),
    "getPermission.codeAndType": ("权限", "按 code 和 type 查询权限"),
    "getPermission.pageOne": ("权限", "查询权限 page=1 边界"),
    "getPermission.sizeOne": ("权限", "查询权限 size=1 边界"),
    "getPermission.pageLarge": ("权限", "查询权限大页码边界"),
    "getPermission.codeEmpty": ("权限", "code 为空按 page 和 size 查询权限"),
    "getPermission.missingPage": ("权限", "缺少 page 查询权限"),
    "getPermission.missingSize": ("权限", "缺少 size 查询权限"),
    "getPermission.missingPageSize": ("权限", "缺少 page 和 size 查询权限"),
    "getPermission.pageEmpty": ("权限", "page 为空查询权限"),
    "getPermission.sizeEmpty": ("权限", "size 为空查询权限"),
    "getPermission.pageNegative": ("权限", "page 负数边界"),
    "getPermission.sizeZero": ("权限", "size=0 边界"),
    "getPermission.sizeNegative": ("权限", "size 负数边界"),
    "getPermission.sizeLarge": ("权限", "size 超大边界"),
    "getPermission.typeInvalid": ("权限", "type 异常查询权限"),
    "insertPermission.password": ("权限", "新增密码权限"),
    "insertPermission.password.duplicate": ("权限", "重复新增密码权限"),
    "insertPermission.password.physical": ("权限", "新增密码 123456"),
    "insertPermission.password.physical.789000": ("权限", "新增密码 789000"),
    "insertPermission.password.effectiveTime": ("权限", "新增生效时间密码权限"),
    "insertPermission.password.effectiveTime.physical": ("权限", "生效时间内密码"),
    "insertPermission.password.effectiveTime.outside.physical": ("权限", "生效时间外密码"),
    "insertPermission.password.count": ("权限", "新增次数生效密码权限"),
    "insertPermission.password.count.physical": ("权限", "次数密码前三次成功第四次失败"),
    "insertPermission.password.period": ("权限", "新增时段1生效密码权限"),
    "insertPermission.password.period.physical": ("权限", "时段1内密码"),
    "insertPermission.password.period.outside.physical": ("权限", "时段1外密码"),
    "insertPermission.password.period2": ("权限", "新增时段2生效密码权限"),
    "insertPermission.password.period2.physical": ("权限", "时段2内密码"),
    "insertPermission.password.period2.outside.physical": ("权限", "时段2外密码"),
    "insertPermission.password.period3": ("权限", "新增时段3生效密码权限"),
    "insertPermission.password.period3.physical": ("权限", "时段3内密码"),
    "insertPermission.password.period3.outside.physical": ("权限", "时段3外密码"),
    "insertPermission.password.week": ("权限", "新增周重复密码权限"),
    "insertPermission.password.week.physical": ("权限", "周重复包含当天密码"),
    "insertPermission.password.week.outside.physical": ("权限", "周重复排除当天密码"),
    "insertPermission.password.combined": ("权限", "新增全部周期组合密码权限"),
    "insertPermission.password.combined.physical": ("权限", "组合权限全部条件与失效边界"),
    "insertPermission.empty": ("权限", "新增空密码权限"),
    "insertPermission.missingType": ("权限", "新增权限缺少 type"),
    "insertPermission.missingCode": ("权限", "新增权限缺少 code"),
    "insertPermission.missingRepeat": ("权限", "新增权限缺少 repeat"),
    "insertPermission.codeEmpty": ("权限", "新增权限 code 为空"),
    "insertPermission.typeInvalid": ("权限", "新增权限 type 越界"),
    "insertPermission.typeString": ("权限", "新增权限 type 类型异常"),
    "insertPermission.repeatNegative": ("权限", "新增权限 repeat 负数"),
    "insertPermission.repeatString": ("权限", "新增权限 repeat 类型异常"),
    "insertPermission.dataArray": ("权限", "新增权限 data 数组异常"),
    "insertPermission.effectiveTimeMissingEnd": ("权限", "新增生效时间缺少 endTime"),
    "insertPermission.effectiveTimeReversed": ("权限", "新增生效时间起止倒置"),
    "insertPermission.weekMissingValue": ("权限", "新增周重复缺少 weekRepeat"),
    "insertPermission.weekOutOfRange": ("权限", "新增周重复 weekRepeat 越界"),
    "insertPermission.period1MissingEnd": ("权限", "新增时段1缺少结束时间"),
    "insertPermission.period2MissingBegin": ("权限", "新增时段2缺少开始时间"),
    "insertPermission.period3InvalidType": ("权限", "新增时段3开始时间类型异常"),
    "insertPermission.countMissingTimes": ("权限", "新增次数权限缺少 times"),
    "insertPermission.countZero": ("权限", "新增次数权限 times=0"),
    "insertPermission.combinedMissingPeriod3": ("权限", "新增全部周期组合缺少时段3结束时间"),
    "delPermission": ("权限", "删除密码权限"),
    "delPermission.password.physical": ("权限", "删除密码后验证失效"),
    "delPermission.batch": ("权限", "删除权限数组类型异常"),
    "delPermission.notFound": ("权限", "删除不存在权限"),
    "delPermission.byType": ("权限", "code 为空按 type 删除全部"),
    "delPermission.byCode": ("权限", "type 为空按 code 删除"),
    "delPermission.clearAll": ("权限", "data 为空清空全部权限"),
    "delPermission.invalidType": ("权限", "删除权限 data 类型异常"),
    "delPermission.missingCode": ("权限", "code 缺省按 type 删除全部"),
    "delPermission.typeInvalid": ("权限", "删除权限 type 越界"),
    "control.reboot": ("远程控制", "重启设备"),
    "control.open": ("远程控制", "远程开门"),
    "control.open.physical": ("远程控制", "远程开关门"),
    "control.close": ("远程控制", "远程关门"),
    "control.reset": ("远程控制", "设备重置"),
    "control.invalidCommand": ("远程控制", "远程控制命令异常"),
    "control.commandNegative": ("远程控制", "远程控制命令负数边界"),
    "control.missingCommand": ("远程控制", "远程控制缺少命令"),
    "control.invalidType": ("远程控制", "远程控制命令类型异常"),
    "control.dataNull": ("远程控制", "远程控制 data 为空"),
    "control.dataArray": ("远程控制", "远程控制 data 数组异常"),
    "upgradeFirmware": ("远程升级", "前锁升级"),
    "upgradeFirmware.subDevice1": ("远程升级", "后锁升级"),
    "upgradeFirmware.wifi": ("远程升级", "WiFi 固件升级"),
    "upgradeFirmware.busyCommand": ("远程升级", "前锁升级过程中查询配置"),
    "upgradeFirmware.busyCommand.subDevice1": ("远程升级", "后锁升级过程中查询配置"),
    "upgradeFirmware.busyCommand.wifi": ("远程升级", "WiFi 升级过程中查询配置"),
    "upgradeFirmware.invalidType": ("远程升级", "升级类型异常"),
    "upgradeFirmware.invalidUrl": ("远程升级", "前锁升级 URL 异常"),
    "upgradeFirmware.invalidMd5": ("远程升级", "前锁升级 MD5 异常"),
    "upgradeFirmware.missingUrl": ("远程升级", "前锁升级缺少 URL"),
    "upgradeFirmware.missingType": ("远程升级", "升级缺少 type"),
    "upgradeFirmware.missingMd5": ("远程升级", "前锁升级缺少 MD5"),
    "upgradeFirmware.typeString": ("远程升级", "前锁升级 type 类型异常"),
    "upgradeFirmware.urlEmpty": ("远程升级", "前锁升级 URL 为空"),
    "upgradeFirmware.md5Empty": ("远程升级", "前锁升级 MD5 为空"),
    "upgradeFirmware.dataNull": ("远程升级", "升级 data 为空"),
    "event.connect": ("事件上报", "连接上报"),
    "event.alarm.doorClosed": ("告警上报", "门关"),
    "event.alarm.doorOpened": ("告警上报", "门开"),
    "event.alarm.lockOpen": ("告警上报", "锁开"),
    "event.alarm.lockClosed": ("告警上报", "关锁"),
    "event.alarm.falseClose": ("告警上报", "虚掩报警"),
    "event.alarm.openTimeout": ("告警上报", "开门超时"),
    "event.alarm.closeTimeout": ("告警上报", "关门超时"),
    "event.alarm.upgradeSuccess": ("告警上报", "升级成功"),
    "event.alarm.lowBattery": ("告警上报", "低电量"),
    "event.alarm.lowBattery.main": ("告警上报", "本机低电量"),
    "event.alarm.upgradeFailed": ("告警上报", "升级失败"),
    "event.alarm.keyboardLocked": ("告警上报", "键盘锁定"),
    "event.alarm.motorBlocked": ("告警上报", "堵转"),
    "event.alarm.tamper": ("告警上报", "防拆报警"),
    "event.alarm.fingerLocked": ("告警上报", "指纹锁定"),
    "event.access.success": ("通行上报", "通行成功"),
    "event.access.failed": ("通行上报", "通行失败"),
    "event.access.password": ("通行上报", "密码通行"),
    "event.access.noTag": ("通行上报", "无标签通行"),
    "event.access.bluetooth": ("通行上报", "蓝牙通行"),
    "event.access.finger": ("通行上报", "指纹通行"),
    "event.breakLink": ("遗嘱消息", "设备离线遗嘱"),
    "event.breakLink.longClientId": ("遗嘱消息", "长客户端 ID 离线遗嘱"),
}
for _suffix, _description in UPGRADE_ABNORMAL_TYPE_VARIANTS.items():
    for _upgrade_type in (1, 2):
        CASE_META[f"upgradeFirmware.{_suffix}.type{_upgrade_type}"] = (
            "远程升级",
            f"{UPGRADE_TYPE_NAMES[_upgrade_type]}升级{_description}",
        )


def list_cases() -> list[dict[str, Any]]:
    cases = []
    for key, preset in COMMAND_PRESETS.items():
        category, title = CASE_META.get(key, ("其他", key))
        dangerous = key in DANGEROUS_PRESETS
        physical = bool(preset.get("physicalScenario"))
        cases.append(
            {
                "id": key,
                "title": title,
                "category": category,
                "dangerous": dangerous,
                "defaultSelected": not dangerous and not physical,
                "dependencies": CASE_DEPENDENCIES.get(key, []),
                "runOrder": CASE_RUN_ORDER.get(key, len(cases) * 10),
                "direction": preset.get("direction", "command"),
                "cmd": preset.get("cmd", key),
                "matchData": preset.get("data"),
                "resultRule": preset.get("resultRule"),
                "physicalScenario": preset.get("physicalScenario"),
                "physicalDigit": preset.get("physicalDigit"),
                "physicalPasswords": preset.get("physicalPasswords"),
                "physicalPermissionKind": preset.get("physicalPermissionKind"),
                "physicalPermissionBoundary": preset.get("physicalPermissionBoundary"),
                "suites": mqtt_case_suites(key, preset),
                "replaces": sorted(MQTT_FULL_FLOW_REPLACEMENTS.get(key, set())),
                "allowInvalid": bool(preset.get("allowInvalid") or preset.get("caseVariant") == "abnormal"),
            }
        )
    return cases


def list_ble_cases() -> list[dict[str, Any]]:
    cases = []
    for key, preset in {**BLE_PRESETS, **BLE_EVENT_PRESETS}.items():
        if preset.get("internal"):
            continue
        dangerous = is_dangerous_ble_preset(key, preset)
        physical = bool(preset.get("physicalScenario"))
        command = int(preset["command"])
        allow_invalid = bool(preset.get("allowInvalid"))
        if key == "restore.reboot":
            run_order = 999980
        elif key == "restore.factoryConfig":
            run_order = 999990
        else:
            run_order = int(preset.get("runOrder") or len(cases) * 10)
        cases.append(
            {
                "id": key,
                "title": preset.get("title", key),
                "category": preset.get("category", "BLE"),
                "dangerous": dangerous,
                "defaultSelected": not dangerous and not allow_invalid and not physical,
                "dependencies": [],
                "runOrder": run_order,
                "direction": preset.get("direction", "command"),
                "cmd": "*" if command < 0 else f"0x{command:02X}",
                "matchData": preset.get("dataHex") or preset.get("tlv") or [],
                "allowInvalid": allow_invalid,
                "physicalScenario": preset.get("physicalScenario"),
                "physicalDigit": preset.get("physicalDigit"),
                "physicalPasswords": preset.get("physicalPasswords"),
                "verificationDelayMs": int(preset.get("verificationDelayMs") or 0),
                "postDelayMs": int(preset.get("postDelayMs") or 0),
            }
        )
    return cases


def is_dangerous_ble_preset(key: str, preset: dict[str, Any]) -> bool:
    if key.startswith("resource."):
        return True
    title = str(preset.get("title") or "")
    return "重启" in title or "重置" in title or "恢复出厂" in title
