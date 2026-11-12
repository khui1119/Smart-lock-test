from automation.protocol_catalog import ProtocolCatalog, import_draft, validate_draft
from automation.protocol_document_import import extract_protocol_document
import base64
from io import BytesIO
from pathlib import Path
import zipfile

import pytest
from automation.protocol_catalog_service import empty_document, operate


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


def test_extracts_topics_parameters_and_scoped_result_codes_with_line_sources():
    text = '''# Overseas MQTT protocol V2.1
## Topic rules
command request access_device/v1/cmd/{#uuid}
command response access_device/v1/cmd/reply
event request access_device/v1/event
event response access_device/v1/event/{#uuid}/reply
## Common fields
|参数名|说明|类型|必须|备注|
|---|---|---|---|---|
|serialNo|消息序列号|string|是|response echoes request|
|code|结果码|string|否|response 必须携带|
## getPermission
请求 data 参数
|参数名|说明|类型|必须|备注|
|---|---|---|---|---|
|page|页码|Int|是|从 0 开始|
应答 data 参数
|参数名|说明|类型|
|---|---|---|
|total|总记录数|Int|
特殊结果码
|code|信息|
|---|---|
|20000|保留原文错误码|
## 4.1 全局结果码表
|分类|code|含义|
|---|---|---|
|成功|000000|执行成功|
'''

    result = extract_protocol_document("mini.md", text)
    details = result["fields"]["mqttDetails"]

    assert details["topics"]["commandRequest"] == {
        "value": "access_device/v1/cmd/{#uuid}", "source": "mini.md 行 3",
    }
    assert details["topics"]["eventResponse"]["value"] == "access_device/v1/event/{#uuid}/reply"
    assert {item["name"] for item in details["requestParameters"] if item["scope"] == "getPermission"} == {"page"}
    assert {item["name"] for item in details["responseParameters"] if item["scope"] == "getPermission"} == {"total"}
    assert {item["code"] for item in details["resultCodes"]} == {"20000", "000000"}
    assert result["fieldEvidence"]["mqttDetails"]["status"] == "confirmed"
    assert any("code 字段" in item["message"] for item in result["issues"])


def test_real_overseas_document_extracts_topics_parameters_codes_and_conflicts():
    path = Path(r"E:\项目\设备\海外锁\002\文档\协议\海外锁MQTT协议文档V2.0.md")
    if not path.is_file():
        pytest.skip("真实样本文档只在指定开发机提供")

    result = extract_protocol_document(path.name, path.read_text(encoding="utf-8"))
    details = result["fields"]["mqttDetails"]

    assert details["topics"]["commandRequest"]["value"] == "access_device/v1/cmd/{#uuid}"
    assert details["topics"]["commandResponse"]["value"] == "access_device/v1/cmd/reply"
    assert details["topics"]["eventRequest"]["value"] == "access_device/v1/event"
    assert details["topics"]["eventResponse"]["value"] == "access_device/v1/event/{#uuid}/reply"
    assert any(item["scope"] == "getPermission" and item["name"] == "page"
               for item in details["requestParameters"])
    assert any(item["scope"] == "getPermission" and item["name"] == "content"
               for item in details["responseParameters"])
    assert {item["code"] for item in details["resultCodes"] if item["scope"] == "setConfig"} >= {"20000", "200001"}
    assert any(item["status"] == "conflict" and "20000" in item["message"] for item in result["issues"])
    assert any(item["status"] == "conflict" and "data" in item["message"] for item in result["issues"])
    assert all(item["source"].startswith(path.name + " 行 ")
               for item in details["requestParameters"] + details["responseParameters"] + details["resultCodes"])


def test_extracts_arbitrary_vendor_topic_templates_from_labeled_topic_rules():
    text = '''# Acme MQTT protocol V1.0
## Topic rules
Command request (platform downlink): acme/lock/{deviceId}/command
Command response (device reply): acme/lock/reply
Event request (device publish): acme/events/{deviceId}
Event response (platform reply): acme/events/{deviceId}/reply
'''

    result = extract_protocol_document("acme.md", text)
    topics = result["fields"]["mqttDetails"]["topics"]

    assert topics["commandRequest"]["value"] == "acme/lock/{deviceId}/command"
    assert topics["commandResponse"]["value"] == "acme/lock/reply"
    assert topics["eventRequest"]["value"] == "acme/events/{deviceId}"
    assert topics["eventResponse"]["value"] == "acme/events/{deviceId}/reply"
    assert all(item["source"].startswith("acme.md 行 ") for item in topics.values())


def test_unlabeled_topic_template_stays_unknown_instead_of_being_guessed():
    result = extract_protocol_document("acme.md", "# Acme MQTT\n## Topic rules\nacme/thing/events\n")

    assert all(not item["value"] for item in result["fields"]["mqttDetails"]["topics"].values())
    assert result["fieldEvidence"]["mqttDetails"]["status"] == "unknown"
    assert any(item.get("status") == "unknown" and "Topic" in item["message"] for item in result["issues"])
    assert any(key.startswith("documentUnknown.") and item["status"] == "unknown"
               for key, item in result["fieldEvidence"].items())


def test_general_data_requiredness_is_preserved_and_get_config_difference_is_evidence_conflict():
    text = '''# Acme MQTT protocol V1.0
## 通用字段说明
|参数名|说明|类型|必须|备注|
|---|---|---|---|---|
|data|业务数据|object|是|通用字段|
## getConfig
- data 不传 / 空：返回全部配置
'''

    result = extract_protocol_document("acme.md", text)
    details = result["fields"]["mqttDetails"]
    data = next(item for item in details["requestParameters"] if item["scope"] == "common" and item["name"] == "data")
    issue = next(item for item in result["issues"] if item.get("status") == "conflict" and "data" in item["message"])
    conflict_evidence = next(item for key, item in result["fieldEvidence"].items()
                             if key.startswith("documentConflict.") and "data" in item.get("conflictDetails", ""))

    assert data["required"] is True
    assert "行 5" in data["source"] and "行 7" in issue["source"]
    assert conflict_evidence["status"] == "conflict"


def _docx(xml: bytes) -> bytes:
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return stream.getvalue()


def test_docx_is_parsed_offline_with_paragraph_and_table_text_and_source_lines():
    xml = '''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Overseas MQTT protocol V2.3</w:t></w:r></w:p>
<w:p><w:pPr><w:pStyle w:val="标题2"/></w:pPr><w:r><w:t>Topic rules</w:t></w:r></w:p>
<w:p><w:r><w:t>Command request access_device/v1/cmd/{uuid}</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Parameter</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Required</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>2.1 getConfig</w:t></w:r></w:p>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>参数名</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>说明</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>类型</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>必须</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>page</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>页码</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Int</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>是</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>code</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>信息</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>200000</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>参数异常</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl>
<w:p><w:r><w:t>{&quot;cmd&quot;:&quot;getConfig&quot;,&quot;serialNo&quot;:&quot;a&quot;}</w:t></w:r></w:p>
<w:p><w:r><w:t>{&quot;cmd&quot;:&quot;getConfig&quot;,&quot;serialNo&quot;:&quot;a&quot;,&quot;code&quot;:&quot;000000&quot;}</w:t></w:r></w:p>
<w:p><w:r><w:t>serialNo</w:t><w:tab/><w:t>yes</w:t></w:r></w:p>
</w:body></w:document>'''.encode("utf-8")
    result = extract_protocol_document("sample.docx", _docx(xml))
    assert result["fields"]["version"] == "2.3"
    assert result["fields"]["mqttDetails"]["topics"]["commandRequest"]["value"] == "access_device/v1/cmd/{uuid}"
    assert result["fields"]["mqttDetails"]["topics"]["commandRequest"]["source"] == "sample.docx 行 3"
    assert any(item["command"] == "getConfig" for item in result["fields"]["features"])
    details = result["fields"]["mqttDetails"]
    assert any(item["name"] == "page" and item["scope"] == "getConfig"
               for item in details["requestParameters"])
    assert any(item["code"] == "200000" and item["scope"] == "getConfig"
               for item in details["resultCodes"])
    assert [item["request"]["cmd"] for item in result["examples"]] == ["getConfig"]
    assert "Parameter | Required" in result["documentPreview"]
    assert "| 参数名 | 说明 | 类型 | 必须 |" in result["documentPreview"]
    assert "# Overseas MQTT protocol V2.3" in result["documentPreview"]
    assert "serialNo\tyes" in result["documentPreview"]


def test_docx_preview_accepts_bounded_base64_without_persisting_original():
    payload = _docx(b'''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:t>Overseas MQTT V2.0</w:t></w:r></w:p>
</w:body></w:document>''')
    encoded = base64.b64encode(payload).decode("ascii")
    document, response = operate(empty_document(), "preview-document", {
        "sourceReference": "sample.docx", "documentBase64": encoded,
    })
    assert document["revision"] == 0
    assert response["extraction"]["documentPreview"] == "Overseas MQTT V2.0"


def test_legacy_doc_and_oversized_expanded_docx_are_rejected():
    with pytest.raises(ValueError, match="另存为 .docx"):
        extract_protocol_document("legacy.doc", b"not a supported Word file")
    bomb = _docx(b"<w:document>" + b" " * (8 * 1024 * 1024) + b"</w:document>")
    assert len(bomb) < 2 * 1024 * 1024
    with pytest.raises(ValueError, match="解压内容超过安全上限"):
        extract_protocol_document("bomb.docx", bomb)


def test_chinese_interface_titles_use_explicit_cmd_in_their_own_section():
    text = '''# 海外锁 MQTT 协议 V2.0
# 指令类接口列表
## 查询配置
流向：平台 -> 设备
Topic: access_device/v1/cmd/{#uuid}
```json
{"cmd":"getConfig","serialNo":"1","uuid":"example"}
```
流向：设备 -> 平台
Topic: access_device/v1/cmd/reply
```json
{"cmd":"getConfig","serialNo":"1","uuid":"example","code":"000000"}
```
| 类型 | code | 信息 |
| --- | --- | --- |
| 异常 | 200000 | 未找到配置 |
# 事件类接口列表
## 告警上报
流向：设备 -> 平台
Topic: access_device/v1/event
```json
{"cmd":"alarm","data":{"type":1}}
```
流向：平台 -> 设备
Topic: access_device/v1/event/{#uuid}/reply
```json
{"cmd":"alarm","code":"000000"}
```
# 附录
## 通用格式示例
```json
{"cmd":"control"}
```
'''
    result = extract_protocol_document("chapter.md", text)
    features = result["fields"]["features"]
    assert [f["id"] for f in features] == ["getConfig", "alarm"]
    assert features[0]["documentExamples"]["request"][0]["value"]["cmd"] == "getConfig"
    assert features[0]["resultCodes"][0]["scope"] == "getConfig"
    assert features[1]["documentExamples"]["response"][0]["value"]["code"] == "000000"
    assert result["fieldEvidence"]["documentUnknown.event.alarm"]["status"] == "unknown"
    assert all(item["value"] for item in result["fields"]["mqttDetails"]["topics"].values())
    assert len(result["documentPreview"].splitlines()) == len(text.splitlines())


def test_conflicting_commands_in_one_chapter_are_not_guessed():
    text = '# MQTT\n# 指令类接口列表\n## 未明确的接口\n```json\n{"cmd":"getConfig"}\n{"cmd":"setConfig"}\n```\n'
    assert extract_protocol_document("ambiguous.md", text)["fields"]["features"] == []


def test_legacy_shared_topic_import_keeps_document_category():
    result = extract_protocol_document('legacy.md', '# MQTT\n## 设备管理\n### 配置查询 getConfig\n```json\n{"cmd":"getConfig"}\n```')
    assert result['fields']['features'][0]['categoryPath'] == ['设备管理']
