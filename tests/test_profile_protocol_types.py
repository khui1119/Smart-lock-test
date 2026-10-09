from __future__ import annotations

import json

import pytest

from automation import device_profile_service, protocol_catalog_service
from automation.device_profiles import DeviceProfileCatalog, ProfileError, load_device_profile_catalog
from automation.protocol_catalog import ProtocolCatalog


def _catalog(tmp_path):
    path = tmp_path / "device_profiles.json"
    path.write_text(json.dumps(load_device_profile_catalog().to_dict()), encoding="utf-8")
    return load_device_profile_catalog(path, strict=True)


def _draft(model_id, **extra):
    return {"draft": {
        "modelId": model_id,
        "displayName": model_id,
        "templateId": device_profile_service.BLANK_TEMPLATE_ID,
        "templateVersion": device_profile_service.BLANK_TEMPLATE_VERSION,
        "capabilityOverrides": {},
        **extra,
    }}


def test_legacy_missing_and_explicit_empty_protocol_types(tmp_path):
    catalog = _catalog(tmp_path)
    draft = _draft("LEGACY_NO_TYPES")
    saved = device_profile_service.save_device_profile_draft(draft, catalog=catalog)
    assert "protocolTypes" not in saved["profile"]
    assert catalog.get_profile("LEGACY_NO_TYPES", "draft").protocol_types is None
    published = device_profile_service.publish_device_profile("LEGACY_NO_TYPES", draft, catalog=catalog)
    assert "protocolTypes" not in published["profile"]
    reopened = load_device_profile_catalog(catalog.path, strict=True)
    assert reopened.get_profile("LEGACY_NO_TYPES", "published").protocol_types is None
    with pytest.raises(ProfileError, match="至少选择一个协议类型"):
        device_profile_service.normalize_device_profile_draft(catalog, _draft("EMPTY_TYPES", protocolTypes=[]))


def test_explicit_custom_multi_type_round_trip_and_cloud_registry(monkeypatch, tmp_path):
    catalog = _catalog(tmp_path)
    custom_catalog = ProtocolCatalog().add_type("radio_mesh", "Radio Mesh")
    cloud_document = {"schemaVersion": 1, "revision": 4, "catalog": custom_catalog.to_dict()}
    monkeypatch.setattr(protocol_catalog_service, "local_api", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("cloud path read local registry")))
    draft = _draft("MULTI_TYPE", protocolTypes=["mqtt", "radio_mesh"])
    result = device_profile_service.save_device_profile_draft(
        draft, catalog=catalog, protocol_catalog_document=cloud_document
    )
    assert result["profile"]["protocolTypes"] == ["mqtt", "radio_mesh"]
    reopened = load_device_profile_catalog(catalog.path, strict=True)
    assert reopened.get_profile("MULTI_TYPE", "draft").protocol_types == ("mqtt", "radio_mesh")
    published = device_profile_service.publish_device_profile(
        "MULTI_TYPE", draft, catalog=catalog, protocol_catalog_document=cloud_document
    )
    assert published["profile"]["effectiveProtocolTypes"] == ["mqtt", "radio_mesh"]
    assert load_device_profile_catalog(catalog.path, strict=True).get_profile("MULTI_TYPE", "published").protocol_types == ("mqtt", "radio_mesh")


def test_local_custom_registry_and_source_type_intersection(monkeypatch, tmp_path):
    catalog = _catalog(tmp_path)
    custom_catalog = ProtocolCatalog().add_type("radio_mesh", "Radio Mesh")
    local_document = {"schemaVersion": 1, "revision": 2, "catalog": custom_catalog.to_dict()}
    monkeypatch.setattr(protocol_catalog_service, "local_api", lambda *_args, **_kwargs: local_document)
    normalized = device_profile_service.normalize_device_profile_draft(
        catalog, _draft("LOCAL_CUSTOM", protocolTypes=["radio_mesh"])
    )[1]
    assert normalized["protocolTypes"] == ["radio_mesh"]

    ble_only = {"schemaVersion": 1, "revision": 0, "catalog": ProtocolCatalog().to_dict()}
    with pytest.raises(ProfileError, match="基础型号未支持全部所选协议类型"):
        device_profile_service.normalize_device_profile_draft(catalog, {"draft": {
            "modelId": "MULTI_FROM_BLE", "displayName": "Multi from BLE",
            "templateId": "K004", "templateVersion": catalog.get_profile("K004", "published").version,
            "capabilityOverrides": {}, "protocolTypes": ["mqtt", "ble"],
        }}, protocol_catalog_document=ble_only)
    allowed = device_profile_service.normalize_device_profile_draft(catalog, {"draft": {
        "modelId": "BLE_COPY", "displayName": "BLE Copy",
        "templateId": "K004", "templateVersion": catalog.get_profile("K004", "published").version,
        "capabilityOverrides": {}, "protocolTypes": ["ble"],
    }}, protocol_catalog_document=ble_only)[1]
    assert allowed["protocolTypes"] == ["ble"]


def test_omitted_edit_field_preserves_declared_types_and_rejects_bound_type_removal(tmp_path):
    document = load_device_profile_catalog().to_dict()
    record = next(item for item in document["profiles"] if item["profileId"] == "001")
    record["published"]["protocolTypes"] = ["mqtt"]
    catalog = DeviceProfileCatalog.from_document(document, strict=True)
    profile = catalog.get_profile("001", "published")
    old_edit = {"draft": {
        "modelId": "001", "displayName": profile.display_name,
        "templateId": profile.template_snapshot.template_id,
        "templateVersion": profile.template_snapshot.template_version,
        "capabilityOverrides": {},
    }}
    normalized = device_profile_service.normalize_device_profile_draft(catalog, old_edit)[1]
    assert normalized["protocolTypes"] == ["mqtt"]

    conflicting = {"schemaVersion": 1, "revision": 0, "catalog": {
        **ProtocolCatalog().to_dict(),
        "published": [{
            "adapterId": "ble-adapter", "transport": "ble", "version": "1",
            "revisionId": "r1", "sourceReference": "spec", "metadata": {
                "adapterId": "ble-adapter", "transport": "ble", "version": "1",
            },
        }],
        "bindings": [{"modelId": "001", "reference": {
            "adapterId": "ble-adapter", "transport": "ble", "version": "1", "kind": "published",
        }}],
    }}
    with pytest.raises(ProfileError, match="已绑定协议类型与型号声明冲突"):
        device_profile_service.normalize_device_profile_draft(
            catalog, old_edit, protocol_catalog_document=conflicting
        )
    # A previously saved draft must be rechecked if bindings change before publication.
    catalog.path = tmp_path / "profiles.json"
    device_profile_service.save_device_profile_draft(old_edit, catalog=catalog,
        protocol_catalog_document=protocol_catalog_service.empty_document())
    before = catalog.path.read_bytes()
    with pytest.raises(ProfileError, match="已绑定协议类型与型号声明冲突"):
        device_profile_service.publish_device_profile("001", {}, catalog=catalog,
            protocol_catalog_document=conflicting)
    assert catalog.path.read_bytes() == before
