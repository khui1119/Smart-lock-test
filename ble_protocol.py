from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class ProtocolError(ValueError):
    pass


HEADER_55AA = bytes.fromhex("55AA")
OUTER_BLE_CMD = 0x0F
OUTER_P3_TRANSPARENT = bytes.fromhex("000030")
OUTER_P3_SN = bytes.fromhex("000040")
ONE_KEY_UNLOCK_COMMAND = 0x06
ONE_KEY_UNLOCK_DATA = bytes.fromhex("02020500040B426C6554657374546F6F6C")
SMARTLOCK_SERVICE_UUID = "00010000-e985-b7e8-b186-e5a49ae5bca6"
SMARTLOCK_CHAR_UUIDS = {
    "00010001-e985-b7e8-b186-e5a49ae5bca6",
    "00010002-e985-b7e8-b186-e5a49ae5bca6",
}
BLE_STATUS_TEXT = {
    0x00: "成功",
    0x01: "数据包错误",
    0x02: "校验和错误",
    0x03: "指令不支持",
    0x04: "SN 校验失败",
    0x05: "SN 设置失败",
    0x06: "密钥修改失败",
    0x07: "配置修改失败",
    0x08: "开/关锁失败",
    0x09: "命令参数错误",
    0x0A: "配置恢复默认值失败",
    0x0B: "文件编号错误",
    0x0C: "子命令不支持",
    0x0D: "文件大小错误",
    0x0E: "MD5 错误",
    0x0F: "编号错误",
    0x10: "数据大小错误",
    0x11: "TLV 错误",
    0x12: "文件错误",
    0x13: "升级准备出错",
    0x14: "数据不连续",
    0x15: "数据存储错误",
    0x16: "文件不存在",
    0x17: "MD5 对比失败",
    0x18: "安装失败",
    0x19: "升级未开始",
    0x1A: "文件未接收完",
    0x1B: "白名单类型错误",
    0x1C: "指纹编号超过最大值",
    0x1D: "白名单录入繁忙",
    0x1E: "白名单存储失败",
    0x1F: "白名单已存在",
    0x20: "白名单已满",
    0x21: "白名单不存在",
    0x22: "网络配置失败",
    0x23: "读取指纹模板索引表失败",
    0x24: "指纹模板删除失败",
    0x25: "通行记录清空失败",
    0x26: "通行记录不存在",
    0x27: "键盘已禁用，禁止指纹录入",
    0x28: "锁校准失败",
    0x29: "电压校准失败",
    0x2A: "电流校准失败",
    0xAE: "设备升级中",
    0xBE: "设备等待烧录中",
    0xFB: "内存不足",
    0xFC: "关机失败",
    0xFD: "白名单注册中",
    0xFE: "系统繁忙",
    0xFF: "未知错误",
}


@dataclass(frozen=True)
class BleFrame:
    command: int
    data: bytes = b""
    header: bytes = HEADER_55AA

    @property
    def raw(self) -> bytes:
        return build_request(self.command, self.data, self.header)

    @property
    def hex(self) -> str:
        return bytes_to_hex(self.raw)


@dataclass(frozen=True)
class BleResponse:
    command: int
    status: int
    data: bytes
    header: bytes
    raw: bytes

    @property
    def ok(self) -> bool:
        return self.status == 0

    def as_dict(self) -> dict[str, Any]:
        tlv_error = ""
        try:
            tlv_items = decode_tlv(self.data)
        except ProtocolError as exc:
            tlv_items = []
            tlv_error = str(exc)
        result = {
            "command": byte_hex(self.command),
            "status": byte_hex(self.status),
            "statusText": ble_status_text(self.status),
            "dataHex": bytes_to_hex(self.data),
            "headerHex": bytes_to_hex(self.header),
            "rawHex": bytes_to_hex(self.raw),
            "tlv": tlv_items,
            "businessLines": decode_ble_business_lines(self.command, self.data, tlv_items),
        }
        if tlv_error:
            result["tlvError"] = tlv_error
        if self.command == 0x1A:
            result["wifiList"] = decode_wifi_list(self.data)
        if self.command == 0x01:
            state = decode_network_state(tlv_items)
            if state:
                result["networkState"] = state
        if self.command == 0x70:
            event = decode_network_event(tlv_items)
            if event:
                result["networkEvent"] = event
        return result


def bcc(data: bytes) -> int:
    value = 0
    for item in data:
        value ^= item
    return value


def ble_status_text(status: int) -> str:
    return BLE_STATUS_TEXT.get(status, f"未知状态 {byte_hex(status)}")


def build_request(command: int, data: bytes = b"", header: bytes = HEADER_55AA) -> bytes:
    require_byte(command, "command")
    payload = bytes([command]) + len(data).to_bytes(2, "little") + data
    return header + payload + bytes([bcc(header + payload)])


def build_response(command: int, status: int = 0, data: bytes = b"", header: bytes = HEADER_55AA) -> bytes:
    require_byte(command, "command")
    require_byte(status, "status")
    payload = bytes([command, status]) + len(data).to_bytes(2, "little") + data
    return header + payload + bytes([bcc(header + payload)])


def parse_response(raw: bytes | str, header: bytes = HEADER_55AA) -> BleResponse:
    frame = bytes_from_hex(raw) if isinstance(raw, str) else bytes(raw)
    min_len = len(header) + 1 + 1 + 2 + 1
    if len(frame) < min_len:
        raise ProtocolError("BLE 应答长度不足")
    if header and not frame.startswith(header):
        raise ProtocolError(f"BLE 应答包头不匹配，期望 {bytes_to_hex(header)}")
    if bcc(frame[:-1]) != frame[-1]:
        raise ProtocolError(f"BLE 应答 BCC 校验失败，期望 {byte_hex(bcc(frame[:-1]))}，实际 {byte_hex(frame[-1])}")
    offset = len(header)
    command = frame[offset]
    status = frame[offset + 1]
    data_len = int.from_bytes(frame[offset + 2 : offset + 4], "little")
    data_start = offset + 4
    data_end = data_start + data_len
    if data_end != len(frame) - 1:
        raise ProtocolError(f"BLE 应答长度字不匹配，长度字={data_len}，实际数据长度={len(frame) - data_start - 1}")
    return BleResponse(command=command, status=status, data=frame[data_start:data_end], header=header, raw=frame)


def build_outer_transparent(inner: bytes, p3: bytes = OUTER_P3_TRANSPARENT) -> bytes:
    data = p3 + inner
    return build_request(OUTER_BLE_CMD, data, HEADER_55AA)


def parse_outer_transparent(raw: bytes | str, p3: bytes = OUTER_P3_TRANSPARENT) -> bytes:
    response = parse_response(raw, HEADER_55AA)
    if response.command != OUTER_BLE_CMD:
        raise ProtocolError("外层 BLE 透传应答命令字不是 0x0F")
    if not response.data.startswith(p3):
        raise ProtocolError(f"外层 BLE 透传 p3 不匹配，期望 {bytes_to_hex(p3)}")
    return response.data[len(p3) :]


def parse_outer_response(raw: bytes | str, p3: bytes = OUTER_P3_TRANSPARENT) -> BleResponse:
    return parse_response(parse_outer_transparent(raw, p3), b"")


def tlv(tag: int, value: int | bytes | str) -> bytes:
    require_byte(tag, "tag")
    if isinstance(value, int):
        require_byte(value, "value")
        raw_value = bytes([value])
    elif isinstance(value, str):
        raw_value = value.encode("utf-8")
    else:
        raw_value = bytes(value)
    if len(raw_value) > 255:
        raise ProtocolError("TLV value 不能超过 255 字节")
    return bytes([tag, len(raw_value)]) + raw_value


def decode_tlv(data: bytes) -> list[dict[str, Any]]:
    items = []
    offset = 0
    while offset < len(data):
        if offset + 2 > len(data):
            raise ProtocolError("TLV 数据不完整，缺少 T/L")
        tag = data[offset]
        length = data[offset + 1]
        start = offset + 2
        end = start + length
        if end > len(data):
            raise ProtocolError("TLV 数据不完整，V 长度超过剩余数据")
        value = data[start:end]
        items.append({"tag": byte_hex(tag), "length": length, "valueHex": bytes_to_hex(value), "valueText": safe_text(value)})
        offset = end
    return items


def decode_ble_business_lines(
    command: int,
    data: bytes,
    tlv_items: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Translate a BLE response payload into report-ready business meaning."""
    raw_decoders = {
        0x08: _decode_rssi_business_lines,
        0x13: _decode_whitelist_business_lines,
        0x14: _decode_access_record_business_lines,
        0x16: lambda value: _decode_access_record_business_lines(value, has_page_header=False),
        0x19: _decode_wifi_scan_business_lines,
        0x1A: _decode_wifi_list_business_lines,
        0xB1: lambda value: _decode_compensation_business_lines(value, "电压"),
        0xB2: lambda value: _decode_compensation_business_lines(value, "电流"),
        0xB3: _decode_voltage_current_business_lines,
    }
    decoder = raw_decoders.get(command)
    if decoder:
        return decoder(data)
    if not data:
        return []

    if tlv_items is None:
        try:
            tlv_items = decode_tlv(data)
        except ProtocolError:
            return [f"原始数据：{bytes_to_hex(data)}"]

    lines = []
    for item in tlv_items:
        try:
            tag = int(str(item.get("tag") or "0"), 16)
            raw = bytes_from_hex(str(item.get("valueHex") or ""))
        except (ProtocolError, ValueError):
            continue
        text = decode_ble_tlv_business_text(command, tag, raw)
        lines.append(text or f"{byte_hex(tag)}：原始值 {bytes_to_hex(raw) or '(空)'}")
    return lines


def decode_ble_tlv_business_text(command: int, tag: int, raw: bytes) -> str:
    if command == 0x01:
        return _decode_device_info_tlv(tag, raw)
    if command == 0x02:
        return _decode_binding_tlv(tag, raw)
    if command == 0x05:
        return _decode_calibration_tlv(tag, raw)
    if command == 0x06:
        return _decode_control_tlv(tag, raw)
    if command == 0x07:
        return _decode_device_config_tlv(tag, raw)
    if command == 0x17:
        return _decode_network_config_tlv(tag, raw)
    if command == 0x70:
        return _decode_event_tlv(tag, raw)
    if command == 0xB0 and tag == 0x01 and len(raw) == 1:
        action = {0x01: "恢复出厂配置", 0x02: "重启设备"}.get(raw[0], f"未知操作 {byte_hex(raw[0])}")
        return f"设备恢复操作：{action}"
    return ""


def _decode_device_info_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01 and len(raw) == 1:
        state = {
            0x00: "正常状态",
            0xAE: "等待升级",
            0xBE: "等待烧录",
            0xFD: "白名单注册中",
        }.get(raw[0], f"未知状态 {byte_hex(raw[0])}")
        return f"设备状态：{state}"
    if tag in {0x02, 0x08, 0x09} and raw:
        label = {0x02: "设备版本", 0x08: "子设备版本", 0x09: "子设备版本 2"}[tag]
        return f"{label}：{_decode_text(raw)}"
    if tag == 0x04 and len(raw) >= 1:
        state = decode_network_status(raw[0])
        return f"网络状态：{state['text']}"
    if tag == 0x05 and len(raw) == 1:
        return f"绑定状态：{'已绑定' if raw[0] & 0x01 else '未绑定'}"
    if tag == 0x06 and len(raw) == 1:
        state = {0x00: "已落锁", 0x01: "已开锁", 0x02: "未校准/未知", 0xFF: "未知"}.get(
            raw[0], f"未知状态 {byte_hex(raw[0])}"
        )
        return f"锁体状态：{state}"
    if tag == 0x07 and len(raw) == 6:
        return "蓝牙 MAC：" + ":".join(f"{value:02X}" for value in raw)
    if tag == 0x0B and len(raw) == 1:
        return f"电量：{raw[0]}%"
    if tag == 0x0D and len(raw) == 5:
        state = {0x00: "门已关", 0x01: "门已开", 0x02: "陀螺仪未校准"}.get(
            raw[0], f"未知状态 {byte_hex(raw[0])}"
        )
        gyro = int.from_bytes(raw[1:3], "little") / 10
        geomagnetic = int.from_bytes(raw[3:5], "little") / 10
        return f"门状态：{state}；陀螺仪角度 {gyro:.1f}°；地磁角度 {geomagnetic:.1f}°"
    if tag == 0x10 and len(raw) == 5:
        return f"固件发布时间：{_format_timestamp(raw)}"
    return ""


def _decode_binding_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01 and len(raw) == 1:
        action = {0x00: "解绑全部", 0x10: "解绑 APP", 0x11: "绑定 APP"}.get(
            raw[0], f"未知绑定命令 {byte_hex(raw[0])}"
        )
        return f"绑定操作：{action}"
    if tag == 0x02:
        return f"设备 SN：{_decode_text(raw) or '(空)'}"
    return ""


def _decode_calibration_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01 and len(raw) == 1:
        return f"陀螺仪校准超时：{raw[0]} 秒"
    if tag == 0x02 and len(raw) == 1:
        action = {
            0x01: "开始锁舌校准",
            0x02: "读取关锁状态锁舌位置",
            0x03: "读取开锁状态锁舌位置并结束校准",
            0x04: "结束锁舌校准",
        }.get(raw[0], f"未知校准操作 {byte_hex(raw[0])}")
        return f"锁舌校准：{action}"
    if tag == 0x03 and not raw:
        return "门角度：已重置为 0°"
    if tag == 0x04 and not raw:
        return "锁舌自动校准：已启动"
    return ""


def _decode_control_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01 and len(raw) == 1:
        action = {0x01: "开锁", 0x02: "落锁"}.get(raw[0], f"未知控制 {byte_hex(raw[0])}")
        return f"远程控制：{action}"
    if tag == 0x02 and len(raw) == 2:
        return f"一键开门超时：{int.from_bytes(raw, 'little')} 秒"
    if tag == 0x03 and not raw:
        return "工厂检查动作：已执行"
    if tag == 0x04:
        return f"身份标识：{_decode_text(raw) or bytes_to_hex(raw) or '(空)'}"
    if tag == 0x80 and not raw:
        return "设备控制：关机并进入船运模式"
    return ""


def _decode_device_config_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01:
        return f"设备 SN：{_decode_text(raw) or '(空)'}"
    switches = {
        0x02: ("锁声音", "关闭", "开启"),
        0x03: ("自动开锁", "关闭", "开启"),
        0x05: ("键盘", "禁用", "启用"),
        0x14: ("告警", "关闭", "开启"),
    }
    if tag in switches and len(raw) == 1:
        label, off_text, on_text = switches[tag]
        state = off_text if raw[0] == 0 else on_text if raw[0] == 1 else f"未知值 {byte_hex(raw[0])}"
        return f"{label}：{state}"
    if tag == 0x04 and raw:
        state = "开启" if raw[0] == 1 else "关闭" if raw[0] == 0 else f"未知值 {byte_hex(raw[0])}"
        if len(raw) >= 5:
            delay = int.from_bytes(raw[1:5], "little")
            return f"自动落锁：{state}；延时 {delay} ms（{delay / 1000:g} 秒）"
        return f"自动落锁：{state}"
    if tag == 0x06 and len(raw) == 5:
        return f"设备时间：{_format_timestamp(raw)}"
    if tag == 0x07 and len(raw) == 1:
        timezone = int.from_bytes(raw, "little", signed=True)
        return f"设备时区：UTC{timezone:+d}"
    if tag == 0x08 and len(raw) == 4:
        minimum = int.from_bytes(raw[:2], "little")
        maximum = int.from_bytes(raw[2:], "little")
        return f"蓝牙广播间隔：最小 {minimum} ms，最大 {maximum} ms"
    if tag == 0x0F:
        return "设备认证秘钥：******"
    if tag == 0x15 and len(raw) == 2:
        return f"开门超时时长：{int.from_bytes(raw, 'little')} 秒"
    return ""


def _decode_network_config_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01 and len(raw) == 1:
        value = {0x00: "WiFi", 0x01: "以太网", 0xFF: "禁用网络"}.get(
            raw[0], f"未知类型 {byte_hex(raw[0])}"
        )
        return f"网络类型：{value}"
    labels = {
        0x02: "WiFi SSID",
        0x05: "MQTT 地址",
        0x07: "MQTT Client ID",
        0x08: "MQTT 用户名",
    }
    if tag in labels:
        return f"{labels[tag]}：{_decode_text(raw) or '(空)'}"
    if tag == 0x03:
        return f"WiFi 密码：{_decode_text(raw) or '(空)'}"
    if tag == 0x04 and len(raw) == 1:
        return f"WiFi 隐藏网络：{'是' if raw[0] == 1 else '否' if raw[0] == 0 else byte_hex(raw[0])}"
    if tag == 0x06 and len(raw) == 2:
        return f"MQTT 端口：{int.from_bytes(raw, 'little')}"
    if tag == 0x09:
        return f"MQTT 密码：{_decode_text(raw) or '(空)'}"
    if tag == 0x0A and len(raw) == 1:
        return f"MQTT QoS：{raw[0]}"
    if tag == 0x0B and len(raw) == 2:
        return f"MQTT Keep Alive：{int.from_bytes(raw, 'little')} 秒"
    if tag == 0x0C and len(raw) == 1:
        return f"MQTT TLS：{'开启' if raw[0] == 1 else '关闭' if raw[0] == 0 else byte_hex(raw[0])}"
    return ""


def _decode_event_tlv(tag: int, raw: bytes) -> str:
    if tag == 0x01 and len(raw) == 1:
        return f"网络状态上报：{decode_network_status(raw[0])['text']}"
    if tag == 0x02 and len(raw) == 1:
        state = {
            0x00: "校准成功",
            0x01: "校准超时",
            0x02: "校准失败",
            0x03: "轴重映射完成",
            0x04: "繁忙，校准中",
        }.get(raw[0], f"未知校准状态 {byte_hex(raw[0])}")
        return f"校准事件：{state}"
    if tag == 0x03 and len(raw) == 1:
        state = {
            0x00: "关门",
            0x01: "开门",
            0x02: "开门超时",
            0x03: "关门超时",
            0x04: "虚掩报警",
        }.get(raw[0], f"未知门状态 {byte_hex(raw[0])}")
        return f"门状态事件：{state}"
    if tag == 0x04 and len(raw) == 1:
        return f"电量上报：{raw[0]}%"
    if tag == 0x05 and len(raw) == 1:
        state = {0x00: "锁关", 0x01: "锁开"}.get(raw[0], f"未知锁状态 {byte_hex(raw[0])}")
        return f"锁状态事件：{state}"
    if tag == 0x07 and len(raw) == 1:
        return f"键盘连续输错事件：{raw[0]} 次"
    if tag == 0x0A and len(raw) == 1:
        return f"固件升级进度：{raw[0]}%"
    if tag == 0x0B and len(raw) == 1:
        return f"电机堵转事件：状态 {byte_hex(raw[0])}"
    if tag == 0x0E and len(raw) == 1:
        return f"指纹连续输错事件：{raw[0]} 次"
    if tag == 0x80:
        return f"指纹录入事件：{bytes_to_hex(raw) or '(空)'}"
    return ""


def _decode_rssi_business_lines(data: bytes) -> list[str]:
    if len(data) != 2:
        return [f"RSSI 数据格式异常：{bytes_to_hex(data) or '(空)'}"]
    location = {
        0x00: "无位置信息",
        0x01: "INDOOR",
        0x02: "OUTDOOR",
        0x03: "INDOOR IBEACON",
        0x04: "OUTDOOR IBEACON",
    }.get(data[0], f"未知位置标识 {byte_hex(data[0])}")
    rssi = int.from_bytes(data[1:2], "little", signed=True)
    return [f"蓝牙位置标识：{location}", f"RSSI：{rssi} dBm"]


def _decode_wifi_scan_business_lines(data: bytes) -> list[str]:
    if len(data) != 1:
        return [f"WiFi 扫描状态格式异常：{bytes_to_hex(data) or '(空)'}"]
    state = "已开启" if data[0] == 1 else "已关闭" if data[0] == 0 else f"未知值 {byte_hex(data[0])}"
    return [f"WiFi 扫描：{state}"]


def _decode_wifi_list_business_lines(data: bytes) -> list[str]:
    items = decode_wifi_list(data)
    if not items:
        return ["WiFi 列表为空"] if not data else [f"WiFi 列表格式异常：{bytes_to_hex(data)}"]
    return [
        (
            f"{index}. SSID={item['ssid']}；BSSID={item['bssid']}；"
            f"RSSI={item['rssi']} dBm；安全={item['securityText']}"
        )
        for index, item in enumerate(items, start=1)
    ]


def _decode_compensation_business_lines(data: bytes, kind: str) -> list[str]:
    if len(data) != 4:
        return [f"{kind}补偿系数格式异常：{bytes_to_hex(data) or '(空)'}"]
    value = int.from_bytes(data, "little")
    return [f"{kind}补偿系数：{value}（协议值，放大 1000 倍）"]


def _decode_voltage_current_business_lines(data: bytes) -> list[str]:
    if len(data) != 8:
        return [f"电压电流数据格式异常：{bytes_to_hex(data) or '(空)'}"]
    voltage = int.from_bytes(data[:4], "little")
    current = int.from_bytes(data[4:], "little")
    return [f"当前电压：{voltage} mV", f"当前电流：{current} mA"]


def _decode_whitelist_business_lines(data: bytes) -> list[str]:
    if len(data) < 4:
        return [f"白名单查询结果格式异常：{bytes_to_hex(data) or '(空)'}"]
    total = int.from_bytes(data[:2], "little")
    next_index = int.from_bytes(data[2:4], "little")
    lines = [f"白名单总数：{total}", f"下一条记录索引：{next_index}"]
    offset = 4
    record_index = 1
    while offset < len(data):
        record_lines, next_offset = _decode_whitelist_record(data, offset, record_index)
        lines.extend(record_lines)
        if next_offset <= offset:
            break
        offset = next_offset
        record_index += 1
    if offset == 4:
        lines.append("本次未返回白名单记录")
    return lines


def _decode_whitelist_record(data: bytes, offset: int, index: int) -> tuple[list[str], int]:
    remaining = len(data) - offset
    if remaining < 36:
        return [f"白名单记录 {index} 格式异常：剩余 {remaining} 字节"], len(data)
    record = data[offset:]
    credential_length = record[34]
    credential_end = 35 + credential_length
    if len(record) <= credential_end:
        return [f"白名单记录 {index} 格式异常：凭证长度超出数据"], len(data)
    username_length = record[credential_end]
    end = credential_end + 1 + username_length
    if len(record) < end:
        return [f"白名单记录 {index} 格式异常：用户名长度超出数据"], len(data)

    credential_type = record[32]
    credential = _decode_text(record[35:credential_end]) or "(空)"
    username = _decode_text(record[credential_end + 1:end]) or "(空)"
    valid_from = _format_timestamp(record[0:5])
    valid_until = _format_timestamp(record[5:10])
    week = _format_weekdays(record[10])
    periods = [_format_period(record[start:start + 6]) for start in (11, 17, 23)]
    count = int.from_bytes(record[29:31], "little")
    cycle = _format_cycle_permissions(record[31])
    credential_type_text = _credential_type_text(credential_type)
    source = {0x00: "上位机指令携带", 0x01: "设备本地录入"}.get(
        record[33], f"未知来源 {byte_hex(record[33])}"
    )
    lines = [
        f"白名单记录 {index}：{credential_type_text}；凭证={credential}；用户={username}",
        f"生效时间：{valid_from}；失效时间：{valid_until}",
        f"周重复：{week}；时段 1：{periods[0]}；时段 2：{periods[1]}；时段 3：{periods[2]}",
        f"剩余次数：{'不限' if count == 0 else count}；权限条件：{cycle}；凭证来源：{source}",
    ]
    return lines, offset + end


def _decode_access_record_business_lines(data: bytes, has_page_header: bool = True) -> list[str]:
    if has_page_header:
        if len(data) < 4:
            return [f"通行记录查询结果格式异常：{bytes_to_hex(data) or '(空)'}"]
        total = int.from_bytes(data[:2], "little")
        next_index = int.from_bytes(data[2:4], "little")
        lines = [f"通行记录总数：{total}", f"下一条记录索引：{next_index}"]
        offset = 4
    else:
        lines = []
        offset = 0

    record_index = 1
    while offset < len(data):
        remaining = data[offset:]
        if len(remaining) < 9:
            lines.append(f"通行记录 {record_index} 格式异常：剩余 {len(remaining)} 字节")
            break
        credential_length = remaining[1]
        credential_end = 2 + credential_length
        if len(remaining) <= credential_end:
            lines.append(f"通行记录 {record_index} 格式异常：凭证长度超出数据")
            break
        username_length = remaining[credential_end]
        end = credential_end + 1 + username_length + 6
        if len(remaining) < end:
            lines.append(f"通行记录 {record_index} 格式异常：记录字段不完整")
            break
        credential = _decode_text(remaining[2:credential_end]) or "(空)"
        username_start = credential_end + 1
        username_end = username_start + username_length
        username = _decode_text(remaining[username_start:username_end]) or "(空)"
        timestamp = _format_timestamp(remaining[username_end:username_end + 5])
        result_code = remaining[username_end + 5]
        result_text = {
            0x00: "成功",
            0x01: "未在白名单",
            0x02: "白名单过期",
            0x03: "不在权限时段内",
            0x04: "次数已用完",
            0xFF: "未知错误",
        }.get(result_code, f"未知结果 {byte_hex(result_code)}")
        lines.append(
            f"通行记录 {record_index}：类型={_access_type_text(remaining[0])}；"
            f"凭证={credential}；用户={username}；时间={timestamp}；结果={result_text}"
        )
        offset += end
        record_index += 1
    if has_page_header and offset == 4:
        lines.append("本次未返回通行记录")
    return lines


def _format_timestamp(raw: bytes) -> str:
    if len(raw) != 5:
        return f"格式异常 {bytes_to_hex(raw) or '(空)'}"
    value = int.from_bytes(raw, "little")
    if value == 0:
        return "不限"
    try:
        text = datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return f"时间戳 {value}"
    return f"{text}（时间戳 {value}）"


def _format_period(raw: bytes) -> str:
    if len(raw) != 6:
        return f"格式异常 {bytes_to_hex(raw)}"
    start = int.from_bytes(raw[:3], "little")
    end = int.from_bytes(raw[3:], "little")
    if start == 0 and end == 0:
        return "不限"
    return f"{_seconds_text(start)} - {_seconds_text(end)}"


def _seconds_text(value: int) -> str:
    hours, remainder = divmod(value, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _format_weekdays(value: int) -> str:
    labels = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
    active = [label for bit, label in enumerate(labels) if value & (1 << bit)]
    return "、".join(active) if active else "不限"


def _format_cycle_permissions(value: int) -> str:
    labels = ["周重复", "时段 1", "时段 2", "时段 3", "次数"]
    active = [label for bit, label in enumerate(labels) if value & (1 << bit)]
    return "、".join(active) if active else "不启用时间/次数限制"


def _credential_type_text(value: int) -> str:
    return {0x00: "密码", 0x01: "卡片", 0x02: "蓝牙", 0x03: "指纹", 0xFF: "全部"}.get(
        value, f"未知凭证类型 {byte_hex(value)}"
    )


def _access_type_text(value: int) -> str:
    record_types = {
        0x10: "手动开锁",
        0x11: "手动上锁",
        0x12: "触摸开锁",
        0x13: "按键上锁",
        0x14: "蓝牙开锁",
        0x15: "蓝牙上锁",
        0x16: "远程开锁",
        0x17: "远程上锁",
        0x18: "延时落锁",
        0x19: "角度落锁",
        0x20: "键盘锁定",
        0x21: "设备拆除",
    }
    return record_types.get(value, _credential_type_text(value))


def _decode_text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").rstrip("\x00")


def decode_wifi_list(data: bytes) -> list[dict[str, Any]]:
    items = []
    offset = 0
    while offset < len(data):
        size = data[offset]
        start = offset + 1
        end = start + size
        if size < 8 or end > len(data):
            break
        bssid = data[start : start + 6]
        rssi_raw = data[start + 6]
        security = data[start + 7]
        ssid = data[start + 8 : end]
        rssi = rssi_raw - 256 if rssi_raw >= 128 else rssi_raw
        items.append(
            {
                "ssid": safe_text(ssid) or bytes_to_hex(ssid),
                "bssid": ":".join(f"{value:02X}" for value in bssid),
                "rssi": rssi,
                "security": security,
                "securityText": wifi_security_text(security),
                "rawHex": bytes_to_hex(data[offset:end]),
            }
        )
        offset = end
    return items


def wifi_security_text(value: int) -> str:
    names = {
        0: "OPEN",
        1: "WEP",
        2: "WPA_PSK",
        3: "WPA2_PSK",
        4: "WPA_WPA2_PSK",
        5: "WPA2_ENTERPRISE",
        6: "WPA3_PSK",
    }
    return names.get(value, f"UNKNOWN_{value}")


def decode_network_state(tlv_items: list[dict[str, Any]]) -> dict[str, Any]:
    item = next((entry for entry in tlv_items if entry.get("tag") == "0x04"), None)
    if not item:
        return {}
    try:
        raw = bytes_from_hex(str(item.get("valueHex") or ""))
    except ProtocolError:
        return {}
    if not raw:
        return {}
    result = decode_network_status(raw[0])
    if len(raw) >= 21:
        result.update(
            {
                "ip": ipv4_text(raw[1:5]),
                "netmask": ipv4_text(raw[5:9]),
                "gateway": ipv4_text(raw[9:13]),
                "dns0": ipv4_text(raw[13:17]),
                "dns1": ipv4_text(raw[17:21]),
            }
        )
    return result


def decode_network_event(tlv_items: list[dict[str, Any]]) -> dict[str, Any]:
    item = next((entry for entry in tlv_items if entry.get("tag") == "0x01"), None)
    if not item:
        return {}
    try:
        raw = bytes_from_hex(str(item.get("valueHex") or ""))
    except ProtocolError:
        return {}
    return decode_network_status(raw[0]) if len(raw) == 1 else {}


def decode_network_status(value: int) -> dict[str, Any]:
    names = {
        0x00: "未使能网络",
        0x01: "网络已使能",
        0x02: "网络已断开",
        0x03: "网络连接中",
        0x04: "网络连接成功，已成功分配ip",
        0x05: "MQTT未连接",
        0x06: "MQTT连接中",
        0x07: "MQTT连接成功",
        0xF0: "未找到网络",
        0xF1: "网络连接超时",
        0xF2: "WiFi密码错误",
    }
    return {
        "code": byte_hex(value),
        "text": names.get(value, f"未知网络状态 {byte_hex(value)}"),
        "wifiConnected": value in {0x04, 0x05, 0x06, 0x07},
        "mqttConnected": value == 0x07,
    }


def ipv4_text(value: bytes) -> str:
    return ".".join(str(item) for item in value)


def header_from_mode(mode: str, mac: str = "", sn: str = "") -> bytes:
    if mode == "none":
        return b""
    if mode == "55aa":
        return HEADER_55AA
    if mode == "55aa_mac":
        mac_bytes = bytes_from_hex(mac)
        if len(mac_bytes) != 6:
            raise ProtocolError("从机 MAC 必须是 6 字节十六进制")
        return HEADER_55AA + mac_bytes
    if mode == "sn":
        sn_bytes = bytes_from_hex(sn)
        if len(sn_bytes) != 6:
            raise ProtocolError("SN 必须是 6 字节十六进制")
        return sn_bytes
    raise ProtocolError("headerMode 仅支持 none、55aa、55aa_mac、sn")


def bytes_from_hex(value: str) -> bytes:
    cleaned = "".join(ch for ch in value if ch not in " \n\r\t_-:")
    if not cleaned:
        return b""
    if len(cleaned) % 2:
        raise ProtocolError("十六进制字符串长度必须为偶数")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ProtocolError("十六进制字符串包含非法字符") from exc


def bytes_to_hex(value: bytes) -> str:
    return value.hex(" ").upper()


def byte_hex(value: int) -> str:
    return f"0x{value:02X}"


def safe_text(value: bytes) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def require_byte(value: int, name: str) -> None:
    if not isinstance(value, int) or value < 0 or value > 255:
        raise ProtocolError(f"{name} 必须是 0~255 的整数")


def build_case_request(preset: dict[str, Any], config: dict[str, Any]) -> BleFrame:
    header = header_from_mode(config.get("headerMode", "none"), config.get("mac", ""), config.get("sn", ""))
    command = int(preset.get("command"))
    data = build_case_data(preset)
    return BleFrame(command=command, data=data, header=header)


def build_case_outer_frame(preset: dict[str, Any], config: dict[str, Any]) -> bytes:
    return build_outer_transparent(build_case_request(preset, config).raw, OUTER_P3_TRANSPARENT)


def smartlock_auth_get_random_frame() -> bytes:
    return build_request(0x07, b"", HEADER_55AA)


def smartlock_auth_frame(random: bytes, auth_key: bytes) -> bytes:
    if len(random) != 16:
        raise ProtocolError("认证随机数必须是 16 字节")
    if len(auth_key) != 16:
        raise ProtocolError("认证秘钥必须是 16 字节")
    encrypted = aes_128_ecb_encrypt(random, auth_key)
    return build_request(0x08, b"\x00" + encrypted, HEADER_55AA)


def smartlock_one_key_unlock_frame() -> BleFrame:
    """Build the fixed one-key unlock request used before a keypad digit press."""
    return BleFrame(command=ONE_KEY_UNLOCK_COMMAND, data=ONE_KEY_UNLOCK_DATA, header=b"")


def aes_128_ecb_encrypt(data: bytes, key: bytes) -> bytes:
    try:
        from Crypto.Cipher import AES
    except ImportError as exc:
        raise ProtocolError("缺少 pycryptodome 依赖，请先运行：pip install -r requirements.txt") from exc
    if len(data) % 16:
        raise ProtocolError("AES ECB 输入长度必须是 16 字节的倍数")
    return AES.new(key, AES.MODE_ECB).encrypt(data)


def build_case_data(preset: dict[str, Any]) -> bytes:
    if "dataHex" in preset:
        return bytes_from_hex(str(preset.get("dataHex") or ""))
    tlv_items = preset.get("tlv") or []
    if not isinstance(tlv_items, list):
        raise ProtocolError("tlv 必须是数组")
    data = b""
    for item in tlv_items:
        value = bytes_from_hex(item["valueHex"]) if "valueHex" in item else item.get("value", b"")
        data += tlv(int(item["tag"]), value)
    return data


async def run_ble_case_async(frame: BleFrame, ble_config: dict[str, Any], timeout: float) -> dict[str, Any]:
    bleak = import_bleak()
    address = ble_config.get("address") or ""
    write_uuid = ble_config.get("writeUuid") or ""
    notify_uuid = ble_config.get("notifyUuid") or write_uuid
    if not address:
        raise ProtocolError("请填写 BLE 设备地址")
    if not write_uuid:
        raise ProtocolError("请填写写入特征 UUID")
    received: list[bytes] = []
    event = asyncio.Event()

    def on_notify(sender: int, data: bytearray) -> None:
        received.append(bytes(data))
        event.set()

    started = time.time()
    async with bleak.BleakClient(address, timeout=timeout) as client:
        await client.start_notify(notify_uuid, on_notify)
        await client.write_gatt_char(write_uuid, frame.raw, response=bool(ble_config.get("writeWithResponse", True)))
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except TimeoutError:
            pass
        await client.stop_notify(notify_uuid)
    parsed = []
    for item in received:
        try:
            parsed.append(parse_response(item, frame.header).as_dict())
        except ProtocolError as exc:
            parsed.append({"rawHex": bytes_to_hex(item), "error": str(exc)})
    return {
        "ok": True,
        "elapsedMs": int((time.time() - started) * 1000),
        "published": {"topic": "BLE GATT Write", "payload": frame_summary(frame)},
        "replyTopic": f"BLE Notify {notify_uuid}",
        "received": [{"topic": notify_uuid, "payload": item} for item in parsed],
    }


def run_ble_case(frame: BleFrame, ble_config: dict[str, Any], timeout: float = 5) -> dict[str, Any]:
    return asyncio.run(run_ble_case_async(frame, ble_config, timeout))


def import_bleak():
    try:
        import bleak
    except ImportError as exc:
        raise ProtocolError("缺少 bleak 依赖，请先运行：pip install -r requirements.txt") from exc
    return bleak


def frame_summary(frame: BleFrame) -> dict[str, Any]:
    outer = build_outer_transparent(frame.raw, OUTER_P3_TRANSPARENT)
    return {
        "command": byte_hex(frame.command),
        "headerHex": bytes_to_hex(frame.header),
        "dataHex": bytes_to_hex(frame.data),
        "innerRawHex": frame.hex,
        "rawHex": bytes_to_hex(outer),
        "bcc": byte_hex(outer[-1]),
    }
