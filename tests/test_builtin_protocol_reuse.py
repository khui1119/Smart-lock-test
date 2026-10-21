from copy import deepcopy
from dataclasses import replace

import pytest

from automation.device_profiles import load_device_profile_catalog
from automation.protocol_catalog import CatalogError, ProtocolCatalog, ProtocolReference, is_executable
from automation.protocol_catalog_service import empty_document, operate


@pytest.fixture
def context():
    profiles = {item.model_id: item for item in load_device_profile_catalog(strict=True).list_published()}
    source = profiles["001"]
    profiles["NEW"] = replace(source, model_id="NEW", profile_id="NEW", capabilities={}, capability_overrides={},
                              template_snapshot=replace(source.template_snapshot, template_id="BLANK_PROFILE", capabilities={}),
                              protocol_types=("mqtt", "ble"))
    return {"model_ids": set(profiles), "profiles": profiles,
            "model_protocol_types": {key: value.protocol_types for key, value in profiles.items()}}


def choices(document, context):
    return operate(document, "list", {}, **context)[1]["builtinChoices"]


def test_builtin_choices_are_read_only_and_separate_model_variants(context):
    document = empty_document()
    before = deepcopy(document)
    items = choices(document, context)
    assert {(row["transport"], row["sourceModelId"]) for row in items} == {
        ("mqtt", "001"), ("mqtt", "002"), ("ble", "001"), ("ble", "002"), ("ble", "K004"), ("ble", "004_FP")}
    assert all(row["metadata"]["features"] for row in items)
    assert document == before
    assert document["catalog"]["published"] == []


@pytest.mark.parametrize("transport", ["mqtt", "ble"])
def test_builtin_reuse_preserves_definitions_binds_and_roundtrips(context, transport):
    document = empty_document()
    option = next(row for row in choices(document, context) if row["transport"] == transport and row["sourceModelId"] == "001")
    feature = option["metadata"]["features"][0]["id"]
    body = {"revision": 0, "modelId": "NEW", "transport": transport, "reference": option["reference"],
            "supportedFeatures": {feature: "supported"}}
    before = deepcopy(document)
    updated, result = operate(document, "bind", body, **context)
    assert document == before
    assert len(updated["catalog"]["published"]) == 1
    assert len(updated["catalog"]["bindings"]) == 1
    assert result["reference"]["kind"] == "published"
    snapshot = updated["catalog"]["published"][0]
    assert snapshot["metadata"]["builtinSource"] == option["reference"]
    assert len(snapshot["metadata"]["features"]) == len(option["metadata"]["features"])
    # Compare actual operation variants, Topics and response expectations to the source.
    for row in option["metadata"]["features"]:
        _, source = operate(document, "feature-definition", {"modelId": "001", "transport": transport,
            "featureId": row["id"], "source": {"kind": "builtin", "adapterId": option["adapterId"], "version": "legacy"},
            "publishedOnly": True}, **context)
        assert snapshot["metadata"]["featureDefinitions"][row["id"]] == source["definition"]
    _, loaded = operate(updated, "feature-definition", {"modelId": "NEW", "transport": transport,
        "featureId": feature, "source": result["reference"], "publishedOnly": True}, **context)
    assert loaded["definition"]["supportStatus"] == "supported"
    assert loaded["definition"].get("operationVariants") == snapshot["metadata"]["featureDefinitions"][feature].get("operationVariants")
    repeated, again = operate(updated, "bind", {**body, "revision": 1}, **context)
    assert again["reference"] == result["reference"]
    assert repeated["catalog"]["published"] == updated["catalog"]["published"], "reuse must not duplicate or mutate snapshots"
    catalog = ProtocolCatalog.from_dict(repeated["catalog"])
    assert not is_executable(catalog, "NEW", ProtocolReference.from_dict(result["reference"]))
    assert context["profiles"]["NEW"].capabilities == {}, "binding cannot confer built-in device capabilities"


@pytest.mark.parametrize("change", [
    {"sourceModelId": "NEW"}, {"sourceModelId": "missing"}, {"adapterId": "forged"},
    {"version": "stale"}, {"transport": "custom"},
])
def test_invalid_builtin_sources_are_rejected_without_mutation(context, change):
    document = empty_document()
    option = choices(document, context)[0]
    with pytest.raises(CatalogError, match="来源或版本"):
        operate(document, "bind", {"revision": 0, "modelId": "NEW", "reference": {**option["reference"], **change}}, **context)
    assert document == empty_document()


def test_reuse_enforces_feature_scope_revision_and_target_transport(context):
    document = empty_document()
    reference = next(row["reference"] for row in choices(document, context) if row["transport"] == "ble")
    body = {"revision": 0, "modelId": "NEW", "reference": reference}
    with pytest.raises(CatalogError, match="型号功能"):
        operate(document, "bind", {**body, "supportedFeatures": {"forged": "supported"}}, **context)
    with pytest.raises(CatalogError, match="其他页面"):
        operate(document, "bind", {**body, "revision": 1}, **context)
    context["model_protocol_types"]["NEW"] = ("mqtt",)
    with pytest.raises(CatalogError, match="协议类型未关联"):
        operate(document, "bind", body, **context)
    assert document == empty_document()
