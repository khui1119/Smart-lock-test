"""Offline extraction of review-only MQTT protocol drafts from Markdown."""

from __future__ import annotations

import json
import re
import zipfile
import zlib
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path
from typing import Any


_COMMAND = re.compile(r"\b(getConfig|setConfig|getPermission|insertPermission|delPermission|clearPermission|control|upgradeFirmware|connect|alarm|access|breakLink)\b")
_DANGEROUS = {"control", "upgradeFirmware", "clearPermission"}
_EVENTS = {"connect", "alarm", "access", "breakLink"}
_TOPIC_KEYS = ("commandRequest", "commandResponse", "eventRequest", "eventResponse")
_MAX_DOCX_BYTES = 2 * 1024 * 1024
_MAX_DOCX_XML_BYTES = 8 * 1024 * 1024
_MAX_DOCX_TEXT_BYTES = 2 * 1024 * 1024
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_text(content: bytes) -> str:
    if len(content) > _MAX_DOCX_BYTES:
        raise ValueError("DOCX 文件不能超过 2 MiB")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            infos = archive.infolist()
            if len(infos) > 4096 or sum(item.file_size for item in infos) > _MAX_DOCX_XML_BYTES:
                raise ValueError("DOCX 解压内容超过安全上限")
            documents = [item for item in infos if item.filename == "word/document.xml"]
            if len(documents) != 1:
                raise ValueError("DOCX 缺少唯一的 word/document.xml")
            info = documents[0]
            if info.flag_bits & 1 or info.file_size > _MAX_DOCX_XML_BYTES:
                raise ValueError("DOCX 文档 XML 无效或超过安全上限")
            with archive.open(info) as stream:
                xml = stream.read(_MAX_DOCX_XML_BYTES + 1)
            if len(xml) > _MAX_DOCX_XML_BYTES:
                raise ValueError("DOCX 文档 XML 超过安全上限")
            root = ET.fromstring(xml)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ET.ParseError, OSError, RuntimeError,
            EOFError, NotImplementedError, zlib.error) as exc:
        raise ValueError("DOCX 文件损坏或格式无效") from exc

    def paragraph(node: ET.Element) -> str:
        parts = []
        for item in node.iter():
            if item.tag == _WORD_NS + "t":
                parts.append(item.text or "")
            elif item.tag == _WORD_NS + "tab":
                parts.append("\t")
            elif item.tag in {_WORD_NS + "br", _WORD_NS + "cr"}:
                parts.append("\n")
        return "".join(parts).strip()

    def heading_level(node: ET.Element) -> int | None:
        properties = node.find(_WORD_NS + "pPr")
        if properties is None:
            return None
        style = properties.find(_WORD_NS + "pStyle")
        value = style.attrib.get(_WORD_NS + "val", "") if style is not None else ""
        match = re.fullmatch(r"(?i)(?:heading|标题)\s*([1-6])", value)
        if match:
            return int(match.group(1))
        outline = properties.find(_WORD_NS + "outlineLvl")
        if outline is not None:
            try:
                level = int(outline.attrib[_WORD_NS + "val"])
                if 0 <= level <= 5:
                    return level + 1
            except (KeyError, ValueError):
                pass
        return None

    body = root.find(_WORD_NS + "body")
    if body is None:
        raise ValueError("DOCX 缺少正文")
    output = []
    for child in body:
        if child.tag == _WORD_NS + "p":
            value = paragraph(child)
            if value:
                level = heading_level(child)
                output.append(("#" * level + " " + value) if level else value)
        elif child.tag == _WORD_NS + "tbl":
            rows = []
            for row in child.findall(_WORD_NS + "tr"):
                cells = []
                for cell in row.findall(_WORD_NS + "tc"):
                    value = " / ".join(filter(None, (paragraph(p) for p in cell.findall(_WORD_NS + "p"))))
                    cells.append(re.sub(r"\s+", " ", value).strip())
                if any(cells):
                    rows.append(cells)
            columns = len(rows[0]) if rows else 0
            markdown_table = (len(rows) > 1 and columns > 1
                              and all(len(row) == columns for row in rows)
                              and all("|" not in cell for row in rows for cell in row)
                              and all(cell for cell in rows[0]))
            if markdown_table:
                output.append("| " + " | ".join(rows[0]) + " |")
                output.append("| " + " | ".join("---" for _ in range(columns)) + " |")
                output.extend("| " + " | ".join(row) + " |" for row in rows[1:])
            else:
                output.extend(" | ".join(row) for row in rows)
            if rows:
                output.append("")

    # Word stores many JSON examples as styled paragraphs instead of code fences.
    # Only fence sequences that the standard JSON decoder confirms are complete objects.
    marked = []
    index = 0
    decoder = json.JSONDecoder()
    while index < len(output):
        if not output[index].lstrip().startswith("{"):
            marked.append(output[index])
            index += 1
            continue
        parts = []
        found = False
        for end_index in range(index, min(index + 200, len(output))):
            line = output[end_index]
            if end_index > index and (line.startswith("#") or line.startswith("|")
                                      or line.startswith("```")):
                break
            parts.append(line)
            candidate = "\n".join(parts)
            try:
                value, consumed = decoder.raw_decode(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and not candidate[consumed:].strip():
                marked.extend(("```json", candidate, "```"))
                index = end_index + 1
                found = True
                break
        if not found:
            marked.append(output[index])
            index += 1
    text = "\n".join(marked)
    if len(text.encode("utf-8")) > _MAX_DOCX_TEXT_BYTES:
        raise ValueError("DOCX 提取文本超过 2 MiB")
    if not text.strip():
        raise ValueError("DOCX 中没有可读取的正文")
    return text


def _source(filename: str) -> str:
    return str(filename).strip() or Path(str(filename)).name or "protocol.md"


def _json_blocks(text: str) -> list[dict[str, Any]]:
    """Return complete JSON objects from fenced blocks with line and heading context."""
    blocks: list[dict[str, Any]] = []
    heading = ""
    lines = text.splitlines()
    in_fence = False
    fence_start = 0
    buffer: list[str] = []
    for number, line in enumerate(lines, 1):
        if not in_fence:
            match = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if match:
                heading = match.group(2).strip()
            if re.match(r"^\s*```", line):
                in_fence, fence_start, buffer = True, number, []
        else:
            if re.match(r"^\s*```", line):
                in_fence = False
                raw = "\n".join(buffer)
                # Preserve offsets while removing full-line JSONC comments.
                cleaned = re.sub(r"(?m)^([ \t]*)//[^\r\n]*", lambda m: " " * len(m.group(0)), raw)
                cleaned = re.sub(r"\{[ \t]*\.\.\.[ \t]*\}", "{}", cleaned)
                cleaned = re.sub(r",[ \t]*\.\.\.[ \t]*", "", cleaned)
                cleaned = re.sub(r"\.\.\.[ \t]*,", "", cleaned)
                cleaned = re.sub(r",[ \t]*([}\]])", r"\1", cleaned)
                decoder = json.JSONDecoder()
                cursor = 0
                while cursor < len(cleaned):
                    nonspace = re.search(r"\S", cleaned[cursor:])
                    if nonspace is None:
                        break
                    cursor += nonspace.start()
                    start = cleaned.find("{", cursor)
                    if start < 0:
                        break
                    try:
                        value, end = decoder.raw_decode(cleaned, start)
                    except json.JSONDecodeError:
                        cursor = start + 1
                        continue
                    if isinstance(value, dict) and value:
                        line = fence_start + 1 + raw.count("\n", 0, start)
                        blocks.append({"value": value, "line": line, "heading": heading,
                                       "raw": raw, "objectRaw": raw[start:end]})
                    cursor = end
            else:
                buffer.append(line)
    return blocks


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    return result


def _line_source(source: str, line: int) -> str:
    return f"{Path(source).name} 行 {line}"


def _split_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _markdown_tables(lines: list[str]) -> list[dict[str, Any]]:
    tables = []
    index = 0
    while index + 1 < len(lines):
        if ("|" not in lines[index] or "|" not in lines[index + 1]
                or not re.fullmatch(r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*", lines[index + 1])):
            index += 1
            continue
        headers = _split_table_row(lines[index])
        rows = []
        row_index = index + 2
        while row_index < len(lines) and "|" in lines[row_index] and lines[row_index].strip():
            cells = _split_table_row(lines[row_index])
            if len(cells) == len(headers):
                rows.append({"cells": cells, "line": row_index + 1})
            row_index += 1
        tables.append({"headers": headers, "rows": rows, "line": index + 1})
        index = row_index
    return tables


def _scope_for_heading(heading: str) -> str:
    match = _COMMAND.search(heading)
    if match:
        return match.group(1)
    if any(term in heading for term in ("通用字段", "全局结果码", "全局错误码")):
        return "common"
    return "common"


def _explicit_command_headings(text: str) -> str:
    """Associate a Chinese interface heading with its own explicit JSON cmd only."""
    lines = text.splitlines()
    headings = []
    fenced = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        match = None if fenced else re.match(r"^(#{1,6})\s+(.+)$", line)
        if match:
            headings.append((index, len(match[1]), match[2]))
    group_depth = None
    for pos, (start, depth, title) in enumerate(headings):
        if group_depth is not None and depth <= group_depth:
            group_depth = None
        if re.search(r"(?:指令|事件)类?接口列表", title):
            group_depth = depth
            continue
        if group_depth is None or depth <= group_depth or _COMMAND.search(title):
            continue
        # A parent chapter containing several interfaces must not become an interface.
        end = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
        section = "\n".join(lines[start + 1:end])
        names = set(re.findall(r'"cmd"\s*:\s*"([A-Za-z][A-Za-z0-9_]*)"', section))
        if len(names) == 1 and _COMMAND.fullmatch(next(iter(names))):
            lines[start] += " " + next(iter(names))
    return "\n".join(lines)


def _column(headers: list[str], pattern: str) -> int | None:
    return next((index for index, header in enumerate(headers) if re.search(pattern, header, re.I)), None)


def _bool_required(value: str) -> bool | None:
    if value.strip() in {"是", "必填", "必须", "required"}:
        return True
    if value.strip() in {"否", "非必填", "可选", "optional"}:
        return False
    return None


def _extract_details(source: str, text: str, issues: list[dict[str, Any]]) -> dict[str, Any]:
    lines = text.splitlines()
    topics = {key: {"value": "", "source": ""} for key in _TOPIC_KEYS}
    topic_pattern = re.compile(r"[A-Za-z0-9_#$+{}.-]+(?:/[A-Za-z0-9_#$+{}.-]+)+")
    topic_heading = False
    topic_section_start = 0
    unknown_topic_candidates = []
    current_scope = "common"
    flow = ""
    for line_no, line in enumerate(lines, 1):
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading:
            current_scope = _scope_for_heading(heading.group(1))
            flow = ""
            topic_heading = bool(re.search(r"topic|主题", heading.group(1), re.I))
            topic_section_start = line_no if topic_heading else 0
        direction = re.search(r"(平台|设备)\s*(?:->|→)\s*(平台|设备)", line)
        if direction and direction[1] != direction[2]:
            flow = direction[1]
        explicit_topic_line = bool(re.search(r"\btopic\b|主题", line, re.I))
        if not topic_heading and not explicit_topic_line:
            continue
        context_start = max(0, line_no - 6)
        if topic_heading:
            for prior in range(line_no - 2, max(topic_section_start - 2, -1), -1):
                if re.match(r"^\s*(?:\d+[.)、]|[-*])\s+", lines[prior]):
                    context_start = prior
                    break
        context = " ".join(lines[context_start:line_no])
        for match in topic_pattern.finditer(line):
            value = match.group(0).rstrip(".,:;，。；")
            if not value:
                continue
            command_request = re.search(r"下行.{0,12}(?:指令|命令)|(?:指令|命令).{0,12}下行|command.{0,12}request|request.{0,12}command", context, re.I)
            command_response = re.search(r"设备.{0,12}(?:上行|应答|响应|回复)|(?:指令|命令).{0,8}(?:应答|响应|回复)|command.{0,12}(?:response|reply)", context, re.I)
            event_request = re.search(r"上行.{0,12}事件|事件.{0,12}(?:上报|上行)|event.{0,12}(?:request|report|publish)", context, re.I)
            event_response = re.search(r"平台.{0,12}(?:下行|应答|响应|回复)|事件.{0,8}(?:应答|响应|回复)|event.{0,12}(?:response|reply)", context, re.I)
            if flow and current_scope != "common":
                key = ("eventRequest" if flow == "设备" else "eventResponse") if current_scope in _EVENTS else ("commandRequest" if flow == "平台" else "commandResponse")
            elif event_response and re.search(r"事件|event", context, re.I):
                key = "eventResponse"
            elif event_request:
                key = "eventRequest"
            elif command_response:
                key = "commandResponse"
            elif command_request:
                key = "commandRequest"
            else:
                unknown_topic_candidates.append(_line_source(source, line_no))
                continue
            if not topics[key]["value"]:
                topics[key] = {"value": value, "source": _line_source(source, line_no)}
    if unknown_topic_candidates:
        issues.append({"message": "已发现 Topic 模板，但文档上下文未明确其用途，未映射：" + ", ".join(dict.fromkeys(unknown_topic_candidates)),
                       "source": "; ".join(dict.fromkeys(unknown_topic_candidates)), "status": "unknown"})

    request_parameters: list[dict[str, Any]] = []
    response_parameters: list[dict[str, Any]] = []
    result_codes: list[dict[str, Any]] = []
    headings: list[tuple[int, str]] = []
    for line_no, line in enumerate(lines, 1):
        match = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if match:
            headings.append((line_no, match.group(1).strip()))

    def heading_at(line_no: int) -> str:
        return next((title for start, title in reversed(headings) if start <= line_no), "")

    tables = _markdown_tables(lines)
    for table in tables:
        headers = table["headers"]
        heading = heading_at(table["line"])
        normalized = [re.sub(r"\s+", "", item).casefold() for item in headers]
        first = normalized[0] if normalized else ""
        code_col = _column(headers, r"^\s*code\s*$|代码")
        meaning_col = _column(headers, r"含义|信息|说明|描述")
        if code_col is not None and meaning_col is not None:
            scope = _scope_for_heading(heading)
            for row in table["rows"]:
                code, meaning = row["cells"][code_col], row["cells"][meaning_col]
                if code and meaning and re.fullmatch(r"[0-9]{5,6}(?:\s*[~～-]\s*[0-9]{5,6})?", code):
                    result_codes.append({"scope": scope, "code": code, "meaning": meaning,
                                         "source": _line_source(source, row["line"])})
            continue
        name_col = _column(headers, r"参数名|字段名|^\s*参数\s*$|^\s*字段\s*$|^\s*name\s*$")
        type_col = _column(headers, r"类型|^\s*type\s*$")
        description_col = _column(headers, r"说明|描述|含义|^\s*备注\s*$")
        note_col = _column(headers, r"^\s*备注\s*$")
        required_col = _column(headers, r"必须|必填|required")
        if name_col is None or type_col is None or description_col is None:
            if any(term in heading for term in ("参数", "字段", "结果码", "错误码")) and table["rows"]:
                issues.append({"message": f"表格结构无法可靠解析，已跳过：{heading or '未命名章节'}",
                               "source": _line_source(source, table["line"]), "status": "unknown"})
            continue
        scope = _scope_for_heading(heading)
        preceding = " ".join(lines[max(0, table["line"] - 4):table["line"] - 1])
        response_table = scope != "common" and bool(re.search(r"应答|响应|返回", preceding))
        for row in table["rows"]:
            cells = row["cells"]
            name = cells[name_col]
            if not name:
                continue
            description = cells[description_col]
            if note_col is not None and note_col != description_col and cells[note_col]:
                description = f"{description}；备注：{cells[note_col]}" if description else cells[note_col]
            param = {"scope": scope, "name": name, "type": cells[type_col],
                     "required": _bool_required(cells[required_col]) if required_col is not None else None,
                     "description": description, "source": _line_source(source, row["line"])}
            if scope == "common":
                if name.casefold() == "code":
                    response_parameters.append(param)
                    if param["required"] is False and re.search(r"必须|必需", param["description"]):
                        issues.append({"message": "通用 code 字段表格标为非必填，但备注要求应答必须携带；需确认。",
                                       "source": param["source"], "status": "conflict"})
                else:
                    request_parameters.append(dict(param))
                    response_parameters.append(dict(param))
            elif response_table:
                response_parameters.append(param)
            else:
                request_parameters.append(param)

    # Capture explicit special-code prose not represented as a Markdown table.
    current_heading = ""
    in_special_codes = False
    for line_no, line in enumerate(lines, 1):
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading:
            current_heading = heading.group(1).strip()
            in_special_codes = False
        if re.search(r"特殊(?:结果|错误)码", line):
            in_special_codes = True
        scope = _scope_for_heading(current_heading)
        if not in_special_codes or not re.search(r"\d{5,6}", line):
            continue
        if "|" in line:
            continue
        for match in re.finditer(r"(?<!\d)(\d{5,6})(?!\d)\s*[:：]?\s*([^/|；;，,]+)?", line):
            meaning = (match.group(2) or "").strip(" `。；;，,:：")
            if meaning:
                result_codes.append({"scope": scope, "code": match.group(1), "meaning": meaning,
                                     "source": _line_source(source, line_no)})

    # Topics, parameters and codes must be grounded in source text; missing entries remain blank.
    if any(not item["value"] for item in topics.values()):
        missing = [key for key, item in topics.items() if not item["value"]]
        issues.append({"message": "Topic 模板未能从文档中完整提取：" + ", ".join(missing),
                       "source": source, "status": "unknown"})
    return {"topics": topics, "requestParameters": request_parameters,
            "responseParameters": response_parameters, "resultCodes": result_codes}


def extract_protocol_document(source_reference: str, text: str | bytes) -> dict[str, Any]:
    """Extract a review draft from UTF-8 text or a locally supplied DOCX archive."""
    source = _source(source_reference)
    suffix = Path(source).suffix.lower()
    preview = None
    if suffix == ".doc":
        raise ValueError("旧版 .doc 无法可靠离线解析；请另存为 .docx 后导入")
    if isinstance(text, bytes):
        if suffix != ".docx":
            raise ValueError("仅支持 .docx 二进制文档")
        text = _docx_text(text)
        preview = text
    elif suffix == ".docx":
        raise ValueError("DOCX 文档内容无效；请使用 .docx 文件导入")
    if not isinstance(text, str) or "MQTT" not in text[:500].upper():
        raise ValueError("首版只支持含 MQTT 标识的 Markdown 协议文档")
    from automation.protocol_interface_import import extract_interfaces
    structured = extract_interfaces(source, text)
    if structured is not None:
        if preview is not None:
            structured["documentPreview"] = preview
        return structured
    normalized = _explicit_command_headings(text)
    if normalized != text:
        text = normalized
        preview = text
    overseas = "海外锁" in text[:500]
    blocks = _json_blocks(text)
    commands = list(dict.fromkeys(match.group(1) for match in _COMMAND.finditer(text)))
    issues: list[dict[str, Any]] = []
    fields: dict[str, Any] = {
        "adapterId": "overseas-lock-mqtt" if overseas else "",
        "transport": "mqtt",
        "displayName": "海外锁 MQTT 协议" if overseas else "待确认 MQTT 协议",
        "version": (re.findall(r"(?i)\bV(\d+(?:\.\d+){1,2})", text)[-1] if re.findall(r"(?i)\bV(\d+(?:\.\d+){1,2})", text) else "unknown"),
        "requestSchema": _schema({
            "serialNo": {"type": "string"}, "uuid": {"type": "string"},
            "cmd": {"type": "string", "enum": commands}, "data": {}, "time": {"type": "integer"}, "sign": {"type": "string"},
        }, ["serialNo", "uuid", "cmd"]),
        "responseSchema": _schema({
            "serialNo": {"type": "string"}, "uuid": {"type": "string"},
            "cmd": {"type": "string", "enum": commands}, "code": {"type": "string"}, "data": {}, "time": {"type": "integer"}, "sign": {"type": "string"},
        }, ["serialNo", "uuid", "cmd", "code"]),
        "commands": commands,
        "features": [],
        "testCandidates": [],
        "issues": issues,
    }
    evidence_source = f"{source} §协议概述/消息格式"
    evidence = {key: {"status": "confirmed", "source": evidence_source} for key in
                ("adapterId", "transport", "displayName", "version", "requestSchema", "responseSchema")}
    if fields["version"] == "unknown":
        evidence["version"] = {"status": "unknown", "source": evidence_source}
    if not overseas:
        for key in ("adapterId", "displayName", "requestSchema", "responseSchema"):
            evidence[key] = {"status": "unknown", "source": evidence_source}

    for match in re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", text):
        title = match.group(1).strip()
        cmd = _COMMAND.search(title)
        if cmd:
            fields["features"].append({"id": cmd.group(1), "label": title, "command": cmd.group(1), "source": f"{source} 行 {text.count(chr(10), 0, match.start()) + 1}"})
            fields["testCandidates"].append({"title": title, "command": cmd.group(1),
                                              "source": f"{source} 行 {text.count(chr(10), 0, match.start()) + 1}",
                                              "status": "review_required", "executable": False})

    # Document and implementation disagree on serialNo length, paging origin, and error codes.
    for pattern, issue in [
        (r"serialNo.{0,30}(?:≤|不超过).{0,8}32", "serialNo 文档允许至多 32 位；当前实现限制为 10 位"),
        (r"从\s*0\s*开始", "getPermission 文档称 page 从 0 开始；返回示例 page=1，页码语义冲突"),
        (r"20000\|缺少必填|20000[^\n]{0,10}缺少必填", "错误码表同时出现 20000 与 200000，需确认"),
    ]:
        m = re.search(pattern, text)
        if m:
            issues.append({"message": issue, "source": f"{source} 行 {text.count(chr(10), 0, m.start()) + 1}", "status": "conflict"})
    # Preserve broader codes where one chapter says 20000 and another uses 200000.
    if re.search(r"20000[^0-9]", text) and re.search(r"200000", text):
        if not any("20000" in item["message"] for item in issues):
            issues.append({"message": "文档错误码存在 20000 与 200000 写法差异，按章节复核", "source": source, "status": "conflict"})
    mqtt_details = _extract_details(source, text, issues)
    common_data = next((item for item in mqtt_details["requestParameters"]
                        if item["scope"] == "common" and item["name"].casefold() == "data"), None)
    optional_data = next((index for index, line in enumerate(text.splitlines(), 1)
                          if re.search(r"data.{0,40}(?:不传|省略|可选|为空|空)", line, re.I)), None)
    if common_data and common_data["required"] is True and optional_data:
        issues.append({
            "message": "通用字段表将 data 标为必填，但 getConfig 说明允许 data 不传或为空；需按命令确认，未改写 required。",
            "source": f"{common_data['source']}; {_line_source(source, optional_data)}",
            "status": "conflict",
        })
    topic_sources = [item["source"] for item in mqtt_details["topics"].values() if item["source"]]
    common_sources = [item["source"] for item in mqtt_details["requestParameters"] + mqtt_details["responseParameters"]
                      if item["scope"] == "common"]
    code_sources = [item["source"] for item in mqtt_details["resultCodes"]]
    details_source = "; ".join(dict.fromkeys(topic_sources + common_sources[:1] + code_sources[:1])) or source
    details_complete = (
        all(item["value"] and item["source"] for item in mqtt_details["topics"].values())
        and bool(common_sources)
        and any(item["scope"] == "common" and item["name"].casefold() == "code"
                for item in mqtt_details["responseParameters"])
        and any(item["scope"] == "common" for item in mqtt_details["resultCodes"])
    )
    evidence["mqttDetails"] = {
        "status": "confirmed" if details_complete else "unknown",
        "source": details_source,
    }
    for index, issue in enumerate(issues, 1):
        status = issue.get("status")
        if status in {"conflict", "unknown"}:
            key = "documentConflict" if status == "conflict" else "documentUnknown"
            evidence[f"{key}.{index}"] = {"status": status, "source": issue["source"],
                                           "conflictDetails": issue["message"]}

    examples: list[dict[str, Any]] = []
    # Only pair a request block with a later explicit reply block for the same command.
    used_replies: set[int] = set()
    for i, block in enumerate(blocks):
        req = block["value"]
        cmd = req.get("cmd")
        if not isinstance(cmd, str) or cmd in _DANGEROUS or cmd in _EVENTS:
            continue
        if "code" in req:
            continue
        for reply_index in range(i + 1, len(blocks)):
            if reply_index in used_replies:
                continue
            reply = blocks[reply_index]
            value = reply["value"]
            if value.get("cmd") != cmd:
                continue
            if "code" not in value:
                continue
            # Refuse unresolved placeholders and responses without an explicit result code.
            if "..." in reply["objectRaw"] or "..." in block["objectRaw"]:
                break
            examples.append({
                "title": f"{cmd} 文档示例（行 {block['line']}）",
                "request": req,
                "expectedResponse": value,
                "expectedStatus": "success" if value.get("code") == "000000" else "unknown",
                "source": f"{source} 行 {block['line']} / {reply['line']}",
                "executable": False,
            })
            used_replies.add(reply_index)
            break

    fields["mqttDetails"] = mqtt_details
    for feature in fields["features"]:
        cmd = feature["command"]
        feature["documentExamples"] = {
            side: [{"value": block["value"], "source": _line_source(source, block["line"])}
                   for block in blocks if block["value"].get("cmd") == cmd
                   and ("code" in block["value"]) == (side == "response")]
            for side in ("request", "response")
        }
        own_codes = [row for row in mqtt_details["resultCodes"] if row["scope"] == cmd]
        own_values = {row["code"] for row in own_codes}
        feature["resultCodes"] = own_codes + [
            row for row in mqtt_details["resultCodes"]
            if row["scope"] == "common" and row["code"] not in own_values]
        if cmd == "breakLink":
            feature["interfaceType"] = "主动上报"
        elif cmd in _EVENTS:
            # This editor cannot yet represent both an incoming event and its outgoing ACK.
            # Keep both source examples and require review rather than invert the device flow.
            evidence[f"documentUnknown.event.{cmd}"] = {
                "status": "unknown", "source": feature["source"],
                "conflictDetails": f"{cmd} 为设备发起事件并由平台回复，请核对收发方向；当前收发框保留原文请求与回复。"}
    result = {"sourceReference": source, "fields": fields, "fieldEvidence": evidence,
              "examples": examples, "issues": issues}
    if preview is not None:
        result["documentPreview"] = preview
    return result


def parse_protocol_document(source_reference: str, text: str) -> dict[str, Any]:
    """Alias retained as the concise public entry point."""
    return extract_protocol_document(source_reference, text)
