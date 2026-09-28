import pytest

from automation.generated_case_draft_service import empty_document as empty_case_document, operate as case_operate
from automation.protocol_catalog import CatalogError, ProtocolCatalog, import_draft, validate_draft
from automation.protocol_catalog_service import empty_document, normalize_document, operate


def _custom_protocol():
    document = empty_document()
    document, _ = operate(document, "add-type", {"revision": 0, "id": "serial-v1", "displayName": "Serial v1"})
    fields = {"adapterId": "vendor.serial", "transport": "serial-v1", "displayName": "Serial lock",
              "version": "1", "requestSchema": {"type": "object"}, "responseSchema": {"type": "object"}}
    evidence = {key: {"status": "confirmed", "source": "spec section 1"} for key in fields}
    document, imported = operate(document, "import", {
        "revision": 1, "targetModelId": "model-A", "sourceReference": "serial.md",
        "fields": fields, "fieldEvidence": evidence,
        "examples": [{"request": {"op": "read"}, "expectedResponse": {"ok": True}, "expectedStatus": "OK"}],
    }, model_ids={"model-A"})
    document, confirmed = operate(document, "confirm", {
        "revision": 2, "draftId": imported["draftId"], "confirmed": True,
    })
    return operate(document, "publish", {
        "revision": 3, "draftId": imported["draftId"], "confirmationId": confirmed["confirmationId"],
    }, model_ids={"model-A"})


def test_legacy_catalog_migrates_builtin_types_and_rejects_duplicate_or_unregistered_type():
    legacy = {"schemaVersion": 1, "revision": 0, "catalog": {"drafts": [], "published": [], "bindings": []}}
    normalized = normalize_document(legacy)
    assert normalized["catalog"]["protocolTypes"] == [
        {"id": "mqtt", "displayName": "MQTT"}, {"id": "ble", "displayName": "BLE"},
    ]
    with pytest.raises(CatalogError, match="已存在"):
        operate(normalized, "add-type", {"revision": 0, "id": "mqtt", "displayName": "Duplicate"})
    with pytest.raises(CatalogError, match="类型 ID"):
        operate(normalized, "add-type", {"revision": 0, "id": "[", "displayName": "Invalid"})
    catalog = ProtocolCatalog.from_dict(normalized["catalog"])
    draft = {"draftId": "d", "sourceReference": "spec", "fields": {"adapterId": "a", "transport": "bogus",
        "displayName": "A", "version": "1", "requestSchema": {}, "responseSchema": {}},
        "fieldEvidence": {}, "examples": []}
    invalid, draft_id = import_draft(
        catalog, source_reference="spec", fields=draft["fields"], field_evidence={},
    )
    assert any("已注册协议类型" in issue for issue in validate_draft(invalid, draft_id))


def test_import_requires_published_target_and_publish_atomically_binds_without_overwrite():
    document = empty_document()
    document, _ = operate(document, "add-type", {"revision": 0, "id": "serial-v1", "displayName": "Serial v1"})
    fields = {"adapterId": "vendor.serial", "transport": "serial-v1", "displayName": "Serial lock",
              "version": "1", "requestSchema": {"type": "object"}, "responseSchema": {"type": "object"}}
    evidence = {key: {"status": "confirmed", "source": "spec section 1"} for key in fields}
    with pytest.raises(CatalogError, match="必须选择已发布型号"):
        operate(document, "import", {"revision": 1, "sourceReference": "spec", "fields": fields, "fieldEvidence": evidence}, model_ids={"model-A"})
    document, imported = operate(document, "import", {"revision": 1, "targetModelId": "model-A", "sourceReference": "spec",
        "fields": fields, "fieldEvidence": evidence, "examples": [{"request": {}, "expectedResponse": {}}]}, model_ids={"model-A"})
    document, confirmed = operate(document, "confirm", {"revision": 2, "draftId": imported["draftId"], "confirmed": True})
    before = document
    with pytest.raises(CatalogError, match="必须选择已发布型号"):
        operate(document, "publish", {"revision": 3, "draftId": imported["draftId"], "confirmationId": confirmed["confirmationId"]}, model_ids=set())
    assert document == before
    document, published = operate(document, "publish", {"revision": 3, "draftId": imported["draftId"], "confirmationId": confirmed["confirmationId"]}, model_ids={"model-A"})
    assert len(document["catalog"]["published"]) == len(document["catalog"]["bindings"]) == 1
    binding = document["catalog"]["bindings"][0]
    assert binding["modelId"] == "model-A" and binding["reference"] == published["reference"]
    assert binding["supportedFeatures"] == {}
    second, imported2 = operate(document, "import", {"revision": 4, "targetModelId": "model-A", "sourceReference": "spec2",
        "fields": {**fields, "version": "2"}, "fieldEvidence": evidence,
        "examples": [{"request": {}, "expectedResponse": {}}]}, model_ids={"model-A"})
    second, confirmed2 = operate(second, "confirm", {"revision": 5, "draftId": imported2["draftId"], "confirmed": True})
    with pytest.raises(CatalogError, match="先显式解绑或改绑"):
        operate(second, "publish", {"revision": 6, "draftId": imported2["draftId"], "confirmationId": confirmed2["confirmationId"]}, model_ids={"model-A"})
    assert len(second["catalog"]["published"]) == 1


def test_custom_type_generated_case_can_be_saved_and_reviewed_but_simulation_stays_blocked():
    protocol, published = _custom_protocol()
    reference = published["reference"]
    drafts, generated = case_operate(empty_case_document(), "generate", {
        "revision": 0, "reference": reference, "modelId": "model-A",
    }, protocol_document=protocol)
    draft = generated["drafts"][0]
    assert draft["transport"] == "serial-v1" and draft["executable"] is False
    drafts, saved = case_operate(drafts, "save", {"revision": 1, "draft": draft})
    drafts, reviewed = case_operate(drafts, "review", {"revision": 2, "caseId": draft["caseId"], "modelId": "model-A"},
                                     protocol_document=protocol, reviewer="offline")
    assert reviewed["drafts"][0]["review"]["status"] == "confirmed"
    result = case_operate(drafts, "simulate", {"caseId": draft["caseId"], "modelId": "model-A", "mockReply": {"ok": True}},
                          protocol_document=protocol)[1]
    assert result["status"] == "blocked" and result["sent"] is False
