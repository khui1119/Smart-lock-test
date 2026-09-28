import pytest

from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import local_api
from automation.protocol_catalog_service import empty_document, operate


def test_local_protocol_catalog_persists_review_and_rejects_stale_edit(tmp_path):
    path = tmp_path / "protocol_catalog.json"
    initial = local_api("list", path=path)
    assert initial["revision"] == 0
    assert [(item["displayName"], item["status"]) for item in initial["builtins"]] == [
        ("海外锁 MQTT 协议", "builtin"), ("海外锁 BLE 协议", "builtin")]
    assert not initial["catalog"]["published"]
    fields = {"adapterId": "sample", "transport": "mqtt", "displayName": "Sample", "version": "1",
              "requestSchema": {"type": "object", "required": ["cmd"]}, "responseSchema": {"type": "object"},
        "mqttDetails": {"topics": {"commandRequest": {"value": "cmd/{uuid}", "source": "sample.md section 1"},
                                            "commandResponse": {"value": "cmd/reply", "source": "sample.md section 1"},
                                            "eventRequest": {"value": "event", "source": "sample.md section 2", "status": "confirmed"},
                                            "eventResponse": {"value": "event/reply", "source": "sample.md section 2", "status": "confirmed"}},
                              "requestParameters": [{"scope": "common", "name": "cmd", "type": "string", "source": "sample.md section 1"}],
                              "responseParameters": [{"scope": "common", "name": "code", "type": "string", "source": "sample.md section 1"}],
                              "resultCodes": [{"scope": "common", "code": "000000", "meaning": "成功", "source": "sample.md section 1"}]}}
    evidence = {key: {"status": "confirmed", "source": "sample.md section 1"} for key in fields}
    imported = local_api("import", {"revision": 0, "targetModelId": "001", "sourceReference": "sample.md", "fields": fields,
                                    "fieldEvidence": evidence, "examples": [{"request": {"cmd": "read"}, "expectedResponse": {}}]}, path=path)
    draft_id = imported["draftId"]
    assert imported["revision"] == 1
    with pytest.raises(CatalogError, match="其他页面修改"):
        local_api("edit", {"revision": 0, "draftId": draft_id, "fields": fields, "fieldEvidence": evidence}, path=path)
    assert local_api("validate", {"draftId": draft_id}, path=path)["issues"] == []
    confirmed = local_api("confirm", {"revision": 1, "draftId": draft_id, "confirmed": True}, path=path)
    published = local_api("publish", {"revision": 2, "draftId": draft_id,
                                       "confirmationId": confirmed["confirmationId"]}, path=path)
    assert published["catalog"]["published"][0]["version"] == "1"
    assert published["catalog"]["bindings"][0]["modelId"] == "001"
    assert local_api("list", path=path)["revision"] == 3


def test_document_preview_extracts_without_persisting_source(tmp_path):
    path = tmp_path / "protocol_catalog.json"
    text = '# 海外锁 MQTT 协议文档 V2.0.9\n## 查询 getConfig\n'
    preview = local_api("preview-document", {"sourceReference": "sample.md", "documentText": text}, path=path)
    assert preview["extraction"]["fields"]["version"] == "2.0.9"
    assert not path.exists()


def test_bind_is_per_published_model_and_can_restore_legacy_fallback():
    document = empty_document()
    fields = {"adapterId": "sample", "transport": "ble", "displayName": "Sample", "version": "1",
              "requestSchema": {"type": "object"}, "responseSchema": {"type": "object"}}
    evidence = {key: {"status": "confirmed", "source": "sample.md section 1"} for key in fields}
    document, imported = operate(document, "import", {"revision": 0, "targetModelId": "001", "sourceReference": "sample.md", "fields": fields,
                                                      "fieldEvidence": evidence, "examples": [{"request": {}, "expectedResponse": {}}]}, model_ids={"001"})
    document, confirmed = operate(document, "confirm", {"revision": 1, "draftId": imported["draftId"], "confirmed": True})
    document, published = operate(document, "publish", {"revision": 2, "draftId": imported["draftId"],
                                                        "confirmationId": confirmed["confirmationId"]}, model_ids={"001"})
    unchanged, generated = operate(document, "generate-cases", {"reference": published["reference"]})
    assert unchanged["revision"] == document["revision"]
    assert len(generated["drafts"]) == 1
    assert generated["drafts"][0]["status"] == "draft"
    assert generated["drafts"][0]["executable"] is False
    assert generated["drafts"][0]["expectedStatus"] == "unknown"
    with pytest.raises(CatalogError, match="尚未发布"):
        operate(document, "generate-cases", {"reference": {**published["reference"], "version": "missing"}})
    bind = {"revision": 3, "modelId": "001", "reference": published["reference"]}
    with pytest.raises(CatalogError, match="已发布型号"):
        operate(document, "bind", bind, model_ids={"002"})
    document, _ = operate(document, "bind", bind, model_ids={"001", "002"})
    assert [(item["modelId"], item["reference"]["transport"]) for item in document["catalog"]["bindings"]] == [("001", "ble")]
    document, _ = operate(document, "unbind", {"revision": 4, "modelId": "001", "transport": "ble"}, model_ids={"001"})
    assert not document["catalog"]["bindings"]
