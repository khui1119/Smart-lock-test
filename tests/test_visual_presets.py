import json
from pathlib import Path
from types import SimpleNamespace

import mqtt_visual_runner as visual_runner
from automation.cases import (
    BLE_PRESETS,
    CASE_DEPENDENCIES,
    CASE_RUN_ORDER,
    COMMAND_PRESETS,
    DANGEROUS_PRESETS,
    SUPPORTED_BLE_CASE_IDS,
    list_cases,
    list_ble_cases,
)
from automation.reporting import render_html_report, render_markdown_report
from mqtt_protocol import WRITABLE_CONFIG_KEYS, cmd_request
from mqtt_visual_runner import (
    command_reply_succeeded,
    contains_expected_event,
    contains_expected_events,
    serial_matches,
)


def flatten_config_data(data):
    items = {}
    for section, value in data.items():
        if isinstance(value, dict):
            for key, child_value in value.items():
                items[f"{section}.{key}"] = child_value
        else:
            items[section] = value
    return items


def test_integrated_automation_cases_are_in_existing_protocol_catalogs():
    mqtt = {item["id"]: item for item in list_cases()}
    ble = {item["id"]: item for item in list_ble_cases()}
    for case_id in ("advanced.config", "advanced.permission", "advanced.report", "advanced.idempotency"):
        assert case_id not in mqtt
        assert case_id not in COMMAND_PRESETS
        assert case_id not in CASE_RUN_ORDER
    assert "setConfig.openTimeoutNegative" in mqtt
    assert "advanced.concurrentQuery" not in mqtt
    assert set(ble) == set(SUPPORTED_BLE_CASE_IDS)
    assert "advanced.bleSession" not in ble
    assert "advanced.bleResource" not in ble


def test_ble_presets_endpoint_returns_model_scoped_complete_catalog():
    payload = {}
    handler = object.__new__(visual_runner.Handler)
    handler.path = "/api/ble/presets"
    handler.write_json = lambda value: payload.update(value)

    handler.do_GET()

    assert set(SUPPORTED_BLE_CASE_IDS) < set(payload["presets"])
    assert "whitelist.queryPassword" in payload["presets"]
    assert "config.openTimeout20s" in payload["presets"]
    assert "config.openTimeout20s" not in {item["id"] for item in payload["cases"]}
    for item in payload["cases"]:
        assert item["supportedModels"] == ([] if item["id"] in SUPPORTED_BLE_CASE_IDS else ["002"] if item["id"] == "calibrate.autoLock" else ["001", "002"])


def test_ble_presets_endpoint_filters_requested_model_and_keeps_legacy_default():
    def get_cases(path):
        payload = {}
        handler = object.__new__(visual_runner.Handler)
        handler.path = path
        handler.write_json = lambda value: payload.update(value)
        handler.do_GET()
        return {item["id"] for item in payload["cases"]}

    assert "calibrate.autoLock" in get_cases("/api/ble/presets")
    assert "calibrate.autoLock" in get_cases("/api/ble/presets?modelId=002")
    assert "calibrate.autoLock" not in get_cases("/api/ble/presets?modelId=001")


def test_advanced_mqtt_request_does_not_reuse_robot_event_timeout():
    app = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    assert "eventTimeout: Number(request.eventTimeout || 10)" in app
    assert "eventTimeout: Number(fields.robotEventTimeout.value || 10)" not in app


def test_protocol_switch_preserves_each_protocol_result_until_clear_or_new_run():
    app = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    switch = app.split("async function switchProtocol(protocol)", 1)[1].split("function activeSuite()", 1)[0]
    run = app.split("async function runSelectedCases()", 1)[1].split("async function", 1)[0]
    clear = app.split("function clearReport()", 1)[1].split("function reportSummary()", 1)[0]

    assert "protocolResults: { mqtt: null, ble: null }" in app
    assert "state.protocolResults[state.protocol]" in switch
    assert "const savedResults = state.protocolResults[protocol]" in switch
    assert "state.records = []" not in switch
    assert "state.records = []" in run
    assert "state.records = []" in clear


def test_ble_profile_change_immediately_refreshes_case_badges():
    app = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    sync = app.split("function syncSharedBleConnection(event)", 1)[1].split("function updateBleConnectionUi()", 1)[0]

    assert "deviceProfileManager.setConnectedBleProfile(detail.profile)" in sync
    assert "renderCases();" in sync
    assert "updateAutomationModeUi();" in sync


def test_integrated_workflow_report_uses_real_commands_and_skips_empty_abort_record():
    app = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    assert '(result.actualCommands || []).join(" / ") || "未发送设备指令"' in app
    assert "advancedSteps: result.advancedSteps || []" in app
    assert "const hasExecutionEvidence = result.mainRequestExecuted !== false" in app


def test_custom_mqtt_command_uses_standard_envelope_without_source_code_registration():
    message = visual_runner.build_message(
        {
            "uuid": "114C27",
            "direction": "command",
            "cmd": "queryNewFeature",
            "data": {"mode": 15},
            "customCommand": True,
        }
    )

    assert message.topic == "access_device/v1/cmd/114C27"
    assert message.payload["cmd"] == "queryNewFeature"
    assert message.payload["data"] == {"mode": 15}
    assert message.payload["uuid"] == "114C27"
    assert len(message.payload["serialNo"]) == 10


def test_custom_mqtt_command_rejects_empty_or_event_direction():
    for request in [
        {"uuid": "114C27", "direction": "command", "cmd": "", "customCommand": True},
        {"uuid": "114C27", "direction": "event", "cmd": "custom", "customCommand": True},
    ]:
        try:
            visual_runner.build_message(request)
        except Exception as exc:
            assert "自定义 MQTT" in str(exc)
        else:
            raise AssertionError("invalid custom MQTT command should be rejected")


def test_mqtt_report_names_the_selected_automation_suite():
    report = {
        "protocol": "mqtt",
        "suite": "MQTT 全流程自动化",
        "summary": {"total": 0, "passed": 0, "failed": 0, "noReply": 0},
        "records": [],
    }

    markdown = render_markdown_report(report)
    html = render_html_report(report)

    assert "# MQTT 全流程自动化测试报告" in markdown
    assert "测试方案：MQTT 全流程自动化" in markdown
    assert "<h1>MQTT 全流程自动化测试报告</h1>" in html
    assert "测试方案：MQTT 全流程自动化" in html


def test_set_config_presets_only_use_writable_keys():
    set_config_presets = {
        key: preset
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "setConfig"
    }

    assert set_config_presets
    for preset in set_config_presets.values():
        if preset.get("allowInvalid"):
            continue
        flat_data = flatten_config_data(preset["data"])
        assert set(flat_data) <= WRITABLE_CONFIG_KEYS
        assert not any("." in key for key in preset["data"])
        cmd_request("setConfig", "114C27", preset["data"])


def test_switch_config_presets_cover_on_and_off_values():
    expected = {
        "doorInfo.sound": {0, 1},
        "doorInfo.unlock": {0, 1},
        "doorInfo.lock": {0, 1},
        "doorInfo.keyboard": {0, 1},
    }
    actual = {key: set() for key in expected}

    for preset in COMMAND_PRESETS.values():
        if (preset.get("cmd") or "") != "setConfig" or preset.get("allowInvalid"):
            continue
        for key, value in flatten_config_data(preset["data"]).items():
            if key in actual:
                actual[key].add(value)

    assert actual == expected


def test_switch_configuration_cases_run_off_before_on_and_finish_enabled():
    listed = {item["id"]: item for item in list_cases()}
    assert "setConfig.openTimeoutZero" not in listed
    assert "setConfig.openTimeoutZero" not in COMMAND_PRESETS
    pairs = [
        ("setConfig.soundOff", "setConfig.sound"),
        ("setConfig.unlockOff", "setConfig.unlock"),
        ("setConfig.lockOff", "setConfig.lock"),
        ("setConfig.keyboardOff", "setConfig.keyboard"),
        ("setConfig.multiSwitchOff", "setConfig.multiSwitch"),
    ]

    for off_case, on_case in pairs:
        assert listed[off_case]["runOrder"] < listed[on_case]["runOrder"]



def test_mqtt_alarm_presets_cover_lock_open_and_lock_closed_reports():
    listed = {item["id"]: item for item in list_cases()}

    assert COMMAND_PRESETS["event.alarm.lockOpen"]["data"] == {"type": 1, "value": "1"}
    assert COMMAND_PRESETS["event.alarm.lockClosed"]["data"] == {"type": 1, "value": "0"}
    assert listed["event.alarm.lockOpen"]["title"] == "锁开"
    assert listed["event.alarm.lockClosed"]["title"] == "关锁"
    assert listed["event.alarm.lockClosed"]["direction"] == "event"


def test_insert_permission_presets_use_permission_objects():
    insert_presets = {
        key: preset
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "insertPermission"
    }

    expected = {
        "insertPermission.codeEmpty",
        "insertPermission.dataArray",
        "insertPermission.effectiveTimeMissingEnd",
        "insertPermission.effectiveTimeReversed",
        "insertPermission.password.duplicate",
        "insertPermission.password",
        "insertPermission.password.combined",
        "insertPermission.password.count",
        "insertPermission.password.effectiveTime",
        "insertPermission.password.period",
        "insertPermission.password.period2",
        "insertPermission.password.period3",
        "insertPermission.password.week",
        "insertPermission.period3InvalidType",
        "insertPermission.countZero",
        "insertPermission.repeatNegative",
        "insertPermission.repeatString",
        "insertPermission.typeInvalid",
        "insertPermission.typeString",
        "insertPermission.weekOutOfRange",
    }
    assert expected <= set(insert_presets)
    for preset in insert_presets.values():
        if preset.get("allowInvalid"):
            continue
        assert set(preset["data"]) >= {"type", "code", "repeat"}
        assert "tag" not in preset["data"]
        assert "range" not in preset["data"]
        cmd_request("insertPermission", "114C27", preset["data"])


def test_periodic_password_permission_variants_are_objects_for_password_type():
    expected = {
        "insertPermission.password.effectiveTime": (0, "654321"),
        "insertPermission.password.count": (16, "654322"),
        "insertPermission.password.period": (2, "654323"),
        "insertPermission.password.period2": (4, "654327"),
        "insertPermission.password.period3": (8, "654328"),
        "insertPermission.password.week": (1, "654324"),
        "insertPermission.password.combined": (31, "654329"),
    }

    for key, (repeat, code) in expected.items():
        data = COMMAND_PRESETS[key]["data"]
        assert data["code"] == code
        assert data["type"] == 0
        assert data["repeat"] == repeat

    assert COMMAND_PRESETS["insertPermission.password.effectiveTime"]["data"] == {
        "type": 0,
        "code": "654321",
        "repeat": 0,
        "beginTime": 1780987745,
        "endTime": 1780988100,
    }
    assert COMMAND_PRESETS["insertPermission.password.count"]["data"]["times"] == 3
    assert COMMAND_PRESETS["insertPermission.password.period"]["data"]["timePeriodBegin1"] == 30600
    assert COMMAND_PRESETS["insertPermission.password.period2"]["data"]["timePeriodBegin2"] == 32400
    assert COMMAND_PRESETS["insertPermission.password.period3"]["data"]["timePeriodBegin3"] == 50400
    assert COMMAND_PRESETS["insertPermission.password.week"]["data"]["weekRepeat"] == 127
    combined = COMMAND_PRESETS["insertPermission.password.combined"]["data"]
    assert set(combined) == {
        "type", "code", "repeat", "beginTime", "endTime", "weekRepeat", "times",
        "timePeriodBegin1", "timePeriodEnd1", "timePeriodBegin2", "timePeriodEnd2",
        "timePeriodBegin3", "timePeriodEnd3",
    }


def test_delete_permission_presets_cover_exact_type_code_and_clear_scopes():
    normal_delete_presets = {
        key: preset
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "delPermission" and not preset.get("allowInvalid")
    }

    assert {"delPermission.byType", "delPermission.byCode", "delPermission.clearAll"} <= set(normal_delete_presets)
    assert normal_delete_presets["delPermission.byType"]["data"] == {"type": 0, "code": ""}
    assert normal_delete_presets["delPermission.byCode"]["data"] == {"code": "755002"}
    assert normal_delete_presets["delPermission.clearAll"]["data"] == {}
    assert normal_delete_presets["delPermission.missingCode"]["data"] == {"type": 0}
    assert not {
        "insertPermission.forDeleteByType",
        "insertPermission.forDeleteByCode",
        "insertPermission.forClearAll",
    } & set(COMMAND_PRESETS)
    assert not {
        "delPermission.effectiveTime",
        "delPermission.count",
        "delPermission.period",
        "delPermission.period2",
        "delPermission.period3",
        "delPermission.week",
        "delPermission.combined",
    } & set(normal_delete_presets)
    for preset in normal_delete_presets.values():
        cmd_request("delPermission", "114C27", preset["data"])


def test_remote_door_commands_are_normal_protocol_cases():
    listed = {item["id"]: item for item in list_cases()}
    dangerous_ids = {
        "control.open",
        "control.close",
    }

    assert not dangerous_ids & DANGEROUS_PRESETS
    for case_id in dangerous_ids:
        assert listed[case_id]["dangerous"] is False
        assert listed[case_id]["defaultSelected"] is True


def test_permission_clear_shapes_do_not_use_dangerous_label():
    listed = {item["id"]: item for item in list_cases()}
    normal_ids = {
        "delPermission.byType",
        "delPermission.clearAll",
        "delPermission.missingCode",
    }

    assert not normal_ids & DANGEROUS_PRESETS
    for case_id in normal_ids:
        assert listed[case_id]["dangerous"] is False
        assert listed[case_id]["defaultSelected"] is True


def test_failed_access_report_uses_nonzero_result_rule():
    listed = {item["id"]: item for item in list_cases()}

    assert listed["event.access.failed"]["matchData"] == {}
    assert listed["event.access.failed"]["resultRule"] == "nonzero"


def test_get_permission_presets_cover_paging_filters_and_negative_shapes():
    expected = {
        "getPermission",
        "getPermission.byType",
        "getPermission.byCode",
        "getPermission.codeNotFound",
        "getPermission.codeAndType",
        "getPermission.pageOne",
        "getPermission.sizeOne",
        "getPermission.pageLarge",
        "getPermission.codeEmpty",
        "getPermission.pageEmpty",
        "getPermission.sizeEmpty",
        "getPermission.pageNegative",
        "getPermission.sizeZero",
        "getPermission.sizeNegative",
        "getPermission.sizeLarge",
        "getPermission.typeInvalid",
    }
    actual = {
        key
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "getPermission"
    }

    assert expected <= actual
    invalid_keys = {
        "getPermission.pageEmpty",
        "getPermission.sizeEmpty",
        "getPermission.pageNegative",
        "getPermission.sizeZero",
        "getPermission.sizeNegative",
        "getPermission.sizeLarge",
        "getPermission.typeInvalid",
    }
    boundary_valid_keys = {
        "getPermission.pageOne",
        "getPermission.sizeOne",
        "getPermission.pageLarge",
    }
    for key in expected - invalid_keys:
        cmd_request("getPermission", "114C27", COMMAND_PRESETS[key]["data"])
    for key in expected - invalid_keys - boundary_valid_keys:
        assert COMMAND_PRESETS[key]["data"]["page"] == 0
        assert COMMAND_PRESETS[key]["data"]["size"] == 5
    assert COMMAND_PRESETS["getPermission.pageOne"]["data"] == {"page": 1, "size": 5}
    assert COMMAND_PRESETS["getPermission.sizeOne"]["data"] == {"page": 0, "size": 1}
    assert COMMAND_PRESETS["getPermission.pageLarge"]["data"] == {"page": 9999, "size": 5}
    assert COMMAND_PRESETS["getPermission.codeEmpty"]["data"] == {"page": 0, "size": 5, "code": ""}
    assert not COMMAND_PRESETS["getPermission.codeEmpty"].get("allowInvalid")
    for key in invalid_keys:
        assert COMMAND_PRESETS[key]["allowInvalid"] is True


def test_plain_permission_query_does_not_create_fixture_permission():
    app = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    assert (
        '["getPermission.byType", "getPermission.byCode", "getPermission.codeAndType"].includes(id)'
        in app
    )
    assert (
        '["getPermission", "getPermission.byType", "getPermission.byCode", "getPermission.codeAndType"].includes(id)'
        not in app
    )


def test_get_config_presets_query_only_whole_categories():
    allowed_categories = {None, "sysInfo", "netInfo", "mqttInfo", "doorInfo"}
    get_config_presets = {
        key: preset
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "getConfig" and not preset.get("allowInvalid")
    }

    assert set(get_config_presets) == {
        "getConfig",
        "getConfig.sysInfo",
        "getConfig.netInfo",
        "getConfig.mqttInfo",
        "getConfig.doorInfo",
    }
    for key, preset in get_config_presets.items():
        assert preset.get("data") in allowed_categories, key


def test_invalid_get_config_cases_expect_success_code_with_empty_data_allowed():
    for key in {
        "getConfig.empty",
        "getConfig.unknown",
        "getConfig.invalidType",
        "getConfig.invalidNumber",
        "getConfig.invalidBool",
    }:
        preset = COMMAND_PRESETS[key]
        assert preset["allowInvalid"] is True
        assert preset["expectedCode"] == "000000"


def test_device_specific_abnormal_result_contracts_match_real_lock_behavior():
    invalid_query = COMMAND_PRESETS["getPermission.typeInvalid"]
    assert invalid_query["expectedCode"] == "000000"
    assert invalid_query["expectEmptyPermissionData"] is True
    assert COMMAND_PRESETS["control.invalidCommand"]["expectedCode"] == "000000"
    assert COMMAND_PRESETS["delPermission.typeInvalid"]["expectedCode"] == "300010"


def test_command_presets_cover_positive_and_negative_shapes():
    expected = {
        "getConfig.empty",
        "getConfig.unknown",
        "getConfig.invalidType",
        "getConfig.invalidNumber",
        "getConfig.invalidBool",
        "setConfig.soundOff",
        "setConfig.unlockOff",
        "setConfig.lockOff",
        "setConfig.keyboardOff",
        "setConfig.multiSwitch",
        "setConfig.invalidType",
        "setConfig.openTimeoutNegative",
        "setConfig.openTimeoutString",
        "setConfig.soundInvalidValue",
        "setConfig.unlockInvalidValue",
        "setConfig.keyboardInvalidType",
        "setConfig.sysTimeString",
        "insertPermission.codeEmpty",
        "insertPermission.typeInvalid",
        "insertPermission.typeString",
        "insertPermission.repeatNegative",
        "insertPermission.repeatString",
        "insertPermission.dataArray",
        "insertPermission.weekOutOfRange",
        "insertPermission.period3InvalidType",
        "delPermission.batch",
        "delPermission.notFound",
        "delPermission.invalidType",
        "delPermission.typeInvalid",
        "control.invalidCommand",
        "control.commandNegative",
        "control.invalidType",
        "control.dataNull",
        "control.dataArray",
        "upgradeFirmware.invalidType",
        "upgradeFirmware.invalidUrl",
        "upgradeFirmware.invalidMd5",
        "upgradeFirmware.typeString",
        "upgradeFirmware.urlEmpty",
        "upgradeFirmware.md5Empty",
        "upgradeFirmware.dataNull",
    }

    assert expected <= set(COMMAND_PRESETS)
    for key in {
        "getConfig.invalidType",
        "getConfig.invalidNumber",
        "getConfig.invalidBool",
        "setConfig.invalidType",
        "setConfig.openTimeoutNegative",
        "setConfig.openTimeoutString",
        "setConfig.soundInvalidValue",
        "setConfig.unlockInvalidValue",
        "setConfig.keyboardInvalidType",
        "setConfig.sysTimeString",
        "insertPermission.codeEmpty",
        "insertPermission.typeInvalid",
        "insertPermission.typeString",
        "insertPermission.repeatNegative",
        "insertPermission.repeatString",
        "insertPermission.dataArray",
        "insertPermission.weekOutOfRange",
        "insertPermission.period3InvalidType",
        "delPermission.batch",
        "delPermission.invalidType",
        "delPermission.typeInvalid",
        "control.invalidCommand",
        "control.commandNegative",
        "control.invalidType",
        "control.dataNull",
        "control.dataArray",
        "upgradeFirmware.invalidType",
        "upgradeFirmware.invalidUrl",
        "upgradeFirmware.invalidMd5",
        "upgradeFirmware.typeString",
        "upgradeFirmware.urlEmpty",
        "upgradeFirmware.md5Empty",
        "upgradeFirmware.dataNull",
    }:
        assert COMMAND_PRESETS[key]["allowInvalid"] is True


def test_every_mqtt_command_case_defines_an_exact_expected_code():
    command_presets = [
        preset
        for preset in COMMAND_PRESETS.values()
        if preset.get("direction", "command") == "command"
    ]

    assert command_presets
    assert all(preset.get("expectedCode") for preset in command_presets)
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["expectedCode"] == "300007"
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["allowInvalid"] is True
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["data"] != COMMAND_PRESETS["insertPermission.password"]["data"]
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["data"]["code"] == COMMAND_PRESETS["insertPermission.password"]["data"]["code"]
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["data"]["type"] == COMMAND_PRESETS["insertPermission.password"]["data"]["type"]
    assert COMMAND_PRESETS["insertPermission.password"]["data"] == {"type": 0, "code": "133456", "repeat": 0}
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["data"] == {"type": 0, "code": "133456", "repeat": 16, "times": 1}
    assert COMMAND_PRESETS["insertPermission.typeInvalid"]["expectedCode"] == "300009"
    for key in {
        "insertPermission.effectiveTimeMissingEnd",
        "insertPermission.effectiveTimeReversed",
        "insertPermission.countZero",
    }:
        assert COMMAND_PRESETS[key]["expectedCode"] == "000000"
        assert not COMMAND_PRESETS[key].get("allowInvalid")
    assert not any("alerts" in str(preset.get("data")) for preset in COMMAND_PRESETS.values() if (preset.get("cmd") or "") == "setConfig")
    assert COMMAND_PRESETS["setConfig.multiSwitch"]["data"] == {"doorInfo": {"sound": 1, "unlock": 1, "keyboard": 1}}
    assert COMMAND_PRESETS["setConfig.multiSwitchOff"]["data"] == {"doorInfo": {"sound": 0, "unlock": 0, "keyboard": 0}}
    assert "lock" not in COMMAND_PRESETS["setConfig.multiSwitch"]["data"]["doorInfo"]
    assert "lock" not in COMMAND_PRESETS["setConfig.multiSwitchOff"]["data"]["doorInfo"]
    assert CASE_DEPENDENCIES["setConfig.sound"] == ["setConfig.soundOff"]
    assert CASE_DEPENDENCIES["control.close"] == ["control.open"]
    assert CASE_RUN_ORDER["insertPermission.password"] < CASE_RUN_ORDER["insertPermission.password.duplicate"]


def test_reboot_waits_for_same_device_connect_report():
    preset = COMMAND_PRESETS["control.reboot"]
    reply = {"topic": "access_device/v1/cmd/reply", "payload": {"serialNo": "abc123", "code": "000000"}}
    connected = {"topic": "access_device/v1/event", "payload": {"uuid": "114C27", "cmd": "connect"}}

    assert preset["waitForEvent"] == {"cmd": "connect"}
    assert preset["eventTimeout"] == 30
    assert command_reply_succeeded([reply], "abc123")
    assert contains_expected_event([connected], "114C27", preset["waitForEvent"])
    assert not contains_expected_event([connected], "OTHER", preset["waitForEvent"])
    assert not contains_expected_event([{**connected, "retain": True}], "114C27", preset["waitForEvent"])

    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    assert 'kind: "rebootConfig"' not in app_js
    assert "重启前后配置一致" not in app_js
    assert "重启指令成功，且已收到设备重新连接上报" in app_js


def test_reboot_and_reset_are_the_last_two_mqtt_cases():
    listed = {item["id"]: item for item in list_cases()}
    normal_orders = [
        item["runOrder"]
        for case_id, item in listed.items()
        if item["direction"] == "command" and case_id not in {"control.reboot", "control.reset"}
    ]

    assert max(normal_orders) < listed["control.reboot"]["runOrder"] < listed["control.reset"]["runOrder"]
    assert COMMAND_PRESETS["control.reset"].get("waitForEvent") is None


def test_visual_presets_include_nfc_protocol_reservation_without_device_frame():
    preset = BLE_PRESETS["nfc.protocol.reserved"]

    assert preset["offlineOnly"] is True
    assert preset["requiredCapabilities"] == ["credential.nfc"]


def test_upgrade_parameter_errors_cover_every_firmware_type():
    suffixes = {"invalidUrl", "invalidMd5", "urlEmpty", "md5Empty"}
    listed = {item["id"]: item for item in list_cases()}

    for suffix in suffixes:
        keys = [f"upgradeFirmware.{suffix}", f"upgradeFirmware.{suffix}.type1", f"upgradeFirmware.{suffix}.type2"]
        assert {COMMAND_PRESETS[key]["data"]["type"] for key in keys} == {0, 1, 2}
        assert all(COMMAND_PRESETS[key]["allowInvalid"] is True for key in keys)
        assert all(COMMAND_PRESETS[key]["expectedCode"] == "200000" for key in keys)
        assert all(key in DANGEROUS_PRESETS for key in keys)
        assert listed[keys[0]]["title"].startswith("前锁升级")
        assert listed[keys[1]]["title"].startswith("后锁升级")
        assert listed[keys[2]]["title"].startswith("WiFi 固件升级")


def test_mqtt_abnormal_cases_keep_protocol_field_names_intact():
    removed = {
        "setConfig.emptyData", "setConfig.tooDeepKey", "setConfig.dottedKey", "setConfig.emptyGroup", "setConfig.emptyKey",
        "getPermission.missingPage", "getPermission.missingSize", "getPermission.missingPageSize",
        "insertPermission.empty", "insertPermission.missingType", "insertPermission.missingCode", "insertPermission.missingRepeat",
        "insertPermission.weekMissingValue", "insertPermission.period1MissingEnd", "insertPermission.period2MissingBegin",
        "insertPermission.countMissingTimes", "insertPermission.combinedMissingPeriod3", "control.missingCommand",
        "upgradeFirmware.missingUrl", "upgradeFirmware.missingType", "upgradeFirmware.missingMd5",
    }
    assert not removed & set(COMMAND_PRESETS)
    assert not {f"upgradeFirmware.{name}.type{kind}" for name in ("missingUrl", "missingMd5") for kind in (1, 2)} & set(COMMAND_PRESETS)


def test_mqtt_firmware_ui_accepts_http_and_https_urls():
    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    assert r"/^https?:\/\//i.test(url)" in app_js
    assert "升级 URL 必须以 http:// 或 https:// 开头" in app_js


def test_normal_upgrades_use_type_specific_completion_event_and_version_closure_ui():
    expected = {
        "upgradeFirmware": (0, [{"cmd": "alarm", "data": {"type": 5, "value": "1"}}, {"cmd": "connect"}], "前锁升级"),
        "upgradeFirmware.subDevice1": (1, [{"cmd": "connect"}], "后锁升级"),
        "upgradeFirmware.wifi": (2, [{"cmd": "connect"}], "WiFi 固件升级"),
    }
    listed = {item["id"]: item for item in list_cases()}
    for key, (upgrade_type, completion_events, title) in expected.items():
        preset = COMMAND_PRESETS[key]
        assert preset["data"]["type"] == upgrade_type
        assert (preset.get("waitForEvents") or [preset["waitForEvent"]]) == completion_events
        assert preset["eventTimeout"] == 300
        assert listed[key]["title"] == title

    success_alarm = {
        "topic": "access_device/v1/event",
        "payload": {"uuid": "114C27", "cmd": "alarm", "data": {"type": "5", "value": 1}},
    }
    connected = {
        "topic": "access_device/v1/event",
        "payload": {"uuid": "114C27", "cmd": "connect", "data": {"clientId": "device"}},
    }
    assert contains_expected_events([success_alarm, connected], "114C27", expected["upgradeFirmware"][1])
    assert not contains_expected_events([success_alarm], "114C27", expected["upgradeFirmware"][1])
    assert not contains_expected_event(
        [{**success_alarm, "payload": {**success_alarm["payload"], "data": {"type": 5, "value": 0}}}],
        "114C27",
        expected["upgradeFirmware"][1][0],
    )
    assert not contains_expected_events(
        [success_alarm, {**connected, "retain": True}],
        "114C27",
        expected["upgradeFirmware"][1],
    )

    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    domain_js = (root / "web" / "domain.mjs").read_text(encoding="utf-8")
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    profile_domain_js = (root / "web" / "device-profile-domain.mjs").read_text(encoding="utf-8")
    assert 'versionKey: "sysInfo.version"' in profile_domain_js
    assert 'versionKey: "sysInfo.subVersion1"' in profile_domain_js
    assert 'versionKey: "sysInfo.subVersion2"' in profile_domain_js
    assert 'kind: "upgradeVersion"' in app_js
    assert "hasExpectedMqttEvent(result, request)" in app_js
    assert "mqttUpgradeFailureEvent(result, request)" in app_js
    assert "设备上报升级失败 alarm(type=5,value=" in app_js
    judgement_js = (root / "web" / "automation-judgement.mjs").read_text(encoding="utf-8")
    assert "message?.retain !== true" in judgement_js
    assert "subsetMismatches(message.payload?.data, item.data)" in judgement_js
    assert "expectedMqttEvents(request)" in app_js
    assert 'kind: "actionConfigSnapshot"' in app_js
    assert 'request: buildAdHocRequest("getConfig", null, request)' in app_js
    assert "upgradeConfigChanges(verification.baseline, data, verification.expected.key)" in app_js
    assert "升级前后配置一致" in app_js
    for field_id in {"firmwareReconnectTimeout", "firmwareType0Url", "firmwareType1Url", "firmwareType2Url"}:
        assert f'id="{field_id}"' in index_html
    assert 'id="mqttFirmwareType0Label">主设备（type=0）' in index_html
    assert 'id="mqttFirmwareType1Label">子设备（type=1）' in index_html
    assert "updateMqttUpgradeUi" in app_js
    assert "升级完成等待秒数" in index_html
    for removed_field_id in {"clientId", "firmwareType0Version", "firmwareType1Version", "firmwareType2Version"}:
        assert f'id="{removed_field_id}"' not in index_html
    assert "function firmwareVersionFromUrl(value)" in domain_js
    assert "firmwareVersionFromUrl(firmware.url.value)" in app_js
    assert 'value="15"' in index_html
    assert "fields.timeout.value || 15" in app_js


def test_upgrade_busy_command_cases_cover_all_firmware_types():
    cases = {
        "upgradeFirmware.busyCommand": (0, [{"cmd": "alarm", "data": {"type": 5, "value": "1"}}, {"cmd": "connect"}]),
        "upgradeFirmware.busyCommand.subDevice1": (1, [{"cmd": "connect"}]),
        "upgradeFirmware.busyCommand.wifi": (2, [{"cmd": "connect"}]),
    }
    listed = {item["id"]: item for item in list_cases()}

    for key, (upgrade_type, completion_events) in cases.items():
        preset = COMMAND_PRESETS[key]
        assert preset["data"]["type"] == upgrade_type
        assert preset["expectedCode"] == "000000"
        assert preset["duringUpgrade"] == {"cmd": "getConfig", "data": "sysInfo", "expectedCode": "100002"}
        assert (preset.get("waitForEvents") or [preset["waitForEvent"]]) == completion_events
        assert key in DANGEROUS_PRESETS
        assert listed[key]["allowInvalid"] is True

    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    assert 'kind: "duringUpgradeCode"' in app_js
    assert 'verification.expected?.code || "000000"' in app_js


def test_password_fields_and_reports_use_plain_text_except_ble_auth_key():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    assert '<input id="password" type="text"' in index_html
    assert '<input id="wifiPassword" type="text"' in index_html
    assert '<input id="bleMqttPassword" type="text"' in index_html
    judgement_js = (root / "web" / "automation-judgement.mjs").read_text(encoding="utf-8")
    assert 'password: broker.password || ""' in judgement_js
    assert 'authKey: broker.authKey ? "******" : ""' in judgement_js
    assert "WiFi 密码：******" not in app_js
    assert "MQTT 密码：******" not in app_js


def test_ble_batch_stops_when_pre_command_auto_reconnect_fails():
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    assert "execution.result?.connectionRecovery?.status === \"ok\"" in app_js
    assert "execution.result?.stopBatch" in app_js
    assert "BLE 自动重连失败，已终止剩余 BLE 用例" in app_js
    assert "connectionRecovery: result.connectionRecovery" in app_js


def test_upgrade_busy_command_transport_preserves_connect_and_busy_reply(monkeypatch):
    published_commands = []
    subscribed_topics = []

    class PublishInfo:
        def wait_for_publish(self, timeout=None):
            return None

    class Client:
        def __init__(self, *args, **kwargs):
            self.on_connect = None
            self.on_message = None

        def username_pw_set(self, username, password):
            return None

        def connect(self, host, port, keepalive=30):
            self.on_connect(self, None, None, 0)

        def subscribe(self, topic, qos=0):
            subscribed_topics.append(topic)
            return None

        def loop_start(self):
            return None

        def loop_stop(self):
            return None

        def disconnect(self):
            return None

        def publish(self, topic, payload, qos=0):
            message = json.loads(payload)
            published_commands.append(message["cmd"])
            if message["cmd"] == "upgradeFirmware":
                reply = {"serialNo": message["serialNo"], "uuid": message["uuid"], "cmd": message["cmd"], "code": "000000"}
                self.on_message(self, None, SimpleNamespace(topic="access_device/v1/cmd/reply", payload=json.dumps(reply).encode()))
            else:
                completed = {"uuid": message["uuid"], "cmd": "alarm", "data": {"type": "5", "value": 1}}
                connected = {"uuid": message["uuid"], "cmd": "connect", "data": {"clientId": "device"}}
                busy = {"serialNo": message["serialNo"], "uuid": message["uuid"], "cmd": message["cmd"], "code": "100002"}
                self.on_message(self, None, SimpleNamespace(topic="access_device/v1/event", payload=json.dumps(completed).encode(), retain=False))
                self.on_message(self, None, SimpleNamespace(topic="access_device/v1/event", payload=json.dumps(connected).encode(), retain=False))
                self.on_message(self, None, SimpleNamespace(topic="access_device/v1/cmd/reply", payload=json.dumps(busy).encode()))
            return PublishInfo()

    fake_mqtt = SimpleNamespace(CallbackAPIVersion=SimpleNamespace(VERSION2=2), Client=Client)
    monkeypatch.setattr(visual_runner, "import_paho", lambda: fake_mqtt)
    monkeypatch.setattr(visual_runner.time, "sleep", lambda _seconds: None)

    result = visual_runner.run_mqtt_case({
        "uuid": "114C27",
        "cmd": "upgradeFirmware",
        "data": {"type": 0, "url": "http://example.com/fw.bin", "md5": "0" * 32},
        "timeout": 1,
        "broker": {"host": "127.0.0.1", "port": 1883},
        "waitForEvents": [
            {"cmd": "alarm", "data": {"type": 5, "value": "1"}},
            {"cmd": "connect"},
        ],
        "eventTimeout": 1,
        "duringUpgrade": {"cmd": "getConfig", "data": "sysInfo", "expectedCode": "100002"},
    })

    assert published_commands == ["upgradeFirmware", "getConfig"]
    assert "access_device/v1/event" in subscribed_topics
    assert visual_runner.contains_expected_events(
        result["received"],
        "114C27",
        [{"cmd": "alarm", "data": {"type": 5, "value": "1"}}, {"cmd": "connect"}],
    )
    assert result["duringUpgrade"]["published"]["payload"]["cmd"] == "getConfig"
    assert visual_runner.command_reply_succeeded(result["received"], result["published"]["payload"]["serialNo"])
    assert any(item["payload"].get("code") == "100002" for item in result["duringUpgrade"]["received"] if isinstance(item["payload"], dict))


def test_serial_matching_accepts_device_truncated_serial_no():
    assert serial_matches("8a0a4ce8eafd49ba", "8a0a4ce8ea")
    assert serial_matches("8a0a4ce8ea", "8a0a4ce8eafd49ba")
    assert serial_matches("8a0a4ce8eafd49ba", "8a0a4ce8eafd49ba")
    assert not serial_matches("8a0a4ce8eafd49ba", "5577190d0")


def test_markdown_report_marks_failed_cases_red():
    report = {
        "generatedAt": "2026-07-10T12:00:00",
        "protocol": "mqtt",
        "summary": {"total": 1, "passed": 0, "failed": 1, "noReply": 0},
        "records": [
            {
                "time": "2026/7/10 12:00:00",
                "name": "异常用例",
                "cmd": "control",
                "uuid": "114C27",
                "status": "失败",
                "message": "期望 code=200000，实际 code=000000",
                "elapsedMs": 10,
                "sent": {"topic": "access_device/v1/cmd/114C27", "payload": {}},
                "replyTopic": "access_device/v1/cmd/reply",
                "received": [],
                "broker": {"host": "127.0.0.1", "port": 1883},
            }
        ],
    }

    markdown = render_markdown_report(report)

    assert 'white-space:nowrap;color:#bd2c22;font-weight:700">失败</span>' in markdown
    assert "<li><strong>用例 1：异常用例</strong>" in markdown
    assert "| 原因：期望 code=200000，实际 code=000000</li>" in markdown
    assert "### 用例 1：异常用例" in markdown
    assert "| 序号 | 时间 | 用例 |" not in markdown
    assert "期望 code=200000，实际 code=000000" in markdown
    assert "发送 Topic：access_device/v1/cmd/114C27" in markdown
    assert "期望回复 Topic" not in markdown


def test_markdown_report_shows_success_reason_and_html_safe_case_name():
    report = {
        "generatedAt": "2026-07-10T12:00:00",
        "protocol": "mqtt",
        "summary": {"total": 1, "passed": 1, "failed": 0, "noReply": 0},
        "records": [
            {
                "time": "2026/7/10 12:00:00",
                "name": "查询|应用版本",
                "cmd": "getConfig",
                "uuid": "114C27",
                "status": "成功",
                "message": "code=000000，且已返回应用版本",
                "elapsedMs": 10,
                "sent": {"topic": "access_device/v1/cmd/114C27", "payload": {}},
                "replyTopic": "access_device/v1/cmd/reply",
                "received": [{}],
                "broker": {"host": "127.0.0.1", "port": 1883},
            }
        ],
    }

    markdown = render_markdown_report(report)

    assert "查询|应用版本" in markdown
    assert 'white-space:nowrap;color:#12844a;font-weight:700">成功</span>' in markdown
    assert "成功/失败原因：code=000000，且已返回应用版本" in markdown


def test_mqtt_report_renders_send_and_receive_as_one_ordered_timeline():
    report = {
        "generatedAt": "2026-07-21T12:00:00",
        "protocol": "mqtt",
        "summary": {"total": 1, "passed": 1, "failed": 0, "noReply": 0},
        "records": [{
            "category": "权限",
            "name": "新增密码闭环",
            "cmd": "insertPermission",
            "uuid": "114C27",
            "status": "成功",
            "message": "新增并回查成功",
            "sent": {},
            "received": [],
            "broker": {},
            "timeline": [
                {
                    "kind": "mqtt",
                    "label": "新增密码 123456",
                    "sent": {"topic": "access_device/v1/cmd/114C27", "payload": {"cmd": "insertPermission"}},
                    "replyTopic": "access_device/v1/cmd/reply",
                    "received": [{"payload": {"code": "000000"}}],
                    "elapsedMs": 12,
                },
                {
                    "kind": "mqtt",
                    "label": "查询确认密码 123456",
                    "sent": {"topic": "access_device/v1/cmd/114C27", "payload": {"cmd": "getPermission"}},
                    "replyTopic": "access_device/v1/cmd/reply",
                    "received": [{"payload": {"data": [{"code": "123456"}]}}],
                    "elapsedMs": 9,
                },
                {
                    "kind": "event",
                    "label": "密码 123456：MQTT 密码通行上报",
                    "received": [{"topic": "access_device/v1/event", "payload": {"cmd": "access"}}],
                },
            ],
        }],
    }

    markdown = render_markdown_report(report)
    rendered = render_html_report(report)

    assert "完整执行流程（按实际顺序）" in markdown
    assert "完整执行流程（按实际顺序）" in rendered
    assert markdown.index("步骤 1｜新增密码 123456") < markdown.index("步骤 2｜查询确认密码 123456")
    assert markdown.index("步骤 2｜查询确认密码 123456") < markdown.index("步骤 3｜密码 123456：MQTT 密码通行上报")
    assert "类型：机械臂动作" not in markdown
    assert '"peakLoad": 2.1' not in markdown
    assert '"peakLoad": 2.1' not in rendered
    assert "发送数据（1 条" not in markdown
    assert "<h3>发送数据</h3>" not in rendered
    assert "<h3>接收数据</h3>" not in rendered






def test_wifi_credentials_are_in_ble_config_not_mqtt_config():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    mqtt_config = index_html.split('<section class="mqtt-config panel" id="mqttConfig">', 1)[1].split("</section>", 1)[0]
    ble_config = index_html.split('<section class="ble-config panel hidden" id="bleConfig">', 1)[1].split("</section>", 1)[0]

    assert 'id="wifiSsid"' not in mqtt_config
    assert 'id="wifiPassword"' not in mqtt_config
    assert 'id="wifiSsid"' in ble_config
    assert 'id="wifiPassword"' in ble_config
    assert '<input id="wifiPassword" type="text"' in ble_config
    for field_id in [
        "bleMqttHost",
        "bleMqttPort",
        "bleMqttUsername",
        "bleMqttPassword",
        "bleMqttQos",
        "bleMqttKeepAlive",
        "bleMqttTls",
    ]:
        assert f'id="{field_id}"' in ble_config
    assert "const host = fields.bleMqttHost.value.trim()" in app_js
    assert "mqttPort: Number(fields.bleMqttPort.value || 1883)" in app_js
    assert "mqttUsername: fields.bleMqttUsername.value.trim()" in app_js


def test_ble_page_keeps_connection_resources_without_robot_panel():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")
    mqtt_config = index_html.split('<section class="mqtt-config panel" id="mqttConfig">', 1)[1].split("</section>", 1)[0]

    assert 'class="ble-config-body"' in index_html
    assert 'class="ble-connection-card shared-ble-connection ble-connection-card-primary"' in index_html
    assert 'class="ble-network-card"' in index_html
    assert index_html.index('class="ble-network-card"') > index_html.index('class="ble-connection-card shared-ble-connection ble-connection-card-primary"')
    assert '<details class="ble-network-card" id="bleNetworkPanel">' in index_html
    connection_card = index_html.split('class="ble-connection-card shared-ble-connection ble-connection-card-primary"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert 'class="subsection-title ble-connection-title"' in connection_card
    assert 'class="ble-actions"' in connection_card
    assert 'id="bleScan"' in connection_card
    assert ".ble-connection-title" in styles
    assert "overflow-wrap: anywhere" in styles
    assert ".ble-connection-title .ble-actions" in styles
    assert '<details class="ble-resource-panel panel hidden" id="bleResourcePanel">' in index_html
    assert 'class="ble-resource-grid"' in index_html
    assert 'id="robotConfigGroup"' not in index_html
    assert 'id="robotConfigGroup"' not in mqtt_config
    assert ".ble-config-body" in styles
    assert ".ble-resource-panel[open]" in styles


def test_mqtt_page_uses_grouped_connection_and_collapsible_upgrade_panel():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    assert '<section class="mqtt-config panel" id="mqttConfig">' in index_html
    assert 'class="mqtt-connection-card"' in index_html
    assert 'class="mqtt-connection-fields"' in index_html
    assert '<details class="mqtt-upgrade-panel panel" id="mqttUpgradePanel">' in index_html
    assert 'class="mqtt-upgrade-summary"' in index_html
    assert ".mqtt-upgrade-panel[open]" in styles
    assert 'mqttUpgradePanel: el("mqttUpgradePanel")' in app_js
    assert 'fields.mqttUpgradePanel.classList.toggle("hidden", protocol !== "mqtt")' in app_js


def test_frontend_has_realtime_log_and_ordered_mqtt_timeline():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    assert 'id="eventLog"' in index_html
    assert 'aria-live="polite"' in index_html
    assert 'id="clearEventLog"' in index_html
    assert "function buildMqttTimeline(" in app_js
    assert "function formatMqttTimeline(" in app_js
    assert "logProtocolStepResult(step.label, result)" in app_js
    assert "/api/physical/" not in app_js
    assert "primaryReplyOwnedByPhysical" not in app_js
    assert "selectCaseBaseVerdict(" in app_js
    assert "result.mainRequestExecuted !== false" in app_js


def test_result_detail_omits_redundant_first_frames_and_topic_summary_cards():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    for removed in [
        'id="sentTargetLabel"',
        'id="replyTargetLabel"',
        'id="sentTopic"',
        'id="replyTopic"',
        "首条发送帧",
        "首条返回帧",
        "发送/监听 Topic",
        "期望回复/判断方式",
    ]:
        assert removed not in index_html
        assert removed not in app_js
    assert 'id="sentPayloadLabel"' in index_html
    assert 'fields.sentPayloadLabel.textContent = ble ? "发送帧解析" : "完整执行流程"' in app_js


def test_ble_markdown_code_blocks_render_with_one_dark_text_frame():
    import subprocess

    root = Path(__file__).resolve().parents[1]
    markdown = render_markdown_report({
        "protocol": "ble",
        "generatedAt": "2026-09-23T12:00:00",
        "summary": {"total": 1},
        "records": [{"name": "查询版本", "cmd": "0x01", "status": "成功", "sent": {"payload": {"rawHex": "AA01"}}, "received": []}],
    })
    result = subprocess.run(
        ["node", "--input-type=module", "-e", 'import {marked} from "./web/vendor/marked.esm.js"; process.stdout.write(marked.parse(await new Promise(r=>{let s="";process.stdin.setEncoding("utf8");process.stdin.on("data",c=>s+=c);process.stdin.on("end",()=>r(s));})));'],
        input=markdown,
        text=True,
        encoding="utf-8",
        cwd=root,
        capture_output=True,
        check=True,
    )
    rendered = result.stdout
    assert "### 发送帧解析" in markdown
    assert "<pre><code" in rendered and "AA01" in rendered
    assert rendered.count("<pre>") == 1 and rendered.count("<code") == 1
    cloud_css = (root / "web" / "cloud.css").read_text(encoding="utf-8")
    assert ".markdown-preview pre code {" in cloud_css
    assert "border:0; background:transparent; color:inherit" in cloud_css
    assert ".markdown-preview pre {" in cloud_css and "color:#000" in cloud_css


def test_case_list_shows_editable_danger_badge_and_keeps_safety_metadata_controls():
    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    assert 'item.dangerous ? \'<em class="danger-tag">危险</em>\'' in app_js
    assert "item.dangerous" in app_js
    assert 'if (mode === "normal") return !item.allowInvalid;' in app_js
    assert 'if (mode === "safe") return Boolean(item.defaultSelected);' in app_js
    assert 'id="mqttCustomDangerous"' in index_html and 'id="bleCustomDangerous"' in index_html


def test_report_exports_do_not_open_windows_automatically_and_keep_links():
    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    consistency = (root / "web" / "consistency.mjs").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")
    assert "window.open" not in app_js and "location.replace(response.viewUrl)" not in app_js
    assert "window.open" not in consistency and "location.replace(result.viewUrl)" not in consistency
    assert "if (preview)" not in consistency
    assert "window.open" not in performance
    assert 'link.textContent = "打开 HTML 报告"' in app_js
    assert '"HTML", result.html' in consistency
    assert "showExportedReport(output" in performance
    assert "#sentPayload {\n  background: #f3f5f6;\n  color: #000;\n}" in styles


def test_html_report_is_read_only_static_preview():
    report = {
        "generatedAt": "2026-07-10T12:00:00",
        "protocol": "mqtt",
        "summary": {"total": 1, "passed": 0, "failed": 1, "noReply": 0},
        "records": [{
            "name": "异常<用例>",
            "cmd": "control",
            "uuid": "114C27",
            "status": "失败",
            "message": "期望 code=200000，实际 code=000000",
            "sent": {"payload": {"cmd": "control"}},
            "received": [],
            "broker": {},
        }],
    }

    rendered = render_html_report(report)

    assert "<!doctype html>" in rendered
    assert "异常&lt;用例&gt;" in rendered
    assert "期望 code=200000，实际 code=000000" in rendered
    assert "contenteditable" not in rendered
    assert "<textarea" not in rendered
    assert "<input" not in rendered


def test_reports_build_a_category_directory_and_grouped_sections():
    records = [
        {"category": "配置查询", "name": "查询配置", "status": "成功", "received": [], "sent": {}, "broker": {}},
        {"category": "权限", "name": "查询权限", "status": "失败", "received": [], "sent": {}, "broker": {}},
    ]
    report = {"protocol": "mqtt", "summary": {"total": 2}, "records": records}

    markdown = render_markdown_report(report)
    rendered = render_html_report(report)

    assert "## 目录" in markdown
    assert markdown.count('<details class="report-directory-category">') == 2
    assert "<li><strong>用例 1：查询配置</strong>" in markdown
    assert "<li><strong>用例 1：查询权限</strong>" in markdown
    assert "| 原因：符合用例预期</li>" in markdown
    assert "| 原因：未提供判定说明</li>" in markdown
    assert "## 配置查询" in markdown
    assert "## 权限" in markdown
    assert "<summary><strong>配置查询</strong>（1 条" in markdown
    assert "<summary><strong>权限</strong>（1 条" in markdown
    assert "<summary><strong>用例 1：查询配置</strong>" not in markdown
    assert "### 用例 1：查询配置" in markdown
    assert "### 用例 1：查询权限" in markdown
    assert "成功/失败原因：符合用例预期" in markdown
    assert markdown.count("<details>") == 0
    assert markdown.count("</details>") == 2
    assert '<section class="directory" aria-label="按大类折叠的测试目录">' in rendered
    assert '<details class="category" id="category-1">' in rendered
    assert '<details class="category" id="category-2">' in rendered
    assert '<summary class="category-summary">' in rendered
    assert "成功 1" in rendered
    assert "失败 1" in rendered


def test_ble_report_uses_frames_and_plaintext_without_mqtt_fields():
    report = {
        "generatedAt": "2026-07-16T12:00:00",
        "protocol": "ble",
        "summary": {"total": 1, "passed": 1, "failed": 0, "noReply": 0},
        "records": [{
            "category": "设备信息",
            "name": "查询 MAC",
            "cmd": "0x01",
            "uuid": "114C27",
            "status": "成功",
            "message": "status=0x00，已返回 TLV 0x07",
            "elapsedMs": 10,
            "sent": {"payload": {"command": "0x01", "rawHex": "55 AA 0F 09 00 00 00 30 01 02 00 07 00 04 CF"}},
            "received": [{
                "payload": {
                    "command": "0x01",
                    "status": "0x00",
                    "dataHex": "07 06 11 22 33 44 55 66",
                    "rawHex": "01 00 08 00 07 06 11 22 33 44 55 66",
                    "outerRawHex": "55 AA 0F 10 00 00 00 30 01 00 08 00 07 06 11 22 33 44 55 66 CC",
                    "tlv": [{"tag": "0x07", "length": 6, "valueHex": "11 22 33 44 55 66", "valueText": ""}],
                }
            }],
            "broker": {"host": "127.0.0.1", "port": 1883},
        }],
    }

    markdown = render_markdown_report(report)
    rendered = render_html_report(report)

    assert "MQTT 地址" not in markdown
    assert "MQTT 地址" not in rendered
    assert "发送帧" in markdown
    assert "返回帧" in rendered
    assert "返回帧解析" not in markdown
    assert "返回帧解析" not in rendered
    assert "解析：平台向设备发送查询 MAC指令" in markdown
    assert "完整返回帧:" in markdown
    assert ".case-detail > pre { color: #000; border: 0; }" in rendered
    assert '<details class="category" id="category-1" open>' not in rendered
    assert '<details class="category" id="category-1">' in rendered


def test_ble_report_treats_b0_packet_error_as_failure():
    report = {
        "protocol": "ble",
        "summary": {"total": 1, "passed": 0, "failed": 1, "noReply": 0},
        "records": [{
            "category": "设备恢复",
            "name": "设备重启",
            "cmd": "0xB0",
            "status": "失败",
            "message": "期望 status=0x00，实际 status=0x01",
            "sent": {
                "payload": {
                    "rawHex": "55 AA 0F 0A 00 00 00 30 B0 03 00 01 01 02 B1 CA",
                    "steps": [{
                        "label": "设备重启后重新扫描连接并认证",
                        "status": "ok",
                        "elapsedMs": 10472,
                    }],
                },
            },
            "received": [{
                "payload": {
                    "command": "0xB0",
                    "status": "0x01",
                    "statusText": "数据包错误",
                    "outerRawHex": "55 AA 0F 00 0B 00 00 00 30 B0 01 03 00 01 01 02 B0 CB",
                    "tlv": [{"tag": "0x01", "valueHex": "02"}],
                    "businessLines": ["设备恢复操作：重启设备"],
                },
            }],
        }],
    }

    rendered = render_html_report(report)

    assert "操作确认（status=0x01，以操作回显和实际恢复结果判定）" not in rendered
    assert "设备返回设备重启失败（status=0x01，数据包错误）" in rendered
    assert '<details class="category" id="category-1" open>' not in rendered


def test_ble_page_prefers_backend_business_lines_for_return_meaning():
    root = Path(__file__).resolve().parents[1]
    app = (root / "web" / "app.js").read_text(encoding="utf-8")

    assert "Array.isArray(payload?.businessLines)" in app
    assert "十进制 ${bytes[0]}" not in app
    assert "小端整数 ${bytes.reduce" not in app
    assert 'item?.id === "restore.reboot"' in app
    assert 'item?.id === "restore.factoryConfig"' in app
    assert "result?.upgradeSkipped" in app


def test_mqtt_case_manager_uses_modal_and_supports_single_or_workflow_cases():
    root = Path(__file__).resolve().parents[1]
    app = (root / "web" / "app.js").read_text(encoding="utf-8")
    catalog_module = (root / "web" / "mqtt-case-catalog.mjs").read_text(encoding="utf-8")
    index = (root / "web" / "index.html").read_text(encoding="utf-8")

    for field_id in {
        "mqttOpenCustomCaseDialog",
        "mqttCustomCaseDialog",
        "mqttCloseCustomCaseDialog",
        "mqttCancelCustomCaseDialog",
        "mqttCustomCaseForm",
        "mqttCustomTitle",
        "mqttCustomCategory",
        "mqttCustomCaseType",
        "mqttSingleCaseFields",
        "mqttWorkflowCaseFields",
        "mqttWorkflowSteps",
        "mqttAddWorkflowMainStep",
        "mqttAddWorkflowCleanupStep",
        "mqttCustomCmd",
        "mqttCustomExpectedCode",
        "mqttCustomData",
        "mqttCustomExpectedData",
        "mqttDeleteCaseSelect",
        "mqttDeleteCase",
        "mqttRestoreCaseSelect",
        "mqttRestoreCase",
    }:
        assert f'id="{field_id}"' in index
    assert 'id="mqttCaseManager"' not in index
    suite_start = index.index('id="automationSuiteSwitch"')
    entry_button = index.index('id="mqttOpenCustomCaseDialog"')
    dialog_start = index.index('id="mqttCustomCaseDialog"')
    delete_select = index.index('id="mqttDeleteCaseSelect"')
    assert suite_start < entry_button < dialog_start < delete_select
    assert "删除或恢复 MQTT 用例" in index
    assert "mqttAutomationCustomCaseCatalogV1" in catalog_module
    assert "window.localStorage" in catalog_module
    assert "customCommand: true" in catalog_module
    assert "jsonSubsetMismatches(payload?.data, request.customExpectedData)" in app
    assert "showModal()" in app
    assert 'caseType === "workflow"' in app
    assert "readCustomMqttWorkflowSteps" in app
    assert "deleteSelectedMqttCase" in app
    assert "restoreSelectedMqttCase" in app
    assert "catalog.cases = catalog.cases.filter((item) => item.id !== caseId)" not in app
    assert 'recycleItem({ kind: "case", modelId, transport: "mqtt"' in app
    assert "robotOpenTimeoutTestSeconds" not in app


def test_ble_case_manager_supports_single_workflow_and_platform_storage():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    app = (root / "web" / "app.js").read_text(encoding="utf-8")
    manager = (root / "web" / "ble-case-manager.mjs").read_text(encoding="utf-8")
    catalog = (root / "web" / "ble-case-catalog.mjs").read_text(encoding="utf-8")

    for field_id in {
        "bleOpenCustomCaseDialog", "bleCustomCaseDialog", "bleCustomCaseForm",
        "bleCustomCommand", "bleCustomDataHex", "bleCustomExpectedStatus",
        "bleCustomExpectedDataHex", "bleWorkflowSteps", "bleDeleteCaseSelect",
        "bleRestoreCaseSelect",
    }:
        assert f'id="{field_id}"' in index
    assert 'id="mqttCustomFullSuite"' not in index
    assert 'id="mqttCustomDangerous" type="checkbox" />' in index
    assert 'id="bleCustomFullSuite"' not in index
    assert 'id="bleCustomDangerous" type="checkbox" />' in index
    assert 'requestCatalog("/api/custom-cases/save"' in catalog
    assert "BLE 逻辑闭环至少需要两个主流程步骤" in manager
    assert "customBlePreset" in app
    assert "customExpectedDataHex" in app


def test_embedded_broker_polls_only_while_broker_workspace_is_visible():
    root = Path(__file__).resolve().parents[1]
    broker = (root / "web" / "embedded-broker.mjs").read_text(encoding="utf-8")
    performance = (root / "web" / "workspace-shell.js").read_text(encoding="utf-8")

    assert 'new CustomEvent("platform-workspace-change"' in performance
    assert 'event.detail?.workspace === "embedded-broker"' in broker
    assert "if (!state.active || document.hidden || state.polling) return" in broker
    assert "Date.now() - state.lastStatusAt >= 5000" in broker


def test_custom_mqtt_workflow_stops_main_flow_but_always_runs_cleanup_and_reports_every_step():
    root = Path(__file__).resolve().parents[1]
    app = (root / "web" / "app.js").read_text(encoding="utf-8")

    assert 'const mainSteps = request.customWorkflowSteps.filter((step) => step.phase === "main")' in app
    assert 'const cleanupSteps = request.customWorkflowSteps.filter((step) => step.phase === "cleanup")' in app
    assert 'if (mainFailed)' in app
    assert 'status: "skipped"' in app
    assert 'for (const step of cleanupSteps)' in app
    assert 'if (state.stopRequested) throw new DOMException("用户终止测试", "AbortError")' in app
    assert "executeCustomMqttWorkflowStep" in app
    assert "judgeCustomMqttWorkflow" in app
    assert "buildCustomMqttWorkflowTimeline" in app
    assert "customWorkflowExecutions: executions" in app
    assert "按每步 serialNo 匹配" in app


def test_wifi_performance_keeps_mqtt_blocking_and_concurrency_as_separate_panels():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")

    assert 'id="wifiMqttBlockingPanel"' in index
    assert 'data-performance-run="mqtt-blocking"' in index
    assert 'id="wifiMqttConcurrencyPanel"' in index
    assert 'data-performance-run="mqtt-concurrency"' in index
    assert '"mqtt-blocking": mqttBlockingConfig' in performance
    assert '"mqtt-concurrency": mqttConcurrencyConfig' in performance
    assert 'id="wifiMqttStageRounds"' in index
    assert "stageRounds: Number(byId(\"wifiMqttStageRounds\").value)" in performance
    assert "wifiMqttStageDuration" not in index


def test_wifi_combined_performance_pages_group_configuration_by_purpose():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")

    def panel(panel_id: str) -> str:
        start = index.index(f'id="{panel_id}"')
        return index[start:index.index("</article>", start)]

    stress = panel("wifiStressPanel")
    blocking = panel("wifiMqttBlockingPanel")
    concurrency = panel("wifiMqttConcurrencyPanel")
    stability = panel("wifiStabilityPanel")

    assert all(title in stress for title in ["测试目标与周期", "TCP 满载参数", "Ping 探测参数", "结果判定阈值", "测试记录"])
    assert all(title in blocking for title in ["TCP 满载参数", "Ping 探测参数", "MQTT 连接参数", "MQTT 灌入参数", "测试记录"])
    assert all(title in concurrency for title in ["MQTT 连接参数", "并发模型参数", "结果判定阈值", "测试记录"])
    assert all(title in stability for title in ["测试周期", "MQTT 连接参数", "定时探测参数", "MQTT 结果判定阈值", "测试记录"])
    assert all(value not in stability for value in ["wifiStabilityHost", "wifiStabilityPingSize", "Ping 结果判定阈值"])
    assert "测试不会持续 Ping，也不会发送开锁或落锁" in stability
    assert ".performance-config-groups" in styles
    assert ".performance-config-group legend" in styles


def test_wifi_stress_accepts_and_exports_tcp_device_output():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")

    assert 'id="wifiStressDeviceOutput"' in index
    assert 'deviceOutput: byId("wifiStressDeviceOutput")?.value || ""' in performance
    assert 'if (record.testType === "stress") record.config.deviceOutput = byId("wifiStressDeviceOutput")?.value' in performance


def test_mqtt_blocking_accepts_and_exports_tcp_device_output():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")

    assert 'id="wifiBlockingDeviceOutput"' in index
    assert 'deviceOutput: byId("wifiBlockingDeviceOutput")?.value || ""' in performance
    assert 'if (record.testType === "mqtt-blocking") record.config.deviceOutput = byId("wifiBlockingDeviceOutput")?.value' in performance
    assert 'id="wifiBlockingPingSize"' in index
    assert 'id="wifiBlockingPingCount"' in index
    assert 'id="wifiBlockingCount"' not in index
    assert 'id="wifiBlockingInflight"' not in index
    assert 'mqttCount:' not in performance
    assert '"mqtt-blocking": "正在启动；实时日志将按 MQTT发送、MQTT接收、TCP（电脑端/设备端）、Ping 分类显示"' in performance
    assert '"mqtt-concurrency": "正在启动；实时日志将按并发档位、客户端、MQTT发送、MQTT接收分类显示"' in performance
    assert 'mqttInflight:' not in performance


def test_wifi_start_failure_is_visible_and_validates_rssi_ssid_before_request():
    root = Path(__file__).resolve().parents[1]
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")

    assert 'const message = `启动失败：${error}`' in performance
    assert 'wifiOutput.textContent = appendBoundedText("", [message])' in performance
    assert 'wifiOutput.textContent = appendBoundedText("", [startupMessages[type] || `$ ${payload.command}`])' in performance
    assert "if (controls.message) controls.message.textContent = message" in performance
    assert 'if (!useMultiDevice && config.bleSessionId && !String(config.lockWifiSsid || "").trim())' in performance
    assert 'showWifiStartError(panel, "请填写锁端 WiFi SSID，用于 BLE 扫描采集 RSSI")' in performance
    assert 'byId("wifiLockRssiSsid")?.focus()' in performance
    assert 'intervalInput.id = "wifiLockRssiInterval"' in performance
    assert 'wifiRssiIntervalSeconds: Number(byId("wifiLockRssiInterval")?.value) || 5' in performance


def test_ble_concurrency_page_exposes_only_three_esp32_ports():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")

    assert index.count("data-ble-concurrency-port") == 3
    assert 'id="bleConcurrencyDeviceModel"' not in index
    assert "004（最多 2 路）" not in index and "其他设备（最多 3 路）" not in index
    assert "BLE 多客户端并发压力测试" in index


def test_ble_multi_device_ui_uses_compact_dialog_and_five_device_limit():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")
    multi = (root / "web" / "ble-multi-device.mjs").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")

    assert 'id="openBleMultiDevice"' in index
    ble_toolbar = index[index.index('aria-label="ESP32蓝牙测试公共设置"'):]
    ble_toolbar = ble_toolbar[:ble_toolbar.index("</div></div>")]
    assert 'id="openBleMultiDevice"' not in ble_toolbar
    assert 'id="bleMultiDeviceReservoir" class="hidden"' in index
    ble_control = index[index.index('id="bleMultiDeviceControl"'):index.index("</div>", index.index('id="bleMultiDeviceControl"'))]
    assert 'id="openBleMultiDevice"' in ble_control
    assert 'id="bleMultiDeviceEnabled" type="checkbox" role="switch"' in ble_control
    assert ble_control.index('id="bleMultiDeviceEnabled"') > ble_control.index('id="openBleMultiDevice"')
    assert 'id="openBleMultiDevice" class="multi-device-config-button"' in ble_control
    assert "disabled" in ble_control
    assert "function initBleMultiDevicePlacement()" in performance
    assert 'summary.className = "performance-config-summary ble-multi-mode-summary"' in performance
    assert 'panel.querySelector(":scope > .performance-panel-head")?.after(summary)' in performance
    assert 'if (!panel.querySelector("[data-ble-run]")) return;' in performance
    assert "initBleMultiDevicePlacement();" in performance
    assert 'id="bleMultiDeviceDialog"' in index
    assert "多锁 BLE 并行配置" in index
    assert "data-performance-panel=\"bleMultiDevice" not in index
    assert 'import { initBleMultiDevice } from "./ble-multi-device.mjs"' in performance
    assert "const MAX_DEVICES = 5" in multi
    assert '"/api/performance/ble-multi/start"' in multi
    assert '"/api/performance/ble-multi/poll"' in multi
    assert '"/api/performance/ble-multi/stop"' in multi
    assert "authKey:" in multi
    assert "(window.SMARTLOCK_STORAGE || window.localStorage).setItem(STORAGE_KEY, JSON.stringify(savedDevices))" in multi
    assert '"设备名称"' not in multi
    assert '["设备 SN", "target", "input"]' in multi
    assert 'remove.setAttribute("aria-label", `删除第 ${index} 台设备`)' in multi
    multi_dialog = index[index.index('id="bleMultiDeviceDialog"'):index.index('</dialog>', index.index('id="bleMultiDeviceDialog"'))]
    assert "开始并行测试" not in multi_dialog
    assert "停止全部" not in multi_dialog
    assert "导出汇总报告" not in multi_dialog
    assert 'data-ble-multi-cancel aria-label="不保存并关闭蓝牙多设备并行配置弹窗"' in multi_dialog
    assert "data-ble-multi-save>保存</button>" in multi_dialog
    assert ".ble-multi-dialog .mqtt-case-dialog-foot" in styles
    assert "justify-content: flex-end" in styles
    assert "let savedDevices = safeStoredDevices()" in multi
    assert 'cancelButton.addEventListener("click", () => dialog.close())' in multi
    assert 'saveButton.addEventListener("click", () => { saveRows(); dialog.close(); })' in multi
    assert 'dialog.addEventListener("close", () => { enableAfterSave = false; renderDevices(savedDevices)' in multi
    assert "openButton.disabled = !active || session.running" in multi
    assert "if (!enabled || !savedDevices.length || session.running) return" in multi
    assert "hasConfiguredDevices: () => enabled && savedDevices.length > 0" in multi
    assert "bleMultiController.start(bleConfig(type))" in performance
    assert 'bleSession.mode === "multi"' in performance
    assert "function renderBleMultiResult(panel, record)" in performance
    assert "const completedRecord = record || payload.record || null" in performance
    assert "renderBleMultiResult(bleSession.panel, completedRecord)" in performance
    assert "已保存 ${completedRecord.records?.length || completedRecord.summary?.devicesTotal || 0} 台设备结果" in performance
    assert 'record?.config?.sourceTestType' in performance
    assert "汇总报告已导出" in performance
    assert "deviceReports" not in performance
    assert 'class="ble-stage-grid"' not in index
    assert 'data-ble-metric="scanMs"' not in index
    assert ".ble-stage-grid" not in styles
    assert ".ble-multi-result-stats" in styles
    assert ".ble-multi-result-device" in styles
    remove_style = styles[styles.index(".ble-multi-device-row .ble-multi-remove {"):]
    remove_style = remove_style[:remove_style.index("}")]
    assert "top: 36px" in remove_style


def test_wifi_performance_uses_compact_dialogs_and_multi_device_entry():
    root = Path(__file__).resolve().parents[1]
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    performance = (root / "web" / "performance.mjs").read_text(encoding="utf-8")
    dialogs = (root / "web" / "wifi-performance-dialogs.mjs").read_text(encoding="utf-8")
    multi = (root / "web" / "wifi-multi-device.mjs").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")

    assert 'id="wifiBleConnectionDialog"' in index
    assert 'id="wifiMultiDeviceControl" class="multi-device-mode-control"' in index
    assert 'id="wifiMultiDeviceEnabled" type="checkbox" role="switch"' in index
    wifi_control = index[index.index('id="wifiMultiDeviceControl"'):index.index("</div>", index.index('id="wifiMultiDeviceControl"'))]
    assert wifi_control.index('id="wifiMultiDeviceEnabled"') > wifi_control.index('id="openWifiMultiDevice"')
    assert 'data-wifi-multi-count>单设备 · 0/50</span>' in index
    assert 'id="wifiConfigDialog"' in index
    assert 'id="wifiMultiDeviceDialog"' in index
    assert "同时测试多台可能会影响性能" in index
    assert 'import { initWifiPerformanceDialogs } from "./wifi-performance-dialogs.mjs"' in performance
    assert 'import { initWifiMultiDevice } from "./wifi-multi-device.mjs"' in performance
    assert "performance-dialog-source" in dialogs
    assert 'summaryActions.className = "performance-config-summary-actions"' in dialogs
    assert 'nodes[0].parentElement?.classList.contains("performance-config-groups")' in dialogs
    assert "summaryTarget.before(summary)" in dialogs
    assert "actions.append(multiControl)" in dialogs
    config_dialog = index[index.index('id="wifiConfigDialog"'):index.index('</dialog>', index.index('id="wifiConfigDialog"'))]
    assert 'id="wifiCommonParameterGrid"' not in config_dialog
    assert 'id="wifiCommonParameterGrid"' in index[:index.index('id="wifiConfigDialog"')]
    assert 'performance-thresholds' not in dialogs
    assert 'performance-config-thresholds' in dialogs
    assert ':not(.performance-config-thresholds)' in dialogs
    assert "data-wifi-config-apply>保存</button>" in config_dialog
    assert 'configMessage.textContent = "已保存。"' in dialogs
    assert "const MAX_DEVICES = 50" in multi
    assert '"/api/performance/wifi-multi/start"' in multi
    assert '"/api/performance/wifi-multi/poll"' in multi
    assert '"/api/performance/wifi-multi/stop"' in multi
    assert '[["设备 SN / UUID", "sn", data.sn], ["目标 IP（MQTT 并发/稳定性可留空）", "host", data.host]]' in multi
    assert '!["mqtt-concurrency", "wifi-stability"].includes(config.testType)' in multi
    assert 'data-field=uuid' not in multi
    assert 'sn: String(item?.sn || item?.uuid || "")' in multi
    assert "设备 SN 同时作为 MQTT UUID" in index
    multi_dialog = index[index.index('id="wifiMultiDeviceDialog"'):index.index('</dialog>', index.index('id="wifiMultiDeviceDialog"'))]
    assert "最多 50 台" in multi_dialog
    assert "多锁 WiFi 并行配置" in multi_dialog
    assert "开始并行测试" not in multi_dialog
    assert "停止全部" not in multi_dialog
    assert "导出汇总报告" not in multi_dialog
    assert 'data-wifi-multi-cancel aria-label="不保存并关闭多设备并行配置弹窗"' in multi_dialog
    assert "data-wifi-multi-save>保存</button>" in multi_dialog
    assert ".wifi-multi-dialog .mqtt-case-dialog-foot" in styles
    assert "let savedDevices = storedDevices()" in multi
    assert 'cancelButton.addEventListener("click", () => dialog.close())' in multi
    assert 'saveButton.addEventListener("click", () => { saveRows(); dialog.close(); })' in multi
    assert 'dialog.addEventListener("close", () => { enableAfterSave = false; renderDevices(savedDevices)' in multi
    assert 'input.addEventListener("input", updateCount)' in multi
    assert 'enabledInput.addEventListener("change"' in multi
    assert "openButton.disabled = !active || session.running" in multi
    assert "if (!enabled || !savedDevices.length || session.running) return" in multi
    assert 'active ? `多设备 · ${count}/${MAX_DEVICES}` : `单设备 · ${count}/${MAX_DEVICES}`' in multi
    assert "hasConfiguredDevices: () => enabled && savedDevices.length > 0" in multi
    assert "wifiMultiController.start(config)" in performance
    assert 'wifiSession.mode === "multi"' in performance
    remove_style = styles[styles.index(".wifi-multi-remove {"):]
    remove_style = remove_style[:remove_style.index("}")]
    assert "top: 36px" in remove_style
    row_style = styles[styles.index(".wifi-multi-device-row {"):]
    row_style = row_style[:row_style.index("}")]
    assert "grid-template-columns: repeat(2" in row_style
    assert ":focus-visible" in styles
    assert "flex: 0 1 auto" in styles
    assert "text-overflow: ellipsis" in styles
    assert ".multi-device-config-button:disabled" in styles
