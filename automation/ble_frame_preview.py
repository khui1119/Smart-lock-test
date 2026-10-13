"""Offline, unencrypted transparent-frame examples using the real codec."""
import re
import ble_protocol as ble


def _byte(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{2}", value):
        raise ValueError("命令/状态码须为 0x00 格式")
    return int(value, 16)


def _data(value):
    if not isinstance(value, str):
        raise ValueError("完整数据尚未明确")
    if "${" in value:
        raise ValueError("包含运行时变量；实际值确定后才能计算完整长度和 BCC")
    return ble.bytes_from_hex(value)


def preview_frames(request, expected):
    def preview(value, response=False):
        if not isinstance(value, dict):
            return {"hex": "", "pending": ["发送/回复参数待确认"]}
        try:
            command, data = _byte(value.get("commandHex")), _data(value.get("dataHex"))
            if response:
                inner = ble.build_response(command, _byte(value.get("statusHex")), data, b"")
                outer = ble.build_response(ble.OUTER_BLE_CMD, 0, ble.OUTER_P3_TRANSPARENT + inner, ble.HEADER_55AA)
            else:
                inner = ble.build_request(command, data, b"")
                outer = ble.build_outer_transparent(inner)
            return {"hex": ble.bytes_to_hex(outer), "innerHex": ble.bytes_to_hex(inner), "dataHex": ble.bytes_to_hex(data),
                    "pending": [], "kind": "明文透传组包示例"}
        except (ValueError, ble.ProtocolError) as exc:
            return {"hex": "", "dataHex": str(value.get("dataHex") or ""), "pending": [str(exc)]}
    return {"requestFrame": preview(request), "responseFrame": preview(expected, True)}
