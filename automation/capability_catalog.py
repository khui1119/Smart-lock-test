from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


CapabilityScope = Literal["shared", "mqtt", "ble"]


@dataclass(frozen=True)
class CapabilityGroup:
    id: str
    label: str
    scope: CapabilityScope = "shared"


@dataclass(frozen=True)
class CapabilityDefinition:
    id: str
    group_id: str
    label: str
    scope: CapabilityScope = "shared"


class CapabilityBindingError(ValueError):
    pass


CAPABILITY_GROUPS = {
    group.id: group
    for group in (
        CapabilityGroup("device_info", "设备信息"),
        CapabilityGroup("configuration", "设备配置"),
        CapabilityGroup("credentials", "密码与权限"),
        CapabilityGroup("access_records", "通行记录"),
        CapabilityGroup("remote_control", "远程控制"),
        CapabilityGroup("network", "网络与配网"),
        CapabilityGroup("firmware_resource", "固件与资源"),
        CapabilityGroup("device_recovery", "设备恢复"),
        CapabilityGroup("events", "设备上报"),
    )
}


def _definitions(group_id: str, *items: tuple[str, str, CapabilityScope]) -> tuple[CapabilityDefinition, ...]:
    return tuple(
        CapabilityDefinition(capability_id, group_id, label, scope)
        for capability_id, label, scope in items
    )


_CAPABILITIES = (
    *_definitions(
        "device_info",
        ("device.status.read", "读取设备状态", "shared"),
        ("device.identity.read", "读取设备身份", "shared"),
        ("device.binding.read", "读取绑定状态", "ble"),
        ("device.binding.write", "绑定或解绑设备", "ble"),
        ("app.binding.write", "绑定或解绑 APP", "ble"),
        ("door.state.read", "读取门状态", "shared"),
        ("lock.state.read", "读取锁状态", "shared"),
        ("battery.level.read", "读取电池电量", "shared"),
        ("network.state.read", "读取网络连接状态", "shared"),
        ("firmware.main.version.read", "读取主设备固件版本", "shared"),
        ("firmware.subdevice1.version.read", "读取子设备固件版本", "shared"),
        ("firmware.subdevice2.version.read", "读取第二子设备固件版本", "ble"),
        ("firmware.release_time.read", "读取固件发布时间", "ble"),
        ("electrical.telemetry.read", "读取电压电流", "ble"),
        ("ble.rssi.read", "读取蓝牙信号强度", "ble"),
        ("calibration.auto", "开关锁校准", "ble"),
        ("calibration.position.read", "读取锁体校准位置", "ble"),
    ),
    *_definitions(
        "configuration",
        ("configuration.read", "读取通用配置", "shared"),
        ("configuration.write", "写入通用配置", "shared"),
        ("configuration.system.read", "读取系统信息配置", "mqtt"),
        ("configuration.network.read", "读取网络配置", "mqtt"),
        ("configuration.mqtt.read", "读取 MQTT 配置", "mqtt"),
        ("configuration.door.read", "读取门锁配置", "mqtt"),
        ("configuration.sound", "声音开关", "shared"),
        ("configuration.unlock_switch", "开锁功能开关", "mqtt"),
        ("configuration.auto_unlock", "自动开锁", "ble"),
        ("configuration.auto_lock", "自动关锁及延迟", "shared"),
        ("configuration.keyboard", "键盘开关", "shared"),
        ("configuration.device_time.read", "读取设备系统时间", "shared"),
        ("configuration.device_time.write", "设置设备系统时间", "shared"),
        ("configuration.timezone", "设备时区", "ble"),
        ("configuration.ble_advertising", "蓝牙广播间隔", "ble"),
        ("configuration.ble_advertising.write", "修改蓝牙广播间隔", "ble"),
        ("configuration.alerts", "防拆报警开关", "ble"),
        ("configuration.open_timeout", "开门超时", "shared"),
    ),
    *_definitions(
        "credentials",
        ("credential.nfc", "NFC 凭证", "ble"),
        ("credential.password.query", "查询凭证权限", "shared"),
        ("credential.password.create", "新增密码权限", "shared"),
        ("credential.password.delete", "删除密码权限", "shared"),
        ("credential.password.clear", "批量清除密码权限", "shared"),
        ("credential.password.update", "更新密码权限", "ble"),
        ("credential.password.replace", "替换密码权限", "ble"),
        ("credential.filter.type", "按权限类型筛选", "shared"),
        ("credential.filter.code", "按凭证筛选", "shared"),
        ("credential.filter.name", "按用户名筛选", "ble"),
        ("credential.constraint.effective_time", "生效时间权限", "shared"),
        ("credential.constraint.count", "次数权限", "shared"),
        ("credential.constraint.period1", "时段一权限", "shared"),
        ("credential.constraint.period2", "时段二权限", "shared"),
        ("credential.constraint.period3", "时段三权限", "shared"),
        ("credential.constraint.week", "周重复权限", "shared"),
        ("credential.constraint.combined", "组合周期权限", "shared"),
    ),
    *_definitions(
        "access_records",
        ("access_record.query", "查询通行记录", "ble"),
        ("access_record.filter.code", "按凭证筛选通行记录", "ble"),
        ("access_record.filter.name", "按用户名筛选通行记录", "ble"),
        ("access_record.filter.time", "按时间范围筛选通行记录", "ble"),
        ("access_record.clear", "清空通行记录", "ble"),
    ),
    *_definitions(
        "remote_control",
        ("remote_control.command", "远程控制命令", "shared"),
        ("remote_control.unlock", "远程开锁或开门", "shared"),
        ("remote_control.lock", "远程落锁或关门", "shared"),
        ("remote_control.one_key_unlock", "一键开锁", "ble"),
    ),
    *_definitions(
        "network",
        ("network.provision.read", "读取 WiFi 与 MQTT 配网", "ble"),
        ("network.provision.write", "配置 WiFi 与 MQTT", "ble"),
        ("wifi.scan.control", "控制 WiFi 扫描", "ble"),
        ("wifi.scan.results", "读取 WiFi 列表", "ble"),
    ),
    *_definitions(
        "firmware_resource",
        ("firmware.upgrade.command", "固件升级命令", "shared"),
        ("firmware.main.upgrade", "主设备固件升级", "shared"),
        ("firmware.subdevice1.upgrade", "子设备固件升级", "shared"),
        ("firmware.wifi.upgrade", "WiFi 固件升级", "mqtt"),
        ("resource.type2", "BLE 第二子设备资源升级", "ble"),
        ("resource.audio.startup", "开机音频资源", "ble"),
        ("resource.audio.unlock", "开锁音频资源", "ble"),
        ("resource.audio.lock", "关锁音频资源", "ble"),
        ("resource.mqtt.root_ca", "MQTT Root CA 资源", "ble"),
        ("resource.mqtt.client_cert", "MQTT Client Cert 资源", "ble"),
        ("resource.mqtt.private_key", "MQTT Private Key 资源", "ble"),
    ),
    *_definitions(
        "device_recovery",
        ("device.reboot", "设备重启", "shared"),
        ("device.factory_reset", "恢复出厂设置", "shared"),
    ),
    *_definitions(
        "events",
        ("event.connection", "设备连接上报", "mqtt"),
        ("event.offline", "设备离线遗嘱", "mqtt"),
        ("event.door_state", "门状态上报", "mqtt"),
        ("event.lock_state", "锁状态上报", "mqtt"),
        ("event.false_close", "门虚掩告警", "mqtt"),
        ("event.open_timeout", "开门超时告警", "mqtt"),
        ("event.close_timeout", "关门超时告警", "mqtt"),
        ("event.firmware_upgrade", "固件升级结果上报", "mqtt"),
        ("event.low_battery", "低电量告警", "mqtt"),
        ("event.keyboard_lock", "键盘锁定告警", "mqtt"),
        ("event.motor_blocked", "电机堵转告警", "mqtt"),
        ("event.tamper", "防拆告警", "mqtt"),
        ("event.fingerprint_lock", "指纹锁定告警", "mqtt"),
        ("event.access", "通行结果上报", "shared"),
        ("event.access.password", "密码通行上报", "mqtt"),
        ("event.access.bluetooth", "蓝牙通行上报", "mqtt"),
        ("event.access.fingerprint", "指纹通行上报", "mqtt"),
        ("event.ble.notify", "BLE 通用 Notify 上报", "ble"),
        ("event.alarm", "BLE 事件与告警上报", "ble"),
    ),
)

CAPABILITIES = {capability.id: capability for capability in _CAPABILITIES}


def capability_catalog_payload(
    case_counts: dict[str, dict[str, int]] | None = None,
) -> dict[str, list[dict[str, object]]]:
    counts = case_counts or {}
    return {
        "groups": [
            {
                "id": group.id,
                "label": group.label,
                "scope": group.scope,
            }
            for group in CAPABILITY_GROUPS.values()
        ],
        "capabilities": [
            {
                "id": capability.id,
                "groupId": capability.group_id,
                "label": capability.label,
                "scope": capability.scope,
                "affectedCaseCount": sum(counts.get(capability.id, {}).values()),
                "caseCounts": {
                    "mqtt": counts.get(capability.id, {}).get("mqtt", 0),
                    "ble": counts.get(capability.id, {}).get("ble", 0),
                },
            }
            for capability in CAPABILITIES.values()
        ],
    }


def required_capabilities_for_case(protocol: str, case_id: str) -> list[str]:
    normalized_protocol = str(protocol).strip().lower()
    if normalized_protocol == "mqtt":
        capabilities = _mqtt_capabilities(case_id)
    elif normalized_protocol == "ble":
        capabilities = _ble_capabilities(case_id)
    else:
        raise CapabilityBindingError(f"未知协议：{protocol}")
    if not capabilities:
        raise CapabilityBindingError(f"{normalized_protocol} 可见用例未绑定 Capability：{case_id}")
    unknown = [capability for capability in capabilities if capability not in CAPABILITIES]
    if unknown:
        raise CapabilityBindingError(f"{case_id} 引用了未定义 Capability：{unknown}")
    return list(dict.fromkeys(capabilities))


def _mqtt_capabilities(case_id: str) -> list[str]:
    advanced = {
    }
    if case_id in advanced:
        return advanced[case_id]
    if case_id.startswith("getConfig"):
        exact = {
            "getConfig.sysInfo": ["configuration.system.read"],
            "getConfig.netInfo": ["configuration.network.read"],
            "getConfig.mqttInfo": ["configuration.mqtt.read"],
            "getConfig.doorInfo": ["configuration.door.read"],
        }
        return exact.get(case_id, ["configuration.read"])

    if case_id.startswith("setConfig"):
        if "multiSwitch" in case_id:
            return ["configuration.sound", "configuration.unlock_switch", "configuration.keyboard"]
        feature_markers = (
            ("openTimeout", "configuration.open_timeout"),
            ("autoLock", "configuration.auto_lock"),
            ("sysTime", "configuration.device_time.write"),
            ("sound", "configuration.sound"),
            ("unlock", "configuration.unlock_switch"),
            ("lock", "configuration.auto_lock"),
            ("keyboard", "configuration.keyboard"),
        )
        for marker, capability in feature_markers:
            if marker in case_id:
                return [capability]
        if case_id in {"setConfig.tooDeepKey", "setConfig.dottedKey"}:
            return ["configuration.open_timeout"]
        return ["configuration.write"]

    if case_id.startswith("getPermission"):
        capabilities = ["credential.password.query"]
        if case_id in {"getPermission.byType", "getPermission.typeInvalid", "getPermission.codeAndType"}:
            capabilities.append("credential.filter.type")
        if case_id in {
            "getPermission.byCode",
            "getPermission.codeNotFound",
            "getPermission.codeAndType",
            "getPermission.codeEmpty",
        }:
            capabilities.append("credential.filter.code")
        return capabilities

    if case_id.startswith("insertPermission"):
        return ["credential.password.create", *_credential_constraint(case_id)]

    if case_id.startswith("delPermission"):
        if case_id in {"delPermission.clearAll", "delPermission.byType", "delPermission.missingCode"}:
            capabilities = ["credential.password.clear"]
        else:
            capabilities = ["credential.password.delete"]
        if case_id in {"delPermission.byType", "delPermission.missingCode", "delPermission.typeInvalid"}:
            capabilities.append("credential.filter.type")
        if case_id == "delPermission.byCode":
            capabilities.append("credential.filter.code")
        return capabilities

    if case_id.startswith("control"):
        if case_id == "control.reboot":
            return ["device.reboot"]
        if case_id == "control.reset":
            return ["device.factory_reset"]
        if case_id.startswith("control.open"):
            return ["remote_control.unlock"]
        if case_id == "control.close":
            return ["remote_control.lock"]
        return ["remote_control.command"]

    if case_id.startswith("upgradeFirmware"):
        if case_id == "upgradeFirmware.invalidType" or case_id in {
            "upgradeFirmware.missingType",
            "upgradeFirmware.dataNull",
        }:
            return ["firmware.upgrade.command"]
        if case_id.endswith(".type1") or "subDevice1" in case_id:
            return ["firmware.subdevice1.upgrade"]
        if case_id.endswith(".type2") or ".wifi" in case_id:
            return ["firmware.wifi.upgrade"]
        return ["firmware.main.upgrade"]

    event_capabilities = {
        "event.connect": "event.connection",
        "event.alarm.doorClosed": "event.door_state",
        "event.alarm.doorOpened": "event.door_state",
        "event.alarm.lockOpen": "event.lock_state",
        "event.alarm.lockClosed": "event.lock_state",
        "event.alarm.falseClose": "event.false_close",
        "event.alarm.openTimeout": "event.open_timeout",
        "event.alarm.closeTimeout": "event.close_timeout",
        "event.alarm.upgradeSuccess": "event.firmware_upgrade",
        "event.alarm.upgradeFailed": "event.firmware_upgrade",
        "event.alarm.lowBattery": "event.low_battery",
        "event.alarm.lowBattery.main": "event.low_battery",
        "event.alarm.keyboardLocked": "event.keyboard_lock",
        "event.alarm.motorBlocked": "event.motor_blocked",
        "event.alarm.tamper": "event.tamper",
        "event.alarm.fingerLocked": "event.fingerprint_lock",
        "event.access.success": "event.access",
        "event.access.failed": "event.access",
        "event.access.noTag": "event.access",
        "event.access.password": "event.access.password",
        "event.access.bluetooth": "event.access.bluetooth",
        "event.access.finger": "event.access.fingerprint",
        "event.breakLink": "event.offline",
        "event.breakLink.longClientId": "event.offline",
    }
    return [event_capabilities[case_id]] if case_id in event_capabilities else []


def _ble_capabilities(case_id: str) -> list[str]:
    advanced = {
        "advanced.bleSession": ["device.status.read", "configuration.sound"],
        "advanced.bleResource": ["firmware.main.upgrade"],
    }
    if case_id in advanced:
        return advanced[case_id]
    if case_id == "nfc.protocol.reserved":
        return ["credential.nfc"]
    device_info = {
        "devInfo.queryStatus": ["device.status.read"],
        "devInfo.queryVersion": ["firmware.main.version.read"],
        "devInfo.queryBindStatus": ["device.binding.read"],
        "devInfo.queryDeviceBindStatus": ["device.binding.read"],
        "devInfo.queryLockStatus": ["lock.state.read"],
        "devInfo.queryMac": ["device.identity.read"],
        "devInfo.querySubVersion": ["firmware.subdevice1.version.read"],
        "devInfo.querySubVersion2": ["firmware.subdevice2.version.read"],
        "devInfo.queryBattery": ["battery.level.read"],
        "devInfo.queryReleaseTime": ["firmware.release_time.read"],
        "devInfo.queryDoorStatus": ["door.state.read"],
        "devInfo.queryNetworkState": ["network.state.read"],
        "devInfo.queryStateSummary": [
            "device.status.read",
            "network.state.read",
            "device.binding.read",
            "lock.state.read",
            "door.state.read",
        ],
        "devInfo.queryFirmwareSummary": [
            "firmware.main.version.read",
            "firmware.subdevice1.version.read",
            "firmware.subdevice2.version.read",
            "firmware.release_time.read",
        ],
        "devInfo.queryIdentitySummary": [
            "device.binding.read",
            "device.identity.read",
            "device.status.read",
        ],
        "devInfo.queryAll": [
            "device.status.read",
            "firmware.main.version.read",
            "device.binding.read",
            "lock.state.read",
            "device.identity.read",
            "firmware.subdevice1.version.read",
            "battery.level.read",
            "door.state.read",
        ],
    }
    if case_id in device_info:
        return device_info[case_id]

    if case_id in {"bind.bindApp", "bind.unbindApp"}:
        return ["device.binding.write"]
    if case_id in {"appBinding.bind", "appBinding.unbind"}:
        return ["app.binding.write"]

    if case_id in {
        "calibrate.readLockedPosition",
        "calibrate.readUnlockedPosition",
    }:
        return ["calibration.position.read"]

    if case_id.startswith("control"):
        if case_id == "control.lock":
            return ["remote_control.lock"]
        if case_id.startswith("control.oneKeyUnlock"):
            return ["remote_control.one_key_unlock"]
        return ["remote_control.unlock"]

    if case_id.startswith("config"):
        if case_id == "config.setBleAdvertise":
            return ["configuration.ble_advertising.write"]
        feature_markers = (
            ("Sound", "configuration.sound"),
            ("sound", "configuration.sound"),
            ("AutoUnlock", "configuration.auto_unlock"),
            ("autoUnlock", "configuration.auto_unlock"),
            ("AutoLock", "configuration.auto_lock"),
            ("autoLock", "configuration.auto_lock"),
            ("Keyboard", "configuration.keyboard"),
            ("keyboard", "configuration.keyboard"),
            ("Timezone", "configuration.timezone"),
            ("TimeSettings", "configuration.device_time.write"),
            ("setTime", "configuration.device_time.write"),
            ("queryTime", "configuration.device_time.read"),
            ("BleAdvertise", "configuration.ble_advertising"),
            ("Alerts", "configuration.alerts"),
            ("alerts", "configuration.alerts"),
            ("OpenTimeout", "configuration.open_timeout"),
            ("openTimeout", "configuration.open_timeout"),
        )
        if case_id == "config.querySn":
            return ["device.identity.read"]
        if case_id == "config.querySwitches":
            return [
                "configuration.sound",
                "configuration.auto_unlock",
                "configuration.auto_lock",
                "configuration.keyboard",
                "configuration.alerts",
            ]
        if case_id == "config.querySecuritySettings":
            return ["configuration.sound", "configuration.keyboard", "configuration.alerts"]
        if case_id == "config.queryMotionSettings":
            return [
                "configuration.auto_unlock",
                "configuration.auto_lock",
                "configuration.open_timeout",
            ]
        if case_id == "config.queryTimeSettings":
            return [
                "configuration.device_time.read",
                "configuration.timezone",
                "configuration.ble_advertising",
                "configuration.open_timeout",
            ]
        if case_id == "config.queryAllSettings":
            return [
                "device.identity.read",
                "configuration.sound",
                "configuration.auto_unlock",
                "configuration.auto_lock",
                "configuration.keyboard",
                "configuration.device_time.read",
                "configuration.timezone",
                "configuration.ble_advertising",
                "configuration.alerts",
                "configuration.open_timeout",
            ]
        for marker, capability in feature_markers:
            if marker in case_id:
                return [capability]
        return ["configuration.read"]

    if case_id == "rssi.query":
        return ["ble.rssi.read"]

    if case_id.startswith("whitelist"):
        if case_id.startswith("whitelist.addPassword"):
            return ["credential.password.create", *_credential_constraint(case_id)]
        if case_id.startswith("whitelist.deletePassword"):
            return ["credential.password.delete"]
        if case_id == "whitelist.updatePassword":
            return ["credential.password.update"]
        if case_id == "whitelist.replacePassword":
            return ["credential.password.replace"]
        capabilities = ["credential.password.query"]
        if "PrimaryAnyType" in case_id:
            capabilities.extend(["credential.filter.type", "credential.filter.code"])
        elif "Password" in case_id:
            capabilities.append("credential.filter.code")
        return capabilities

    if case_id.startswith("access"):
        if case_id == "access.deleteRecords":
            return ["access_record.clear"]
        capabilities = ["access_record.query"]
        if "Password" in case_id:
            capabilities.append("access_record.filter.code")
        if "Named" in case_id:
            capabilities.append("access_record.filter.name")
        if "TimeRange" in case_id:
            capabilities.append("access_record.filter.time")
        return capabilities

    if case_id == "calibrate.autoLock":
        return ["calibration.auto"]

    if case_id == "net.queryWifiMqtt":
        return ["network.provision.read"]
    if case_id == "net.configWifiMqtt":
        return ["network.provision.write"]
    if case_id.startswith("wifi.scan"):
        return ["wifi.scan.control"]
    if case_id == "wifi.list":
        return ["wifi.scan.results"]

    if case_id == "restore.reboot":
        return ["device.reboot"]
    if case_id == "restore.factoryConfig":
        return ["device.factory_reset"]
    if case_id == "restore.queryVoltageCurrent":
        return ["electrical.telemetry.read"]

    resource_capabilities = {
        "resource.type0.full": "firmware.main.upgrade",
        "resource.type2.full": "resource.type2",
        "resource.type3.full": "resource.audio.startup",
        "resource.type4.full": "resource.audio.unlock",
        "resource.type5.full": "resource.audio.lock",
        "resource.type6.full": "resource.mqtt.root_ca",
        "resource.type7.full": "resource.mqtt.client_cert",
        "resource.type8.full": "resource.mqtt.private_key",
        "resource.error.a4.empty_file": "firmware.main.upgrade",
        "resource.error.a4.invalid_md5": "firmware.main.upgrade",
        "resource.error.a5.oversized_chunk": "firmware.main.upgrade",
        "resource.error.a6.size_mismatch": "firmware.main.upgrade",
        "resource.error.a6.md5_mismatch": "firmware.main.upgrade",
    }
    if case_id in resource_capabilities:
        return [resource_capabilities[case_id]]

    event_capabilities = {
        "event.any": "event.ble.notify",
        "event.access": "event.access",
        "event.alarm": "event.alarm",
    }
    return [event_capabilities[case_id]] if case_id in event_capabilities else []


def _credential_constraint(case_id: str) -> list[str]:
    if "combined" in case_id or "Combined" in case_id:
        return [
            "credential.constraint.effective_time",
            "credential.constraint.count",
            "credential.constraint.period1",
            "credential.constraint.period2",
            "credential.constraint.period3",
            "credential.constraint.week",
            "credential.constraint.combined",
        ]
    if "effectiveTime" in case_id or "EffectiveTime" in case_id:
        return ["credential.constraint.effective_time"]
    if "count" in case_id or "Count" in case_id:
        return ["credential.constraint.count"]
    if "period2" in case_id or "Period2" in case_id:
        return ["credential.constraint.period2"]
    if "period3" in case_id or "Period3" in case_id:
        return ["credential.constraint.period3"]
    if "period" in case_id or "Period" in case_id:
        return ["credential.constraint.period1"]
    if "week" in case_id or "Week" in case_id:
        return ["credential.constraint.week"]
    return []
