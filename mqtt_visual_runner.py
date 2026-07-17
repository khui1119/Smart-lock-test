from __future__ import annotations

import argparse
import html
import json
import mimetypes
import queue
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import mqtt_protocol as protocol
import ble_protocol


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
REPORT_ROOT = ROOT / "reports"
LISTEN_SESSIONS: dict[str, "ListenSession"] = {}
LISTEN_SESSIONS_LOCK = threading.Lock()
BLE_SESSIONS: dict[str, "BleConnectionSession"] = {}
BLE_SESSIONS_LOCK = threading.Lock()
BLE_SCAN_CACHE: dict[str, Any] = {}
BLE_SCAN_CACHE_LOCK = threading.Lock()
DEFAULT_BLE_SCAN_TIMEOUT = 8.0

BLE_RESOURCE_FILE_TYPES: dict[int, str] = {
    1: "0x01 外锁 BLE 固件",
    2: "0x02 触摸固件",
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
    "restore.factoryConfig": {"command": 0xB0, "tlv": [{"tag": 0x01, "value": 0x01}], "category": "设备恢复", "title": "配置恢复出厂", "dangerous": True},
    "restore.reboot": {"command": 0xB0, "tlv": [{"tag": 0x01, "value": 0x02}], "category": "设备恢复", "title": "设备重启", "dangerous": True},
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
    "setConfig.sysTime": {"direction": "command", "cmd": "setConfig", "data": cfg("sysInfo", "sysTime", "__NOW__")},
    "setConfig.sound": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "sound", 1)},
    "setConfig.unlock": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "unlock", 1)},
    "setConfig.lock": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "lock", 1)},
    "setConfig.keyboard": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "keyboard", 1)},
    "setConfig.openTimeoutZero": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "openTimeout", 0)},
    "setConfig.soundOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "sound", 0)},
    "setConfig.unlockOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "unlock", 0)},
    "setConfig.lockOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "lock", 0)},
    "setConfig.keyboardOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "keyboard", 0)},
    "setConfig.multiSwitch": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"sound": 1, "unlock": 1, "lock": 1, "keyboard": 1}},
    },
    "setConfig.multiSwitchOff": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"sound": 0, "unlock": 0, "lock": 0, "keyboard": 0}},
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
    "getPermission.typeInvalid": {"direction": "command", "cmd": "getPermission", "data": {"page": 0, "size": 5, "type": 99}, "allowInvalid": True},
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
    "insertPermission.password.effectiveTime": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_EFFECTIVE_TIME,
    },
    "insertPermission.password.count": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_COUNT,
    },
    "insertPermission.password.period": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PERIOD,
    },
    "insertPermission.password.period2": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PERIOD_2,
    },
    "insertPermission.password.period3": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_PERIOD_3,
    },
    "insertPermission.password.week": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_WEEK,
    },
    "insertPermission.password.combined": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_COMBINED,
    },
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
    "delPermission.notFound": {"direction": "command", "cmd": "delPermission", "data": {"type": 0, "code": "NO_SUCH_PERMISSION"}},
    "delPermission.byType": {"direction": "command", "cmd": "delPermission", "data": {"type": 0, "code": ""}},
    "delPermission.byCode": {"direction": "command", "cmd": "delPermission", "data": {"code": "755002"}},
    "delPermission.clearAll": {"direction": "command", "cmd": "delPermission", "data": {}},
    "delPermission.invalidType": {"direction": "command", "cmd": "delPermission", "data": "123456", "allowInvalid": True},
    "delPermission.batch": {"direction": "command", "cmd": "delPermission", "data": [{"type": 0, "code": "654321"}, {"type": 0, "code": "654322"}], "allowInvalid": True},
    "delPermission.missingCode": {"direction": "command", "cmd": "delPermission", "data": {"type": 0}},
    "delPermission.typeInvalid": {"direction": "command", "cmd": "delPermission", "data": {"type": 99, "code": "133456"}, "allowInvalid": True},
    "control.reboot": {
        "direction": "command",
        "cmd": "control",
        "data": {"command": 0},
        "waitForEvent": {"cmd": "connect"},
        "eventTimeout": 30,
    },
    "control.open": {"direction": "command", "cmd": "control", "data": {"command": 1}},
    "control.close": {"direction": "command", "cmd": "control", "data": {"command": 2}},
    "control.reset": {"direction": "command", "cmd": "control", "data": {"command": 4}},
    "control.invalidCommand": {"direction": "command", "cmd": "control", "data": {"command": 99}, "allowInvalid": True},
    "control.commandNegative": {"direction": "command", "cmd": "control", "data": {"command": -1}, "allowInvalid": True},
    "control.missingCommand": {"direction": "command", "cmd": "control", "data": {}, "allowInvalid": True},
    "control.invalidType": {"direction": "command", "cmd": "control", "data": {"command": "1"}, "allowInvalid": True},
    "control.dataNull": {"direction": "command", "cmd": "control", "data": None, "allowInvalid": True},
    "control.dataArray": {"direction": "command", "cmd": "control", "data": [1], "allowInvalid": True},
    "upgradeFirmware": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
        "waitForEvent": {"cmd": "connect"},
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
        "waitForEvent": {"cmd": "connect"},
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
        "data": {"result": 1},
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
UPGRADE_TYPE_NAMES = {0: "本机", 1: "子设备 1", 2: "WiFi 固件"}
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

CASE_DEPENDENCIES = {}

CASE_RUN_ORDER = {
    "insertPermission.password": 300,
    "insertPermission.password.duplicate": 305,
    "insertPermission.password.effectiveTime": 310,
    "insertPermission.password.count": 320,
    "insertPermission.password.period": 330,
    "insertPermission.password.period2": 340,
    "insertPermission.password.period3": 350,
    "insertPermission.password.week": 360,
    "insertPermission.password.combined": 370,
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
    "delPermission.byType": 840,
    "delPermission.byCode": 860,
    "delPermission.clearAll": 880,
    "delPermission.batch": 890,
    "delPermission.notFound": 900,
    "delPermission.invalidType": 910,
    "delPermission.missingCode": 920,
    "delPermission.typeInvalid": 930,
    "control.commandNegative": 1010,
    "control.dataNull": 1020,
    "control.dataArray": 1030,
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
    "setConfig.sysTime": ("配置设置", "设置系统时间"),
    "setConfig.sound": ("配置设置", "开启锁声音"),
    "setConfig.unlock": ("配置设置", "开启开锁开关"),
    "setConfig.lock": ("配置设置", "开启关锁开关"),
    "setConfig.keyboard": ("配置设置", "开启键盘开关"),
    "setConfig.openTimeoutZero": ("配置设置", "设置开门超时为 0"),
    "setConfig.soundOff": ("配置设置", "关闭锁声音"),
    "setConfig.unlockOff": ("配置设置", "关闭开锁开关"),
    "setConfig.lockOff": ("配置设置", "关闭关锁开关"),
    "setConfig.keyboardOff": ("配置设置", "关闭键盘开关"),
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
    "insertPermission.password.effectiveTime": ("权限", "新增生效时间密码权限"),
    "insertPermission.password.count": ("权限", "新增次数生效密码权限"),
    "insertPermission.password.period": ("权限", "新增时段1生效密码权限"),
    "insertPermission.password.period2": ("权限", "新增时段2生效密码权限"),
    "insertPermission.password.period3": ("权限", "新增时段3生效密码权限"),
    "insertPermission.password.week": ("权限", "新增周重复密码权限"),
    "insertPermission.password.combined": ("权限", "新增全部周期组合密码权限"),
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
    "control.close": ("远程控制", "远程关门"),
    "control.reset": ("远程控制", "设备重置"),
    "control.invalidCommand": ("远程控制", "远程控制命令异常"),
    "control.commandNegative": ("远程控制", "远程控制命令负数边界"),
    "control.missingCommand": ("远程控制", "远程控制缺少命令"),
    "control.invalidType": ("远程控制", "远程控制命令类型异常"),
    "control.dataNull": ("远程控制", "远程控制 data 为空"),
    "control.dataArray": ("远程控制", "远程控制 data 数组异常"),
    "upgradeFirmware": ("远程升级", "本机升级"),
    "upgradeFirmware.subDevice1": ("远程升级", "子设备 1 升级"),
    "upgradeFirmware.wifi": ("远程升级", "WiFi 固件升级"),
    "upgradeFirmware.busyCommand": ("远程升级", "本机升级过程中查询配置"),
    "upgradeFirmware.busyCommand.subDevice1": ("远程升级", "子设备升级过程中查询配置"),
    "upgradeFirmware.busyCommand.wifi": ("远程升级", "WiFi 升级过程中查询配置"),
    "upgradeFirmware.invalidType": ("远程升级", "升级类型异常"),
    "upgradeFirmware.invalidUrl": ("远程升级", "升级 URL 异常"),
    "upgradeFirmware.invalidMd5": ("远程升级", "升级 MD5 异常"),
    "upgradeFirmware.missingUrl": ("远程升级", "升级缺少 URL"),
    "upgradeFirmware.missingType": ("远程升级", "升级缺少 type"),
    "upgradeFirmware.missingMd5": ("远程升级", "升级缺少 MD5"),
    "upgradeFirmware.typeString": ("远程升级", "升级 type 类型异常"),
    "upgradeFirmware.urlEmpty": ("远程升级", "升级 URL 为空"),
    "upgradeFirmware.md5Empty": ("远程升级", "升级 MD5 为空"),
    "upgradeFirmware.dataNull": ("远程升级", "升级 data 为空"),
    "event.connect": ("事件上报", "连接上报"),
    "event.alarm.doorClosed": ("告警上报", "门关"),
    "event.alarm.doorOpened": ("告警上报", "门开"),
    "event.alarm.lockOpen": ("告警上报", "锁开"),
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
        cases.append(
            {
                "id": key,
                "title": title,
                "category": category,
                "dangerous": key in DANGEROUS_PRESETS,
                "defaultSelected": key not in DANGEROUS_PRESETS,
                "dependencies": CASE_DEPENDENCIES.get(key, []),
                "runOrder": CASE_RUN_ORDER.get(key, len(cases) * 10),
                "direction": preset.get("direction", "command"),
                "cmd": preset.get("cmd", key),
                "matchData": preset.get("data"),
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
        command = int(preset["command"])
        allow_invalid = bool(preset.get("allowInvalid"))
        cases.append(
            {
                "id": key,
                "title": preset.get("title", key),
                "category": preset.get("category", "BLE"),
                "dangerous": dangerous,
                "defaultSelected": not dangerous and not allow_invalid,
                "dependencies": [],
                "runOrder": len(cases) * 10,
                "direction": preset.get("direction", "command"),
                "cmd": "*" if command < 0 else f"0x{command:02X}",
                "matchData": preset.get("dataHex") or preset.get("tlv") or [],
                "allowInvalid": allow_invalid,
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


def ble_preset_for_request(case_id: str, request: dict[str, Any]) -> dict[str, Any] | None:
    preset = BLE_PRESETS.get(case_id)
    if not preset:
        return None
    preset = dict(preset)
    if case_id == "net.configWifiMqtt":
        preset["tlv"] = build_ble_net_mqtt_tlv(request.get("netMqtt") or {})
    if preset.get("resourceFlow"):
        return preset
    return preset


def build_ble_net_mqtt_tlv(config: dict[str, Any]) -> list[dict[str, Any]]:
    ssid = str(config.get("wifiSsid") or "").strip()
    mqtt_host = str(config.get("mqttHost") or "").strip()
    if not ssid:
        raise ble_protocol.ProtocolError("配置 WiFi/MQTT 前请填写 WiFi SSID")
    if not mqtt_host:
        raise ble_protocol.ProtocolError("配置 WiFi/MQTT 前请填写 MQTT 地址")
    port = max(1, min(65535, int(config.get("mqttPort") or 1883)))
    keep_alive = max(1, min(65535, int(config.get("keepAlive") or 60)))
    return [
        {"tag": 0x01, "value": 0x00},
        {"tag": 0x02, "value": ssid},
        {"tag": 0x03, "value": str(config.get("wifiPassword") or "")},
        {"tag": 0x04, "value": 0x00},
        {"tag": 0x05, "value": mqtt_host},
        {"tag": 0x06, "valueHex": port.to_bytes(2, "little").hex().upper()},
        {"tag": 0x08, "value": str(config.get("mqttUsername") or "")},
        {"tag": 0x09, "value": str(config.get("mqttPassword") or "")},
        {"tag": 0x0A, "value": int(config.get("qos") or 0)},
        {"tag": 0x0B, "valueHex": keep_alive.to_bytes(2, "little").hex().upper()},
        {"tag": 0x0C, "value": int(config.get("tls") or 0)},
    ]


def build_ble_resource_tlv(preset: dict[str, Any], resource: dict[str, Any]) -> list[dict[str, Any]]:
    file_type = int(resource.get("fileType") or 1)
    if file_type not in BLE_RESOURCE_FILE_TYPES:
        raise ble_protocol.ProtocolError("资源文件类型必须是 1~11")
    size = max(0, int(resource.get("size") or 0))
    md5_hex = normalize_hex_string(str(resource.get("md5") or ""))
    if size <= 0:
        raise ble_protocol.ProtocolError("资源传输开始需要选择对应文件")
    if len(md5_hex) != 32:
        raise ble_protocol.ProtocolError("资源文件 MD5 必须是 16 字节")
    return [
        {"tag": 0x01, "value": file_type},
        {"tag": 0x02, "valueHex": size.to_bytes(4, "little").hex()},
        {"tag": 0x03, "valueHex": md5_hex},
    ]


def build_ble_resource_chunks(resource: dict[str, Any], chunk_size: int = 128) -> list[dict[str, Any]]:
    file_hex = normalize_hex_string(str(resource.get("fileHex") or ""))
    if not file_hex:
        raise ble_protocol.ProtocolError("资源传输需要选择对应资源文件")
    if len(file_hex) % 2:
        raise ble_protocol.ProtocolError("资源文件 HEX 长度必须为偶数")
    try:
        file_bytes = bytes.fromhex(file_hex)
    except ValueError as exc:
        raise ble_protocol.ProtocolError("资源文件 HEX 包含非法字符") from exc
    if not file_bytes:
        raise ble_protocol.ProtocolError("资源文件不能为空")
    if chunk_size < 1 or chunk_size > 128:
        raise ble_protocol.ProtocolError("Windows BLE 单包资源数据不能超过 128 字节")
    return [
        {"packetNo": packet_no, "chunkHex": file_bytes[offset : offset + chunk_size].hex().upper()}
        for packet_no, offset in enumerate(range(0, len(file_bytes), chunk_size))
    ]


def build_ble_resource_flow_frames(preset: dict[str, Any], resource: dict[str, Any], ble_config: dict[str, Any]) -> list[tuple[str, ble_protocol.BleFrame, bool]]:
    file_type = int(preset.get("fileType") or resource.get("fileType") or 1)
    merged = dict(resource)
    merged["fileType"] = file_type
    chunks = build_ble_resource_chunks(merged, 128)
    size = int(merged.get("size") or 0)
    md5_hex = normalize_hex_string(str(merged.get("md5") or ""))
    if size <= 0:
        raise ble_protocol.ProtocolError("资源传输需要资源文件大小")
    if len(md5_hex) != 32:
        raise ble_protocol.ProtocolError("资源文件 MD5 必须是 16 字节")

    frames: list[tuple[str, ble_protocol.BleFrame, bool]] = []
    start_preset = {
        "command": 0xA4,
        "tlv": build_ble_resource_tlv({}, {"fileType": file_type, "size": size, "md5": md5_hex}),
    }
    frames.append(("A4 开始传输", ble_protocol.build_case_request(start_preset, ble_config), True))
    for index, chunk in enumerate(chunks):
        wait_reply = index == len(chunks) - 1
        data_hex = chunk["packetNo"].to_bytes(2, "little").hex() + chunk["chunkHex"]
        push_preset = {"command": 0xA5, "dataHex": data_hex}
        frames.append((f"A5 发送数据包 #{chunk['packetNo']}", ble_protocol.build_case_request(push_preset, ble_config), wait_reply))
    frames.append(("A6 结束校验", ble_protocol.build_case_request({"command": 0xA6, "dataHex": ""}, ble_config), True))
    return frames


def ble_resource_version_query_preset(file_type: int) -> dict[str, Any] | None:
    if file_type == 1:
        return {"command": 0x01, "dataHex": "0200", "versionTag": "0x02", "versionName": "外锁 BLE 固件版本"}
    if file_type == 2:
        return {"command": 0x01, "dataHex": "0800", "versionTag": "0x08", "versionName": "触摸固件版本"}
    return None


def normalize_hex_string(value: str) -> str:
    return "".join(ch for ch in value if ch not in " \n\r\t_-:").upper()


def build_ble_message(request: dict[str, Any]) -> dict[str, Any]:
    case_id = request.get("caseId") or request.get("id")
    preset = ble_preset_for_request(case_id, request)
    if not preset:
        command = int(str(request.get("cmd", "0")).replace("0x", ""), 16)
        preset = {"command": command, "dataHex": request.get("dataHex", "")}
    if preset.get("resourceFlow"):
        frames = build_ble_resource_flow_frames(preset, request.get("resource") or {}, request.get("ble") or {})
        first_frame = frames[0][1]
        return {
            "ok": True,
            "topic": "BLE GATT Write",
            "payload": {
                **ble_protocol.frame_summary(first_frame),
                "resourceFlow": True,
                "fileType": preset.get("fileType"),
                "steps": [
                    {"label": label, "waitReply": wait_reply, "payload": ble_protocol.frame_summary(frame)}
                    for label, frame, wait_reply in frames
                ],
            },
            "json": first_frame.hex,
        }
    frame = ble_protocol.build_case_request(preset, request.get("ble") or {})
    return {"ok": True, "topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame), "json": frame.hex}


def scan_ble_devices(request: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    return asyncio.run(scan_ble_devices_async(request))


async def scan_ble_devices_async(request: dict[str, Any]) -> dict[str, Any]:
    bleak = ble_protocol.import_bleak()
    keyword = normalize_ble_keyword(request.get("sn") or request.get("keyword") or "")
    timeout = max(DEFAULT_BLE_SCAN_TIMEOUT, float(request.get("timeout") or DEFAULT_BLE_SCAN_TIMEOUT))
    discovered = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
    devices = []
    values = discovered.values() if isinstance(discovered, dict) else discovered
    for item in values:
        device, adv = item if isinstance(item, tuple) else (item, None)
        summary = summarize_ble_device(device, adv)
        cache_ble_device(summary.get("address"), device)
        haystack = normalize_ble_keyword(" ".join(str(value) for value in summary.values() if value is not None))
        summary["matched"] = bool(keyword and keyword in haystack)
        if (not keyword or summary["matched"]) and summary.get("isSmartLock"):
            devices.append(summary)
    devices.sort(key=lambda item: (not item.get("matched"), -(item.get("rssi") or -999)))
    return {"ok": True, "keyword": request.get("sn") or request.get("keyword") or "", "devices": devices}


def cache_ble_device(address: str | None, device: Any) -> None:
    if not address or device is None:
        return
    with BLE_SCAN_CACHE_LOCK:
        BLE_SCAN_CACHE[str(address)] = device


def cached_ble_device(address: str) -> Any:
    if not address:
        return None
    with BLE_SCAN_CACHE_LOCK:
        return BLE_SCAN_CACHE.get(str(address))


def summarize_ble_device(device: Any, adv: Any) -> dict[str, Any]:
    name = getattr(device, "name", "") or getattr(adv, "local_name", "") or ""
    metadata = getattr(device, "metadata", {}) or {}
    manufacturer_data = getattr(adv, "manufacturer_data", None) or metadata.get("manufacturer_data") or {}
    service_data = getattr(adv, "service_data", None) or metadata.get("service_data") or {}
    service_uuids = getattr(adv, "service_uuids", None) or metadata.get("uuids") or []
    smartlock = parse_smartlock_manufacturer_data(manufacturer_data)
    return {
        "address": getattr(device, "address", ""),
        "name": name,
        "rssi": getattr(adv, "rssi", None) if adv is not None else getattr(device, "rssi", None),
        "details": str(getattr(device, "details", "")),
        "manufacturerData": encode_ble_data_map(manufacturer_data),
        "serviceData": encode_ble_data_map(service_data),
        "serviceUuids": list(service_uuids or []),
        **smartlock,
    }


def parse_smartlock_manufacturer_data(manufacturer_data: Any) -> dict[str, Any]:
    result = {"isKoodle": False, "isSmartLock": False, "sn": "", "deviceType": "other", "protocolVersion": "0x00"}
    if not isinstance(manufacturer_data, dict):
        return result
    raw = None
    for key, value in manufacturer_data.items():
        try:
            company_id = int(key)
        except (TypeError, ValueError):
            continue
        if company_id == 0x0FAA:
            raw = bytes(value)
            break
    if not raw or len(raw) < 8:
        return result | {"isKoodle": bool(raw)}
    model = raw[0] | (raw[1] << 8)
    model_map = {
        0x0002: ("L001", 0x30),
        0x0003: ("K004", 0x30),
        0x0004: ("L002", 0x30),
        0x0013: ("L006", 0x31),
        0x0015: ("K004_FP", 0x30),
    }
    if model not in model_map:
        return result | {"isKoodle": True}
    device_type, version = model_map[model]
    return {
        "isKoodle": True,
        "isSmartLock": True,
        "sn": raw[2:8].decode("ascii", errors="replace"),
        "deviceType": device_type,
        "protocolVersion": f"0x{version:02X}",
        "manufacturerRawHex": raw.hex().upper(),
    }


def encode_ble_data_map(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    encoded = {}
    for key, value in data.items():
        raw = bytes(value) if isinstance(value, (bytes, bytearray)) else str(value).encode("utf-8", errors="ignore")
        encoded[str(key)] = raw.hex().upper()
    return encoded


def normalize_ble_keyword(value: str) -> str:
    return "".join(ch for ch in str(value).upper() if ch not in " \n\r\t_-:")


def parse_auth_key(value: str) -> bytes:
    cleaned = str(value or "").strip()
    if not cleaned:
        return b""
    compact = "".join(ch for ch in cleaned if ch not in " \n\r\t_-:,{}")
    if len(compact) == 32:
        try:
            return bytes.fromhex(compact)
        except ValueError:
            pass
    raw = cleaned.encode("utf-8")
    if len(raw) != 16:
        raise ble_protocol.ProtocolError("认证秘钥必须是 16 字节 HEX 或 16 位文本")
    return raw


def choose_write_uuid(candidates: list[tuple[str, set[str]]]) -> str:
    for uuid, properties in candidates:
        if "write-without-response" in properties:
            return uuid
    return candidates[0][0]


def normalize_uuid(value: Any) -> str:
    return str(value).strip("{}").lower()


def resolve_ble_address_from_sn(config: dict[str, Any]) -> dict[str, Any]:
    keyword = config.get("scanSn") or config.get("snSearch") or ""
    if not keyword:
        config = dict(config)
        if config.get("address"):
            config["device"] = cached_ble_device(config["address"])
        return config
    scan_result = scan_ble_devices({"sn": keyword, "timeout": config.get("scanTimeout") or DEFAULT_BLE_SCAN_TIMEOUT})
    devices = scan_result.get("devices") or []
    matched = next((item for item in devices if item.get("matched")), None)
    if not matched:
        current = config.get("address")
        if current:
            matched = next((item for item in devices if item.get("address") == current), None)
        if not matched:
            raise ble_protocol.ProtocolError(f"未扫描到包含 SN/名称 {keyword} 的 BLE 设备")
    config = dict(config)
    config["address"] = matched["address"]
    config["matchedDevice"] = matched
    config["device"] = cached_ble_device(matched["address"])
    return config


class BleConnectionSession:
    def __init__(self, config: dict[str, Any]) -> None:
        self.session_id = protocol.serial_no()
        self.config = config
        self.address = config.get("address") or ""
        self.device = config.get("device")
        self.scan_sn = config.get("scanSn") or config.get("snSearch") or ""
        self.auth_key = parse_auth_key(config.get("authKey") or "")
        self.write_uuid = config.get("writeUuid") or ""
        self.notify_uuid = config.get("notifyUuid") or self.write_uuid
        self.notify_candidates: list[tuple[str, set[str]]] = []
        self.write_with_response = False
        self.authenticated = False
        self.timeout = float(config.get("timeout") or 8)
        self.messages: queue.Queue[bytes] = queue.Queue()
        self.events: list[dict[str, Any]] = []
        self.keepalive_interval = 15
        self.keepalive_frame = bytes.fromhex("55AA0F0700000030FF0000FFC7")
        self.keepalive_task = None
        self.command_lock = threading.Lock()
        self.loop = None
        self.client = None
        self.thread = threading.Thread(target=self._thread_main, daemon=True)
        self.ready = threading.Event()
        self.thread.start()
        if not self.ready.wait(timeout=2):
            raise ble_protocol.ProtocolError("BLE 会话线程启动超时")
        try:
            self._submit(self._connect())
        except Exception:
            if self.loop:
                self.loop.call_soon_threadsafe(self.loop.stop)
            raise

    def _thread_main(self) -> None:
        import asyncio

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()

    def _submit(self, coroutine, wait_timeout: float | None = None):
        import asyncio

        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        return future.result(timeout=wait_timeout or max(self.timeout + 2, 5))

    async def _connect(self) -> None:
        bleak = ble_protocol.import_bleak()
        if not self.address:
            raise ble_protocol.ProtocolError("请填写 BLE 设备地址")
        await self._connect_client(bleak)
        await self._resolve_characteristics()
        await self._start_notify_with_fallback()
        self.events.append({"type": "connect", "address": self.address, "writeUuid": self.write_uuid, "notifyUuid": self.notify_uuid})
        await self._authenticate()

    async def _connect_client(self, bleak: Any) -> None:
        target = self.device or cached_ble_device(self.address) or self.address
        try:
            self.client = bleak.BleakClient(target, timeout=self.timeout)
            await self.client.connect()
        except Exception as exc:
            message = str(exc)
            if "was not found" not in message and "not found" not in message.lower():
                raise
            self.events.append({"type": "connectRetry", "reason": message})
            await self._refresh_device_for_connect(bleak)
            target = self.device or self.address
            self.client = bleak.BleakClient(target, timeout=self.timeout)
            await self.client.connect()

    async def _refresh_device_for_connect(self, bleak: Any) -> None:
        keyword = normalize_ble_keyword(self.scan_sn)
        timeout = max(DEFAULT_BLE_SCAN_TIMEOUT, self.timeout)
        discovered = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
        values = discovered.values() if isinstance(discovered, dict) else discovered
        fallback = None
        for item in values:
            device, adv = item if isinstance(item, tuple) else (item, None)
            summary = summarize_ble_device(device, adv)
            cache_ble_device(summary.get("address"), device)
            if summary.get("address") == self.address:
                fallback = device
            haystack = normalize_ble_keyword(" ".join(str(value) for value in summary.values() if value is not None))
            if keyword and keyword in haystack and summary.get("isSmartLock"):
                self.address = summary.get("address") or self.address
                self.device = device
                return
        if fallback is not None:
            self.device = fallback
            return
        raise ble_protocol.ProtocolError(f"重新扫描后仍未找到 BLE 设备：{self.scan_sn or self.address}")

    async def _resolve_characteristics(self) -> None:
        if self.write_uuid and self.notify_uuid:
            return
        services = await self._get_services()
        write_candidates = []
        notify_candidates = []
        for service in services:
            service_uuid = normalize_uuid(getattr(service, "uuid", ""))
            if service_uuid != ble_protocol.SMARTLOCK_SERVICE_UUID:
                continue
            for char in getattr(service, "characteristics", []) or []:
                properties = {str(item).lower() for item in getattr(char, "properties", []) or []}
                uuid = normalize_uuid(getattr(char, "uuid", ""))
                if not uuid or uuid not in ble_protocol.SMARTLOCK_CHAR_UUIDS:
                    continue
                if "write" in properties or "write-without-response" in properties:
                    write_candidates.append((uuid, properties))
                if "notify" in properties or "indicate" in properties:
                    notify_candidates.append((uuid, properties))
        if not self.write_uuid and write_candidates:
            self.write_uuid = choose_write_uuid(write_candidates)
            props = next((properties for uuid, properties in write_candidates if uuid == self.write_uuid), set())
            self.write_with_response = "write-without-response" not in props and "write" in props
        self.notify_candidates = notify_candidates
        if self.notify_uuid and all(self.notify_uuid != uuid for uuid, _properties in self.notify_candidates):
            self.notify_candidates.insert(0, (self.notify_uuid, set()))
        if not self.notify_uuid and notify_candidates:
            self.notify_uuid = notify_candidates[0][0]
        if not self.write_uuid:
            raise ble_protocol.ProtocolError("未找到 SmartLock TX 特征 00010001/00010002")
        if not self.notify_uuid:
            raise ble_protocol.ProtocolError("未找到 SmartLock RX 通知特征 00010001/00010002")

    async def _start_notify_with_fallback(self) -> None:
        candidates = self.notify_candidates or [(self.notify_uuid, set())]
        errors = []
        for uuid, _properties in candidates:
            try:
                await self.client.start_notify(uuid, self._on_notify)
                self.notify_uuid = uuid
                return
            except Exception as exc:
                errors.append(f"{uuid}: {exc}")
                self.events.append({"type": "notify", "uuid": uuid, "status": "failed", "error": str(exc)})
        raise ble_protocol.ProtocolError("启动 BLE 通知失败：" + "；".join(errors))

    async def _authenticate(self) -> None:
        import asyncio

        if not self.auth_key:
            raise ble_protocol.ProtocolError("请填写认证秘钥")
        random_resp = await self._write_raw_and_wait(ble_protocol.smartlock_auth_get_random_frame(), self.timeout)
        random_packet = ble_protocol.parse_response(random_resp, ble_protocol.HEADER_55AA)
        if random_packet.command != 0x07 or random_packet.status != 0x00:
            raise ble_protocol.ProtocolError(f"获取认证随机数失败：{random_packet.as_dict()}")
        auth_resp = await self._write_raw_and_wait(ble_protocol.smartlock_auth_frame(random_packet.data, self.auth_key), self.timeout)
        auth_packet = ble_protocol.parse_response(auth_resp, ble_protocol.HEADER_55AA)
        if auth_packet.command != 0x08 or auth_packet.status != 0x00:
            raise ble_protocol.ProtocolError(f"认证失败：{auth_packet.as_dict()}")
        self.authenticated = True
        self.events.append({"type": "auth", "status": "ok"})
        self.keepalive_task = asyncio.create_task(self._keepalive_loop())

    async def _get_services(self):
        if hasattr(self.client, "get_services"):
            return await self.client.get_services()
        return self.client.services

    def _on_notify(self, sender: int, data: bytearray) -> None:
        self.messages.put(bytes(data))

    def write_and_wait(self, frame: ble_protocol.BleFrame, timeout: float) -> dict[str, Any]:
        result = self.write_and_collect(frame, timeout)
        return {
            "ok": True,
            "elapsedMs": result["elapsedMs"],
            "published": result["published"],
            "replyTopic": result["replyTopic"],
            "received": result["received"],
            "events": self.events,
        }

    def write_and_collect(self, frame: ble_protocol.BleFrame, timeout: float) -> dict[str, Any]:
        with self.command_lock:
            self._drain_messages()
            started = time.time()
            self._submit(self._write(frame))
            raw_messages = collect_ble_messages(self.messages, timeout)
        parsed = []
        for item in coalesce_ble_notify_frames(raw_messages):
            try:
                response = ble_protocol.parse_outer_response(item)
                payload = response.as_dict()
                payload["outerRawHex"] = ble_protocol.bytes_to_hex(item)
                payload["outerBcc"] = ble_protocol.byte_hex(item[-1])
                parsed.append(payload)
            except ble_protocol.ProtocolError as exc:
                parsed.append({"rawHex": ble_protocol.bytes_to_hex(item), "error": str(exc)})
        return {
            "elapsedMs": int((time.time() - started) * 1000),
            "published": {"topic": f"BLE GATT Write {self.write_uuid}", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": f"BLE Notify {self.notify_uuid}",
            "received": [{"topic": self.notify_uuid, "payload": item} for item in parsed],
        }

    def run_resource_flow(self, preset: dict[str, Any], resource: dict[str, Any], ble_config: dict[str, Any], timeout: float) -> dict[str, Any]:
        frames = build_ble_resource_flow_frames(preset, resource, ble_config)
        file_type = int(preset.get("fileType") or resource.get("fileType") or 0)
        version_preset = ble_resource_version_query_preset(file_type)
        expected_version = str(resource.get("expectedVersion") or "").strip()
        reconnect_timeout = float(resource.get("reconnectTimeout") or 90)
        if version_preset and not expected_version:
            raise ble_protocol.ProtocolError(f"{version_preset['versionName']}升级需要填写升级后的期望版本")
        started = time.time()
        steps = []
        received = []
        first_published = None
        if version_preset:
            before_result = self._query_resource_version(version_preset, timeout)
            steps.append({
                "label": f"升级前查询{version_preset['versionName']}",
                "waitReply": True,
                "status": "ok",
                "version": before_result["version"],
                "sentFrame": before_result["result"]["published"]["payload"],
                "received": before_result["result"]["received"],
                "elapsedMs": before_result["result"]["elapsedMs"],
            })
            received.extend(dict(message, stage=steps[-1]["label"]) for message in before_result["result"]["received"])
        for label, frame, wait_reply in frames:
            step_timeout = timeout if wait_reply else min(0.25, timeout)
            step_result = self.write_and_collect(frame, step_timeout)
            if first_published is None:
                first_published = step_result["published"]
            messages = step_result["received"]
            status = "ok" if messages or not wait_reply else "no_reply"
            firmware_reboot_step = bool(version_preset and frame.command == 0xA6)
            if wait_reply and not messages and not firmware_reboot_step:
                raise ble_protocol.ProtocolError(f"资源传输步骤无应答：{label}")
            for message in messages:
                payload = message.get("payload") if isinstance(message, dict) else None
                if isinstance(payload, dict) and payload.get("status") not in (None, "0x00"):
                    raise ble_protocol.ProtocolError(f"资源传输步骤失败：{label} status={payload.get('status')}")
            if wait_reply and not messages and firmware_reboot_step:
                status = "wait_reboot"
            steps.append({
                "label": label,
                "waitReply": wait_reply,
                "status": status,
                "sentFrame": step_result["published"]["payload"],
                "received": messages,
                "elapsedMs": step_result["elapsedMs"],
            })
            for message in messages:
                copied = dict(message)
                copied["stage"] = label
                received.append(copied)
            time.sleep(0.04)
        if version_preset:
            reconnect_started = time.time()
            self.reconnect_after_upgrade(reconnect_timeout)
            steps.append({
                "label": "升级后重新扫描连接并认证",
                "waitReply": True,
                "status": "ok",
                "elapsedMs": int((time.time() - reconnect_started) * 1000),
                "events": self.events,
            })
            after_result = self._query_resource_version(version_preset, timeout)
            actual_version = after_result["version"]
            version_status = "ok" if actual_version == expected_version else "mismatch"
            steps.append({
                "label": f"升级后查询{version_preset['versionName']}",
                "waitReply": True,
                "status": version_status,
                "expectedVersion": expected_version,
                "actualVersion": actual_version,
                "sentFrame": after_result["result"]["published"]["payload"],
                "received": after_result["result"]["received"],
                "elapsedMs": after_result["result"]["elapsedMs"],
            })
            received.extend(dict(message, stage=steps[-1]["label"]) for message in after_result["result"]["received"])
            if actual_version != expected_version:
                raise ble_protocol.ProtocolError(f"{version_preset['versionName']}升级闭环失败：期望 {expected_version}，实际 {actual_version}")
        return {
            "ok": True,
            "elapsedMs": int((time.time() - started) * 1000),
            "published": first_published or {"topic": f"BLE GATT Write {self.write_uuid}", "payload": {}},
            "replyTopic": f"BLE Notify {self.notify_uuid}",
            "received": received,
            "events": self.events,
            "steps": steps,
        }

    def _query_resource_version(self, version_preset: dict[str, Any], timeout: float) -> dict[str, Any]:
        frame = ble_protocol.build_case_request(version_preset, {"headerMode": "none"})
        result = self.write_and_collect(frame, timeout)
        version = ble_version_from_result(result, version_preset["versionTag"])
        if not version:
            raise ble_protocol.ProtocolError(f"未查询到{version_preset['versionName']}")
        return {"version": version, "result": result}

    def reconnect_after_upgrade(self, timeout: float) -> None:
        deadline = time.time() + max(timeout, self.timeout)
        last_error = ""
        self._submit(self._disconnect_client_only(), wait_timeout=max(self.timeout + 2, 5))
        while time.time() < deadline:
            try:
                self._submit(self._reconnect(), wait_timeout=max(self.timeout + DEFAULT_BLE_SCAN_TIMEOUT + 5, 15))
                return
            except Exception as exc:
                last_error = str(exc)
                time.sleep(2)
        raise ble_protocol.ProtocolError(f"升级后重新连接设备失败：{last_error}")

    async def _write(self, frame: ble_protocol.BleFrame) -> None:
        await self._write_raw(ble_protocol.build_outer_transparent(frame.raw), response=self.write_with_response)

    async def _disconnect_client_only(self) -> None:
        if self.keepalive_task:
            self.keepalive_task.cancel()
            self.keepalive_task = None
        if self.client is not None:
            try:
                await self.client.stop_notify(self.notify_uuid)
            except Exception:
                pass
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.authenticated = False
        self.events.append({"type": "upgradeDisconnect"})

    async def _reconnect(self) -> None:
        bleak = ble_protocol.import_bleak()
        await self._refresh_device_for_connect(bleak)
        await self._connect_client(bleak)
        await self._resolve_characteristics()
        await self._start_notify_with_fallback()
        self.events.append({"type": "upgradeReconnect", "address": self.address, "writeUuid": self.write_uuid, "notifyUuid": self.notify_uuid})
        await self._authenticate()

    async def _write_raw_and_wait(self, data: bytes, timeout: float) -> bytes:
        import asyncio

        self._drain_messages()
        await self._write_raw(data, response=self.write_with_response)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                return self.messages.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.05)
        raise ble_protocol.ProtocolError("BLE 认证等待应答超时")

    async def _write_raw(self, data: bytes, response: bool = False) -> None:
        import asyncio

        chunk_size = max(20, int(getattr(self.client, "mtu_size", 23) or 23) - 3)
        for offset in range(0, len(data), chunk_size):
            await self.client.write_gatt_char(self.write_uuid, data[offset : offset + chunk_size], response=response)
            await asyncio.sleep(0.01)

    async def _keepalive_loop(self) -> None:
        import asyncio

        while True:
            await asyncio.sleep(self.keepalive_interval)
            connected_attr = getattr(self.client, "is_connected", False) if self.client is not None else False
            connected = connected_attr() if callable(connected_attr) else bool(connected_attr)
            if not connected:
                return
            if not self.command_lock.acquire(blocking=False):
                continue
            try:
                await self._write_raw(self.keepalive_frame, response=self.write_with_response)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.events.append({"type": "keepalive", "status": "failed", "error": str(exc)})
                return
            finally:
                self.command_lock.release()

    def _drain_messages(self) -> None:
        while True:
            try:
                self.messages.get_nowait()
            except queue.Empty:
                return

    def status(self) -> dict[str, Any]:
        connected = False
        if self.client is not None:
            connected_attr = getattr(self.client, "is_connected", False)
            connected = connected_attr() if callable(connected_attr) else bool(connected_attr)
        return {
            "ok": True,
            "sessionId": self.session_id,
            "connected": connected,
            "address": self.address,
            "writeUuid": self.write_uuid,
            "notifyUuid": self.notify_uuid,
            "authenticated": self.authenticated,
            "events": self.events,
        }

    def poll(self) -> list[dict[str, Any]]:
        raw_messages = []
        while True:
            try:
                raw_messages.append(self.messages.get_nowait())
            except queue.Empty:
                break
        parsed = []
        for item in coalesce_ble_notify_frames(raw_messages):
            try:
                response = ble_protocol.parse_outer_response(item)
                payload = response.as_dict()
                payload["outerRawHex"] = ble_protocol.bytes_to_hex(item)
                payload["outerBcc"] = ble_protocol.byte_hex(item[-1])
                parsed.append({"topic": self.notify_uuid, "payload": payload})
            except ble_protocol.ProtocolError as exc:
                parsed.append({"topic": self.notify_uuid, "payload": {"rawHex": ble_protocol.bytes_to_hex(item), "error": str(exc)}})
        return parsed

    def stop(self) -> None:
        try:
            self._submit(self._disconnect())
        finally:
            if self.loop:
                self.loop.call_soon_threadsafe(self.loop.stop)

    async def _disconnect(self) -> None:
        import asyncio

        if self.keepalive_task is not None:
            self.keepalive_task.cancel()
            try:
                await self.keepalive_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            self.keepalive_task = None
        if self.client is not None:
            try:
                await self.client.stop_notify(self.notify_uuid)
            except Exception:
                pass
            await self.client.disconnect()
            self.events.append({"type": "disconnect"})


def connect_ble_session(request: dict[str, Any]) -> dict[str, Any]:
    config = resolve_ble_address_from_sn(request.get("ble") or request)
    session = None
    try:
        session = BleConnectionSession(config)
    except Exception:
        if session:
            session.stop()
        raise
    with BLE_SESSIONS_LOCK:
        BLE_SESSIONS[session.session_id] = session
    status = session.status()
    if config.get("matchedDevice"):
        status["matchedDevice"] = config["matchedDevice"]
    return status


def disconnect_ble_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.pop(session_id, None)
    if session:
        session.stop()
    return {"ok": True}


def ble_session_status(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    if not session:
        return {"ok": False, "connected": False, "error": "BLE 未连接"}
    return session.status()


def poll_ble_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    if not session:
        return {"ok": False, "error": "BLE 未连接"}
    return {
        "ok": True,
        "sessionId": session.session_id,
        "listenTopic": f"BLE Notify {session.notify_uuid}",
        "received": session.poll(),
        "events": session.events,
    }


def run_ble_visual_case(request: dict[str, Any]) -> dict[str, Any]:
    case_id = request.get("caseId") or request.get("id")
    preset = ble_preset_for_request(case_id, request)
    if not preset:
        raise ble_protocol.ProtocolError("BLE 测试项不存在")
    frame = ble_protocol.build_case_request(preset, request.get("ble") or {})
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    if not session:
        raise ble_protocol.ProtocolError("BLE 未连接，请先连接设备")
    if preset.get("resourceFlow"):
        return session.run_resource_flow(preset, request.get("resource") or {}, request.get("ble") or {}, float(request.get("timeout") or 5))
    return session.write_and_wait(frame, float(request.get("timeout") or 5))


def collect_ble_messages(messages: queue.Queue[bytes], timeout: float) -> list[bytes]:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        try:
            items.append(messages.get(timeout=0.1))
            break
        except queue.Empty:
            continue
    while True:
        try:
            items.append(messages.get_nowait())
        except queue.Empty:
            return items


def coalesce_ble_notify_frames(raw_messages: list[bytes]) -> list[bytes]:
    frames: list[bytes] = []
    buffer = b""
    for item in raw_messages:
        buffer += bytes(item)
        while True:
            start = buffer.find(ble_protocol.HEADER_55AA)
            if start < 0:
                buffer = b""
                break
            if start > 0:
                buffer = buffer[start:]
            if len(buffer) < 6:
                break
            data_len = int.from_bytes(buffer[4:6], "little")
            frame_len = 2 + 1 + 1 + 2 + data_len + 1
            if len(buffer) < frame_len:
                break
            frames.append(buffer[:frame_len])
            buffer = buffer[frame_len:]
    if buffer:
        frames.append(buffer)
    return frames or raw_messages


def ble_version_from_result(result: dict[str, Any], tag: str) -> str:
    expected = str(tag).upper()
    for message in result.get("received") or []:
        payload = message.get("payload") if isinstance(message, dict) else None
        if not isinstance(payload, dict):
            continue
        for item in payload.get("tlv") or []:
            if str(item.get("tag") or "").upper() != expected:
                continue
            text = str(item.get("valueText") or "").strip("\x00 \r\n\t")
            if text:
                return text
            raw_hex = str(item.get("valueHex") or "").replace(" ", "")
            try:
                return bytes.fromhex(raw_hex).decode("utf-8", errors="ignore").strip("\x00 \r\n\t")
            except ValueError:
                return ""
    return ""


def build_message(request: dict[str, Any]) -> protocol.MqttMessage:
    direction = request.get("direction", "command")
    device_uuid = request["uuid"]
    cmd = request["cmd"]
    data = request.get("data")
    if request.get("allowInvalid"):
        payload = protocol.build_message(cmd, device_uuid, data)
        if direction == "command":
            return protocol.MqttMessage(protocol.command_topic(device_uuid), payload)
        if direction == "event":
            return protocol.MqttMessage(protocol.EVENT_TOPIC, payload)
    if direction == "command":
        return protocol.cmd_request(cmd, device_uuid, data)
    if direction == "event":
        return protocol.event_report(cmd, device_uuid, data)
    raise protocol.ProtocolError("消息方向必须是 command 或 event")


def run_mqtt_case(request: dict[str, Any]) -> dict[str, Any]:
    message = build_message(request)
    broker = request.get("broker") or {}
    host = broker.get("host")
    if not host:
        raise protocol.ProtocolError("请填写 MQTT Host")

    mqtt = import_paho()
    port = int(broker.get("port") or 1883)
    keepalive = int(broker.get("keepalive") or 30)
    timeout = float(request.get("timeout") or 5)
    client_id = broker.get("clientId") or f"mqtt-visual-{protocol.serial_no()}"
    username = broker.get("username") or None
    password = broker.get("password") or None
    reply_topic = protocol.CMD_REPLY_TOPIC if request.get("direction", "command") == "command" else protocol.event_reply_topic(request["uuid"])
    received: queue.Queue[dict[str, Any]] = queue.Queue()
    events: list[dict[str, Any]] = []

    def on_connect(client, userdata, flags, reason_code, properties=None):
        events.append({"type": "connect", "reason": str(reason_code)})
        client.subscribe(reply_topic, qos=0)
        if request.get("waitForEvent"):
            client.subscribe(protocol.EVENT_TOPIC, qos=0)

    def on_message(client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        received.put({"topic": mqtt_message.topic, "payload": payload, "raw": raw})

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    if username:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.on_message = on_message

    started = time.time()
    try:
        client.connect(host, port, keepalive=keepalive)
        client.loop_start()
        time.sleep(0.25)
        publish_info = client.publish(message.topic, message.json(), qos=0)
        publish_info.wait_for_publish(timeout=timeout)
        replies = collect_command_replies(received, timeout, message.payload.get("serialNo"))
        during_upgrade_result = None
        during_upgrade = request.get("duringUpgrade")
        if during_upgrade and command_reply_succeeded(replies, message.payload.get("serialNo")):
            during_message = protocol.cmd_request(
                str(during_upgrade.get("cmd") or "getConfig"),
                request["uuid"],
                during_upgrade.get("data"),
            )
            during_publish = client.publish(during_message.topic, during_message.json(), qos=0)
            during_publish.wait_for_publish(timeout=timeout)
            during_replies = collect_command_replies(received, timeout, during_message.payload.get("serialNo"))
            replies.extend(
                item
                for item in during_replies
                if item.get("topic") == protocol.EVENT_TOPIC and item not in replies
            )
            during_upgrade_result = {
                "ok": True,
                "published": {"topic": during_message.topic, "payload": during_message.payload},
                "replyTopic": protocol.CMD_REPLY_TOPIC,
                "received": during_replies,
            }
        expected_event = request.get("waitForEvent")
        if expected_event and command_reply_succeeded(replies, message.payload.get("serialNo")) and not contains_expected_event(replies, request["uuid"], expected_event):
            replies.extend(collect_expected_event(received, float(request.get("eventTimeout") or timeout), request["uuid"], expected_event))
    finally:
        client.loop_stop()
        client.disconnect()

    return {
        "ok": True,
        "elapsedMs": int((time.time() - started) * 1000),
        "published": {"topic": message.topic, "payload": message.payload},
        "replyTopic": reply_topic,
        "received": replies,
        "events": events,
        "duringUpgrade": during_upgrade_result,
    }


def run_mqtt_listen(request: dict[str, Any]) -> dict[str, Any]:
    broker = request.get("broker") or {}
    host = broker.get("host")
    if not host:
        raise protocol.ProtocolError("请填写 MQTT Host")

    mqtt = import_paho()
    port = int(broker.get("port") or 1883)
    keepalive = int(broker.get("keepalive") or 30)
    timeout = float(request.get("timeout") or 5)
    client_id = broker.get("clientId") or f"mqtt-listen-{protocol.serial_no()}"
    username = broker.get("username") or None
    password = broker.get("password") or None
    topic = request.get("topic") or protocol.EVENT_TOPIC
    received: queue.Queue[dict[str, Any]] = queue.Queue()
    events: list[dict[str, Any]] = []
    subscribed = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        events.append({"type": "connect", "reason": str(reason_code)})
        client.subscribe(topic, qos=0)

    def on_subscribe(client, userdata, mid, reason_codes, properties=None):
        events.append({"type": "subscribe", "mid": mid})
        subscribed.set()

    def on_message(client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        received.put({"topic": mqtt_message.topic, "payload": payload, "raw": raw})

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    if username:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message

    started = time.time()
    try:
        client.connect(host, port, keepalive=keepalive)
        client.loop_start()
        if not subscribed.wait(timeout=min(timeout, 2)):
            events.append({"type": "subscribeTimeout", "message": "订阅确认超时，仍继续监听"})
        replies = collect_messages(received, timeout)
    finally:
        client.loop_stop()
        client.disconnect()

    return {
        "ok": True,
        "elapsedMs": int((time.time() - started) * 1000),
        "listenTopic": topic,
        "received": replies,
        "events": events,
    }


class ListenSession:
    def __init__(self, request: dict[str, Any]) -> None:
        broker = request.get("broker") or {}
        host = broker.get("host")
        if not host:
            raise protocol.ProtocolError("请填写 MQTT Host")
        self.session_id = protocol.serial_no()
        self.topic = request.get("topic") or protocol.EVENT_TOPIC
        self.events: list[dict[str, Any]] = []
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self.started = time.time()
        mqtt = import_paho()
        client_id = broker.get("clientId") or f"mqtt-live-{self.session_id}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        username = broker.get("username") or None
        password = broker.get("password") or None
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_message = self.on_message
        self.client.connect(host, int(broker.get("port") or 1883), keepalive=int(broker.get("keepalive") or 30))
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.events.append({"type": "connect", "reason": str(reason_code)})
        client.subscribe(self.topic, qos=0)

    def on_subscribe(self, client, userdata, mid, reason_codes, properties=None):
        self.events.append({"type": "subscribe", "mid": mid})

    def on_message(self, client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        self.messages.put({"topic": mqtt_message.topic, "payload": payload, "raw": raw})

    def poll(self) -> list[dict[str, Any]]:
        items = []
        while True:
            try:
                items.append(self.messages.get_nowait())
            except queue.Empty:
                return items

    def stop(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()


def start_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session = ListenSession(request)
    with LISTEN_SESSIONS_LOCK:
        LISTEN_SESSIONS[session.session_id] = session
    time.sleep(0.35)
    return {
        "ok": True,
        "sessionId": session.session_id,
        "listenTopic": session.topic,
        "events": session.events,
    }


def poll_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with LISTEN_SESSIONS_LOCK:
        session = LISTEN_SESSIONS.get(session_id)
    if not session:
        return {"ok": False, "error": "监听会话不存在或已停止"}
    return {
        "ok": True,
        "sessionId": session.session_id,
        "listenTopic": session.topic,
        "elapsedMs": int((time.time() - session.started) * 1000),
        "received": session.poll(),
        "events": session.events,
    }


def stop_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with LISTEN_SESSIONS_LOCK:
        session = LISTEN_SESSIONS.pop(session_id, None)
    if session:
        session.stop()
    return {"ok": True}


def collect_messages(messages: queue.Queue[dict[str, Any]], timeout: float) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        try:
            items.append(messages.get(timeout=0.2))
        except queue.Empty:
            if items:
                break
    return items


def collect_command_replies(messages: queue.Queue[dict[str, Any]], timeout: float, serial_no: str | None) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        try:
            item = messages.get(timeout=0.2)
        except queue.Empty:
            continue
        items.append(item)
        payload = item.get("payload")
        if (
            serial_no
            and isinstance(payload, dict)
            and serial_matches(serial_no, payload.get("serialNo"))
            and "code" in payload
        ):
            break
    return items


def command_reply_succeeded(items: list[dict[str, Any]], serial_no: str | None) -> bool:
    return any(
        isinstance(item.get("payload"), dict)
        and serial_matches(serial_no, item["payload"].get("serialNo"))
        and item["payload"].get("code") == protocol.SUCCESS_CODE
        for item in items
    )


def contains_expected_event(items: list[dict[str, Any]], device_uuid: str, expected: dict[str, Any]) -> bool:
    return any(
        item.get("topic") == protocol.EVENT_TOPIC
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("uuid") == device_uuid
        and item["payload"].get("cmd") == expected.get("cmd")
        for item in items
    )


def collect_expected_event(messages: queue.Queue[dict[str, Any]], timeout: float, device_uuid: str, expected: dict[str, Any]) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        try:
            item = messages.get(timeout=0.2)
        except queue.Empty:
            continue
        items.append(item)
        if contains_expected_event([item], device_uuid, expected):
            break
    return items


def serial_matches(request_serial: str | None, reply_serial: Any) -> bool:
    if not request_serial or not isinstance(reply_serial, str) or not reply_serial:
        return False
    return request_serial == reply_serial or request_serial.startswith(reply_serial) or reply_serial.startswith(request_serial)


def import_paho():
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise protocol.ProtocolError("缺少 paho-mqtt 依赖，请先运行：pip install -r requirements.txt") from exc
    return mqtt


class Handler(BaseHTTPRequestHandler):
    server_version = "MqttVisualRunner/1.0"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/presets":
            safe_batch = [key for key in COMMAND_PRESETS if key not in DANGEROUS_PRESETS]
            self.write_json({"presets": COMMAND_PRESETS, "safeBatch": safe_batch, "cases": list_cases()})
            return
        if parsed.path == "/api/ble/presets":
            safe_batch = [key for key, value in BLE_PRESETS.items() if not is_dangerous_ble_preset(key, value) and not value.get("allowInvalid")]
            self.write_json({"presets": BLE_PRESETS, "safeBatch": safe_batch, "cases": list_ble_cases()})
            return
        if parsed.path.startswith("/reports/"):
            self.serve_file(REPORT_ROOT, parsed.path.removeprefix("/reports/"))
            return
        path = "index.html" if parsed.path in {"", "/"} else parsed.path.lstrip("/")
        self.serve_static(path)

    def do_POST(self) -> None:
        try:
            body = self.read_json()
            if self.path == "/api/build":
                message = build_message(body)
                self.write_json({"ok": True, "topic": message.topic, "payload": message.payload, "json": message.json()})
                return
            if self.path == "/api/ble/build":
                self.write_json(build_ble_message(body))
                return
            if self.path == "/api/ble/connect":
                self.write_json(connect_ble_session(body))
                return
            if self.path == "/api/ble/scan":
                self.write_json(scan_ble_devices(body))
                return
            if self.path == "/api/ble/disconnect":
                self.write_json(disconnect_ble_session(body))
                return
            if self.path == "/api/ble/status":
                self.write_json(ble_session_status(body))
                return
            if self.path == "/api/ble/listen/poll":
                self.write_json(poll_ble_listen_session(body))
                return
            if self.path == "/api/run":
                self.write_json(run_mqtt_case(body))
                return
            if self.path == "/api/ble/run":
                self.write_json(run_ble_visual_case(body))
                return
            if self.path == "/api/listen":
                self.write_json(run_mqtt_listen(body))
                return
            if self.path == "/api/listen/start":
                self.write_json(start_listen_session(body))
                return
            if self.path == "/api/listen/poll":
                self.write_json(poll_listen_session(body))
                return
            if self.path == "/api/listen/stop":
                self.write_json(stop_listen_session(body))
                return
            if self.path == "/api/report":
                self.write_json(save_report(body))
                return
            self.write_json({"ok": False, "error": "接口不存在"}, status=404)
        except Exception as exc:
            self.write_json({"ok": False, "error": str(exc)}, status=400)

    def serve_static(self, relative_path: str) -> None:
        self.serve_file(WEB_ROOT, relative_path)

    def serve_file(self, root: Path, relative_path: str) -> None:
        target = (root / relative_path).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def write_json(self, payload: dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args: Any) -> None:
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MQTT protocol visual test runner")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    return parser.parse_args()


def save_report(body: dict[str, Any]) -> dict[str, Any]:
    records = body.get("records") or []
    summary = body.get("summary") or {}
    report_protocol = body.get("protocol") or "mqtt"
    if not isinstance(records, list):
        raise protocol.ProtocolError("报告 records 必须是数组")

    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = "ble" if report_protocol == "ble" else "mqtt"
    json_path = REPORT_ROOT / f"{prefix}_report_{stamp}.json"
    md_path = REPORT_ROOT / f"{prefix}_report_{stamp}.md"
    html_path = REPORT_ROOT / f"{prefix}_report_{stamp}.html"
    payload = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "protocol": report_protocol,
        "summary": summary,
        "records": records,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(payload), encoding="utf-8")
    html_path.write_text(render_html_report(payload), encoding="utf-8")
    md_path.chmod(0o444)
    html_path.chmod(0o444)
    return {
        "ok": True,
        "markdown": str(md_path),
        "html": str(html_path),
        "viewUrl": f"/reports/{html_path.name}",
        "json": str(json_path),
        "readOnly": True,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    records = report.get("records") or []
    if report.get("protocol") == "ble":
        return render_ble_markdown_report(report)
    title = "BLE 协议自动化测试报告" if report.get("protocol") == "ble" else "MQTT 协议自动化测试报告"
    lines = [
        f"# {title}",
        "",
        f"- 生成时间：{report.get('generatedAt', '')}",
        f"- 总用例数：{summary.get('total', len(records))}",
        f"- 成功：{summary.get('passed', 0)}",
        f"- 失败：{summary.get('failed', 0)}",
        f"- 未收到：{summary.get('noReply', 0)}",
        "",
        "## 目录",
        "",
    ]
    grouped = group_report_records(records)
    for group_index, (category, group_records) in enumerate(grouped, start=1):
        passed_count = sum(1 for _, record in group_records if record.get("status") == "成功")
        failed_count = sum(1 for _, record in group_records if record.get("status") == "失败")
        lines.extend([
            '<details class="report-directory-category">',
            (
                f"<summary><strong>{html_text(category)}</strong>（{len(group_records)} 条，"
                f'<span style="color:#12844a;font-weight:700">成功 {passed_count}</span>，'
                f'<span style="color:#bd2c22;font-weight:700">失败 {failed_count}</span>）</summary>'
            ),
            "<ul>",
        ])
        for case_number, (_, record) in enumerate(group_records, start=1):
            status = str(record.get("status") or "")
            status_color = "#12844a" if status == "成功" else "#bd2c22" if status == "失败" else "#667386"
            lines.append(
                f'<li><strong>用例 {case_number}：{html_text(record.get("name", ""))}</strong> '
                f'| <span style="color:{status_color};font-weight:700">{html_text(status)}</span> '
                f'| 原因：{html_text(report_reason(record))}</li>'
            )
        lines.extend(["</ul>", "</details>", ""])

    for group_index, (category, group_records) in enumerate(grouped, start=1):
        lines.extend([
            f'<a id="category-{group_index}"></a>',
            f"## {category}",
            "",
        ])
        for case_number, (_, record) in enumerate(group_records, start=1):
            reason = report_reason(record)
            lines.extend(
                [
                    f"### 用例 {case_number}：{record.get('name', '')}",
                    "",
                    f"- 结果：{markdown_status(record.get('status', ''))}",
                    f"- 成功/失败原因：{reason}",
                    f"- 时间：{record.get('time', '')}",
                    f"- CMD：{record.get('cmd', '')}",
                    f"- UUID：{record.get('uuid', '')}",
                    f"- 耗时：{record.get('elapsedMs', '')} ms",
                    f"- 接收条数：{len(record.get('received') or [])}",
                    f"- MQTT 地址：{record.get('broker', {}).get('host', '')}:{record.get('broker', {}).get('port', '')}",
                    "",
                    "**发送数据**",
                    "",
                    "```json",
                    json.dumps(record.get("sent", {}).get("payload", {}), ensure_ascii=False, indent=2),
                    "```",
                    "",
                    "**接收数据**",
                    "",
                    "```json",
                    json.dumps(record.get("received") or [], ensure_ascii=False, indent=2),
                    "```",
                ]
            )
            if record.get("error"):
                lines.extend(["**错误信息**", "", str(record["error"]), ""])
            lines.append("")
    return "\n".join(lines)


def group_report_records(records: list[dict[str, Any]]) -> list[tuple[str, list[tuple[int, dict[str, Any]]]]]:
    grouped: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, record in enumerate(records, start=1):
        category = str(record.get("category") or "未分类")
        grouped.setdefault(category, []).append((index, record))
    return list(grouped.items())


def markdown_status(status: Any) -> str:
    text = str(status or "")
    if text == "失败":
        return '<span style="display:inline-block;min-width:2.5em;white-space:nowrap;color:#bd2c22;font-weight:700">失败</span>'
    if text == "成功":
        return '<span style="display:inline-block;min-width:2.5em;white-space:nowrap;color:#12844a;font-weight:700">成功</span>'
    return text


def report_reason(record: dict[str, Any]) -> str:
    message = str(record.get("message") or "").strip()
    error = str(record.get("error") or "").strip()
    if message:
        return message
    if error:
        return error
    return "符合用例预期" if record.get("status") == "成功" else "未提供判定说明"


def markdown_table_text(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def render_html_report(report: dict[str, Any]) -> str:
    if report.get("protocol") == "ble":
        return render_ble_html_report(report)
    summary = report.get("summary") or {}
    records = report.get("records") or []
    protocol_name = "BLE" if report.get("protocol") == "ble" else "MQTT"
    sections = []
    for group_index, (category, group_records) in enumerate(group_report_records(records), start=1):
        passed_count = sum(1 for _, record in group_records if record.get("status") == "成功")
        failed_count = sum(1 for _, record in group_records if record.get("status") == "失败")
        details = []
        for index, record in group_records:
            status = str(record.get("status") or "")
            status_class = "passed" if status == "成功" else "failed" if status == "失败" else "other"
            sent_json = json.dumps(record.get("sent", {}).get("payload", {}), ensure_ascii=False, indent=2)
            received_json = json.dumps(record.get("received") or [], ensure_ascii=False, indent=2)
            details.append(
                f"<details class=\"case-detail\" id=\"case-{index}\">"
                f"<summary><span><b>用例 {index}</b>{html_text(record.get('name', ''))}<small>{html_text(record.get('cmd', ''))}</small></span>"
                f"<span class=\"result {status_class}\">{html_text(status)}</span></summary>"
                f"<p><strong>判定说明：</strong>{html_text(report_reason(record))}</p>"
                f"<p><strong>MQTT 地址：</strong>{html_text(record.get('broker', {}).get('host', ''))}:{html_text(record.get('broker', {}).get('port', ''))}</p>"
                "<h3>发送数据</h3>"
                f"<pre>{html_text(sent_json)}</pre>"
                "<h3>接收数据</h3>"
                f"<pre>{html_text(received_json)}</pre>"
                "</details>"
            )
        sections.append(
            f'<details class="category" id="category-{group_index}">'
            '<summary class="category-summary">'
            f'<strong>{html_text(category)}</strong>'
            f'<span class="category-counts"><b>{len(group_records)} 项</b><i class="passed">成功 {passed_count}</i><i class="failed">失败 {failed_count}</i></span>'
            '</summary>'
            f'<div class="category-content">{"".join(details)}</div></details>'
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{protocol_name} 协议自动化测试报告</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; color: #20262e; background: #f5f7f8; font: 14px/1.55 "Microsoft YaHei", sans-serif; }}
    main {{ width: min(1440px, calc(100% - 32px)); margin: 24px auto 48px; }}
    h1 {{ margin: 0 0 16px; font-size: 28px; letter-spacing: 0; }}
    .summary {{ display: flex; flex-wrap: wrap; gap: 8px 24px; margin-bottom: 18px; padding: 14px 16px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    .directory-title {{ margin: 20px 0 10px; font-size: 20px; }}
    .directory {{ display: grid; gap: 10px; }}
    .category {{ margin: 0; overflow: hidden; }}
    .category-summary {{ align-items: center; padding: 14px 16px; background: #eef3f6; }}
    .category-summary strong {{ font-size: 17px; }}
    .category-counts {{ display: flex; align-items: center; gap: 16px; }}
    .category-counts b, .category-counts i {{ font-style: normal; white-space: nowrap; }}
    .category-content {{ padding: 2px 12px 12px; border-top: 1px solid #d9dee3; }}
    .result {{ display: inline-block; min-width: 3em; font-weight: 700; text-align: center; white-space: nowrap; }}
    .passed {{ color: #087f46; }}
    .failed {{ color: #bd2c22; }}
    details {{ margin-top: 8px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    summary {{ display: flex; justify-content: space-between; gap: 16px; padding: 12px 14px; cursor: pointer; font-weight: 700; }}
    .case-detail summary > span:first-child {{ display: flex; align-items: center; gap: 10px; }}
    .case-detail summary b {{ color: #667386; font-size: 12px; }}
    .case-detail summary small {{ color: #667386; font-family: Consolas, monospace; font-weight: 400; }}
    details > p, details > h3, details > pre {{ margin-left: 14px; margin-right: 14px; }}
    h3 {{ margin-top: 18px; margin-bottom: 8px; font-size: 15px; }}
    pre {{ overflow: auto; padding: 12px; color: #17212b; background: #f3f5f6; border: 1px solid #e0e4e7; border-radius: 4px; font: 13px/1.5 Consolas, monospace; white-space: pre-wrap; word-break: break-word; }}
    code {{ font-family: Consolas, monospace; }}
    @media (max-width: 640px) {{ main {{ width: calc(100% - 16px); margin-top: 12px; }} h1 {{ font-size: 22px; }} .category-counts {{ gap: 8px; font-size: 12px; }} .case-detail summary > span:first-child {{ align-items: flex-start; flex-direction: column; gap: 2px; }} }}
  </style>
</head>
<body>
  <main>
    <h1>{protocol_name} 协议自动化测试报告</h1>
    <section class="summary">
      <span>生成时间：{html_text(report.get('generatedAt', ''))}</span>
      <span>总用例数：{html_text(summary.get('total', len(records)))}</span>
      <span>成功：{html_text(summary.get('passed', 0))}</span>
      <span>失败：{html_text(summary.get('failed', 0))}</span>
      <span>未收到：{html_text(summary.get('noReply', 0))}</span>
    </section>
    <h2 class="directory-title">测试目录</h2>
    <section class="directory" aria-label="按大类折叠的测试目录">{''.join(sections)}</section>
  </main>
</body>
</html>
"""


def html_text(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_ble_html_report(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    records = report.get("records") or []
    sections = []
    for group_index, (category, group_records) in enumerate(group_report_records(records), start=1):
        passed_count = sum(1 for _, record in group_records if record.get("status") == "成功")
        failed_count = sum(1 for _, record in group_records if record.get("status") == "失败")
        details = []
        for index, record in group_records:
            status = str(record.get("status") or "")
            status_class = "passed" if status == "成功" else "failed" if status == "失败" else "other"
            details.append(
                f"<details class=\"case-detail\" id=\"case-{index}\">"
                f"<summary><span><b>用例 {index}</b>{html_text(record.get('name', ''))}<small>{html_text(record.get('cmd', ''))}</small></span>"
                f"<span class=\"result {status_class}\">{html_text(status)}</span></summary>"
                f"<p><strong>判定说明：</strong>{html_text(report_reason(record))}</p>"
                f"<p><strong>设备：</strong>{html_text(record.get('uuid', ''))}</p>"
                f"<p><strong>发送帧：</strong><code>{html_text(ble_sent_frame(record))}</code></p>"
                f"<p><strong>返回帧：</strong><code>{html_text(ble_reply_frame(record) or '-')}</code></p>"
                "<h3>发送帧解析</h3>"
                f"<pre>{html_text(render_ble_frame_exchange_text(record))}</pre>"
                "<h3>返回帧解析</h3>"
                f"<pre>{html_text(render_ble_received_plain_text(record.get('received') or []))}</pre>"
                "</details>"
            )
        sections.append(
            f'<details class="category" id="category-{group_index}" open>'
            '<summary class="category-summary">'
            f'<strong>{html_text(category)}</strong>'
            f'<span class="category-counts"><b>{len(group_records)} 项</b><i class="passed">成功 {passed_count}</i><i class="failed">失败 {failed_count}</i></span>'
            '</summary>'
            f'<div class="category-content">{"".join(details)}</div></details>'
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BLE 协议自动化测试报告</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; color: #20262e; background: #f5f7f8; font: 14px/1.55 "Microsoft YaHei", sans-serif; }}
    main {{ width: min(1440px, calc(100% - 32px)); margin: 24px auto 48px; }}
    h1 {{ margin: 0 0 16px; font-size: 28px; letter-spacing: 0; }}
    .summary {{ display: flex; flex-wrap: wrap; gap: 8px 24px; margin-bottom: 18px; padding: 14px 16px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    .directory-title {{ margin: 20px 0 10px; font-size: 20px; }}
    .directory {{ display: grid; gap: 10px; }}
    .category {{ margin: 0; overflow: hidden; }}
    .category-summary {{ align-items: center; padding: 14px 16px; background: #eef3f6; }}
    .category-summary strong {{ font-size: 17px; }}
    .category-counts {{ display: flex; align-items: center; gap: 16px; }}
    .category-counts b, .category-counts i {{ font-style: normal; white-space: nowrap; }}
    .category-content {{ padding: 2px 12px 12px; border-top: 1px solid #d9dee3; }}
    .result {{ display: inline-block; min-width: 3em; font-weight: 700; text-align: center; white-space: nowrap; }}
    .passed {{ color: #087f46; }}
    .failed {{ color: #bd2c22; }}
    details {{ margin-top: 8px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    summary {{ display: flex; justify-content: space-between; gap: 16px; padding: 12px 14px; cursor: pointer; font-weight: 700; }}
    .case-detail summary > span:first-child {{ display: flex; align-items: center; gap: 10px; }}
    .case-detail summary b {{ color: #667386; font-size: 12px; }}
    .case-detail summary small {{ color: #667386; font-family: Consolas, monospace; font-weight: 400; }}
    details > p, details > h3, details > pre {{ margin-left: 14px; margin-right: 14px; }}
    h3 {{ margin-top: 18px; margin-bottom: 8px; font-size: 15px; }}
    pre {{ overflow: auto; padding: 12px; color: #17212b; background: #f3f5f6; border: 1px solid #e0e4e7; border-radius: 4px; font: 13px/1.5 Consolas, monospace; white-space: pre-wrap; word-break: break-word; }}
    code {{ font-family: Consolas, monospace; }}
    @media (max-width: 640px) {{ main {{ width: calc(100% - 16px); margin-top: 12px; }} h1 {{ font-size: 22px; }} .category-counts {{ gap: 8px; font-size: 12px; }} .case-detail summary > span:first-child {{ align-items: flex-start; flex-direction: column; gap: 2px; }} }}
  </style>
</head>
<body>
  <main>
    <h1>BLE 协议自动化测试报告</h1>
    <section class="summary">
      <span>生成时间：{html_text(report.get('generatedAt', ''))}</span>
      <span>总用例数：{html_text(summary.get('total', len(records)))}</span>
      <span>成功：{html_text(summary.get('passed', 0))}</span>
      <span>失败：{html_text(summary.get('failed', 0))}</span>
      <span>未收到：{html_text(summary.get('noReply', 0))}</span>
    </section>
    <h2 class="directory-title">测试目录</h2>
    <section class="directory" aria-label="按大类折叠的测试目录">{''.join(sections)}</section>
  </main>
</body>
</html>
"""


def render_ble_markdown_report(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    records = report.get("records") or []
    lines = [
        "# BLE 协议自动化测试报告",
        "",
        f"- 生成时间：{report.get('generatedAt', '')}",
        f"- 总用例数：{summary.get('total', len(records))}",
        f"- 成功：{summary.get('passed', 0)}",
        f"- 失败：{summary.get('failed', 0)}",
        f"- 未收到：{summary.get('noReply', 0)}",
        "",
        "| 序号 | 时间 | 用例 | CMD | 设备 | 结果 | 耗时(ms) | 发送帧 | 返回帧 | 接收条数 |",
        "| --- | --- | --- | --- | --- | --- | ---: | --- | --- | ---: |",
    ]
    for index, record in enumerate(records, start=1):
        lines.append(
            "| {index} | {time} | {name} | {cmd} | {uuid} | {status} | {elapsed} | `{sent}` | `{reply}` | {received} |".format(
                index=index,
                time=record.get("time", ""),
                name=record.get("name", ""),
                cmd=record.get("cmd", ""),
                uuid=record.get("uuid", ""),
                status=markdown_status(record.get("status", "")),
                elapsed=record.get("elapsedMs", ""),
                sent=ble_sent_frame(record),
                reply=ble_reply_frame(record),
                received=len(record.get("received") or []),
            )
        )

    for index, record in enumerate(records, start=1):
        lines.extend(
            [
                "",
                f"## 用例 {index}：{record.get('name', '')}",
                "",
                f"- 结果：{markdown_status(record.get('status', ''))}",
                f"- 说明：{record.get('message', '')}",
                f"- 设备：{record.get('uuid', '')}",
                f"- 发送帧：`{ble_sent_frame(record)}`",
                f"- 返回帧：`{ble_reply_frame(record)}`",
                "",
                "### 发送帧解析",
                "",
                "```text",
                render_ble_frame_exchange_text(record),
                "```",
                "",
                "### 返回帧解析",
                "",
                "```text",
                render_ble_received_plain_text(record.get("received") or []),
                "```",
            ]
        )
        if record.get("error"):
            lines.extend(["", "### 错误信息", "", str(record["error"])])
    lines.append("")
    return "\n".join(lines)


def ble_sent_frame(record: dict[str, Any]) -> str:
    frames = [item["sent"] for item in ble_frame_exchanges(record) if item.get("sent")]
    return " | ".join(frames)


def ble_reply_frame(record: dict[str, Any]) -> str:
    frames = [item["reply"] or "无" for item in ble_frame_exchanges(record)]
    return " | ".join(frames)


def ble_frame_exchanges(record: dict[str, Any]) -> list[dict[str, str]]:
    payload = record.get("sent", {}).get("payload", {})
    exchanges: list[dict[str, str]] = []

    def add(label: str, sent: Any, reply: Any) -> None:
        sent_text = str(sent or "")
        reply_text = str(reply or "")
        if sent_text or reply_text:
            exchanges.append({"label": str(label or "主请求"), "sent": sent_text, "reply": reply_text})

    for item in payload.get("preparations") or []:
        add(item.get("label") or "准备请求", item.get("sentFrame"), item.get("receivedFrame"))
    add("主请求", payload.get("rawHex"), first_ble_reply_frame(record.get("received") or []))
    for item in payload.get("verifications") or []:
        add(item.get("label") or "验证请求", item.get("sentFrame"), item.get("receivedFrame"))
    for item in payload.get("restorations") or []:
        add(item.get("label") or "恢复请求", item.get("sentFrame"), item.get("receivedFrame"))
        add(f"{item.get('label') or '恢复请求'}确认", item.get("confirmationSentFrame"), item.get("confirmationReceivedFrame"))
    return exchanges


def first_ble_reply_frame(messages: list[Any]) -> str:
    for message in flatten_ble_report_messages(messages):
        payload = message.get("payload") if isinstance(message, dict) else {}
        if isinstance(payload, dict):
            return str(payload.get("outerRawHex") or payload.get("rawHex") or "")
    return ""


def flatten_ble_report_messages(messages: list[Any]) -> list[dict[str, Any]]:
    output = []
    for item in messages:
        if isinstance(item, dict) and isinstance(item.get("messages"), list):
            output.extend(flatten_ble_report_messages(item["messages"]))
        elif isinstance(item, dict):
            output.append(item)
    return output


def render_ble_sent_text(record: dict[str, Any]) -> str:
    payload = record.get("sent", {}).get("payload", {})
    return "\n".join(
        [
            f"命令字: {payload.get('command', record.get('cmd', '-'))}",
            f"内层包头: {payload.get('headerHex') or '(无)'}",
            f"数据区: {payload.get('dataHex') or '(空)'}",
            f"内层帧: {payload.get('innerRawHex') or '-'}",
            f"完整发送帧: {payload.get('rawHex') or '-'}",
            f"BCC: {payload.get('bcc') or '-'}",
        ]
    )


def render_ble_frame_exchange_text(record: dict[str, Any]) -> str:
    exchanges = ble_frame_exchanges(record)
    if not exchanges:
        return "无发送/返回帧"
    lines = []
    for index, item in enumerate(exchanges, start=1):
        lines.extend(
            [
                f"#{index} {item.get('label') or ''}",
                f"完整发送帧: {item.get('sent') or '无'}",
                f"完整返回帧: {item.get('reply') or '无'}",
            ]
        )
    return "\n".join(lines)


def render_ble_received_plain_text(messages: list[Any]) -> str:
    flattened = flatten_ble_report_messages(messages)
    if not flattened:
        return "无返回帧"
    blocks = []
    for index, item in enumerate(flattened, start=1):
        payload = item.get("payload") if isinstance(item, dict) else {}
        if not isinstance(payload, dict):
            blocks.append(f"#{index}\n完整返回帧: {payload}\n明文转换:\n  (无)")
            continue
        plain_lines = ble_plain_lines(payload)
        blocks.append(
            "\n".join(
                [
                    f"#{index}",
                    f"完整返回帧: {payload.get('outerRawHex') or payload.get('rawHex') or '无'}",
                    "明文转换:",
                    "\n".join(f"  {line}" for line in plain_lines) if plain_lines else "  (无)",
                ]
            )
        )
    return "\n\n".join(blocks)


def render_ble_received_text(messages: list[Any]) -> str:
    flattened = flatten_ble_report_messages(messages)
    if not flattened:
        return "未收到 BLE Notify"
    blocks = []
    for index, item in enumerate(flattened, start=1):
        payload = item.get("payload") if isinstance(item, dict) else {}
        if not isinstance(payload, dict):
            blocks.append(f"#{index}\n原始数据: {payload}")
            continue
        tlv_lines = []
        for tlv in payload.get("tlv") or []:
            plain = ble_plain_text(payload, tlv)
            suffix = f"  明文={plain}" if plain else f"  {tlv.get('valueText') or ''}"
            tlv_lines.append(f"  {tlv.get('tag', '-')} L={tlv.get('length', '-')} V={tlv.get('valueHex') or '(空)'}{suffix}".rstrip())
        plain_lines = ble_plain_lines(payload)
        blocks.append(
            "\n".join(
                [
                    f"#{index}",
                    f"命令字: {payload.get('command', '-')}",
                    f"状态: {payload.get('status', '-')}",
                    f"数据区: {payload.get('dataHex') or '(空)'}",
                    "TLV:",
                    "\n".join(tlv_lines) if tlv_lines else "  (无)",
                    "明文转换:",
                    "\n".join(f"  {line}" for line in plain_lines) if plain_lines else "  (无)",
                    f"内层返回帧: {payload.get('rawHex') or '-'}",
                    f"完整返回帧: {payload.get('outerRawHex') or payload.get('rawHex') or '-'}",
                    f"BCC: {payload.get('outerBcc') or '-'}",
                ]
            )
        )
    return "\n\n".join(blocks)


def ble_plain_lines(payload: dict[str, Any]) -> list[str]:
    structured = ble_structured_plain_lines(payload)
    if structured:
        return structured
    lines = []
    for tlv in payload.get("tlv") or []:
        plain = ble_plain_text(payload, tlv)
        if plain:
            lines.append(f"{tlv.get('tag', '-')}: {plain}")
    return lines


def ble_structured_plain_lines(payload: dict[str, Any]) -> list[str]:
    wifi_list = payload.get("wifiList")
    if isinstance(wifi_list, list):
        if not wifi_list:
            return ["WiFi list is empty"]
        return [
            (
                f"{index}. SSID={item.get('ssid') or '-'} "
                f"BSSID={item.get('bssid') or '-'} "
                f"RSSI={item.get('rssi', '-')}dBm "
                f"security={item.get('securityText') or item.get('security')}"
            )
            for index, item in enumerate(wifi_list, start=1)
            if isinstance(item, dict)
        ]
    state = payload.get("networkState")
    if isinstance(state, dict):
        lines = [
            f"Network state: {state.get('text') or state.get('code') or '-'}",
            f"MQTT connected: {'yes' if state.get('mqttConnected') else 'no'}",
        ]
        for key in ("ip", "gateway", "dns0", "dns1"):
            if state.get(key):
                lines.append(f"{key}: {state[key]}")
        return lines
    return []


def ble_plain_text(payload: dict[str, Any], tlv: dict[str, Any]) -> str:
    value_hex = str(tlv.get("valueHex") or "").replace(" ", "")
    if not value_hex:
        return ""
    try:
        raw = bytes.fromhex(value_hex)
    except ValueError:
        return ""
    tag = str(tlv.get("tag") or "")
    command = str(payload.get("command") or "")
    if command == "0x01" and tag == "0x07" and len(raw) == 6:
        return "MAC " + ":".join(f"{value:02X}" for value in raw)
    if command == "0x01" and tag == "0x08" and len(raw) == 1:
        return f"电量 {raw[0]}%"
    if len(raw) == 1:
        return f"十进制 {raw[0]}"
    if len(raw) in {2, 4}:
        return f"小端整数 {int.from_bytes(raw, 'little')}"
    if all(32 <= value <= 126 for value in raw):
        return raw.decode("ascii", errors="ignore")
    return ""


def main() -> None:
    args = parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"MQTT visual runner: http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        threading.Thread(target=server.shutdown, daemon=True).start()


if __name__ == "__main__":
    main()
