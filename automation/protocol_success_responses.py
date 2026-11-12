"""Choose documented success templates; error replies alone are not negative test inputs."""
from copy import deepcopy
import json
import re


def response_outcome(value, codes, documented_outcome=None):
    if not isinstance(value, dict) or not isinstance(value.get("code"), str):
        return None, ""
    definitions = {str(row.get("meaning") or "").strip() for row in codes if row.get("code") == value["code"]}
    if len(definitions) > 1 or "" in definitions:
        return None, ""
    meaning = next(iter(definitions), str(value.get("message") or value.get("msg") or "").strip())
    def classify(text):
        if re.search(r"失败|错误|异常|无效|不存在|未找到|无数据|不支持|拒绝|未成功|不成功|部分成功|\b(?:fail(?:ed|ure)?|error|invalid|denied|unsuccessful)\b|no\s+data|not\s+(?:found|success|supported)", text, re.I):
            return "failure"
        if re.search(r"成功|\b(?:success(?:ful(?:ly)?)?|succeeded|ok)\b", text, re.I):
            return "success"
        return None
    outcome = classify(meaning)
    message_outcome = classify(str(value.get("message") or value.get("msg") or ""))
    if outcome and message_outcome and outcome != message_outcome:
        return None, meaning
    if documented_outcome in {"success", "failure"}:
        if (outcome and outcome != documented_outcome) or (message_outcome and message_outcome != documented_outcome):
            return None, meaning
        return documented_outcome, meaning or ("成功" if documented_outcome == "success" else "失败")
    return outcome, meaning


def normalize_success_responses(fields, evidence, examples):
    if not isinstance(fields.get("features"), list) or not isinstance(examples, list):
        return fields, evidence, examples
    fields, evidence, examples = deepcopy(fields), deepcopy(evidence), deepcopy(examples)
    for feature in fields["features"]:
        if feature.get("interfaceType") != "指令" or feature.get("defaultResponseCode"):
            continue
        ident = feature.get("id")
        pairing = f"{ident} 的多组发送/返回示例需人工配对"
        correlation = f"{ident} 的发送与返回关联字段不一致，请核对是否属于同一组示例"
        if any(item.get("status") != "confirmed" and item.get("conflictDetails", "").startswith(f"{ident} ")
               and item.get("conflictDetails") not in {pairing, correlation}
               and not item.get("conflictDetails", "").startswith(f"{ident} 原文示例不完整或 JSON 格式有误") for item in evidence.values()):
            continue
        docs = feature.get("documentExamples", {})
        requests, replies = docs.get("request", []), docs.get("response", [])
        if not requests or not replies:
            continue
        values = [item.get("value") for item in replies]
        if any(not isinstance(value, dict) or not value or re.search(r"\.\.\.|…", json.dumps(value, ensure_ascii=False)) for value in values):
            continue
        classified = [(reply, *response_outcome(reply["value"], feature.get("resultCodes", []), reply.get("outcome"))) for reply in replies]
        successes = [reply for reply, outcome, _ in classified if outcome == "success"]
        if len(successes) != 1 or any(outcome is None for _, outcome, _ in classified):
            continue
        codes = [reply["value"]["code"] for reply in replies]
        if len(codes) != len(set(codes)):
            continue
        success = successes[0]
        # UUID and serialNo in documentation are sample correlation values, not request semantics.
        if any(any(isinstance(request["value"], dict) and key in request["value"] and key in reply["value"] and request["value"][key] != reply["value"][key]
                   for key in ("cmd", "deviceSn")) for request in requests for reply in replies):
            continue
        topics = fields.get("mqttDetails", {}).get("topics", {})
        request_topic, response_topic = topics.get(f"{ident}.request", {}), topics.get(f"{ident}.response", {})
        if any(item.get("status") != "confirmed" or not item.get("value") for item in (request_topic, response_topic)):
            continue
        operations = feature.get("operationVariants", [])
        associated = [item for item in examples if item.get("featureId") == ident]
        if feature.get("responseSelectionEdited") and any(op.get("expectedResponse") != success["value"] for op in operations):
            continue
        # A repaired single request stays intact; selecting a reply must not depend on request syntax.
        effective_requests = deepcopy(requests)
        if len(requests) == 1 and len(operations) == 1 and requests[0].get("error"):
            effective_requests[0]["value"] = deepcopy(operations[0].get("request"))
        if any(isinstance(request["value"], dict) and any(key in request["value"] and key in success["value"]
                and request["value"][key] != success["value"][key] for key in ("cmd", "deviceSn")) for request in effective_requests):
            continue
        if any(request.get("value") is not None and not any(op.get("request") == request["value"] for op in operations)
               and not request.get("error") and not re.search(r"\.\.\.|…", json.dumps(request["value"], ensure_ascii=False)) for request in effective_requests):
            continue
        if any(op.get("expectedResponse") is not None and not op.get("responseCode")
               and response_outcome(op["expectedResponse"], feature.get("resultCodes", []))[0] == "failure" for op in operations):
            continue
        if any(item.get("request") not in [row["value"] for row in effective_requests]
                or item.get("expectedResponse") not in [None, *[row["value"] for row in replies]]
                or item.get("workflowSteps") or item.get("checks") or item.get("executable")
                or item.get("expectedStatus") not in (None, "unknown", "success")
                or any(reason != "完整请求及对应返回示例需复核" for reason in item.get("pendingFields", []))
                for item in operations + associated):
            continue
        known = {row.get("code") for row in feature.get("resultCodes", [])}
        feature["resultCodes"] = feature.get("resultCodes", []) + [
            {"code": reply["value"]["code"], "meaning": meaning, "scope": ident, "source": reply.get("source", "")}
            for reply, _, meaning in classified if reply["value"]["code"] not in known]
        variants, normal_examples = [], []
        for index, request in enumerate(effective_requests, 1):
            prior = next((item for item in operations if item.get("request") == request["value"]), {})
            response = deepcopy(success["value"])
            for key in ("uuid", "serialNo"):
                if key in response and isinstance(request["value"], dict) and key in request["value"]:
                    response[key] = request["value"][key]
            variant = {**prior, "id": f"{ident}.success.{index}", "label": f"{feature.get('label') or ident} · 正常成功" + (f" · 请求示例 {index}" if len(requests) > 1 else ""),
                "request": deepcopy(request["value"]), "expectedResponse": response, "expectedStatus": "success",
                "requestTopic": request_topic["value"], "responseTopic": response_topic["value"],
                "responseCode": response["code"], "responseMeaning": next(meaning for reply, outcome, meaning in classified if outcome == "success"),
                "resultCodes": deepcopy(feature["resultCodes"])}
            variant.pop("pendingFields", None)
            variants.append(variant)
            if isinstance(request["value"], dict) and request["value"] and not re.search(r"\.\.\.|…", json.dumps(request["value"], ensure_ascii=False)):
                normal_examples.append({**variant, "featureId": ident, "title": variant["label"],
                    "source": f"{request.get('source', '')} / {success.get('source', '')}", "executable": False})
        feature["operationVariants"] = variants
        feature["defaultResponseCode"] = success["value"]["code"]
        feature["failureResponses"] = [{**deepcopy(reply), "meaning": meaning} for reply, outcome, meaning in classified if outcome == "failure"]
        examples = [item for item in examples if item.get("featureId") != ident] + normal_examples
        for key, item in evidence.items():
            if item.get("conflictDetails") in {pairing, correlation} and item.get("status") in {"unknown", "confirmed", "conflict"}:
                evidence[key] = {**item, "status": "confirmed", "resolution": "已按结果码含义选用成功回复；失败回复保留为异常参考，示例 UUID 和流水号跟随请求"}
        fields["issues"] = [item for item in fields.get("issues", []) if item.get("message") not in {pairing, correlation}]
    return fields, evidence, examples
