"""Offline consistency checks for the published device capability catalog."""

from automation.case_definitions import list_ble_cases
from automation.capability_catalog import CAPABILITIES
from automation.device_profiles import (
    evaluate_required_capabilities,
    load_device_profile_catalog,
)


def test_every_visible_ble_case_has_declared_required_capabilities():
    cases = list_ble_cases()
    assert cases
    assert all(case.get("requiredCapabilities") for case in cases)
    assert all(
        capability in CAPABILITIES
        for case in cases
        for capability in case["requiredCapabilities"]
    )


def test_every_published_profile_uses_only_catalog_capabilities():
    catalog = load_device_profile_catalog()
    for profile in catalog.list_published():
        assert set(profile.capabilities) <= set(CAPABILITIES)


def test_broadcast_interval_query_and_write_are_separate_capabilities():
    cases = {case["id"]: case for case in list_ble_cases()}
    assert cases["config.queryBleAdvertise"]["requiredCapabilities"] == [
        "configuration.ble_advertising"
    ]
    assert cases["config.setBleAdvertise"]["requiredCapabilities"] == [
        "configuration.ble_advertising.write"
    ]

    catalog = load_device_profile_catalog()
    expected_write = {"001": True, "002": True, "004_FP": False, "K004": False}
    for model_id, write_allowed in expected_write.items():
        profile = catalog.get_profile(model_id)
        assert profile is not None
        assert evaluate_required_capabilities(
            profile, cases["config.queryBleAdvertise"]["requiredCapabilities"]
        ).allows_execution
        result = evaluate_required_capabilities(
            profile, cases["config.setBleAdvertise"]["requiredCapabilities"]
        )
        assert result.allows_execution is write_allowed


def test_unknown_model_is_blocked_for_visible_ble_cases():
    catalog = load_device_profile_catalog()
    assert catalog.get_profile("unpublished-model") is None
    result = evaluate_required_capabilities(None, ["configuration.ble_advertising"])
    assert not result.allows_execution
    assert result.reason == "published profile is missing"
    assert result.evidence[0].reason == "no published profile is available"
