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


def test_invalid_bcc_is_rejected():
    with pytest.raises(ble.ProtocolError, match="BCC"):
        ble.parse_response("55AA 01 00 0300 010100 FE", ble.HEADER_55AA)


def test_header_modes_validate_required_identifiers():
    assert ble.header_from_mode("none") == b""
    assert ble.header_from_mode("55aa") == ble.HEADER_55AA
    assert ble.header_from_mode("sn", sn="112233445566") == bytes.fromhex("112233445566")

    with pytest.raises(ble.ProtocolError):
        ble.header_from_mode("55aa_mac", mac="0102")
