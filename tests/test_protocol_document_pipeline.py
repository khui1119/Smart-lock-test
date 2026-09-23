"""Offline import to model-scoped generated case simulation."""

from automation.generated_case_draft_service import empty_document as empty_cases
from automation.generated_case_draft_service import operate as case_operation
from automation.protocol_catalog_service import empty_document as empty_protocols
from automation.protocol_catalog_service import operate as protocol_operation
from automation.protocol_document_import import extract_protocol_document


def test_import_review_bind_and_simulate_without_device_io():
    text = '''# 海外锁 MQTT 协议文档 V2.0.9
## 2.1 配置查询 getConfig
请求示例
```json
{"serialNo":"1234567890","uuid":"device001","cmd":"getConfig","data":"netInfo"}
```
返回示例
```json
{"serialNo":"1234567890","uuid":"device001","cmd":"getConfig","code":"000000","data":{}}
```
'''
    extraction = extract_protocol_document("sample.md", text)
    assert extraction["fields"]["version"] == "2.0.9"
    protocol, imported = protocol_operation(empty_protocols(), "import", {"revision": 0, **extraction})
    draft_id = imported["draftId"]
    assert protocol_operation(protocol, "validate", {"draftId": draft_id})[1]["issues"] == []
    protocol, confirmed = protocol_operation(protocol, "confirm", {"revision": 1, "draftId": draft_id, "confirmed": True})
    protocol, published = protocol_operation(protocol, "publish", {
        "revision": 2, "draftId": draft_id, "confirmationId": confirmed["confirmationId"],
    })
    cases, generated = case_operation(empty_cases(), "generate", {
        "revision": 0, "reference": published["reference"],
    }, protocol_document=protocol)
    case_id = generated["drafts"][0]["caseId"]
    assert len(generated["drafts"]) == 1  # explicit example covers this command
    protocol, _ = protocol_operation(protocol, "bind", {
        "revision": 3, "modelId": "002", "reference": published["reference"],
        "supportedFeatures": {"getConfig": "supported"},
    }, model_ids={"002"})
    mock = {"code": "000000"}
    assert case_operation(cases, "simulate", {
        "modelId": "002", "caseId": case_id, "mockReply": mock,
    }, protocol_document=protocol)[1]["status"] == "blocked"
    cases, _ = case_operation(cases, "review", {"revision": 1, "caseId": case_id},
                              protocol_document=protocol, reviewer="offline-test")
    result = case_operation(cases, "simulate", {
        "modelId": "002", "caseId": case_id, "mockReply": mock,
    }, protocol_document=protocol)[1]
    assert result["status"] == "passed"
    assert result["sent"] is False
    assert case_operation(cases, "simulate", {
        "modelId": "002", "caseId": case_id, "mockReply": {"code": "200000"},
    }, protocol_document=protocol)[1]["status"] == "failed"
    assert case_operation(cases, "simulate", {
        "modelId": "001", "caseId": case_id, "mockReply": mock,
    }, protocol_document=protocol)[1]["status"] == "blocked"
