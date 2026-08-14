import json
import time

import pytest

from mqtt_protocol import (
    CMD_REPLY_TOPIC,
    EVENT_TOPIC,
    ProtocolError,
    SERIAL_NO_LENGTH,
    SERIAL_NO_MAX_LENGTH,
    cmd_reply,
    cmd_request,
    event_reply,
    event_report,
    serial_no,
    serial_matches,
    validate_cmd_request,
    validate_event_report,
    validate_reply,
    validate_topic,
)


DEVICE_UUID = "device-000001"


@pytest.mark.parametrize(
    ("cmd", "data"),
    [
        ("getConfig", None),
        ("getConfig", "doorInfo"),
        ("setConfig", {"doorInfo": {"openTimeout": 5, "sound": 1}}),
        ("getPermission", {"page": 0, "size": 20}),
        ("insertPermission", {"type": 0, "code": "123456", "repeat": 0}),
        ("delPermission", {"type": 0, "code": "123456"}),
        ("clearPermission", None),
        ("control", {"command": 1}),
        ("upgradeFirmware", {"type": 0, "url": "http://example.com/firmware.bin", "md5": "521c2bdc835d4f13b5f9d6db164f0881"}),
    ],
)
def test_platform_command_messages_match_protocol(cmd, data):
    message = cmd_request(cmd, DEVICE_UUID, data)

    assert message.topic == f"access_device/v1/cmd/{DEVICE_UUID}"
    assert_json_round_trips(message.json())
    validate_cmd_request(message.payload)
    validate_topic(message.topic, message.payload)


@pytest.mark.parametrize(
    ("cmd", "data"),
    [
        ("connect", {"clientId": "device-000001_abcd"}),
        ("alarm", {"type": 0, "value": "1"}),
        ("alarm", {"type": 6, "value": "VG004"}),
        (
            "access",
            {
                "code": "123456",
                "type": 400,
                "time": int(time.time()),
                "result": 0,
                "tag": "张三",
                "message": "开门成功",
            },
        ),
        ("breakLink", {"clientId": "device-000001_abcd"}),
    ],
)
def test_device_event_messages_match_protocol(cmd, data):
    message = event_report(cmd, DEVICE_UUID, data)

    assert message.topic == EVENT_TOPIC
    assert_json_round_trips(message.json())
    validate_event_report(message.payload)
    validate_topic(message.topic, message.payload)


def test_command_reply_uses_fixed_reply_topic_and_original_serial():
    request = cmd_request("getConfig", DEVICE_UUID)
    reply = cmd_reply("getConfig", DEVICE_UUID, request.payload["serialNo"], data={"doorInfo": {"lockStatus": 1}})

    assert reply.topic == CMD_REPLY_TOPIC
    assert reply.payload["serialNo"] == request.payload["serialNo"]
    assert reply.payload["code"] == "000000"
    validate_reply(reply.payload)
    validate_topic(reply.topic, reply.payload)


def test_serial_matching_accepts_device_truncated_reply_serial():
    request_serial = "0000bd57c5054145"

    assert serial_matches(request_serial, "0000bd57c5")
    assert serial_matches(request_serial, request_serial)
    assert not serial_matches(request_serial, "0000bd57c6")
    assert not serial_matches(request_serial, "")


def test_platform_serial_number_rule_is_fixed_to_16_hex_characters():
    value = serial_no()

    assert len(value) == SERIAL_NO_LENGTH == SERIAL_NO_MAX_LENGTH == 16
    assert all(character in "0123456789abcdef" for character in value)


def test_uuid_can_be_any_non_empty_length():
    one_char_uuid = "1"
    message = cmd_request("getConfig", one_char_uuid)

    assert message.topic == "access_device/v1/cmd/1"
    validate_cmd_request(message.payload)
    validate_topic(message.topic, message.payload)


def test_event_reply_uses_device_specific_reply_topic_and_original_serial():
    report = event_report("access", DEVICE_UUID, {"code": "123456", "type": 400, "time": int(time.time()), "result": 0})
    reply = event_reply("access", DEVICE_UUID, report.payload["serialNo"])

    assert reply.topic == f"access_device/v1/event/{DEVICE_UUID}/reply"
    assert reply.payload["serialNo"] == report.payload["serialNo"]
    assert "data" not in reply.payload
    validate_reply(reply.payload)
    validate_topic(reply.topic, reply.payload)


@pytest.mark.parametrize(
    ("cmd", "data"),
    [
        ("control", {"command": 3}),
        ("upgradeFirmware", {"type": 9, "url": "ftp://example.com/fw.bin"}),
        ("insertPermission", "123456"),
        ("insertPermission", ["123456"]),
        ("delPermission", []),
        ("delPermission", None),
        ("clearPermission", {}),
    ],
)
def test_invalid_command_payloads_are_rejected(cmd, data):
    with pytest.raises(ProtocolError):
        cmd_request(cmd, DEVICE_UUID, data)


def test_https_firmware_url_is_allowed():
    message = cmd_request(
        "upgradeFirmware",
        DEVICE_UUID,
        {
            "type": 0,
            "url": "https://example.com/firmware.bin",
            "md5": "521c2bdc835d4f13b5f9d6db164f0881",
        },
    )

    assert message.payload["data"]["url"] == "https://example.com/firmware.bin"


def test_non_http_firmware_url_is_rejected():
    with pytest.raises(ProtocolError, match="必须是 http 或 https 地址"):
        cmd_request(
            "upgradeFirmware",
            DEVICE_UUID,
            {
                "type": 0,
                "url": "ftp://example.com/firmware.bin",
                "md5": "521c2bdc835d4f13b5f9d6db164f0881",
            },
        )


@pytest.mark.parametrize(
    ("cmd", "data"),
    [
        ("alarm", {"type": 99}),
        ("alarm", {"type": 1, "value": 1}),
        ("access", {"code": "123456", "type": 999, "time": int(time.time()), "result": 0}),
        ("connect", {"clientId": 123}),
        ("breakLink", {}),
    ],
)
def test_invalid_event_payloads_are_rejected(cmd, data):
    with pytest.raises(ProtocolError):
        event_report(cmd, DEVICE_UUID, data)


def test_serial_number_limit_is_enforced():
    payload = cmd_request("getConfig", DEVICE_UUID).payload | {"serialNo": "x" * (SERIAL_NO_MAX_LENGTH + 1)}

    with pytest.raises(ProtocolError, match="不能超过 16 位"):
        validate_cmd_request(payload)


def assert_json_round_trips(raw_payload):
    parsed = json.loads(raw_payload)
    assert isinstance(parsed, dict)
    assert parsed["uuid"] == DEVICE_UUID
