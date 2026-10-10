from automation.case_definitions import COMMAND_PRESETS
from automation.feature_protocol_definitions import _mqtt_variant


def test_runtime_variables_match_mqtt_execution_substitutions():
    query = _mqtt_variant("getPermission.byCode", COMMAND_PRESETS["getPermission.byCode"])
    delete = _mqtt_variant("delPermission", COMMAND_PRESETS["delPermission"])
    assert query["request"]["data"]["code"] == delete["request"]["data"]["code"] == "${testPassword.133456}"
    assert "expectedResponse.data" in query["pendingFields"]
    time = _mqtt_variant("setConfig.sysTime", COMMAND_PRESETS["setConfig.sysTime"])
    assert time["request"]["data"] == {"sysInfo": {"sysTime": "${time}"}}
    upgrade = _mqtt_variant("upgradeFirmware", COMMAND_PRESETS["upgradeFirmware"])
    assert upgrade["request"]["data"] == {"type": 0, "url": "${firmwareUrl}", "md5": "${firmwareMd5}"}


def test_fixed_permission_fields_are_not_replaced_by_key_name():
    preset = {"cmd": "insertPermission", "expectedCode": "000000", "data": {"type": 3, "code": "123456", "serial": 42}}
    assert _mqtt_variant("insertPermission.password.custom", preset)["request"]["data"] == preset["data"]


def test_monitored_events_are_received_values_not_outgoing_payloads():
    connect = _mqtt_variant("event.connect", COMMAND_PRESETS["event.connect"])
    assert connect["request"] is None
    assert connect["requestTopic"] == ""
    assert connect["responseTopic"] == "access_device/v1/event"
    assert connect["expectedResponse"]["data"] == {"clientId": "${uuid}_client"}
    absent = _mqtt_variant("event.access.noTag", COMMAND_PRESETS["event.access.noTag"])
    assert absent["expectedResponse"]["data"] == {}
    assert absent["checks"] == {"absentFields": ["data.tag"]}
    failed = _mqtt_variant("event.access.failed", COMMAND_PRESETS["event.access.failed"])
    assert failed["checks"] == {"resultRule": "nonzero"}
    assert "code" not in failed["expectedResponse"]
