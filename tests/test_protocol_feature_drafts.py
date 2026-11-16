from types import SimpleNamespace

import pytest

from automation.device_profiles import CapabilityStatus
from automation.protocol_catalog import CatalogError, ProtocolCatalog
from automation.protocol_catalog_service import empty_document, operate


def _profile(model_id="001", capabilities=None, types=("mqtt", "ble")):
    return SimpleNamespace(
        model_id=model_id,
        display_name=f"Model {model_id}",
        capabilities=capabilities or {"configuration.read": CapabilityStatus.SUPPORTED},
        template_snapshot=SimpleNamespace(template_id="BASE"),
        protocol_types=types,
    )


def _published_catalog():
    document = empty_document()
    fields = {
        "adapterId": "sample", "transport": "mqtt", "displayName": "Sample", "version": "1",
        "requestSchema": {"type": "object"}, "responseSchema": {"type": "object"},
        "mqttDetails": {
            "topics": {"commandRequest": {"value": "cmd/{uuid}", "source": "spec.md section 1"},
                       "commandResponse": {"value": "reply", "source": "spec.md section 1"},
                       "eventRequest": {"value": "event", "source": "spec.md section 1", "status": "confirmed"},
                       "eventResponse": {"value": "event-reply", "source": "spec.md section 1", "status": "confirmed"}},
            "requestParameters": [{"scope": "common", "name": "cmd", "type": "string", "required": True, "source": "spec.md section 1"}],
            "responseParameters": [{"scope": "common", "name": "ok", "type": "boolean", "required": True, "source": "spec.md section 1"}],
            "resultCodes": [{"scope": "common", "code": "true", "meaning": "success", "source": "spec.md section 1"}],
        },
        "features": [{"id": "read", "label": "读取", "source": "spec.md"},
                     {"id": "write", "label": "写入", "source": "spec.md"},
                     {"id": "delete", "label": "删除", "source": "spec.md"}],
        "featureDefinitions": {"read": {"requestParameters": [{"name": "original-read"}]},
                               "write": {"responseParameters": [{"name": "original-write"}]},
                               "delete": {"resultCodes": [{"code": "original-delete"}]}},
    }
    evidence = {key: {"status": "confirmed", "source": "spec.md section 1"} for key in fields}
    document, imported = operate(document, "import", {
        "revision": 0, "targetModelId": "001", "sourceReference": "spec.md",
        "fields": fields, "fieldEvidence": evidence,
        "examples": [{"request": {}, "expectedResponse": {}}],
    }, model_ids={"001"})
    document, confirmed = operate(document, "confirm", {
        "revision": 1, "draftId": imported["draftId"], "confirmed": True,
    })
    document, published = operate(document, "publish", {
        "revision": 2, "draftId": imported["draftId"], "confirmationId": confirmed["confirmationId"],
    }, model_ids={"001"}, model_protocol_types={"001": ("mqtt", "ble")})
    return document, published["reference"]


def _definition(request="get"):
    return {
        "requestTopic": "cmd/request", "responseTopic": None,
        "requestParameters": {"cmd": request}, "responseParameters": [],
        "resultCodes": None, "supportStatus": "supported",
    }


def test_published_binding_defaults_and_legacy_empty_difference_map():
    document, reference = _published_catalog()
    assert document['catalog']['bindings'][0]['supportedFeatures'] == {
        'read': 'supported', 'write': 'supported', 'delete': 'supported'}
    document['catalog']['bindings'][0]['supportedFeatures'] = {'write': 'unsupported', 'delete': 'unknown'}
    for feature, status in [('read', 'supported'), ('write', 'unsupported'), ('delete', 'unknown')]:
        _, result = operate(document, 'feature-definition', {
            'modelId': '001', 'transport': 'mqtt', 'featureId': feature,
            'source': {'kind': 'published', 'adapterId': reference['adapterId'], 'version': reference['version']},
        }, model_ids={'001'}, profiles={'001': _profile()})
        assert result['definition']['supportStatus'] == status


def test_published_feature_drafts_accumulate_are_idempotent_and_do_not_mutate_source():
    document, reference = _published_catalog()
    original = document["catalog"]
    profile = _profile()
    profiles = {"001": profile}
    body = {"revision": 3, "modelId": "001", "transport": "mqtt",
            "source": {"kind": "published", "adapterId": reference["adapterId"], "version": reference["version"]}}

    document, first = operate(document, "save-feature-draft", {
        **body, "featureId": "read", "definition": _definition(),
    }, model_ids={"001"}, profiles=profiles)
    draft_id = first["draftId"]
    document, second = operate(document, "save-feature-draft", {
        **body, "revision": 4, "featureId": "write", "definition": _definition("set"),
    }, model_ids={"001"}, profiles=profiles)
    assert second["draftId"] == draft_id
    document, repeated = operate(document, "save-feature-draft", {
        **body, "revision": 5, "featureId": "read", "definition": _definition("get-updated"),
    }, model_ids={"001"}, profiles=profiles)
    assert repeated["draftId"] == draft_id
    draft = document["catalog"]["drafts"][0]
    assert draft["fields"]["featureDefinitions"] == {
        "read": _definition("get-updated"), "write": _definition("set"),
        "delete": {"resultCodes": [{"code": "original-delete"}]},
    }
    assert set(draft["fields"]["featureEditIds"]) == {"read", "write"}
    assert len(document["catalog"]["drafts"]) == 1
    assert document["catalog"]["published"] == original["published"]
    assert document["catalog"]["bindings"] == original["bindings"]
    assert profile.capabilities["configuration.read"] is CapabilityStatus.SUPPORTED
    with pytest.raises(CatalogError, match="不能作为整份协议版本发布"):
        operate(document, "publish", {"revision": 6, "draftId": draft_id, "confirmationId": "anything"}, model_ids={"001"})
    with pytest.raises(CatalogError, match="请从对应功能行"):
        operate(document, "edit", {"revision": 6, "draftId": draft_id, "fields": {}, "fieldEvidence": {}}, model_ids={"001"})


def test_feature_edit_requires_exact_published_binding_and_validates_definition_types():
    document, reference = _published_catalog()
    profiles = {"001": _profile()}
    body = {"revision": 3, "modelId": "001", "transport": "mqtt",
            "source": {"kind": "published", "adapterId": reference["adapterId"], "version": reference["version"]},
            "featureId": "read", "definition": _definition()}
    for change in (
        {"modelId": "002"},
        {"transport": "ble"},
        {"source": {"kind": "published", "adapterId": "other", "version": "1"}},
        {"featureId": "missing"},
    ):
        with pytest.raises(CatalogError):
            operate(document, "save-feature-draft", {**body, **change}, model_ids={"001", "002"}, profiles=profiles)
    bad = {**body, "definition": {**_definition(), "requestParameters": "not-json"}}
    with pytest.raises(CatalogError, match="JSON 对象、数组或待确认"):
        operate(document, "save-feature-draft", bad, model_ids={"001"}, profiles=profiles)
    with pytest.raises(CatalogError, match="其他页面修改"):
        operate(document, "save-feature-draft", {**body, "revision": 2}, model_ids={"001"}, profiles=profiles)


def test_builtin_feature_draft_accumulates_without_inventing_wire_schema():
    document = empty_document()
    profile = _profile(capabilities={
        "configuration.read": CapabilityStatus.SUPPORTED,
        "configuration.write": CapabilityStatus.UNKNOWN,
    })
    profiles = {"001": profile}
    source = {"kind": "builtin", "adapterId": "overseas-lock-mqtt", "version": "legacy"}
    definition = {"requestTopic": None, "responseTopic": None, "requestParameters": None,
                 "responseParameters": None, "resultCodes": None, "supportStatus": "unknown"}
    document, first = operate(document, "save-feature-draft", {
        "revision": 0, "modelId": "001", "transport": "mqtt", "source": source,
        "featureId": "configuration.read", "definition": definition,
    }, model_ids={"001"}, profiles=profiles)
    document, second = operate(document, "save-feature-draft", {
        "revision": 1, "modelId": "001", "transport": "mqtt", "source": source,
        "featureId": "configuration.write", "definition": definition,
    }, model_ids={"001"}, profiles=profiles)
    draft = document["catalog"]["drafts"][0]
    assert first["draftId"] == second["draftId"]
    assert {item["id"] for item in draft["fields"]["features"]} == {"configuration.read", "configuration.write"}
    assert all(draft["fields"]["featureDefinitions"][feature][key] is None
               for feature in ("configuration.read", "configuration.write")
               for key in ("requestTopic", "responseTopic", "requestParameters", "responseParameters", "resultCodes"))
    published_document, _ = _published_catalog()
    with pytest.raises(CatalogError, match="已绑定发布协议"):
        operate(published_document, "save-feature-draft", {
            "revision": 3, "modelId": "001", "transport": "mqtt",
            "source": source, "featureId": "configuration.read", "definition": definition,
        }, model_ids={"001"}, profiles=profiles)


def test_read_feature_definition_is_readonly_exact_and_returns_saved_revision():
    document, reference = _published_catalog()
    profiles = {"001": _profile()}
    body = {"modelId": "001", "transport": "mqtt", "featureId": "read",
            "source": {"kind": "published", "adapterId": reference["adapterId"], "version": reference["version"]}}
    unchanged, result = operate(document, "feature-definition", body, model_ids={"001"}, profiles=profiles)
    assert unchanged == document and result["revision"] == 3
    assert result["definition"]["requestParameters"] == [{"name": "original-read"}]
    assert result["definition"]["requestTopic"] is None
    assert result["isPending"] is False
    for change in ({"modelId": "002"}, {"featureId": "missing"},
                   {"source": {**body["source"], "version": "wrong"}}):
        with pytest.raises(CatalogError):
            operate(document, "feature-definition", {**body, **change}, model_ids={"001"}, profiles=profiles)
    updated, _ = operate(document, "save-feature-draft", {**body, "revision": 3, "definition": _definition()},
                         model_ids={"001"}, profiles=profiles)
    unchanged, result = operate(updated, "feature-definition", body, model_ids={"001"}, profiles=profiles)
    assert unchanged == updated and result["revision"] == 4 and result["isPending"]
    assert result["definition"] == _definition()
    with pytest.raises(CatalogError, match="其他页面修改"):
        operate(updated, "save-feature-draft", {**body, "revision": 3, "definition": _definition("stale")},
                model_ids={"001"}, profiles=profiles)


def test_ble_feature_shape_is_distinct_and_roundtrips_without_publication():
    document = empty_document()
    profiles = {"001": _profile(capabilities={"configuration.sound": CapabilityStatus.SUPPORTED})}
    body = {"modelId": "001", "transport": "ble", "featureId": "configuration.sound",
            "source": {"kind": "builtin", "adapterId": "overseas-lock-ble"}}
    definition = {"bleRequest": {"commandHex": "81", "dataHex": "1000"},
                  "bleResponse": {"statusHex": "00", "dataHex": None},
                  "resultCodes": {"00": "成功"}, "supportStatus": "unknown"}
    updated, saved = operate(document, "save-feature-draft", {**body, "revision": 0, "definition": definition},
                             model_ids={"001"}, profiles=profiles)
    stored = updated["catalog"]["drafts"][0]["fields"]["featureDefinitions"]["configuration.sound"]
    assert stored == definition and "requestTopic" not in stored
    unchanged, result = operate(updated, "feature-definition", body, model_ids={"001"}, profiles=profiles)
    assert unchanged == updated and result["definition"] == definition and result["isPending"]
    assert not updated["catalog"]["bindings"] and not updated["catalog"]["published"]
    with pytest.raises(CatalogError, match="不能作为整份协议版本发布"):
        operate(updated, "confirm", {"revision": 1, "draftId": saved["draftId"], "confirmed": True})
    with pytest.raises(CatalogError, match="BLE 功能不能包含"):
        operate(document, "save-feature-draft", {**body, "revision": 0, "definition": _definition()},
                model_ids={"001"}, profiles=profiles)
    with pytest.raises(CatalogError, match="单功能修订字段"):
        operate(document, "save-feature-draft", {**body, "transport": "mqtt",
                "source": {"kind": "builtin", "adapterId": "overseas-lock-mqtt"},
                "revision": 0, "definition": definition}, model_ids={"001"}, profiles=profiles)


def test_builtin_access_record_query_is_ble_only_but_published_mqtt_query_remains_editable():
    from automation.capability_catalog import CAPABILITIES

    assert CAPABILITIES["access_record.query"].scope == "ble"
    document = empty_document()
    ble_profile = _profile(capabilities={"access_record.query": CapabilityStatus.SUPPORTED})
    ble_body = {"modelId": "001", "transport": "ble", "featureId": "access_record.query",
                "source": {"kind": "builtin", "adapterId": "overseas-lock-ble"}}
    _, ble_result = operate(document, "feature-definition", ble_body, model_ids={"001"},
                            profiles={"001": ble_profile})
    variants = ble_result["definition"]["operationVariants"]
    assert variants
    assert all(variant["request"]["commandHex"] == "0x14" for variant in variants)
    assert all(variant["request"].get("dataHex") for variant in variants)
    with pytest.raises(CatalogError, match="内置功能不属于"):
        operate(document, "feature-definition", {**ble_body, "transport": "mqtt",
                "source": {"kind": "builtin", "adapterId": "overseas-lock-mqtt"}},
                model_ids={"001"}, profiles={"001": ble_profile})

    published_document, reference = _published_catalog()
    published = published_document["catalog"]["published"][0]
    published["metadata"]["features"].append({"id": "access_record.query", "label": "自定义查询"})
    custom_request = {"cmd": "customAccessQuery", "data": {"cursor": 0}}
    published["metadata"].setdefault("featureDefinitions", {})["access_record.query"] = {
        "requestTopic": "access/request", "responseTopic": "access/response",
        "requestParameters": custom_request, "responseParameters": {"code": "00"},
    }
    query_body = {"modelId": "001", "transport": "mqtt", "featureId": "access_record.query",
                  "source": {"kind": "published", "adapterId": reference["adapterId"],
                             "version": reference["version"]}}
    _, result = operate(published_document, "feature-definition", query_body,
                        model_ids={"001"}, profiles={"001": _profile()})
    assert result["definition"]["requestParameters"] == custom_request


def test_explicit_pending_null_builtin_request_is_not_filled_by_query_aliases():
    document = empty_document()
    profile = _profile(capabilities={"battery.level.read": CapabilityStatus.SUPPORTED})
    body = {"modelId": "001", "transport": "mqtt", "featureId": "battery.level.read",
            "source": {"kind": "builtin", "adapterId": "overseas-lock-mqtt"}}
    definition = {"requestTopic": None, "responseTopic": None, "requestParameters": None,
                 "responseParameters": None, "resultCodes": None,
                 "operationVariants": [{"id": "unconfirmed", "label": "待确认",
                                         "request": None, "expectedResponse": None,
                                         "pendingFields": ["发送数据", "期望回复"]}],
                 "supportStatus": "supported"}
    updated, _ = operate(document, "save-feature-draft", {**body, "revision": 0,
                            "definition": definition}, model_ids={"001"}, profiles={"001": profile})
    _, result = operate(updated, "feature-definition", body, model_ids={"001"}, profiles={"001": profile})
    assert result["isPending"] is True
    assert result["definition"] == definition


@pytest.mark.parametrize("transport", ["mqtt", "ble"])
def test_concrete_operations_roundtrip_and_remain_model_scoped(transport):
    document = empty_document()
    profiles = {model: _profile(model, {"configuration.sound": CapabilityStatus.SUPPORTED}) for model in ("001", "002")}
    body = {"modelId": "001", "transport": transport, "featureId": "configuration.sound",
            "source": {"kind": "builtin", "adapterId": f"overseas-lock-{transport}"}}
    variants = [{"id": "off", "label": "关闭", "request": {"cmd": "setConfig", "data": {"doorInfo": {"sound": 0}}}
                 if transport == "mqtt" else {"commandHex": "0x07", "dataHex": "020100"},
                 "expectedResponse": {"cmd": "setConfig", "code": "000000"} if transport == "mqtt"
                 else {"commandHex": "0x07", "statusHex": "0x00"}},
                {"id": "on", "label": "开启", "request": None, "expectedResponse": None,
                 "pendingFields": ["发送数据", "期望回复"]}]
    definition = {"operationVariants": variants, "supportStatus": "supported"}
    updated, result = operate(document, "save-feature-draft", {**body, "revision": 0, "definition": definition},
                              model_ids=set(profiles), profiles=profiles)
    unchanged, read = operate(updated, "feature-definition", body, model_ids=set(profiles), profiles=profiles)
    assert unchanged == updated and read["definition"] == definition and read["isPending"]
    _, other = operate(updated, "feature-definition", {**body, "modelId": "002"}, model_ids=set(profiles), profiles=profiles)
    assert not other["isPending"]
    assert other["definition"] != definition
    assert updated["catalog"]["published"] == [] and updated["catalog"]["bindings"] == []
    with pytest.raises(CatalogError, match="不能作为整份协议版本发布"):
        operate(updated, "confirm", {"revision": 1, "draftId": result["draftId"], "confirmed": True})
    for invalid in ([{**variants[0], "request": "not-json"}], [variants[0], variants[0]],
                    [{**variants[0], "pendingFields": [None]}], [{**variants[0], "unrecognized": True}], []):
        with pytest.raises(CatalogError):
            operate(document, "save-feature-draft", {**body, "revision": 0,
                    "definition": {**definition, "operationVariants": invalid}}, model_ids=set(profiles), profiles=profiles)
    if transport == "ble":
        with pytest.raises(CatalogError, match="BLE 功能不能包含"):
            operate(document, "save-feature-draft", {**body, "revision": 0,
                    "definition": {**definition, "operationVariants": [{**variants[0], "requestTopic": "cmd"}]}},
                    model_ids=set(profiles), profiles=profiles)


def test_operations_preserve_legacy_fields_and_published_original():
    document, reference = _published_catalog()
    profiles = {"001": _profile()}
    body = {"modelId": "001", "transport": "mqtt", "featureId": "read",
            "source": {"kind": "published", "adapterId": reference["adapterId"], "version": reference["version"]}}
    definition = {**_definition(), "operationVariants": [{"id": "read", "label": "读取",
                  "request": {"cmd": "get", "data": 1}, "expectedResponse": {"code": "000000"}}]}
    updated, _ = operate(document, "save-feature-draft", {**body, "revision": 3, "definition": definition},
                          model_ids=set(profiles), profiles=profiles)
    assert updated["catalog"]["published"] == document["catalog"]["published"]
    assert updated["catalog"]["bindings"] == document["catalog"]["bindings"]
    _, read = operate(updated, "feature-definition", body, model_ids=set(profiles), profiles=profiles)
    assert read["definition"] == definition
    # New published definitions read their own exact operation values, without a builtin fallback.
    document["catalog"]["published"][0]["metadata"]["featureDefinitions"]["read"] = definition
    _, read = operate(document, "feature-definition", body, model_ids=set(profiles), profiles=profiles)
    assert read["definition"]["operationVariants"] == definition["operationVariants"]


def test_published_document_examples_are_matched_to_exact_feature_without_inference():
    document, reference = _published_catalog()
    published = document["catalog"]["published"][0]
    published["metadata"]["featureDefinitions"] = {}
    published["examples"] = [
        {"title": "原始读取示例", "request": {"cmd": "read", "data": 42},
         "expectedResponse": {"cmd": "read", "code": "100001"}},
        {"featureId": "write", "request": {"cmd": "read", "data": 99}, "expectedResponse": {"code": "000000"}},
    ]
    profiles = {"001": _profile()}
    body = {"modelId": "001", "transport": "mqtt", "featureId": "read",
            "source": {"kind": "published", "adapterId": reference["adapterId"], "version": reference["version"]}}
    unchanged, read = operate(document, "feature-definition", body, model_ids=set(profiles), profiles=profiles)
    assert unchanged == document
    variants = read["definition"]["operationVariants"]
    assert len(variants) == 1
    assert variants[0]["request"] == {"cmd": "read", "data": 42}
    assert variants[0]["expectedResponse"] == {"cmd": "read", "code": "100001"}
    assert variants[0]["requestTopic"] is None
    assert "发送 Topic" in variants[0]["pendingFields"]
    published["metadata"]["features"].append({"id": "another-read", "command": "read"})
    _, ambiguous = operate(document, "feature-definition", body, model_ids=set(profiles), profiles=profiles)
    assert "operationVariants" not in ambiguous["definition"]


def test_imported_field_descriptions_are_not_outgoing_message_values():
    document, reference = _published_catalog()
    metadata = document["catalog"]["published"][0]["metadata"]
    metadata["featureDefinitions"] = {}
    metadata["mqttDetails"]["requestParameters"] = [{"scope": "read", "name": "cmd", "type": "string", "source": "spec.md"}]
    profiles = {"001": _profile()}
    _, read = operate(document, "feature-definition", {"modelId": "001", "transport": "mqtt", "featureId": "read",
        "source": {"kind": "published", "adapterId": reference["adapterId"], "version": reference["version"]}},
        model_ids=set(profiles), profiles=profiles)
    assert read["definition"]["requestParameters"] is None
