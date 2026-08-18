"""Compact, consistent real-time log formatting for MQTT performance tests."""

from __future__ import annotations

import json
from typing import Any


_MESSAGE_CATEGORIES = {
    "发送", "接收", "超时", "超时后接收", "迟到", "重复",
    "未知回复", "串包", "异常回复", "发布失败", "消息",
}


def compact_value(value: Any, max_chars: int = 160) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return f"{text[:max_chars]}…（省略{omitted}字符）"


def mqtt_log(category: str, **fields: Any) -> str:
    if category in _MESSAGE_CATEGORIES:
        fields = {
            "指令": fields.get("指令") or "-",
            "cmd": fields.get("cmd") or fields.get("实际cmd") or fields.get("预期cmd") or "-",
            "serialNo": fields.get("serialNo") or "-",
        }
    parts = [
        f"{name}={value}"
        for name, value in fields.items()
        if value is not None and value != ""
    ]
    suffix = " | ".join(parts)
    return f"[MQTT][{category}] {suffix}".rstrip()
