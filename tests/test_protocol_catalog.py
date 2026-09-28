from dataclasses import FrozenInstanceError

import pytest

from automation.protocol_catalog import (
    CatalogError,
    ProtocolCatalog,
    bind_version,
    builtin_reference,
    confirm_for_publication,
    edit_draft,
    import_draft,
    is_executable,
    publish_draft,
    resolve_binding,
    rollback_binding,
    validate_draft,
    _mqtt_detail_errors,
)


def _definition(version="1", transport="mqtt", evidence_status="confirmed"):
    fields = {
        "adapterId": "vendor.lock",
        "transport": transport,
        "displayName": "Vendor lock protocol",
        "version": version,
        "requestSchema": {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
        "responseSchema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
    }
    if transport == "mqtt":
        fields["mqttDetails"] = {
            "topics": {"commandRequest": {"value": "device/{uuid}/cmd", "source": "spec section 2"},
                       "commandResponse": {"value": "device/cmd/reply", "source": "spec section 2"},
                       "eventRequest": {"value": "device/event", "source": "spec section 3", "status": "confirmed"},
                       "eventResponse": {"value": "device/event/reply", "source": "spec section 3", "status": "confirmed"}},
            "requestParameters": [{"scope": "common", "name": "cmd", "type": "string", "required": True,
                                   "description": "command", "source": "spec section 2"}],
            "responseParameters": [{"scope": "common", "name": "ok", "type": "boolean", "required": True,
                                    "description": "outcome", "source": "spec section 2"}],
            "resultCodes": [{"scope": "common", "code": "true", "meaning": "success", "source": "spec section 2"}],
        }
    evidence = {key: {"status": evidence_status, "source": "spec section 2"} for key in fields}
    return fields, evidence


def _draft(catalog, version="1", transport="mqtt", evidence_status="confirmed", examples=None, target_model_id="model-A"):
    fields, evidence = _definition(version, transport, evidence_status)
    if examples is None:
        examples = [{"request": {"cmd": "read"}, "expectedResponse": {"ok": True}}]
    return import_draft(catalog, source_reference="manual://protocol-v1", fields=fields,
                        field_evidence=evidence, examples=examples, target_model_id=target_model_id)


def _publish(catalog, draft_id):
    catalog, token = confirm_for_publication(catalog, draft_id, confirmed=True)
    return publish_draft(catalog, draft_id, confirmation_id=token)


def test_missing_metadata_and_unconfirmed_fields_block_validation():
    fields, evidence = _definition()
    del fields["responseSchema"]
    evidence["responseSchema"] = {"status": "unknown", "source": "not provided"}
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual://incomplete",
                                     fields=fields, field_evidence=evidence)

    errors = validate_draft(catalog, draft_id)
    assert any("缺少必填字段: responseSchema" in item for item in errors)
    assert any("字段尚未确认: responseSchema" in item for item in errors)
    with pytest.raises(CatalogError, match="未通过验证"):
        confirm_for_publication(catalog, draft_id, confirmed=True)


def test_mqtt_requires_sourced_topics_parameters_and_codes_before_publication():
    fields, evidence = _definition()
    del fields["mqttDetails"]
    del evidence["mqttDetails"]
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual://no-mqtt-details",
                                     fields=fields, field_evidence=evidence)
    issues = validate_draft(catalog, draft_id)
    assert any("缺少 Topic" in issue for issue in issues)
    assert any("缺少已确认的原文证据" in issue for issue in issues)

    fields, evidence = _definition()
    fields["mqttDetails"]["topics"]["commandRequest"]["source"] = ""
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual://bad-topic-source",
                                     fields=fields, field_evidence=evidence)
    assert any("commandRequest 缺少原文值或来源" in issue for issue in validate_draft(catalog, draft_id))


def test_optional_mqtt_topic_can_be_explicitly_not_applicable_with_human_evidence():
    fields, evidence = _definition()
    fields["mqttDetails"]["topics"]["eventResponse"] = {
        "status": "not_applicable", "value": "", "source": "人工核对：当前设备没有事件应答 Topic",
    }
    assert _mqtt_detail_errors(fields["mqttDetails"]) == []


def test_unknown_or_unsourced_optional_topics_block_publication():
    fields, evidence = _definition()
    fields["mqttDetails"]["topics"]["eventRequest"] = {
        "status": "unknown", "value": "device/event", "source": "spec section 3",
    }
    fields["mqttDetails"]["topics"]["eventResponse"] = {
        "status": "confirmed", "value": "device/event/reply", "source": "",
    }
    errors = _mqtt_detail_errors(fields["mqttDetails"])
    assert any("eventRequest 状态未确认" in issue for issue in errors)
    assert any("eventResponse 已确认但缺少原文值或来源" in issue for issue in errors)


def test_legacy_optional_topics_without_status_remain_confirmed_when_sourced():
    fields, _ = _definition()
    fields["mqttDetails"]["topics"]["eventRequest"] = {
        "value": "device/event", "source": "spec section 3",
    }
    fields["mqttDetails"]["topics"]["eventResponse"] = {
        "value": "device/event/reply", "source": "spec section 3",
    }
    assert _mqtt_detail_errors(fields["mqttDetails"]) == []


def test_required_command_topics_cannot_be_marked_not_applicable():
    fields, evidence = _definition()
    fields["mqttDetails"]["topics"]["commandRequest"] = {
        "status": "not_applicable", "value": "", "source": "人工核对",
    }
    assert any("必填 Topic commandRequest 不能标为不适用"
               in issue for issue in _mqtt_detail_errors(fields["mqttDetails"]))


def test_duplicate_document_version_stays_one_draft():
    fields, evidence = _definition()
    catalog, _ = import_draft(ProtocolCatalog(), source_reference="sample.md", fields=fields, field_evidence=evidence)
    with pytest.raises(CatalogError, match="已存在"):
        import_draft(catalog, source_reference="sample.md", fields=fields, field_evidence=evidence)


def test_conflict_and_unconfirmed_optional_evidence_block_validation():
    fields, evidence = _definition()
    evidence["requestSchema"] = {"status": "conflict", "references": ["page 2", "page 8"]}
    evidence["optionalField"] = {"status": "unknown", "source": "not provided"}
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual://conflict",
                                     fields=fields, field_evidence=evidence)

    errors = validate_draft(catalog, draft_id)
    assert "字段存在冲突: requestSchema" in errors
    assert "字段尚未确认: optionalField" in errors


def test_confirmed_evidence_requires_concrete_source():
    fields, evidence = _definition()
    evidence["adapterId"]["source"] = "TBD"
    with pytest.raises(CatalogError, match="具体 source"):
        import_draft(ProtocolCatalog(), source_reference="manual://spec", fields=fields, field_evidence=evidence)


def test_examples_are_checked_against_declared_schema_and_unsupported_schema_blocks():
    catalog, draft_id = _draft(ProtocolCatalog(), examples=[
        {"request": {"cmd": 3}, "expectedResponse": {"ok": True}},
    ])
    errors = validate_draft(catalog, draft_id)
    assert any("示例 1.request.cmd" in item and "type=string" in item for item in errors)
    with pytest.raises(CatalogError, match="未通过验证"):
        confirm_for_publication(catalog, draft_id, confirmed=True)

    fields, evidence = _definition()
    fields["requestSchema"] = {"$ref": "other.json#/request"}
    catalog, draft_id = import_draft(ProtocolCatalog(), source_reference="manual://unsupported",
                                     fields=fields, field_evidence=evidence)
    assert any("不支持的 schema 关键字 $ref" in item for item in validate_draft(catalog, draft_id))


def test_workflow_example_requires_explicit_steps_policies_and_expectations():
    steps = [{"phase": "main", "request": {"cmd": "read"}, "expectedResponse": {"ok": True}},
             {"phase": "cleanup", "request": {"cmd": "restore"}, "expectedResponse": {"ok": True}}]
    catalog, draft_id = _draft(ProtocolCatalog(), examples=[{
        "workflowSteps": steps, "failurePolicy": "stop-main-run-cleanup",
        "timeoutPolicy": {"seconds": 5, "onTimeout": "unknown"},
    }])
    assert validate_draft(catalog, draft_id) == ()
    published, _ = _publish(catalog, draft_id)
    from automation.protocol_case_generator import generate_case_drafts
    generated = generate_case_drafts(published.published[0])
    assert len(generated) == 1 and generated[0]["caseType"] == "workflow"
    assert generated[0]["executable"] is False

    catalog, draft_id = _draft(ProtocolCatalog(), examples=[{"workflowSteps": [{"phase": "main", "request": {"cmd": "read"}}]}])
    issues = validate_draft(catalog, draft_id)
    assert any("失败和超时策略" in issue for issue in issues)
    assert any("expectedResponse" in issue for issue in issues)


def test_publication_requires_separate_confirmation_and_keeps_revision_immutable():
    catalog, draft_id = _draft(ProtocolCatalog(), examples=[{"request": {"cmd": "read"}, "expectedResponse": {"ok": True}}])
    with pytest.raises(CatalogError, match="明确确认"):
        confirm_for_publication(catalog, draft_id, confirmed=False)
    with pytest.raises(CatalogError, match="有效的发布确认"):
        publish_draft(catalog, draft_id, confirmation_id="")

    catalog, ref = _publish(catalog, draft_id)
    publication = catalog.published[0]
    assert publication.to_dict()["sourceReference"] == "manual://protocol-v1"
    assert publication.to_dict()["fieldEvidence"]["requestSchema"]["source"] == "spec section 2"
    assert ref.version == "1"
    assert not catalog.drafts
    with pytest.raises(FrozenInstanceError):
        publication.version = "2"
    with pytest.raises(CatalogError, match="草稿不存在"):
        edit_draft(catalog, draft_id, fields={}, field_evidence={})


def test_catalog_round_trip_preserves_pending_publication_confirmation():
    catalog, draft_id = _draft(ProtocolCatalog(), examples=[{"request": {"cmd": "read"}, "expectedResponse": {"ok": True}}])
    catalog, token = confirm_for_publication(catalog, draft_id, confirmed=True)
    restored = ProtocolCatalog.from_dict(catalog.to_dict())
    assert restored.to_dict() == catalog.to_dict()

    restored, ref = publish_draft(restored, draft_id, confirmation_id=token)
    restored = bind_version(restored, "model-A", ref)
    assert ProtocolCatalog.from_dict(restored.to_dict()).to_dict() == restored.to_dict()


def test_duplicate_transport_adapter_version_rejected_but_other_transport_is_distinct():
    catalog, first_id = _draft(ProtocolCatalog(), version="1", transport="mqtt")
    catalog, mqtt_ref = _publish(catalog, first_id)
    catalog, second_id = _draft(catalog, version="1", transport="mqtt")
    catalog, token = confirm_for_publication(catalog, second_id, confirmed=True)
    with pytest.raises(CatalogError, match="相同传输、适配器和版本"):
        publish_draft(catalog, second_id, confirmation_id=token)

    catalog, ble_id = _draft(catalog, version="1", transport="ble")
    catalog, ble_ref = _publish(catalog, ble_id)
    assert mqtt_ref.transport == "mqtt"
    assert ble_ref.transport == "ble"
    assert len(catalog.published) == 2


def test_model_specific_rollback_preserves_other_model_binding_and_revision():
    catalog, old_id = _draft(ProtocolCatalog(), version="1")
    catalog, old_ref = _publish(catalog, old_id)
    catalog, new_id = _draft(catalog, version="2", target_model_id="model-B")
    catalog, new_ref = _publish(catalog, new_id)
    catalog = bind_version(catalog, "model-A", new_ref)
    catalog = bind_version(catalog, "model-B", new_ref)
    assert not is_executable(catalog, "model-A", new_ref)
    assert is_executable(catalog, "model-A", new_ref, supported_adapters={("mqtt", "vendor.lock", "2")})

    original_new_revision = next(item for item in catalog.published if item.version == "2")
    catalog = rollback_binding(catalog, "model-A", "mqtt", "vendor.lock", "1")
    assert resolve_binding(catalog, "model-A", "mqtt") == old_ref
    assert resolve_binding(catalog, "model-B", "mqtt") == new_ref
    assert not is_executable(catalog, "model-A", new_ref, supported_adapters={("mqtt", "vendor.lock", "1")})
    assert is_executable(catalog, "model-A", old_ref, supported_adapters={("mqtt", "vendor.lock", "1")})
    assert is_executable(catalog, "model-B", new_ref, supported_adapters={("mqtt", "vendor.lock", "2")})
    assert next(item for item in catalog.published if item.version == "2") is original_new_revision


def test_unbound_model_fails_closed_and_legacy_fallback_stays_outside_catalog():
    catalog, draft_id = _draft(ProtocolCatalog())
    catalog, new_ref = _publish(catalog, draft_id)
    assert not is_executable(catalog, "model-A", new_ref, supported_adapters={("mqtt", "vendor.lock", "2")})
    catalog = bind_version(catalog, "model-A", new_ref)
    assert not is_executable(catalog, "model-A", new_ref)
    assert not is_executable(catalog, "model-A", new_ref, supported_adapters={("mqtt", "other-adapter", "1")})
    assert not is_executable(catalog, "model-A", new_ref, supported_adapters={("mqtt", "vendor.lock", "2")})
    assert is_executable(catalog, "model-A", new_ref, supported_adapters={("mqtt", "vendor.lock", "1")})

    legacy = builtin_reference("mqtt", "legacy.mqtt", "existing")
    assert legacy not in catalog.published
    assert resolve_binding(catalog, "model-C", "mqtt", legacy_fallback=legacy) == legacy
    assert not is_executable(catalog, "model-C", legacy, legacy_fallback=legacy)
    assert is_executable(catalog, "model-C", legacy, supported_adapters={("mqtt", "legacy.mqtt", "existing")}, legacy_fallback=legacy)


def test_reloaded_catalog_rejects_duplicate_or_dangling_bindings():
    catalog, draft_id = _draft(ProtocolCatalog())
    catalog, ref = _publish(catalog, draft_id)
    catalog = bind_version(catalog, "model-A", ref)
    document = catalog.to_dict()
    document["bindings"].append(document["bindings"][0])
    with pytest.raises(CatalogError, match="重复标识"):
        ProtocolCatalog.from_dict(document)
    document["bindings"].pop()
    document["bindings"][0]["reference"]["version"] = "missing"
    with pytest.raises(CatalogError, match="未发布协议"):
        ProtocolCatalog.from_dict(document)
