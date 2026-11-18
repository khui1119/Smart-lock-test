"""Expose existing built-in definitions as reusable, immutable protocol copies."""
from dataclasses import replace
import hashlib
import json

from automation.protocol_catalog import CatalogError, PublishedProtocol, ProtocolReference


def builtin_choices(document, profiles, builtins):
    from automation.capability_catalog import CAPABILITIES
    from automation.catalog_recycle import require_active
    from automation.device_profile_service import effective_profile_protocol_types

    choices = []
    allowed = {"mqtt": {"001", "002"}, "ble": {"001", "002", "K004", "004_FP"}}
    bindings = document["catalog"].get("bindings", [])
    for builtin in builtins:
        transport = builtin["transport"]
        for model_id, profile in sorted((profiles or {}).items()):
            if (model_id not in allowed.get(transport, set()) or not profile.version
                    or profile.template_snapshot.template_id == "BLANK_PROFILE"
                    or transport not in effective_profile_protocol_types(profile, document)
                    or any(row["modelId"] == model_id and row["reference"]["transport"] == transport for row in bindings)):
                continue
            try:
                require_active(document, model_id, 'feature', transport)
            except CatalogError:
                continue
            features = []
            for feature_id, status in profile.capabilities.items():
                capability = CAPABILITIES.get(feature_id)
                if not capability or capability.scope not in {"shared", transport} or status == "unsupported":
                    continue
                try:
                    require_active(document, model_id, "feature", transport, feature_id)
                except CatalogError:
                    continue
                features.append({"id": feature_id, "label": capability.label})
            reference = {"kind": "builtin", "adapterId": builtin["protocolId"], "transport": transport,
                         "version": profile.version, "sourceModelId": model_id}
            choices.append({**reference, "reference": reference, "metadata": {
                "displayName": f'{builtin["displayName"]}（{profile.display_name or model_id}）', "features": features}})
    return choices


def copy_builtin(document, catalog, reference, profiles, builtins):
    from automation.protocol_catalog_service import operate

    choice = next((item for item in builtin_choices(document, profiles, builtins) if item["reference"] == reference), None)
    if choice is None:
        raise CatalogError("内置协议来源或版本已变化，请刷新后重新选择")
    definitions = {}
    features = []
    source_model = reference["sourceModelId"]
    for feature in choice["metadata"]["features"]:
        _, result = operate(document, "feature-definition", {
            "modelId": source_model, "transport": reference["transport"], "featureId": feature["id"],
            "source": {"kind": "builtin", "adapterId": reference["adapterId"], "version": "legacy"},
            "publishedOnly": True,
        }, model_ids=set(profiles), profiles=profiles)
        definitions[feature["id"]] = result["definition"]
        features.append({**feature, "label": result["definition"].get("featureLabel") or feature["label"]})
    metadata = {**choice["metadata"], "features": features, "featureDefinitions": definitions, "builtinSource": reference}
    encoded = json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    version = hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:24]
    adapter_id = f'copy.{reference["adapterId"]}.{source_model}'
    metadata.update(adapterId=adapter_id, transport=reference["transport"], version=version)
    encoded = json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    copied_reference = ProtocolReference(adapter_id, reference["transport"], version)
    if not any((item.adapter_id, item.transport, item.version) == (adapter_id, reference["transport"], version)
               for item in catalog.published):
        snapshot = PublishedProtocol(adapter_id, reference["transport"], version, f"builtin-copy-{version}",
                                     f'builtin:{reference["adapterId"]}:{source_model}:{reference["version"]}',
                                     encoded, "[]", "{}")
        catalog = replace(catalog, published=catalog.published + (snapshot,))
    return catalog, copied_reference
