"""Pure, offline domain for versioned protocol adapter definitions."""

from __future__ import annotations

import json
import hashlib
import re
import uuid
from dataclasses import dataclass, replace
from typing import Any, Iterable

from automation.protocol_schema_evidence import normalize_imported_schema_evidence, example_schema, is_example_heading
from automation.protocol_response_branches import normalize_response_branches


class CatalogError(ValueError):
    pass


_REQUIRED = ("adapterId", "transport", "displayName", "version", "requestSchema", "responseSchema")
_EVIDENCE_STATES = {"confirmed", "unknown", "conflict"}
_SCHEMA_KEYS = {"type", "properties", "required", "additionalProperties", "items", "enum"}
_SCHEMA_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}
_PLACEHOLDERS = {"unknown", "tbd", "todo", "n/a", "not provided", "unspecified"}
_BUILTIN_TYPES = ({"id": "mqtt", "displayName": "MQTT"}, {"id": "ble", "displayName": "BLE"})
FEATURE_EDIT_SOURCE_PREFIX = "feature-edit:"
FEATURE_EDIT_KEYS = frozenset({"requestTopic", "responseTopic", "requestParameters", "responseParameters", "resultCodes", "supportStatus"})
BLE_FEATURE_EDIT_KEYS = frozenset({"bleRequest", "bleResponse", "resultCodes", "supportStatus"})


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CatalogError("数据必须是有限且 JSON 可序列化的值") from exc


def _object(raw: str) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise CatalogError("目录记录必须是 JSON 对象")
    return value


def _id(value: str, label: str) -> str:
    value = str(value or "").strip()
    if not value or len(value) > 160:
        raise CatalogError(f"{label}必须为 1~160 位非空字符串")
    return value


def _type_id(value: str) -> str:
    value = str(value or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", value):
        raise CatalogError("协议类型 ID 必须以英文字母开头，只能包含小写字母、数字、下划线或短横线，最长 40 位")
    return value


@dataclass(frozen=True)
class ProtocolDraft:
    draft_id: str
    source_reference: str
    fields_json: str
    evidence_json: str
    examples_json: str
    confirmation_id: str = ""
    target_model_id: str = ""

    @property
    def _normalized_definition(self):
        fields = _object(self.fields_json)
        details = fields.get("mqttDetails", {})
        if isinstance(details, dict) and details.get("topicMode") == "per_operation":
            for key in ("requestParameters", "responseParameters"):
                if isinstance(details.get(key), list):
                    details[key] = [row for row in details[key] if not is_example_heading(row)]
        return normalize_response_branches(fields, _object(self.evidence_json),
                                           json.loads(self.examples_json))

    @property
    def fields(self) -> dict[str, Any]:
        return self._normalized_definition[0]

    @property
    def evidence(self) -> dict[str, dict[str, Any]]:
        fields, evidence, _ = self._normalized_definition
        return normalize_imported_schema_evidence(fields, evidence)

    @property
    def examples(self) -> list[dict[str, Any]]:
        value = self._normalized_definition[2]
        if not isinstance(value, list):
            raise CatalogError("examples 必须是 JSON 数组")
        return value

    def to_dict(self) -> dict[str, Any]:
        return {"draftId": self.draft_id, "sourceReference": self.source_reference,
                "fields": self.fields, "fieldEvidence": self.evidence, "examples": self.examples,
                "confirmationId": self.confirmation_id, "targetModelId": self.target_model_id}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ProtocolDraft:
        return cls(_id(value.get("draftId"), "draftId"), _id(value.get("sourceReference"), "sourceReference"),
                   _json(value.get("fields")), _json(value.get("fieldEvidence")),
                   _json(value.get("examples", [])), str(value.get("confirmationId") or ""),
                   str(value.get("targetModelId") or "").strip())


@dataclass(frozen=True)
class PublishedProtocol:
    adapter_id: str
    transport: str
    version: str
    revision_id: str
    source_reference: str
    metadata_json: str
    examples_json: str
    evidence_json: str

    @property
    def metadata(self) -> dict[str, Any]:
        return _object(self.metadata_json)

    def to_dict(self) -> dict[str, Any]:
        return {"adapterId": self.adapter_id, "transport": self.transport, "version": self.version,
                "revisionId": self.revision_id, "sourceReference": self.source_reference,
                "metadata": self.metadata, "examples": json.loads(self.examples_json),
                "fieldEvidence": json.loads(self.evidence_json)}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> PublishedProtocol:
        metadata = value.get("metadata")
        if not isinstance(metadata, dict):
            raise CatalogError("published metadata 必须是对象")
        return cls(_id(value.get("adapterId"), "adapterId"), _id(value.get("transport"), "transport"),
                   _id(value.get("version"), "version"), _id(value.get("revisionId"), "revisionId"),
                   _id(value.get("sourceReference"), "sourceReference"), _json(metadata),
                   _json(value.get("examples", [])), _json(value.get("fieldEvidence", {})))


@dataclass(frozen=True)
class ProtocolReference:
    adapter_id: str
    transport: str
    version: str
    kind: str = "published"

    def to_dict(self) -> dict[str, str]:
        return {"adapterId": self.adapter_id, "transport": self.transport, "version": self.version, "kind": self.kind}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ProtocolReference:
        kind = value.get("kind", "published")
        if kind not in {"published", "builtin"}:
            raise CatalogError("protocol reference kind 无效")
        return cls(_id(value.get("adapterId"), "adapterId"), _id(value.get("transport"), "transport"),
                   _id(value.get("version"), "version"), kind)


@dataclass(frozen=True)
class ProtocolBinding:
    model_id: str
    reference: ProtocolReference
    supported_features_json: str = "{}"

    @property
    def supported_features(self) -> dict[str, str]:
        return _object(self.supported_features_json)

    def to_dict(self) -> dict[str, Any]:
        return {"modelId": self.model_id, "reference": self.reference.to_dict(),
                "supportedFeatures": self.supported_features}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ProtocolBinding:
        reference = value.get("reference")
        if not isinstance(reference, dict):
            raise CatalogError("binding reference 必须是对象")
        features = value.get("supportedFeatures", {})
        if not isinstance(features, dict) or any(not isinstance(key, str) or state not in {"supported", "unsupported", "unknown"}
                                                 for key, state in features.items()):
            raise CatalogError("型号功能支持状态无效")
        return cls(_id(value.get("modelId"), "modelId"), ProtocolReference.from_dict(reference), _json(features))


@dataclass(frozen=True)
class ProtocolCatalog:
    drafts: tuple[ProtocolDraft, ...] = ()
    published: tuple[PublishedProtocol, ...] = ()
    bindings: tuple[ProtocolBinding, ...] = ()
    protocol_types: tuple[dict[str, str], ...] = _BUILTIN_TYPES
    feature_releases: tuple[dict[str, Any], ...] = ()
    feature_selections: tuple[dict[str, Any], ...] = ()
    recycle_bin: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"drafts": [draft.to_dict() for draft in self.drafts],
                "published": [item.to_dict() for item in self.published],
                "bindings": [item.to_dict() for item in self.bindings],
                "protocolTypes": [dict(item) for item in self.protocol_types],
                **({"featureReleases": list(self.feature_releases), "featureSelections": list(self.feature_selections)}
                   if self.feature_releases or self.feature_selections else {}),
                **({"recycleBin": list(self.recycle_bin)} if self.recycle_bin else {})}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ProtocolCatalog:
        if not isinstance(value, dict):
            raise CatalogError("protocol catalog 必须是对象")
        try:
            drafts = tuple(ProtocolDraft.from_dict(item) for item in value.get("drafts", []))
            published = tuple(PublishedProtocol.from_dict(item) for item in value.get("published", []))
            bindings = tuple(ProtocolBinding.from_dict(item) for item in value.get("bindings", []))
            raw_types = value.get("protocolTypes", _BUILTIN_TYPES)
            if not isinstance(raw_types, (list, tuple)):
                raise CatalogError("protocolTypes 必须是数组")
            protocol_types = tuple({"id": _type_id(item.get("id")),
                                    "displayName": _id(item.get("displayName"), "protocolType.displayName")}
                                   for item in raw_types if isinstance(item, dict))
            if len(protocol_types) != len(raw_types):
                raise CatalogError("protocol type 格式无效")
        except (TypeError, AttributeError) as exc:
            raise CatalogError("protocol catalog record 格式无效") from exc
        draft_ids = [item.draft_id for item in drafts]
        published_ids = [(item.transport, item.adapter_id, item.version) for item in published]
        binding_ids = [(item.model_id, item.reference.transport) for item in bindings]
        type_ids = [item["id"] for item in protocol_types]
        if len(draft_ids) != len(set(draft_ids)) or len(published_ids) != len(set(published_ids)) or len(binding_ids) != len(set(binding_ids)):
            raise CatalogError("协议目录包含重复标识")
        if len(type_ids) != len(set(type_ids)) or not set(item["id"] for item in _BUILTIN_TYPES).issubset(type_ids):
            raise CatalogError("协议类型重复或缺少内置类型")
        if any(item.transport not in type_ids for item in published) or any(item.reference.transport not in type_ids for item in bindings):
            raise CatalogError("协议或绑定引用未注册类型")
        if any((item.metadata.get("transport"), item.metadata.get("adapterId"), item.metadata.get("version"))
               != (item.transport, item.adapter_id, item.version) for item in published):
            raise CatalogError("已发布协议元数据与版本标识不一致")
        if any((binding.reference.transport, binding.reference.adapter_id, binding.reference.version) not in published_ids
               or binding.reference.kind != "published" for binding in bindings):
            raise CatalogError("型号绑定指向未发布协议")
        from automation.feature_revisions import normalize_releases
        releases, selections = normalize_releases(value.get("featureReleases", []), value.get("featureSelections", []))
        from automation.catalog_recycle import normalize_entries
        return cls(drafts, published, bindings, protocol_types, releases, selections,
                   normalize_entries(value.get("recycleBin", [])))

    def add_type(self, type_id: str, display_name: str) -> ProtocolCatalog:
        item = {"id": _type_id(type_id), "displayName": _id(display_name, "protocolType.displayName")}
        if any(value["id"] == item["id"] for value in self.protocol_types):
            raise CatalogError("协议类型 ID 已存在")
        return replace(self, protocol_types=self.protocol_types + (item,))


def builtin_reference(transport: str, adapter_id: str, version: str) -> ProtocolReference:
    """Reference an existing adapter fallback without storing it in this catalog."""
    return ProtocolReference(_id(adapter_id, "adapterId"), _id(transport, "transport"), _id(version, "version"), "builtin")


def import_draft(
    catalog: ProtocolCatalog,
    *,
    source_reference: str,
    fields: dict[str, Any],
    field_evidence: dict[str, dict[str, Any]],
    examples: Iterable[dict[str, Any]] = (),
    target_model_id: str = "",
) -> tuple[ProtocolCatalog, str]:
    if not isinstance(fields, dict) or not isinstance(field_evidence, dict):
        raise CatalogError("fields 和 fieldEvidence 必须是对象")
    source_reference = _id(source_reference, "sourceReference")
    if source_reference.startswith(FEATURE_EDIT_SOURCE_PREFIX):
        raise CatalogError("该草稿来源前缀保留给单功能修订")
    identity = tuple(fields.get(key) for key in ("adapterId", "transport", "version"))
    if any(item.source_reference == source_reference and
           tuple(item.fields.get(key) for key in ("adapterId", "transport", "version")) == identity
           for item in catalog.drafts):
        raise CatalogError("相同来源与版本的协议草稿已存在")
    evidence = _normalize_evidence(field_evidence)
    example_list = list(examples)
    if any(not isinstance(item, dict) for item in example_list):
        raise CatalogError("examples 中每项必须是对象")
    draft = ProtocolDraft(uuid.uuid4().hex, source_reference, _json(fields), _json(evidence), _json(example_list),
                          target_model_id=_id(target_model_id, "targetModelId") if target_model_id else "")
    return replace(catalog, drafts=catalog.drafts + (draft,)), draft.draft_id


def _clean_operation_variants(value: Any, transport: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise CatalogError("功能操作必须是包含 1~100 项的数组")
    cleaned = []
    seen = set()
    required = {"id", "label", "request", "expectedResponse"}
    allowed = required | {"requestTopic", "responseTopic", "pendingFields", "checks"}
    for item in value:
        if not isinstance(item, dict) or not required <= set(item) or set(item) - allowed:
            raise CatalogError("功能操作字段无效")
        row = dict(item)
        for key in ("id", "label"):
            if not isinstance(row[key], str):
                raise CatalogError(f"功能操作 {key} 必须是字符串")
            row[key] = _id(row[key], key)
        if row["id"] in seen:
            raise CatalogError("功能操作 ID 不能重复")
        seen.add(row["id"])
        for key in ("request", "expectedResponse", "checks"):
            if row.get(key) is not None and not isinstance(row[key], (dict, list)):
                raise CatalogError(f"{key} 必须是 JSON 对象、数组或待确认")
        for key in ("requestTopic", "responseTopic"):
            if key not in row:
                continue
            if row[key] is not None and not isinstance(row[key], str):
                raise CatalogError(f"{key} 必须是字符串或待确认")
            row[key] = row[key].strip() or None if isinstance(row[key], str) else None
            if transport == "ble" and row[key]:
                raise CatalogError("BLE 功能不能包含 MQTT Topic")
        pending = row.get("pendingFields", [])
        if not isinstance(pending, list) or any(not isinstance(field, str) or not field.strip() for field in pending):
            raise CatalogError("待确认项必须是非空字符串数组")
        cleaned.append(row)
    return cleaned


def save_feature_draft(catalog: ProtocolCatalog, *, profile: Any, source: dict[str, Any], feature_id: str,
                       definition: dict[str, Any]) -> tuple[ProtocolCatalog, str]:
    """Save one model-scoped, non-publishable feature edit without changing a binding."""
    transport = str(source.get("transport") or "")
    expected_keys = BLE_FEATURE_EDIT_KEYS if transport == "ble" else FEATURE_EDIT_KEYS
    # Older clients may still submit the previous BLE parameter shape.
    legacy_ble = transport == "ble" and isinstance(definition, dict) and FEATURE_EDIT_KEYS <= set(definition)
    has_variants = isinstance(definition, dict) and "operationVariants" in definition
    allowed_keys = FEATURE_EDIT_KEYS if legacy_ble else expected_keys
    if not isinstance(definition, dict):
        raise CatalogError("单功能修订字段无效")
    keys = set(definition) - {"operationVariants", "featureLabel"}
    if (has_variants and (keys - allowed_keys or "supportStatus" not in keys)
            or not has_variants and keys != allowed_keys):
        raise CatalogError("单功能修订字段无效")
    feature_id = _id(feature_id, "featureId")
    support = definition.get("supportStatus")
    if not isinstance(support, str) or support not in {"supported", "unsupported", "unknown"}:
        raise CatalogError("型号功能支持状态无效")
    cleaned: dict[str, Any] = {"supportStatus": support}
    if "featureLabel" in definition:
        if not isinstance(definition["featureLabel"], str):
            raise CatalogError("功能名称必须是字符串")
        cleaned["featureLabel"] = _id(definition["featureLabel"], "功能名称")
    if has_variants:
        cleaned["operationVariants"] = _clean_operation_variants(definition["operationVariants"], transport)
    for key in (("requestTopic", "responseTopic") if transport != "ble" or legacy_ble else ()):
        if has_variants and key not in definition:
            continue
        value = definition.get(key)
        if value is not None and not isinstance(value, str):
            raise CatalogError(f"{key} 必须是字符串或待确认")
        value = value.strip() if isinstance(value, str) else None
        if transport == "ble" and value:
            raise CatalogError("BLE 功能不能包含 MQTT Topic")
        cleaned[key] = value or None
    json_keys = ("bleRequest", "bleResponse", "resultCodes") if transport == "ble" and not legacy_ble else ("requestParameters", "responseParameters", "resultCodes")
    for key in json_keys:
        if has_variants and key not in definition:
            continue
        value = definition.get(key)
        if value is not None and not isinstance(value, (dict, list)):
            raise CatalogError(f"{key} 必须是 JSON 对象、数组或待确认")
        cleaned[key] = value
    if len(_json(cleaned).encode("utf-8")) > 32 * 1024:
        raise CatalogError("单功能修订不能超过 32 KiB")

    base = source.get("base")
    if (not isinstance(base, dict) or not isinstance(base.get("kind"), str)
            or base.get("kind") not in {"published", "builtin"}):
        raise CatalogError("协议功能来源无效")
    model_id = profile.model_id
    transport = str(source.get("transport") or "")
    if transport not in {item["id"] for item in catalog.protocol_types}:
        raise CatalogError("协议功能类型无效")
    source_identity = [model_id, transport, base["kind"], str(base.get("adapterId") or ""),
                       str(base.get("version") or "legacy")]
    source_reference = f"{FEATURE_EDIT_SOURCE_PREFIX}{hashlib.sha256(_json(source_identity).encode('utf-8')).hexdigest()}"
    existing = next((item for item in catalog.drafts if item.source_reference == source_reference
                     and item.target_model_id == model_id), None)
    if base.get("kind") == "published":
        binding = next((item for item in catalog.bindings if item.model_id == model_id
                        and item.reference.transport == transport
                        and item.reference.adapter_id == base.get("adapterId")
                        and item.reference.version == base.get("version")), None)
        published = next((item for item in catalog.published if item.transport == transport
                          and item.adapter_id == base.get("adapterId")
                          and item.version == base.get("version")), None)
        feature = next((item for item in (published.metadata.get("features", []) if published else [])
                        if isinstance(item, dict) and item.get("id") == feature_id), None)
        if not binding or not published or not feature:
            raise CatalogError("功能必须属于该型号当前精确绑定的已发布协议版本")
        fields = {**(existing.fields if existing else published.metadata)}
        evidence = existing.evidence if existing else json.loads(published.evidence_json)
        examples = existing.examples if existing else json.loads(published.examples_json)
        adapter_id, version = published.adapter_id, published.version
        label, origin = str(feature.get("label") or feature_id), published.source_reference
    else:
        adapter_id = str(base.get("adapterId") or "")
        version = str(base.get("version") or "legacy")
        if not any(item.get("protocolId") == adapter_id and item.get("transport") == transport
                   for item in source.get("builtins", [])):
            raise CatalogError("内置协议来源无效")
        definition_source = source.get("capabilities", {}).get(feature_id)
        if not isinstance(definition_source, dict) or definition_source.get("scope") not in {"shared", transport}:
            raise CatalogError("内置功能不属于当前型号和协议类型")
        status = profile.capabilities.get(feature_id)
        if status is None or getattr(status, "value", status) == "unsupported":
            raise CatalogError("内置功能不属于当前型号可展示的能力")
        fields = existing.fields if existing else {"adapterId": adapter_id, "transport": transport, "displayName": definition_source["label"],
                  "version": version, "requestSchema": {}, "responseSchema": {},
                  "features": [{"id": feature_id, "label": definition_source["label"], "source": "型号能力目录"}]}
        fields["features"] = list(fields.get("features") or [])
        if not any(isinstance(item, dict) and item.get("id") == feature_id for item in fields["features"]):
            fields["features"].append({"id": feature_id, "label": definition_source["label"], "source": "型号能力目录"})
        evidence = existing.evidence if existing else {}
        examples = existing.examples if existing else []
        label, origin = definition_source["label"], "内置协议能力"

    base = {"kind": base["kind"], "modelId": model_id, "transport": transport,
            "adapterId": adapter_id, "version": version}
    fields["featureEditBase"] = base
    edited_ids = list(fields.get("featureEditIds") or []) if existing else []
    if feature_id not in edited_ids:
        edited_ids.append(feature_id)
    fields["featureEditIds"] = edited_ids
    definitions = fields.get("featureDefinitions")
    if not isinstance(definitions, dict):
        definitions = {}
    definitions[feature_id] = cleaned
    fields["featureDefinitions"] = definitions
    fields["displayName"] = f"{label} · 单功能修订"
    fields["sourceReference"] = origin
    if existing:
        updated = replace(existing, fields_json=_json(fields), evidence_json=_json(evidence),
                          examples_json=_json(examples), confirmation_id="")
        catalog = replace(catalog, drafts=tuple(updated if item.draft_id == existing.draft_id else item for item in catalog.drafts))
        return catalog, existing.draft_id
    if len(catalog.drafts) >= 100:
        raise CatalogError("协议草稿数量已达上限")
    draft = ProtocolDraft(uuid.uuid4().hex, source_reference, _json(fields), _json(evidence), _json(examples),
                          target_model_id=model_id)
    return replace(catalog, drafts=catalog.drafts + (draft,)), draft.draft_id


def _normalize_evidence(field_evidence: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result = {}
    for key, raw in field_evidence.items():
        if not isinstance(raw, dict) or raw.get("status") not in _EVIDENCE_STATES:
            raise CatalogError(f"字段 {key} 的 evidence status 无效")
        entry = {**raw, "status": raw["status"]}
        if entry["status"] == "confirmed":
            source = str(entry.get("source") or "").strip()
            if not source or source.casefold() in _PLACEHOLDERS:
                raise CatalogError(f"字段 {key} 的 confirmed evidence 必须提供具体 source")
            entry["source"] = source
        result[str(key)] = entry
    return result


def edit_draft(catalog: ProtocolCatalog, draft_id: str, *, fields: dict[str, Any], field_evidence: dict[str, dict[str, Any]], examples: Iterable[dict[str, Any]] | None = None, target_model_id: str | None = None) -> ProtocolCatalog:
    old = _draft(catalog, draft_id)
    if not isinstance(fields, dict) or not isinstance(field_evidence, dict):
        raise CatalogError("fields 和 fieldEvidence 必须是对象")
    example_list = list(examples) if examples is not None else old.examples
    if any(not isinstance(item, dict) for item in example_list):
        raise CatalogError("examples 中每项必须是对象")
    updated = replace(old, fields_json=_json(fields), evidence_json=_json(_normalize_evidence(field_evidence)),
                      examples_json=_json(example_list), confirmation_id="")
    if target_model_id is not None:
        updated = replace(updated, target_model_id=_id(target_model_id, "targetModelId") if target_model_id else "")
    return replace(catalog, drafts=tuple(updated if item.draft_id == draft_id else item for item in catalog.drafts))


def _schema_errors(schema: Any, path: str, depth: int = 0) -> list[str]:
    if depth > 32:
        return [f"{path}: schema 嵌套超过限制"]
    if not isinstance(schema, dict):
        return [f"{path}: schema 必须是对象"]
    errors = [f"{path}: 不支持的 schema 关键字 {key}" for key in schema if key not in _SCHEMA_KEYS]
    kind = schema.get("type")
    if kind is not None and (not isinstance(kind, str) or kind not in _SCHEMA_TYPES):
        errors.append(f"{path}: 不支持的 schema type")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        errors.append(f"{path}.properties: 必须是对象")
    else:
        for name, child in properties.items():
            errors.extend(_schema_errors(child, f"{path}.properties.{name}", depth + 1))
    required = schema.get("required", [])
    if not isinstance(required, list) or any(not isinstance(name, str) for name in required):
        errors.append(f"{path}.required: 必须是字符串数组")
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        errors.append(f"{path}.additionalProperties: 仅支持布尔值")
    if "items" in schema:
        errors.extend(_schema_errors(schema["items"], f"{path}.items", depth + 1))
    if "enum" in schema:
        if not isinstance(schema["enum"], list) or not schema["enum"]:
            errors.append(f"{path}.enum: 必须是非空数组")
        else:
            try:
                _json(schema["enum"])
            except CatalogError:
                errors.append(f"{path}.enum: 必须是 JSON 值")
    return errors


def _matches(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    kind = schema.get("type")
    checks = {
        "object": lambda x: isinstance(x, dict), "array": lambda x: isinstance(x, list),
        "string": lambda x: isinstance(x, str), "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
        "integer": lambda x: isinstance(x, int) and not isinstance(x, bool), "boolean": lambda x: isinstance(x, bool),
        "null": lambda x: x is None,
    }
    if kind and not checks[kind](value):
        return [f"{path}: 值不符合 type={kind}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: 值不在 enum 中"]
    errors = []
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: 缺少字段 {name}")
        properties = schema.get("properties", {})
        for name, child in properties.items():
            if name in value:
                errors.extend(_matches(value[name], child, f"{path}.{name}"))
        if schema.get("additionalProperties") is False:
            errors.extend(f"{path}: 不允许额外字段 {name}" for name in value if name not in properties)
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            errors.extend(_matches(item, schema["items"], f"{path}[{index}]"))
    return errors


def _mqtt_detail_errors(details: Any) -> list[str]:
    if not isinstance(details, dict):
        return ["MQTT 协议缺少 Topic、发送参数、响应参数和结果码明细"]
    errors = []
    topics = details.get("topics")
    if not isinstance(topics, dict):
        errors.append("MQTT Topic 必须是对象")
        topics = {}
    if details.get("topicMode") == "per_operation":
        if not topics:
            errors.append("MQTT 按功能定义的 Topic 不能为空")
        for key, item in topics.items():
            if not isinstance(item, dict):
                errors.append(f"MQTT Topic {key} 必须是对象")
                continue
            if (item.get("direction") not in {"request", "response"}
                    or not item.get("featureId") or not item.get("source")):
                errors.append(f"MQTT Topic {key} 缺少功能、方向或来源")
            if item.get("status") == "not_applicable" and item.get("direction") == "response" and item.get("value") == "":
                continue
            if item.get("status") != "confirmed" or not str(item.get("value") or "").strip():
                errors.append(f"MQTT Topic {key} 尚未确认")
    per_operation = details.get("topicMode") == "per_operation"
    for key in (() if per_operation else ("commandRequest", "commandResponse")):
        item = topics.get(key)
        if isinstance(item, dict) and item.get("status") == "not_applicable":
            errors.append(f"MQTT 必填 Topic {key} 不能标为不适用")
        if not isinstance(item, dict) or not str(item.get("value") or "").strip() or not str(item.get("source") or "").strip():
            errors.append(f"MQTT Topic {key} 缺少原文值或来源")
    for key in (() if per_operation else ("eventRequest", "eventResponse")):
        item = topics.get(key)
        if not isinstance(item, dict):
            errors.append(f"MQTT 可选 Topic {key} 状态未确认")
            continue
        # Older imported drafts had no status field. Preserve their behavior
        # when both the source value and its citation are present.
        status = item.get("status")
        if status is None and str(item.get("value") or "").strip() and str(item.get("source") or "").strip():
            status = "confirmed"
        if status == "not_applicable":
            if item.get("value") != "":
                errors.append(f"MQTT 可选 Topic {key} 不适用时 value 必须为空")
            if not str(item.get("source") or "").strip():
                errors.append(f"MQTT 可选 Topic {key} 不适用时必须填写人工依据")
        elif status != "confirmed":
            errors.append(f"MQTT 可选 Topic {key} 状态未确认")
        elif not str(item.get("value") or "").strip() or not str(item.get("source") or "").strip():
            errors.append(f"MQTT 可选 Topic {key} 已确认但缺少原文值或来源")
    for key, item in (() if per_operation else topics.items()):
        if key in {"commandRequest", "commandResponse", "eventRequest", "eventResponse"}:
            continue
        if not isinstance(item, dict) or not str(item.get("value") or "").strip() or not str(item.get("source") or "").strip():
            errors.append(f"MQTT Topic {key} 缺少原文值或来源")
    for key, required_keys in (("requestParameters", ("scope", "name", "type", "source")),
                               ("responseParameters", ("scope", "name", "type", "source")),
                               ("resultCodes", ("scope", "code", "meaning", "source"))):
        rows = details.get(key)
        if not isinstance(rows, list) or not rows:
            errors.append(f"MQTT {key} 必须包含有原文来源的条目")
            continue
        for index, row in enumerate(rows, 1):
            if not isinstance(row, dict) or any(not isinstance(row.get(name), str) or not row[name].strip()
                                                for name in required_keys):
                errors.append(f"MQTT {key} 第 {index} 项缺少必要内容或来源")
            if key != "resultCodes" and isinstance(row, dict) and row.get("required") is not None and type(row["required"]) is not bool:
                errors.append(f"MQTT {key} 第 {index} 项必填状态无效")
    return errors


def validate_draft(catalog: ProtocolCatalog, draft_id: str) -> tuple[str, ...]:
    draft = _draft(catalog, draft_id)
    if draft.source_reference.startswith(FEATURE_EDIT_SOURCE_PREFIX) or "featureEditBase" in draft.fields:
        return ("单功能草稿请从对应功能编辑器校验、审核和发布，不能作为整份协议版本发布。",)
    fields, evidence = draft.fields, draft.evidence
    errors = []
    for key, item in evidence.items():
        if item["status"] == "conflict":
            errors.append(f"字段存在冲突: {key}")
        elif item["status"] == "unknown":
            errors.append(f"字段尚未确认: {key}")
    for key in _REQUIRED:
        value = fields.get(key)
        if value is None or value == "" or value == {}:
            errors.append(f"缺少必填字段: {key}")
        if key not in evidence:
            errors.append(f"字段尚未确认: {key}")
    for name in ("adapterId", "transport", "displayName", "version"):
        if fields.get(name) is not None:
            try:
                _id(str(fields[name]), name)
            except CatalogError as exc:
                errors.append(str(exc))
    if fields.get("transport") not in {item["id"] for item in catalog.protocol_types}:
        errors.append("transport 必须是已注册协议类型")
    if fields.get("transport") == "mqtt":
        errors.extend(_mqtt_detail_errors(fields.get("mqttDetails")))
        if "mqttDetails" not in evidence:
            errors.append("MQTT 明细缺少已确认的原文证据")
    features = fields.get("features", [])
    if not isinstance(features, list) or any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
                                             or not item.get("id") or not isinstance(item.get("label"), str)
                                             or not item.get("label") or not isinstance(item.get("source"), str)
                                             or not item.get("source") for item in features):
        errors.append("features 必须是包含 id、label、source 的数组")
    elif len({item["id"] for item in features}) != len(features):
        errors.append("features 包含重复功能 ID")
    for key in ("requestSchema", "responseSchema"):
        if key in fields:
            errors.extend(_schema_errors(fields[key], key))
    if not draft.examples:
        errors.append("发布前至少需要一组明确的请求与预期回复示例")
    if isinstance(fields.get("requestSchema"), dict) and isinstance(fields.get("responseSchema"), dict):
        for index, example in enumerate(draft.examples, 1):
            try:
                _json(example)
            except CatalogError as exc:
                errors.append(f"示例 {index}: {exc}")
                continue
            steps = example.get("workflowSteps")
            if steps is not None:
                if not isinstance(steps, list) or not steps or not any(isinstance(step, dict) and step.get("phase") == "main" for step in steps):
                    errors.append(f"示例 {index} 工作流至少需要一个 main 步骤")
                    continue
                if example.get("failurePolicy") in (None, "", {}) or example.get("timeoutPolicy") in (None, "", {}):
                    errors.append(f"示例 {index} 工作流必须明确声明失败和超时策略")
                seen_cleanup = False
                for step_index, step in enumerate(steps, 1):
                    if not isinstance(step, dict) or step.get("phase") not in {"main", "cleanup"}:
                        errors.append(f"示例 {index} 步骤 {step_index} phase 无效")
                        continue
                    if step["phase"] == "cleanup":
                        seen_cleanup = True
                    elif seen_cleanup:
                        errors.append(f"示例 {index} 工作流 main 步骤必须在 cleanup 之前")
                    if "request" not in step or "expectedResponse" not in step:
                        errors.append(f"示例 {index} 步骤 {step_index} 必须明确声明 request 和 expectedResponse")
                        continue
                    if not _schema_errors(fields["requestSchema"], "requestSchema"):
                        errors.extend(_matches(step["request"], example_schema(fields, {**step, "featureId": step.get("featureId", example.get("featureId"))}, "request"), f"示例 {index}.步骤 {step_index}.request"))
                    if not _schema_errors(fields["responseSchema"], "responseSchema"):
                        errors.extend(_matches(step["expectedResponse"], example_schema(fields, {**step, "featureId": step.get("featureId", example.get("featureId"))}, "response"), f"示例 {index}.步骤 {step_index}.expectedResponse"))
                continue
            if "request" not in example or "expectedResponse" not in example:
                errors.append(f"示例 {index} 必须明确声明 request 和 expectedResponse")
                continue
            if not _schema_errors(fields["requestSchema"], "requestSchema"):
                errors.extend(_matches(example["request"], example_schema(fields, example, "request"), f"示例 {index}.request"))
            if not _schema_errors(fields["responseSchema"], "responseSchema"):
                errors.extend(_matches(example["expectedResponse"], example_schema(fields, example, "response"), f"示例 {index}.expectedResponse"))
    return tuple(errors)


def confirm_for_publication(catalog: ProtocolCatalog, draft_id: str, *, confirmed: bool) -> tuple[ProtocolCatalog, str]:
    if confirmed is not True:
        raise CatalogError("发布前必须明确确认该草稿")
    errors = validate_draft(catalog, draft_id)
    if errors:
        raise CatalogError("草稿未通过验证: " + "; ".join(errors))
    draft = _draft(catalog, draft_id)
    if not draft.target_model_id:
        raise CatalogError("发布前必须选择已发布型号")
    token = uuid.uuid4().hex
    updated = replace(draft, confirmation_id=token)
    return replace(catalog, drafts=tuple(updated if item.draft_id == draft_id else item for item in catalog.drafts)), token


def publish_draft(catalog: ProtocolCatalog, draft_id: str, *, confirmation_id: str) -> tuple[ProtocolCatalog, ProtocolReference]:
    draft = _draft(catalog, draft_id)
    if draft.source_reference.startswith(FEATURE_EDIT_SOURCE_PREFIX) or "featureEditBase" in draft.fields:
        raise CatalogError("单功能草稿请从对应功能编辑器校验、审核和发布，不能作为整份协议版本发布。")
    if not confirmation_id or draft.confirmation_id != confirmation_id:
        raise CatalogError("缺少有效的发布确认")
    errors = validate_draft(catalog, draft_id)
    if errors:
        raise CatalogError("草稿未通过验证: " + "; ".join(errors))
    fields = draft.fields
    identity = (fields["adapterId"], fields["transport"], fields["version"])
    if any((item.adapter_id, item.transport, item.version) == identity for item in catalog.published):
        raise CatalogError("相同传输、适配器和版本已存在")
    current = next((item for item in catalog.bindings if item.model_id == draft.target_model_id and item.reference.transport == fields["transport"]), None)
    if current:
        raise CatalogError("目标型号已绑定该协议类型的其他版本，请先显式解绑或改绑")
    item = PublishedProtocol(*identity, uuid.uuid4().hex, draft.source_reference, _json(fields), _json(draft.examples), _json(draft.evidence))
    ref = ProtocolReference(item.adapter_id, item.transport, item.version)
    released = replace(catalog, drafts=tuple(d for d in catalog.drafts if d.draft_id != draft_id),
                       published=catalog.published + (item,))
    return bind_version(released, draft.target_model_id, ref), ref


def bind_version(catalog: ProtocolCatalog, model_id: str, reference: ProtocolReference,
                 supported_features: dict[str, str] | None = None) -> ProtocolCatalog:
    if reference.kind != "published":
        raise CatalogError("只能绑定已发布协议版本")
    published = next((item for item in catalog.published if
                      (item.adapter_id, item.transport, item.version) == (reference.adapter_id, reference.transport, reference.version)), None)
    if published is None:
        raise CatalogError("绑定目标必须是已发布版本")
    feature_ids = {item["id"] for item in published.metadata.get("features", [])}
    if supported_features is None:
        supported_features = {}
    if not isinstance(supported_features, dict) or any(key not in feature_ids or value not in {"supported", "unsupported", "unknown"}
                                                        for key, value in supported_features.items()):
        raise CatalogError("型号功能必须来自所选协议版本，且状态为支持、不支持或待确认")
    supported_features = {**dict.fromkeys(sorted(feature_ids), "supported"), **supported_features}
    binding = ProtocolBinding(_id(model_id, "modelId"), reference, _json(supported_features))
    retained = tuple(item for item in catalog.bindings if (item.model_id, item.reference.transport) != (binding.model_id, reference.transport))
    return replace(catalog, bindings=retained + (binding,))


def rollback_binding(catalog: ProtocolCatalog, model_id: str, transport: str, adapter_id: str, version: str) -> ProtocolCatalog:
    """Rollback one model by changing its version reference; revisions stay immutable."""
    return bind_version(catalog, model_id, ProtocolReference(_id(adapter_id, "adapterId"), _id(transport, "transport"), _id(version, "version")))


def unbind_version(catalog: ProtocolCatalog, model_id: str, transport: str) -> ProtocolCatalog:
    """Remove an explicit binding to restore the legacy compatibility path."""
    model_id = _id(model_id, "modelId")
    if transport not in {item["id"] for item in catalog.protocol_types}:
        raise CatalogError("transport 必须是已注册协议类型")
    return replace(catalog, bindings=tuple(
        item for item in catalog.bindings if (item.model_id, item.reference.transport) != (model_id, transport)
    ))


def resolve_binding(catalog: ProtocolCatalog, model_id: str, transport: str, *, legacy_fallback: ProtocolReference | None = None) -> ProtocolReference | None:
    binding = next((item for item in catalog.bindings if item.model_id == model_id and item.reference.transport == transport), None)
    if binding:
        return binding.reference
    return legacy_fallback if legacy_fallback and legacy_fallback.transport == transport and legacy_fallback.kind == "builtin" else None


def is_executable(
    catalog: ProtocolCatalog,
    model_id: str,
    reference: ProtocolReference,
    *,
    supported_adapters: Iterable[tuple[str, str, str]] = (),
    legacy_fallback: ProtocolReference | None = None,
) -> bool:
    """Fail closed unless the selected model ref points at an installed adapter."""
    if (reference.transport, reference.adapter_id, reference.version) not in set(supported_adapters):
        return False
    selected = resolve_binding(catalog, model_id, reference.transport, legacy_fallback=legacy_fallback)
    exists = reference.kind == "builtin" and reference == legacy_fallback or reference.kind == "published" and any(
        (item.transport, item.adapter_id, item.version) == (reference.transport, reference.adapter_id, reference.version)
        for item in catalog.published
    )
    return bool(exists and reference == selected)


def _draft(catalog: ProtocolCatalog, draft_id: str) -> ProtocolDraft:
    match = next((item for item in catalog.drafts if item.draft_id == draft_id), None)
    if match is None:
        raise CatalogError("协议草稿不存在")
    return match
