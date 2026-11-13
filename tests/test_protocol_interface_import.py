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
    for text in (document().split("#### 返回定义")[0], document().replace('"serialNo":"x",', '"serialNo":broken,')):
        result = extract_protocol_document("incomplete.md", text)
        catalog, ident = import_draft(ProtocolCatalog(), source_reference=result["sourceReference"],
            fields=result["fields"], field_evidence=result["fieldEvidence"], examples=result["examples"], target_model_id="test-model")
        assert validate_draft(catalog, ident)


def branch_document():
    return document().replace("## Code 码", '```json\n{"serialNo":"x","code":"100000","data":{}}\n```\n## Code 码').replace("| 000000 | 成功 |", "| 000000 | 成功 |\n| 100000 | 部分数据处理失败 |")


def test_one_request_with_known_distinct_codes_is_recognized_as_response_branches():
    from automation.protocol_catalog import ProtocolCatalog, import_draft, validate_draft
    result = extract_protocol_document("branches.md", branch_document())
    assert not result["issues"]
    operations = result["fields"]["features"][0]["operationVariants"]
    assert [item["responseCode"] for item in operations] == ["000000"]
    assert result["fields"]["features"][0]["failureResponses"][0]["value"]["code"] == "100000"
    assert len({item["id"] for item in operations}) == 1
    assert all(item["request"] == operations[0]["request"] for item in operations)
    assert all(item["expectedStatus"] == "success" and not item["executable"] for item in result["examples"])
    catalog, ident = import_draft(ProtocolCatalog(), source_reference="branches.md", fields=result["fields"],
        field_evidence=result["fieldEvidence"], examples=result["examples"], target_model_id="test-model")
    assert validate_draft(catalog, ident) == ()


def test_unknown_duplicate_codes_multiple_requests_and_reference_mismatch_still_need_review():
    candidates = [
        branch_document().replace("| 100000 | 部分数据处理失败 |", ""),
        branch_document().replace('"code":"100000"', '"code":"000000"'),
        branch_document().replace('"data":{}', '"data":{"...":"..."}'),
    ]
    for text in candidates:
        result = extract_protocol_document("ambiguous.md", text)
        assert any("需人工配对" in item["message"] for item in result["issues"])
        assert not result["examples"]


def test_legacy_branch_draft_recognized_on_read_but_manual_payload_changes_are_preserved():
    from copy import deepcopy
    from automation.protocol_catalog import ProtocolCatalog, ProtocolDraft, import_draft, confirm_for_publication, publish_draft
    result = extract_protocol_document("branches.md", branch_document())
    feature = result["fields"]["features"][0]
    old = deepcopy(feature["operationVariants"][0])
    old.pop("responseCode"); old.pop("responseMeaning")
    feature.pop("defaultResponseCode", None)
    old.update(id="lookupPerson.1", expectedResponse=None, pendingFields=["完整请求及对应返回示例需复核"])
    feature["operationVariants"] = [old]
    key = next(key for key in result["fieldEvidence"] if key.startswith("documentIssue."))
    result["fieldEvidence"][key].update(status="unknown")
    catalog, ident = import_draft(ProtocolCatalog(), source_reference="branches.md", fields=result["fields"],
        field_evidence=result["fieldEvidence"], examples=[], target_model_id="test-model")
    draft = catalog.drafts[0]
    assert len(draft.fields["features"][0]["operationVariants"]) == 1
    assert len(draft.examples) == 1
    assert draft.evidence[key]["status"] == "confirmed"
    confirmed, token = confirm_for_publication(catalog, ident, confirmed=True)
    published, _ = publish_draft(confirmed, ident, confirmation_id=token)
    assert len(published.published[0].to_dict()["examples"]) == 1
    changed = draft.to_dict()
    changed["fields"] = deepcopy(result["fields"])
    changed["fieldEvidence"] = deepcopy(result["fieldEvidence"])
    changed["examples"] = []
    changed["fields"]["features"][0]["operationVariants"][0]["request"]["custom"] = True
    edited = ProtocolDraft.from_dict(changed)
    assert len(edited.fields["features"][0]["operationVariants"]) == 1
    assert edited.evidence[key]["status"] == "unknown"


def event_document(reply_topic="", reply_text="", reply_json=""):
    return ('# MQTT\n## 事件上报\n### 心跳\n设备到平台\n'
            'Topic: device/event/heartbeat\n```json\n{"uuid":"x","code":"online"}\n```\n'
            + ('平台到设备\nTopic: ' + reply_topic + '\n' if reply_topic else '')
            + reply_text + '\n' + ('```json\n' + reply_json + '\n```\n' if reply_json else ''))


def test_event_ack_is_required_only_when_documented():
    for text in (event_document(), event_document("device/event/heartbeat_reply", "无需回复")):
        result = extract_protocol_document("events.md", text)
        feature = result["fields"]["features"][0]
        assert feature["ackRequired"] is False
        assert not feature["operationVariants"][0].get("pendingFields")
        assert not result["issues"]
        assert not result["examples"]
    result = extract_protocol_document("events.md", event_document(
        "device/event/heartbeat_reply", "", '{"uuid":"x","code":"000000"}'))
    feature = result["fields"]["features"][0]
    assert feature["ackRequired"] is True
    operation = feature["operationVariants"][0]
    assert operation["request"] is None
    assert operation["expectedResponse"]["code"] == "online"
    assert operation["ackResponse"]["code"] == "000000"
    assert not result["examples"]
    contradictory = extract_protocol_document("events.md", event_document(
        "device/event/heartbeat_reply", "无需回复", '{"uuid":"x"}'))
    assert any(i["status"] == "conflict" for i in contradictory["issues"])


def test_payload_topic_configuration_is_not_an_interface_topic():
    text = ('# MQTT\n## 指令\n### 配置修改\n平台到设备\nTopic: device/cmd/setConfig\n'
            '```json\n{"uuid":"x","willTopic":"device/event/offline","subTopic":"device/cmd/other"}\n```\n'
            '设备到平台\nTopic: device/cmd/setConfig_reply\n```json\n{"uuid":"x","code":"000000"}\n```')
    result = extract_protocol_document("config.md", text)
    assert [f["id"] for f in result["fields"]["features"]] == ["setConfig"]
    assert not result["issues"]


def test_response_message_defines_branch_meaning_but_not_mismatched_correlation():
    text = branch_document().replace("| 100000 | 部分数据处理失败 |", "").replace(
        '"code":"100000"', '"code":"100000","message":"部分失败"')
    result = extract_protocol_document("branches.md", text)
    assert not result["issues"]
    assert len(result["examples"]) == 1
    assert any(r["code"] == "100000" and r["meaning"] == "部分失败" for r in result["examples"][0]["resultCodes"])
    other = extract_protocol_document("branches.md", text.replace('"serialNo":"x","code":"100000"', '"serialNo":"other","code":"100000"'))
    assert not other["issues"] and len(other["examples"]) == 1


def test_document_categories_preserve_ancestry_and_survive_catalog_round_trip():
    from automation.protocol_catalog import ProtocolCatalog, import_draft
    text = document().replace('#### ', '##### ').replace('### 查询', '### 基础操作\n#### 查询').replace('## 接口详情', '## 四. 人员管理类接口')
    result = extract_protocol_document('grouped.md', text)
    assert result['fields']['features'][0]['categoryPath'] == ['四. 人员管理类接口', '基础操作']
    catalog, ident = import_draft(ProtocolCatalog(), source_reference='grouped.md', fields=result['fields'],
        field_evidence=result['fieldEvidence'], examples=result['examples'], target_model_id='test-model')
    assert catalog.drafts[0].to_dict()['fields']['features'][0]['categoryPath'] == ['四. 人员管理类接口', '基础操作']
    assert extract_protocol_document('ungrouped.md', document().replace('## 接口详情', '').replace('## 通用字段', ''))['fields']['features'][0]['categoryPath'] == []


def test_success_template_covers_normal_requests_and_preserves_original_failure_payloads():
    from copy import deepcopy
    from automation.protocol_response_branches import normalize_response_branches
    text = branch_document().replace('#### 返回定义', '```json\n{"serialNo":"other","data":{"page":1}}\n```\n#### 返回定义')
    result = extract_protocol_document('normal.md', text)
    feature = result['fields']['features'][0]
    assert not result['issues']
    assert len(feature['operationVariants']) == len(result['examples']) == 2
    assert all(e['expectedStatus'] == 'success' and e['expectedResponse']['code'] == '000000' for e in result['examples'])
    assert [e['expectedResponse']['serialNo'] for e in result['examples']] == ['x', 'other']
    assert feature['documentExamples']['response'][0]['value']['serialNo'] == 'x'
    assert feature['failureResponses'][0]['value']['code'] == '100000'
    assert normalize_response_branches(result['fields'], result['fieldEvidence'], result['examples']) == (result['fields'], result['fieldEvidence'], result['examples'])
    edited = deepcopy(result)
    edited['fields']['features'][0]['responseSelectionEdited'] = True
    edited['fields']['features'][0].pop('defaultResponseCode')
    edited['fields']['features'][0]['operationVariants'][0]['expectedResponse'] = {'code':'custom'}
    assert normalize_response_branches(edited['fields'], edited['fieldEvidence'], edited['examples'])[0] == edited['fields']


def test_success_selection_rejects_conflicting_meaning_or_command_and_missing_success():
    from automation.protocol_success_responses import response_outcome
    assert response_outcome({'code':'X','message':'failed'},[{'code':'X','meaning':'成功'}])[0] is None
    for text in (
        branch_document().replace('"serialNo":"x","data"', '"cmd":"one","serialNo":"x","data"').replace('"code":"100000"','"cmd":"two","code":"100000"'),
        branch_document().replace('| 000000 | 成功 |','| 000000 | 失败 |'),
        branch_document().replace('| 100000 | 部分数据处理失败 |','| 100000 | 成功 |'),
    ):
        result=extract_protocol_document('ambiguous.md',text)
        assert not result['fields']['features'][0].get('defaultResponseCode')
        assert result['issues']


def test_publication_binds_protocol_and_case_generation_keeps_only_normal_examples():
    from automation.protocol_catalog import ProtocolCatalog, import_draft, confirm_for_publication, publish_draft
    from automation.protocol_case_generator import generate_case_drafts
    result=extract_protocol_document('branches.md',branch_document())
    catalog,ident=import_draft(ProtocolCatalog(),source_reference='branches.md',fields=result['fields'],field_evidence=result['fieldEvidence'],examples=result['examples'],target_model_id='model')
    catalog,token=confirm_for_publication(catalog,ident,confirmed=True)
    catalog,reference=publish_draft(catalog,ident,confirmation_id=token)
    assert catalog.bindings[0].model_id == 'model'
    generated=generate_case_drafts(catalog.published[0])
    assert len(generated)==1
    assert generated[0]['expectedStatus']=='success'
    assert generated[0]['expectedResponse']['code']=='000000'
    assert generated[0]['executable'] is False
    assert generated[0]['status']=='draft'


def test_single_success_reply_sample_serial_number_is_normalized_without_changing_source():
    text=document().replace('"serialNo":"x","code"','"serialNo":"response-example","code"')
    result=extract_protocol_document('single.md',text)
    assert not result['issues']
    assert result['examples'][0]['expectedResponse']['serialNo']=='x'
    assert result['fields']['features'][0]['documentExamples']['response'][0]['value']['serialNo']=='response-example'


def test_bad_request_does_not_block_unambiguous_success_reply_selection():
    from copy import deepcopy
    from automation.protocol_response_branches import normalize_response_branches
    text=branch_document().replace('"data":{"page":0}', '"data":{"page":broken}', 1)
    result=extract_protocol_document('bad-request.md',text)
    feature=result['fields']['features'][0]
    assert feature['defaultResponseCode']=='000000'
    assert feature['operationVariants'][0]['request'] is None
    assert feature['operationVariants'][0]['expectedResponse']['code']=='000000'
    assert feature['failureResponses'][0]['value']['code']=='100000'
    assert not result['examples']
    assert any('JSON' in i['message'] for i in result['issues'])
    assert not any('需人工配对' in i['message'] for i in result['issues'])
    old=deepcopy(result)
    old_feature=old['fields']['features'][0];old_feature.pop('defaultResponseCode')
    old_feature['operationVariants']=[{'id':'lookupPerson.1','request':{'serialNo':'x','data':{'page':8}},'expectedResponse':None}]
    fields,_,examples=normalize_response_branches(old['fields'],old['fieldEvidence'],old['examples'])
    assert fields['features'][0]['operationVariants'][0]['request']['data']['page']==8
    assert examples[0]['request']['data']['page']==8
    old_feature['operationVariants'][0]['expectedResponse']={'code':'manual'}
    assert normalize_response_branches(old['fields'],old['fieldEvidence'],old['examples'])[0]==old['fields']


def test_explicit_success_failure_captions_are_retained_and_used_without_guessing_codes():
    from automation.protocol_success_responses import response_outcome
    assert response_outcome({'code':'A'},[], 'success') == ('success','成功')
    assert response_outcome({'code':'A','message':'failed'},[], 'success')[0] is None
    text=branch_document().replace('#### 返回定义','#### 返回定义\n返回成功示例').replace('```json\n{"serialNo":"x","code":"100000"', '返回失败示例\n```json\n{"serialNo":"x","code":"100000"')
    text=text.split('## Code 码')[0]
    result=extract_protocol_document('captions.md',text)
    feature=result['fields']['features'][0]
    assert [r['outcome'] for r in feature['documentExamples']['response']]==['success','failure']
    assert feature['defaultResponseCode']=='000000'
    assert not result['issues']


def test_spaced_headers_and_nested_extra_fields_keep_conditions():
    text = document().replace('#### 返回定义', """extra扩展表
| 参数名 | 说 明 | 类 型 | 必 须 | 备 注 |
| --- | --- | --- | --- | --- |
| pictureBase64 | 图片 | String | 否 | page=12时传入 |

#### 返回定义""")
    result = extract_protocol_document('nested.md', text)
    row = next(r for r in result['fields']['mqttDetails']['requestParameters'] if r['name'] == 'extra.pictureBase64')
    assert row['type'] == 'string' and 'page=12' in row['description']


def test_legacy_parameter_tables_also_normalize_spaced_headers():
    from automation.protocol_document_import import _extract_details
    text = """# control
| 参数名 | 类 型 | 说 明 | 必 须 | 备 注 |
| --- | --- | --- | --- | --- |
| command | Int | 命令 | 是 | 目前只支持 0 1 4 8 13 |
"""
    row = _extract_details('legacy.md', text, [])['requestParameters'][0]
    assert row['required'] is True and '只支持' in row['description']
