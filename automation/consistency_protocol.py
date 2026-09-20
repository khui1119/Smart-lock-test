"""Shared permission representation for cross-protocol consistency checks."""
from typing import Any

import mqtt_protocol as protocol
from automation.ble_case_data import ble_whitelist_record


def permission_ble_data(data: dict[str, Any]) -> str:
    protocol.validate_insert_permission(data)
    code = str(data.get("code", ""))
    if data.get("type") != 0 or len(code) != 6 or not code.isascii() or not code.isdigit():
        raise protocol.ProtocolError("权限测试密码必须是 6 位数字")
    def le(key, size):
        value = data.get(key, 0)
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 256 ** size:
            raise protocol.ProtocolError(f"权限字段 {key} 超出 BLE 范围")
        return value.to_bytes(size, "little").hex()
    return ble_whitelist_record(code, name="Test", begin_time_hex=le("beginTime", 5),
        end_time_hex=le("endTime", 5), week_repeat=data.get("weekRepeat", 0),
        period1_hex=le("timePeriodBegin1", 3)+le("timePeriodEnd1", 3),
        period2_hex=le("timePeriodBegin2", 3)+le("timePeriodEnd2", 3),
        period3_hex=le("timePeriodBegin3", 3)+le("timePeriodEnd3", 3),
        count=int.from_bytes(bytes.fromhex(le("times", 2)), "little"), cycle_enabled=data["repeat"])


def reply_payload(result, transport, command=None):
    if not result.get("ok"):
        raise protocol.ProtocolError(result.get("error") or "请求执行失败")
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        if not isinstance(payload, dict):
            continue
        key = "command" if transport == "ble" else "cmd"
        if command is not None and str(payload.get(key, "")).lower() != str(command).lower():
            continue
        if ("status" if transport == "ble" else "code") in payload:
            return payload
    raise protocol.ProtocolError("未收到匹配指令的回复")


def require_success(result, transport, command=None):
    payload = reply_payload(result, transport, command)
    status = str(payload.get("status" if transport == "ble" else "code", "")).lower()
    if status != ("0x00" if transport == "ble" else "000000"):
        raise protocol.ProtocolError(f"设备返回 {status}")
    return payload


def permission_entries(result, transport):
    payload = reply_payload(result, transport, "0x13" if transport == "ble" else "getPermission")
    if transport == "mqtt":
        require_success(result, transport, "getPermission")
        data = payload.get("data")
        entries = data if isinstance(data, list) else next((data[key] for key in ("content", "list", "items", "records", "permissions", "data") if isinstance(data, dict) and isinstance(data.get(key), list)), None)
        if entries is None or any(not isinstance(item, dict) or "code" not in item or "type" not in item for item in entries):
            raise protocol.ProtocolError("MQTT 权限查询缺少完整列表字段")
        return entries
    if str(payload.get("status")).lower() in {"0x13", "0x21"}:
        return []
    require_success(result, transport, "0x13")
    try:
        raw = bytes.fromhex(payload.get("dataHex", ""))
        if len(raw) < 4:
            raise ValueError()
        total = int.from_bytes(raw[:2], "little")
        entries, offset = [], 4
        while offset < len(raw):
            record = raw[offset:]
            if len(record) < 36:
                raise ValueError()
            end_code = 35 + record[34]
            if len(record) <= end_code or len(record) < end_code + 1 + record[end_code]:
                raise ValueError()
            entry = {"code": record[35:end_code].decode("ascii"), "type": record[32], "repeat": record[31],
                     "beginTime": int.from_bytes(record[:5], "little"), "endTime": int.from_bytes(record[5:10], "little"),
                     "weekRepeat": record[10], "times": int.from_bytes(record[29:31], "little")}
            for i, start in enumerate((11, 17, 23), 1):
                entry[f"timePeriodBegin{i}"] = int.from_bytes(record[start:start+3], "little")
                entry[f"timePeriodEnd{i}"] = int.from_bytes(record[start+3:start+6], "little")
            entries.append(entry)
            offset += end_code + 1 + record[end_code]
        if total != len(entries):
            raise ValueError()
        return entries
    except (ValueError, TypeError, IndexError):
        raise protocol.ProtocolError("BLE 权限列表不完整或格式异常") from None


def matching_permission(result, transport, code):
    entries = permission_entries(result, transport)
    return next((entry for entry in entries if str(entry["code"]) == code and entry["type"] == 0), None)
