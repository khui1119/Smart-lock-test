import pytest

import ble_protocol as ble


def test_build_55aa_request_matches_document_example():
    frame = ble.build_request(0x01, bytes.fromhex("0100"), ble.HEADER_55AA)

    assert ble.bytes_to_hex(frame) == "55 AA 01 02 00 01 00 FD"


def test_parse_55aa_response_matches_document_example():
    response = ble.parse_response("55AA 01 00 0300 010100 FD", ble.HEADER_55AA)

    assert response.command == 0x01
    assert response.status == 0x00
    assert response.data == bytes.fromhex("010100")
    assert response.ok


def test_build_55aa_mac_request_matches_document_example():
    header = ble.header_from_mode("55aa_mac", mac="010203040506")
    frame = ble.build_request(0x01, bytes.fromhex("0100"), header)

    assert ble.bytes_to_hex(frame) == "55 AA 01 02 03 04 05 06 01 02 00 01 00 FA"


def test_inner_transparent_frame_can_be_wrapped_in_outer_ble_command():
    inner = ble.build_request(0x01, bytes.fromhex("0100"), b"")
    outer = ble.build_outer_transparent(inner)

    assert ble.bytes_to_hex(inner) == "01 02 00 01 00 02"
    # The V1.2 document sample ends with C8, but XOR from header through data is C9.
    assert ble.bytes_to_hex(outer) == "55 AA 0F 09 00 00 00 30 01 02 00 01 00 02 C9"


def test_case_request_defaults_to_inner_transparent_protocol():
    frame = ble.build_case_request({"command": 0x01, "dataHex": "0100"}, {})
    outer = ble.build_outer_transparent(frame.raw)

    assert ble.bytes_to_hex(frame.raw) == "01 02 00 01 00 02"
    assert ble.bytes_to_hex(outer) == "55 AA 0F 09 00 00 00 30 01 02 00 01 00 02 C9"


def test_smartlock_auth_frames_match_protocol_shape():
    random = bytes.fromhex("00112233445566778899AABBCCDDEEFF")
    key = bytes.fromhex("01234567890123456789012345678901")
    auth = ble.smartlock_auth_frame(random, key)

    assert ble.bytes_to_hex(ble.smartlock_auth_get_random_frame()) == "55 AA 07 00 00 F8"
    assert auth.startswith(bytes.fromhex("55AA08110000"))
    assert len(auth) == 2 + 1 + 2 + 17 + 1


def test_fixed_one_key_unlock_frame_matches_ble_test_tool_bytes():
    frame = ble.smartlock_one_key_unlock_frame()
    outer = ble.build_outer_transparent(frame.raw)

    assert frame.command == 0x06
    assert frame.header == b""
    assert ble.decode_tlv(frame.data) == [
        {"tag": "0x02", "length": 2, "valueHex": "05 00", "valueText": "\x05\x00"},
        {
            "tag": "0x04",
            "length": 11,
            "valueHex": "42 6C 65 54 65 73 74 54 6F 6F 6C",
            "valueText": "BleTestTool",
        },
    ]
    assert ble.bytes_to_hex(outer) == (
        "55 AA 0F 18 00 00 00 30 06 11 00 02 02 05 00 04 0B "
        "42 6C 65 54 65 73 74 54 6F 6F 6C 58 D8"
    )


def test_tlv_encode_and_decode_round_trip():
    data = ble.tlv(0x02, "123456") + ble.tlv(0x03, 1)

    assert data == bytes.fromhex("0206313233343536030101")
    assert ble.decode_tlv(data) == [
        {"tag": "0x02", "length": 6, "valueHex": "31 32 33 34 35 36", "valueText": "123456"},
        {"tag": "0x03", "length": 1, "valueHex": "01", "valueText": "\x01"},
    ]


def test_device_information_business_meanings_are_plain_language():
    data = (
        ble.tlv(0x01, 0x00)
        + ble.tlv(0x05, 0x00)
        + ble.tlv(0x06, 0x01)
        + ble.tlv(0x0D, bytes.fromhex("0166006600"))
    )

    payload = ble.parse_response(ble.build_response(0x01, 0, data, b""), b"").as_dict()

    assert payload["businessLines"] == [
        "设备状态：正常状态",
        "绑定状态：未绑定",
        "锁体状态：已开锁",
        "门状态：门已开",
    ]
    assert "十进制" not in "\n".join(payload["businessLines"])


def test_device_configuration_business_meanings_include_units_and_switch_states():
    data = (
        ble.tlv(0x02, 0x01)
        + ble.tlv(0x04, bytes.fromhex("0130750000"))
        + ble.tlv(0x05, 0x00)
        + ble.tlv(0x07, 0xF8)
        + ble.tlv(0x08, bytes.fromhex("E803D007"))
        + ble.tlv(0x15, bytes.fromhex("0F00"))
    )

    lines = ble.decode_ble_business_lines(0x07, data)

    assert lines == [
        "锁声音：开启",
        "自动落锁：开启；延时 30 秒",
        "键盘：禁用",
        "设备时区：UTC-8",
        "蓝牙广播间隔：1000～2000 ms",
        "开门超时时长：15 秒",
    ]


def test_raw_response_business_meanings_cover_rssi_wifi_scan_and_voltage_current():
    assert ble.decode_ble_business_lines(0x08, bytes.fromhex("00CA")) == ["RSSI：-54 dBm"]
    assert ble.decode_ble_business_lines(0x19, bytes.fromhex("00")) == ["WiFi 扫描：已关闭"]
    assert ble.decode_ble_business_lines(0xB3, bytes.fromhex("2E24000013000000")) == [
        "当前电压：9262 mV",
        "当前电流：19 mA",
    ]


def test_whitelist_and_access_record_business_meanings_only_keep_key_results():
    whitelist_record = bytes.fromhex(
        "0000000000" "0000000000" "00"
        "000000000000" "000000000000" "000000000000"
        "0000" "00" "00" "00" "06" "313233343536" "04" "54657374"
    )
    whitelist_lines = ble.decode_ble_business_lines(
        0x13,
        bytes.fromhex("01000100") + whitelist_record,
    )
    assert whitelist_lines == ["白名单总数：1", "密码1：凭证=123456"]

    access_record = bytes.fromhex(
        "00" "06" "313233343536" "04" "54657374" "00C7A56500" "03"
    )
    access_lines = ble.decode_ble_business_lines(
        0x14,
        bytes.fromhex("01000100") + access_record,
    )
    assert access_lines == ["通行记录1：密码"]


def test_whitelist_summary_lists_each_returned_credential_without_permission_noise():
    def password_record(password):
        raw = password.encode()
        return (
            bytes(34)
            + bytes([len(raw)])
            + raw
            + b"\x00"
        )

    lines = ble.decode_ble_business_lines(
        0x13,
        bytes.fromhex("02000200") + password_record("123456") + password_record("1247258"),
    )

    assert lines == [
        "白名单总数：2",
        "密码1：凭证=123456",
        "密码2：凭证=1247258",
    ]


def test_whitelist_summary_keeps_only_enabled_permission_limits():
    record = bytearray(34)
    record[11:17] = bytes.fromhex("80700020FD00")
    record[29:31] = (3).to_bytes(2, "little")
    record[31] = 0x12
    raw = b"246803"
    record += bytes([len(raw)]) + raw + b"\x00"

    lines = ble.decode_ble_business_lines(0x13, bytes.fromhex("01000100") + bytes(record))

    assert lines == [
        "白名单总数：1",
        "密码1：凭证=246803；时段1=08:00:00 - 18:00:00；剩余次数=3",
    ]
    assert all("不限" not in line for line in lines)


def test_wifi_list_summary_only_keeps_total_count():
    def wifi(ssid, rssi):
        name = ssid.encode()
        body = bytes.fromhex("001122334455") + int(rssi).to_bytes(1, "little", signed=True) + b"\x03" + name
        return bytes([len(body)]) + body

    lines = ble.decode_ble_business_lines(
        0x1A,
        wifi("strong", -45) + wifi("weak-1", -61) + wifi("weak-2", -80),
    )

    assert lines == ["WiFi 列表：共 3 条"]
    assert "SSID" not in "\n".join(lines)
    assert "-60" not in "\n".join(lines)


def test_network_config_passwords_are_rendered_in_plain_text():
    data = (
        ble.tlv(0x02, "QA-WIFI")
        + ble.tlv(0x03, "wifi-pass")
        + ble.tlv(0x08, "mqtt-user")
        + ble.tlv(0x09, "mqtt-pass")
    )

    lines = ble.decode_ble_business_lines(0x17, data)

    assert "WiFi 密码：wifi-pass" in lines
    assert "MQTT 密码：mqtt-pass" in lines
    assert all("******" not in line for line in lines)


def test_unknown_tlv_is_omitted_from_business_summary():
    lines = ble.decode_ble_business_lines(0x01, ble.tlv(0xEE, 0x07))

    assert lines == []


def test_failed_response_does_not_decode_echo_data_as_business_result():
    echoed_query = bytes.fromhex("00000006313233343536")
    payload = ble.parse_response(ble.build_response(0x13, 0x21, echoed_query, b""), b"").as_dict()

    assert payload["statusText"] == "白名单不存在"
    assert payload["businessLines"] == []


def test_response_status_includes_protocol_business_meaning():
    payload = ble.parse_response(ble.build_response(0x05, 0x28, b"", b""), b"").as_dict()

    assert payload["status"] == "0x28"
    assert payload["statusText"] == "锁校准失败"


def test_invalid_bcc_is_rejected():
    with pytest.raises(ble.ProtocolError, match="BCC"):
        ble.parse_response("55AA 01 00 0300 010100 FE", ble.HEADER_55AA)


def test_header_modes_validate_required_identifiers():
    assert ble.header_from_mode("none") == b""
    assert ble.header_from_mode("55aa") == ble.HEADER_55AA
    assert ble.header_from_mode("sn", sn="112233445566") == bytes.fromhex("112233445566")

    with pytest.raises(ble.ProtocolError):
        ble.header_from_mode("55aa_mac", mac="0102")


@pytest.mark.parametrize(
    ("tag", "value", "expected"),
    [
        (0x03, 0x00, "门状态：关门"),
        (0x03, 0x01, "门状态：开门"),
        (0x03, 0x02, "门状态：开门超时"),
        (0x05, 0x00, "锁状态：锁关"),
        (0x05, 0x01, "锁状态：锁开"),
    ],
)
def test_ble_event_notify_decodes_physical_state_as_business_text(tag, value, expected):
    data = ble.tlv(tag, value)

    assert expected in ble.decode_ble_business_lines(0x70, data, ble.decode_tlv(data))
