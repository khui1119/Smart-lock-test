from __future__ import annotations

from typing import Any

from automation.ble_case_data import (
    BLE_PASSWORD_PRIMARY,
    BLE_PASSWORD_COMBINED,
    BLE_PASSWORD_COUNT,
    BLE_PASSWORD_EFFECTIVE_TIME,
    BLE_PASSWORD_PERIOD,
    BLE_PASSWORD_PERIOD_2,
    BLE_PASSWORD_PERIOD_3,
    BLE_PASSWORD_REPLACED,
    BLE_PASSWORD_UPDATED,
    BLE_PASSWORD_WEEK,
    ble_access_record_filter,
    ble_query_credential,
    ble_whitelist_record,
    hex_text,
)
from automation.ble_physical_cases import build_ble_physical_presets
from automation.ble_profiles import (
    BLE_CAPABILITY_RESOURCE_TYPE2,
    ble_firmware_resource_label,
    ble_firmware_resource_supported,
    normalize_ble_device_id,
)
from automation.case_templates import build_ble_switch_cases, build_mqtt_alarm_cases
from automation.capability_catalog import required_capabilities_for_case

BLE_SUITE_PROTOCOL = "protocol"
BLE_SUITE_FULL = "full"
BLE_FULL_FLOW_REPLACEMENTS = {
    "control.unlock": "control.door.physical",
    "control.lock": "control.door.physical",
    "whitelist.addPassword": "whitelist.addPassword.physical",
    "whitelist.deletePassword": "whitelist.deletePassword.physical",
    "config.autoLockOn": "config.autoLockOn.physical",
    "config.autoLockOff": "config.autoLockOff.physical",
    "config.keyboardOn": "config.keyboardOn.physical",
    "config.keyboardOff": "config.keyboardOff.physical",
    "config.openTimeout15s": "config.openTimeout15s.physical",
}

BLE_RESOURCE_FILE_TYPES: dict[int, str] = {
    0: "0x00 主设备固件",
    1: "0x01 WiFi 固件",
    2: "0x02 子设备固件",
    3: "0x03 开机音频",
    4: "0x04 开锁音频",
    5: "0x05 关锁音频",
    6: "0x06 MQTT Root CA",
    7: "0x07 MQTT Client Cert",
    8: "0x08 MQTT Private Key",
}


BLE_PRESETS: dict[str, dict[str, Any]] = {
    "devInfo.queryStatus": {"command": 0x01, "dataHex": "0100", "category": "设备信息", "title": "查询设备状态"},
    "devInfo.queryVersion": {"command": 0x01, "dataHex": "0200", "category": "设备信息", "title": "查询设备版本"},
    "devInfo.queryBindStatus": {"command": 0x01, "dataHex": "0500", "category": "APP 绑定", "title": "查询 APP 绑定状态"},
    "devInfo.queryLockStatus": {"command": 0x01, "dataHex": "0600", "category": "设备信息", "title": "查询锁体状态"},
    "devInfo.queryMac": {"command": 0x01, "dataHex": "0700", "category": "设备信息", "title": "查询蓝牙 MAC"},
    "devInfo.querySubVersion": {"command": 0x01, "dataHex": "0800", "category": "设备信息", "title": "查询子设备版本"},
    "devInfo.querySubVersion2": {"command": 0x01, "dataHex": "0900", "category": "设备信息", "title": "查询子设备版本 2"},
    "devInfo.queryBattery": {"command": 0x01, "dataHex": "0B00", "category": "设备信息", "title": "查询电池电量"},
    "devInfo.queryReleaseTime": {"command": 0x01, "dataHex": "1000", "category": "设备信息", "title": "查询固件发布时间"},
    "devInfo.queryDoorStatus": {"command": 0x01, "dataHex": "0D00", "category": "设备信息", "title": "查询门状态"},
    "devInfo.queryAll": {"command": 0x01, "dataHex": "0100020005000600070008000B000D00", "category": "设备信息", "title": "查询常用设备信息"},
    "bind.bindApp": {"command": 0x02, "tlv": [{"tag": 0x01, "value": 0x22}], "requiresDeviceSn": True, "category": "设备绑定", "title": "绑定设备", "dangerous": True},
    "bind.unbindApp": {"command": 0x02, "tlv": [{"tag": 0x01, "value": 0x20}], "requiresDeviceSn": True, "category": "设备绑定", "title": "解绑设备", "dangerous": True},
    "appBinding.bind": {"command": 0x02, "tlv": [{"tag": 0x01, "value": 0x11}], "requiresDeviceSn": True, "category": "APP 绑定", "title": "绑定 APP", "dangerous": True},
    "appBinding.unbind": {"command": 0x02, "tlv": [{"tag": 0x01, "value": 0x10}], "requiresDeviceSn": True, "category": "APP 绑定", "title": "解绑 APP", "dangerous": True},
    "calibrate.autoLock": {"command": 0x05, "dataHex": "0400", "category": "设备校准", "title": "开关锁校准", "dangerous": True},
    "calibrate.startBolt": {"command": 0x05, "tlv": [{"tag": 0x02, "value": 0x01}], "category": "设备校准", "title": "开始锁舌校准", "dangerous": True},
    "calibrate.readLockedPosition": {"command": 0x05, "tlv": [{"tag": 0x02, "value": 0x02}], "category": "设备校准", "title": "读取关锁位置"},
    "calibrate.readUnlockedPosition": {"command": 0x05, "tlv": [{"tag": 0x02, "value": 0x03}], "category": "设备校准", "title": "读取开锁位置"},
    "calibrate.timeout10s": {"command": 0x05, "tlv": [{"tag": 0x01, "value": 10}], "category": "设备校准", "title": "设置校准超时 10 秒", "dangerous": True},
    "control.unlock": {"command": 0x06, "tlv": [{"tag": 0x01, "value": 0x01}], "category": "远程控制", "title": "远程开锁", "dangerous": True},
    "control.lock": {"command": 0x06, "tlv": [{"tag": 0x01, "value": 0x02}], "category": "远程控制", "title": "远程落锁", "dangerous": True},
    "control.cancel": {"command": 0x06, "tlv": [{"tag": 0x04, "value": 0x01}], "category": "远程控制", "title": "取消控制", "dangerous": True},
    "control.queryResult": {"command": 0x06, "tlv": [{"tag": 0x03, "valueHex": ""}], "category": "远程控制", "title": "查询控制结果"},
    "config.querySound": {"command": 0x07, "tlv": [{"tag": 0x02, "valueHex": ""}], "category": "设备配置", "title": "查询设备声音"},
    "config.querySn": {"command": 0x07, "tlv": [{"tag": 0x01, "valueHex": ""}], "category": "设备配置", "title": "查询设备 SN"},
    **build_ble_switch_cases(
        [
            {"name": "sound", "tag": 0x02, "offTitle": "关闭设备声音", "onTitle": "打开设备声音"},
        ]
    ),
    "config.queryAutoUnlock": {"command": 0x07, "tlv": [{"tag": 0x03, "valueHex": ""}], "category": "设备配置", "title": "查询自动开锁"},
    **build_ble_switch_cases(
        [{"name": "autoUnlock", "tag": 0x03, "offTitle": "关闭自动开锁", "onTitle": "开启自动开锁"}]
    ),
    "config.queryAutoLock": {"command": 0x07, "tlv": [{"tag": 0x04, "valueHex": ""}], "category": "设备配置", "title": "查询自动落锁"},
    **build_ble_switch_cases(
        [{"name": "autoLock", "tag": 0x04, "offTitle": "关闭自动落锁", "onTitle": "开启自动落锁"}]
    ),
    "config.queryKeyboard": {"command": 0x07, "tlv": [{"tag": 0x05, "valueHex": ""}], "category": "设备配置", "title": "查询键盘开关"},
    **build_ble_switch_cases(
        [{"name": "keyboard", "tag": 0x05, "offTitle": "禁用键盘", "onTitle": "启用键盘"}]
    ),
    "config.setTime": {"command": 0x07, "tlv": [{"tag": 0x06, "valueHex": "00C7A56500"}], "category": "设备配置", "title": "配置设备时间", "dangerous": True},
    "config.queryTime": {"command": 0x07, "tlv": [{"tag": 0x06, "valueHex": ""}], "category": "设备配置", "title": "查询设备时间"},
    "config.setTimezoneEast8": {"command": 0x07, "tlv": [{"tag": 0x07, "value": 0x08}], "category": "设备配置", "title": "配置东八区", "dangerous": True},
    "config.queryTimezone": {"command": 0x07, "tlv": [{"tag": 0x07, "valueHex": ""}], "category": "设备配置", "title": "查询设备时区"},
    "config.queryBleAdvertise": {"command": 0x07, "tlv": [{"tag": 0x08, "valueHex": ""}], "category": "设备配置", "title": "查询蓝牙广播间隔"},
    "config.setBleAdvertise": {"command": 0x07, "tlv": [{"tag": 0x08, "valueHex": "E803D007"}], "category": "设备配置", "title": "设置蓝牙广播间隔", "dangerous": True},
    "config.queryAuthKey": {"command": 0x07, "tlv": [{"tag": 0x0F, "valueHex": ""}], "category": "设备配置", "title": "查询设备密钥"},
    "config.queryAlerts": {"command": 0x07, "tlv": [{"tag": 0x16, "valueHex": ""}], "category": "设备配置", "title": "查询防拆报警"},
    **build_ble_switch_cases(
        [{"name": "alerts", "tag": 0x16, "offTitle": "关闭防拆报警", "onTitle": "开启防拆报警"}]
    ),
    "config.queryOpenTimeout": {"command": 0x07, "tlv": [{"tag": 0x15, "valueHex": ""}], "category": "设备配置", "title": "查询开门超时时长"},
    "config.openTimeout15s": {"command": 0x07, "tlv": [{"tag": 0x15, "valueHex": "0F00"}], "category": "设备配置", "title": "配置开门超时 15 秒", "dangerous": True},
    "config.openTimeout20s": {"command": 0x07, "tlv": [{"tag": 0x15, "valueHex": "1400"}], "category": "设备配置", "title": "配置开门超时 20 秒", "internal": True},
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
    "whitelist.queryFingerprint": {"command": 0x13, "dataHex": ble_query_credential("", 0x03), "category": "权限", "title": "查询指纹权限"},
    "whitelist.replacePassword": {"command": 0x18, "dataHex": f"{len(hex_text('123456')) // 2:02X}{hex_text('123456')}{ble_whitelist_record('135790', 0x00, 0x00, 'Test')}", "category": "白名单", "title": "替换密码白名单", "dangerous": True},
    "whitelist.cancelEnroll": {"command": 0x1B, "dataHex": "", "category": "白名单", "title": "取消白名单录入", "dangerous": True},
    "access.queryRecords": {"command": 0x14, "dataHex": ble_access_record_filter(), "category": "通行记录", "title": "查询通行记录"},
    "access.queryBluetoothRecords": {"command": 0x14, "dataHex": ble_access_record_filter("1234567890", 0x02), "category": "通行记录", "title": "按蓝牙凭证查询通行记录"},
    "access.deleteRecords": {"command": 0x15, "dataHex": ble_access_record_filter(), "category": "通行记录", "title": "清空通行记录", "dangerous": True},
    "net.queryWifiMqtt": {"command": 0x17, "dataHex": "", "category": "配网/MQTT", "title": "查询 WiFi 和 MQTT 配置"},
    "net.configWifiMqtt": {"command": 0x17, "tlv": [{"tag": 0x01, "value": 0x00}, {"tag": 0x02, "value": "QA-WIFI"}, {"tag": 0x03, "value": "password"}, {"tag": 0x04, "value": 0x00}, {"tag": 0x05, "value": "broker.example.com"}, {"tag": 0x06, "valueHex": "5B07"}, {"tag": 0x08, "value": "admin"}, {"tag": 0x09, "value": "password"}, {"tag": 0x0A, "value": 0x00}, {"tag": 0x0B, "valueHex": "3C00"}, {"tag": 0x0C, "value": 0x00}], "networkConnectTimeout": 60, "category": "配网/MQTT", "title": "配置 WiFi 和 MQTT", "dangerous": True, "orderAfterCaseId": "wifi.scanOff", "orderOffset": 1},
    "net.configMqttHost": {"command": 0x17, "tlv": [{"tag": 0x05, "value": "broker.example.com"}, {"tag": 0x06, "valueHex": "5B07"}, {"tag": 0x08, "value": "admin"}, {"tag": 0x09, "value": "password"}, {"tag": 0x0A, "value": 0x00}], "category": "配网/MQTT", "title": "配置 MQTT 地址", "dangerous": True},
    "wifi.scanOn": {"command": 0x19, "dataHex": "01", "category": "WiFi", "title": "开启 WiFi 扫描"},
    "wifi.scanOff": {"command": 0x19, "dataHex": "00", "category": "WiFi", "title": "关闭 WiFi 扫描", "orderAfterCaseId": "wifi.list", "orderOffset": 1},
    "wifi.list": {"command": 0x1A, "dataHex": "", "category": "WiFi", "title": "获取 WiFi 列表", "orderAfterCaseId": "wifi.scanOn", "orderOffset": 1},
    "event.ack": {"command": 0x70, "dataHex": "", "category": "事件上报", "title": "事件上报应答"},
    "resource.queryResume": {"command": 0xA3, "category": "资源传输", "title": "资源传输 0：查询续传点", "dangerous": True, "control": 0},
    "resource.init": {"command": 0xA3, "category": "资源传输", "title": "资源传输 1：初始化", "dangerous": True, "control": 1},
    "resource.pushPacket": {"command": 0xA3, "category": "资源传输", "title": "资源传输 2：发送数据包", "dangerous": True, "control": 2},
    "resource.finish": {"command": 0xA3, "category": "资源传输", "title": "资源传输 3：结束校验", "dangerous": True, "control": 3},
    "restore.factoryConfig": {"command": 0xB0, "tlv": [{"tag": 0x01, "value": 0x01}], "requiresDeviceSn": True, "category": "设备恢复", "title": "设备重置", "dangerous": True},
    "restore.reboot": {
        "command": 0xB0,
        "tlv": [{"tag": 0x01, "value": 0x02}],
        "requiresDeviceSn": True,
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
    "category": "设备信息",
    "title": "查询网络/MQTT 状态",
}
BLE_PRESETS.update(
    {
        "devInfo.queryStateSummary": {
            "command": 0x01,
            "dataHex": "01000400050006000D00",
            "category": "设备信息",
            "title": "查询设备状态汇总",
        },
        "devInfo.queryFirmwareSummary": {
            "command": 0x01,
            "dataHex": "0200080009001000",
            "category": "设备信息",
            "title": "查询固件版本汇总",
        },
        "devInfo.queryIdentitySummary": {
            "command": 0x01,
            "dataHex": "050007000100",
            "category": "设备信息",
            "title": "查询设备身份汇总",
        },
        "config.querySwitches": {
            "command": 0x07,
            "tlv": [
                {"tag": 0x02, "valueHex": ""},
                {"tag": 0x03, "valueHex": ""},
                {"tag": 0x04, "valueHex": ""},
                {"tag": 0x05, "valueHex": ""},
                {"tag": 0x14, "valueHex": ""},
            ],
            "category": "设备配置",
            "title": "查询开关配置汇总",
        },
        "config.queryTimeSettings": {
            "command": 0x07,
            "tlv": [
                {"tag": 0x06, "valueHex": ""},
                {"tag": 0x07, "valueHex": ""},
                {"tag": 0x08, "valueHex": ""},
                {"tag": 0x15, "valueHex": ""},
            ],
            "category": "设备配置",
            "title": "查询时间配置汇总",
        },
        "config.querySecuritySettings": {
            "command": 0x07,
            "tlv": [
                {"tag": 0x02, "valueHex": ""},
                {"tag": 0x05, "valueHex": ""},
                {"tag": 0x14, "valueHex": ""},
            ],
            "category": "设备配置",
            "title": "查询安全配置汇总",
        },
        "config.queryMotionSettings": {
            "command": 0x07,
            "tlv": [
                {"tag": 0x03, "valueHex": ""},
                {"tag": 0x04, "valueHex": ""},
                {"tag": 0x15, "valueHex": ""},
            ],
            "category": "设备配置",
            "title": "查询开落锁配置汇总",
        },
        "config.queryAllSettings": {
            "command": 0x07,
            "tlv": [
                {"tag": 0x01, "valueHex": ""},
                {"tag": 0x02, "valueHex": ""},
                {"tag": 0x03, "valueHex": ""},
                {"tag": 0x04, "valueHex": ""},
                {"tag": 0x05, "valueHex": ""},
                {"tag": 0x06, "valueHex": ""},
                {"tag": 0x07, "valueHex": ""},
                {"tag": 0x08, "valueHex": ""},
                {"tag": 0x14, "valueHex": ""},
                {"tag": 0x15, "valueHex": ""},
            ],
            "category": "设备配置",
            "title": "查询全部设备配置",
        },
        "whitelist.queryAllPasswords": {
            "command": 0x13,
            "dataHex": ble_query_credential("", 0x00),
            "category": "白名单",
            "title": "查询全部密码白名单",
        },
        "whitelist.queryPrimaryAnyType": {
            "command": 0x13,
            "dataHex": ble_query_credential(BLE_PASSWORD_PRIMARY, 0xFF),
            "category": "白名单",
            "title": "按凭证查询全部类型白名单",
        },
        "whitelist.queryPasswordNotFound": {
            "command": 0x13,
            "dataHex": ble_query_credential("000000", 0x00),
            "category": "白名单",
            "title": "查询不存在密码白名单",
            "allowInvalid": True,
            "expectedCode": "0x00|0x13|0x21",
        },
        "access.queryPasswordRecords": {
            "command": 0x14,
            "dataHex": ble_access_record_filter(BLE_PASSWORD_PRIMARY, 0x00),
            "category": "通行记录",
            "title": "按密码查询通行记录",
        },
        "access.queryPasswordNamedRecords": {
            "command": 0x14,
            "dataHex": ble_access_record_filter(BLE_PASSWORD_PRIMARY, 0x00, "Test"),
            "category": "通行记录",
            "title": "按密码和用户名查询通行记录",
        },
        "access.queryTimeRangeRecords": {
            "command": 0x14,
            "dataHex": ble_access_record_filter("", 0xFF, "", "00C7A56500", "004C886700"),
            "category": "通行记录",
            "title": "按时间范围查询通行记录",
        },
    }
)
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
BLE_PASSWORD_VARIANT_CASES = {
    "whitelist.addPassword.effectiveTime": (
        BLE_PASSWORD_EFFECTIVE_TIME,
        "新增生效时间密码权限",
        {"begin_time_hex": "00C7A56500", "end_time_hex": "004C886700"},
    ),
    "whitelist.addPassword.count": (
        BLE_PASSWORD_COUNT,
        "新增次数生效密码权限",
        {"count": 3, "cycle_enabled": 0x10},
    ),
    "whitelist.addPassword.period": (
        BLE_PASSWORD_PERIOD,
        "新增时段1生效密码权限",
        {"period1_hex": "80700020FD00", "cycle_enabled": 0x02},
    ),
    "whitelist.addPassword.period2": (
        BLE_PASSWORD_PERIOD_2,
        "新增时段2生效密码权限",
        {"period2_hex": "B09A00C0A800", "cycle_enabled": 0x04},
    ),
    "whitelist.addPassword.period3": (
        BLE_PASSWORD_PERIOD_3,
        "新增时段3生效密码权限",
        {"period3_hex": "20FD00300B01", "cycle_enabled": 0x08},
    ),
    "whitelist.addPassword.week": (
        BLE_PASSWORD_WEEK,
        "新增周重复密码权限",
        {"week_repeat": 0x2A, "cycle_enabled": 0x01},
    ),
    "whitelist.addPassword.combined": (
        BLE_PASSWORD_COMBINED,
        "新增全部周期组合密码权限",
        {
            "begin_time_hex": "00C7A56500",
            "end_time_hex": "004C886700",
            "week_repeat": 0x2A,
            "period1_hex": "80700020FD00",
            "period2_hex": "B09A00C0A800",
            "period3_hex": "20FD00300B01",
            "count": 3,
            "cycle_enabled": 0x1F,
        },
    ),
}
for _case_id, (_password, _title, _fields) in BLE_PASSWORD_VARIANT_CASES.items():
    BLE_PRESETS[_case_id] = {
        "command": 0x10,
        "dataHex": ble_whitelist_record(_password, 0x00, 0x00, "Test", **_fields),
        "category": "白名单",
        "title": _title,
        "dangerous": True,
    }
    BLE_PRESETS[f"{_case_id}.query"] = {
        "command": 0x13,
        "dataHex": ble_query_credential(_password, 0x00),
        "category": "白名单",
        "title": f"查询{_title}",
        "internal": True,
    }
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

BLE_PRESETS.update(build_ble_physical_presets(BLE_PRESETS))

# NFC protocol command/TLV has not been supplied.  Keep this visible in the
# capability catalog without constructing or sending an invented device frame.
BLE_PRESETS["nfc.protocol.reserved"] = {
    "command": -1,
    "category": "NFC",
    "title": "NFC 凭证协议预留（待协议定义）",
    "offlineOnly": True,
    "requiredCapabilities": ["credential.nfc"],
}

BLE_PRESETS.update({
    "advanced.bleSession": {
        "command": -2,
        "category": "会话健壮性",
        "title": "错误密钥、认证超时与重复读写",
        "advancedGroup": "bleSession",
        "allowInvalid": True,
    },
    "advanced.bleResource": {
        "command": -2,
        "category": "资源传输异常",
        "title": "A4/A5/A6 错误流程协议响应",
        "advancedGroup": "bleResource",
        "allowInvalid": True,
    },
})

for _resource_type, _resource_label in BLE_RESOURCE_FILE_TYPES.items():
    if _resource_type == 1:  # WiFi firmware is upgraded through MQTT only.
        continue
    BLE_PRESETS[f"resource.type{_resource_type}.full"] = {
        "command": 0xA4,
        "category": "固件升级" if _resource_type in (0, 1, 2) else "资源传输",
        "title": (f"升级{_resource_label.split(' ', 1)[-1]}" if _resource_type in (0, 1, 2) else f"资源传输完整流程：{_resource_label}"),
        "dangerous": True,
        "resourceFlow": True,
        "fileType": _resource_type,
        "requiredCapabilities": (
            [BLE_CAPABILITY_RESOURCE_TYPE2]
            if _resource_type == 2
            else []
        ),
    }

BLE_RESOURCE_ERROR_CASES: dict[str, dict[str, Any]] = {
    "resource.error.a4.empty_file": {
        "title": "资源传输异常：A4 文件大小为 0",
        "resource": {"fileType": 0, "size": 0, "md5": "00112233445566778899AABBCCDDEEFF", "fileHex": "AA"},
        "errorContains": "大小",
    },
    "resource.error.a4.invalid_md5": {
        "title": "资源传输异常：A4 MD5 长度错误",
        "resource": {"fileType": 0, "size": 1, "md5": "0011", "fileHex": "AA"},
        "errorContains": "MD5",
    },
    "resource.error.a5.oversized_chunk": {
        "title": "资源传输异常：A5 单包超过 128 字节",
        "resource": {"fileType": 0, "size": 129, "md5": "00000000000000000000000000000000", "fileHex": "AA" * 129},
        "chunkSize": 129,
        "errorContains": "128",
    },
    "resource.error.a6.size_mismatch": {
        "title": "资源传输异常：A6 前文件大小与分包不一致",
        "resource": {"fileType": 0, "size": 2, "md5": "55A54008AD1BA589AA210D2629C1DF41", "fileHex": "AA"},
        "errorContains": "大小",
    },
    "resource.error.a6.md5_mismatch": {
        "title": "资源传输异常：A6 前 MD5 与分包不一致",
        "resource": {"fileType": 0, "size": 1, "md5": "00000000000000000000000000000000", "fileHex": "AA"},
        "errorContains": "MD5",
    },
}
for _case_id, _error_case in BLE_RESOURCE_ERROR_CASES.items():
    BLE_PRESETS[_case_id] = {
        "command": 0xA4,
        "category": "资源传输异常",
        "dangerous": True,
        "allowInvalid": True,
        "offlineOnly": True,
        "resourceErrorCase": _error_case,
        "requiredCapabilities": [],
        **{key: value for key, value in _error_case.items() if key == "title"},
    }

BLE_CASE_TIMING: dict[str, dict[str, int]] = {
    "control.unlock": {"verificationDelayMs": 1000, "postDelayMs": 1000},
    "control.lock": {"verificationDelayMs": 1000, "postDelayMs": 1000},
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
    "config.setBleAdvertise": {"verificationDelayMs": 600, "postDelayMs": 300},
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
    "wifi.scanOn": {"postDelayMs": 2000},
    "wifi.scanOff": {"postDelayMs": 500},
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
    "setConfig.invalidType": {"direction": "command", "cmd": "setConfig", "data": "doorInfo.openTimeout", "allowInvalid": True},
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
    "insertPermission.codeEmpty": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "", "repeat": 0}, "allowInvalid": True},
    "insertPermission.typeInvalid": {"direction": "command", "cmd": "insertPermission", "data": {"type": 99, "code": "777004", "repeat": 0}, "allowInvalid": True, "expectedCode": "300009"},
    "insertPermission.typeString": {"direction": "command", "cmd": "insertPermission", "data": {"type": "0", "code": "777005", "repeat": 0}, "allowInvalid": True},
    "insertPermission.repeatNegative": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777006", "repeat": -1}, "allowInvalid": True},
    "insertPermission.repeatString": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777007", "repeat": "0"}, "allowInvalid": True},
    "insertPermission.dataArray": {"direction": "command", "cmd": "insertPermission", "data": ["777008"], "allowInvalid": True},
    "insertPermission.effectiveTimeMissingEnd": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777101", "repeat": 0, "beginTime": 1780987745}},
    "insertPermission.effectiveTimeReversed": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777102", "repeat": 0, "beginTime": 1780988100, "endTime": 1780987745}},
    "insertPermission.weekOutOfRange": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777104", "repeat": 1, "weekRepeat": 128}, "allowInvalid": True},
    "insertPermission.period3InvalidType": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777107", "repeat": 8, "timePeriodBegin3": "64800", "timePeriodEnd3": 72000}, "allowInvalid": True},
    "insertPermission.countZero": {"direction": "command", "cmd": "insertPermission", "data": {"type": 0, "code": "777109", "repeat": 16, "times": 0}},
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
    **build_mqtt_alarm_cases(
        {
            "doorClosed": {"type": 0, "value": "0"},
            "doorOpened": {"type": 0, "value": "1"},
            "lockOpen": {"type": 1, "value": "1"},
            "lockClosed": {"type": 1, "value": "0"},
            "falseClose": {"type": 2},
            "openTimeout": {"type": 3},
            "closeTimeout": {"type": 4},
            "upgradeSuccess": {"type": 5, "value": "1"},
            "lowBattery": {"type": 6, "value": "VG004"},
            "lowBattery.main": {"type": 6},
            "upgradeFailed": {"type": 5, "value": "0"},
            "keyboardLocked": {"type": 7},
            "motorBlocked": {"type": 8},
            "tamper": {"type": 9},
            "fingerLocked": {"type": 10},
        }
    ),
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
    "control.reset",
    "upgradeFirmware",
    "upgradeFirmware.subDevice1",
    "upgradeFirmware.wifi",
    "upgradeFirmware.invalidType",
    "upgradeFirmware.invalidUrl",
    "upgradeFirmware.invalidMd5",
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

CASE_DEPENDENCIES = {
    "setConfig.sound": ["setConfig.soundOff"],
    "setConfig.unlock": ["setConfig.unlockOff"],
    "setConfig.lock": ["setConfig.lockOff"],
    "setConfig.keyboard": ["setConfig.keyboardOff"],
    "setConfig.keyboard.physical": ["setConfig.keyboardOff.physical"],
    "setConfig.multiSwitch": ["setConfig.multiSwitchOff"],
    "control.close": ["control.open"],
}

BLE_CASE_DEPENDENCIES = {
    "control.lock": ["control.unlock"],
    "wifi.list": ["wifi.scanOn"],
    "wifi.scanOff": ["wifi.list"],
    "net.configWifiMqtt": ["wifi.scanOff"],
    "config.autoLockOn.physical": ["config.autoLockOff.physical"],
    "config.keyboardOn.physical": ["config.keyboardOff.physical"],
}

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
    "insertPermission.codeEmpty": 430,
    "insertPermission.typeInvalid": 440,
    "insertPermission.typeString": 450,
    "insertPermission.repeatNegative": 460,
    "insertPermission.repeatString": 470,
    "insertPermission.dataArray": 480,
    "insertPermission.effectiveTimeMissingEnd": 490,
    "insertPermission.effectiveTimeReversed": 500,
    "insertPermission.weekOutOfRange": 520,
    "insertPermission.period3InvalidType": 550,
    "insertPermission.countZero": 570,
    "getPermission": 510,
    "getPermission.byType": 520,
    "getPermission.byCode": 530,
    "getPermission.codeAndType": 600,
    "getPermission.pageOne": 610,
    "getPermission.sizeOne": 620,
    "getPermission.pageLarge": 610,
    "getPermission.codeNotFound": 620,
    "getPermission.codeEmpty": 640,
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

# Compact catalog retained for the 004 family and unidentified models.
SUPPORTED_BLE_CASE_IDS = frozenset({
    "devInfo.queryStatus",
    "devInfo.queryBindStatus",
    "devInfo.queryMac",
    "devInfo.queryVersion",
    "config.querySn",
    "config.querySound",
    "config.soundOff",
    "config.soundOn",
    "config.queryKeyboard",
    "config.keyboardOff",
    "config.keyboardOn",
    "config.queryBleAdvertise",
    "config.setBleAdvertise",
    "config.queryAlerts",
    "config.alertsOff",
    "config.alertsOn",
    "config.queryAuthKey",
    "whitelist.queryFingerprint",
    "resource.type0.full",
    "bind.bindApp",
    "bind.unbindApp",
    "appBinding.bind",
    "appBinding.unbind",
})

BLE_FULL_FLOW_REPLACEMENTS.clear()


def ble_case_ids_for_model(model_id: str = "") -> frozenset[str]:
    model = normalize_ble_device_id(model_id)
    if model in {"001", "002"}:
        return frozenset(case_id for case_id in {**BLE_PRESETS, **BLE_EVENT_PRESETS}
                         if model == "002" or case_id != "calibrate.autoLock")
    return SUPPORTED_BLE_CASE_IDS

for _case_id, _preset in COMMAND_PRESETS.items():
    _preset["requiredCapabilities"] = required_capabilities_for_case(
        "mqtt",
        _case_id,
    )

for _case_id, _preset in {**BLE_PRESETS, **BLE_EVENT_PRESETS}.items():
    _preset["supportedModels"] = ([] if _case_id in SUPPORTED_BLE_CASE_IDS
                                  else ["002"] if _case_id == "calibrate.autoLock"
                                  else ["001", "002"])
    _preset["requiredCapabilities"] = required_capabilities_for_case(
        "ble",
        _case_id,
    )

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
    "setConfig.invalidType": ("配置设置", "配置设置 data 类型异常"),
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
    "insertPermission.codeEmpty": ("权限", "新增权限 code 为空"),
    "insertPermission.typeInvalid": ("权限", "新增权限 type 越界"),
    "insertPermission.typeString": ("权限", "新增权限 type 类型异常"),
    "insertPermission.repeatNegative": ("权限", "新增权限 repeat 负数"),
    "insertPermission.repeatString": ("权限", "新增权限 repeat 类型异常"),
    "insertPermission.dataArray": ("权限", "新增权限 data 数组异常"),
    "insertPermission.effectiveTimeMissingEnd": ("权限", "新增生效时间缺少 endTime"),
    "insertPermission.effectiveTimeReversed": ("权限", "新增生效时间起止倒置"),
    "insertPermission.weekOutOfRange": ("权限", "新增周重复 weekRepeat 越界"),
    "insertPermission.period3InvalidType": ("权限", "新增时段3开始时间类型异常"),
    "insertPermission.countZero": ("权限", "新增次数权限 times=0"),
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
                "defaultSelected": bool(preset.get("defaultSelected", not dangerous and not physical)),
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
                "requiredCapabilities": list(preset.get("requiredCapabilities") or []),
                "allowInvalid": bool(preset.get("allowInvalid") or preset.get("caseVariant") == "abnormal"),
                "advancedGroup": preset.get("advancedGroup"),
            }
        )
    return cases


def ble_case_suites(key: str, preset: dict[str, Any]) -> list[str]:
    if preset.get("physicalScenario"):
        return [BLE_SUITE_FULL]
    if key in BLE_FULL_FLOW_REPLACEMENTS:
        return [BLE_SUITE_PROTOCOL]
    return [BLE_SUITE_PROTOCOL, BLE_SUITE_FULL]


def list_ble_cases(model_id: str = "") -> list[dict[str, Any]]:
    visible_presets = [
        (key, preset)
        for key, preset in {**BLE_PRESETS, **BLE_EVENT_PRESETS}.items()
        if key in ble_case_ids_for_model(model_id) and not preset.get("internal")
    ]
    default_run_orders = {key: index * 100 for index, (key, _preset) in enumerate(visible_presets)}
    visible_by_key = {key: preset for key, preset in visible_presets}

    def relative_run_order(case_id: str, chain: set[str] | None = None) -> int:
        preset = visible_by_key.get(case_id)
        if not preset:
            return default_run_orders[case_id]
        source = str(preset.get("orderAfterCaseId") or preset.get("protocolCaseId") or "")
        visited = chain or set()
        if not source or source not in visible_by_key or source in visited:
            return default_run_orders[case_id]
        offset = int(preset.get("orderOffset") or (1 if preset.get("physicalScenario") else 0))
        return relative_run_order(source, {*visited, case_id}) + offset

    cases = []
    for key, preset in visible_presets:
        dangerous = is_dangerous_ble_preset(key, preset)
        physical = bool(preset.get("physicalScenario"))
        command = int(preset["command"])
        allow_invalid = bool(preset.get("allowInvalid"))
        if key == "restore.reboot":
            run_order = 999980
        elif key == "restore.factoryConfig":
            run_order = 999990
        elif preset.get("orderBeforeCaseId"):
            run_order = relative_run_order(str(preset["orderBeforeCaseId"])) - 2 + (1 if physical else 0)
        else:
            run_order = relative_run_order(key)
        suites = ble_case_suites(key, preset)
        dependencies = list(BLE_CASE_DEPENDENCIES.get(key, []))
        dependencies.extend(
            candidate_key
            for candidate_key, candidate_preset in visible_presets
            if str(candidate_preset.get("orderBeforeCaseId") or "") == key
            and set(suites).issubset(ble_case_suites(candidate_key, candidate_preset))
        )
        cases.append(
            {
                "id": key,
                "title": preset.get("title", key),
                "category": preset.get("category", "BLE"),
                "dangerous": dangerous,
                "defaultSelected": not dangerous and not allow_invalid and not physical,
                "suites": suites,
                "dependencies": list(dict.fromkeys(dependencies)),
                "runOrder": run_order,
                "direction": preset.get("direction", "command"),
                "cmd": "*" if command < 0 else f"0x{command:02X}",
                "matchData": preset.get("dataHex") or preset.get("tlv") or [],
                "requiredCapabilities": list(preset.get("requiredCapabilities") or []),
                "supportedModels": list(preset.get("supportedModels") or []),
                "allowInvalid": allow_invalid,
                "physicalScenario": preset.get("physicalScenario"),
                "physicalDigit": preset.get("physicalDigit"),
                "physicalPasswords": preset.get("physicalPasswords"),
                "verificationDelayMs": int(preset.get("verificationDelayMs") or 0),
                "postDelayMs": int(preset.get("postDelayMs") or 0),
                "advancedGroup": preset.get("advancedGroup"),
            }
        )
    return cases


def is_dangerous_ble_preset(key: str, preset: dict[str, Any]) -> bool:
    if key.startswith("resource."):
        return True
    title = str(preset.get("title") or "")
    return "重启" in title or "重置" in title or "恢复出厂" in title
