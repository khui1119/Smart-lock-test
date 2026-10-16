"""Generate review-only case drafts from published protocol examples."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from automation.protocol_catalog import PublishedProtocol


class CaseGenerationError(ValueError):
    pass


def _json_copy(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise CaseGenerationError("协议定义必须是有限且 JSON 可序列化的数据") from exc


def _published_data(source: PublishedProtocol | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, PublishedProtocol):
        value = source.to_dict()
    elif isinstance(source, dict):
        value = _json_copy(source)
    else:
        raise CaseGenerationError("输入必须是已发布协议或其字典快照")
    metadata = value.get("metadata")
    evidence = value.get("fieldEvidence")
    identity = (value.get("adapterId"), value.get("transport"), value.get("version"))
    text_identity = (*identity, value.get("revisionId"), value.get("sourceReference"))
    if not isinstance(metadata, dict) or any(not isinstance(item, str) or not item.strip() for item in text_identity):
        raise CaseGenerationError("缺少已发布协议的修订号、来源或元数据")
    if (metadata.get("adapterId"), metadata.get("transport"), metadata.get("version")) != identity:
        raise CaseGenerationError("协议元数据与已发布版本标识不一致")
    if not isinstance(evidence, dict):
        raise CaseGenerationError("协议版本缺少字段证据")
    required_fields = ("adapterId", "transport", "displayName", "version", "requestSchema", "responseSchema")
    for field in required_fields:
        item = evidence.get(field)
        if not isinstance(item, dict) or item.get("status") != "confirmed" or not str(item.get("source") or "").strip():
            raise CaseGenerationError(f"协议字段 {field} 缺少已确认来源证据")
    examples = value.get("examples")
    if not isinstance(examples, list) or not examples:
        raise CaseGenerationError("已发布协议必须包含至少一个显式示例")
    return value


def _expected(example: dict[str, Any]) -> tuple[Any, Any, bool]:
    has_response = "expectedResponse" in example
    response = _json_copy(example["expectedResponse"]) if has_response else None
    # Preserve only a status explicitly declared with the example. A response
    # object is not enough to infer any transport's success code.
    status = _json_copy(example["expectedStatus"]) if example.get("expectedStatus") not in (None, "") else "unknown"
    return response, status, has_response


def _draft_id(protocol: dict[str, Any], index: int, suffix: str = "example") -> str:
    identity = "|".join(str(protocol[key]) for key in ("transport", "adapterId", "version", "revisionId"))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"draft.case.{digest}.{suffix}.{index:03d}"


def _step(step: Any, index: int) -> dict[str, Any]:
    if not isinstance(step, dict) or "request" not in step:
        raise CaseGenerationError(f"工作流步骤 {index} 必须显式提供 request")
    phase = step.get("phase")
    if not isinstance(phase, str) or phase not in {"main", "cleanup"}:
        raise CaseGenerationError(f"工作流步骤 {index} 的 phase 必须是 main 或 cleanup")
    response, status, has_response = _expected(step)
    result = {
        "order": index,
        "phase": phase,
        "label": str(step.get("label") or f"步骤 {index}"),
        "request": _json_copy(step["request"]),
        "expectedResponse": response,
        "expectedStatus": status if has_response else "unknown",
        "passOnReceipt": False,
    }
    return result


def _workflow(example: dict[str, Any], protocol: dict[str, Any], index: int) -> dict[str, Any]:
    steps = example.get("workflowSteps")
    if not isinstance(steps, list) or not steps:
        raise CaseGenerationError(f"示例 {index} 的 workflowSteps 必须是非空数组")
    main_count = sum(isinstance(step, dict) and step.get("phase") == "main" for step in steps)
    if not main_count:
        raise CaseGenerationError(f"示例 {index} 工作流至少需要一个 main 步骤")
    seen_cleanup = False
    normalized = []
    for step_index, raw_step in enumerate(steps, 1):
        step = _step(raw_step, step_index)
        if step["phase"] == "cleanup":
            seen_cleanup = True
        elif seen_cleanup:
            raise CaseGenerationError("工作流 main 步骤必须排在 cleanup 步骤之前")
        normalized.append(step)
    failure_policy = example.get("failurePolicy")
    timeout_policy = example.get("timeoutPolicy")
    if failure_policy in (None, "", {}) or timeout_policy in (None, "", {}):
        raise CaseGenerationError(f"示例 {index} 工作流必须显式提供 failurePolicy 和 timeoutPolicy")
    return {
        "caseId": _draft_id(protocol, index, "workflow"),
        "title": str(example.get("title") or f"{protocol['metadata'].get('displayName', protocol['adapterId'])} 工作流草稿 {index}"),
        "caseType": "workflow",
        "status": "draft",
        "executable": False,
        "transport": protocol["transport"],
        "adapterId": protocol["adapterId"],
        "protocolVersion": protocol["version"],
        "protocolRevisionId": protocol["revisionId"],
        "sourceReference": protocol["sourceReference"],
        "workflowSteps": normalized,
        "failurePolicy": _json_copy(failure_policy),
        "timeoutPolicy": _json_copy(timeout_policy),
    }


def generate_case_drafts(source: PublishedProtocol | dict[str, Any]) -> list[dict[str, Any]]:
    """Create one non-executable case draft per declared example, without inference."""
    protocol = _published_data(source)
    drafts = []
    for index, example in enumerate(protocol["examples"], 1):
        if not isinstance(example, dict) or "request" not in example and "workflowSteps" not in example:
            raise CaseGenerationError(f"示例 {index} 必须显式提供 request 或 workflowSteps")
        if "workflowSteps" in example:
            drafts.append(_workflow(example, protocol, index))
            continue
        response, status, has_response = _expected(example)
        request = _json_copy(example["request"])
        drafts.append({
            "caseId": _draft_id(protocol, index),
            "title": str(example.get("title") or f"{protocol['metadata'].get('displayName', protocol['adapterId'])} 示例草稿 {index}"),
            "caseType": "single",
            "status": "draft",
            "executable": False,
            "transport": protocol["transport"],
            "adapterId": protocol["adapterId"],
            "protocolVersion": protocol["version"],
            "protocolRevisionId": protocol["revisionId"],
            "sourceReference": protocol["sourceReference"],
            "variant": {"kind": "explicit-example", "index": index, "parameters": _json_copy(request)},
            "request": request,
            "expectedResponse": response,
            "expectedStatus": status if has_response else "unknown",
            "passOnReceipt": False,
            **{key: _json_copy(example[key]) for key in ("featureId", "requestTopic", "responseTopic") if key in example},
        })
    covered = {item.get("featureId") or item.get("request", {}).get("cmd") for item in protocol["examples"]
               if isinstance(item, dict) and isinstance(item.get("request"), dict)}
    for index, candidate in enumerate(protocol["metadata"].get("testCandidates", []), 1):
        if protocol["metadata"].get("mqttDetails", {}).get("topicMode") == "per_operation":
            continue
        if not isinstance(candidate, dict):
            continue
        command = candidate.get("command")
        if not isinstance(command, str) or not command or command in covered:
            continue
        drafts.append({
            "caseId": _draft_id(protocol, index, "candidate"),
            "title": str(candidate.get("title") or command),
            "caseType": "single", "status": "draft", "executable": False,
            "transport": protocol["transport"], "adapterId": protocol["adapterId"],
            "protocolVersion": protocol["version"], "protocolRevisionId": protocol["revisionId"],
            "sourceReference": protocol["sourceReference"],
            "evidenceSource": candidate.get("source") or protocol["sourceReference"],
            "request": {"cmd": command}, "expectedResponse": None, "expectedStatus": "unknown",
            "dangerous": command in {"control", "clearPermission", "upgradeFirmware"},
            "requiresSpecification": True, "passOnReceipt": False,
        })
    return _json_copy(drafts)
