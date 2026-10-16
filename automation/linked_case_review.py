"""Review protocol-linked workflows against server-owned published snapshots."""
from copy import deepcopy
import re

from automation.protocol_catalog import CatalogError
from automation.protocol_catalog_service import operate as protocol_operation


def is_linked(draft):
    return bool(draft.get("protocolLinks")) or any("protocolLink" in step for step in draft.get("workflowSteps", []))


def validate_links(draft, protocol_document, profiles):
    if not protocol_document or not profiles or draft.get("modelId") not in profiles:
        raise CatalogError("协议关联需要当前已发布型号与服务端协议目录")
    from automation.catalog_recycle import require_active
    require_active(protocol_document, draft["modelId"], "case", draft["transport"], draft["caseId"])
    if draft.get("sourceCaseId"):
        require_active(protocol_document, draft["modelId"], "case", draft["transport"], draft["sourceCaseId"])
    steps = draft.get("workflowSteps")
    if draft.get("caseType") != "workflow" or not isinstance(steps, list) or not steps or len(steps) > 100:
        raise CatalogError("协议关联流程必须包含 1~100 个明确步骤")
    _, result = protocol_operation(protocol_document, "operations", {
        "modelId": draft["modelId"], "transport": draft["transport"],
    }, model_ids=set(profiles), profiles=profiles)
    features = {feature["id"]: feature for feature in result["features"]}
    resolved = []
    for index, step in enumerate(steps, 1):
        link = step.get("protocolLink")
        feature = features.get(link.get("featureId")) if isinstance(link, dict) else None
        if feature is None or feature["definition"].get("supportStatus") != "supported":
            raise CatalogError(f"步骤 {index} 的协议功能不存在或未确认支持")
        source = feature["source"]
        if (not isinstance(link.get("source"), dict) or any(link["source"].get(key) != source.get(key) for key in ("kind", "adapterId", "version"))
                or draft["adapterId"] != source["adapterId"] or draft["protocolVersion"] != source["version"]):
            raise CatalogError(f"步骤 {index} 协议来源与当前型号绑定不匹配")
        if source["kind"] == "published" and draft["protocolRevisionId"] != source["revisionId"]:
            raise CatalogError("型号协议版本已更新，需要重新关联并审核")
        if source["kind"] == "builtin" and draft["protocolRevisionId"] != "builtin":
            raise CatalogError("内置协议流程身份无效")
        operation = next((row for row in feature["definition"].get("operationVariants", []) if row["id"] == link.get("operationId")), None)
        if operation is None:
            raise CatalogError(f"步骤 {index} 的协议操作已不存在，需重新关联")
        snapshot = {"request": operation.get("request"), "expectedResponse": operation.get("expectedResponse"),
                    "requestTopic": operation.get("requestTopic") or feature["definition"].get("requestTopic") or "",
                    "responseTopic": operation.get("responseTopic") or feature["definition"].get("responseTopic") or ""}
        if link.get("protocolSnapshot") != snapshot:
            raise CatalogError(f"步骤 {index} 协议收发已变化，需重新关联并审核回查与清理")
        request, expected = step.get("request"), step.get("expectedResponse")
        if not isinstance(request, dict) or not isinstance(expected, dict) or not expected:
            raise CatalogError(f"步骤 {index} 发送与预期回复尚未明确")
        status_key = "code" if draft["transport"] == "mqtt" else "statusHex"
        pattern = r"[0-9]{6}" if draft["transport"] == "mqtt" else r"0x[0-9A-Fa-f]{2}"
        if not re.fullmatch(pattern, str(expected.get(status_key, ""))) or step.get("expectedStatus") != expected[status_key]:
            raise CatalogError(f"步骤 {index} 缺少明确且一致的回复状态码")
        if draft["transport"] == "mqtt":
            if request.get("cmd") != snapshot["request"].get("cmd") or expected.get("cmd") != snapshot["expectedResponse"].get("cmd"):
                raise CatalogError(f"步骤 {index} 命令与关联协议不匹配")
        elif request.get("commandHex") != snapshot["request"].get("commandHex"):
            raise CatalogError(f"步骤 {index} BLE 命令与关联协议不匹配")
        resolved.append({"featureId": feature["id"], "operationId": operation["id"], "label": operation["label"],
                         "revisionId": (feature.get("featureRelease") or {}).get("revisionId", source.get("revisionId", "builtin")),
                         "version": (feature.get("featureRelease") or {}).get("version", source["version"]),
                         "snapshot": deepcopy(snapshot)})
    return resolved


def review_state(draft, document, profiles):
    if not is_linked(draft):
        return deepcopy(draft)
    result = deepcopy(draft)
    try:
        validate_links(draft, document, profiles)
        result["reviewRequired"] = not bool(draft.get("review"))
        result["blockedReason"] = "" if draft.get("review") else "关联流程尚未审核"
    except (CatalogError, TypeError, KeyError) as exc:
        result["reviewRequired"] = True
        result["blockedReason"] = str(exc)
    return result


def simulate_linked_case(draft, document, profiles, mock_reply, variables):
    from automation.feature_execution import materialize, _contains
    snapshot = {"sent": False, "simulated": True, "modelId": draft["modelId"], "caseId": draft["caseId"],
                "protocolCatalogRevision": document.get("revision")}
    try:
        if not draft.get("review") or draft["review"].get("status") != "confirmed":
            raise CatalogError("用例尚未审核确认")
        resolved = validate_links(draft, document, profiles)
        if not isinstance(mock_reply, list) or len(mock_reply) != len(resolved):
            raise CatalogError("请为每个流程步骤提供一条完整模拟回复")
        comparisons = []
        for index, (step, operation) in enumerate(zip(draft["workflowSteps"], resolved)):
            expected = materialize(step["expectedResponse"], variables or {})
            request = materialize(step["request"], variables or {})
            reply = mock_reply[index]
            actual = reply.get("payload", reply) if isinstance(reply, dict) else reply
            if draft["transport"] == "ble":
                if isinstance(actual, str):
                    import ble_protocol
                    try:
                        parsed = ble_protocol.parse_outer_response(actual)
                        actual = {"commandHex": f"0x{parsed.command:02X}", "statusHex": f"0x{parsed.status:02X}",
                                  "dataHex": ble_protocol.bytes_to_hex(parsed.data), "rawHex": actual}
                    except ValueError as exc:
                        raise CatalogError(f"步骤 {index + 1} BLE 完整回复帧无效：{exc}") from exc
                def normalize(value):
                    return {key: re.sub(r"\s", "", val).upper() if key == "dataHex" and isinstance(val, str)
                            else val.lower() if key in {"statusHex", "commandHex"} and isinstance(val, str) else val for key, val in value.items()}
                expected = normalize(expected)
                actual = normalize(actual) if isinstance(actual, dict) else actual
            passed = _contains(actual, expected)
            comparisons.append({"step": index + 1, "phase": step["phase"], "label": operation["label"],
                                "request": request, "expectedResponse": expected, "actualResponse": actual,
                                "protocolRevision": operation, "passed": passed})
        passed = all(item["passed"] for item in comparisons)
        return {**snapshot, "status": "passed" if passed else "failed", "passed": passed,
                "reason": "全部步骤符合明确预期" if passed else "模拟回复与预期不一致", "comparisons": comparisons}
    except (CatalogError, TypeError, KeyError) as exc:
        return {**snapshot, "status": "blocked", "passed": False, "reason": str(exc)}
