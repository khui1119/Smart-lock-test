from __future__ import annotations

import html
import json
from datetime import datetime
from typing import Any

import mqtt_protocol as protocol
from automation.reporting import REPORT_ROOT


def _markdown(payload: dict[str, Any]) -> str:
    record = payload["record"]
    title = "蓝牙性能测试报告" if record.get("kind") == "ble-performance" else "WiFi性能测试报告"
    summary = record.get("summary") or {}
    config = record.get("config") or {}
    lines = [
        f"# {title}",
        "",
        f"- 生成时间：{payload['generatedAt']}",
        f"- 测试类型：{record.get('testType', '')}",
        f"- 状态：{record.get('status', '')}",
        f"- 命令：`{record.get('command', '')}`",
        f"- 测试场景：{config.get('scenario') or '未填写'}",
        "",
        "## 参数",
        "",
        "```json",
        json.dumps(config, ensure_ascii=False, indent=2),
        "```",
        "",
        "## 汇总",
        "",
        "```json",
        json.dumps(summary, ensure_ascii=False, indent=2),
        "```",
        "",
        "## 原始输出",
        "",
        "```text",
        "\n".join(record.get("rawOutput") or []),
        "```",
        "",
    ]
    return "\n".join(lines)


def _html(payload: dict[str, Any]) -> str:
    record = payload["record"]
    title = "蓝牙性能测试报告" if record.get("kind") == "ble-performance" else "WiFi性能测试报告"
    config = json.dumps(record.get("config") or {}, ensure_ascii=False, indent=2)
    summary = json.dumps(record.get("summary") or {}, ensure_ascii=False, indent=2)
    raw_output = "\n".join(record.get("rawOutput") or [])
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{max-width:1100px;margin:32px auto;padding:0 20px;font-family:Segoe UI,Microsoft YaHei,sans-serif;color:#182230}}pre{{padding:14px;border-radius:8px;background:#f1f4f8;white-space:pre-wrap}}dl{{display:grid;grid-template-columns:130px 1fr;gap:8px}}dt{{font-weight:700}}</style></head>
<body><h1>{title}</h1><dl>
<dt>生成时间</dt><dd>{html.escape(payload['generatedAt'])}</dd>
<dt>测试类型</dt><dd>{html.escape(str(record.get('testType', '')))}</dd>
<dt>状态</dt><dd>{html.escape(str(record.get('status', '')))}</dd>
<dt>执行命令</dt><dd><code>{html.escape(str(record.get('command', '')))}</code></dd>
<dt>测试场景</dt><dd>{html.escape(str((record.get('config') or {}).get('scenario') or '未填写'))}</dd>
</dl><h2>参数</h2><pre>{html.escape(config)}</pre><h2>汇总</h2><pre>{html.escape(summary)}</pre><h2>原始输出</h2><pre>{html.escape(raw_output)}</pre></body></html>"""


def save_performance_report(body: dict[str, Any]) -> dict[str, Any]:
    record = body.get("record")
    if not isinstance(record, dict) or record.get("kind") not in {"wifi-performance", "ble-performance"}:
        raise protocol.ProtocolError("性能报告记录格式错误")
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {"generatedAt": datetime.now().isoformat(timespec="seconds"), "record": record}
    prefix = "ble_performance" if record.get("kind") == "ble-performance" else "wifi_performance"
    json_path = REPORT_ROOT / f"{prefix}_{stamp}.json"
    markdown_path = REPORT_ROOT / f"{prefix}_{stamp}.md"
    html_path = REPORT_ROOT / f"{prefix}_{stamp}.html"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown_path.write_text(_markdown(payload), encoding="utf-8")
    html_path.write_text(_html(payload), encoding="utf-8")
    markdown_path.chmod(0o444)
    html_path.chmod(0o444)
    return {
        "ok": True,
        "json": str(json_path),
        "markdown": str(markdown_path),
        "html": str(html_path),
        "viewUrl": f"/reports/{html_path.name}",
        "readOnly": True,
    }
