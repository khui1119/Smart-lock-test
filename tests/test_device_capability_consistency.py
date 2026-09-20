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

def test_001_and_002_tamper_is_hidden_and_blocked_for_all_aliases(monkeypatch):
    import json
    import subprocess
    from pathlib import Path
    from types import SimpleNamespace
    from automation import ble_runtime
    from automation.case_definitions import BLE_PRESETS, COMMAND_PRESETS
    from automation.device_profile_service import device_profile_catalog_payload

    catalog = load_device_profile_catalog(strict=True)
    affected = {key: preset for key, preset in {**BLE_PRESETS, **COMMAND_PRESETS}.items()
                if set(preset['requiredCapabilities']) & {'configuration.alerts', 'event.tamper'}}
    assert {'config.queryAlerts', 'config.alertsOff', 'config.alertsOn', 'event.alarm.tamper'} <= affected.keys()
    for alias in ('001', 'L001', '002', 'L002'):
        profile = catalog.resolve_model(alias).profile
        for preset in affected.values():
            assert not evaluate_required_capabilities(profile, preset['requiredCapabilities']).allows_execution
    for model in ('004_FP', 'K004'):
        profile = catalog.resolve_model(model).profile
        assert evaluate_required_capabilities(profile, ['configuration.alerts', 'event.tamper']).allows_execution
    for manufacturer in (2, 4):
        monkeypatch.setitem(ble_runtime.BLE_SESSIONS, 'no-tamper', SimpleNamespace(manufacturer_id=manufacturer))
        for case in ('config.queryAlerts', 'config.alertsOff', 'config.alertsOn'):
            result = ble_runtime.run_ble_visual_case_with_profile({'caseId':case,'sessionId':'no-tamper','modelId':'004_FP'})
            assert result['sent'] is False
            assert result['eligibility']['status'] == 'not-supported'
    script = """
import fs from 'node:fs';import assert from 'node:assert/strict';
import {evaluateCaseCapabilities} from './web/device-profile-domain.mjs';
const {cases,profiles}=JSON.parse(fs.readFileSync(0,'utf8'));
for(const profile of profiles.filter(p=>['001','002'].includes(p.modelId)))
 for(const item of cases) assert.equal(evaluateCaseCapabilities(item,profile).status,'not-supported');
"""
    result = subprocess.run(['node','--input-type=module','-e',script],
        input=json.dumps({'cases':list(affected.values()),'profiles':device_profile_catalog_payload()['profiles']}),
        cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,encoding='utf-8')
    assert result.returncode == 0,result.stderr

def test_wifi_firmware_upgrade_is_mqtt_only_for_all_published_models():
    from automation.ble_profiles import ble_firmware_resource_supported
    from automation.case_definitions import BLE_PRESETS, COMMAND_PRESETS
    catalog = load_device_profile_catalog(strict=True)
    assert 'resource.type1.full' not in BLE_PRESETS
    wifi = COMMAND_PRESETS['upgradeFirmware.wifi']
    assert CAPABILITIES['firmware.wifi.upgrade'].scope == 'mqtt'
    for model in ('001', 'L001', '002', 'L002', '004_FP', 'K004'):
        assert not ble_firmware_resource_supported(1, model)
        profile = catalog.resolve_model(model).profile
        assert evaluate_required_capabilities(profile, wifi['requiredCapabilities']).allows_execution
