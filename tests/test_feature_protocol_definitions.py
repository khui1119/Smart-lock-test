from automation.feature_protocol_definitions import builtin_feature_definition
from automation.feature_protocol_definitions import _ble_variant
from automation.case_definitions import BLE_PRESETS
from automation.case_definitions import BLE_EVENT_PRESETS, ble_case_ids_for_model
from automation.ble_case_data import BLE_TEST_PASSWORD_TOKENS, hex_text, materialize_ble_test_passwords
from automation.capability_catalog import required_capabilities_for_case
import ble_protocol


class _Capabilities(dict):
    def get(self, key, default=None):
        return super().get(key, "supported")


_PROFILE = type("Profile", (), {"capabilities": _Capabilities()})()


def test_mqtt_sound_operations_are_real_request_and_expected_reply_data():
    definition = builtin_feature_definition("mqtt", "configuration.sound", "001", profile=_PROFILE)
    assert definition["requestTopic"] == "access_device/v1/cmd/{uuid}"
    by_id = {item["id"]: item for item in definition["operationVariants"]}
    assert by_id["setConfig.sound"]["request"]["data"] == {"doorInfo": {"sound": 1}}
    assert by_id["setConfig.soundOff"]["request"]["data"] == {"doorInfo": {"sound": 0}}
    assert by_id["setConfig.sound"]["expectedResponse"]["code"] == "000000"


def test_mqtt_sysinfo_and_doorinfo_queries_are_shown_for_exact_read_capabilities():
    from automation.device_profiles import load_device_profile_catalog

    expected = {
        "battery.level.read": "getConfig.sysInfo",
        "firmware.main.version.read": "getConfig.sysInfo",
        "firmware.subdevice1.version.read": "getConfig.sysInfo",
        "configuration.device_time.read": "getConfig.sysInfo",
        "door.state.read": "getConfig.doorInfo",
        "lock.state.read": "getConfig.doorInfo",
    }
    catalog = load_device_profile_catalog(strict=True)
    for model in ("001", "002"):
        profile = catalog.resolve_model(model).profile
        for feature_id, case_id in expected.items():
            definition = builtin_feature_definition("mqtt", feature_id, model, profile=profile)
            assert [item["id"] for item in definition["operationVariants"]] == [case_id]
            variant = definition["operationVariants"][0]
            assert variant["request"]["cmd"] == "getConfig"
            assert variant["request"]["data"] == case_id.removeprefix("getConfig.")
            assert variant["expectedResponse"]["cmd"] == "getConfig"
            assert "expectedResponse.data" in variant["pendingFields"]


def test_mqtt_read_alias_does_not_bypass_source_case_capability_filter():
    profile = type("Profile", (), {"model_id": "001", "capabilities": _Capabilities({
        "battery.level.read": "supported",
        "configuration.system.read": "unsupported",
    })})()
    definition = builtin_feature_definition("mqtt", "battery.level.read", "001", profile=profile)
    assert definition["operationVariants"] == []


def test_mqtt_generic_command_capabilities_show_only_existing_normal_templates():
    from automation.device_profiles import load_device_profile_catalog
    from automation.feature_protocol_definitions import _profile_cases

    expected = {
        "configuration.write": "setConfig",
        "remote_control.command": "control",
        "firmware.upgrade.command": "upgradeFirmware",
    }
    catalog = load_device_profile_catalog(strict=True)
    for model in ("001", "002"):
        profile = catalog.resolve_model(model).profile
        available = _profile_cases("mqtt", model, profile)
        for feature_id, command in expected.items():
            expected_ids = [case_id for case_id, preset in available
                            if preset.get("cmd", case_id) == command]
            definition = builtin_feature_definition("mqtt", feature_id, model, profile=profile)
            assert [item["id"] for item in definition["operationVariants"]] == expected_ids
            assert expected_ids
            assert all(item["request"]["cmd"] == command for item in definition["operationVariants"])
            assert all(not (preset.get("allowInvalid") or preset.get("caseVariant") == "abnormal")
                       for case_id, preset in available if case_id in expected_ids)


def test_ble_sound_operations_use_tlv_payload_and_expected_success():
    definition = builtin_feature_definition("ble", "configuration.sound", "001", profile=_PROFILE)
    by_id = {item["id"]: item for item in definition["operationVariants"]}
    assert by_id["config.soundOff"]["request"] == {"commandHex": "0x07", "dataHex": "020100"}
    assert by_id["config.soundOn"]["request"] == {"commandHex": "0x07", "dataHex": "020101"}
    assert by_id["config.querySound"]["request"]["dataHex"] == "0200", "query operation remains available"
    assert by_id["config.soundOn"]["expectedResponse"]["statusHex"] == "0x00"


def test_other_ble_operation_uses_builder_and_preserves_explicit_expected_fields():
    variant = _ble_variant("devInfo.queryStatus", BLE_PRESETS["devInfo.queryStatus"])
    frame = ble_protocol.build_case_request(BLE_PRESETS["devInfo.queryStatus"], {})
    assert variant["request"]["dataHex"] == frame.data.hex().upper()
    explicit = _ble_variant("custom.case", {"command": 9, "dataHex": "AABB", "expectedStatus": "0x04",
                                              "expectedDataHex": "FF", "responseCommand": 10})
    assert explicit["expectedResponse"] == {"commandHex": "0x0A", "statusHex": "0x04", "dataHex": "FF"}


def test_dynamic_ble_password_preview_keeps_frame_bytes_and_marks_hex_variable():
    variant = _ble_variant("whitelist.addPassword", BLE_PRESETS["whitelist.addPassword"])
    data_hex = variant["request"]["dataHex"]
    assert "${testPassword.primary.hex}" in data_hex
    assert hex_text(BLE_TEST_PASSWORD_TOKENS["primary"]) not in data_hex
    assert "request.dataHex" in variant["pendingFields"]


def test_ble_whitelist_and_access_queries_preserve_static_hex_and_password_roles():
    cases = {case_id: preset for case_id, preset in BLE_PRESETS.items()
             if case_id.startswith("whitelist.") or case_id.startswith("access.queryPassword")}
    passwords = {role: str(100000 + index) for index, role in enumerate(BLE_TEST_PASSWORD_TOKENS)}
    assert cases
    for case_id, preset in cases.items():
        variant = _ble_variant(case_id, preset)
        roles = [role for role, token in BLE_TEST_PASSWORD_TOKENS.items()
                 if hex_text(token) in preset.get("dataHex", "")]
        frame = ble_protocol.build_case_request(preset, {})
        actual_hex = frame.data.hex().upper()
        template_hex = variant["request"]["dataHex"]
        if roles:
            for role in roles:
                marker = f"${{testPassword.{role}.hex}}"
                assert marker in template_hex
                template_hex = template_hex.replace(marker, hex_text(passwords[role]))
            materialized = materialize_ble_test_passwords(preset, {"testPasswords": passwords})
            expected_hex = ble_protocol.build_case_request(materialized, {}).data.hex().upper()
            assert template_hex == expected_hex
            assert "request.dataHex" in variant["pendingFields"]
        else:
            assert template_hex == actual_hex
            assert "request.dataHex" not in variant.get("pendingFields", [])
    assert _ble_variant("whitelist.queryAllPasswords", cases["whitelist.queryAllPasswords"])["request"]["dataHex"] == "00000000"


def test_ble_special_and_resource_operations_remain_pending_without_fabricated_frames():
    any_event = _ble_variant("event.any", {"command": -1, "direction": "event", "title": "任意上报"})
    assert any_event["request"] is None
    assert any_event["expectedResponse"] is None
    assert "request" in any_event["pendingFields"]
    resource = _ble_variant("resource.queryResume", {"command": 0xA3, "control": 0, "resourceFlow": True})
    assert resource["request"] == {"commandHex": "0xA3"}
    assert resource["expectedResponse"] == {}, "resource control steps have no inferred success status"
    assert "request.dataHex" in resource["pendingFields"]
    assert "expectedResponse" in resource["pendingFields"]
    invalid_command = _ble_variant("custom.invalid", {"command": 0x100})
    assert invalid_command["request"] is None


def test_all_visible_builtin_ble_feature_definitions_resolve_offline():
    all_presets = {**BLE_PRESETS, **BLE_EVENT_PRESETS}
    total_visible_cases = 0
    total_variants = 0
    for model_id in ("001", "002", "K004", "004_FP"):
        visible_ids = ble_case_ids_for_model(model_id)
        feature_ids = {feature for case_id in visible_ids
                       for feature in required_capabilities_for_case("ble", case_id)}
        profile = type("Profile", (), {"model_id": model_id, "capabilities": _Capabilities()})()
        for feature_id in feature_ids:
            definition = builtin_feature_definition("ble", feature_id, model_id, profile=profile)
            variants = definition["operationVariants"]
            total_variants += len(variants)
            for variant in variants:
                assert isinstance(variant.get("request"), (dict, list)) or variant.get("request") is None
                assert isinstance(variant.get("expectedResponse"), (dict, list)) or variant.get("expectedResponse") is None
                if variant["id"] in all_presets:
                    total_visible_cases += 1
    assert total_visible_cases > 0
    assert total_variants >= total_visible_cases
