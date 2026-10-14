"""Contract checks for the real manual UI payload and existing review APIs."""
import json
from pathlib import Path
import subprocess

import pytest

from automation.device_profiles import load_device_profile_catalog
from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import empty_document, operate
from automation.protocol_case_generator import generate_case_drafts


ROOT = Path(__file__).resolve().parents[1]


def manual_input(transport, confirmed=True):
    request = {"cmd": "getConfig", "data": "doorInfo"} if transport == "mqtt" else {"commandHex": "0x07", "dataHex": "0300"}
    reply = {"cmd": "getConfig", "code": "000000", "data": {"doorInfo": {"unlock": 1}}} if transport == "mqtt" else {
        "commandHex": "0x07", "statusHex": "0x00", "dataHex": "030101"}
    return {"modelId": "001", "transport": transport, "displayName": "手工测试协议", "version": "1.0",
            "adapterId": f"manual.test.{transport}", "confirmed": confirmed,
            "topics": {"commandRequest": "qa/{uuid}/cmd", "commandResponse": "qa/reply",
                       "eventRequest": {"status": "not_applicable", "value": ""},
                       "eventResponse": {"status": "not_applicable", "value": ""}},
            "functions": [{"id": "manual.read", "label": "手动查询配置", "request": request,
                           "expectedResponse": reply, "resultCodeMeaning": "测试声明的成功结果"}]}


def build_payload(value):
    script = """
import fs from 'node:fs';
import { buildManualProtocolDraft } from './web/manual-protocol-draft.mjs';
const value = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(buildManualProtocolDraft(value)));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT,
                            input=json.dumps(value), text=True, encoding="utf-8", capture_output=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def catalog_operation(document, action, body, **options):
    return operate(document, action, {**body, "revision": document["revision"]}, **options)


@pytest.mark.parametrize("transport", ["mqtt", "ble"])
def test_manual_values_publish_and_resolve_to_named_operations_and_case_drafts(transport):
    profiles = {profile.model_id: profile for profile in load_device_profile_catalog(strict=True).list_published()}
    data = manual_input(transport)
    payload = build_payload(data)
    document, imported = catalog_operation(empty_document(), "import", payload, model_ids=set(profiles))
    assert document["catalog"]["drafts"][0]["sourceReference"] == "手工创建"
    document, validation = catalog_operation(document, "validate", {"draftId": imported["draftId"]})
    assert validation["issues"] == []
    document, reviewed = catalog_operation(document, "confirm", {"draftId": imported["draftId"], "confirmed": True})
    document, published = catalog_operation(document, "publish", {"draftId": imported["draftId"],
                                  "confirmationId": reviewed["confirmationId"]}, model_ids=set(profiles))
    features = document["catalog"]["published"][0]["metadata"]["features"]
    document, _ = catalog_operation(document, "bind", {"modelId": "001", "reference": published["reference"],
                          "supportedFeatures": {item["id"]: "supported" for item in features}}, model_ids=set(profiles))
    _, operations = catalog_operation(document, "operations", {"modelId": "001", "transport": transport},
                            model_ids=set(profiles), profiles=profiles)
    assert operations["features"][0]["label"] == "手动查询配置"
    operation = operations["features"][0]["definition"]["operationVariants"][0]
    assert operation["request"] == data["functions"][0]["request"]
    assert operation["expectedResponse"] == data["functions"][0]["expectedResponse"]
    drafts = generate_case_drafts(document["catalog"]["published"][0])
    assert len(drafts) == 1
    assert drafts[0]["expectedStatus"] == ("000000" if transport == "mqtt" else "0x00")
    assert drafts[0]["executable"] is False
    _, edit_result = catalog_operation(document, "save-feature-draft", {
        "modelId": "001", "transport": transport, "featureId": features[0]["id"],
        "source": operations["features"][0]["source"],
        "definition": {**operations["features"][0]["definition"], "featureLabel": "修改后的手动功能"},
    }, model_ids=set(profiles), profiles=profiles)
    assert edit_result["draftId"]


@pytest.mark.parametrize("transport", ["mqtt", "ble"])
def test_manual_unconfirmed_or_missing_values_stay_drafts(transport):
    data = manual_input(transport, confirmed=False)
    for missing_reply in (False, True):
        if missing_reply:
            data["functions"][0]["expectedResponse"] = None
            data["confirmed"] = True
        document, imported = catalog_operation(empty_document(), "import", build_payload(data), model_ids={"001"})
        _, result = catalog_operation(document, "validate", {"draftId": imported["draftId"]})
        assert result["issues"]
        with pytest.raises(CatalogError, match="未通过验证"):
            catalog_operation(document, "confirm", {"draftId": imported["draftId"], "confirmed": True})
