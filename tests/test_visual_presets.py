import json

from mqtt_protocol import WRITABLE_CONFIG_KEYS, cmd_request
from mqtt_visual_runner import COMMAND_PRESETS


def flatten_config_data(data):
    items = {}
    for section, value in data.items():
        if isinstance(value, dict):
            for key, child_value in value.items():
                items[f"{section}.{key}"] = child_value
        else:
            items[section] = value
    return items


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
        "doorInfo.alerts": {0, 1},
    }
    actual = {key: set() for key in expected}

    for preset in COMMAND_PRESETS.values():
        if (preset.get("cmd") or "") != "setConfig" or preset.get("allowInvalid"):
            continue
        for key, value in flatten_config_data(preset["data"]).items():
            if key in actual:
                actual[key].add(value)

    assert actual == expected


def test_insert_permission_presets_only_keep_password_strings():
    insert_presets = {
        key: preset
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "insertPermission"
    }

    assert sorted(insert_presets) == [
        "insertPermission.empty",
        "insertPermission.object",
        "insertPermission.password",
        "insertPermission.password.batchA",
        "insertPermission.password.batchB",
        "insertPermission.password.count",
        "insertPermission.password.effectiveTime",
        "insertPermission.password.period",
        "insertPermission.password.week",
    ]
    for preset in insert_presets.values():
        if preset.get("allowInvalid"):
            continue
        assert isinstance(preset["data"], str)
        cmd_request("insertPermission", "114C27", preset["data"])


def test_periodic_password_permission_variants_are_json_strings_for_password_type():
    expected = {
        "insertPermission.password.effectiveTime": (1, "654321"),
        "insertPermission.password.count": (4, "654322"),
        "insertPermission.password.period": (2, "654323"),
        "insertPermission.password.week": (3, "654324"),
    }

    for key, (interval_type, code) in expected.items():
        parsed = json.loads(COMMAND_PRESETS[key]["data"])
        assert parsed["code"] == code
        assert parsed["type"] == 0
        assert parsed["timeInterval"]["type"] == interval_type


def test_get_permission_presets_cover_paging_filters_and_negative_shapes():
    expected = {
        "getPermission",
        "getPermission.byType",
        "getPermission.byCode",
        "getPermission.byPeriodicCode",
        "getPermission.byCountCode",
        "getPermission.byPeriodCode",
        "getPermission.byWeekCode",
        "getPermission.codeNotFound",
        "getPermission.typeNfc",
        "getPermission.codeAndType",
        "getPermission.codeEmpty",
        "getPermission.missingPage",
        "getPermission.missingSize",
        "getPermission.missingPageSize",
        "getPermission.pageEmpty",
        "getPermission.sizeEmpty",
        "getPermission.typeInvalid",
    }
    actual = {
        key
        for key, preset in COMMAND_PRESETS.items()
        if (preset.get("cmd") or key) == "getPermission"
    }

    assert expected <= actual
    for key in expected - {
        "getPermission.codeEmpty",
        "getPermission.missingPage",
        "getPermission.missingSize",
        "getPermission.missingPageSize",
        "getPermission.pageEmpty",
        "getPermission.sizeEmpty",
        "getPermission.typeInvalid",
    }:
        cmd_request("getPermission", "114C27", COMMAND_PRESETS[key]["data"])
    for key in {
        "getPermission.codeEmpty",
        "getPermission.missingPage",
        "getPermission.missingSize",
        "getPermission.missingPageSize",
        "getPermission.pageEmpty",
        "getPermission.sizeEmpty",
        "getPermission.typeInvalid",
    }:
        assert COMMAND_PRESETS[key]["allowInvalid"] is True


def test_command_presets_cover_positive_and_negative_shapes():
    expected = {
        "getConfig.empty",
        "getConfig.unknown",
        "getConfig.invalidType",
        "setConfig.openTimeoutZero",
        "setConfig.soundOff",
        "setConfig.unlockOff",
        "setConfig.lockOff",
        "setConfig.keyboardOff",
        "setConfig.alertsOff",
        "setConfig.multiSwitch",
        "setConfig.unsupportedDeviceName",
        "setConfig.unsupportedOpenMode",
        "setConfig.emptyData",
        "setConfig.invalidType",
        "setConfig.tooDeepKey",
        "delPermission.batch",
        "delPermission.notFound",
        "delPermission.empty",
        "delPermission.invalidType",
        "clearPermission.withData",
        "control.invalidCommand",
        "control.missingCommand",
        "control.invalidType",
        "upgradeFirmware.invalidType",
        "upgradeFirmware.invalidUrl",
        "upgradeFirmware.invalidMd5",
        "upgradeFirmware.missingUrl",
    }

    assert expected <= set(COMMAND_PRESETS)
    for key in {
        "getConfig.invalidType",
        "setConfig.unsupportedDeviceName",
        "setConfig.unsupportedOpenMode",
        "setConfig.emptyData",
        "setConfig.invalidType",
        "setConfig.tooDeepKey",
        "delPermission.empty",
        "delPermission.invalidType",
        "clearPermission.withData",
        "control.invalidCommand",
        "control.missingCommand",
        "control.invalidType",
        "upgradeFirmware.invalidType",
        "upgradeFirmware.invalidUrl",
        "upgradeFirmware.invalidMd5",
        "upgradeFirmware.missingUrl",
    }:
        assert COMMAND_PRESETS[key]["allowInvalid"] is True
