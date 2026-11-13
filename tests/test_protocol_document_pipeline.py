"""Offline import to model-scoped generated case simulation."""

from automation.generated_case_draft_service import empty_document as empty_cases
from automation.generated_case_draft_service import operate as case_operation
from automation.protocol_catalog_service import empty_document as empty_protocols
from automation.protocol_catalog_service import operate as protocol_operation
from automation.protocol_document_import import extract_protocol_document


def test_import_review_bind_and_simulate_without_device_io():
    text = '''# 海外锁 MQTT 协议文档 V2.0.9
## Topic 规则
下行指令 Topic：`access_device/v1/cmd/{#uuid}`
设备上行应答 Topic：`access_device/v1/cmd/reply`
设备主动上行事件 Topic：`access_device/v1/event`
平台事件应答 Topic：`access_device/v1/event/{#uuid}/reply`
## 通用字段说明
|参数名|说明|类型|必须|备注|
|---|---|---|---|---|
|serialNo|序号|string|是|应答回显|
|cmd|指令|string|是|命令名称|
|code|结果码|string|否|应答字段|
## 4.1 全局结果码表
|分类|code|含义|
|---|---|---|
|成功|000000|执行成功|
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
    protocol, imported = protocol_operation(empty_protocols(), "import", {"revision": 0, "targetModelId": "002", **extraction}, model_ids={"002"})
    draft_id = imported["draftId"]
    assert protocol_operation(protocol, "validate", {"draftId": draft_id})[1]["issues"] == []
    protocol, confirmed = protocol_operation(protocol, "confirm", {"revision": 1, "draftId": draft_id, "confirmed": True})
    protocol, published = protocol_operation(protocol, "publish", {
        "revision": 2, "draftId": draft_id, "confirmationId": confirmed["confirmationId"],
    }, model_ids={"002"})
    protocol, _ = protocol_operation(protocol, "bind", {
        "revision": 3, "modelId": "002", "reference": published["reference"],
        "supportedFeatures": {"getConfig": "supported"},
    }, model_ids={"002"})
    cases, generated = case_operation(empty_cases(), "generate", {
        "revision": 0, "reference": published["reference"], "modelId": "002",
    }, protocol_document=protocol)
    case_id = generated["drafts"][0]["caseId"]
    assert sum(d.get('variant', {}).get('kind') == 'explicit-example' for d in generated['drafts']) == 1
    assert all(d.get('requiresSpecification') for d in generated['drafts'][1:])
    mock = {"code": "000000"}
    assert case_operation(cases, "simulate", {
        "modelId": "002", "caseId": case_id, "mockReply": mock, "runtimeContext": {"uuid": "offline-test-device"},
    }, protocol_document=protocol)[1]["status"] == "blocked"
    cases, _ = case_operation(cases, "review", {"revision": 1, "caseId": case_id, "modelId": "002"},
                              protocol_document=protocol, reviewer="offline-test")
    result = case_operation(cases, "simulate", {
        "modelId": "002", "caseId": case_id, "mockReply": mock, "runtimeContext": {"uuid": "offline-test-device"},
    }, protocol_document=protocol)[1]
    assert result["status"] == "passed"
    assert result["sent"] is False
    assert case_operation(cases, "simulate", {
        "modelId": "002", "caseId": case_id, "mockReply": {"code": "200000"}, "runtimeContext": {"uuid": "offline-test-device"},
    }, protocol_document=protocol)[1]["status"] == "failed"
    assert case_operation(cases, "simulate", {
        "modelId": "001", "caseId": case_id, "mockReply": mock,
    }, protocol_document=protocol)[1]["status"] == "blocked"
