import json
from dataclasses import replace

import pytest

from automation.protocol_catalog import PublishedProtocol
from automation.protocol_case_generator import CaseGenerationError, generate_case_drafts


def _published(examples):
    metadata = {
        "adapterId": "vendor.lock",
        "transport": "mqtt",
        "displayName": "Vendor Lock",
        "version": "2",
        "requestSchema": {"type": "object"},
        "responseSchema": {"type": "object"},
    }
    evidence = {
        key: {"status": "confirmed", "source": f"Spec §{index}"}
        for index, key in enumerate(metadata, 1)
    }
    return PublishedProtocol(
        metadata["adapterId"], metadata["transport"], metadata["version"], "rev-abc",
        "protocol-spec.md#v2", json.dumps(metadata), json.dumps(examples), json.dumps(evidence),
    )


def test_each_explicit_example_gets_an_independent_countable_parameter_draft():
    source = _published([
        {"request": {"cmd": "read", "data": {"slot": 1}}, "expectedResponse": {"value": "A"}, "expectedStatus": "OK"},
        {"request": {"cmd": "read", "data": {"slot": 2}}, "expectedResponse": {"value": "B"}, "expectedStatus": "OK"},
    ])

    drafts = generate_case_drafts(source)

    assert len(drafts) == 2
    assert [item["variant"]["index"] for item in drafts] == [1, 2]
    assert all(item["variant"]["kind"] == "explicit-example" for item in drafts)
    assert all(item["status"] == "draft" and item["executable"] is False for item in drafts)
    assert all((item["transport"], item["adapterId"], item["protocolVersion"], item["protocolRevisionId"])
               == ("mqtt", "vendor.lock", "2", "rev-abc") for item in drafts)
    json.dumps(drafts, allow_nan=False)

    drafts[0]["request"]["data"]["slot"] = 99
    assert drafts[1]["request"]["data"]["slot"] == 2


def test_document_command_without_explicit_reply_becomes_unknown_candidate():
    source = _published([{"request": {"cmd": "getConfig"}, "expectedResponse": {"code": "000000"}}])
    metadata = source.metadata
    metadata["testCandidates"] = [
        {"command": "getConfig", "title": "查询配置", "source": "spec.md 行 10"},
        {"command": "control", "title": "远程控制", "source": "spec.md 行 30"},
    ]
    source = replace(source, metadata_json=json.dumps(metadata))
    drafts = generate_case_drafts(source)
    assert len(drafts) == 2
    candidate = drafts[1]
    assert candidate["request"] == {"cmd": "control"}
    assert candidate["expectedStatus"] == "unknown"
    assert candidate["dangerous"] is True
    assert candidate["executable"] is False
    assert candidate["evidenceSource"] == "spec.md 行 30"


def test_missing_expectation_is_unknown_and_workflow_order_and_policies_are_preserved():
    source = _published([
        {"request": {"op": "probe"}},
        {
            "title": "write then restore",
            "workflowSteps": [
                {"phase": "main", "label": "write", "request": {"op": "write"}, "expectedResponse": {"accepted": True}},
                {"phase": "cleanup", "label": "restore", "request": {"op": "restore"}},
            ],
            "failurePolicy": "stop-main-run-cleanup",
            "timeoutPolicy": {"seconds": 4, "onTimeout": "unknown"},
        },
    ])

    single, flow = generate_case_drafts(source)

    assert single["expectedResponse"] is None
    assert single["expectedStatus"] == "unknown"
    assert single["passOnReceipt"] is False
    assert flow["caseType"] == "workflow"
    assert [(step["order"], step["phase"], step["label"]) for step in flow["workflowSteps"]] == [
        (1, "main", "write"), (2, "cleanup", "restore"),
    ]
    assert flow["workflowSteps"][0]["expectedStatus"] == "unknown"
    assert flow["workflowSteps"][1]["expectedStatus"] == "unknown"
    assert flow["failurePolicy"] == "stop-main-run-cleanup"
    assert flow["timeoutPolicy"] == {"seconds": 4, "onTimeout": "unknown"}


def test_unconfirmed_protocol_and_out_of_order_workflow_are_rejected():
    source = _published([{
        "workflowSteps": [
            {"phase": "cleanup", "request": {"op": "cleanup"}},
            {"phase": "main", "request": {"op": "run"}},
        ],
        "failurePolicy": "stop",
        "timeoutPolicy": "unknown",
    }])
    evidence = {key: {"status": "unknown", "source": "Spec"} for key in source.to_dict()["fieldEvidence"]}
    source = replace(source, evidence_json=json.dumps(evidence))
    with pytest.raises(CaseGenerationError, match="已确认来源证据"):
        generate_case_drafts(source)

    confirmed = _published(source.to_dict()["examples"])
    with pytest.raises(CaseGenerationError, match="cleanup 步骤之前"):
        generate_case_drafts(confirmed)

    missing_policy = _published([{"workflowSteps": [{"phase": "main", "request": {"op": "run"}}]}])
    with pytest.raises(CaseGenerationError, match="failurePolicy 和 timeoutPolicy"):
        generate_case_drafts(missing_policy)
