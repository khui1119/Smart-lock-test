from automation.protocol_catalog import ProtocolCatalog, import_draft, validate_draft
from automation.protocol_document_import import extract_protocol_document


def test_extracts_schema_examples_candidates_and_conflicts():
    text = '''# 海外锁 MQTT 协议文档 V2.0.9
## 消息格式
serialNo ≤32 位
## 2.1 配置查询 getConfig
请求示例
```json
// request
{"serialNo":"1234567890","uuid":"device01","cmd":"getConfig"}
```
返回示例
```json
{"serialNo":"1234567890","uuid":"device01","cmd":"getConfig","code":"000000","data":{}}
```
## 2.6 清空权限 clearPermission
```json
{"serialNo":"1234567890","uuid":"device01","cmd":"clearPermission"}
```
应答固定成功。
## 2.7 远程控制 control
```json
{"serialNo":"1234567890","uuid":"device01","cmd":"control","data":{"command":1}}
```
错误码 20000 缺少必填参数；参数异常 200000。
'''
    result = extract_protocol_document("sample.md", text)
    assert result["sourceReference"] == "sample.md"
    assert result["fields"]["version"] == "2.0.9"
    assert result["examples"][0]["request"]["cmd"] == "getConfig"
    assert result["examples"][0]["expectedResponse"]["code"] == "000000"
    assert all(example["request"].get("cmd") not in {"control", "clearPermission", "upgradeFirmware"}
               for example in result["examples"])
    assert any("serialNo" in issue["message"] for issue in result["issues"])
    assert any("20000" in issue["message"] for issue in result["issues"])
    assert any(item["command"] == "control" for item in result["fields"]["testCandidates"])
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference=result["sourceReference"],
                                     fields=result["fields"], field_evidence=result["fieldEvidence"],
                                     examples=result["examples"])
    assert catalog.drafts[0].draft_id == draft_id
    assert any("documentConflict" in issue for issue in validate_draft(catalog, draft_id))


def test_incomplete_ellipsis_json_stays_out_of_examples():
    text = '''# MQTT 协议
## 查询 getConfig 请求
```json
{"cmd":"getConfig","data":{"...": ...}}
```
## 查询 getConfig 返回示例
```json
{"cmd":"getConfig","code":"000000","data":{"...": ...}}
```
'''
    result = extract_protocol_document("sample.md", text)
    assert result["examples"] == []


def test_dangerous_control_and_upgrade_are_never_promoted_to_examples():
    text = '''# MQTT 协议
## control
请求示例
```json
{"cmd":"control","data":{"command":1}}
```
返回示例
```json
{"cmd":"control","code":"000000"}
```
## upgradeFirmware
请求示例
```json
{"cmd":"upgradeFirmware","data":{"type":0}}
```
返回示例
```json
{"cmd":"upgradeFirmware","code":"000000"}
```
'''
    result = extract_protocol_document("sample.md", text)
    assert result["examples"] == []


def test_decodes_multiple_objects_per_fence_and_keeps_object_lines():
    text = '''# 海外锁 MQTT 协议 V2.0.9
## 配置查询 getConfig
```json
// request
{"cmd":"getConfig","serialNo":"a","uuid":"device01"}
// response
{"cmd":"getConfig","serialNo":"a","uuid":"device01","code":"000000"}
// another request
{"cmd":"getConfig","serialNo":"b","uuid":"device02"}
{"cmd":"getConfig","serialNo":"b","uuid":"device02","code":"000000"}
```
## connect
```json
{"cmd":"connect","serialNo":"c","uuid":"device03"}
{"cmd":"connect","serialNo":"c","uuid":"device03","code":"000000"}
```
'''
    result = extract_protocol_document("sample.md", text)
    assert len(result["examples"]) == 2
    assert [item["request"]["serialNo"] for item in result["examples"]] == ["a", "b"]
    assert "行 5" in result["examples"][0]["source"]
    assert "行 9" in result["examples"][1]["source"]
    assert all(item["request"]["cmd"] != "connect" for item in result["examples"])
    assert any(item["command"] == "connect" for item in result["fields"]["features"])


def test_unconfirmed_version_is_not_marked_confirmed():
    result = extract_protocol_document("sample.md", "# Overseas MQTT protocol\n")
    assert result["fields"]["version"] == "unknown"
    assert result["fieldEvidence"]["version"]["status"] == "unknown"
