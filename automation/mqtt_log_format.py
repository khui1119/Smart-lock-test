"""Compact, consistent real-time log formatting for MQTT performance tests."""

from __future__ import annotations

import json
from typing import Any


def compact_value(value: Any, max_chars: int = 160) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return f"{text[:max_chars]}…（省略{omitted}字符）"


def mqtt_log(category: str, **fields: Any) -> str:
    parts = [
        f"{name}={value}"
        for name, value in fields.items()
        if value is not None and value != ""
    ]
    suffix = " | ".join(parts)
    return f"[MQTT][{category}] {suffix}".rstrip()
