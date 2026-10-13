from copy import deepcopy
import pytest

from automation.device_profiles import load_device_profile_catalog
from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import empty_document, operate
from automation.feature_execution import prepare_mqtt, prepare_ble_preset, decorate_cases
from automation.feature_execution import attach_revision_result, operation_for_case
from automation.generated_case_draft_service import operate as case_operation, empty_document as empty_cases
from automation.ble_frame_preview import preview_frames


@pytest.fixture
def profiles():
    return {profile.model_id: profile for profile in load_device_profile_catalog(strict=True).list_published()}


def call(document, action, body, profiles):
    return operate(document, action, body, model_ids=set(profiles), profiles=profiles)


def feature(document, profiles, transport="mqtt", feature_id="configuration.read"):
    body = {"modelId": "001", "transport": transport, "featureId": feature_id,
            "source": {"kind": "builtin", "adapterId": f"overseas-lock-{transport}", "version": "legacy"}}
    _, result = call(document, "feature-definition", body, profiles)
    result["definition"].pop("mappingStatus", None)
    return body, deepcopy(result["definition"])


def publish(document, profiles, body, definition):
    document, saved = call(document, "save-feature-draft", {**body, "revision": document["revision"], "definition": definition}, profiles)
    document, confirmed = call(document, "confirm-feature", {**body, "revision": document["revision"], "draftId": saved["draftId"], "confirmed": True}, profiles)
    return call(document, "publish-feature", {**body, "revision": document["revision"], "draftId": saved["draftId"], "confirmationId": confirmed["confirmationId"]}, profiles)


def test_draft_review_digest_revision_and_model_isolation(profiles):
    document = empty_document()
    body, definition = feature(document, profiles)
    definition["operationVariants"][0]["label"] = "查询全部配置"
    document, saved = call(document, "save-feature-draft", {**body, "revision": 0, "definition": definition}, profiles)
    assert prepare_mqtt({"caseId": "getConfig"}, document, "001")[1] is None
    with pytest.raises(CatalogError, match="审核已失效"):
        call(document, "publish-feature", {**body, "revision": 1, "draftId": saved["draftId"]}, profiles)
    document, confirmed = call(document, "confirm-feature", {**body, "revision": 1, "draftId": saved["draftId"], "confirmed": True}, profiles)
    definition["featureLabel"] = "配置读取"
    document, _ = call(document, "save-feature-draft", {**body, "revision": 2, "definition": definition}, profiles)
    with pytest.raises(CatalogError, match="审核已失效"):
        call(document, "publish-feature", {**body, "revision": 3, "draftId": saved["draftId"], "confirmationId": confirmed["confirmationId"]}, profiles)
    document, released = publish(document, profiles, body, definition)
    request = {"caseId": "getConfig", "data": "original"}
    assert prepare_mqtt(request, document, "001")[0] is request
    assert prepare_mqtt(request, document, "002")[1] is None
    assert released["featureRelease"]["contentChangedIds"] == []
    presets, cases = decorate_cases(document, "001", "mqtt", {"getConfig": {}}, [{"id": "getConfig"}])
    assert cases[0]["title"] == "查询全部配置" and cases[0]["needsProtocolReview"] is False
    assert presets["getConfig"]["protocolRevision"]["revisionId"] == released["featureRelease"]["revisionId"]
    with pytest.raises(CatalogError, match="其他页面"):
        call(document, "rollback-feature", {**body, "revision": 0}, profiles)


def test_wire_change_blocks_matching_and_related_old_cases_even_with_client_version(profiles):
    document = empty_document()
    body, definition = feature(document, profiles)
    definition["operationVariants"][0]["request"]["data"] = "sysInfo"
    definition["operationVariants"][0]["requestTopic"] = "new/cmd/{uuid}"
    document, released = publish(document, profiles, body, definition)
    for case_id in ("getConfig", "setConfig.soundOn"):
        with pytest.raises(CatalogError, match="需重新审核"):
            prepare_mqtt({"caseId": case_id, "protocolRevision": released["featureRelease"]}, document, "001")
    assert prepare_mqtt({"caseId": "getPermission"}, document, "001")[1] is None
    document, _ = call(document, "rollback-feature", {**body, "revision": document["revision"], "revisionId": ""}, profiles)
    assert prepare_mqtt({"caseId": "getConfig"}, document, "001")[1] is None


def test_ble_wire_change_blocks_old_preset(profiles):
    body, definition = feature(empty_document(), profiles, "ble")
    row = definition["operationVariants"][0]
    row["request"]["dataHex"] = "0F01"
    document, _ = publish(empty_document(), profiles, body, definition)
    with pytest.raises(CatalogError, match="需重新审核"):
        prepare_ble_preset({"command": 7}, {"caseId": row["id"]}, document, "001")


def test_loaded_naming_revision_stays_fixed_and_cannot_cross_model(profiles):
    body, definition = feature(empty_document(), profiles)
    definition["operationVariants"][0]["label"] = "第一次名称"
    document, first = publish(empty_document(), profiles, body, definition)
    definition["operationVariants"][0]["label"] = "第二次名称"
    document, _ = publish(document, profiles, body, definition)
    request = {"caseId": "getConfig", "protocolRevision": {"revisionId": first["featureRelease"]["revisionId"]}}
    assert prepare_mqtt(request, document, "001")[1]["operation"]["label"] == "第一次名称"
    assert prepare_mqtt({"caseId": "getConfig", "protocolRevision": None}, document, "001")[1] is None
    with pytest.raises(CatalogError):
        from automation.feature_execution import pinned_operation
        pinned_operation(document, "002", "mqtt", request, None)


def test_offline_mqtt_preview_uses_published_topic_and_rejects_private_client_topic(profiles):
    from automation.mqtt_service import build_published_message
    body, definition = feature(empty_document(), profiles)
    definition["operationVariants"][0]["requestTopic"] = "example/{uuid}"
    definition["operationVariants"][0]["request"]["data"] = "sysInfo"
    document, _ = publish(empty_document(), profiles, body, definition)
    message = build_published_message({"modelId": "001", "caseId": "getConfig", "cmd": "getConfig", "uuid": "TEST01", "_publishedRequestTopic": "fake"}, document)
    assert message.topic == "example/TEST01" and message.payload["data"] == "sysInfo"


@pytest.mark.parametrize("alter", [lambda row: row["request"].update(cmd="unknown"),
                                   lambda row: row["request"].update(uuid="fixed"),
                                   lambda row: row.update(requestTopic="bad/#"),
                                   lambda row: row["expectedResponse"].update(code="unknown")])
def test_feature_review_rejects_undefined_wire_edits(profiles, alter):
    body, definition = feature(empty_document(), profiles)
    alter(definition["operationVariants"][0])
    document, saved = call(empty_document(), "save-feature-draft", {**body, "revision": 0, "definition": definition}, profiles)
    _, result = call(document, "validate-feature", {**body, "draftId": saved["draftId"]}, profiles)
    assert result["issues"]
    with pytest.raises(CatalogError):
        call(document, "confirm-feature", {**body, "revision": 1, "draftId": saved["draftId"], "confirmed": True}, profiles)


def linked_draft(document, profiles, transport="mqtt"):
    body, definition = feature(document, profiles, transport)
    row = definition["operationVariants"][0]
    snapshot = {"request": row["request"], "expectedResponse": row["expectedResponse"],
                "requestTopic": row.get("requestTopic") or "", "responseTopic": row.get("responseTopic") or ""}
    step = {"phase": "main", "label": row["label"], "request": row["request"], "expectedResponse": row["expectedResponse"],
            "expectedStatus": row["expectedResponse"].get("code", row["expectedResponse"].get("statusHex")), "protocolLink": {"featureId": body["featureId"], "operationId": row["id"],
            "source": body["source"], "revisionId": "builtin", "protocolSnapshot": deepcopy(snapshot)}}
    return {"caseId": f"linked.{transport}.001.test", "modelId": "001", "title": "配置回查", "transport": transport, "adapterId": f"overseas-lock-{transport}",
            "protocolVersion": "legacy", "protocolRevisionId": "builtin", "sourceReference": "builtin", "caseType": "workflow",
            "workflowSteps": [step], "status": "draft", "executable": False, "failurePolicy": "stop", "timeoutPolicy": "fail"}


def test_linked_workflow_requires_server_review_and_rechecks_snapshot(profiles):
    protocol = empty_document()
    draft = linked_draft(protocol, profiles)
    cases, _ = case_operation(empty_cases(), "save", {"revision": 0, "draft": draft}, protocol_document=protocol, profiles=profiles)
    variables = {"uuid": "TEST01", "serialNo": "12345"}
    reply = {"cmd": "getConfig", "uuid": "TEST01", "serialNo": "12345", "code": "000000"}
    body = {"caseId": draft["caseId"], "modelId": "001", "mockReply": [reply], "mockVariables": variables}
    assert case_operation(cases, "simulate", body, protocol_document=protocol, profiles=profiles)[1]["status"] == "blocked"
    cases, _ = case_operation(cases, "review", {**body, "revision": 1}, protocol_document=protocol, profiles=profiles, reviewer="local")
    result = case_operation(cases, "simulate", body, protocol_document=protocol, profiles=profiles)[1]
    assert result["passed"] and result["sent"] is False
    assert case_operation(cases, "simulate", {**body, "mockReply": [{"code": "000000"}]}, protocol_document=protocol, profiles=profiles)[1]["status"] == "failed"
    source, definition = feature(protocol, profiles)
    definition["operationVariants"][0]["label"] = "新查询名称"
    protocol, _ = publish(protocol, profiles, source, definition)
    assert case_operation(cases, "simulate", body, protocol_document=protocol, profiles=profiles)[1]["comparisons"][0]["label"] == "新查询名称"
    definition["operationVariants"][0]["request"]["data"] = "sysInfo"
    protocol, _ = publish(protocol, profiles, source, definition)
    listed = case_operation(cases, "list", {}, protocol_document=protocol, profiles=profiles)[1]["drafts"][0]
    assert listed["reviewRequired"] and "收发已变化" in listed["blockedReason"]
    assert case_operation(cases, "simulate", body, protocol_document=protocol, profiles=profiles)[1]["status"] == "blocked"


def test_linked_ble_simulation_accepts_full_hex_response_frame(profiles):
    import ble_protocol

    protocol = empty_document()
    draft = linked_draft(protocol, profiles, "ble")
    cases, _ = case_operation(empty_cases(), "save", {"revision": 0, "draft": draft}, protocol_document=protocol, profiles=profiles)
    step = draft["workflowSteps"][0]
    response = {**step["expectedResponse"], "dataHex": "00"}
    frames = preview_frames(step["request"], response)
    assert frames["responseFrame"]["hex"]
    variables = {"uuid": "TEST01", "serialNo": "12345"}
    body = {"caseId": draft["caseId"], "modelId": "001", "mockVariables": variables}
    cases, _ = case_operation(cases, "review", {**body, "revision": 1}, protocol_document=protocol, profiles=profiles, reviewer="local")
    valid = case_operation(cases, "simulate", {**body, "mockReply": [frames["responseFrame"]["hex"]]}, protocol_document=protocol, profiles=profiles)[1]
    assert valid["status"] == "passed" and valid["sent"] is False
    parsed = ble_protocol.parse_outer_response(ble_protocol.bytes_from_hex(frames["responseFrame"]["hex"]))
    wrong_status = "0x01" if f"0x{parsed.status:02X}" != "0x01" else "0x02"
    wrong_frame = preview_frames(step["request"], {**response, "statusHex": wrong_status})["responseFrame"]["hex"]
    invalid = case_operation(cases, "simulate", {**body, "mockReply": [wrong_frame]}, protocol_document=protocol, profiles=profiles)[1]
    assert invalid["status"] == "failed" and invalid["sent"] is False


@pytest.mark.parametrize("transport", ["mqtt", "ble"])
def test_reports_use_protocol_revision_snapshot_after_current_name_changes(profiles, transport):
    from automation.reporting import render_markdown_report

    document = empty_document()
    body, definition = feature(document, profiles, transport)
    row = definition["operationVariants"][0]
    historical_label = f"历史名称-{transport}"
    row["label"] = historical_label
    document, first = publish(document, profiles, body, definition)
    selected = operation_for_case(document, "001", transport, row["id"])
    result = attach_revision_result({"caseId": row["id"], "name": historical_label, "status": "成功"}, selected, {"caseId": row["id"]}, transport)
    historical_version = result["protocolRevision"]["version"]

    changed = deepcopy(definition)
    changed["operationVariants"][0]["label"] = f"当前名称-{transport}"
    document, current = publish(document, profiles, body, changed)
    assert current["featureRelease"]["revisionId"] != first["featureRelease"]["revisionId"]
    report = render_markdown_report({"protocol": transport, "records": [result], "summary": {}})
    assert historical_label in report
    assert historical_version in report
    assert f"当前名称-{transport}" not in report
def test_full_ble_frame_golden_and_pending_values():
    import ble_protocol as ble
    frames = preview_frames({"commandHex": "0x01", "dataHex": "0002"}, {"commandHex": "0x01", "statusHex": "0x00", "dataHex": "0002"})
    assert frames["requestFrame"]["hex"] == "55 AA 0F 09 00 00 00 30 01 02 00 00 02 01 C9"
    for key in ("requestFrame", "responseFrame"):
        raw = ble.bytes_from_hex(frames[key]["hex"])
        assert raw[:2] == ble.HEADER_55AA
        assert not frames[key]["pending"]
    response = ble.parse_outer_response(ble.bytes_from_hex(frames["responseFrame"]["hex"]))
    assert response.command == 1 and response.status == 0 and response.data == b"\x00\x02"
    example = preview_frames({"commandHex": "0x01", "dataHex": "0100"}, {"commandHex": "0x01", "statusHex": "0x00", "dataHex": "010100"})
    assert example["requestFrame"]["hex"] == "55 AA 0F 09 00 00 00 30 01 02 00 01 00 02 C9"
    assert example["responseFrame"]["hex"] == "55 AA 0F 00 0B 00 00 00 30 01 00 03 00 01 01 00 02 CB"
    pending = preview_frames({"commandHex": "0x01", "dataHex": "${runtime}"}, {"commandHex": "0x01", "statusHex": "0x00"})
    assert not pending["requestFrame"]["hex"] and pending["responseFrame"]["pending"]
