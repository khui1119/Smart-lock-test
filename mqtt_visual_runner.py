from __future__ import annotations

import argparse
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


BLE_PRESETS: dict[str, dict[str, Any]] = {
    "devInfo.queryStatus": {"command": 0x01, "dataHex": "0100", "category": "设备信息", "title": "查询设备状态"},
    "devInfo.queryVersion": {"command": 0x01, "dataHex": "0200", "category": "设备信息", "title": "查询设备版本"},
    "devInfo.queryBindStatus": {"command": 0x01, "dataHex": "0500", "category": "设备信息", "title": "查询绑定状态"},
    "devInfo.queryLockStatus": {"command": 0x01, "dataHex": "0600", "category": "设备信息", "title": "查询锁体状态"},
    "devInfo.queryMac": {"command": 0x01, "dataHex": "0700", "category": "设备信息", "title": "查询 MAC"},
    "devInfo.queryBattery": {"command": 0x01, "dataHex": "0800", "category": "设备信息", "title": "查询电池电量"},
    "devInfo.queryDoorStatus": {"command": 0x01, "dataHex": "0D00", "category": "设备信息", "title": "查询门状态"},
    "devInfo.queryAll": {"command": 0x01, "dataHex": "0100020005000600070008000D00", "category": "设备信息", "title": "查询常用设备信息"},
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
    "config.setTimezoneEast8": {"command": 0x07, "tlv": [{"tag": 0x07, "value": 0x08}], "category": "设备配置", "title": "配置东八区", "dangerous": True},
    "config.queryAlerts": {"command": 0x07, "tlv": [{"tag": 0x08, "valueHex": ""}], "category": "设备配置", "title": "查询告警开关"},
    "config.alertsOn": {"command": 0x07, "tlv": [{"tag": 0x08, "value": 0x01}], "category": "设备配置", "title": "开启告警", "dangerous": True},
    "config.alertsOff": {"command": 0x07, "tlv": [{"tag": 0x08, "value": 0x00}], "category": "设备配置", "title": "关闭告警", "dangerous": True},
    "rssi.query": {"command": 0x08, "dataHex": "", "category": "蓝牙信号", "title": "获取蓝牙 RSSI"},
    "whitelist.addPassword": {"command": 0x10, "tlv": [{"tag": 0x01, "value": "123456"}], "category": "白名单", "title": "添加密码白名单", "dangerous": True},
    "whitelist.addNfc": {"command": 0x10, "tlv": [{"tag": 0x02, "value": "04AABBCCDD"}], "category": "白名单", "title": "添加 NFC 白名单", "dangerous": True},
    "whitelist.addFingerprint": {"command": 0x10, "tlv": [{"tag": 0x03, "value": "finger-001"}], "category": "白名单", "title": "添加指纹白名单", "dangerous": True},
    "whitelist.deletePassword": {"command": 0x11, "tlv": [{"tag": 0x01, "value": "123456"}], "category": "白名单", "title": "删除密码白名单", "dangerous": True},
    "whitelist.deleteNfc": {"command": 0x11, "tlv": [{"tag": 0x02, "value": "04AABBCCDD"}], "category": "白名单", "title": "删除 NFC 白名单", "dangerous": True},
    "whitelist.deleteFingerprint": {"command": 0x11, "tlv": [{"tag": 0x03, "value": "finger-001"}], "category": "白名单", "title": "删除指纹白名单", "dangerous": True},
    "whitelist.deleteAll": {"command": 0x11, "tlv": [{"tag": 0xFF, "valueHex": ""}], "category": "白名单", "title": "删除所有白名单", "dangerous": True},
    "whitelist.updatePassword": {"command": 0x12, "tlv": [{"tag": 0x01, "value": "654321"}], "category": "白名单", "title": "更新密码白名单", "dangerous": True},
    "whitelist.queryAll": {"command": 0x13, "dataHex": "", "category": "白名单", "title": "查询全部白名单"},
    "whitelist.queryPassword": {"command": 0x13, "tlv": [{"tag": 0x01, "valueHex": ""}], "category": "白名单", "title": "查询密码白名单"},
    "whitelist.queryNfc": {"command": 0x13, "tlv": [{"tag": 0x02, "valueHex": ""}], "category": "白名单", "title": "查询 NFC 白名单"},
    "whitelist.queryFingerprint": {"command": 0x13, "tlv": [{"tag": 0x03, "valueHex": ""}], "category": "白名单", "title": "查询指纹白名单"},
    "whitelist.replacePassword": {"command": 0x18, "tlv": [{"tag": 0x01, "value": "135790"}], "category": "白名单", "title": "替换密码白名单", "dangerous": True},
    "whitelist.cancelEnroll": {"command": 0x1B, "dataHex": "", "category": "白名单", "title": "取消白名单录入", "dangerous": True},
    "access.queryRecords": {"command": 0x14, "dataHex": "", "category": "通行记录", "title": "查询通行记录"},
    "access.queryRecordsPage1": {"command": 0x14, "tlv": [{"tag": 0x01, "value": 0x01}, {"tag": 0x02, "value": 20}], "category": "通行记录", "title": "分页查询通行记录"},
    "access.deleteRecords": {"command": 0x15, "dataHex": "", "category": "通行记录", "title": "删除通行记录", "dangerous": True},
    "access.reportAck": {"command": 0x16, "dataHex": "", "category": "通行记录", "title": "通行记录上报应答"},
    "net.configWifiMqtt": {"command": 0x17, "tlv": [{"tag": 0x01, "value": "QA-WIFI"}, {"tag": 0x02, "value": "password"}, {"tag": 0x03, "value": "broker.example.com"}, {"tag": 0x04, "value": "1883"}], "category": "配网/MQTT", "title": "配置 WiFi 和 MQTT", "dangerous": True},
    "net.configMqttHost": {"command": 0x17, "tlv": [{"tag": 0x03, "value": "broker.example.com"}, {"tag": 0x04, "value": "1883"}], "category": "配网/MQTT", "title": "配置 MQTT 地址", "dangerous": True},
    "wifi.scanOn": {"command": 0x19, "tlv": [{"tag": 0x01, "value": 0x01}], "category": "WiFi", "title": "开启 WiFi 扫描"},
    "wifi.scanOff": {"command": 0x19, "tlv": [{"tag": 0x01, "value": 0x00}], "category": "WiFi", "title": "关闭 WiFi 扫描"},
    "wifi.list": {"command": 0x1A, "dataHex": "", "category": "WiFi", "title": "获取 WiFi 列表"},
    "event.ack": {"command": 0x70, "dataHex": "", "category": "事件上报", "title": "事件上报应答"},
    "resource.otaDownload": {"command": 0xA3, "tlv": [{"tag": 0x01, "value": "https://example.com/ota.bin"}, {"tag": 0x02, "value": "0123456789abcdef0123456789abcdef"}], "category": "资源传输", "title": "OTA 下载", "dangerous": True},
    "resource.transferStart": {"command": 0xA4, "tlv": [{"tag": 0x01, "value": 0x01}, {"tag": 0x02, "valueHex": "00000400"}], "category": "资源传输", "title": "传输开始", "dangerous": True},
    "resource.pushPacket0": {"command": 0xA5, "tlv": [{"tag": 0x01, "valueHex": "0000"}, {"tag": 0x02, "valueHex": "0011223344556677"}], "category": "资源传输", "title": "数据包推送 0", "dangerous": True},
    "resource.transferFinish": {"command": 0xA6, "tlv": [{"tag": 0x01, "valueHex": "00000400"}], "category": "资源传输", "title": "传输完成", "dangerous": True},
    "restore.factoryConfig": {"command": 0xB0, "tlv": [{"tag": 0x01, "value": 0x01}], "category": "设备恢复", "title": "配置恢复出厂", "dangerous": True},
    "restore.reboot": {"command": 0xB0, "tlv": [{"tag": 0x01, "value": 0x02}], "category": "设备恢复", "title": "设备重启", "dangerous": True},
    "restore.voltageCompensation": {"command": 0xB1, "dataHex": "", "category": "设备恢复", "title": "电压补偿重新校准", "dangerous": True},
    "restore.currentCompensation": {"command": 0xB2, "dataHex": "", "category": "设备恢复", "title": "电流补偿重新校准", "dangerous": True},
    "restore.queryVoltageCurrent": {"command": 0xB3, "dataHex": "", "category": "设备恢复", "title": "查询当前电压电流"},
}

BLE_EVENT_PRESETS: dict[str, dict[str, Any]] = {
    "event.any": {"command": -1, "category": "设备主动上报", "title": "任意 BLE Notify 上报", "direction": "event"},
    "event.access": {"command": 0x16, "category": "设备主动上报", "title": "通行记录上报", "direction": "event"},
    "event.alarm": {"command": 0x70, "category": "设备主动上报", "title": "事件/告警上报", "direction": "event"},
}


def permission_json(code: str, tag: str, time_interval: dict[str, Any]) -> str:
    return json.dumps(
        {
            "id": tag,
            "code": code,
            "type": 0,
            "tag": tag,
            "timeInterval": time_interval,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


PERMISSION_CODES = {
    "password": "123456",
    "effectiveTime": "654321",
    "count": "654322",
    "period": "654323",
    "week": "654324",
    "batchA": "654325",
    "batchB": "654326",
}

PERIODIC_PERMISSION_CODES = [
    PERMISSION_CODES["effectiveTime"],
    PERMISSION_CODES["count"],
    PERMISSION_CODES["period"],
    PERMISSION_CODES["week"],
]

PERMISSION_EFFECTIVE_TIME = permission_json(
    PERMISSION_CODES["effectiveTime"],
    "qa-effective-time-pass",
    {"type": 1, "range": {"beginTime": 1640917147, "endTime": 1690917147}},
)
PERMISSION_COUNT = permission_json(
    PERMISSION_CODES["count"],
    "qa-count-pass",
    {"type": 4, "count": 3, "range": {"beginTime": 1640917147, "endTime": 1690917147}},
)
PERMISSION_PERIOD = permission_json(
    PERMISSION_CODES["period"],
    "qa-period-pass",
    {"type": 2, "beginTime": 30600, "endTime": 66600, "range": {"beginTime": 1640917147, "endTime": 1690917147}},
)
PERMISSION_WEEK = permission_json(
    PERMISSION_CODES["week"],
    "qa-week-pass",
    {
        "type": 3,
        "weekPeriodTime": {"1": "09:00-10:00", "3": "14:00-15:30"},
        "range": {"beginTime": 1640917147, "endTime": 1690917147},
    },
)


def cfg(section: str, key: str, value: Any) -> dict[str, Any]:
    return {section: {key: value}}


COMMAND_PRESETS: dict[str, dict[str, Any]] = {
    "getConfig": {"direction": "command", "data": None},
    "getConfig.sysInfo": {"direction": "command", "cmd": "getConfig", "data": "sysInfo"},
    "getConfig.netInfo": {"direction": "command", "cmd": "getConfig", "data": "netInfo"},
    "getConfig.mqttInfo": {"direction": "command", "cmd": "getConfig", "data": "mqttInfo"},
    "getConfig.doorInfo": {"direction": "command", "cmd": "getConfig", "data": "doorInfo"},
    "getConfig.sysTime": {"direction": "command", "cmd": "getConfig", "data": "sysInfo.sysTime"},
    "getConfig.version": {"direction": "command", "cmd": "getConfig", "data": "sysInfo.version"},
    "getConfig.battery": {"direction": "command", "cmd": "getConfig", "data": "sysInfo.battery"},
    "getConfig.keyboardBattery": {"direction": "command", "cmd": "getConfig", "data": "sysInfo.keyBoardBattery"},
    "getConfig.mac": {"direction": "command", "cmd": "getConfig", "data": "sysInfo.mac"},
    "getConfig.subVersions": {"direction": "command", "cmd": "getConfig", "data": "sysInfo.subVersion1"},
    "getConfig.lockStatus": {"direction": "command", "cmd": "getConfig", "data": "doorInfo.lockStatus"},
    "getConfig.doorStatus": {"direction": "command", "cmd": "getConfig", "data": "doorInfo.doorStatus"},
    "getConfig.openTimeout": {"direction": "command", "cmd": "getConfig", "data": "doorInfo.openTimeout"},
    "getConfig.openMode": {"direction": "command", "cmd": "getConfig", "data": "doorInfo.openMode"},
    "getConfig.keyboard": {"direction": "command", "cmd": "getConfig", "data": "doorInfo.keyboard"},
    "getConfig.empty": {"direction": "command", "cmd": "getConfig", "data": ""},
    "getConfig.unknown": {"direction": "command", "cmd": "getConfig", "data": "unknownInfo"},
    "getConfig.invalidType": {"direction": "command", "cmd": "getConfig", "data": ["doorInfo"], "allowInvalid": True},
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
    "setConfig.alerts": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "alerts", 1)},
    "setConfig.openTimeoutZero": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "openTimeout", 0)},
    "setConfig.soundOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "sound", 0)},
    "setConfig.unlockOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "unlock", 0)},
    "setConfig.lockOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "lock", 0)},
    "setConfig.keyboardOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "keyboard", 0)},
    "setConfig.alertsOff": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "alerts", 0)},
    "setConfig.multiSwitch": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"sound": 1, "unlock": 1, "lock": 1, "keyboard": 1, "alerts": 1}},
    },
    "setConfig.multiSwitchOff": {
        "direction": "command",
        "cmd": "setConfig",
        "data": {"doorInfo": {"sound": 0, "unlock": 0, "lock": 0, "keyboard": 0, "alerts": 0}},
    },
    "setConfig.unsupportedDeviceName": {"direction": "command", "cmd": "setConfig", "data": cfg("sysInfo", "deviceName", "QA-Lock"), "allowInvalid": True},
    "setConfig.unsupportedOpenMode": {"direction": "command", "cmd": "setConfig", "data": cfg("doorInfo", "openMode", 0), "allowInvalid": True},
    "setConfig.emptyData": {"direction": "command", "cmd": "setConfig", "data": {}, "allowInvalid": True},
    "setConfig.invalidType": {"direction": "command", "cmd": "setConfig", "data": "doorInfo.openTimeout", "allowInvalid": True},
    "setConfig.tooDeepKey": {"direction": "command", "cmd": "setConfig", "data": {"doorInfo": {"openTimeout": {"value": 5}}}, "allowInvalid": True},
    "getPermission": {"direction": "command", "data": {"page": 1, "size": 20}},
    "getPermission.byType": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "type": 0}},
    "getPermission.byCode": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "123456"}},
    "getPermission.byPeriodicCode": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "654321"}},
    "getPermission.byCountCode": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "654322"}},
    "getPermission.byPeriodCode": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "654323"}},
    "getPermission.byWeekCode": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "654324"}},
    "getPermission.codeNotFound": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "NO_SUCH_PERMISSION"}},
    "getPermission.typeNfc": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "type": 1}},
    "getPermission.codeAndType": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": "123456", "type": 0}},
    "getPermission.codeEmpty": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "code": ""}, "allowInvalid": True},
    "getPermission.missingPage": {"direction": "command", "cmd": "getPermission", "data": {"size": 20}, "allowInvalid": True},
    "getPermission.missingSize": {"direction": "command", "cmd": "getPermission", "data": {"page": 1}, "allowInvalid": True},
    "getPermission.missingPageSize": {"direction": "command", "cmd": "getPermission", "data": {}, "allowInvalid": True},
    "getPermission.pageEmpty": {"direction": "command", "cmd": "getPermission", "data": {"page": "", "size": 20}, "allowInvalid": True},
    "getPermission.sizeEmpty": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": ""}, "allowInvalid": True},
    "getPermission.typeInvalid": {"direction": "command", "cmd": "getPermission", "data": {"page": 1, "size": 20, "type": 99}, "allowInvalid": True},
    "insertPermission.password": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_CODES["password"],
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
    "insertPermission.password.week": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_WEEK,
    },
    "insertPermission.password.batchA": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_CODES["batchA"],
    },
    "insertPermission.password.batchB": {
        "direction": "command",
        "cmd": "insertPermission",
        "data": PERMISSION_CODES["batchB"],
    },
    "insertPermission.empty": {"direction": "command", "cmd": "insertPermission", "data": "", "allowInvalid": True},
    "insertPermission.object": {"direction": "command", "cmd": "insertPermission", "data": {"code": "123456"}, "allowInvalid": True},
    "delPermission": {"direction": "command", "data": [PERMISSION_CODES["password"]]},
    "delPermission.effectiveTime": {"direction": "command", "cmd": "delPermission", "data": [PERMISSION_CODES["effectiveTime"]]},
    "delPermission.count": {"direction": "command", "cmd": "delPermission", "data": [PERMISSION_CODES["count"]]},
    "delPermission.period": {"direction": "command", "cmd": "delPermission", "data": [PERMISSION_CODES["period"]]},
    "delPermission.week": {"direction": "command", "cmd": "delPermission", "data": [PERMISSION_CODES["week"]]},
    "delPermission.batch": {
        "direction": "command",
        "cmd": "delPermission",
        "data": [PERMISSION_CODES["batchA"], PERMISSION_CODES["batchB"]],
    },
    "delPermission.notFound": {"direction": "command", "cmd": "delPermission", "data": ["NO_SUCH_PERMISSION"]},
    "delPermission.empty": {"direction": "command", "cmd": "delPermission", "data": [], "allowInvalid": True},
    "delPermission.invalidType": {"direction": "command", "cmd": "delPermission", "data": "123456", "allowInvalid": True},
    "clearPermission": {"direction": "command", "data": None},
    "clearPermission.withData": {"direction": "command", "cmd": "clearPermission", "data": {"page": 1}, "allowInvalid": True},
    "control.reboot": {"direction": "command", "cmd": "control", "data": {"command": 0}},
    "control.open": {"direction": "command", "cmd": "control", "data": {"command": 1}},
    "control.close": {"direction": "command", "cmd": "control", "data": {"command": 2}},
    "control.reset": {"direction": "command", "cmd": "control", "data": {"command": 4}},
    "control.invalidCommand": {"direction": "command", "cmd": "control", "data": {"command": 99}, "allowInvalid": True},
    "control.missingCommand": {"direction": "command", "cmd": "control", "data": {}, "allowInvalid": True},
    "control.invalidType": {"direction": "command", "cmd": "control", "data": {"command": "1"}, "allowInvalid": True},
    "upgradeFirmware": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
    },
    "upgradeFirmware.subDevice1": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 1, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
    },
    "upgradeFirmware.wifi": {
        "direction": "command",
        "cmd": "upgradeFirmware",
        "data": {"type": 2, "url": "__FIRMWARE_URL__", "md5": "__FIRMWARE_MD5__"},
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
    "event.access.nfc": {
        "direction": "event",
        "cmd": "access",
        "data": {"type": 1},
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


SAFE_BATCH_PRESETS = [
    "getConfig",
    "getConfig.sysInfo",
    "getConfig.netInfo",
    "getConfig.mqttInfo",
    "getConfig.doorInfo",
    "getConfig.lockStatus",
    "getConfig.doorStatus",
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
    "event.access.nfc",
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
}

CASE_DEPENDENCIES = {
    "getPermission": [
        "insertPermission.password",
        "insertPermission.password.effectiveTime",
        "insertPermission.password.count",
        "insertPermission.password.period",
        "insertPermission.password.week",
        "insertPermission.password.batchA",
        "insertPermission.password.batchB",
    ],
    "getPermission.byType": ["insertPermission.password"],
    "getPermission.byCode": ["insertPermission.password"],
    "getPermission.byPeriodicCode": ["insertPermission.password.effectiveTime"],
    "getPermission.byCountCode": ["insertPermission.password.count"],
    "getPermission.byPeriodCode": ["insertPermission.password.period"],
    "getPermission.byWeekCode": ["insertPermission.password.week"],
    "getPermission.codeAndType": ["insertPermission.password"],
    "delPermission": ["insertPermission.password"],
    "delPermission.effectiveTime": ["insertPermission.password.effectiveTime"],
    "delPermission.count": ["insertPermission.password.count"],
    "delPermission.period": ["insertPermission.password.period"],
    "delPermission.week": ["insertPermission.password.week"],
    "delPermission.batch": [
        "insertPermission.password.batchA",
        "insertPermission.password.batchB",
    ],
    "clearPermission": [
        "insertPermission.password",
        "insertPermission.password.effectiveTime",
        "insertPermission.password.count",
        "insertPermission.password.period",
        "insertPermission.password.week",
        "insertPermission.password.batchA",
        "insertPermission.password.batchB",
    ],
}

CASE_RUN_ORDER = {
    "insertPermission.password": 300,
    "insertPermission.password.effectiveTime": 310,
    "insertPermission.password.count": 320,
    "insertPermission.password.period": 330,
    "insertPermission.password.week": 340,
    "insertPermission.password.batchA": 350,
    "insertPermission.password.batchB": 360,
    "insertPermission.empty": 370,
    "insertPermission.object": 380,
    "getPermission": 410,
    "getPermission.byType": 420,
    "getPermission.byCode": 430,
    "getPermission.byPeriodicCode": 440,
    "getPermission.byCountCode": 450,
    "getPermission.byPeriodCode": 460,
    "getPermission.byWeekCode": 470,
    "getPermission.codeAndType": 480,
    "getPermission.codeNotFound": 490,
    "getPermission.typeNfc": 500,
    "getPermission.codeEmpty": 510,
    "getPermission.missingPage": 520,
    "getPermission.missingSize": 530,
    "getPermission.missingPageSize": 540,
    "getPermission.pageEmpty": 550,
    "getPermission.sizeEmpty": 560,
    "getPermission.typeInvalid": 570,
    "delPermission": 610,
    "delPermission.effectiveTime": 620,
    "delPermission.count": 630,
    "delPermission.period": 640,
    "delPermission.week": 650,
    "delPermission.batch": 660,
    "delPermission.notFound": 670,
    "delPermission.empty": 680,
    "delPermission.invalidType": 690,
    "clearPermission": 710,
    "clearPermission.withData": 720,
}

CASE_META = {
    "getConfig": ("配置查询", "查询全部配置"),
    "getConfig.sysInfo": ("配置查询", "查询系统信息"),
    "getConfig.netInfo": ("配置查询", "查询网络信息"),
    "getConfig.mqttInfo": ("配置查询", "查询 MQTT 信息"),
    "getConfig.doorInfo": ("配置查询", "查询门锁配置"),
    "getConfig.sysTime": ("配置查询", "查询系统时间"),
    "getConfig.version": ("配置查询", "查询应用版本"),
    "getConfig.battery": ("配置查询", "查询本机电量"),
    "getConfig.keyboardBattery": ("配置查询", "查询键盘电量"),
    "getConfig.mac": ("配置查询", "查询 MAC 地址"),
    "getConfig.subVersions": ("配置查询", "查询子版本号"),
    "getConfig.lockStatus": ("配置查询", "查询锁状态"),
    "getConfig.doorStatus": ("配置查询", "查询门状态"),
    "getConfig.openTimeout": ("配置查询", "查询开门超时"),
    "getConfig.openMode": ("配置查询", "查询开门模式"),
    "getConfig.keyboard": ("配置查询", "查询键盘开关"),
    "getConfig.empty": ("配置查询", "空配置项查询"),
    "getConfig.unknown": ("配置查询", "未知配置项查询"),
    "getConfig.invalidType": ("配置查询", "配置项类型异常查询"),
    "setConfig.openTimeout": ("配置设置", "设置开门超时"),
    "setConfig.sysTime": ("配置设置", "设置系统时间"),
    "setConfig.sound": ("配置设置", "开启锁声音"),
    "setConfig.unlock": ("配置设置", "开启开锁开关"),
    "setConfig.lock": ("配置设置", "开启关锁开关"),
    "setConfig.keyboard": ("配置设置", "开启键盘开关"),
    "setConfig.alerts": ("配置设置", "开启告警开关"),
    "setConfig.openTimeoutZero": ("配置设置", "设置开门超时为 0"),
    "setConfig.soundOff": ("配置设置", "关闭锁声音"),
    "setConfig.unlockOff": ("配置设置", "关闭开锁开关"),
    "setConfig.lockOff": ("配置设置", "关闭关锁开关"),
    "setConfig.keyboardOff": ("配置设置", "关闭键盘开关"),
    "setConfig.alertsOff": ("配置设置", "关闭告警开关"),
    "setConfig.multiSwitch": ("配置设置", "批量开启开关"),
    "setConfig.multiSwitchOff": ("配置设置", "批量关闭开关"),
    "setConfig.unsupportedDeviceName": ("配置设置", "不支持修改设备名称"),
    "setConfig.unsupportedOpenMode": ("配置设置", "不支持修改开门模式"),
    "setConfig.emptyData": ("配置设置", "空配置设置"),
    "setConfig.invalidType": ("配置设置", "配置设置 data 类型异常"),
    "setConfig.tooDeepKey": ("配置设置", "配置 key 层级异常"),
    "getPermission": ("权限", "查询权限"),
    "getPermission.byType": ("权限", "按类型查询权限"),
    "getPermission.byCode": ("权限", "按 code 查询权限"),
    "getPermission.byPeriodicCode": ("权限", "按生效时间密码 code 查询权限"),
    "getPermission.byCountCode": ("权限", "按次数密码 code 查询权限"),
    "getPermission.byPeriodCode": ("权限", "按时段密码 code 查询权限"),
    "getPermission.byWeekCode": ("权限", "按周重复密码 code 查询权限"),
    "getPermission.codeNotFound": ("权限", "按不存在 code 查询权限"),
    "getPermission.typeNfc": ("权限", "按 NFC 类型查询权限"),
    "getPermission.codeAndType": ("权限", "按 code 和 type 查询权限"),
    "getPermission.codeEmpty": ("权限", "code 为空查询权限"),
    "getPermission.missingPage": ("权限", "缺少 page 查询权限"),
    "getPermission.missingSize": ("权限", "缺少 size 查询权限"),
    "getPermission.missingPageSize": ("权限", "缺少 page 和 size 查询权限"),
    "getPermission.pageEmpty": ("权限", "page 为空查询权限"),
    "getPermission.sizeEmpty": ("权限", "size 为空查询权限"),
    "getPermission.typeInvalid": ("权限", "type 异常查询权限"),
    "insertPermission.password": ("权限", "新增密码权限"),
    "insertPermission.password.effectiveTime": ("权限", "新增生效时间密码权限"),
    "insertPermission.password.count": ("权限", "新增次数生效密码权限"),
    "insertPermission.password.period": ("权限", "新增时段生效密码权限"),
    "insertPermission.password.week": ("权限", "新增周重复密码权限"),
    "insertPermission.password.batchA": ("权限", "新增批量删除密码 A"),
    "insertPermission.password.batchB": ("权限", "新增批量删除密码 B"),
    "insertPermission.empty": ("权限", "新增空密码权限"),
    "insertPermission.object": ("权限", "新增权限 data 类型异常"),
    "delPermission": ("权限", "删除密码权限"),
    "delPermission.effectiveTime": ("权限", "删除生效时间密码权限"),
    "delPermission.count": ("权限", "删除次数生效密码权限"),
    "delPermission.period": ("权限", "删除时段生效密码权限"),
    "delPermission.week": ("权限", "删除周重复密码权限"),
    "delPermission.batch": ("权限", "批量删除周期密码权限"),
    "delPermission.notFound": ("权限", "删除不存在权限"),
    "delPermission.empty": ("权限", "删除权限空列表"),
    "delPermission.invalidType": ("权限", "删除权限 data 类型异常"),
    "clearPermission": ("权限", "清空权限"),
    "clearPermission.withData": ("权限", "清空权限携带 data"),
    "control.reboot": ("远程控制", "重启设备"),
    "control.open": ("远程控制", "远程开门"),
    "control.close": ("远程控制", "远程关门"),
    "control.reset": ("远程控制", "设备重置"),
    "control.invalidCommand": ("远程控制", "远程控制命令异常"),
    "control.missingCommand": ("远程控制", "远程控制缺少命令"),
    "control.invalidType": ("远程控制", "远程控制命令类型异常"),
    "upgradeFirmware": ("远程升级", "本机升级"),
    "upgradeFirmware.subDevice1": ("远程升级", "子设备 1 升级"),
    "upgradeFirmware.wifi": ("远程升级", "WiFi 固件升级"),
    "upgradeFirmware.invalidType": ("远程升级", "升级类型异常"),
    "upgradeFirmware.invalidUrl": ("远程升级", "升级 URL 异常"),
    "upgradeFirmware.invalidMd5": ("远程升级", "升级 MD5 异常"),
    "upgradeFirmware.missingUrl": ("远程升级", "升级缺少 URL"),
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
    "event.access.nfc": ("通行上报", "NFC 通行"),
    "event.access.bluetooth": ("通行上报", "蓝牙通行"),
    "event.access.finger": ("通行上报", "指纹通行"),
    "event.breakLink": ("遗嘱消息", "设备离线遗嘱"),
    "event.breakLink.longClientId": ("遗嘱消息", "长客户端 ID 离线遗嘱"),
}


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
                "allowInvalid": bool(preset.get("allowInvalid")),
            }
        )
    return cases


def list_ble_cases() -> list[dict[str, Any]]:
    cases = []
    for key, preset in {**BLE_PRESETS, **BLE_EVENT_PRESETS}.items():
        dangerous = is_dangerous_ble_preset(key, preset)
        command = int(preset["command"])
        cases.append(
            {
                "id": key,
                "title": preset.get("title", key),
                "category": preset.get("category", "BLE"),
                "dangerous": dangerous,
                "defaultSelected": not dangerous,
                "dependencies": [],
                "runOrder": len(cases) * 10,
                "direction": preset.get("direction", "command"),
                "cmd": "*" if command < 0 else f"0x{command:02X}",
                "matchData": preset.get("dataHex") or preset.get("tlv") or [],
                "allowInvalid": False,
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
    resource = request.get("resource") or {}
    if not case_id.startswith("resource.") or not resource:
        return preset
    size = max(0, int(resource.get("size") or 0))
    chunk_hex = str(resource.get("chunkHex") or "")[:480]
    if case_id == "resource.transferStart":
        preset["tlv"] = [{"tag": 0x01, "value": 0x01}, {"tag": 0x02, "valueHex": size.to_bytes(4, "big").hex()}]
    elif case_id == "resource.pushPacket0":
        preset["tlv"] = [{"tag": 0x01, "valueHex": "0000"}, {"tag": 0x02, "valueHex": chunk_hex}]
    elif case_id == "resource.transferFinish":
        preset["tlv"] = [{"tag": 0x01, "valueHex": size.to_bytes(4, "big").hex()}]
    return preset


def build_ble_message(request: dict[str, Any]) -> dict[str, Any]:
    case_id = request.get("caseId") or request.get("id")
    preset = ble_preset_for_request(case_id, request)
    if not preset:
        command = int(str(request.get("cmd", "0")).replace("0x", ""), 16)
        preset = {"command": command, "dataHex": request.get("dataHex", "")}
    frame = ble_protocol.build_case_request(preset, request.get("ble") or {})
    return {"ok": True, "topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame), "json": frame.hex}


def scan_ble_devices(request: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    return asyncio.run(scan_ble_devices_async(request))


async def scan_ble_devices_async(request: dict[str, Any]) -> dict[str, Any]:
    bleak = ble_protocol.import_bleak()
    keyword = normalize_ble_keyword(request.get("sn") or request.get("keyword") or "")
    timeout = float(request.get("timeout") or 6)
    discovered = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
    devices = []
    values = discovered.values() if isinstance(discovered, dict) else discovered
    for item in values:
        device, adv = item if isinstance(item, tuple) else (item, None)
        summary = summarize_ble_device(device, adv)
        haystack = normalize_ble_keyword(" ".join(str(value) for value in summary.values() if value is not None))
        summary["matched"] = bool(keyword and keyword in haystack)
        if (not keyword or summary["matched"]) and summary.get("isSmartLock"):
            devices.append(summary)
    devices.sort(key=lambda item: (not item.get("matched"), -(item.get("rssi") or -999)))
    return {"ok": True, "keyword": request.get("sn") or request.get("keyword") or "", "devices": devices}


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
    if config.get("address") or not keyword:
        return config
    scan_result = scan_ble_devices({"sn": keyword, "timeout": config.get("scanTimeout") or config.get("timeout") or 6})
    devices = scan_result.get("devices") or []
    matched = next((item for item in devices if item.get("matched")), None)
    if not matched:
        raise ble_protocol.ProtocolError(f"未扫描到包含 SN/名称 {keyword} 的 BLE 设备")
    config = dict(config)
    config["address"] = matched["address"]
    config["matchedDevice"] = matched
    return config


class BleConnectionSession:
    def __init__(self, config: dict[str, Any]) -> None:
        self.session_id = protocol.serial_no()
        self.config = config
        self.address = config.get("address") or ""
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

    def _submit(self, coroutine):
        import asyncio

        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        return future.result(timeout=max(self.timeout + 2, 5))

    async def _connect(self) -> None:
        bleak = ble_protocol.import_bleak()
        if not self.address:
            raise ble_protocol.ProtocolError("请填写 BLE 设备地址")
        self.client = bleak.BleakClient(self.address, timeout=self.timeout)
        await self.client.connect()
        await self._resolve_characteristics()
        await self._start_notify_with_fallback()
        self.events.append({"type": "connect", "address": self.address, "writeUuid": self.write_uuid, "notifyUuid": self.notify_uuid})
        await self._authenticate()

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
        with self.command_lock:
            self._drain_messages()
            started = time.time()
            self._submit(self._write(frame))
            raw_messages = collect_ble_messages(self.messages, timeout)
        parsed = []
        for item in raw_messages:
            try:
                response = ble_protocol.parse_outer_response(item)
                payload = response.as_dict()
                payload["outerRawHex"] = ble_protocol.bytes_to_hex(item)
                payload["outerBcc"] = ble_protocol.byte_hex(item[-1])
                parsed.append(payload)
            except ble_protocol.ProtocolError as exc:
                parsed.append({"rawHex": ble_protocol.bytes_to_hex(item), "error": str(exc)})
        return {
            "ok": True,
            "elapsedMs": int((time.time() - started) * 1000),
            "published": {"topic": f"BLE GATT Write {self.write_uuid}", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": f"BLE Notify {self.notify_uuid}",
            "received": [{"topic": self.notify_uuid, "payload": item} for item in parsed],
            "events": self.events,
        }

    async def _write(self, frame: ble_protocol.BleFrame) -> None:
        await self._write_raw(ble_protocol.build_outer_transparent(frame.raw), response=self.write_with_response)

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
        for item in raw_messages:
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
            and payload.get("serialNo") == serial_no
            and "code" in payload
        ):
            break
    return items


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
            safe_batch = [key for key, value in BLE_PRESETS.items() if not value.get("dangerous")]
            self.write_json({"presets": BLE_PRESETS, "safeBatch": safe_batch, "cases": list_ble_cases()})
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
        target = (WEB_ROOT / relative_path).resolve()
        if not str(target).startswith(str(WEB_ROOT.resolve())) or not target.is_file():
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
    payload = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "protocol": report_protocol,
        "summary": summary,
        "records": records,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(payload), encoding="utf-8")
    return {
        "ok": True,
        "markdown": str(md_path),
        "json": str(json_path),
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
        "| 序号 | 时间 | 用例 | CMD | UUID | 结果 | 耗时(ms) | 发送 Topic | 期望回复 Topic | 接收条数 |",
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
                status=record.get("status", ""),
                elapsed=record.get("elapsedMs", ""),
                sent=record.get("sent", {}).get("topic", ""),
                reply=record.get("replyTopic", ""),
                received=len(record.get("received") or []),
            )
        )

    for index, record in enumerate(records, start=1):
        lines.extend(
            [
                "",
                f"## 用例 {index}：{record.get('name', '')}",
                "",
                f"- 结果：{record.get('status', '')}",
                f"- 说明：{record.get('message', '')}",
                f"- MQTT 地址：{record.get('broker', {}).get('host', '')}:{record.get('broker', {}).get('port', '')}",
                f"- 发送 Topic：`{record.get('sent', {}).get('topic', '')}`",
                f"- 期望回复 Topic：`{record.get('replyTopic', '')}`",
                "",
                "### 发送数据",
                "",
                "```json",
                json.dumps(record.get("sent", {}).get("payload", {}), ensure_ascii=False, indent=2),
                "```",
                "",
                "### 接收数据",
                "",
                "```json",
                json.dumps(record.get("received") or [], ensure_ascii=False, indent=2),
                "```",
            ]
        )
        if record.get("error"):
            lines.extend(["", "### 错误信息", "", str(record["error"])])
    lines.append("")
    return "\n".join(lines)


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
                status=record.get("status", ""),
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
                f"- 结果：{record.get('status', '')}",
                f"- 说明：{record.get('message', '')}",
                f"- 设备：{record.get('uuid', '')}",
                f"- 发送帧：`{ble_sent_frame(record)}`",
                f"- 返回帧：`{ble_reply_frame(record)}`",
                "",
                "### 发送帧解析",
                "",
                "```text",
                render_ble_sent_text(record),
                "```",
                "",
                "### 返回帧解析",
                "",
                "```text",
                render_ble_received_text(record.get("received") or []),
                "```",
            ]
        )
        if record.get("error"):
            lines.extend(["", "### 错误信息", "", str(record["error"])])
    lines.append("")
    return "\n".join(lines)


def ble_sent_frame(record: dict[str, Any]) -> str:
    return str(record.get("sent", {}).get("payload", {}).get("rawHex") or "")


def ble_reply_frame(record: dict[str, Any]) -> str:
    for message in flatten_ble_report_messages(record.get("received") or []):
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
            tlv_lines.append(f"  {tlv.get('tag', '-')} L={tlv.get('length', '-')} V={tlv.get('valueHex') or '(空)'} {tlv.get('valueText') or ''}".rstrip())
        blocks.append(
            "\n".join(
                [
                    f"#{index}",
                    f"命令字: {payload.get('command', '-')}",
                    f"状态: {payload.get('status', '-')}",
                    f"数据区: {payload.get('dataHex') or '(空)'}",
                    "TLV:",
                    "\n".join(tlv_lines) if tlv_lines else "  (无)",
                    f"内层返回帧: {payload.get('rawHex') or '-'}",
                    f"完整返回帧: {payload.get('outerRawHex') or payload.get('rawHex') or '-'}",
                    f"BCC: {payload.get('outerBcc') or '-'}",
                ]
            )
        )
    return "\n\n".join(blocks)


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
