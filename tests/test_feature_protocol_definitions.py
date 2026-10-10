from automation.feature_protocol_definitions import builtin_feature_definition


class _Capabilities(dict):
    def get(self, key, default=None):
        return super().get(key, "supported")


_PROFILE = type("Profile", (), {"capabilities": _Capabilities()})()


def test_mqtt_definition_keeps_all_normal_operations_and_marks_samples():
    definition = builtin_feature_definition("mqtt", "configuration.sound", "001", profile=_PROFILE)
    assert isinstance(definition["requestTopic"], str)
    assert definition["requestTopic"] == "access_device/v1/cmd/{uuid}"
    operations = definition["requestParameters"]["operations"]
    ids = {item["caseId"] for item in operations}
    assert {"setConfig.sound", "setConfig.soundOff"} <= ids
    assert not any("Invalid" in item["caseId"] or item["caseId"].endswith(".empty") for item in operations)
    assert all(item["example"] for item in operations)
    assert "protocolCommon" in definition["responseParameters"]


def test_ble_definition_has_independent_frame_fields_and_all_matching_cases():
    definition = builtin_feature_definition("ble", "device.status.read", "001", profile=_PROFILE)
    assert "bleRequest" in definition and "requestParameters" not in definition
    assert definition["bleRequest"]["frame"]["inner"]["command"] == "uint8"
    assert definition["bleRequest"]["frame"]["inner"]["headerHex"] == ""
    assert definition["bleRequest"]["frame"]["outer"]["commandHex"] == "0x0F"
    assert all(item["example"] for item in definition["bleRequest"]["operations"])
    assert len(definition["bleRequest"]["operations"]) > 1
    assert all("commandHex" in item for item in definition["bleRequest"]["operations"])
    assert "status" in definition["bleResponse"]["frame"]["inner"]


def test_unmapped_feature_and_unsupported_model_remain_unknown():
    assert builtin_feature_definition("ble", "feature.without.cases", "001", profile=_PROFILE)["bleRequest"]["operations"] == []
    assert builtin_feature_definition("mqtt", "configuration.sound", "K004", profile=_PROFILE)["requestParameters"]["operations"] == []
