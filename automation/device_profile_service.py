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
BLANK_TEMPLATE_ID = "BLANK_PROFILE"
BLANK_TEMPLATE_VERSION = "1"


def device_profile_payload(profile: DeviceProfile, protocol_catalog_document: dict[str, Any] | None = None) -> dict[str, Any]:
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
        "effectiveProtocolTypes": sorted(effective_profile_protocol_types(profile, protocol_catalog_document)),
    }


def device_profile_catalog_payload(
    catalog: DeviceProfileCatalog | None = None,
    protocol_catalog_document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    selected = catalog or load_device_profile_catalog()
    if protocol_catalog_document is None:
        from automation.protocol_catalog_service import local_api
        protocol_catalog_document = local_api("list")
    from automation.catalog_recycle import is_deleted
    profiles = [device_profile_payload(profile, protocol_catalog_document) for profile in selected.list_all()
                if not is_deleted(protocol_catalog_document, profile.model_id)]
    templates = [{
            "profileId": BLANK_TEMPLATE_ID,
            "modelId": BLANK_TEMPLATE_ID,
            "displayName": "空白型号",
            "version": BLANK_TEMPLATE_VERSION,
            "profileVersion": BLANK_TEMPLATE_VERSION,
            "status": "published",
            "lifecycleStatus": "published",
            "capabilities": {},
            "effectiveCapabilities": {},
        }]
    for profile in selected.list_published():
        if is_deleted(protocol_catalog_document, profile.model_id):
            continue
        capabilities = {
            capability: status.value
            for capability, status in sorted(profile.capabilities.items())
        }
        templates.append({
            "profileId": profile.profile_id,
            "modelId": profile.model_id,
            "displayName": profile.display_name,
            "version": profile.version,
            "profileVersion": profile.version,
            "status": "published",
            "lifecycleStatus": "published",
            "capabilities": capabilities,
            "effectiveCapabilities": capabilities,
        })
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
        "templates": templates,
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
    *,
    model_id: str,
    existing: DeviceProfile | None,
) -> dict[str, Any]:
    if template_id == model_id:
        raise ProfileError("型号不能以自身作为基础")
    if existing and (
        existing.template_snapshot.template_id == template_id
        and existing.template_snapshot.template_version == template_version
    ):
        return existing.template_snapshot.to_dict()
    if template_id == BLANK_TEMPLATE_ID:
        return {
            "templateId": BLANK_TEMPLATE_ID,
            "templateVersion": BLANK_TEMPLATE_VERSION,
            "capabilities": {},
        }
    source = catalog.get_profile(template_id, "published")
    if source:
        if source.version != template_version:
            raise ProfileError("基础型号未发布或版本不匹配")
        return {
            "templateId": source.model_id,
            "templateVersion": source.version,
            "capabilities": {
                capability: status.value
                for capability, status in sorted(source.capabilities.items())
            },
        }
    legacy = {
        (snapshot.template_id, snapshot.template_version): snapshot
        for profile in catalog.list_published()
        for snapshot in [profile.template_snapshot]
        if snapshot.template_id == template_id
        and (not template_version or snapshot.template_version == template_version)
    }
    if len(legacy) != 1:
        raise ProfileError("基础型号未发布或版本不匹配")
    return next(iter(legacy.values())).to_dict()


def normalize_device_profile_draft(
    catalog: DeviceProfileCatalog,
    body: dict[str, Any],
    *,
    path_model_id: str = "",
    protocol_catalog_document: dict[str, Any] | None = None,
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
    template_id = str(raw.get("templateId") or "").strip()
    template_version = str(raw.get("templateVersion") or "").strip()
    if template_id == BLANK_TEMPLATE_ID and raw.get("capabilityOverrides"):
        raise ProfileError("空白型号不能声明或继承 Capability")
    template_snapshot = _template_snapshot(
        catalog,
        template_id,
        template_version,
        model_id=model_id,
        existing=existing,
    )
    from automation.protocol_catalog import ProtocolCatalog
    raw_protocol_types = raw.get("protocolTypes")
    if protocol_catalog_document is None:
        from automation.protocol_catalog_service import local_api
        protocol_catalog_document = local_api("list")
    protocol_catalog = ProtocolCatalog.from_dict(protocol_catalog_document.get("catalog", protocol_catalog_document))
    from automation.catalog_recycle import require_active
    require_active(protocol_catalog_document, model_id)
    require_active(protocol_catalog_document, template_id)
    registered_types = {item["id"] for item in protocol_catalog.protocol_types}
    if "protocolTypes" in raw:
        if not isinstance(raw_protocol_types, list) or not raw_protocol_types:
            raise ProfileError("至少选择一个协议类型")
        if any(not isinstance(item, str) or not item.strip() for item in raw_protocol_types):
            raise ProfileError("协议类型必须为已注册 ID")
        protocol_types = tuple(dict.fromkeys(item.strip() for item in raw_protocol_types))
        if any(item not in registered_types for item in protocol_types) or len(protocol_types) != len(raw_protocol_types):
            raise ProfileError("协议类型无效或未注册")
    else:
        protocol_types = existing.protocol_types if existing else None
    bound_types = {
        binding.reference.transport
        for binding in protocol_catalog.bindings
        if binding.model_id == model_id
    }
    if protocol_types is not None and bound_types and not bound_types.issubset(protocol_types):
        raise ProfileError("已绑定协议类型与型号声明冲突；请先调整绑定后再保存")
    if protocol_types is not None and template_id != BLANK_TEMPLATE_ID:
        source = catalog.get_profile(template_id, "published")
        if source is not None and not set(protocol_types).issubset(effective_profile_protocol_types(source, protocol_catalog_document)):
            raise ProfileError("基础型号未支持全部所选协议类型")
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
        **({"protocolTypes": list(protocol_types)} if protocol_types is not None else {}),
    }
    actor = str(
        body.get("actor") or raw.get("actor") or "local-page"
    ).strip()
    return model_id, definition, actor


def effective_profile_protocol_types(profile: DeviceProfile, protocol_catalog_document: dict[str, Any] | None = None) -> set[str]:
    """Resolve explicit, bound, or legacy transport ownership without inferring from capabilities."""
    if profile.protocol_types is not None:
        return set(profile.protocol_types)
    if protocol_catalog_document is None:
        from automation.protocol_catalog_service import local_api
        protocol_catalog_document = local_api("list")
    from automation.protocol_catalog import ProtocolCatalog
    catalog = ProtocolCatalog.from_dict(protocol_catalog_document.get("catalog", protocol_catalog_document))
    values = {binding.reference.transport for binding in catalog.bindings if binding.model_id == profile.model_id}
    if profile.template_snapshot.template_id == BLANK_TEMPLATE_ID:
        return values
    if profile.model_id in {"001", "002"}:
        values.update(("mqtt", "ble"))
    elif profile.model_id in {"K004", "004_FP"}:
        values.add("ble")
    return values


def preview_device_profile(body: dict[str, Any], *, catalog: DeviceProfileCatalog | None = None,
                           protocol_catalog_document: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog = catalog or load_device_profile_catalog()
    model_id, definition, actor = normalize_device_profile_draft(catalog, body, protocol_catalog_document=protocol_catalog_document)
    profile = catalog.preview_draft(model_id, definition, actor=actor)
    payload = device_profile_payload(profile, protocol_catalog_document)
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


def save_device_profile_draft(body: dict[str, Any], *, catalog: DeviceProfileCatalog | None = None,
                              protocol_catalog_document: dict[str, Any] | None = None) -> dict[str, Any]:
    with _PROFILE_WRITE_LOCK:
        catalog = catalog or load_device_profile_catalog()
        model_id, definition, actor = normalize_device_profile_draft(
            catalog,
            body,
            protocol_catalog_document=protocol_catalog_document,
        )
        profile = catalog.save_draft(model_id, definition, actor=actor)
        return {
            "ok": True,
            "profile": device_profile_payload(profile, protocol_catalog_document),
            **device_profile_catalog_payload(catalog, protocol_catalog_document),
        }


def publish_device_profile(
    model_id: str,
    body: dict[str, Any],
    *, catalog: DeviceProfileCatalog | None = None,
    protocol_catalog_document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with _PROFILE_WRITE_LOCK:
        catalog = catalog or load_device_profile_catalog()
        actor = str(body.get("actor") or "local-page").strip()
        if isinstance(body.get("draft"), dict):
            _, definition, actor = normalize_device_profile_draft(
                catalog,
                body,
                path_model_id=model_id,
                protocol_catalog_document=protocol_catalog_document,
            )
            profile = catalog.publish(
                model_id,
                actor=actor,
                definition=definition,
            )
        else:
            stored = catalog.get_profile(model_id, "draft")
            if stored is not None:
                normalize_device_profile_draft(catalog, {"draft": {
                    "modelId": model_id,
                    "templateId": stored.template_snapshot.template_id,
                    "templateVersion": stored.template_snapshot.template_version,
                    **({"protocolTypes": list(stored.protocol_types)} if stored.protocol_types is not None else {}),
                }}, protocol_catalog_document=protocol_catalog_document)
            profile = catalog.publish(model_id, actor=actor)
        return {
            "ok": True,
            "profile": device_profile_payload(profile, protocol_catalog_document),
            **device_profile_catalog_payload(catalog, protocol_catalog_document),
        }


def mqtt_case_eligibility(request: dict[str, Any], *, protocol_catalog_document: dict[str, Any] | None = None,
                          custom_case_catalog: dict[str, Any] | None = None,
                          profile_catalog: DeviceProfileCatalog | None = None) -> dict[str, Any]:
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
        catalog = profile_catalog if profile_catalog is not None else load_device_profile_catalog(strict=True)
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
    declared_types = getattr(resolution.profile, "protocol_types", None)
    if declared_types is not None and "mqtt" not in declared_types:
        return {
            "status": "blocked", "sendAllowed": False,
            "modelId": resolution.profile.model_id, "profileVersion": resolution.profile.version,
            "source": "profile-protocol-types", "requiredCapabilities": required,
            "capabilityDecisions": [],
            "reasons": ["当前型号未关联 MQTT 协议类型；未发送设备命令"],
            "profileEvidence": resolution.to_dict(),
        }
    custom_case = None
    if case_id.startswith("custom.mqtt."):
        try:
            if custom_case_catalog is None:
                from automation.custom_case_catalog import matching_custom_case
                custom_case = matching_custom_case("mqtt", case_id, model_id)
            else:
                if case_id not in (custom_case_catalog.get("hiddenCaseIds") or []):
                    custom_case = next((item for item in custom_case_catalog.get("cases", [])
                                        if item.get("id") == case_id and item.get("modelId") == model_id
                                        and bool(item.get("modelId"))), None)
        except (OSError, ValueError) as exc:
            custom_case = None
        if custom_case is None:
            return {
                "status": "blocked", "sendAllowed": False, "modelId": model_id,
                "profileVersion": "", "source": "manual-case-model", "requiredCapabilities": [],
                "capabilityDecisions": [],
                "reasons": ["MQTT 手动用例型号未分配、型号不匹配或用例未保存；未发送设备命令"],
            }
        allowed_steps = custom_case.get("workflowSteps", []) if custom_case.get("caseType") == "workflow" else [custom_case]
        if not any(step.get("cmd") == request.get("cmd") and step.get("data") == request.get("data")
                   for step in allowed_steps):
            return {
                "status": "blocked", "sendAllowed": False, "modelId": model_id,
                "profileVersion": "", "source": "manual-case-definition", "requiredCapabilities": [],
                "capabilityDecisions": [], "reasons": ["MQTT 请求与已保存的型号用例不一致；未发送设备命令"],
            }
    from automation.protocol_catalog_service import explicit_binding_for_model
    try:
        binding = explicit_binding_for_model(resolution.profile.model_id, "mqtt", protocol_catalog_document)
    except (OSError, ValueError) as exc:
        binding = {"error": str(exc)}
    if binding:
        return {
            "status": "blocked", "sendAllowed": False,
            "modelId": resolution.profile.model_id, "profileVersion": resolution.profile.version,
            "source": "protocol-binding", "requiredCapabilities": required,
            "capabilityDecisions": [], "protocolReference": binding,
            "reasons": ["型号已关联新的 MQTT 协议版本，但对应适配器尚未接入；未发送设备命令"
                        if "error" not in binding else "协议目录读取失败；未发送设备命令"],
        }
    from automation.feature_execution import effective_profile
    from automation.protocol_catalog_service import local_api
    document = protocol_catalog_document if protocol_catalog_document is not None else local_api("list")
    decision = catalog.evaluate_required_capabilities(
        effective_profile(document, resolution.profile, "mqtt"),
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
    *,
    protocol_catalog_document: dict[str, Any] | None = None,
    custom_case_catalog: dict[str, Any] | None = None,
    profile_catalog: DeviceProfileCatalog | None = None,
) -> dict[str, Any]:
    eligibility = mqtt_case_eligibility(request, protocol_catalog_document=protocol_catalog_document,
                                        custom_case_catalog=custom_case_catalog, profile_catalog=profile_catalog)
    if not eligibility["sendAllowed"]:
        return profile_blocked_result(eligibility)
    from automation.feature_execution import prepare_mqtt, attach_revision_result
    from automation.protocol_catalog_service import local_api
    document = protocol_catalog_document if protocol_catalog_document is not None else local_api("list")
    clean_request = {key: value for key, value in request.items() if key not in {"_publishedRequestTopic", "_publishedResponseTopic"}}
    try:
        effective_request, selected = prepare_mqtt(clean_request, document, eligibility["modelId"])
    except ValueError as exc:
        return {"ok": False, "sent": False, "status": "blocked", "error": str(exc), "received": [], "eligibility": eligibility}
    result = execute_case(effective_request)
    attach_revision_result(result, selected, effective_request, "mqtt")
    result["eligibility"] = eligibility
    result["profileEvidence"] = (
        eligibility.get("profileEvidence") or {}
    )
    return result
