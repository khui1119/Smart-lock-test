from copy import deepcopy

import pytest

from automation.device_profiles import load_device_profile_catalog
from automation.generated_case_draft_service import empty_document as empty_cases, operate as case_operation
from automation.protocol_catalog_service import empty_document, operate


@pytest.fixture
def profiles():
    return {profile.model_id: profile for profile in load_device_profile_catalog(strict=True).list_published()}


def operations(profiles, transport, model="001"):
    document = empty_document()
    updated, result = operate(document, "operations", {"modelId": model, "transport": transport},
                              model_ids=set(profiles), profiles=profiles)
    assert updated == document
    return result


@pytest.mark.parametrize("model", ["001", "002"])
def test_mqtt_configuration_write_expands_known_readback_without_changing_protocol(profiles, model):
    payload = operations(profiles, "mqtt", model)
    flow = payload["caseFlows"]["setConfig.unlock"]
    assert flow["pendingFields"] == []
    assert [step["operationId"] for step in flow["steps"]] == ["setConfig.unlock", "getConfig.doorInfo"]
    assert flow["steps"][0]["request"]["data"] == {"doorInfo": {"unlock": 1}}
    assert flow["steps"][1]["request"]["data"] == "doorInfo"
    assert flow["steps"][1]["expectedResponse"]["data"] == {"doorInfo": {"unlock": 1}}
    assert flow["steps"][1]["role"] == "readback"
    original = deepcopy(payload["features"])
    flow["steps"][0]["request"]["data"]["doorInfo"]["unlock"] = 0
    flow["steps"][1]["expectedResponse"]["data"]["doorInfo"]["unlock"] = 0
    assert payload["features"] == original
    assert "getConfig.sysInfo" not in payload["caseFlows"]


def test_grouped_configuration_readback_retains_all_expected_values(profiles):
    flow = operations(profiles, "mqtt")["caseFlows"]["setConfig.multiSwitch"]
    assert len(flow["steps"]) == 2
    assert flow["steps"][1]["expectedResponse"]["data"] == flow["steps"][0]["request"]["data"]


@pytest.mark.parametrize("model", ["001", "002"])
def test_ble_configuration_write_has_actual_query_and_expected_bytes(profiles, model):
    flow = operations(profiles, "ble", model)["caseFlows"]["config.autoUnlockOn"]
    assert [step["operationId"] for step in flow["steps"]] == ["config.autoUnlockOn", "config.queryAutoUnlock"]
    assert flow["steps"][1]["request"] == {"commandHex": "0x07", "dataHex": "0300"}
    assert flow["steps"][1]["expectedResponse"] == {"commandHex": "0x07", "statusHex": "0x00", "dataHex": "030101"}
    assert flow["pendingFields"] == []


def test_case_only_parameter_edits_save_and_simulate_without_catalog_mutation(profiles):
    protocol = empty_document()
    before = deepcopy(protocol)
    payload = operations(profiles, "mqtt")
    flow = deepcopy(payload["caseFlows"]["setConfig.unlock"])
    steps = []
    for descriptor in flow["steps"]:
        feature = next(feature for feature in payload["features"] if feature["id"] in descriptor["requiredCapabilities"]
                       and any(row["id"] == descriptor["operationId"] for row in feature["definition"]["operationVariants"]))
        row = next(row for row in feature["definition"]["operationVariants"] if row["id"] == descriptor["operationId"])
        snapshot = {"request": row["request"], "expectedResponse": row["expectedResponse"],
                    "requestTopic": row.get("requestTopic") or "", "responseTopic": row.get("responseTopic") or ""}
        steps.append({**descriptor, "expectedStatus": descriptor["expectedResponse"]["code"],
                      "protocolLink": {"featureId": feature["id"], "operationId": row["id"], "source": feature["source"],
                                       "revisionId": "builtin", "protocolSnapshot": deepcopy(snapshot)}})
    steps[0]["request"]["data"]["doorInfo"]["unlock"] = 0
    steps[1]["expectedResponse"]["data"]["doorInfo"]["unlock"] = 0
    draft = {"caseId": "linked.mqtt.001.edit-test", "sourceCaseId": "setConfig.unlock", "modelId": "001",
             "title": "用例参数独立修改", "transport": "mqtt", "adapterId": "overseas-lock-mqtt", "protocolVersion": "legacy",
             "protocolRevisionId": "builtin", "sourceReference": "builtin", "caseType": "workflow", "workflowSteps": steps,
             "status": "draft", "executable": False, "failurePolicy": "stop", "timeoutPolicy": "fail"}
    cases, _ = case_operation(empty_cases(), "save", {"revision": 0, "draft": draft}, protocol_document=protocol, profiles=profiles)
    assert cases["drafts"][0]["sourceCaseId"] == "setConfig.unlock"
    cases, _ = case_operation(cases, "review", {"revision": 1, "modelId": "001", "caseId": draft["caseId"]},
                              protocol_document=protocol, profiles=profiles, reviewer="offline-test")
    variables = {"uuid": "TEST01", "serialNo": "12345"}
    replies = [{"cmd": "setConfig", "code": "000000", **variables},
               {"cmd": "getConfig", "code": "000000", "data": {"doorInfo": {"unlock": 0}}, **variables}]
    _, result = case_operation(cases, "simulate", {"caseId": draft["caseId"], "modelId": "001", "mockReply": replies,
                                                    "mockVariables": variables}, protocol_document=protocol, profiles=profiles)
    assert result["passed"] and result["sent"] is False
    replies[1]["data"]["doorInfo"]["unlock"] = 1
    _, result = case_operation(cases, "simulate", {"caseId": draft["caseId"], "modelId": "001", "mockReply": replies,
                                                    "mockVariables": variables}, protocol_document=protocol, profiles=profiles)
    assert result["status"] == "failed"
    assert protocol == before
