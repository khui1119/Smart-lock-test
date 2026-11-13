"""Extract explicit interface tables and examples without assuming a device family."""

import hashlib
import re

from automation.protocol_schema_evidence import common_field_schema, is_example_heading
from automation.protocol_response_branches import normalize_response_branches
from automation.protocol_success_responses import response_outcome
from automation.protocol_document_structure import topic_sections, message_blocks


def extract_interfaces(source, text):
    from automation.protocol_document_import import _markdown_tables, _line_source, _bool_required

    lines = text.splitlines()
    tables = _markdown_tables(lines)
    headings = []
    stack = []
    contexts = {}
    fenced = False
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        match = None if fenced else re.match(r"^\s{0,3}(#{1,6})\s+(.+)$", line)
        if match:
            level, title = len(match[1]), match[2].strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title, number))
            headings.append((number, level, title))
        contexts[number] = list(stack)

    def clean(value):
        return value.strip().strip("`").strip()

    def citation(number):
        return _line_source(source, number)

    sections = []
    for table in tables:
        attrs = {clean(row["cells"][0]): (clean(row["cells"][1]), row["line"])
                 for row in table["rows"] if len(row["cells"]) == 2}
        if "接口标识" not in attrs or "请求 Topic" not in attrs:
            continue
        parents = contexts[table["line"]]
        if not parents:
            continue
        level, title, start = parents[-1]
        end = next((n for n, depth, _ in headings if n > start and depth <= level), len(lines) + 1)
        sections.append({"id": attrs["接口标识"][0], "attrs": attrs, "start": start,
                         "end": end, "title": re.sub(r"^\d+(?:\.\d+)*\s+", "", title)})
    inferred = topic_sections(lines, headings, contexts, sections)
    # Retain the legacy shared-topic contract; topic-routed interfaces use the
    # same editor contract as explicit interface tables.
    from automation.protocol_document_import import _COMMAND
    if inferred and not sections and all(_COMMAND.fullmatch(s["id"]) for s in inferred) and all(
            not s["attrs"].get("请求 Topic", ("",))[0].endswith("/" + s["id"]) for s in inferred):
        inferred = []
    sections.extend(inferred)
    sections.sort(key=lambda s: s["start"])
    if not sections:
        return None

    issues = []

    def issue(message, number, status="unknown"):
        issues.append({"message": message, "source": citation(number), "status": status})

    def section_at(number):
        return next((s for s in sections if s["start"] <= number < s["end"]), None)

    def direction(number):
        section = section_at(number)
        if section and "directions" in section:
            return section["directions"].get(number)
        titles = " / ".join(item[1] for item in contexts[number])
        if re.search(r"返回定义|响应定义|应答定义", titles):
            return "response"
        if "请求定义" in titles:
            return "request"
        return None

    details = {"topicMode": "per_operation", "topics": {}, "requestParameters": [],
               "responseParameters": [], "resultCodes": []}
    for table in tables:
        headers = [re.sub(r'\s+', '', clean(h)).lower() for h in table["headers"]]
        section = section_at(table["line"])
        scope = section["id"] if section else "common"
        caption = ' '.join(lines[max(0, table['line'] - 4):table['line'] - 1])
        nested = re.search(r'\b([A-Za-z_]\w*)\s*扩展表', caption)
        def column(*names):
            return next((headers.index(name) for name in names if name in headers), None)
        code_col, meaning_col = column("code", "代码", "结果码", "错误码", "状态码"), column("信息", "含义", "msg", "message", "说明", "描述")
        name_col, type_col = column("字段路径", "字段", "参数名", "字段名", "parameter", "field", "name"), column("类型", "type")
        for row in table["rows"]:
            cells, src = row["cells"], citation(row["line"])
            if code_col is not None and meaning_col is not None:
                code = clean(cells[code_col])
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", code):
                    details["resultCodes"].append({"scope": scope, "code": code,
                                                   "meaning": cells[meaning_col], "source": src})
            if name_col is None or type_col is None:
                continue
            for side in ("request", "response"):
                required_col = column("请求" if side == "request" else "返回") if not section else column("必填", "必须", "必传", "required")
                if section and direction(table["line"]) != side:
                    continue
                if not section and required_col is None:
                    # A common envelope table may use one required column for both sides.
                    if not inferred or not any(re.search(r"概述|通用|公共|规范|common|overview", h[1], re.I) for h in contexts[table["line"]]):
                        continue
                    required_col = column("必填", "必须", "必传", "required")
                    if clean(cells[name_col]).lower() == "code" and side == "request":
                        continue
                required_text = clean(cells[required_col]) if required_col is not None else ""
                if required_text in {"—", "-", "无"}:
                    continue
                desc_cols = [i for i, name in enumerate(headers) if name in ("说明", "描述", "description", "附加说明", "备注", "取值", "枚举值")]
                value_type = clean(cells[type_col]).lower()
                value_type = {"int": "integer", "long": "integer", "float": "number", "double": "number", "bool": "boolean"}.get(value_type, value_type)
                name = clean(cells[name_col])
                if nested and '.' not in name:
                    name = nested[1] + '.' + name
                details[side + "Parameters"].append({"scope": scope, "name": name,
                    "type": value_type, "required": _bool_required(required_text),
                    "description": "；".join(dict.fromkeys(cells[i] for i in desc_cols if cells[i].strip())), "source": src})

    features, examples = [], []
    blocks = message_blocks(text)
    seen = set()
    for section in sections:
        ident, attrs = section["id"], section["attrs"]
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", ident) or ident in seen:
            issue("接口标识无效或重复：" + ident, section["start"], "conflict")
            continue
        seen.add(ident)
        kind = attrs.get("接口类型", ("", section["start"]))[0]
        if kind not in {"指令", "主动上报"}:
            issue(ident + " 的接口方向待确认", section["start"])
        feature = {"id": ident, "label": section["title"], "command": ident,
                   "source": citation(section["start"]), "interfaceType": kind, "operationVariants": []}
        for message, number in section.get("conflicts", []):
            issue(ident + " 的" + message, number, "conflict")
        topics = {}
        for side, label in (("request", "请求 Topic"), ("response", "返回 Topic")):
            value, number = attrs.get(label, ("", section["start"]))
            absent = value in {"—", "-", "无"} or (kind == "主动上报" and side == "response" and attrs.get("回复要求", ("",))[0] == "无需回复")
            status = "not_applicable" if absent else "confirmed" if value else "unknown"
            topics[side] = "" if absent else value
            details["topics"][ident + "." + side] = {"value": topics[side], "status": status,
                "source": citation(number), "featureId": ident, "direction": side,
                "label": section["title"] + (" · 指令" if kind == "指令" else " · 事件") + ("下发" if side == "request" and kind == "指令" else "上报" if side == "request" else "应答")}
            if not value or absent and side == "request":
                issue(ident + " 的" + label + "待确认", number)
            # Check the index and detail independently; optional ACK prose does not
            # override an explicit absence in the interface contract.
            for table in tables:
                headers = table["headers"]
                if "接口名称" not in headers or label not in headers:
                    continue
                for row in table["rows"]:
                    if re.search(r"[（(]" + re.escape(ident) + r"[）)]", row["cells"][headers.index("接口名称")]):
                        if clean(row["cells"][headers.index(label)]) != value:
                            issue(ident + " 的索引与详情 " + label + " 不一致", row["line"], "conflict")
            if not absent:
                for n in range(section["start"], section["end"]):
                    match = re.match(r"\s*Topic[：:]\s*`([^`]+)`", lines[n - 1], re.I)
                    if match and direction(n) == side and match[1] != value:
                        issue(ident + " 的属性表与正文 Topic 不一致", n, "conflict")
        selected = {side: [b for b in blocks if section["start"] < b["line"] < section["end"]
                          and direction(b["line"]) == side] for side in ("request", "response")}
        if kind == "主动上报" and selected["response"] and not topics["response"]:
            issue(ident + " 声明无需回复或未提供回复 Topic，但存在平台回复示例，请核对 ACK 要求", section["start"], "conflict")
        for side in ("request", "response"):
            if topics[side] and not selected[side]:
                issue(ident + " 缺少完整" + ("发送" if side == "request" else "返回") + " JSON 示例", section["start"])
        own_codes = [row for row in details["resultCodes"] if row["scope"] == ident]
        codes = own_codes + [row for row in details["resultCodes"] if row["scope"] == "common"
                            and row["code"] not in {r["code"] for r in own_codes}]
        feature["resultCodes"] = codes
        # Multiple responses can describe success, partial failure, etc. Keep all
        # original blocks as evidence; do not guess which pairs with which input.
        def example_outcome(block):
            for line in reversed(lines[max(section["start"], block["line"] - 8):block["line"] - 1]):
                label = line.strip().strip("#* ")
                if not label or label.startswith(("```", "~~~")):
                    continue
                if len(label) < 80 and re.search(r"(?:成功|失败).*(?:示例|时)|(?:success|failure)\s+(?:response|example)", label, re.I):
                    return {"outcome": "failure" if re.search(r"失败|failure", label, re.I) else "success"}
                break
            return {}
        feature["documentExamples"] = {side: [{"value": b["value"], "source": citation(b["line"]),
                                                **(example_outcome(b) if side == "response" else {}),
                                                **({"raw": b["raw"], "error": b["error"]} if b["error"] else {})}
                                               for b in selected[side]] for side in selected}
        invalid = [b for side in selected.values() for b in side if b["error"] or "..." in b["objectRaw"] or "…" in b["objectRaw"]]
        for block in invalid:
            issue(ident + " 原文示例不完整或 JSON 格式有误，已保留原文供修改：" + (block["error"] or "含省略内容"), block["line"])
        valid = {side: [b for b in selected[side] if b not in invalid] for side in selected}
        single_pair = not invalid and len(selected["request"]) == 1 and len(selected["response"]) == 1
        if single_pair:
            request, response = selected["request"][0]["value"], selected["response"][0]["value"]
            correlation_keys = ("deviceSn", "cmd") if kind == "指令" and response_outcome(response, codes)[0] == "success" else ("serialNo", "uuid", "deviceSn", "cmd")
            if isinstance(request, dict) and isinstance(response, dict) and any(
                    key in request and key in response and request[key] != response[key]
                    for key in correlation_keys):
                issue(ident + " 的发送与返回关联字段不一致，请核对是否属于同一组示例", section["start"], "conflict")
                single_pair = False
        if single_pair and all(topics.values()):
            req, reply = selected["request"][0], selected["response"][0]
            operation = {"id": ident, "label": section["title"], "request": req["value"],
                "expectedResponse": reply["value"], "requestTopic": topics["request"],
                "responseTopic": topics["response"], "resultCodes": codes}
            # Events are inbound; they must not become outbound test commands.
            if kind == "指令":
                feature["operationVariants"].append(operation)
                examples.append({**operation, "featureId": ident, "title": section["title"],
                    "expectedStatus": "unknown", "source": citation(req["line"]) + " / " + citation(reply["line"]),
                    "executable": False})
        elif kind == "指令" and (len(selected["request"]) > 1 or len(selected["response"]) > 1):
            issue(ident + " 的多组发送/返回示例需人工配对", section["start"])
        if kind == "主动上报":
            feature["ackRequired"] = bool(topics["response"])
            for index, block in enumerate(valid["request"], 1):
                feature["operationVariants"].append({"id": f"{ident}.{index}", "label": section["title"],
                    "request": None, "expectedResponse": block["value"], "requestTopic": "",
                    "responseTopic": topics["request"], "ackTopic": topics["response"],
                    "ackResponse": valid["response"][0]["value"] if len(valid["response"]) == 1 else None})
        elif not feature["operationVariants"]:
            for index, block in enumerate(valid["request"], 1):
                feature["operationVariants"].append({"id": f"{ident}.{index}", "label": section["title"],
                    "request": block["value"], "expectedResponse": None, "requestTopic": topics["request"],
                    "responseTopic": topics["response"], "pendingFields": ["完整请求及对应返回示例需复核"]})
        features.append(feature)

    title = next((title for _, depth, title in headings if depth == 1), "MQTT 协议")
    for side in ("request", "response"):
        details[side + "Parameters"] = [row for row in details[side + "Parameters"] if not is_example_heading(row)]
    fields = {"adapterId": "imported-mqtt-" + hashlib.sha256(title.encode()).hexdigest()[:12],
              "displayName": title, "transport": "mqtt", "version": "1", "features": features,
              "commands": [f["id"] for f in features], "mqttDetails": details, "issues": issues}
    for side in ("request", "response"):
        fields[side + "Schema"] = common_field_schema(details[side + "Parameters"])
    evidence = {key: {"status": "confirmed", "source": source} for key in fields if key in
                {"adapterId", "displayName", "transport", "version", "features", "mqttDetails"}}
    for side in ("request", "response"):
        evidence[side + "Schema"] = {"status": "confirmed", "source": source}
    for index, item in enumerate(issues):
        evidence[f"documentIssue.{index}"] = {"status": item["status"], "source": item["source"], "conflictDetails": item["message"]}
    fields, evidence, examples = normalize_response_branches(fields, evidence, examples)
    issues = fields["issues"]
    return {"sourceReference": source, "fields": fields, "fieldEvidence": evidence,
            "examples": examples, "issues": issues}
