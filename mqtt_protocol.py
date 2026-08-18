from __future__ import annotations

import json
import os
import time
import uuid as uuid_lib
from dataclasses import dataclass
from typing import Any, Callable


CMD_TOPIC = "access_device/v1/cmd/{uuid}"
CMD_REPLY_TOPIC = "access_device/v1/cmd/reply"
EVENT_TOPIC = "access_device/v1/event"
EVENT_REPLY_TOPIC = "access_device/v1/event/{uuid}/reply"

SUCCESS_CODE = "000000"
SERIAL_NO_LENGTH = 10
SERIAL_NO_MAX_LENGTH = SERIAL_NO_LENGTH
RESULT_CODES = {
    "000000",
    "100000",
    "100001",
    "100002",
    "100003",
    "100004",
    "100005",
    "200000",
    "300001",
    "300002",
    "300003",
    "300004",
    "300005",
    "300006",
    "300007",
    "300008",
    "300009",
    "300010",
}
ALARM_TYPES = set(range(0, 11))
PERMISSION_TYPES = {0, 1, 2, 3}
ACCESS_TYPES = PERMISSION_TYPES | {400}
CONTROL_COMMANDS = {0, 1, 2, 4}
UPGRADE_TYPES = {0, 1, 2}
WRITABLE_CONFIG_KEYS = {
    "sysInfo.sysTime",
    "doorInfo.openTimeout",
    "doorInfo.sound",
    "doorInfo.unlock",
    "doorInfo.lock",
    "doorInfo.keyboard",
}


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class MqttMessage:
    topic: str
    payload: dict[str, Any]

    def json(self) -> str:
        return json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))


def now() -> int:
    return int(time.time())


def serial_no() -> str:
    """Return a platform request ID: exactly 10 lowercase hexadecimal characters."""
    return uuid_lib.uuid4().hex[:SERIAL_NO_LENGTH]


def serial_matches(request_serial: Any, reply_serial: Any) -> bool:
    if not isinstance(request_serial, str) or not request_serial:
        return False
    if not isinstance(reply_serial, str) or not reply_serial:
        return False
    return (
        request_serial == reply_serial
        or request_serial.startswith(reply_serial)
        or reply_serial.startswith(request_serial)
    )


def command_topic(device_uuid: str) -> str:
    require_uuid(device_uuid)
    return CMD_TOPIC.format(uuid=device_uuid)


def event_reply_topic(device_uuid: str) -> str:
    require_uuid(device_uuid)
    return EVENT_REPLY_TOPIC.format(uuid=device_uuid)


def build_message(
    cmd: str,
    device_uuid: str,
    data: Any | None = None,
    *,
    code: str | None = None,
    serial: str | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    require_uuid(device_uuid)
    payload: dict[str, Any] = {
        "serialNo": serial or serial_no(),
        "uuid": device_uuid,
        "cmd": cmd,
        "time": timestamp or now(),
        "sign": "",
    }
    if code is not None:
        payload["code"] = code
    if data is not None:
        payload["data"] = data
    return payload


def cmd_request(cmd: str, device_uuid: str, data: Any | None = None) -> MqttMessage:
    payload = build_message(cmd, device_uuid, data)
    validate_cmd_request(payload)
    return MqttMessage(command_topic(device_uuid), payload)


def cmd_reply(cmd: str, device_uuid: str, serial: str, code: str = SUCCESS_CODE, data: Any | None = None) -> MqttMessage:
    payload = build_message(cmd, device_uuid, data, code=code, serial=serial)
    validate_reply(payload)
    return MqttMessage(CMD_REPLY_TOPIC, payload)


def event_report(cmd: str, device_uuid: str, data: Any | None = None) -> MqttMessage:
    payload = build_message(cmd, device_uuid, data)
    validate_event_report(payload)
    return MqttMessage(EVENT_TOPIC, payload)


def event_reply(cmd: str, device_uuid: str, serial: str, code: str = SUCCESS_CODE) -> MqttMessage:
    payload = build_message(cmd, device_uuid, code=code, serial=serial)
    validate_reply(payload)
    return MqttMessage(event_reply_topic(device_uuid), payload)


def validate_topic(topic: str, payload: dict[str, Any]) -> None:
    require_fields(payload, {"uuid", "cmd"})
    if topic == CMD_REPLY_TOPIC or topic == EVENT_TOPIC:
        return
    if topic == command_topic(payload["uuid"]):
        return
    if topic == event_reply_topic(payload["uuid"]):
        return
    raise ProtocolError(f"Topic 与 uuid 或消息方向不匹配：{topic}")


def validate_cmd_request(payload: dict[str, Any]) -> None:
    validate_common(payload)
    cmd = payload["cmd"]
    data = payload.get("data")
    validators: dict[str, Callable[[Any], None]] = {
        "getConfig": validate_get_config,
        "setConfig": validate_set_config,
        "getPermission": validate_get_permission,
        "insertPermission": validate_insert_permission,
        "delPermission": validate_delete_permission,
        "clearPermission": validate_no_data,
        "control": validate_control,
        "upgradeFirmware": validate_upgrade_firmware,
    }
    if cmd not in validators:
        raise ProtocolError(f"不支持的下发指令：{cmd}")
    validators[cmd](data)


def validate_event_report(payload: dict[str, Any]) -> None:
    validate_common(payload)
    cmd = payload["cmd"]
    data = payload.get("data")
    validators: dict[str, Callable[[Any], None]] = {
        "connect": validate_connect,
        "alarm": validate_alarm,
        "access": validate_access,
        "breakLink": validate_break_link,
    }
    if cmd not in validators:
        raise ProtocolError(f"不支持的事件上报：{cmd}")
    validators[cmd](data)


def validate_reply(payload: dict[str, Any]) -> None:
    validate_common(payload)
    require_fields(payload, {"code"})
    if not isinstance(payload["code"], str) or len(payload["code"]) != 6:
        raise ProtocolError("code 必须是 6 位字符串")


def validate_common(payload: dict[str, Any]) -> None:
    require_fields(payload, {"serialNo", "uuid", "cmd"})
    if not isinstance(payload["serialNo"], str) or not payload["serialNo"] or len(payload["serialNo"]) > SERIAL_NO_MAX_LENGTH:
        raise ProtocolError(f"serialNo 必须是非空字符串，且不能超过 {SERIAL_NO_MAX_LENGTH} 位")
    require_uuid(payload["uuid"])
    if not isinstance(payload["cmd"], str) or not payload["cmd"]:
        raise ProtocolError("cmd 必须是非空字符串")
    if "time" in payload and not isinstance(payload["time"], int):
        raise ProtocolError("time 必须是秒级整数时间戳")
    if "data" in payload and payload["data"] is None:
        raise ProtocolError("data 不能传 null；不需要 data 时请直接省略")


def validate_get_config(data: Any) -> None:
    if data is not None and not isinstance(data, (str, dict)):
        raise ProtocolError("getConfig 的 data 必须省略、传配置项字符串，或传对象")


def validate_set_config(data: Any) -> None:
    if data is not None and not isinstance(data, dict):
        raise ProtocolError("setConfig 的 data 必须省略或传对象")
    if isinstance(data, dict):
        if not data:
            raise ProtocolError("setConfig 的 data 不能为空对象")
        for key in flatten_config_keys(data):
            if key not in WRITABLE_CONFIG_KEYS:
                raise ProtocolError("setConfig 仅支持 sysTime、openTimeout、sound、unlock、lock、keyboard")


def flatten_config_keys(data: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for section, value in data.items():
        if not isinstance(section, str) or not section:
            raise ProtocolError("setConfig 的配置分组必须是非空字符串")
        if "." in section:
            raise ProtocolError("setConfig 的 data 必须使用嵌套对象，例如 {'doorInfo': {'openTimeout': 5}}")
        if not isinstance(value, dict) or not value:
            raise ProtocolError("setConfig 的配置分组值必须是非空对象")
        for child_key, child_value in value.items():
            if not isinstance(child_key, str) or not child_key:
                raise ProtocolError("setConfig 的配置 key 必须是非空字符串")
            if isinstance(child_value, dict):
                raise ProtocolError("setConfig 最多支持二级配置 key，例如 doorInfo.openTimeout")
            keys.append(f"{section}.{child_key}")
    return keys


def validate_empty_or_object(data: Any) -> None:
    if data is not None and not isinstance(data, dict):
        raise ProtocolError("data 必须省略或传对象")


def validate_get_permission(data: Any) -> None:
    require_object(data, "查询权限 data")
    require_fields(data, {"page", "size"})
    if not isinstance(data["page"], int) or data["page"] < 0:
        raise ProtocolError("getPermission.page 必须是大于等于 0 的整数")
    if not isinstance(data["size"], int) or data["size"] < 1:
        raise ProtocolError("getPermission.size 必须是大于 0 的整数")
    if "code" in data and not isinstance(data["code"], str):
        raise ProtocolError("getPermission.code 必须是字符串")
    if "type" in data and data["type"] not in PERMISSION_TYPES:
        raise ProtocolError("getPermission.type 必须是 0、1、2、3 之一")


def validate_no_data(data: Any) -> None:
    if data is not None:
        raise ProtocolError("该指令不能携带 data")


def validate_insert_permission(data: Any) -> None:
    require_object(data, "新增权限 data")
    require_fields(data, {"type", "code", "repeat"})
    if data["type"] not in PERMISSION_TYPES:
        raise ProtocolError("新增权限 type 必须是 0、1、2、3 之一")
    if not isinstance(data["code"], str) or not data["code"]:
        raise ProtocolError("新增权限 code 必须是非空字符串")
    repeat = data["repeat"]
    if not isinstance(repeat, int) or isinstance(repeat, bool) or not 0 <= repeat <= 0b11111:
        raise ProtocolError("新增权限 repeat 必须是 0 到 31 的位掩码")
    validate_optional_effective_time(data)
    repeat_fields = (
        (0b00001, ("weekRepeat",), "周重复"),
        (0b00010, ("timePeriodBegin1", "timePeriodEnd1"), "时段1"),
        (0b00100, ("timePeriodBegin2", "timePeriodEnd2"), "时段2"),
        (0b01000, ("timePeriodBegin3", "timePeriodEnd3"), "时段3"),
        (0b10000, ("times",), "次数"),
    )
    for bit, fields, label in repeat_fields:
        if repeat & bit:
            require_fields(data, set(fields))
            if not all(isinstance(data[field], int) and not isinstance(data[field], bool) for field in fields):
                raise ProtocolError(f"新增权限 {label} 字段必须是整数")
    if repeat & 0b00001 and not 1 <= data["weekRepeat"] <= 127:
        raise ProtocolError("新增权限 weekRepeat 必须是 1 到 127")
    for bit, begin_key, end_key, label in (
        (0b00010, "timePeriodBegin1", "timePeriodEnd1", "时段1"),
        (0b00100, "timePeriodBegin2", "timePeriodEnd2", "时段2"),
        (0b01000, "timePeriodBegin3", "timePeriodEnd3", "时段3"),
    ):
        if repeat & bit and not 0 <= data[begin_key] < data[end_key] <= 86400:
            raise ProtocolError(f"新增权限 {label}必须满足 0 <= 开始 < 结束 <= 86400")
    if repeat & 0b10000 and data["times"] < 0:
        raise ProtocolError("新增权限 times 必须大于等于 0，0 表示不限制次数")


def validate_optional_effective_time(data: dict[str, Any]) -> None:
    for key in ("beginTime", "endTime"):
        if key in data and (not isinstance(data[key], int) or isinstance(data[key], bool)):
            raise ProtocolError(f"新增权限 {key} 必须是整数")


def validate_optional_integer_pair(data: dict[str, Any], begin_key: str, end_key: str, label: str) -> None:
    if begin_key not in data and end_key not in data:
        return
    require_fields(data, {begin_key, end_key})
    if not all(isinstance(data[key], int) and not isinstance(data[key], bool) for key in (begin_key, end_key)):
        raise ProtocolError(f"新增权限 {label}字段必须是整数")
    if data[begin_key] >= data[end_key]:
        raise ProtocolError(f"新增权限 {label}必须满足开始时间小于结束时间")


def validate_delete_permission(data: Any) -> None:
    if data is None:
        raise ProtocolError("清空全部权限时 delPermission.data 必须传空对象")
    require_object(data, "删除权限 data")
    if not data:
        return
    unknown_fields = set(data) - {"type", "code"}
    if unknown_fields:
        raise ProtocolError("删除权限 data 仅支持 type 和 code")
    if "type" in data and data["type"] not in PERMISSION_TYPES:
        raise ProtocolError("删除权限 type 必须是 0、1、2、3 之一")
    if "code" not in data:
        if "type" in data:
            return
        raise ProtocolError("删除权限 data 必须包含 type 或 code")
    if not isinstance(data["code"], str):
        raise ProtocolError("删除权限 code 必须是字符串")
    if data["code"] == "" and "type" not in data:
        raise ProtocolError("code 为空时必须填写 type")


def validate_id_list(data: Any) -> None:
    if not isinstance(data, list) or not data or not all(isinstance(x, (str, int)) for x in data):
        raise ProtocolError("ID 列表 data 必须是非空数组，元素为字符串或数字")


def validate_control(data: Any) -> None:
    require_object(data, "远程控制 data")
    require_fields(data, {"command"})
    if data["command"] not in CONTROL_COMMANDS:
        raise ProtocolError("control.command 必须是 0、1、2、4 之一")


def validate_upgrade_firmware(data: Any) -> None:
    require_object(data, "远程升级 data")
    require_fields(data, {"type", "url", "md5"})
    if data["type"] not in UPGRADE_TYPES:
        raise ProtocolError("升级 type 必须是 0、1、2 之一")
    if (
        not isinstance(data["url"], str)
        or not data["url"].lower().startswith(("http://", "https://"))
    ):
        raise ProtocolError("升级 url 必须是 http 或 https 地址")
    if not isinstance(data["md5"], str) or len(data["md5"]) != 32:
        raise ProtocolError("升级 md5 必须是 32 位字符串")


def validate_connect(data: Any) -> None:
    require_object(data, "连接上报 data")
    if "clientId" in data and not isinstance(data["clientId"], str):
        raise ProtocolError("clientId 必须是字符串")


def validate_alarm(data: Any) -> None:
    require_object(data, "告警上报 data")
    require_fields(data, {"type"})
    if data["type"] not in ALARM_TYPES:
        raise ProtocolError("告警 type 必须是 0 到 10")
    if "value" in data and not isinstance(data["value"], str):
        raise ProtocolError("告警 value 必须是字符串")


def validate_access(data: Any) -> None:
    require_object(data, "通行上报 data")
    require_fields(data, {"code", "type", "time", "result"})
    if data["type"] not in ACCESS_TYPES:
        raise ProtocolError("通行 type 必须是 0、1、2、3、400 之一")
    if not isinstance(data["time"], int):
        raise ProtocolError("通行 time 必须是整数时间戳")
    if not isinstance(data["result"], int):
        raise ProtocolError("通行 result 必须是整数")


def validate_break_link(data: Any) -> None:
    require_object(data, "遗嘱消息 data")
    require_fields(data, {"clientId"})
    if not isinstance(data["clientId"], str):
        raise ProtocolError("clientId 必须是字符串")


def validate_time_interval(data: Any) -> None:
    require_object(data, "timeInterval")
    require_fields(data, {"type"})
    if data["type"] not in {0, 1, 2, 3}:
        raise ProtocolError("timeInterval.type 必须是 0、1、2、3 之一")
    if data["type"] in {1, 2, 3}:
        require_fields(data, {"range"})
        require_object(data["range"], "timeInterval.range")
        require_fields(data["range"], {"beginTime", "endTime"})
    if data["type"] == 2:
        require_fields(data, {"beginTime", "endTime"})
    if data["type"] == 3:
        require_fields(data, {"weekPeriodTime"})
        require_object(data["weekPeriodTime"], "timeInterval.weekPeriodTime")
        if not any(str(day) in data["weekPeriodTime"] for day in range(1, 8)):
            raise ProtocolError("timeInterval.weekPeriodTime 至少需要配置周一到周日中的一天")


def require_uuid(value: Any) -> None:
    if not isinstance(value, str) or not value:
        raise ProtocolError("uuid 必须是非空字符串")


def require_fields(payload: dict[str, Any], fields: set[str]) -> None:
    missing = fields - set(payload)
    if missing:
        raise ProtocolError(f"缺少必填字段：{', '.join(sorted(missing))}")


def require_object(value: Any, name: str) -> None:
    if not isinstance(value, dict):
        raise ProtocolError(f"{name} 必须是对象")


def mqtt_config_from_env() -> dict[str, Any]:
    return {
        "host": os.getenv("MQTT_HOST"),
        "port": int(os.getenv("MQTT_PORT", "1883")),
        "username": os.getenv("MQTT_USERNAME"),
        "password": os.getenv("MQTT_PASSWORD"),
        "client_id": os.getenv("MQTT_CLIENT_ID", f"mqtt-protocol-test-{uuid_lib.uuid4().hex[:8]}"),
    }
