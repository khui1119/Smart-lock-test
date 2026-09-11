from __future__ import annotations

import re
import threading
from typing import Any, Callable

from automation.capability_catalog import (
    capability_catalog_payload as build_capability_catalog_payload,
)
from automation.ble_profiles import mqtt_firmware_targets_payload
from automation.cases import BLE_EVENT_PRESETS, BLE_PRESETS, COMMAND_PRESETS
from automation.device_profiles import (
    DeviceProfile,
    DeviceProfileCatalog,
    ProfileError,
    load_device_profile_catalog,
)


DEVICE_PROFILE_PUBLISH_PATH = re.compile(
    r"^/api/device-profiles/([^/]+)/publish$"
)
_PROFILE_WRITE_LOCK = threading.RLock()
MQTT_PROTOCOL_MODEL_IDS = frozenset({"001", "002"})


def device_profile_payload(profile: DeviceProfile) -> dict[str, Any]:
    payload = profile.to_dict()
    return {
        "profileId": profile.profile_id,
        **payload,
        "profileVersion": profile.version,
        "lifecycleStatus": profile.status.value,
        "capabilities": dict(payload["finalCapabilities"]),
        "effectiveCapabilities": dict(payload["finalCapabilities"]),
        "manufacturerIds": (
            [profile.manufacturer_id] if profile.manufacturer_id is not None else []
        ),
        "deviceAliases": list(profile.aliases),
        "mqttFirmwareTargets": mqtt_firmware_targets_payload(profile.model_id),
    }


def device_profile_catalog_payload(
    catalog: DeviceProfileCatalog | None = None,
) -> dict[str, Any]:
    selected = catalog or load_device_profile_catalog()
    profiles = [device_profile_payload(profile) for profile in selected.list_all()]
    templates: dict[tuple[str, str], dict[str, Any]] = {}
    for profile in selected.list_published():
        snapshot = profile.template_snapshot
        key = (snapshot.template_id, snapshot.template_version)
        capabilities = {
            capability: status.value
            for capability, status in sorted(snapshot.capabilities.items())
        }
        templates[key] = {
            "profileId": snapshot.template_id,
            "modelId": snapshot.template_id,
            "displayName": snapshot.template_id,
            "version": snapshot.template_version,
            "profileVersion": snapshot.template_version,
            "status": "published",
            "lifecycleStatus": "published",
            "capabilities": capabilities,
            "effectiveCapabilities": capabilities,
        }
    case_counts: dict[str, dict[str, int]] = {}
    for protocol, presets in (
        ("mqtt", COMMAND_PRESETS),
        ("ble", {**BLE_PRESETS, **BLE_EVENT_PRESETS}),
    ):
        for preset in presets.values():
            for capability in set(preset.get("requiredCapabilities") or []):
                protocol_counts = case_counts.setdefault(capability, {})
                protocol_counts[protocol] = protocol_counts.get(protocol, 0) + 1
    return {
        "profiles": profiles,
        "templates": [templates[key] for key in sorted(templates)],
        "capabilityCatalog": build_capability_catalog_payload(case_counts),
    }


def _parse_manufacturer_id(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ProfileError("manufacturerId 必须是 0~65535 的整数")
    try:
        parsed = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ProfileError("manufacturerId 必须是 0~65535 的整数") from exc
    if not 0 <= parsed <= 0xFFFF:
        raise ProfileError("manufacturerId 必须是 0~65535 的整数")
    return parsed


def _next_profile_version(
    catalog: DeviceProfileCatalog,
    profile_id: str,
) -> str:
    draft = catalog.get_profile(profile_id, "draft")
    if draft:
        return draft.version
    published = catalog.get_profile(profile_id, "published")
    if not published:
        return "1"
    try:
        return str(int(published.version) + 1)
    except ValueError:
        return f"{published.version}.1"


def _template_snapshot(
    catalog: DeviceProfileCatalog,
    template_id: str,
    template_version: str,
) -> dict[str, Any]:
    matches = [
        profile.template_snapshot
        for profile in catalog.list_published()
        if profile.template_snapshot.template_id == template_id
        and (
            not template_version
            or profile.template_snapshot.template_version == template_version
        )
    ]
    unique = {
        (snapshot.template_id, snapshot.template_version): snapshot
        for snapshot in matches
    }
    if len(unique) != 1:
        raise ProfileError("必须选择唯一的已确认基础模板版本")
    return next(iter(unique.values())).to_dict()


def normalize_device_profile_draft(
    catalog: DeviceProfileCatalog,
    body: dict[str, Any],
    *,
    path_model_id: str = "",
) -> tuple[str, dict[str, Any], str]:
    raw = body.get("draft") if isinstance(body.get("draft"), dict) else body
    if not isinstance(raw, dict):
        raise ProfileError("draft 必须是对象")
    model_id = str(path_model_id or raw.get("modelId") or "").strip()
    if not model_id:
        raise ProfileError("modelId 不能为空")
    existing = (
        catalog.get_profile(model_id, "draft")
        or catalog.get_profile(model_id, "published")
    )
    manufacturer_values = raw.get("manufacturerIds")
    if isinstance(manufacturer_values, list):
        compact = [
            value for value in manufacturer_values if value not in (None, "")
        ]
        if len(compact) > 1:
            raise ProfileError("V1 每个型号只允许一个 Manufacturer ID")
        manufacturer_id = _parse_manufacturer_id(
            compact[0] if compact else None
        )
    else:
        manufacturer_id = _parse_manufacturer_id(raw.get("manufacturerId"))
    if "templateSnapshot" in raw:
        raise ProfileError("templateSnapshot 只能由服务端已发布模板生成")
    if "version" in raw:
        raise ProfileError("Profile 版本只能由服务端递增生成")
    template_snapshot = _template_snapshot(
        catalog,
        str(raw.get("templateId") or "").strip(),
        str(raw.get("templateVersion") or "").strip(),
    )
    definition = {
        "modelId": model_id,
        "displayName": str(raw.get("displayName") or model_id).strip(),
        "aliases": list(
            raw.get("aliases") or (existing.aliases if existing else ())
        ),
        "manufacturerId": manufacturer_id,
        "version": _next_profile_version(catalog, model_id),
        "templateSnapshot": template_snapshot,
        "capabilityOverrides": dict(
            raw.get("capabilityOverrides") or {}
        ),
    }
    actor = str(
        body.get("actor") or raw.get("actor") or "local-page"
    ).strip()
    return model_id, definition, actor


def preview_device_profile(body: dict[str, Any]) -> dict[str, Any]:
    catalog = load_device_profile_catalog()
    model_id, definition, actor = normalize_device_profile_draft(catalog, body)
    profile = catalog.preview_draft(model_id, definition, actor=actor)
    payload = device_profile_payload(profile)
    impacts = []
    for protocol_name, presets in (
        ("mqtt", COMMAND_PRESETS),
        ("ble", {**BLE_PRESETS, **BLE_EVENT_PRESETS}),
    ):
        for case_id, preset in presets.items():
            required = list(preset.get("requiredCapabilities") or [])
            if not required:
                continue
            decision = catalog.evaluate_required_capabilities(profile, required)
            impacts.append(
                {
                    "protocol": protocol_name,
                    "caseId": case_id,
                    "name": preset.get("title") or case_id,
                    "requiredCapabilities": required,
                    "status": (
                        "allowed"
                        if decision.outcome == "supported"
                        else decision.outcome
                    ),
                    "resultStatuses": list(decision.result_statuses),
                    "capabilityDecisions": decision.to_dict()["evidence"],
                    "reasons": [decision.reason] if decision.reason else [],
                }
            )
    payload["caseImpacts"] = impacts
    return {
        "ok": True,
        "preview": payload,
        "profile": payload,
        "caseImpacts": impacts,
    }


def save_device_profile_draft(body: dict[str, Any]) -> dict[str, Any]:
    with _PROFILE_WRITE_LOCK:
        catalog = load_device_profile_catalog()
        model_id, definition, actor = normalize_device_profile_draft(
            catalog,
            body,
        )
        profile = catalog.save_draft(model_id, definition, actor=actor)
        return {
            "ok": True,
            "profile": device_profile_payload(profile),
            **device_profile_catalog_payload(catalog),
        }


def publish_device_profile(
    model_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    with _PROFILE_WRITE_LOCK:
        catalog = load_device_profile_catalog()
        actor = str(body.get("actor") or "local-page").strip()
        if isinstance(body.get("draft"), dict):
            _, definition, actor = normalize_device_profile_draft(
                catalog,
                body,
                path_model_id=model_id,
            )
            profile = catalog.publish(
                model_id,
                actor=actor,
                definition=definition,
            )
        else:
            profile = catalog.publish(model_id, actor=actor)
        return {
            "ok": True,
            "profile": device_profile_payload(profile),
            **device_profile_catalog_payload(catalog),
        }


def mqtt_case_eligibility(request: dict[str, Any]) -> dict[str, Any]:
    case_id = str(request.get("caseId") or "").strip()
    model_id = str(request.get("modelId") or "").strip()
    if not case_id:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": model_id,
            "profileVersion": "",
            "source": "manual",
            "requiredCapabilities": [],
            "capabilityDecisions": [],
            "reasons": ["caseId 缺失，无法执行服务端 Capability 判定"],
        }
    if model_id and model_id not in MQTT_PROTOCOL_MODEL_IDS:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": model_id,
            "profileVersion": "",
            "source": "server-allowlist",
            "requiredCapabilities": [],
            "capabilityDecisions": [],
            "reasons": ["MQTT 协议自动化仅支持型号 001、002"],
        }
    preset = COMMAND_PRESETS.get(case_id) or {}
    required = list(preset.get("requiredCapabilities") or [])
    try:
        catalog = load_device_profile_catalog(strict=True)
        resolution = catalog.resolve_model(model_id)
    except ProfileError as exc:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": model_id,
            "profileVersion": "",
            "source": "manual",
            "requiredCapabilities": required,
            "capabilityDecisions": [],
            "reasons": [str(exc)],
        }
    if resolution.blocked or resolution.profile is None:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": model_id,
            "profileVersion": "",
            "source": "manual",
            "requiredCapabilities": required,
            "capabilityDecisions": [],
            "reasons": [
                resolution.reason or "未选择有效的已发布型号"
            ],
        }
    decision = catalog.evaluate_required_capabilities(
        resolution.profile,
        required,
    )
    status = (
        "allowed" if decision.outcome == "supported" else decision.outcome
    )
    return {
        "status": status,
        "sendAllowed": decision.allows_execution,
        "modelId": resolution.profile.model_id,
        "profileVersion": resolution.profile.version,
        "source": "manual",
        "requiredCapabilities": required,
        "resultStatuses": list(decision.result_statuses),
        "capabilityDecisions": decision.to_dict()["evidence"],
        "reasons": [decision.reason] if decision.reason else [],
        "profileEvidence": resolution.to_dict(),
    }


def profile_blocked_result(
    eligibility: dict[str, Any],
) -> dict[str, Any]:
    eligibility = dict(eligibility)
    if not eligibility.get("resultStatuses"):
        eligibility["resultStatuses"] = [
            eligibility.get("status") or "blocked"
        ]
    reasons = [
        str(reason)
        for reason in eligibility.get("reasons") or []
        if reason
    ]
    return {
        "ok": False,
        "sent": False,
        "status": eligibility.get("status") or "blocked",
        "error": "；".join(reasons) or "型号能力门禁阻止发送",
        "received": [],
        "eligibility": eligibility,
        "profileEvidence": eligibility.get("profileEvidence") or {},
    }


def run_mqtt_case_with_profile(
    request: dict[str, Any],
    execute_case: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    eligibility = mqtt_case_eligibility(request)
    if not eligibility["sendAllowed"]:
        return profile_blocked_result(eligibility)
    result = execute_case(request)
    result["eligibility"] = eligibility
    result["profileEvidence"] = (
        eligibility.get("profileEvidence") or {}
    )
    return result


def start_physical_case_with_profile(
    request: dict[str, Any],
    start_case: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    case_id = str(request.get("caseId") or "").strip()
    protocol_name = (
        "ble"
        if case_id in BLE_PRESETS
        else "mqtt"
        if case_id in COMMAND_PRESETS
        else ""
    )
    preset = (
        BLE_PRESETS.get(case_id)
        if protocol_name == "ble"
        else COMMAND_PRESETS.get(case_id)
        if protocol_name == "mqtt"
        else None
    )
    expected_scenario = str(
        (preset or {}).get("physicalScenario") or ""
    ).strip()
    requested_scenario = str(request.get("scenario") or "").strip()
    requested_transport = str(request.get("eventTransport") or "").strip().lower()
    top_level_session_id = str(request.get("sessionId") or "").strip()
    ble_config = (
        dict(request.get("ble") or {})
        if isinstance(request.get("ble"), dict)
        else {}
    )
    nested_session_id = str(ble_config.get("sessionId") or "").strip()
    validation_reasons = []
    if not case_id:
        validation_reasons.append(
            "caseId 缺失，无法执行服务端 Capability 判定"
        )
    elif not protocol_name or not expected_scenario:
        validation_reasons.append("caseId 不是已注册的物理闭环用例")
    if expected_scenario and requested_scenario != expected_scenario:
        validation_reasons.append("scenario 与服务端用例定义不一致")
    if protocol_name and requested_transport and requested_transport != protocol_name:
        validation_reasons.append("eventTransport 与服务端用例协议不一致")
    if protocol_name == "ble" and not top_level_session_id:
        validation_reasons.append("BLE 物理用例缺少服务端会话 ID")
    if (
        protocol_name == "ble"
        and nested_session_id
        and nested_session_id != top_level_session_id
    ):
        validation_reasons.append("BLE 顶层与嵌套会话 ID 不一致")
    if validation_reasons:
        return profile_blocked_result(
            {
                "status": "blocked",
                "sendAllowed": False,
                "modelId": str(request.get("modelId") or "").strip(),
                "profileVersion": "",
                "source": "broadcast" if protocol_name == "ble" else "manual",
                "requiredCapabilities": [],
                "capabilityDecisions": [],
                "reasons": validation_reasons,
            }
        )
    normalized_request = {
        **request,
        "eventTransport": protocol_name,
        "scenario": expected_scenario,
    }
    if protocol_name == "ble":
        normalized_request["ble"] = {
            **ble_config,
            "sessionId": top_level_session_id,
        }
        from automation.ble_runtime import ble_case_eligibility

        eligibility = ble_case_eligibility(normalized_request)
    else:
        eligibility = mqtt_case_eligibility(normalized_request)
    if not eligibility["sendAllowed"]:
        return profile_blocked_result(eligibility)
    result = start_case(normalized_request)
    result["eligibility"] = eligibility
    result["profileEvidence"] = (
        eligibility.get("profileEvidence") or {}
    )
    return result
