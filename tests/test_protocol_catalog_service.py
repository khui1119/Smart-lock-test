import pytest

from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import local_api


def test_local_protocol_catalog_persists_review_and_rejects_stale_edit(tmp_path):
    path = tmp_path / "protocol_catalog.json"
    assert local_api("list", path=path)["revision"] == 0
    fields = {"adapterId": "sample", "transport": "mqtt", "displayName": "Sample", "version": "1",
              "requestSchema": {"type": "object", "required": ["cmd"]}, "responseSchema": {"type": "object"}}
    evidence = {key: {"status": "confirmed", "source": "sample.md section 1"} for key in fields}
    imported = local_api("import", {"revision": 0, "sourceReference": "sample.md", "fields": fields,
                                    "fieldEvidence": evidence, "examples": [{"request": {"cmd": "read"}, "expectedResponse": {}}]}, path=path)
    draft_id = imported["draftId"]
    assert imported["revision"] == 1
    with pytest.raises(CatalogError, match="其他页面修改"):
        local_api("edit", {"revision": 0, "draftId": draft_id, "fields": fields, "fieldEvidence": evidence}, path=path)
    assert local_api("validate", {"draftId": draft_id}, path=path)["issues"] == []
    confirmed = local_api("confirm", {"revision": 1, "draftId": draft_id, "confirmed": True}, path=path)
    published = local_api("publish", {"revision": 2, "draftId": draft_id,
                                       "confirmationId": confirmed["confirmationId"]}, path=path)
    assert published["catalog"]["published"][0]["version"] == "1"
    assert not published["catalog"]["bindings"]
    assert local_api("list", path=path)["revision"] == 3
