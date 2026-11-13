from automation.capability_catalog import CAPABILITIES, CAPABILITY_GROUPS
from automation.case_definitions import (
    BLE_EVENT_PRESETS,
    BLE_PRESETS,
    COMMAND_PRESETS,
)
from automation.device_profile_service import (
    device_profile_catalog_payload,
    preview_device_profile,
)
from automation.device_profiles import load_device_profile_catalog


def test_catalog_has_nine_business_groups_and_api_case_counts():
    payload = device_profile_catalog_payload()
    catalog = payload["capabilityCatalog"]

    assert len(CAPABILITY_GROUPS) == 9
    assert len(catalog["groups"]) == 9
    assert {item["id"] for item in catalog["capabilities"]} == set(CAPABILITIES)
    assert all(
        {"id", "groupId", "label", "scope", "affectedCaseCount", "caseCounts"}
        <= set(item)
        for item in catalog["capabilities"]
    )
    assert all(
        item["affectedCaseCount"]
        == item["caseCounts"]["mqtt"] + item["caseCounts"]["ble"]
        for item in catalog["capabilities"]
    )
    password_create = next(
        item
        for item in catalog["capabilities"]
        if item["id"] == "credential.password.create"
    )
    assert password_create["affectedCaseCount"] > 0


def test_every_current_mqtt_and_ble_case_has_valid_capability_bindings():
    catalogs = {
        "mqtt": COMMAND_PRESETS,
        "ble": BLE_PRESETS,
        "ble-events": BLE_EVENT_PRESETS,
    }

    for presets in catalogs.values():
        for case_id, preset in presets.items():
            required = preset.get("requiredCapabilities")
            assert required, case_id
            assert set(required) <= set(CAPABILITIES), case_id

    assert len(COMMAND_PRESETS) == 128
    assert len(BLE_PRESETS) >= 21
    assert len(BLE_EVENT_PRESETS) == 3


def test_normal_and_abnormal_variants_reuse_product_capabilities():
    expected = ["credential.password.create"]
    assert COMMAND_PRESETS["insertPermission.password"]["requiredCapabilities"] == expected
    assert COMMAND_PRESETS["insertPermission.password.duplicate"]["requiredCapabilities"] == expected


def test_multifunction_cases_declare_every_dependency():
    combined = COMMAND_PRESETS["insertPermission.password.combined"][
        "requiredCapabilities"
    ]
    assert combined == [
        "credential.password.create",
        "credential.constraint.effective_time",
        "credential.constraint.count",
        "credential.constraint.period1",
        "credential.constraint.period2",
        "credential.constraint.period3",
        "credential.constraint.week",
        "credential.constraint.combined",
    ]
    assert BLE_PRESETS["config.queryTimeSettings"]["requiredCapabilities"] == [
        "configuration.device_time.read",
        "configuration.timezone",
        "configuration.ble_advertising",
        "configuration.open_timeout",
    ]
    assert (
        "configuration.device_time.write"
        not in BLE_PRESETS["config.queryAllSettings"]["requiredCapabilities"]
    )
    assert BLE_PRESETS["config.setTimezoneEast8"]["requiredCapabilities"] == [
        "configuration.timezone"
    ]


def test_baseline_and_existing_profiles_cover_the_complete_catalog():
    payload = device_profile_catalog_payload()
    templates = {template["modelId"]: template for template in payload["templates"]}
    assert set(templates) >= {
        "001", "002", "004_FP", "K004", "BLANK_PROFILE"
    }
    blank = templates["BLANK_PROFILE"]
    assert blank["capabilities"] == {}
    for profile in payload["profiles"]:
        if profile["lifecycleStatus"] != "published":
            continue
        template = templates[profile["modelId"]]
        assert template["profileVersion"] == profile["profileVersion"]
        assert template["capabilities"] == profile["capabilities"]
        # Migration facts apply to built-in models, not user-published protocols.
        if profile['modelId'] not in {'001', '002', '004_FP', 'K004'}:
            continue
        assert profile["profileVersion"] == "5"
        assert profile["actor"] == ("migration:no_tamper_001_002_v5" if profile["modelId"] in {"001", "002"} else "migration:auto_calibration_v4")
        assert set(profile["capabilities"]) == set(CAPABILITIES)
        expected_overrides = {"credential.nfc": "unsupported"}
        if profile["modelId"] in {"001", "002"}:
            expected_overrides.update({"configuration.alerts": "unsupported", "event.tamper": "unsupported"})
        if profile["modelId"] == "002":
            expected_overrides["device.binding.write"] = "unsupported"
            expected_overrides["calibration.auto"] = "supported"
        if profile["modelId"] in {"004_FP", "K004"}:
            expected_overrides["configuration.ble_advertising.write"] = "unsupported"
        if profile["modelId"] == "004_FP":
            expected_overrides["resource.type2"] = "unsupported"
        assert profile["capabilityOverrides"] == expected_overrides


def test_nfc_is_not_supported_by_every_current_published_model():
    catalog = load_device_profile_catalog(strict=True)

    for model_id in ("001", "002", "004_FP", "K004"):
        resolution = catalog.resolve_model(model_id)
        decision = catalog.evaluate_required_capabilities(
            resolution.profile, ["credential.nfc"]
        )
        assert decision.outcome == "not-supported"
        assert decision.allows_execution is False


def test_no_clock_profile_keeps_plain_and_count_passwords_independent():
    unsupported = {
        "configuration.device_time.write": "unsupported",
        "credential.constraint.effective_time": "unsupported",
        "credential.constraint.period1": "unsupported",
        "credential.constraint.period2": "unsupported",
        "credential.constraint.period3": "unsupported",
        "credential.constraint.week": "unsupported",
        "credential.constraint.combined": "unsupported",
    }
    result = preview_device_profile(
        {
            "draft": {
                "modelId": "NO_CLOCK",
                "displayName": "NO_CLOCK",
                "templateId": "001",
                "templateVersion": "5",
                "manufacturerIds": [],
                "capabilityOverrides": unsupported,
            }
        }
    )
    impacts = {
        (item["protocol"], item["caseId"]): item
        for item in result["caseImpacts"]
    }

    assert impacts[("mqtt", "insertPermission.password")]["status"] == "allowed"
    assert impacts[("mqtt", "insertPermission.password.count")]["status"] == "allowed"
    assert (
        impacts[("mqtt", "insertPermission.password.effectiveTime")]["status"]
        == "not-supported"
    )
    assert (
        impacts[("mqtt", "insertPermission.password.combined")]["status"]
        == "not-supported"
    )
    assert impacts[("mqtt", "setConfig.sysTime")]["status"] == "not-supported"
    assert impacts[("ble", "config.setTime")]["status"] == "not-supported"
    assert impacts[("ble", "config.queryTime")]["status"] == "allowed"
