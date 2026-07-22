import time

import pytest

from mqtt_protocol import (
    ALARM_TYPES,
    CONTROL_COMMANDS,
    UPGRADE_TYPES,
    ProtocolError,
    cmd_reply,
    cmd_request,
    event_report,
    validate_reply,
)


DEVICE_UUID = "1"


@pytest.mark.parametrize(
    "config_key",
    [
        "sysInfo",
        "netInfo",
        "mqttInfo",
        "doorInfo",
        "doorInfo.lockStatus",
        "doorInfo.doorStatus",
        "sysInfo.sysTime",
        "sysInfo.version",
        "sysInfo.battery",
        "sysInfo.keyBoardBattery",
        "sysInfo.mac",
        "sysInfo.subVersion1",
        "doorInfo.openTimeout",
        "doorInfo.openMode",
        "doorInfo.keyboard",
    ],
)
def test_get_config_supported_keys(config_key):
    message = cmd_request("getConfig", DEVICE_UUID, config_key)

    assert message.payload["data"] == config_key


@pytest.mark.parametrize(
    "config_data",
    [
        {"sysInfo": {"sysTime": int(time.time())}},
        {"sysInfo": {"sysTime": 1712209157}},
        {"doorInfo": {"openTimeout": 5}},
        {"doorInfo": {"sound": 1}},
        {"doorInfo": {"sound": 0}},
        {"doorInfo": {"unlock": 1}},
        {"doorInfo": {"lock": 1}},
        {"doorInfo": {"keyboard": 1}},
        {"doorInfo": {"keyboard": 0}},
        {"doorInfo": {"sound": 1, "openTimeout": 5}},
    ],
)
def test_set_config_writable_items(config_data):
    message = cmd_request("setConfig", DEVICE_UUID, config_data)

    assert message.payload["data"] == config_data


def test_insert_password_permission_data_is_object():
    data = {"type": 0, "code": "123456", "repeat": 0}
    message = cmd_request("insertPermission", DEVICE_UUID, data)

    assert message.payload["data"] == data


@pytest.mark.parametrize(
    "data",
    [
        {"type": 0, "code": "654321", "repeat": 0, "beginTime": 1780987745, "endTime": 1780988100},
        {"type": 0, "code": "654322", "repeat": 16, "times": 3},
        {"type": 0, "code": "654323", "repeat": 2, "timePeriodBegin1": 30600, "timePeriodEnd1": 66600},
        {"type": 0, "code": "654327", "repeat": 4, "timePeriodBegin2": 32400, "timePeriodEnd2": 43200},
        {"type": 0, "code": "654328", "repeat": 8, "timePeriodBegin3": 50400, "timePeriodEnd3": 61200},
        {"type": 0, "code": "654324", "repeat": 1, "weekRepeat": 127},
        {"type": 0, "code": "777101", "repeat": 0, "beginTime": 1780987745},
        {"type": 0, "code": "777102", "repeat": 0, "beginTime": 1780988100, "endTime": 1780987745},
        {"type": 0, "code": "777109", "repeat": 16, "times": 0},
    ],
)
def test_insert_periodic_permission_uses_repeat_bitmask(data):
    message = cmd_request("insertPermission", DEVICE_UUID, data)

    assert message.payload["data"] == data
    assert "tag" not in message.payload["data"]
    assert "range" not in message.payload["data"]


@pytest.mark.parametrize(
    "permission_query",
    [
        {"page": 0, "size": 20},
        {"page": 0, "size": 20, "code": "123456"},
        {"page": 0, "size": 20, "code": ""},
        {"page": 0, "size": 20, "type": 0},
        {"page": 0, "size": 20, "code": "123456", "type": 0},
    ],
)
def test_get_permission_query_variants(permission_query):
    message = cmd_request("getPermission", DEVICE_UUID, permission_query)

    assert message.payload["data"] == permission_query


@pytest.mark.parametrize(
    "data",
    [
        {"type": 0, "code": "123456"},
        {"type": 0, "code": ""},
        {"type": 0},
        {"code": "123456"},
        {},
    ],
)
def test_delete_permission_supports_all_delete_scopes(data):
    message = cmd_request("delPermission", DEVICE_UUID, data)

    assert message.payload["data"] == data


@pytest.mark.parametrize("command", sorted(CONTROL_COMMANDS))
def test_control_commands(command):
    message = cmd_request("control", DEVICE_UUID, {"command": command})

    assert message.payload["data"]["command"] == command


@pytest.mark.parametrize("upgrade_type", sorted(UPGRADE_TYPES))
def test_upgrade_firmware_types(upgrade_type):
    message = cmd_request(
        "upgradeFirmware",
        DEVICE_UUID,
        {"type": upgrade_type, "url": "https://example.com/firmware.bin", "md5": "521c2bdc835d4f13b5f9d6db164f0881"},
    )

    assert message.payload["data"]["type"] == upgrade_type


@pytest.mark.parametrize("alarm_type", sorted(ALARM_TYPES))
def test_alarm_types(alarm_type):
    data = {"type": alarm_type}
    if alarm_type in {0, 1, 5, 6}:
        data["value"] = "1"

    message = event_report("alarm", DEVICE_UUID, data)

    assert message.payload["data"]["type"] == alarm_type


@pytest.mark.parametrize(
    "alarm_data",
    [
        {"type": 5, "value": "0"},
        {"type": 5, "value": "1"},
        {"type": 6},
        {"type": 6, "value": "VG004"},
    ],
)
def test_alarm_value_variants(alarm_data):
    message = event_report("alarm", DEVICE_UUID, alarm_data)

    assert message.payload["data"] == alarm_data


@pytest.mark.parametrize("access_type", [0, 1, 2, 3, 400])
@pytest.mark.parametrize("result", [0, 1])
def test_access_report_types_and_results(access_type, result):
    message = event_report(
        "access",
        DEVICE_UUID,
        {"code": "123456", "type": access_type, "time": int(time.time()), "result": result, "message": "qa"},
    )

    assert message.payload["data"]["type"] == access_type
    assert message.payload["data"]["result"] == result


def test_access_report_optional_fields_can_be_omitted():
    message = event_report("access", DEVICE_UUID, {"code": "123456", "type": 0, "time": int(time.time()), "result": 0})

    assert "tag" not in message.payload["data"]


def test_break_link_long_client_id():
    message = event_report("breakLink", DEVICE_UUID, {"clientId": "device-client-001-long"})

    assert message.payload["data"]["clientId"] == "device-client-001-long"


@pytest.mark.parametrize(
    "code",
    ["000000", "100000", "100001", "100002", "100003", "100004", "100005", "200000", "300001", "300009", "300010"],
)
def test_reply_result_codes(code):
    request = cmd_request("getConfig", DEVICE_UUID)
    reply = cmd_reply("getConfig", DEVICE_UUID, request.payload["serialNo"], code=code)

    validate_reply(reply.payload)


@pytest.mark.parametrize(
    ("cmd", "data"),
    [
        ("setConfig", {"a.b.c": 1}),
        ("setConfig", {"sysInfo": {"deviceName": "QA-Lock"}}),
        ("setConfig", {"doorInfo": {"openMode": 0}}),
        ("setConfig", {}),
        ("setConfig", {"doorInfo": {}}),
        ("setConfig", {"doorInfo": {"openTimeout": {"value": 5}}}),
        ("getPermission", {}),
        ("getPermission", {"page": 0}),
        ("getPermission", {"size": 20}),
        ("getPermission", {"page": "", "size": 20}),
        ("getPermission", {"page": 0, "size": ""}),
        ("getPermission", {"page": 0, "size": 20, "type": 99}),
        ("insertPermission", "123456"),
        ("insertPermission", ["123456"]),
        ("insertPermission", {"code": "123456"}),
        ("insertPermission", {"type": 0, "code": "123456", "repeat": 32}),
        ("insertPermission", {"type": 0, "code": "123456", "repeat": 1}),
        ("insertPermission", {"type": 0, "code": "123456", "repeat": 2}),
        ("insertPermission", {"type": 0, "code": "123456", "repeat": 1, "weekRepeat": 128}),
        ("delPermission", ["123456"]),
        ("delPermission", {"code": ""}),
        ("delPermission", {"type": 99, "code": ""}),
        ("delPermission", {"type": 0, "code": 123456}),
    ],
)
def test_expanded_invalid_payloads(cmd, data):
    with pytest.raises(ProtocolError):
        cmd_request(cmd, DEVICE_UUID, data)
