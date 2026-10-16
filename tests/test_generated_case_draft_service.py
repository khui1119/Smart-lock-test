import pytest

from automation.generated_case_draft_service import empty_document, local_api, operate
from automation.protocol_catalog import CatalogError
from automation.cloud_hub import Hub
from test_protocol_binding_gates import _bound_document


def test_generate_edit_and_delete_drafts_without_making_them_executable():
    protocol = _bound_document("mqtt")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    document, generated = operate(empty_document(), "generate", {"revision": 0, "reference": selected, "modelId": "001"}, protocol_document=protocol)
    assert generated["generatedCount"] == 1
    draft = generated["drafts"][0]
    assert draft["executable"] is False and draft["status"] == "draft"
    assert draft["expectedStatus"] == "unknown"

    with pytest.raises(CatalogError, match="其他页面修改"):
        operate(document, "save", {"revision": 0, "draft": draft})
    with pytest.raises(CatalogError, match="不可执行"):
        operate(document, "save", {"revision": 1, "draft": {**draft, "executable": True}})
    with pytest.raises(CatalogError, match="身份不可修改"):
        operate(document, "save", {"revision": 1, "draft": {**draft, "adapterId": "other"}})

    edited = {**draft, "title": "读取配置 · 参数 1", "request": {"slot": 1}, "expectedResponse": None, "expectedStatus": "OK"}
    document, saved = operate(document, "save", {"revision": 1, "draft": edited})
    assert saved["drafts"][0]["expectedStatus"] == "unknown"
    document, repeated = operate(document, "generate", {"revision": 2, "reference": selected, "modelId": "001"}, protocol_document=protocol)
    assert repeated["generatedCount"] == 0
    assert repeated["drafts"][0]["title"] == "读取配置 · 参数 1"
    with pytest.raises(CatalogError, match="回收站"):
        operate(document, "delete", {"revision": 3, "caseId": draft["caseId"], "modelId": "001"})
    assert document["drafts"][0]["caseId"] == draft["caseId"]


def test_local_generated_drafts_persist_separately_from_protocol_catalog(tmp_path):
    path = tmp_path / "drafts.json"
    protocol = _bound_document("ble")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    generated = local_api("generate", {"revision": 0, "reference": selected, "modelId": "001"}, path=path, protocol_document=protocol)
    assert generated["revision"] == 1
    assert local_api("list", path=path)["drafts"] == generated["drafts"]


def test_local_review_uses_server_actor_and_persists_without_execution_flag(tmp_path):
    path = tmp_path / "drafts.json"
    protocol = _bound_document("mqtt")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    generated = local_api("generate", {"revision": 0, "reference": selected, "modelId": "001"}, path=path, protocol_document=protocol)
    draft = {**generated["drafts"][0], "expectedResponse": {"value": 1}, "expectedStatus": "OK"}
    saved = local_api("save", {"revision": 1, "draft": draft}, path=path, protocol_document=protocol)
    result = local_api("review", {
        "revision": 2, "caseId": saved["drafts"][0]["caseId"], "modelId": "001", "reviewer": "forged",
    }, path=path, protocol_document=protocol)
    assert result["drafts"][0]["review"]["reviewer"] == "local"
    assert result["drafts"][0]["executable"] is False


def test_review_requires_known_expected_reply_and_exact_published_revision():
    protocol = _bound_document("mqtt")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    document, generated = operate(empty_document(), "generate", {"revision": 0, "reference": selected, "modelId": "001"}, protocol_document=protocol)
    draft = generated["drafts"][0]
    with pytest.raises(CatalogError, match="可判定的预期"):
        operate(document, "review", {"revision": 1, "caseId": draft["caseId"], "modelId": "001"}, protocol_document=protocol, reviewer="local")

    complete = {**draft, "expectedResponse": {"value": 1}, "expectedStatus": "OK"}
    document, _ = operate(document, "save", {"revision": 1, "draft": complete})
    changed_protocol = {**protocol, "catalog": {**protocol["catalog"], "published": [
        {**reference, "revisionId": "new-revision"},
    ]}}
    with pytest.raises(CatalogError, match="修订不存在"):
        operate(document, "review", {"revision": 2, "caseId": draft["caseId"], "modelId": "001"}, protocol_document=changed_protocol, reviewer="local")

    document, result = operate(document, "review", {
        "revision": 2, "caseId": draft["caseId"], "modelId": "001", "reviewer": "forged", "review": {"status": "confirmed"},
    }, protocol_document=protocol, reviewer="local")
    reviewed = result["drafts"][0]
    assert reviewed["review"]["status"] == "confirmed"
    assert reviewed["review"]["reviewer"] == "local"
    assert reviewed["review"]["reviewedAt"].endswith("Z")
    assert reviewed["status"] == "draft" and reviewed["executable"] is False

    with pytest.raises(CatalogError, match="由服务端管理"):
        operate(document, "save", {"revision": 3, "draft": reviewed})
    edited = {key: value for key, value in reviewed.items() if key != "review"}
    edited["title"] = "edited after review"
    document, saved = operate(document, "save", {"revision": 3, "draft": edited})
    assert "review" not in saved["drafts"][0]
    assert saved["drafts"][0]["executable"] is False


def test_workflow_review_requires_known_expectations_for_every_main_step_and_policies():
    protocol = _bound_document("ble")
    published = protocol["catalog"]["published"][0]
    published["examples"] = [{
        "workflowSteps": [
            {"phase": "main", "request": {"op": "read"}, "expectedResponse": {"ok": True}, "expectedStatus": "OK"},
            {"phase": "main", "request": {"op": "write"}, "expectedResponse": None, "expectedStatus": "unknown"},
            {"phase": "cleanup", "request": {"op": "cleanup"}, "expectedResponse": None, "expectedStatus": "unknown"},
        ],
        "failurePolicy": "stop-main-run-cleanup",
        "timeoutPolicy": {"seconds": 4, "onTimeout": "unknown"},
    }]
    reference = {key: published[key] for key in ("adapterId", "transport", "version")}
    document, generated = operate(empty_document(), "generate", {"revision": 0, "reference": reference, "modelId": "001"}, protocol_document=protocol)
    draft = generated["drafts"][0]
    with pytest.raises(CatalogError, match="可判定的预期"):
        operate(document, "review", {"revision": 1, "caseId": draft["caseId"], "modelId": "001"}, protocol_document=protocol, reviewer="local")

    draft["workflowSteps"][1].update(expectedResponse={"ok": True}, expectedStatus="OK")
    draft.pop("failurePolicy")
    with pytest.raises(CatalogError, match="失败和超时策略"):
        operate(document, "save", {"revision": 1, "draft": draft})

    draft = generated["drafts"][0]
    draft["workflowSteps"][1].update(expectedResponse={"ok": True}, expectedStatus="OK")
    draft["failurePolicy"] = "stop-main-run-cleanup"
    document, saved = operate(document, "save", {"revision": 1, "draft": draft})
    document, result = operate(document, "review", {
        "revision": 2, "caseId": saved["drafts"][0]["caseId"], "modelId": "001",
    }, protocol_document=protocol, reviewer="local")
    assert result["drafts"][0]["review"]["status"] == "confirmed"


def test_cloud_review_uses_authenticated_user_id_and_keeps_private_drafts_separate(tmp_path):
    hub = Hub(tmp_path)
    try:
        hub.add_user("reviewer", "synthetic-test-password")
        protocol = _bound_document("mqtt")
        hub.content.put(0, "protocol-catalog", protocol)
        reference = protocol["catalog"]["published"][0]
        selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
        generated = hub.content.generated_case_draft_api(1, "generate", {"revision": 0, "reference": selected, "modelId": "001"})
        draft = generated["drafts"][0]
        draft.update(expectedResponse={"value": 1}, expectedStatus="OK")
        saved = hub.content.generated_case_draft_api(1, "save", {"revision": 1, "draft": draft})
        result = hub.content.generated_case_draft_api(1, "review", {
            "revision": 2, "caseId": saved["drafts"][0]["caseId"], "modelId": "001", "reviewer": "forged",
        })
        assert result["drafts"][0]["review"]["reviewer"] == "user:1"
        assert hub.content.generated_case_draft_api(2, "list", {})["drafts"] == []
    finally:
        hub.db.close()
