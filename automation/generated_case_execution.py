"""Offline-only simulation for reviewed, generated MQTT read cases."""

from __future__ import annotations

from typing import Any
from automation.case_result_codes import matches_code


_READ_ONLY_COMMANDS = {"getConfig", "getPermission"}
_FORBIDDEN_COMMANDS = {"control", "clearPermission", "upgradeFirmware"}


def _blocked(reason: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    return {"sent": False, "simulated": True, "status": "blocked", "passed": False,
            "reason": reason, **snapshot}


def _code(value: Any) -> Any:
    if not isinstance(value, dict):
        return None
    if "code" in value:
        return value["code"]
    payload = value.get("payload")
    return payload.get("code") if isinstance(payload, dict) else None


def _expected_code(step: dict[str, Any]) -> Any:
    if "expectedCode" in step:
        return step["expectedCode"]
    response = step.get("expectedResponse")
    return response.get("code") if isinstance(response, dict) else None


def _mock_step_reply(mock_reply: Any, index: int, label: str) -> Any:
    if isinstance(mock_reply, list):
        return mock_reply[index] if index < len(mock_reply) else None
    if isinstance(mock_reply, dict):
        steps = mock_reply.get("steps")
        if isinstance(steps, list):
            return steps[index] if index < len(steps) else None
        return mock_reply.get(str(index + 1), mock_reply.get(label))
    return None


def simulate_generated_case(
    protocol_document: dict[str, Any],
    draft_document: dict[str, Any],
    *,
    model_id: str,
    case_id: str,
    mock_reply: Any,
    runtime_context: dict | None = None,
) -> dict[str, Any]:
    """Compare explicit expected codes with mock replies; never contacts devices."""
    snapshot = {"modelId": model_id, "caseId": case_id}
    if not model_id:
        return _blocked("旧用例草稿待分配型号，不能模拟执行", snapshot)
    if not isinstance(protocol_document, dict) or not isinstance(draft_document, dict):
        return _blocked("协议目录或用例草稿目录无效", snapshot)

    revision = protocol_document.get("revision")
    snapshot["protocolCatalogRevision"] = revision
    if type(revision) is not int or revision < 0:
        return _blocked("协议目录修订号无效", snapshot)
    drafts = draft_document.get("drafts")
    if not isinstance(drafts, list):
        return _blocked("用例草稿目录无效", snapshot)
    draft = next((item for item in drafts if isinstance(item, dict)
                  and item.get("caseId") == case_id and item.get("modelId", "") == model_id), None)
    if draft is None:
        return _blocked("找不到指定用例草稿", snapshot)
    from automation.catalog_recycle import is_deleted
    if is_deleted(protocol_document, model_id, "case", draft.get("transport"), case_id):
        return _blocked("型号或用例已移入回收站", snapshot)
    snapshot.update({"draftRevision": draft_document.get("revision"),
                     "protocolVersion": draft.get("protocolVersion"),
                     "protocolRevisionId": draft.get("protocolRevisionId")})
    review = draft.get("review")
    if not isinstance(review, dict) or review.get("status") != "confirmed":
        return _blocked("用例尚未审核确认", snapshot)

    transport = draft.get("transport")
    if transport != "mqtt":
        return _blocked("首版仅允许 MQTT 只读用例模拟", snapshot)
    catalog = protocol_document.get("catalog")
    if not isinstance(catalog, dict):
        return _blocked("协议目录缺少 catalog", snapshot)
    published = catalog.get("published")
    bindings = catalog.get("bindings")
    if not isinstance(published, list) or not isinstance(bindings, list):
        return _blocked("协议目录发布版本或绑定列表无效", snapshot)
    protocol = next((item for item in published if isinstance(item, dict)
                     and item.get("transport") == transport
                     and item.get("adapterId") == draft.get("adapterId")
                     and item.get("version") == draft.get("protocolVersion")
                     and item.get("revisionId") == draft.get("protocolRevisionId")), None)
    if protocol is None:
        return _blocked("草稿关联的已发布协议修订不存在或已变更", snapshot)
    binding = next((item for item in bindings if isinstance(item, dict)
                    and item.get("modelId") == model_id
                    and isinstance(item.get("reference"), dict)
                    and item["reference"].get("transport") == transport), None)
    if binding is None:
        return _blocked("型号没有对应的协议绑定", snapshot)
    reference = binding["reference"]
    if (reference.get("kind", "published") != "published"
            or reference.get("adapterId") != draft.get("adapterId")
            or reference.get("version") != draft.get("protocolVersion")):
        return _blocked("型号绑定与用例草稿的协议版本不匹配", snapshot)
    snapshot["binding"] = {"transport": transport, "adapterId": reference.get("adapterId"),
                           "version": reference.get("version")}
    supported_features = binding.get("supportedFeatures")
    if not isinstance(supported_features, dict):
        return _blocked("型号功能支持状态无效", snapshot)
    if draft.get('direction') == 'event':
        from automation.generated_case_draft_service import _validate_review
        from automation.imported_mqtt_events import event_verdict
        try:
            _validate_review(draft, protocol_document)
            if supported_features.get(draft.get('featureId')) == 'unsupported':
                return _blocked('型号不支持此上报功能', snapshot)
            verdict = event_verdict(draft, mock_reply.get('payload', mock_reply) if isinstance(mock_reply, dict) else mock_reply)
        except ValueError as exc:
            return _blocked(str(exc), snapshot)
        return {'sent': False, 'simulated': True, 'status': 'passed' if verdict['passed'] else 'failed',
                'passed': verdict['passed'], 'reason': verdict['message'], 'comparisons': [verdict], **snapshot}

    if draft.get("caseType") == "single":
        steps = [draft]
    elif draft.get("caseType") == "workflow" and isinstance(draft.get("workflowSteps"), list):
        steps = draft["workflowSteps"]
        if (not steps or any(not isinstance(step, dict) or step.get("phase") not in {"main", "cleanup"}
                             for step in steps)
                or not any(step["phase"] == "main" for step in steps)):
            return _blocked("工作流主步骤无效", snapshot)
    else:
        return _blocked("用例类型无效", snapshot)

    comparisons = []
    for index, step in enumerate(steps):
        from automation.case_runtime_fields import resolve_runtime_request
        try:
            request = resolve_runtime_request(step.get('request'), runtime_context)
        except ValueError as exc:
            return _blocked(str(exc), snapshot)
        command = request.get("cmd") if isinstance(request, dict) else None
        if not command and step.get('responseContract'):
            command = step.get('featureId')
        if command in _FORBIDDEN_COMMANDS:
            return _blocked(f"危险指令 {command} 禁止执行或模拟", snapshot)
        if command not in _READ_ONLY_COMMANDS:
            return _blocked("只允许 getConfig 或 getPermission 只读指令", snapshot)
        if supported_features.get(command) != "supported":
            return _blocked(f"绑定未将功能 {command} 标记为支持", snapshot)
        expectation_status = step.get("expectedStatus")
        if (expectation_status is None or (isinstance(expectation_status, str)
                and expectation_status.strip().casefold() in {"", "unknown", "null"})):
            return _blocked("用例预期状态为 unknown 或缺失", snapshot)
        expected = _expected_code(step)
        if expected is None or (isinstance(expected, str) and expected.strip().casefold() in {"", "unknown", "null"}):
            return _blocked("用例缺少明确的预期 code", snapshot)
        reply = mock_reply if draft.get("caseType") == "single" else _mock_step_reply(
            mock_reply, index, str(step.get("label") or ""))
        actual = _code(reply)
        if actual is None:
            return _blocked("mock reply 缺少 code", snapshot)
        comparisons.append({"step": index + 1, "command": command,
                            "expectedCode": expected, "actualCode": actual,
                            "passed": matches_code(expected, actual, step.get("generation", {}).get("expectedCodeMatch"))})
        if step.get('responseContract'):
            from automation.case_response_contract import compare_response
            payload = reply.get('payload', reply) if isinstance(reply, dict) else reply
            verdict = compare_response(step, payload, request)
            comparisons[-1].update(passed=verdict['passed'], message=verdict['message'])

    return {"sent": False, "simulated": True,
            "status": "passed" if all(item["passed"] for item in comparisons) else "failed",
            "passed": all(item["passed"] for item in comparisons),
            "reason": ("；".join(item['message'] for item in comparisons if not item['passed'] and item.get('message'))
                       or ("mock reply 与预期 Code 和字段规则一致" if all(item["passed"] for item in comparisons)
                           else "mock reply code 与明确预期不一致")),
            "comparisons": comparisons, **snapshot}
