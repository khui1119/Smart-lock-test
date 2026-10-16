from automation.protocol_document_import import extract_protocol_document
from automation.protocol_catalog import _mqtt_detail_errors


def document(name="lookupPerson", response="device/reply", kind="指令"):
    return f'''# Example MQTT
## 通用字段
| 字段 | 类型 | 请求 | 返回 | 说明 |
| --- | --- | --- | --- | --- |
| serialNo | string | 必须 | 必须 | 关联号 |
| code | string | — | 必须 | 结果 |
## 接口详情
### 查询（{name}）
| 属性 | 内容 |
| --- | --- |
| 接口类型 | {kind} |
| 接口标识 | `{name}` |
| 请求 Topic | `device/{{uuid}}/{name}` |
| 返回 Topic | {response} |
#### 请求定义
| 字段路径 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| page | integer | 是 | 从 0 开始 |
```json
{{"serialNo":"x","data":{{"page":0}}}}
```
#### 返回定义
```json
{{"serialNo":"x","code":"000000","data":{{"page":0}}}}
```
## Code 码
| code | 信息 |
| --- | --- |
| 000000 | 成功 |
'''


def test_new_interface_without_cmd_keeps_topics_and_actual_values():
    result = extract_protocol_document("example.md", document())
    fields = result["fields"]
    assert fields["commands"] == ["lookupPerson"]
    assert "cmd" not in fields["requestSchema"]["required"]
    assert not result["issues"]
    example = result["examples"][0]
    assert example["featureId"] == "lookupPerson"
    assert example["requestTopic"] == "device/{uuid}/lookupPerson"
    assert example["expectedResponse"]["data"] == {"page": 0}
    assert _mqtt_detail_errors(fields["mqttDetails"]) == []
    assert any(row["scope"] == "lookupPerson" and row["name"] == "page"
               for row in fields["mqttDetails"]["requestParameters"])


def test_no_ack_event_is_not_turned_into_outbound_command():
    result = extract_protocol_document("event.md", document("pulse", "—", "主动上报"))
    assert result["examples"] == []
    assert result["fields"]["mqttDetails"]["topics"]["pulse.response"]["status"] == "not_applicable"
    assert _mqtt_detail_errors(result["fields"]["mqttDetails"]) == []


def test_conflicting_body_topic_is_reported():
    text = document().replace("#### 请求定义", "#### 请求定义\nTopic：`other/request`")
    result = extract_protocol_document("conflict.md", text)
    assert any(i["status"] == "conflict" and "Topic" in i["message"] for i in result["issues"])


def test_missing_reply_does_not_pair_with_next_interface():
    first = document().split("#### 返回定义")[0]
    second = document("otherAction")
    result = extract_protocol_document("multi.md", first + "\n" + second)
    assert all(e["featureId"] != "lookupPerson" for e in result["examples"])
    assert any("lookupPerson" in i["message"] for i in result["issues"])


def test_multiple_replies_are_preserved_without_guessing_pairs():
    text = document().replace("## Code 码", '```json\n{"code":"200000"}\n```\n## Code 码')
    result = extract_protocol_document("multi.md", text)
    assert not result["examples"]
    assert len(result["fields"]["features"][0]["documentExamples"]["response"]) == 2
