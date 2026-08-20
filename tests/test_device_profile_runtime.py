from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import mqtt_visual_runner as visual_runner
import pytest
from automation import ble_runtime, reporting
from automation import device_profile_service
from automation.device_profiles import (
    DeviceProfileCatalog,
    ProfileError,
    load_device_profile_catalog,
)


ROOT = Path(__file__).resolve().parents[1]


def test_mqtt_gate_blocks_missing_model_before_transport(monkeypatch):
    monkeypatch.setattr(
        visual_runner,
        "run_mqtt_case",
        lambda _request: (_ for _ in ()).throw(AssertionError("transport called")),
    )

    result = visual_runner.run_mqtt_case_with_profile(
        {"caseId": "getConfig.sysInfo", "cmd": "getConfig"}
    )

    assert result["ok"] is False
    assert result["sent"] is False
    assert result["status"] == "blocked"
    assert result["eligibility"]["source"] == "manual"


def test_mqtt_gate_uses_published_profile_and_server_case_requirements(monkeypatch):
    preset = dict(visual_runner.COMMAND_PRESETS["getConfig.sysInfo"])
    preset["requiredCapabilities"] = ["resource.type2"]
    monkeypatch.setitem(
        visual_runner.COMMAND_PRESETS,
        "getConfig.sysInfo",
        preset,
    )
    monkeypatch.setattr(
        visual_runner,
        "run_mqtt_case",
        lambda _request: (_ for _ in ()).throw(AssertionError("transport called")),
    )

    result = visual_runner.run_mqtt_case_with_profile(
        {
            "caseId": "getConfig.sysInfo",
            "cmd": "getConfig",
            "modelId": "004_FP",
            "requiredCapabilities": [],
        }
    )

    assert result["ok"] is False
    assert result["sent"] is False
    assert result["status"] == "not-supported"
    assert result["eligibility"]["modelId"] == "004_FP"
    assert result["eligibility"]["profileVersion"] == "2"
    assert result["eligibility"]["requiredCapabilities"] == ["resource.type2"]


def test_mqtt_gate_attaches_backend_profile_evidence_on_allowed_case(monkeypatch):
    monkeypatch.setattr(
        visual_runner,
        "run_mqtt_case",
        lambda _request: {"ok": True, "received": []},
    )

    result = visual_runner.run_mqtt_case_with_profile(
        {
            "caseId": "getConfig.sysInfo",
            "cmd": "getConfig",
            "modelId": "001",
        }
    )

    assert result["ok"] is True
    assert result["eligibility"]["status"] == "allowed"
    assert result["eligibility"]["source"] == "manual"
    assert result["profileEvidence"]["profile"]["version"] == "2"


def test_mqtt_follow_up_requests_keep_originating_case_id():
    app_js = ROOT.joinpath("web", "app.js").read_text(encoding="utf-8")
    for function_name in (
        "function buildPhysicalMqttRequest",
        "function buildAdHocRequest",
    ):
        start = app_js.index(function_name)
        end = app_js.index("\n}\n", start) + 2

        assert "caseId:" in app_js[start:end]

    ad_hoc_calls = [
        line for line in app_js.splitlines()
        if "buildAdHocRequest(" in line
        and not line.lstrip().startswith("function ")
    ]
    assert ad_hoc_calls
    assert all(", request)" in line for line in ad_hoc_calls)


def test_mqtt_gate_applies_fine_grained_profile_difference_before_transport(
    monkeypatch,
):
    document = load_device_profile_catalog().to_dict()
    published = document["profiles"][0]["published"]
    published["capabilityOverrides"][
        "configuration.device_time.write"
    ] = "unsupported"
    published["finalCapabilities"][
        "configuration.device_time.write"
    ] = "unsupported"
    catalog = DeviceProfileCatalog.from_document(document, strict=True)
    sent = []
    monkeypatch.setattr(
        device_profile_service,
        "load_device_profile_catalog",
        lambda strict=True: catalog,
    )

    blocked = device_profile_service.run_mqtt_case_with_profile(
        {"caseId": "setConfig.sysTime", "modelId": "001"},
        lambda request: sent.append(request) or {"ok": True},
    )
    allowed = device_profile_service.run_mqtt_case_with_profile(
        {"caseId": "insertPermission.password.count", "modelId": "001"},
        lambda request: sent.append(request) or {"ok": True},
    )

    assert blocked["status"] == "not-supported"
    assert blocked["sent"] is False
    assert blocked["eligibility"]["requiredCapabilities"] == [
        "configuration.device_time.write"
    ]
    assert allowed["ok"] is True
    assert len(sent) == 1


def test_ble_gate_uses_session_manufacturer_not_request_model(monkeypatch):
    session = SimpleNamespace(manufacturer_id=0x0015)
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["profile-gate"] = session
    monkeypatch.setattr(
        ble_runtime,
        "run_ble_visual_case",
        lambda _request: (_ for _ in ()).throw(AssertionError("transport called")),
    )
    try:
        result = ble_runtime.run_ble_visual_case_with_profile(
            {
                "sessionId": "profile-gate",
                "caseId": "resource.type2.full",
                "modelId": "001",
                "deviceType": "L001",
            }
        )
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("profile-gate", None)

    assert result["ok"] is False
    assert result["sent"] is False
    assert result["status"] == "not-supported"
    assert result["eligibility"]["modelId"] == "004_FP"
    assert result["eligibility"]["source"] == "broadcast"
    assert result["eligibility"]["manufacturerId"] == 0x0015


def test_ble_gate_blocks_unknown_manufacturer_before_transport(monkeypatch):
    session = SimpleNamespace(manufacturer_id=0x7777)
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["unknown-profile"] = session
    monkeypatch.setattr(
        ble_runtime,
        "run_ble_visual_case",
        lambda _request: (_ for _ in ()).throw(AssertionError("transport called")),
    )
    try:
        result = ble_runtime.run_ble_visual_case_with_profile(
            {"sessionId": "unknown-profile", "caseId": "restore.reboot"}
        )
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("unknown-profile", None)

    assert result["ok"] is False
    assert result["sent"] is False
    assert result["status"] == "blocked"


def test_unknown_ble_model_preserves_broadcast_manufacturer_id():
    parsed = ble_runtime.parse_smartlock_manufacturer_data(
        {0x0FAA: bytes.fromhex("777731323334353630")}
    )

    assert parsed["isKoodle"] is True
    assert parsed["isSmartLock"] is False
    assert parsed["manufacturerId"] == 0x7777
    assert parsed["deviceType"] == "other"


def test_published_profile_makes_new_manufacturer_id_scannable(monkeypatch):
    profile = SimpleNamespace(model_id="007")
    resolution = SimpleNamespace(blocked=False, profile=profile)
    catalog = SimpleNamespace(
        resolve_manufacturer=lambda manufacturer_id: (
            resolution if manufacturer_id == 0x7777 else None
        )
    )
    monkeypatch.setattr(
        ble_runtime,
        "load_device_profile_catalog",
        lambda strict=True: catalog,
    )

    parsed = ble_runtime.parse_smartlock_manufacturer_data(
        {0x0FAA: bytes.fromhex("777731323334353630")}
    )

    assert parsed["isSmartLock"] is True
    assert parsed["manufacturerId"] == 0x7777
    assert parsed["deviceType"] == "007"
    assert parsed["sn"] == "123456"


def test_report_profile_evidence_text_is_traceable():
    text = reporting.profile_evidence_text(
        {
            "eligibility": {
                "status": "blocked",
                "modelId": "007",
                "profileVersion": "3",
                "source": "manual",
                "resultStatuses": ["not-supported", "blocked"],
                "capabilityDecisions": [
                    {"capability": "resource.type2", "status": "unknown"}
                ],
                "reasons": ["能力未确认"],
            }
        }
    )

    assert "型号=007" in text
    assert "Profile版本=3" in text
    assert "resource.type2=unknown" in text
    assert "能力未确认" in text
    assert "not-supported + blocked" in text


def test_mqtt_physical_start_is_blocked_before_runtime(monkeypatch):
    started = False

    def start_runtime(_request):
        nonlocal started
        started = True
        return {"ok": True}

    result = device_profile_service.start_physical_case_with_profile(
        {"caseId": "control.reboot", "eventTransport": "mqtt"},
        start_runtime,
    )

    assert result["status"] == "blocked"
    assert result["sent"] is False
    assert started is False


def test_ble_physical_start_uses_session_manufacturer_gate(monkeypatch):
    started = False
    session = SimpleNamespace(manufacturer_id=0x7777)
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["physical-profile-gate"] = session

    def start_runtime(_request):
        nonlocal started
        started = True
        return {"ok": True}

    try:
        result = device_profile_service.start_physical_case_with_profile(
            {
                "caseId": "control.door.physical",
                "sessionId": "physical-profile-gate",
                "scenario": "bleRemoteDoor",
                "eventTransport": "ble",
                "modelId": "001",
            },
            start_runtime,
        )
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("physical-profile-gate", None)

    assert result["status"] == "blocked"
    assert result["sent"] is False
    assert started is False


def test_ble_physical_start_rejects_forged_mqtt_transport(monkeypatch):
    started = False
    session = SimpleNamespace(manufacturer_id=0x7777)
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["forged-physical-profile"] = session

    def start_runtime(_request):
        nonlocal started
        started = True
        return {"ok": True}

    try:
        result = device_profile_service.start_physical_case_with_profile(
            {
                "caseId": "control.door.physical",
                "sessionId": "forged-physical-profile",
                "scenario": "bleRemoteDoor",
                "eventTransport": "mqtt",
                "modelId": "001",
            },
            start_runtime,
        )
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop(
                "forged-physical-profile",
                None,
            )

    assert result["status"] == "blocked"
    assert result["sent"] is False
    assert "eventTransport" in result["error"]
    assert started is False


def test_ble_physical_start_rejects_mismatched_nested_session():
    started = False

    def start_runtime(_request):
        nonlocal started
        started = True
        return {"ok": True}

    result = device_profile_service.start_physical_case_with_profile(
        {
            "caseId": "control.door.physical",
            "sessionId": "known-profile-session",
            "ble": {"sessionId": "unknown-profile-session"},
            "scenario": "bleRemoteDoor",
            "eventTransport": "ble",
        },
        start_runtime,
    )

    assert result["status"] == "blocked"
    assert result["sent"] is False
    assert "会话 ID 不一致" in result["error"]
    assert started is False


def test_ble_physical_start_requires_top_level_session():
    started = False

    def start_runtime(_request):
        nonlocal started
        started = True
        return {"ok": True}

    result = device_profile_service.start_physical_case_with_profile(
        {
            "caseId": "control.door.physical",
            "ble": {"sessionId": "nested-only"},
            "scenario": "bleRemoteDoor",
            "eventTransport": "ble",
        },
        start_runtime,
    )

    assert result["status"] == "blocked"
    assert result["sent"] is False
    assert "缺少服务端会话 ID" in result["error"]
    assert started is False


def test_physical_start_rejects_scenario_not_registered_for_case():
    started = False

    def start_runtime(_request):
        nonlocal started
        started = True
        return {"ok": True}

    result = device_profile_service.start_physical_case_with_profile(
        {
            "caseId": "control.door.physical",
            "sessionId": "missing",
            "scenario": "mqttBleOneKeyUnlock",
            "eventTransport": "ble",
        },
        start_runtime,
    )

    assert result["status"] == "blocked"
    assert result["sent"] is False
    assert "scenario" in result["error"]
    assert started is False


def test_profile_service_rejects_client_template_snapshot():
    catalog = load_device_profile_catalog()

    with pytest.raises(
        ProfileError,
        match="templateSnapshot 只能由服务端已发布模板生成",
    ):
        device_profile_service.normalize_device_profile_draft(
            catalog,
            {
                "draft": {
                    "modelId": "007",
                    "displayName": "007",
                    "templateSnapshot": {
                        "templateId": "FORGED",
                        "templateVersion": "1",
                        "capabilities": {},
                    },
                    "capabilityOverrides": {},
                }
            },
        )


def test_profile_service_rejects_client_version():
    catalog = load_device_profile_catalog()

    with pytest.raises(
        ProfileError,
        match="Profile 版本只能由服务端递增生成",
    ):
        device_profile_service.normalize_device_profile_draft(
            catalog,
            {
                "draft": {
                    "modelId": "007",
                    "displayName": "007",
                    "templateId": "LOCK_BASELINE",
                    "templateVersion": "1",
                    "version": "99",
                    "capabilityOverrides": {},
                }
            },
        )


def test_profile_service_serializes_concurrent_store_updates(
    monkeypatch,
    tmp_path,
):
    store_path = tmp_path / "device_profiles.json"
    source = load_device_profile_catalog()
    store_path.write_text(
        json.dumps(source.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    counter_lock = threading.Lock()
    active_loads = 0
    maximum_active_loads = 0

    def load_slow_catalog():
        nonlocal active_loads, maximum_active_loads
        with counter_lock:
            active_loads += 1
            maximum_active_loads = max(maximum_active_loads, active_loads)
        time.sleep(0.02)
        try:
            return load_device_profile_catalog(store_path)
        finally:
            with counter_lock:
                active_loads -= 1

    monkeypatch.setattr(
        device_profile_service,
        "load_device_profile_catalog",
        load_slow_catalog,
    )

    def save(model_id, manufacturer_id):
        return device_profile_service.save_device_profile_draft(
            {
                "draft": {
                    "modelId": model_id,
                    "displayName": model_id,
                    "templateId": "LOCK_BASELINE",
                    "templateVersion": "2",
                    "manufacturerIds": [manufacturer_id],
                    "capabilityOverrides": {},
                }
            }
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(save, "TEST_A", 0x0701)
        second = executor.submit(save, "TEST_B", 0x0702)
        first.result()
        second.result()

    final_catalog = load_device_profile_catalog(store_path)
    assert maximum_active_loads == 1
    assert final_catalog.get_profile("TEST_A", "draft") is not None
    assert final_catalog.get_profile("TEST_B", "draft") is not None


def test_profile_preview_lists_capability_case_impacts():
    result = device_profile_service.preview_device_profile(
        {
            "draft": {
                "modelId": "007",
                "displayName": "007",
                "templateId": "LOCK_BASELINE",
                "templateVersion": "2",
                "manufacturerIds": [0x0777],
                "capabilityOverrides": {
                    "resource.type2": "unsupported",
                },
            }
        }
    )

    impacts = result["preview"]["caseImpacts"]
    resource_impact = next(
        impact
        for impact in impacts
        if impact["caseId"] == "resource.type2.full"
    )
    assert resource_impact["protocol"] == "ble"
    assert resource_impact["status"] == "not-supported"
    assert resource_impact["capabilityDecisions"] == [
        {
            "capability": "resource.type2",
            "status": "unsupported",
            "reason": "declared by the published profile",
        }
    ]


def test_device_profile_manager_uses_guided_labels_and_publish_confirmation():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    manager = (ROOT / "web" / "device-profile-manager.mjs").read_text(
        encoding="utf-8"
    )

    assert "按下面 3 步填写" in html
    assert "填写型号信息" in html
    assert "设置功能差异" in html
    assert "设置识别方式" in html
    assert "BLE 广播型号编号（可选）" in html
    assert 'data-profile-capability-filter="differences"' in html
    assert 'data-profile-capability-filter="all"' in html
    assert 'data-profile-capability-filter="pending"' in html
    assert "deviceProfileCapabilitySummary" in html
    assert ">检查并发布</button>" in html
    assert "Device Profile 型号管理" not in html
    assert "Capability 差异" not in html
    assert "pendingPublishSignature" in manager
    assert "capabilityCatalog" in manager
    assert "查看全部功能" in manager
    assert "整组设为" in manager
    assert "CAPABILITY_LABELS" not in manager
    assert 'fields.publish.textContent = "确认发布"' in manager
    assert "profile.templateSnapshot?.templateId" in manager
    assert "const bleProfile = selectedBleProfile();" in manager
    assert "fields.bleDetectedProfile.textContent = bleProfile" in manager
    assert "fields.bleDetectedProfile.textContent = profile" not in manager

    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "deviceProfileManager.evaluateCase(type2Case)" in app
    assert "deviceProfileManager.caseEligibility" not in app


def test_published_profiles_expose_mqtt_firmware_labels_and_public_004_name():
    payload = device_profile_service.device_profile_catalog_payload()
    profiles = {item["modelId"]: item for item in payload["profiles"] if item["lifecycleStatus"] == "published"}

    assert profiles["001"]["mqttFirmwareTargets"] == {
        "0": {"label": "蓝牙", "versionKey": "sysInfo.version"},
        "1": {"label": "英飞凌", "versionKey": "sysInfo.subVersion1"},
        "2": {"label": "WiFi", "versionKey": "sysInfo.subVersion2"},
    }
    assert profiles["K004"]["displayName"] == "004"
    assert profiles["K004"]["modelId"] == "K004"
