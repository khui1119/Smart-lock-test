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


def test_explicit_common_rules_do_not_require_duplicate_confirmation():
    from automation.protocol_catalog import ProtocolCatalog, import_draft, validate_draft
    result = extract_protocol_document("example.md", document())
    assert result["fieldEvidence"]["requestSchema"]["status"] == "confirmed"
    assert result["fieldEvidence"]["responseSchema"]["status"] == "confirmed"
    catalog, ident = import_draft(ProtocolCatalog(), source_reference=result["sourceReference"],
        fields=result["fields"], field_evidence=result["fieldEvidence"], examples=result["examples"], target_model_id="test-model")
    assert validate_draft(catalog, ident) == ()


def test_old_drafts_clear_only_unchanged_generic_schema_warning_without_rewriting_source():
    import copy
    from automation.protocol_catalog import ProtocolDraft, ProtocolCatalog, import_draft, validate_draft
    from automation.protocol_schema_evidence import LEGACY_SCHEMA_REVIEW
    result = extract_protocol_document("example.md", document())
    for side in ("request", "response"):
        result["fieldEvidence"][side + "Schema"].update(status="unknown", conflictDetails=LEGACY_SCHEMA_REVIEW)
    catalog, ident = import_draft(ProtocolCatalog(), source_reference=result["sourceReference"],
        fields=result["fields"], field_evidence=result["fieldEvidence"], examples=result["examples"], target_model_id="test-model")
    draft = catalog.drafts[0]
    assert LEGACY_SCHEMA_REVIEW in draft.evidence_json
    assert validate_draft(catalog, ident) == ()
    assert draft.to_dict()["fieldEvidence"]["requestSchema"]["status"] == "confirmed"
    from automation.protocol_catalog import confirm_for_publication, publish_draft
    confirmed, token = confirm_for_publication(catalog, ident, confirmed=True)
    published, _ = publish_draft(confirmed, ident, confirmation_id=token)
    assert published.published[0].to_dict()["fieldEvidence"]["requestSchema"]["status"] == "confirmed"

    raw = {**draft.to_dict(), "fieldEvidence": copy.deepcopy(result["fieldEvidence"])}
    raw["fieldEvidence"]["requestSchema"]["conflictDetails"] = "serialNo 是否必填存在冲突"
    assert ProtocolDraft.from_dict(raw).evidence["requestSchema"]["status"] == "unknown"
    raw["fieldEvidence"] = copy.deepcopy(result["fieldEvidence"])
    raw["fields"]["requestSchema"]["required"] = []
    assert ProtocolDraft.from_dict(raw).evidence["requestSchema"]["status"] == "unknown"


def test_missing_pairs_and_invalid_messages_still_fail_validation():
    from automation.protocol_catalog import ProtocolCatalog, import_draft, validate_draft
    for text in (document().split("#### 返回定义")[0], document().replace('"serialNo":"x",', '')):
        result = extract_protocol_document("incomplete.md", text)
        catalog, ident = import_draft(ProtocolCatalog(), source_reference=result["sourceReference"],
            fields=result["fields"], field_evidence=result["fieldEvidence"], examples=result["examples"], target_model_id="test-model")
        assert validate_draft(catalog, ident)
