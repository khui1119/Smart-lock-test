"""Recognize documented response-code branches without guessing request pairings."""

from copy import deepcopy
import json


def normalize_response_branches(fields, evidence, examples):
    if (not isinstance(examples, list) or not isinstance(fields.get("features"), list)
            or not any(isinstance(item, dict) and item.get("status") == "unknown"
                       and item.get("conflictDetails", "").endswith(" 的多组发送/返回示例需人工配对")
                       for item in evidence.values())):
        return fields, evidence, examples
    fields, evidence, examples = deepcopy(fields), deepcopy(evidence), deepcopy(examples)
    for feature in fields.get("features", []):
        if not isinstance(feature, dict):
            continue
        ident = feature.get("id")
        message = f"{ident} 的多组发送/返回示例需人工配对"
        pending = [key for key, item in evidence.items()
                   if item.get("status") == "unknown" and item.get("conflictDetails") == message]
        if not pending or feature.get("interfaceType") != "指令":
            continue
        if any(item.get("status") != "confirmed" and item.get("conflictDetails", "").startswith(f"{ident} ")
               and key not in pending for key, item in evidence.items()):
            continue
        original = feature.get("documentExamples", {})
        requests, replies = original.get("request", []), original.get("response", [])
        if len(requests) != 1 or len(replies) < 2:
            continue
        request = requests[0].get("value")
        values = [reply.get("value") for reply in replies]
        if not isinstance(request, dict) or any(not isinstance(value, dict) for value in values):
            continue
        if any("..." in json.dumps(value, ensure_ascii=False) or "…" in json.dumps(value, ensure_ascii=False)
               for value in [request, *values]):
            continue
        codes = [value.get("code") for value in values]
        if any(not isinstance(code, str) or not code for code in codes) or len(set(codes)) != len(codes):
            continue
        meanings = {}
        for code in codes:
            definitions = {row.get("meaning", "").strip() for row in feature.get("resultCodes", []) if row.get("code") == code}
            if len(definitions) == 1 and "" not in definitions:
                meanings[code] = definitions.pop()
        for code, value in zip(codes, values):
            # An explicit response message is also documented meaning, scoped to this interface.
            if code not in meanings and not any(row.get("code") == code for row in feature.get("resultCodes", [])):
                message_text = value.get("message") or value.get("msg")
                if isinstance(message_text, str) and message_text.strip():
                    meanings[code] = message_text.strip()
        if len(meanings) != len(codes):
            continue
        if any(any(key in request and key in value and request[key] != value[key]
                   for key in ("cmd", "uuid", "deviceSn", "serialNo")) for value in values):
            continue
        operations = feature.get("operationVariants", [])
        if len(operations) != 1:
            continue
        operation = operations[0]
        # Leave manually changed payloads, workflows and separate review reasons alone.
        if (operation.get("request") != request or operation.get("expectedResponse") not in [None, *values]
                or operation.get("workflowSteps") or operation.get("checks")
                or any(item != "完整请求及对应返回示例需复核" for item in operation.get("pendingFields", []))):
            continue
        topics = fields.get("mqttDetails", {}).get("topics", {})
        request_topic, response_topic = topics.get(f"{ident}.request", {}), topics.get(f"{ident}.response", {})
        if any(item.get("status") != "confirmed" or not item.get("value") for item in (request_topic, response_topic)):
            continue
        associated = [item for item in examples if item.get("featureId") == ident]
        if any(item.get("request") != request or item.get("expectedResponse") not in [None, *values]
               or item.get("workflowSteps") or item.get("executable") for item in associated):
            continue
        variants = []
        branch_examples = []
        for index, reply in enumerate(replies, 1):
            value = reply["value"]
            code = value["code"]
            label = f"{feature.get('label') or ident} · {code}（{meanings[code]}）"
            variant = {**operation, "id": f"{ident}.response.{index}", "label": label,
                       "request": request, "expectedResponse": value,
                       "requestTopic": request_topic["value"], "responseTopic": response_topic["value"],
                       "responseCode": code, "responseMeaning": meanings[code]}
            variant.pop("pendingFields", None)
            variants.append(variant)
            prior = next((item for item in associated if item.get("expectedResponse") == value), {})
            branch_examples.append({**prior, **variant, "featureId": ident, "title": label,
                "source": f"{requests[0].get('source', '')} / {reply.get('source', '')}",
                "expectedStatus": "unknown", "executable": False})
        known_codes = {row.get("code") for row in feature.get("resultCodes", [])}
        feature["resultCodes"] = feature.get("resultCodes", []) + [
            {"code": code, "meaning": meanings[code], "scope": ident, "source": reply.get("source", "")}
            for code, reply in zip(codes, replies) if code not in known_codes]
        for variant in variants + branch_examples:
            variant["resultCodes"] = deepcopy(feature["resultCodes"])
        feature["operationVariants"] = variants
        examples = [item for item in examples if item.get("featureId") != ident] + branch_examples
        for key in pending:
            evidence[key] = {**evidence[key], "status": "confirmed",
                             "resolution": "单一请求的多个回复已按文档明确的结果码识别为独立分支"}
        fields["issues"] = [item for item in fields.get("issues", []) if item.get("message") != message]
    return fields, evidence, examples
