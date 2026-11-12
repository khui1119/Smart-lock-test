"""Format-independent imports; all documents here are synthetic and offline."""
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest

from automation.protocol_document_import import extract_protocol_document
from automation.protocol_document_structure import message_blocks
from automation.online_protocol_document import validate_capture


def protocol(topic_line="Topic: `{topic}`", heading="## 查询自定义数据", code="LAN_SUS-0"):
    return f'''# Example MQTT V1.2
# 指令类接口列表
{heading}
- 流向：平台 -> 设备
{topic_line.format(topic="device/v1/cmd/{deviceId}/arbitraryLookup")}
请求示例
```json
// An inline URL and comment must coexist.
{{"serialNo":"1","data":{{"url":"https://example.test/file"}}}} // request
```
- 流向：设备 -> 平台
{topic_line.format(topic="device/v1/cmd/arbitraryLookup_reply")}
返回示例
```json
{{"serialNo":"1","code":"{code}","data":{{"items":[]}},}}
```
特殊结果码
| 类型 | Code | msg | 说明 |
| --- | --- | --- | --- |
| 正常 | {code} | 成功 | 已完成 |
# 附录
| code | 含义 |
| --- | --- |
| ERR-1 | 失败 |
'''


@pytest.mark.parametrize("topic_line", ["Topic: `{topic}`", "- Topic：**` {topic} `**", "消息topic | topic: {topic}", "请求 Topic: {topic}"])
@pytest.mark.parametrize("heading", ["## 查询自定义数据", "## <span id=query>查询自定义数据</span>", "2.1 查询自定义数据", "查询自定义数据\n----------------", "## 、\n查询自定义数据"])
def test_topic_routing_does_not_require_named_attribute_table_or_payload_cmd(topic_line, heading):
    result = extract_protocol_document("format.txt", protocol(topic_line, heading))
    feature, = result["fields"]["features"]
    assert feature["id"] == "arbitraryLookup"
    assert feature["label"] == "查询自定义数据"
    operation, = feature["operationVariants"]
    assert operation["request"]["data"]["url"] == "https://example.test/file"
    assert "cmd" not in operation["request"]
    assert "cmd" not in result["fields"]["requestSchema"].get("required", [])
    assert operation["requestTopic"].endswith("/{deviceId}/arbitraryLookup")
    assert operation["responseTopic"].endswith("/arbitraryLookup_reply")
    assert {r["code"] for r in feature["resultCodes"]} == {"LAN_SUS-0", "ERR-1"}
    assert not result["issues"]
    assert all(not e["executable"] for e in result["examples"])


def test_common_code_is_overridden_only_by_local_definition():
    text = protocol().replace("| ERR-1 | 失败 |", "| LAN_SUS-0 | 公共成功 |")
    feature, = extract_protocol_document("codes.md", text)["fields"]["features"]
    assert [r["meaning"] for r in feature["resultCodes"] if r["code"] == "LAN_SUS-0"] == ["成功"]


def test_invalid_message_keeps_outer_raw_and_does_not_become_inner_data_object():
    text = protocol().replace('"serialNo":"1","data"', '"serialNo":"1" "data"')
    result = extract_protocol_document("invalid.md", text)
    feature, = result["fields"]["features"]
    request, = feature["documentExamples"]["request"]
    assert request["value"] is None
    assert '"serialNo":"1" "data"' in request["raw"]
    assert "JSON" in request["error"]
    assert not result["examples"]
    assert any("arbitraryLookup 原文示例" in i["message"] for i in result["issues"])


def test_unclosed_quote_or_object_cannot_swallow_next_interface():
    text = protocol().replace('"serialNo":"1","data"', '"serialNo":"1,\n"data"')
    text += "\n" + protocol().replace("arbitraryLookup", "nextOperation")
    result = extract_protocol_document("broken.md", text)
    assert [f["id"] for f in result["fields"]["features"]] == ["arbitraryLookup", "nextOperation"]
    assert any(e["featureId"] == "nextOperation" for e in result["examples"])
    blocks = message_blocks('{"data": {"x":1}\n## Next\n{"ok":true}')
    assert blocks[0]["value"] is None
    assert blocks[1]["value"] == {"ok": True}


def test_event_direction_and_ack_never_generate_outbound_examples():
    text = protocol().replace("指令类", "事件类").replace("/cmd/", "/event/")
    text = text.replace("平台 -> 设备", "TEMP").replace("设备 -> 平台", "平台 -> 设备").replace("TEMP", "设备 -> 平台")
    result = extract_protocol_document("event.md", text)
    feature, = result["fields"]["features"]
    assert feature["interfaceType"] == "主动上报"
    assert feature["documentExamples"]["response"][0]["value"]["code"] == "LAN_SUS-0"
    assert all(op["request"] is None for op in feature["operationVariants"])
    assert result["examples"] == []


def test_shared_topic_custom_cmd_and_missing_topics_still_retain_function():
    text = protocol().replace("/arbitraryLookup_reply", "/reply").replace("/arbitraryLookup", "")
    text = text.replace('"serialNo":"1"', '"cmd":"newCustomCommand","serialNo":"1"')
    result = extract_protocol_document("custom.md", text)
    assert result["fields"]["commands"] == ["newCustomCommand"]
    no_topics = "\n".join(line for line in text.splitlines() if "Topic:" not in line)
    result = extract_protocol_document("missing.md", no_topics)
    assert result["fields"]["commands"] == ["newCustomCommand"]
    assert any("Topic" in i["message"] for i in result["issues"])


def word_document(text):
    paragraphs = []
    for line in text.splitlines():
        if line.startswith("```") or line.startswith("//"):
            continue
        style = ""
        if line.startswith("## "):
            style, line = '<w:pPr><w:pStyle w:val="CustomChild"/></w:pPr>', line[3:]
        elif line.startswith("# "):
            style, line = '<w:pPr><w:pStyle w:val="TitleStyle"/></w:pPr>', line[2:]
        paragraphs.append(f'<w:p>{style}<w:r><w:t>{escape(line)}</w:t></w:r></w:p>')
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + ''.join(paragraphs) + '</w:body></w:document>')
        archive.writestr("word/styles.xml", '''<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:style w:styleId="TitleStyle"><w:name w:val="heading 1"/></w:style>
<w:style w:styleId="CustomChild"><w:basedOn w:val="35"/></w:style>
<w:style w:styleId="35"><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>
</w:styles>''')
    return stream.getvalue()


def test_docx_style_inheritance_and_online_capture_share_the_same_contract():
    text = protocol()
    word = extract_protocol_document("synthetic.docx", word_document(text))
    online = validate_capture("https://example.test/doc/123/", {"sourceReference":"https://example.test/doc/123/", "documentText":text})["extraction"]
    for result in (word, online):
        assert result["fields"]["commands"] == ["arbitraryLookup"]
        operation, = result["fields"]["features"][0]["operationVariants"]
        assert operation["expectedResponse"]["code"] == "LAN_SUS-0"
        assert operation["request"]["data"]["url"] == "https://example.test/file"
        assert not result["issues"]


def test_conflicting_identity_is_not_automatically_paired():
    text = protocol().replace('"serialNo":"1","data"', '"serialNo":"1","deviceSn":"device-a","data"').replace('"serialNo":"1","code"', '"serialNo":"1","deviceSn":"device-b","code"')
    result = extract_protocol_document("conflict.md", text)
    assert not result["examples"]
    assert any("关联字段不一致" in i["message"] for i in result["issues"])


def test_word_table_cell_messages_preserve_newlines_and_adjacent_parameter_tables():
    stream = BytesIO()
    def p(text):
        return '<w:p><w:r><w:t>' + escape(text) + '</w:t></w:r></w:p>'
    def table(rows):
        return '<w:tbl>' + ''.join('<w:tr>' + ''.join('<w:tc>' + ''.join(p(line) for line in cell.splitlines()) + '</w:tc>' for cell in row) + '</w:tr>' for row in rows) + '</w:tbl>'
    body = p('# MQTT') + p('## 指令：查询')
    body += table([['请求 Topic', 'example/cmd/{uuid}/lookup'], ['返回 Topic', 'example/cmd/lookup_reply']])
    body += p('请求示例') + table([['发送内容', '{\n"serialNo":"a",\n"data":{"x":1}\n}']])
    body += p('返回示例') + table([['回复内容', '{\n"serialNo":"a",\n"code":"OK"\n}']])
    body += table([['参数名', '说明', '类型', '必传'], ['code', '结果', 'String', 'Y']])
    body += table([['Code', 'msg'], ['OK', '成功|完成']])
    with ZipFile(stream, 'w') as archive:
        archive.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + body + '</w:body></w:document>')
    result = extract_protocol_document('table.docx', stream.getvalue())
    feature, = result['fields']['features']
    assert feature['operationVariants'][0]['request']['data'] == {'x':1}
    assert feature['operationVariants'][0]['expectedResponse']['code'] == 'OK'
    assert feature['resultCodes'][0]['meaning'] == '成功|完成'
    assert result['fields']['mqttDetails']['responseParameters'][0]['required'] is True
    assert not result['issues']


def test_markdown_links_are_not_mistaken_for_json_arrays():
    blocks = message_blocks('[回到顶部](#index)\n[{"x":1}]\n[Reference](#section)')
    assert len(blocks) == 1
    assert blocks[0]['value'] == [{'x':1}]


def test_legacy_shared_topic_import_also_rejects_nested_fragments_of_broken_json():
    text = '# 海外锁 MQTT V2.0\n## getConfig\n```json\n{"broken":, "data":{"cmd":"getConfig","serialNo":"a"}}\n{"cmd":"getConfig","code":"000000","serialNo":"a"}\n```'
    result = extract_protocol_document('legacy.md', text)
    assert result['examples'] == []
    assert result['fields']['features'][0]['documentExamples']['request'] == []
