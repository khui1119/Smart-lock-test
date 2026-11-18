"""Local and cloud-neutral operations for protocol draft review."""

from __future__ import annotations

import json
import base64
import binascii
import threading
from pathlib import Path
from typing import Any

from automation.protocol_catalog import (
    CatalogError,
    ProtocolCatalog,
    ProtocolReference,
    bind_version,
    confirm_for_publication,
    edit_draft,
    save_feature_draft,
    import_draft,
    publish_draft,
    unbind_version,
    validate_draft,
)
from automation.runtime_paths import data_path


CATALOG_PATH = data_path("profiles", "protocol_catalog.json")
_LOCK = threading.RLock()
_MAX_CATALOG_BYTES = 2 * 1024 * 1024
_MAX_DRAFTS = 100
_BUILTIN_PROTOCOLS = (
    {"protocolId": "overseas-lock-mqtt", "transport": "mqtt", "displayName": "海外锁 MQTT 协议", "status": "builtin"},
    {"protocolId": "overseas-lock-ble", "transport": "ble", "displayName": "海外锁 BLE 协议", "status": "builtin"},
)


def empty_document() -> dict[str, Any]:
    return {"schemaVersion": 1, "revision": 0, "catalog": ProtocolCatalog().to_dict()}


def normalize_document(document: Any) -> dict[str, Any]:
    if not isinstance(document, dict) or document.get("schemaVersion") != 1:
        raise CatalogError("协议目录版本无效")
    revision = document.get("revision")
    if type(revision) is not int or revision < 0:
        raise CatalogError("协议目录修订号无效")
    catalog = ProtocolCatalog.from_dict(document.get("catalog"))
    return {"schemaVersion": 1, "revision": revision, "catalog": catalog.to_dict()}


def _feature_source(document, catalog, body, model_ids, profiles):
    """Resolve the same model and protocol origin for reading and editing."""
    model_id = str(body.get("modelId") or "").strip()
    from automation.catalog_recycle import require_active
    require_active(document, model_id, "feature", body.get("transport"), body.get("featureId"))
    if model_ids is None or model_id not in model_ids or profiles is None or model_id not in profiles:
        raise CatalogError("只能为当前已发布型号读取或保存功能修订")
    profile = profiles[model_id]
    transport = str(body.get("transport") or "")
    raw_source = body.get("source")
    if not isinstance(raw_source, dict):
        raise CatalogError("协议功能来源无效")
    feature_id = body.get("featureId")
    if not isinstance(feature_id, str) or not feature_id.strip():
        raise CatalogError("协议功能标识无效")
    if raw_source.get("kind") == "builtin":
        from automation.device_profile_service import effective_profile_protocol_types
        from automation.capability_catalog import CAPABILITIES
        model_support = {"mqtt": {"001", "002"}, "ble": {"001", "002", "K004", "004_FP"}}
        if (profile.template_snapshot.template_id == "BLANK_PROFILE"
                or profile.model_id not in model_support.get(transport, set())
                or transport not in effective_profile_protocol_types(profile, document)):
            raise CatalogError("该型号没有此类型的内置兼容协议")
        if any(binding.model_id == model_id and binding.reference.transport == transport for binding in catalog.bindings):
            raise CatalogError("该型号已绑定发布协议，不能编辑内置协议功能")
        if not any(item["protocolId"] == raw_source.get("adapterId") and item["transport"] == transport for item in _BUILTIN_PROTOCOLS):
            raise CatalogError("内置协议来源无效")
        capability = CAPABILITIES.get(feature_id)
        status = profile.capabilities.get(feature_id)
        if (capability is None or capability.scope not in {"shared", transport}
                or status is None or getattr(status, "value", status) == "unsupported"):
            raise CatalogError("内置功能不属于当前型号可展示的能力")
        source = {"base": {"kind": "builtin", "adapterId": raw_source["adapterId"], "version": "legacy"},
                  "builtins": _BUILTIN_PROTOCOLS,
                  "capabilities": {key: {"label": item.label, "scope": item.scope} for key, item in CAPABILITIES.items()}}
    elif raw_source.get("kind") == "published":
        binding = next((item for item in catalog.bindings if item.model_id == model_id
                        and item.reference.transport == transport and item.reference.adapter_id == raw_source.get("adapterId")
                        and item.reference.version == raw_source.get("version")), None)
        published = next((item for item in catalog.published if item.transport == transport
                          and item.adapter_id == raw_source.get("adapterId") and item.version == raw_source.get("version")), None)
        if not binding or not published or not any(isinstance(item, dict) and item.get("id") == feature_id
                                                 for item in published.metadata.get("features", [])):
            raise CatalogError("功能必须属于该型号当前精确绑定的已发布协议版本")
        source = {"base": {"kind": "published", "adapterId": published.adapter_id, "version": published.version}}
    else:
        raise CatalogError("协议功能来源无效")
    return profile, {**source, "transport": transport}


def _published_feature_definition(catalog, profile, source, feature_id):
    base, transport = source["base"], source["transport"]
    published = next(item for item in catalog.published if item.transport == transport
                     and item.adapter_id == base["adapterId"] and item.version == base["version"])
    feature = next(item for item in published.metadata["features"] if item["id"] == feature_id)
    definitions = published.metadata.get("featureDefinitions")
    explicit = definitions.get(feature_id) if isinstance(definitions, dict) else None
    if not isinstance(explicit, dict):
        explicit = feature
    if transport == "ble":
        definition = {"bleRequest": explicit.get("bleRequest"), "bleResponse": explicit.get("bleResponse"),
                      "resultCodes": explicit.get("resultCodes")}
        for target, old_key in (("bleRequest", "requestParameters"), ("bleResponse", "responseParameters")):
            if target not in explicit and old_key in explicit:
                definition[target] = {"legacyParameters": explicit[old_key]}
    else:
        definition = {key: explicit.get(key) for key in ("requestTopic", "responseTopic", "requestParameters", "responseParameters", "resultCodes")}
        # mqttDetails contains field descriptions, not concrete payload values.
        # Only explicit feature values or exactly associated examples are editable.
    binding = next(item for item in catalog.bindings if item.model_id == profile.model_id and item.reference.transport == transport)
    if "operationVariants" in explicit:
        definition["operationVariants"] = explicit["operationVariants"]
    elif not any(explicit.get(key) is not None for key in ("requestParameters", "bleRequest")):
        command = feature.get("command", feature_id)
        unique_command = sum(item.get("command", item.get("id")) == command
                             for item in published.metadata["features"] if isinstance(item, dict)) == 1
        variants = []
        for index, example in enumerate(json.loads(published.examples_json), 1):
            if not isinstance(example, dict) or not isinstance(example.get("request"), (dict, list)):
                continue
            request = example["request"]
            exact_feature = example.get("featureId") == feature_id
            exact_command = ("featureId" not in example and unique_command and isinstance(request, dict)
                             and request.get("cmd") == command)
            if not exact_feature and not exact_command:
                continue
            row = {"id": f"document-example-{index}", "label": str(example.get("title") or f"文档示例 {index}"),
                   "request": request, "expectedResponse": example.get("expectedResponse")}
            pending = [] if row["expectedResponse"] is not None else ["期望回复"]
            if transport == "mqtt":
                for key in ("requestTopic", "responseTopic"):
                    row[key] = example.get(key, explicit.get(key))
                    if not row[key]:
                        pending.append("发送 Topic" if key == "requestTopic" else "回复 Topic")
            if pending:
                row["pendingFields"] = pending
            variants.append(row)
        if variants:
            definition["operationVariants"] = variants
    definition["featureLabel"] = explicit.get("featureLabel") or feature["label"]
    definition["supportStatus"] = binding.supported_features.get(feature_id, "supported")
    return definition


def operate(document: dict[str, Any], action: str, body: dict[str, Any], *, model_ids: set[str] | None = None,
            model_protocol_types: dict[str, tuple[str, ...] | None] | None = None,
            profiles: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return updated document and API result; caller controls durable storage."""
    document = normalize_document(document)
    catalog = ProtocolCatalog.from_dict(document["catalog"])
    from automation.catalog_recycle import require_active
    if action not in {"list", "recycle", "restore", "purge", "reset-model"}:
        target = body.get("modelId") or body.get("targetModelId")
        if target:
            require_active(document, target)
        draft = next((row for row in catalog.drafts if row.draft_id == body.get("draftId")), None)
        if draft:
            require_active(document, draft.target_model_id)
    if action == "list":
        from automation.builtin_protocol_reuse import builtin_choices
        return document, {"ok": True, **document, "builtins": list(_BUILTIN_PROTOCOLS),
                          "builtinChoices": builtin_choices(document, profiles, _BUILTIN_PROTOCOLS)}
    if action == "preview-ble-frames":
        from automation.ble_frame_preview import preview_frames
        return document, {"ok": True, **preview_frames(body.get("request"), body.get("expectedResponse"))}
    if action == "operations":
        model_id, transport = str(body.get("modelId") or ""), str(body.get("transport") or "")
        if profiles is None or model_id not in profiles or transport not in {"mqtt", "ble"}:
            raise CatalogError("请选择已发布型号与协议类型")
        binding = next((item for item in catalog.bindings if item.model_id == model_id and item.reference.transport == transport), None)
        if binding:
            published = next(item for item in catalog.published if (item.adapter_id, item.transport, item.version) == (binding.reference.adapter_id, transport, binding.reference.version))
            ids = [item["id"] for item in published.metadata.get("features", [])]
            source = {"kind": "published", "adapterId": published.adapter_id, "version": published.version,
                      "revisionId": published.revision_id, "sourceReference": published.source_reference}
        else:
            ids = list(profiles[model_id].capabilities)
            source = {"kind": "builtin", "adapterId": f"overseas-lock-{transport}", "version": "legacy"}
        features = []
        for feature_id in ids:
            try:
                _, result = operate(document, "feature-definition", {"modelId": model_id, "transport": transport, "featureId": feature_id,
                                                                       "source": source, "publishedOnly": True}, model_ids=model_ids, profiles=profiles)
            except CatalogError:
                continue
            from automation.capability_catalog import CAPABILITIES
            label = result["definition"].get("featureLabel") or (CAPABILITIES[feature_id].label if feature_id in CAPABILITIES else feature_id)
            features.append({"id": feature_id, "label": label, "source": source, "definition": result["definition"], "featureRelease": result.get("featureRelease")})
        from automation.builtin_case_flows import configuration_case_flows
        return document, {"ok": True, "revision": document["revision"], "features": features,
                          "caseFlows": configuration_case_flows(features, transport) if not binding else {}}
    if action == "feature-definition":
        require_active(document, body.get("modelId"), "feature", body.get("transport"), body.get("featureId"))
        profile, source = _feature_source(document, catalog, body, model_ids, profiles)
        if source["base"]["kind"] == "builtin":
            from automation.feature_protocol_definitions import builtin_feature_definition
            definition = builtin_feature_definition(source["transport"], body["featureId"], profile.model_id, profile=profile)
            definition["supportStatus"] = getattr(profile.capabilities[body["featureId"]], "value", profile.capabilities[body["featureId"]])
        else:
            definition = _published_feature_definition(catalog, profile, source, body["featureId"])
        base = {**source["base"], "modelId": profile.model_id, "transport": source["transport"]}
        from automation.feature_revisions import active_release
        release = active_release(catalog, base, body["featureId"])
        original = definition
        from copy import deepcopy
        definition = deepcopy(definition)
        shared_operations = {}
        for selection in catalog.feature_selections:
            if selection["base"] == base:
                active = active_release(catalog, base, selection["featureId"])
                shared_operations.update({row["id"]: row for row in active["definition"].get("operationVariants", [])})
        if shared_operations and "operationVariants" in definition:
            definition["operationVariants"] = [deepcopy(shared_operations.get(row["id"], row)) for row in definition["operationVariants"]]
        if release:
            definition = release["definition"]
        pending = next((item for item in catalog.drafts if item.target_model_id == profile.model_id
                        and item.fields.get("featureEditBase") == base
                        and body["featureId"] in item.fields.get("featureEditIds", [])), None)
        if pending and body.get("publishedOnly") is not True:
            definition = pending.fields["featureDefinitions"][body["featureId"]]
        return document, {"ok": True, "revision": document["revision"], "definition": definition, "originalDefinition": original,
                          "isPending": pending is not None and body.get("publishedOnly") is not True,
                          "draftId": pending.draft_id if pending else "", "confirmationId": pending.confirmation_id if pending else "",
                          "featureRelease": release, "featureVersions": [item for item in catalog.feature_releases if item["base"] == base and item["featureId"] == body["featureId"]],
                          "sourceLabel": "当前内置执行定义（操作参数为测试样例）" if source["base"]["kind"] == "builtin" else "当前已发布协议定义"}
    if action == "validate-feature":
        _, source = _feature_source(document, catalog, body, model_ids, profiles)
        _, resolved = operate(document, "feature-definition", {**body, "publishedOnly": True}, model_ids=model_ids, profiles=profiles)
        from automation.feature_revisions import validate_feature
        base = {**source["base"], "modelId": body["modelId"], "transport": body["transport"]}
        return document, {"ok": True, "issues": validate_feature(catalog, body.get("draftId"), body["featureId"], base, resolved["originalDefinition"])}
    if action == "validate":
        return document, {"ok": True, "issues": list(validate_draft(catalog, str(body.get("draftId") or "")))}
    if action == "generate-cases":
        from automation.protocol_case_generator import generate_case_drafts
        raw_reference = body.get("reference")
        if not isinstance(raw_reference, dict):
            raise CatalogError("协议版本引用无效")
        reference = ProtocolReference.from_dict(raw_reference)
        if reference.kind != "published":
            raise CatalogError("只能从已发布协议生成用例草稿")
        published = next((item for item in catalog.published if
                          (item.adapter_id, item.transport, item.version) ==
                          (reference.adapter_id, reference.transport, reference.version)), None)
        if published is None:
            raise CatalogError("协议版本尚未发布")
        return document, {"ok": True, "drafts": generate_case_drafts(published)}
    if action == "preview-document":
        from automation.protocol_document_import import extract_protocol_document
        source = str(body.get("sourceReference") or "")
        content = body.get("documentText")
        encoded = body.get("documentBase64")
        if encoded is not None:
            max_encoded = 4 * ((2 * 1024 * 1024 + 2) // 3)
            if content is not None or not isinstance(encoded, str) or not encoded or len(encoded) % 4 or len(encoded) > max_encoded:
                raise CatalogError("DOCX 文件无效或超过 2 MiB")
            padding = len(encoded) - len(encoded.rstrip("="))
            if len(encoded) // 4 * 3 - padding > 2 * 1024 * 1024:
                raise CatalogError("DOCX 文件不能超过 2 MiB")
            try:
                content = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise CatalogError("DOCX Base64 编码无效") from exc
            if len(content) > 2 * 1024 * 1024:
                raise CatalogError("DOCX 文件不能超过 2 MiB")
        elif not isinstance(content, str) or len(content.encode("utf-8")) > 2 * 1024 * 1024:
            raise CatalogError("协议文档必须是 2 MiB 以内的 UTF-8 文本")
        return document, {"ok": True, "extraction": extract_protocol_document(source, content)}
    if action not in {"import", "edit", "confirm", "publish", "bind", "unbind", "add-type", "save-feature-draft", "confirm-feature", "publish-feature", "rollback-feature", "recycle", "restore", "purge", "reset-model", "delete-protocol", "clear-protocols"}:
        raise CatalogError("协议目录操作无效")
    if type(body.get("revision")) is not int or body["revision"] != document["revision"]:
        raise CatalogError("协议目录已被其他页面修改，请重新加载")
    result: dict[str, Any] = {}
    if action in {'delete-protocol', 'clear-protocols'}:
        from automation.protocol_removal import cleanup_protocol_documents
        model_id = str(body.get('modelId') or '')
        if model_id and (model_ids is None or model_id not in model_ids):
            raise CatalogError('请选择已发布型号')
        changes = cleanup_protocol_documents({(0, 'protocol-catalog'): document}, model_id, body,
                                             clear=action == 'clear-protocols')
        updated = changes.get((0, 'protocol-catalog'), document)
        ProtocolCatalog.from_dict(updated['catalog'])
        return updated, {'ok': True, **updated}
    if action in {"recycle", "restore", "purge", "reset-model"}:
        from automation.catalog_recycle import mutate
        operation_ids = []
        if action == "recycle" and body.get("kind") == "feature":
            _, resolved = operate(document, "feature-definition", {**body, "featureId": body.get("itemId"), "publishedOnly": True}, model_ids=model_ids, profiles=profiles)
            operation_ids = [row["id"] for row in resolved["definition"].get("operationVariants", [])]
        catalog = mutate(catalog, action, body, profiles)
        if operation_ids:
            catalog.recycle_bin[-1]["operationIds"] = operation_ids
    elif action in {"confirm-feature", "publish-feature", "rollback-feature"}:
        _, source = _feature_source(document, catalog, body, model_ids, profiles)
        _, resolved = operate(document, "feature-definition", {**body, "publishedOnly": True}, model_ids=model_ids, profiles=profiles)
        from automation.feature_revisions import confirm_feature, publish_feature, rollback_feature
        base = {**source["base"], "modelId": body["modelId"], "transport": body["transport"]}
        if action == "rollback-feature":
            catalog = rollback_feature(catalog, base, body["featureId"], body.get("revisionId") or "", resolved["originalDefinition"])
        elif action == "confirm-feature":
            catalog, token = confirm_feature(catalog, body.get("draftId"), body["featureId"], base, resolved["originalDefinition"], body.get("confirmed"))
            result["confirmationId"] = token
        else:
            catalog, release = publish_feature(catalog, body.get("draftId"), body["featureId"], base, resolved["originalDefinition"], body.get("confirmationId"))
            result["featureRelease"] = release
    elif action == "add-type":
        catalog = catalog.add_type(body.get("id"), body.get("displayName"))
    elif action == "save-feature-draft":
        profile, source = _feature_source(document, catalog, body, model_ids, profiles)
        catalog, draft_id = save_feature_draft(
            catalog, profile=profile, source=source,
            feature_id=body.get("featureId"), definition=body.get("definition"),
        )
        result["draftId"] = draft_id
    elif action == "import":
        if len(catalog.drafts) >= _MAX_DRAFTS:
            raise CatalogError("协议草稿数量已达上限")
        target_model_id = str(body.get("targetModelId") or "").strip()
        if not target_model_id or model_ids is None or target_model_id not in model_ids:
            raise CatalogError("新协议草稿必须选择已发布型号")
        catalog, draft_id = import_draft(
            catalog,
            source_reference=body.get("sourceReference"),
            fields=body.get("fields"),
            field_evidence=body.get("fieldEvidence"),
            examples=body.get("examples") or (),
            target_model_id=target_model_id,
        )
        result["draftId"] = draft_id
    elif action == "edit":
        draft_id = str(body.get("draftId") or "")
        draft_to_edit = next((item for item in catalog.drafts if item.draft_id == draft_id), None)
        if draft_to_edit and (draft_to_edit.source_reference.startswith("feature-edit:")
                              or "featureEditBase" in draft_to_edit.fields):
            raise CatalogError("单功能修订请从对应功能行重新编辑")
        target_model_id = body.get("targetModelId")
        if target_model_id is not None and str(target_model_id).strip() and (
            model_ids is None or str(target_model_id).strip() not in model_ids
        ):
            raise CatalogError("协议草稿目标必须是已发布型号")
        catalog = edit_draft(
            catalog,
            str(body.get("draftId") or ""),
            fields=body.get("fields"),
            field_evidence=body.get("fieldEvidence"),
            examples=body.get("examples"),
            target_model_id=body.get("targetModelId"),
        )
    elif action == "confirm":
        catalog, token = confirm_for_publication(catalog, str(body.get("draftId") or ""), confirmed=body.get("confirmed"))
        result["confirmationId"] = token
    elif action == "publish":
        draft = next((item for item in catalog.drafts if item.draft_id == str(body.get("draftId") or "")), None)
        if draft is None:
            raise CatalogError("协议草稿不存在")
        if model_ids is None or draft.target_model_id not in model_ids:
            raise CatalogError("发布前必须选择已发布型号")
        catalog, reference = publish_draft(catalog, str(body.get("draftId") or ""), confirmation_id=str(body.get("confirmationId") or ""))
        result["reference"] = reference.to_dict()
    else:
        model_id = str(body.get("modelId") or "").strip()
        if model_ids is None or model_id not in model_ids:
            raise CatalogError("只能为已发布型号设置协议版本")
        if action == "bind":
            raw_reference = body.get("reference")
            if not isinstance(raw_reference, dict):
                raise CatalogError("协议版本引用无效")
            if raw_reference.get("kind") == "builtin":
                from automation.builtin_protocol_reuse import copy_builtin
                catalog, reference = copy_builtin(document, catalog, raw_reference, profiles, _BUILTIN_PROTOCOLS)
            else:
                reference = ProtocolReference.from_dict(raw_reference)
            catalog = bind_version(catalog, model_id, reference, body.get("supportedFeatures"))
            result["reference"] = reference.to_dict()
        else:
            catalog = unbind_version(catalog, model_id, str(body.get("transport") or ""))
    if action in {"bind", "publish"} and model_protocol_types is not None:
        target = draft.target_model_id if action == "publish" else model_id
        declared = model_protocol_types.get(target)
        if declared is not None and any(binding.reference.transport not in declared
                                        for binding in catalog.bindings if binding.model_id == target):
            raise CatalogError("协议类型未关联当前型号；请先编辑型号的协议类型")
    if action in {'bind', 'publish'}:
        from dataclasses import replace
        target = draft.target_model_id if action == 'publish' else model_id
        catalog = replace(catalog, recycle_bin=tuple(row for row in catalog.recycle_bin if not (
            row['kind'] == 'protocol' and row['modelId'] == target and row['transport'] == reference.transport)))
    updated = {"schemaVersion": 1, "revision": document["revision"] + 1, "catalog": catalog.to_dict()}
    if len(json.dumps(updated, ensure_ascii=False, allow_nan=False).encode("utf-8")) > _MAX_CATALOG_BYTES:
        raise CatalogError("协议目录超过 2 MiB 上限")
    return updated, {"ok": True, **result, **updated}


def local_api(action: str, body: dict[str, Any] | None = None, *, path: Path = CATALOG_PATH) -> dict[str, Any]:
    from contextlib import ExitStack
    with ExitStack() as locks:
        if action in {'purge', 'reset-model', 'delete-protocol', 'clear-protocols'}:
            from automation.generated_case_draft_service import _LOCK as generated_lock
            from automation.custom_case_catalog import _LOCK as custom_lock
            from automation.builtin_case_overrides import _LOCK as override_lock
            from automation.device_profile_service import _PROFILE_WRITE_LOCK
            for lock in (generated_lock, custom_lock, override_lock, _PROFILE_WRITE_LOCK):
                locks.enter_context(lock)
        locks.enter_context(_LOCK)
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            document = empty_document()
        except (OSError, ValueError) as exc:
            raise CatalogError(f"协议目录读取失败：{exc}") from exc
        model_ids = None
        model_protocol_types = None
        profiles = None
        if action in {"list", "bind", "unbind", "import", "publish", "edit", "save-feature-draft", "feature-definition", "operations", "validate-feature", "confirm-feature", "publish-feature", "rollback-feature", "recycle", "restore", "purge", "reset-model", "delete-protocol", "clear-protocols"}:
            from automation.device_profiles import load_device_profile_catalog
            profile_list = load_device_profile_catalog(strict=True).list_published()
            profiles = {profile.model_id: profile for profile in profile_list}
            model_ids = set(profiles)
            model_protocol_types = {profile.model_id: profile.protocol_types for profile in profile_list}
        updated, response = operate(document, action, body or {}, model_ids=model_ids,
                                    model_protocol_types=model_protocol_types, profiles=profiles)
        if updated["revision"] != document["revision"]:
            from automation.model_purge import purged_model, cleanup_local
            model_id = purged_model(document, body or {}) if action == 'purge' else None
            if action in {'reset-model', 'delete-protocol', 'clear-protocols'}:
                model_id = (body or {}).get('modelId', '')
            if model_id is not None and (model_id or action == 'delete-protocol'):
                transform = None
                if action in {'delete-protocol', 'clear-protocols'}:
                    from automation.protocol_removal import cleanup_protocol_documents
                    transform = lambda documents: cleanup_protocol_documents(documents, model_id, body,
                        clear=action == 'clear-protocols')
                updated = cleanup_local(path, document, updated, model_id, transform=transform, reuse=action == 'reset-model')
                response.update(updated)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
        from automation.management_queries import compact_protocol_response
        return compact_protocol_response(response, body or {})


def explicit_binding_for_model(model_id: str, transport: str, document: dict[str, Any] | None = None) -> dict[str, str] | None:
    """Return an explicit new-version binding; absent means existing compatibility behavior."""
    source = document if document is not None else local_api("list")
    catalog = ProtocolCatalog.from_dict(normalize_document(source)["catalog"])
    return next((item.reference.to_dict() for item in catalog.bindings
                 if item.model_id == model_id and item.reference.transport == transport), None)
