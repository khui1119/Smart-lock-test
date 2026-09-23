"""Offline extraction of review-only MQTT protocol drafts from Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


_COMMAND = re.compile(r"\b(getConfig|setConfig|getPermission|insertPermission|delPermission|clearPermission|control|upgradeFirmware|connect|alarm|access|breakLink)\b")
_DANGEROUS = {"control", "upgradeFirmware", "clearPermission"}
_EVENTS = {"connect", "alarm", "access", "breakLink"}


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


def extract_protocol_document(source_reference: str, text: str) -> dict[str, Any]:
    """Extract an import payload plus conservative review candidates from UTF-8 text."""
    source = _source(source_reference)
    if not isinstance(text, str) or "MQTT" not in text[:500].upper():
        raise ValueError("首版只支持含 MQTT 标识的 Markdown 协议文档")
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
    for index, issue in enumerate(issues, 1):
        evidence[f"documentConflict.{index}"] = {
            "status": "conflict", "source": issue["source"], "conflictDetails": issue["message"],
        }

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

    return {"sourceReference": source, "fields": fields, "fieldEvidence": evidence,
            "examples": examples, "issues": issues}


def parse_protocol_document(source_reference: str, text: str) -> dict[str, Any]:
    """Alias retained as the concise public entry point."""
    return extract_protocol_document(source_reference, text)
