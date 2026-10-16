"""Extract explicit interface tables and examples without assuming a device family."""

import hashlib
import re


def extract_interfaces(source, text):
    from automation.protocol_document_import import _markdown_tables, _json_blocks, _line_source, _bool_required

    lines = text.splitlines()
    tables = _markdown_tables(lines)
    headings = []
    stack = []
    contexts = {}
    fenced = False
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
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
    if not sections:
        return None

    issues = []

    def issue(message, number, status="unknown"):
        issues.append({"message": message, "source": citation(number), "status": status})

    def section_at(number):
        return next((s for s in sections if s["start"] <= number < s["end"]), None)

    def direction(number):
        titles = " / ".join(item[1] for item in contexts[number])
        if re.search(r"返回定义|响应定义|应答定义", titles):
            return "response"
        if "请求定义" in titles:
            return "request"
        return None

    details = {"topicMode": "per_operation", "topics": {}, "requestParameters": [],
               "responseParameters": [], "resultCodes": []}
    for table in tables:
        headers = [clean(h) for h in table["headers"]]
        section = section_at(table["line"])
        scope = section["id"] if section else "common"
        def column(*names):
            return next((headers.index(name) for name in names if name in headers), None)
        code_col, meaning_col = column("code", "代码"), column("信息", "含义", "说明")
        name_col, type_col = column("字段路径", "字段", "参数名", "字段名"), column("类型")
        for row in table["rows"]:
            cells, src = row["cells"], citation(row["line"])
            if code_col is not None and meaning_col is not None:
                code = clean(cells[code_col])
                if re.fullmatch(r"[0-9]+", code):
                    details["resultCodes"].append({"scope": scope, "code": code,
                                                   "meaning": cells[meaning_col], "source": src})
            if name_col is None or type_col is None:
                continue
            for side in ("request", "response"):
                required_col = column("请求" if side == "request" else "返回") if not section else column("必填", "必须")
                if section and direction(table["line"]) != side:
                    continue
                if not section and required_col is None:
                    continue
                required_text = clean(cells[required_col]) if required_col is not None else ""
                if required_text in {"—", "-", "无"}:
                    continue
                desc_col = column("说明", "描述")
                details[side + "Parameters"].append({"scope": scope, "name": clean(cells[name_col]),
                    "type": clean(cells[type_col]), "required": _bool_required(required_text),
                    "description": cells[desc_col] if desc_col is not None else "", "source": src})

    features, examples = [], []
    blocks = _json_blocks(text)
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
        topics = {}
        for side, label in (("request", "请求 Topic"), ("response", "返回 Topic")):
            value, number = attrs.get(label, ("", section["start"]))
            absent = value in {"—", "-", "无"}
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
        for side in ("request", "response"):
            if topics[side] and not selected[side]:
                issue(ident + " 缺少完整" + ("发送" if side == "request" else "返回") + " JSON 示例", section["start"])
        codes = [row for row in details["resultCodes"] if row["scope"] in {"common", ident}]
        feature["resultCodes"] = codes
        # Multiple responses can describe success, partial failure, etc. Keep all
        # original blocks as evidence; do not guess which pairs with which input.
        feature["documentExamples"] = {side: [{"value": b["value"], "source": citation(b["line"])}
                                               for b in selected[side]] for side in selected}
        if len(selected["request"]) == 1 and len(selected["response"]) == 1 and all(topics.values()):
            req, reply = selected["request"][0], selected["response"][0]
            if "..." not in req["objectRaw"] + reply["objectRaw"]:
                operation = {"id": ident, "label": section["title"], "request": req["value"],
                    "expectedResponse": reply["value"], "requestTopic": topics["request"],
                    "responseTopic": topics["response"], "resultCodes": codes}
                if kind == "指令":
                    feature["operationVariants"].append(operation)
                # Events are inbound; they must not become outbound test commands.
                if kind == "指令":
                    examples.append({**operation, "featureId": ident, "title": section["title"],
                        "expectedStatus": "unknown", "source": citation(req["line"]) + " / " + citation(reply["line"]),
                        "executable": False})
            else:
                issue(ident + " 示例含省略内容，完整报文待确认", req["line"])
        elif kind == "指令":
            issue(ident + " 的多组发送/返回示例需人工配对", section["start"])
        if kind == "主动上报":
            for index, block in enumerate(selected["request"], 1):
                feature["operationVariants"].append({"id": f"{ident}.{index}", "label": section["title"],
                    "request": None, "expectedResponse": block["value"], "requestTopic": "",
                    "responseTopic": topics["request"], "pendingFields": ["事件监听及 ACK 规则需复核"]})
        elif not feature["operationVariants"]:
            for index, block in enumerate(selected["request"], 1):
                feature["operationVariants"].append({"id": f"{ident}.{index}", "label": section["title"],
                    "request": block["value"], "expectedResponse": None, "requestTopic": topics["request"],
                    "responseTopic": topics["response"], "pendingFields": ["完整请求及对应返回示例需复核"]})
        features.append(feature)

    title = next((title for _, depth, title in headings if depth == 1), "MQTT 协议")
    fields = {"adapterId": "imported-mqtt-" + hashlib.sha256(title.encode()).hexdigest()[:12],
              "displayName": title, "transport": "mqtt", "version": "1", "features": features,
              "commands": [f["id"] for f in features], "mqttDetails": details, "issues": issues}
    for side in ("request", "response"):
        rows = [row for row in details[side + "Parameters"] if row["scope"] == "common"]
        fields[side + "Schema"] = {"type": "object", "properties": {row["name"]:
            {"type": row["type"]} if row["type"] in {"string", "number", "integer", "boolean", "object", "array"} else {} for row in rows},
            "required": [row["name"] for row in rows if row["required"] is True]}
    evidence = {key: {"status": "confirmed", "source": source} for key in fields if key in
                {"adapterId", "displayName", "transport", "version", "features", "mqttDetails"}}
    for side in ("request", "response"):
        evidence[side + "Schema"] = {"status": "unknown", "source": source,
                                      "conflictDetails": "已按通用字段表提取，需核对各接口例外及条件必填规则"}
    for index, item in enumerate(issues):
        evidence[f"documentIssue.{index}"] = {"status": item["status"], "source": item["source"], "conflictDetails": item["message"]}
    return {"sourceReference": source, "fields": fields, "fieldEvidence": evidence,
            "examples": examples, "issues": issues}
