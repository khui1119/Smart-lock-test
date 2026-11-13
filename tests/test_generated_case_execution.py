from automation.generated_case_execution import simulate_generated_case


def _documents(*, command="getConfig", expected_code="000000", review=True,
               bound_command="getConfig", protocol_revision_id="rev-2", case_type="single"):
    request = {"cmd": command, "data": "sysInfo"}
    if case_type == "single":
        draft = {
            "caseId": "case.read", "modelId": "001", "caseType": "single", "transport": "mqtt",
            "adapterId": "sample", "protocolVersion": "2",
            "protocolRevisionId": "rev-2", "request": request,
            "expectedStatus": "OK", "expectedCode": expected_code,
        }
    else:
        draft = {
            "caseId": "case.read", "modelId": "001", "caseType": "workflow", "transport": "mqtt",
            "adapterId": "sample", "protocolVersion": "2",
            "protocolRevisionId": "rev-2", "failurePolicy": "stop",
            "timeoutPolicy": {"seconds": 2},
            "workflowSteps": [
                {"phase": "main", "label": "read one", "request": request,
                 "expectedResponse": {"code": expected_code}, "expectedStatus": "OK"},
                {"phase": "main", "label": "read two", "request": {"cmd": "getPermission"},
                 "expectedCode": "000001", "expectedStatus": "OK"},
                {"phase": "cleanup", "label": "cleanup read", "request": {"cmd": "getConfig"},
                 "expectedCode": "000000", "expectedStatus": "OK"},
            ],
        }
    if review:
        draft["review"] = {"status": "confirmed", "reviewer": "reviewer", "reviewedAt": "now"}
    protocol = {
        "revision": 4,
        "catalog": {
            "published": [{"adapterId": "sample", "transport": "mqtt", "version": "2",
                            "revisionId": protocol_revision_id}],
            "bindings": [{"modelId": "001", "reference": {"adapterId": "sample",
                            "transport": "mqtt", "version": "2", "kind": "published"},
                           "supportedFeatures": {bound_command: "supported", "getPermission": "supported"}}],
        },
    }
    return protocol, {"revision": 3, "drafts": [draft]}


def _simulate(protocol, drafts, reply):
    return simulate_generated_case(protocol, drafts, model_id="001", case_id="case.read", mock_reply=reply)


def test_compares_explicit_expected_code_without_sending():
    protocol, drafts = _documents()

    result = _simulate(protocol, drafts, {"code": "000000"})

    assert result["status"] == "passed" and result["passed"] is True
    assert result["sent"] is False and result["simulated"] is True
    assert result["comparisons"] == [{"step": 1, "command": "getConfig", "expectedCode": "000000",
                                       "actualCode": "000000", "passed": True}]
    assert result["protocolCatalogRevision"] == 4
    assert result["protocolRevisionId"] == "rev-2"


def test_mismatch_returns_failed_and_unreviewed_case_is_blocked():
    protocol, drafts = _documents()
    result = _simulate(protocol, drafts, {"code": "000001"})
    assert result["status"] == "failed" and result["sent"] is False

    protocol, drafts = _documents(review=False)
    assert _simulate(protocol, drafts, {"code": "000000"})["status"] == "blocked"


def test_requires_exact_published_revision_binding_and_supported_feature():
    protocol, drafts = _documents()
    protocol["catalog"]["published"][0]["revisionId"] = "new-revision"
    assert "已发布协议修订" in _simulate(protocol, drafts, {"code": "000000"})["reason"]

    protocol, drafts = _documents()
    protocol["catalog"]["bindings"][0]["reference"]["version"] = "3"
    assert "不匹配" in _simulate(protocol, drafts, {"code": "000000"})["reason"]

    protocol, drafts = _documents()
    protocol["catalog"]["bindings"][0]["supportedFeatures"]["getConfig"] = "unknown"
    assert "未将功能" in _simulate(protocol, drafts, {"code": "000000"})["reason"]


def test_blocks_mutations_unsupported_commands_and_unknown_expectations():
    for command in ("control", "clearPermission", "upgradeFirmware", "insertPermission"):
        protocol, drafts = _documents(command=command)
        assert _simulate(protocol, drafts, {"code": "000000"})["status"] == "blocked"

    protocol, drafts = _documents(expected_code="unknown")
    assert "明确的预期 code" in _simulate(protocol, drafts, {"code": "000000"})["reason"]


def test_workflow_compares_main_steps_independently_and_never_runs_cleanup():
    protocol, drafts = _documents(case_type="workflow")

    result = _simulate(protocol, drafts, {"steps": [{"code": "000000"}, {"code": "000001"}, {"code": "000000"}]})

    assert result["status"] == "passed"
    assert [item["command"] for item in result["comparisons"]] == ["getConfig", "getPermission", "getConfig"]


def test_declared_error_range_compares_values_without_sending():
    protocol, drafts = _documents(expected_code='200000-299999')
    drafts['drafts'][0]['generation'] = {'expectedCodeMatch': 'range'}
    for value in ('200000', '200123', '299999'):
        assert _simulate(protocol, drafts, {'code': value})['status'] == 'passed'
    for value in ('000000', '100000', '300000', '200123extra', None):
        assert _simulate(protocol, drafts, {'code': value})['status'] != 'passed'
    drafts['drafts'][0]['generation'] = {}
    assert _simulate(protocol, drafts, {'code': '200123'})['status'] == 'failed'
