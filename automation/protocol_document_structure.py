"""Structural cues shared by online, Word and text protocol imports."""

import json
import re


TOPIC = re.compile(r"[A-Za-z0-9_#$+{}.-]+(?:/[A-Za-z0-9_#$+{}.-]+)+")
REPLY = re.compile(r"(?:返回|响应|应答|回复|回馈|\b(?:response|reply|ack)\b)", re.I)
REQUEST = re.compile(r"(?:请求|发送|上报|request|publish)", re.I)


def plain(value):
    return re.sub(r"<[^>]+>", "", value).strip().strip("*` ")


def normalize_headings(text):
    """Recognize text exports with numbered or setext headings outside JSON."""
    lines = text.splitlines()
    fenced = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        if fenced:
            continue
        # Word exports occasionally split a heading's number and title into two paragraphs.
        split = re.fullmatch(r"(#{1,6})\s+[\d.、()（）\s]+", line)
        if split and index + 1 < len(lines) and re.fullmatch(r"[\w\u4e00-\u9fff][\w\u4e00-\u9fff ()（）-]{0,60}", lines[index + 1].strip()):
            lines[index] = split[1] + " " + lines[index + 1].strip()
            lines[index + 1] = ""
        elif index + 1 < len(lines) and line.strip() and re.fullmatch(r"\s*(?:={3,}|-{3,})\s*", lines[index + 1]):
            lines[index] = ("# " if "=" in lines[index + 1] else "## ") + line.strip()
            lines[index + 1] = ""
        elif match := re.fullmatch(r"\s*(\d+(?:\.\d+)+)[.、\s]+([^{}\[\]|:：]{1,70})\s*", line):
            lines[index] = "#" * min(6, match[1].count(".") + 1) + " " + match[2].strip()
    return "\n".join(lines)


def topic_sections(lines, headings, contexts, existing):
    """Use explicit topic/message evidence, never a device command whitelist."""
    candidates = []
    for start, level, title in headings:
        if REPLY.search(title) or re.search(r"请求定义|请求示例|发送示例|参数|结果码|错误码", title):
            continue
        end = next((n for n, depth, _ in headings if n > start and depth <= level), len(lines) + 1)
        if any(s["start"] < end and start < s["end"] for s in existing):
            continue
        topics, sides, flow, kind = [], {}, None, ""
        prose = []
        fenced = False
        for n in range(start + 1, end):
            raw_line = lines[n - 1].strip()
            if raw_line.startswith(("```", "~~~")):
                fenced = not fenced
                sides[n] = flow
                continue
            value = plain(lines[n - 1])
            if not fenced:
                prose.append(value)
                if re.search(r"(?:平台|后台|应用|server|platform).{0,12}(?:->|→|到|to).{0,8}(?:设备|device)", value, re.I):
                    if not kind:
                        kind = "指令"
                    flow = "request" if kind == "指令" else "response"
                elif re.search(r"(?:设备|device).{0,12}(?:->|→|到|to).{0,8}(?:平台|后台|应用|server|platform)", value, re.I):
                    if not kind:
                        kind = "主动上报"
                    flow = "request" if kind == "主动上报" else "response"
                if REPLY.search(value) and re.search(r"示例|定义|消息|topic|example|response|reply", value, re.I) and len(value) < 120:
                    flow = "response"
                elif REQUEST.search(value) and re.search(r"示例|定义|消息|topic|example|request", value, re.I) and len(value) < 120:
                    flow = "request"
                if re.search(r"topic|主题", value, re.I):
                    for match in TOPIC.finditer(value):
                        topic = match[0]
                        tail = topic.rsplit("/", 1)[-1]
                        side = "response" if re.search(r"(?:_reply|_response|/reply|/response)$", topic, re.I) else flow
                        if side is None and not REPLY.search(value):
                            side = "request"
                        if not kind:
                            ancestry = " / ".join(c[1] for c in contexts[start])
                            if "/event/" in topic or re.search(r"事件|上报|events?", ancestry, re.I):
                                kind = "主动上报"
                            elif "/cmd/" in topic or re.search(r"指令|commands?", ancestry, re.I):
                                kind = "指令"
                        topics.append((topic, n, side, tail))
                        flow = side
            sides[n] = flow
        request_topics = [t for t in topics if t[2] == "request"]
        names = {t[3] for t in request_topics if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", t[3])
                 and t[3].lower() not in {"cmd", "event", "request", "xxxx", "yyyy"}}
        payload_names = set(re.findall(r'"cmd"\s*:\s*"([A-Za-z][A-Za-z0-9_-]*)"', "\n".join(lines[start:end - 1])))
        if len(payload_names) == 1:
            names = payload_names
        if len(names) != 1:
            continue
        ident = next(iter(names))
        if not kind:
            ancestry = " / ".join(c[1] for c in contexts[start])
            if re.search(r"事件|上报|events?", ancestry, re.I):
                kind = "主动上报"
            elif re.search(r"指令|commands?|接口", ancestry, re.I):
                kind = "指令"
        attrs = {"接口标识": (ident, start), "接口类型": (kind, start)}
        no_reply = bool(re.search(r"(?:无需|不需要|不)(?:平台)?(?:回复|应答|返回)|no\s+(?:reply|response|ack)", "\n".join(prose), re.I))
        if kind == "主动上报" and no_reply:
            attrs["回复要求"] = ("无需回复", start)
        conflicts = []
        for side, label in (("request", "请求 Topic"), ("response", "返回 Topic")):
            values = [(t, n) for t, n, s, _ in topics if s == side]
            if values:
                attrs[label] = values[0]
                if len({t for t, _ in values}) > 1:
                    conflicts.append((label + "出现多个不同值", values[-1][1]))
            elif no_reply or (kind == "主动上报" and side == "response"):
                attrs[label] = ("无", start)
        candidates.append({"id": ident, "attrs": attrs, "start": start, "end": end,
                           "title": plain(re.sub(r"^\d+(?:\.\d+)*[.、\s]*", "", title)),
                           "directions": sides, "conflicts": conflicts})
    # Parent chapters and their children can contain the same topics. Keep the leaf interface.
    return [s for s in candidates if not any(s["start"] < c["start"] < s["end"] for c in candidates)]


def message_blocks(text):
    """Read whole objects, retaining invalid examples instead of extracting nested fragments."""
    # Blank comments without changing offsets or touching URLs inside strings.
    tokens = re.compile(r'"(?:\\.|[^"\\\r\n])*"|//[^\n]*|/\*[\s\S]*?\*/')
    cleaned = tokens.sub(lambda m: re.sub(r"[^\n]", " ", m[0]) if m[0].startswith("/") else m[0], text)
    blocks = []
    lines = text.splitlines(keepends=True)
    offset = 0
    heading = ""
    fence = False
    cursor = 0
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and re.match(r"^\s*#{1,6}\s", line):
            heading = line.lstrip("# ").strip()
        if offset < cursor or not re.match(r'[ \t]*(?:\{|\[(?=\s*(?:[\[\{"\]\d-]|true\b|false\b|null\b)))', cleaned[offset:]):
            offset += len(line)
            continue
        start = offset + len(line) - len(line.lstrip())
        depth, quoted, escaped, end = 0, False, False, start
        for end in range(start, len(cleaned)):
            char = cleaned[end]
            if char == "\n":
                if re.match(r"\s*(?:```|~~~|#{1,6}\s)", cleaned[end + 1:]):
                    break
                # An invalid string cannot consume subsequent message sections.
                quoted, escaped = False, False
            if quoted:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char in "{[":
                depth += 1
            elif char in "}]":
                depth -= 1
                if depth == 0:
                    end += 1
                    break
        else:
            end = len(cleaned)
        raw = text[start:end]
        candidate = cleaned[start:end]
        # JSONC trailing commas are formatting, unlike missing values or ellipses.
        candidate = re.sub(r'"(?:\\.|[^"\\])*"|,(\s*[}\]])', lambda m: m[1] if m[1] else m[0], candidate)
        try:
            value = json.loads(candidate)
            error = ""
        except json.JSONDecodeError as exc:
            value = None
            reason = {"Expecting ',' delimiter": "缺少逗号，或前一项格式不完整",
                      "Expecting property name enclosed in double quotes": "字段名需要用英文双引号括起来",
                      "Expecting value": "缺少有效的字段值", "Expecting ':' delimiter": "字段名后缺少冒号",
                      "Unterminated string starting at": "字符串缺少结束引号",
                      "Invalid control character at": "字符串中有未转义的换行或控制字符",
                      "Extra data": "JSON 后还有额外内容"}.get(exc.msg, "格式有误，请检查引号、括号和转义符")
            error = f"JSON 第 {exc.lineno} 行第 {exc.colno} 列：{reason}"
        blocks.append({"value": value, "line": number, "heading": heading,
                       "raw": raw, "objectRaw": raw, "error": error, "start": start, "end": end, "fenced": fence})
        cursor = end
        offset += len(line)
    return blocks


def categorize_features(result, text):
    """Retain document ancestry without inventing categories from command names."""
    headings, stack, fenced = {}, [], False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        match = None if fenced else re.match(r"^\s{0,3}(#{1,6})\s+(.+)$", line)
        if not match:
            continue
        level, title = len(match[1]), plain(match[2])
        while stack and stack[-1][0] >= level:
            stack.pop()
        headings[number] = [name for depth, name in stack if depth > 1]
        stack.append((level, title))
    for feature in result["fields"]["features"]:
        match = re.search(r"行\s+(\d+)$", feature.get("source", ""))
        if match and int(match[1]) in headings:
            feature["categoryPath"] = headings[int(match[1])]
    return result
