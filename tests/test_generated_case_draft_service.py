import pytest

from automation.generated_case_draft_service import empty_document, local_api, operate
from automation.protocol_catalog import CatalogError
from test_protocol_binding_gates import _bound_document


def test_generate_edit_and_delete_drafts_without_making_them_executable():
    protocol = _bound_document("mqtt")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    document, generated = operate(empty_document(), "generate", {"revision": 0, "reference": selected}, protocol_document=protocol)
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
    document, repeated = operate(document, "generate", {"revision": 2, "reference": selected}, protocol_document=protocol)
    assert repeated["generatedCount"] == 0
    assert repeated["drafts"][0]["title"] == "读取配置 · 参数 1"
    document, deleted = operate(document, "delete", {"revision": 3, "caseId": draft["caseId"]})
    assert deleted["drafts"] == []


def test_local_generated_drafts_persist_separately_from_protocol_catalog(tmp_path):
    path = tmp_path / "drafts.json"
    protocol = _bound_document("ble")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    generated = local_api("generate", {"revision": 0, "reference": selected}, path=path, protocol_document=protocol)
    assert generated["revision"] == 1
    assert local_api("list", path=path)["drafts"] == generated["drafts"]
