from __future__ import annotations

import json
import threading
import time
from http.server import ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen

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
    assert result["status"] == "blocked"
    assert result["eligibility"]["modelId"] == "004_FP"
    assert result["eligibility"]["source"] == "server-allowlist"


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
    assert result["profileEvidence"]["profile"]["version"] == "5"


def test_mqtt_follow_up_requests_keep_originating_case_id():
    app_js = ROOT.joinpath("web", "app.js").read_text(encoding="utf-8")
    for function_name in (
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
    assert result["status"] == "blocked"
    assert result["eligibility"]["source"] == "server-allowlist"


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


def test_blank_profile_template_is_server_generated_editable_and_publishable(tmp_path):
    source = load_device_profile_catalog()
    catalog_path = tmp_path / "device_profiles.json"
    catalog_path.write_text(json.dumps(source.to_dict()), encoding="utf-8")
    catalog = load_device_profile_catalog(catalog_path, strict=True)
    draft = {
        "draft": {
            "modelId": "INDEPENDENT",
            "displayName": "Independent",
            "templateId": device_profile_service.BLANK_TEMPLATE_ID,
            "templateVersion": "client-value-is-ignored",
            "manufacturerIds": [0x0777],
            "capabilityOverrides": {},
        }
    }

    template = next(
        item for item in device_profile_service.device_profile_catalog_payload(catalog)["templates"]
        if item["modelId"] == device_profile_service.BLANK_TEMPLATE_ID
    )
    preview = device_profile_service.preview_device_profile(draft, catalog=catalog)["preview"]
    saved = device_profile_service.save_device_profile_draft(draft, catalog=catalog)["profile"]
    reopened = catalog.get_profile("INDEPENDENT", "draft")
    edited = device_profile_service.save_device_profile_draft(
        {"draft": {**draft["draft"], "displayName": "Independent v2"}},
        catalog=catalog,
    )["profile"]
    published = device_profile_service.publish_device_profile(
        "INDEPENDENT", {"draft": {**draft["draft"], "displayName": "Independent v2"}}, catalog=catalog
    )["profile"]

    assert template["capabilities"] == {}
    assert preview["templateSnapshot"] == {
        "templateId": device_profile_service.BLANK_TEMPLATE_ID,
        "templateVersion": device_profile_service.BLANK_TEMPLATE_VERSION,
        "capabilities": {},
    }
    assert preview["capabilities"] == saved["capabilities"] == {}
    assert preview["caseImpacts"]
    assert all(impact["status"] == "blocked" for impact in preview["caseImpacts"])
    assert reopened.template_snapshot.capabilities == {}
    assert edited["displayName"] == "Independent v2"
    assert published["lifecycleStatus"] == "published"
    assert published["capabilities"] == {}
    assert catalog.get_profile("INDEPENDENT", "draft") is None


def test_published_model_template_uses_effective_capabilities_and_is_pinned(tmp_path):
    source_catalog = load_device_profile_catalog()
    catalog_path = tmp_path / "device_profiles.json"
    catalog_path.write_text(json.dumps(source_catalog.to_dict()), encoding="utf-8")
    catalog = load_device_profile_catalog(catalog_path)
    source = catalog.get_profile("001", "published")
    templates = device_profile_service.device_profile_catalog_payload(catalog)["templates"]
    template = next(item for item in templates if item["modelId"] == "001")
    draft = {"draft": {
        "modelId": "COPY_OF_001",
        "displayName": "Copy of 001",
        "templateId": "001",
        "templateVersion": source.version,
        "capabilityOverrides": {},
    }}

    preview = device_profile_service.preview_device_profile(draft, catalog=catalog)["preview"]
    saved = device_profile_service.save_device_profile_draft(draft, catalog=catalog)["profile"]

    assert template["capabilities"] == {
        capability: status.value for capability, status in source.capabilities.items()
    }
    assert preview["templateSnapshot"]["templateId"] == "001"
    assert preview["templateSnapshot"]["templateVersion"] == source.version
    assert preview["templateSnapshot"]["capabilities"] == template["capabilities"]
    assert saved["templateSnapshot"] == preview["templateSnapshot"]


def test_editing_existing_profile_keeps_its_historical_template_snapshot():
    catalog = load_device_profile_catalog()
    existing = catalog.get_profile("001", "published")
    draft = {"draft": {
        "modelId": "001",
        "displayName": existing.display_name,
        "templateId": existing.template_snapshot.template_id,
        "templateVersion": existing.template_snapshot.template_version,
        "capabilityOverrides": {
            key: status.value for key, status in existing.capability_overrides.items()
        },
    }}

    normalized = device_profile_service.normalize_device_profile_draft(catalog, draft)[1]

    assert normalized["templateSnapshot"] == existing.template_snapshot.to_dict()


def test_legacy_baseline_draft_api_remains_compatible():
    catalog = load_device_profile_catalog()
    _, definition, _ = device_profile_service.normalize_device_profile_draft(catalog, {"draft": {
        "modelId": "LEGACY_CLIENT",
        "templateId": "LOCK_BASELINE",
        "templateVersion": "4",
        "capabilityOverrides": {},
    }})

    assert definition["templateSnapshot"] == catalog.get_profile("001", "published").template_snapshot.to_dict()


def test_editing_target_after_source_upgrade_keeps_pinned_snapshot(tmp_path):
    source_catalog = load_device_profile_catalog()
    catalog_path = tmp_path / "device_profiles.json"
    catalog_path.write_text(json.dumps(source_catalog.to_dict()), encoding="utf-8")
    catalog = load_device_profile_catalog(catalog_path)
    source = catalog.get_profile("001", "published")
    target_draft = {"draft": {
        "modelId": "PINNED_TARGET",
        "displayName": "Pinned target",
        "templateId": source.model_id,
        "templateVersion": source.version,
        "capabilityOverrides": {},
    }}
    original = device_profile_service.save_device_profile_draft(
        target_draft, catalog=catalog
    )["profile"]["templateSnapshot"]
    changed_source_overrides = {
        key: status.value for key, status in source.capability_overrides.items()
    }
    changed_source_overrides["credential.nfc"] = "supported"
    source_update = {"draft": {
        "modelId": source.model_id,
        "displayName": source.display_name,
        "templateId": source.template_snapshot.template_id,
        "templateVersion": source.template_snapshot.template_version,
        "capabilityOverrides": changed_source_overrides,
    }}
    _, source_definition, _ = device_profile_service.normalize_device_profile_draft(
        catalog, source_update, path_model_id=source.model_id
    )
    upgraded = catalog.publish(
        source.model_id, actor="test", definition=source_definition
    )
    target = catalog.get_profile("PINNED_TARGET", "draft")
    reopened = {"draft": {
        "modelId": target.model_id,
        "displayName": target.display_name,
        "templateId": target.template_snapshot.template_id,
        "templateVersion": target.template_snapshot.template_version,
        "capabilityOverrides": {
            key: status.value for key, status in target.capability_overrides.items()
        },
    }}

    _, edited_definition, _ = device_profile_service.normalize_device_profile_draft(
        catalog, reopened
    )

    assert upgraded.version != source.version
    assert edited_definition["templateSnapshot"] == original
    assert edited_definition["templateSnapshot"]["templateVersion"] == source.version
    assert edited_definition["templateSnapshot"]["capabilities"]["credential.nfc"] == "unsupported"


@pytest.mark.parametrize(("model_id", "template_id", "version", "message"), [
    ("001", "001", "5", "型号不能以自身作为基础"),
    ("COPY_BAD_VERSION", "001", "4", "基础型号未发布或版本不匹配"),
    ("COPY_UNPUBLISHED", "DRAFT_ONLY", "1", "基础型号未发布或版本不匹配"),
])
def test_model_template_rejects_self_unpublished_and_wrong_version(
    model_id, template_id, version, message, tmp_path
):
    source_catalog = load_device_profile_catalog()
    catalog_path = tmp_path / "device_profiles.json"
    catalog_path.write_text(json.dumps(source_catalog.to_dict()), encoding="utf-8")
    catalog = load_device_profile_catalog(catalog_path)
    if template_id == "DRAFT_ONLY":
        device_profile_service.save_device_profile_draft({"draft": {
            "modelId": template_id,
            "templateId": device_profile_service.BLANK_TEMPLATE_ID,
            "templateVersion": device_profile_service.BLANK_TEMPLATE_VERSION,
            "capabilityOverrides": {},
        }}, catalog=catalog)
    with pytest.raises(ProfileError, match=message):
        device_profile_service.normalize_device_profile_draft(catalog, {"draft": {
            "modelId": model_id,
            "templateId": template_id,
            "templateVersion": version,
            "capabilityOverrides": {},
        }})


def test_blank_profile_http_api_supports_preview_save_reopen_and_publish(tmp_path, monkeypatch):
    import mqtt_visual_runner

    source = load_device_profile_catalog()
    catalog_path = tmp_path / "device_profiles.json"
    catalog_path.write_text(json.dumps(source.to_dict()), encoding="utf-8")
    monkeypatch.setattr(
        device_profile_service,
        "load_device_profile_catalog",
        lambda strict=True: load_device_profile_catalog(catalog_path, strict=strict),
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), mqtt_visual_runner.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base_url = f"http://127.0.0.1:{server.server_port}"

    def call(path, payload=None):
        request = Request(
            base_url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )
        with urlopen(request) as response:
            return json.loads(response.read())

    try:
        blank_template = next(
            item for item in call("/api/device-profiles")["templates"]
            if item["modelId"] == device_profile_service.BLANK_TEMPLATE_ID
        )
        draft = {"draft": {
            "modelId": "API_BLANK",
            "displayName": "API blank",
            "templateId": device_profile_service.BLANK_TEMPLATE_ID,
            "templateVersion": device_profile_service.BLANK_TEMPLATE_VERSION,
            "capabilityOverrides": {},
        }}
        preview = call("/api/device-profiles/preview", draft)["preview"]
        saved = call("/api/device-profiles/drafts", draft)["profile"]
        reopened = next(
            item for item in call("/api/device-profiles")["profiles"]
            if item["modelId"] == "API_BLANK"
        )
        published = call("/api/device-profiles/API_BLANK/publish", draft)["profile"]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)

    assert blank_template["capabilities"] == {}
    assert preview["capabilities"] == saved["capabilities"] == {}
    assert reopened["lifecycleStatus"] == "draft"
    assert reopened["templateSnapshot"]["templateId"] == device_profile_service.BLANK_TEMPLATE_ID
    assert published["lifecycleStatus"] == "published"
    assert published["capabilities"] == {}


def test_blank_profile_rejects_client_capabilities():
    with pytest.raises(ProfileError, match="空白型号不能声明或继承 Capability"):
        device_profile_service.normalize_device_profile_draft(
            load_device_profile_catalog(),
            {"draft": {
                "modelId": "FORGED_BLANK",
                "templateId": device_profile_service.BLANK_TEMPLATE_ID,
                "capabilityOverrides": {"lock.remote": "supported"},
            }},
        )


def test_blank_profile_blocks_empty_requirement_execution_gate(monkeypatch):
    source = load_device_profile_catalog()
    catalog = source
    definition = {
        "modelId": "EMPTY_GATE",
        "displayName": "Empty gate",
        "aliases": [],
        "manufacturerId": None,
        "version": "1",
        "templateSnapshot": {
            "templateId": device_profile_service.BLANK_TEMPLATE_ID,
            "templateVersion": device_profile_service.BLANK_TEMPLATE_VERSION,
            "capabilities": {},
        },
        "capabilityOverrides": {},
    }
    profile = catalog.preview_draft("EMPTY_GATE", definition, actor="test")
    decision = catalog.evaluate_required_capabilities(profile, [])

    assert decision.outcome == "blocked"
    assert decision.allows_execution is False
    assert decision.reason == "已发布型号尚未声明任何可执行能力"


def test_blank_profile_blocks_manual_mqtt_and_ble_cases_without_requirements(monkeypatch, tmp_path):
    source = load_device_profile_catalog()
    catalog_path = tmp_path / "device_profiles.json"
    catalog_path.write_text(json.dumps(source.to_dict()), encoding="utf-8")
    catalog = load_device_profile_catalog(catalog_path, strict=True)
    definition = {
        "modelId": "EMPTY_GATE",
        "displayName": "Empty gate",
        "aliases": [],
        "manufacturerId": 0x0777,
        "version": "1",
        "templateSnapshot": {
            "templateId": device_profile_service.BLANK_TEMPLATE_ID,
            "templateVersion": device_profile_service.BLANK_TEMPLATE_VERSION,
            "capabilities": {},
        },
        "capabilityOverrides": {},
    }
    catalog.save_draft("EMPTY_GATE", definition, actor="test")
    catalog.publish("EMPTY_GATE", actor="test")
    monkeypatch.setattr(device_profile_service, "load_device_profile_catalog", lambda strict=True: catalog)
    monkeypatch.setattr(ble_runtime, "load_device_profile_catalog", lambda strict=True: catalog)

    monkeypatch.setattr(device_profile_service, "MQTT_PROTOCOL_MODEL_IDS", frozenset({"001", "002", "EMPTY_GATE"}))
    monkeypatch.setitem(device_profile_service.COMMAND_PRESETS, "manual.empty-requirements", {"requiredCapabilities": []})
    mqtt_result = device_profile_service.mqtt_case_eligibility({
        "modelId": "EMPTY_GATE", "caseId": "manual.empty-requirements"
    })

    monkeypatch.setattr(ble_runtime, "ble_request_case_ids", lambda _request: frozenset({"manual.empty-requirements"}))
    monkeypatch.setitem(ble_runtime.BLE_PRESETS, "manual.empty-requirements", {"requiredCapabilities": []})
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["blank-gate"] = SimpleNamespace(manufacturer_id=0x0777)
    try:
        ble_result = ble_runtime.ble_case_eligibility({
            "sessionId": "blank-gate", "caseId": "manual.empty-requirements"
        })
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("blank-gate", None)

    assert mqtt_result["sendAllowed"] is False
    assert mqtt_result["status"] == "blocked"
    assert ble_result["sendAllowed"] is False
    assert ble_result["status"] == "blocked"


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
                    "templateId": "001",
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
                    "templateId": "001",
                    "templateVersion": "5",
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
                "templateId": "001",
                "templateVersion": "5",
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

    assert "新型号先发布，再按已发布协议配置绑定和识别值" in html
    assert "填写型号信息" in html
    assert "设置功能差异" in html
    assert 'id="deviceProfileRecognition"' in html
    assert 'class="profile-step hidden" id="deviceProfileRecognition"' in html
    assert 'class="profile-step hidden" id="deviceProtocolBindings"' in html
    assert html.index('id="deviceProtocolBindings"') < html.index('id="deviceProfileRecognition"')
    assert "BLE Manufacturer ID" in html
    assert "空白型号不继承功能" in html
    assert "单 Manufacturer ID 规则" in html
    assert 'data-profile-capability-filter="differences"' in html
    assert 'data-profile-capability-filter="all"' in html
    assert 'data-profile-capability-filter="pending"' in html
    assert "deviceProfileCapabilitySummary" not in html
    assert ">检查并发布</button>" in html
    assert "Device Profile 型号管理" not in html
    assert "Capability 差异" not in html
    assert "pendingPublishSignature" in manager
    assert 'const BLANK_TEMPLATE_ID = "BLANK_PROFILE"' in manager
    assert "profileManagementStepIds" in manager
    assert 'item.reference?.transport === "ble"' in manager
    assert "renumberProfileSteps()" in manager
    assert "capabilityCatalog" in manager
    assert "查看全部功能" in manager
    assert "整组设为" in manager
    assert "CAPABILITY_LABELS" not in manager
    assert 'fields.publish.textContent = "确认发布"' in manager
    assert "profileTemplateSelection(editingProfile, templates)" in manager
    assert "const bleProfile = selectedBleProfile();" in manager
    assert "fields.bleDetectedProfile.textContent = bleProfile" in manager
    assert "fields.bleDetectedProfile.textContent = profile" not in manager

    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "deviceProfileManager.evaluateCase(type2Case)" in app
    assert "deviceProfileManager.caseEligibility" not in app


def test_model_manager_offers_protocol_binding_rollback_and_unbind_with_cloud_gate():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    manager = (ROOT / "web" / "device-profile-manager.mjs").read_text(encoding="utf-8")

    assert 'id="deviceProtocolBindingControls"' in html
    assert 'id="deviceProtocolBindingStatus"' in html
    assert "未接入适配器的版本会阻止设备测试" in manager
    assert "for (const { id: transport, displayName } of protocolTypes())" in manager
    assert "protocolCatalog.catalog?.protocolTypes" in manager
    assert 'textContent = current ? "绑定 / 回滚" : "绑定"' in manager
    assert 'textContent = "解绑（恢复旧路径）"' in manager
    assert 'globalThis.SMARTLOCK_CLOUD?.role === "user"' in manager
    assert 'selectedProfile?.metadata?.features || []' in manager
    assert 'currentBinding?.supportedFeatures || {}' in manager
    assert 'body.supportedFeatures = supportedFeatures' in manager
    assert 'status.dataset.protocolFeature = feature.id' in manager
    assert 'fetch(`/api/protocol-catalog/${action}`' in manager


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
