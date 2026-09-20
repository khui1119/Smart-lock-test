from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import ble_protocol
import mqtt_protocol as protocol
from automation.ble_profiles import ble_firmware_target
from automation.runtime_paths import data_path
from automation.result_diagnostics import (
    RESULT_CATEGORIES, category_summary_text, result_category,
    result_diagnostic_text, summarize_results,
)


REPORT_ROOT = data_path("reports")

FIRMWARE_VERSION_FIELDS = ("version", "subVersion1", "subVersion2")
BLE_FIRMWARE_QUERY_CASES = {
    "devInfo.queryVersion",
    "devInfo.querySubVersion",
    "devInfo.querySubVersion2",
    "devInfo.queryFirmwareSummary",
}


def _report_model_id(records: list[dict[str, Any]]) -> str:
    for record in records:
        if not isinstance(record, dict):
            continue
        resolution = record.get("profileEvidence")
        if not isinstance(resolution, dict):
            eligibility = record.get("eligibility")
            if isinstance(eligibility, dict):
                resolution = eligibility.get("profileEvidence") or eligibility
        if not isinstance(resolution, dict):
            resolution = {}
        profile = resolution.get("profile")
        if isinstance(profile, dict) and (profile.get("modelId") or profile.get("profileId")):
            return str(profile.get("modelId") or profile.get("profileId"))
        if record.get("modelId"):
            return str(record["modelId"])
    return ""


def firmware_version_labels(report: dict[str, Any]) -> dict[str, str]:
    """Return user-facing version labels for the model recorded in a report."""
    defaults = {
        "version": "前锁固件版本",
        "subVersion1": "后锁固件版本",
        "subVersion2": "WiFi 固件版本",
    }
    records = report.get("records") or []
    if not isinstance(records, list):
        return defaults
    model_id = _report_model_id(records)
    if not model_id:
        return defaults
    for field, resource_type in (
        ("version", 0),
        ("subVersion1", 2),
        ("subVersion2", 1),
    ):
        target = ble_firmware_target(resource_type, model_id)
        if target:
            defaults[field] = f"{target.label}版本"
    return defaults


def _ble_tlv_version(tlv: dict[str, Any]) -> str:
    value_text = str(tlv.get("valueText") or "").strip()
    if value_text:
        return value_text
    value_hex = str(tlv.get("valueHex") or "").replace(" ", "")
    try:
        return bytes.fromhex(value_hex).decode("utf-8").strip("\x00 ")
    except (ValueError, UnicodeDecodeError):
        return ""


def extract_firmware_versions(records: list[dict[str, Any]]) -> dict[str, str]:
    versions = {field: "" for field in FIRMWARE_VERSION_FIELDS}
    for record in records:
        if not isinstance(record, dict):
            continue
        for step in mqtt_timeline_steps(record):
            if step.get("kind") != "mqtt":
                continue
            sent = step.get("sent")
            sent_payload = sent.get("payload") if isinstance(sent, dict) else None
            request_cmd = sent_payload.get("cmd") if isinstance(sent_payload, dict) else None
            if request_cmd != "getConfig":
                continue
            received = step.get("received")
            if not isinstance(received, list):
                continue
            for item in received:
                reply_payload = item.get("payload") if isinstance(item, dict) else None
                if not isinstance(reply_payload, dict):
                    continue
                if (
                    reply_payload.get("cmd") != "getConfig"
                    or reply_payload.get("code") != protocol.SUCCESS_CODE
                ):
                    continue
                data = reply_payload.get("data")
                if not isinstance(data, dict):
                    continue
                sys_info = data.get("sysInfo")
                source = sys_info if isinstance(sys_info, dict) else data
                for field in FIRMWARE_VERSION_FIELDS:
                    value = source.get(field)
                    if value is not None and str(value).strip():
                        versions[field] = str(value).strip()
    model_id = _report_model_id(records)
    ble_tags = {}
    for field, resource_type in (("version", 0), ("subVersion1", 2), ("subVersion2", 1)):
        target = ble_firmware_target(resource_type, model_id)
        if target:
            ble_tags[target.version_tag.upper()] = field
    for record in records:
        if not isinstance(record, dict) or record.get("caseId") not in BLE_FIRMWARE_QUERY_CASES:
            continue
        received = record.get("received")
        if not isinstance(received, list):
            continue
        for item in received:
            payload = item.get("payload") if isinstance(item, dict) else None
            if not isinstance(payload, dict):
                continue
            if str(payload.get("command") or "").upper() != "0X01":
                continue
            if str(payload.get("status") or "").upper() != "0X00":
                continue
            tlvs = payload.get("tlv")
            if not isinstance(tlvs, list):
                continue
            for tlv in tlvs:
                if not isinstance(tlv, dict):
                    continue
                field = ble_tags.get(str(tlv.get("tag") or "").upper())
                value = _ble_tlv_version(tlv)
                if field and value:
                    versions[field] = value
    return versions


def report_firmware_versions(report: dict[str, Any]) -> dict[str, str]:
    records = report.get("records") or []
    versions = extract_firmware_versions(records) if isinstance(records, list) else {
        field: "" for field in FIRMWARE_VERSION_FIELDS
    }
    saved = report.get("firmwareVersions")
    if isinstance(saved, dict):
        for field in FIRMWARE_VERSION_FIELDS:
            value = saved.get(field)
            if value is not None and str(value).strip():
                versions[field] = str(value).strip()
    return versions


def save_report(body: dict[str, Any]) -> dict[str, Any]:
    records = body.get("records") or []
    summary = body.get("summary") or {}
    report_protocol = body.get("protocol") or "mqtt"
    report_suite = str(body.get("suite") or "").strip()
    if not isinstance(records, list):
        raise protocol.ProtocolError("报告 records 必须是数组")

    records = [{**record, "resultCategory": result_category(record)} for record in records]
    summary = {**summary, **summarize_results(records, summary.get("total", 0))}
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = report_protocol if report_protocol in {"ble", "consistency"} else "mqtt"
    json_path = REPORT_ROOT / f"{prefix}_report_{stamp}.json"
    md_path = REPORT_ROOT / f"{prefix}_report_{stamp}.md"
    html_path = REPORT_ROOT / f"{prefix}_report_{stamp}.html"
    payload = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "protocol": report_protocol,
        "suite": report_suite,
        "firmwareVersions": extract_firmware_versions(records),
        "firmwareVersionLabels": firmware_version_labels({"records": records}),
        "summary": summary,
        "records": records,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(payload), encoding="utf-8")
    html_path.write_text(render_html_report(payload), encoding="utf-8")
    md_path.chmod(0o444)
    html_path.chmod(0o444)
    return {
        "ok": True,
        "markdown": str(md_path),
        "html": str(html_path),
        "viewUrl": f"/reports/{html_path.name}",
        "json": str(json_path),
        "readOnly": True,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    records = report.get("records") or []
    summary = {**summary, **summarize_results(records, summary.get("total", 0))}
    if report.get("protocol") == "ble":
        return render_ble_markdown_report(report)
    report_suite = str(report.get("suite") or "").strip()
    firmware_versions = report_firmware_versions(report)
    firmware_labels = firmware_version_labels(report)
    title = f"{report_suite}测试报告" if report_suite else "MQTT 协议自动化测试报告"
    lines = [
        f"# {title}",
        "",
        f"- 生成时间：{report.get('generatedAt', '')}",
        f"- 测试方案：{report_suite or 'MQTT 协议自动化'}",
        f"- {firmware_labels['version']}：{firmware_versions['version']}",
        f"- {firmware_labels['subVersion1']}：{firmware_versions['subVersion1']}",
        f"- {firmware_labels['subVersion2']}：{firmware_versions['subVersion2']}",
        f"- 总用例数：{summary.get('total', len(records))}",
        f"- 成功：{summary.get('passed', 0)}",
        f"- 失败：{summary.get('failed', 0)}",
        f"- 失败中未收到回复：{summary.get('noReply', 0)}",
        f"- 结果分类（各项互斥）：{category_summary_text(records)}",
        "",
        "## 目录",
        "",
    ]
    grouped = group_report_records(records)
    for group_index, (category, group_records) in enumerate(grouped, start=1):
        passed_count = sum(1 for _, record in group_records if record.get("status") == "成功")
        failed_count = sum(1 for _, record in group_records if record.get("status") == "失败")
        lines.extend([
            '<details class="report-directory-category">',
            (
                f"<summary><strong>{html_text(category)}</strong>（{len(group_records)} 条，"
                f'<span style="color:#12844a;font-weight:700">成功 {passed_count}</span>，'
                f'<span style="color:#bd2c22;font-weight:700">失败 {failed_count}</span>）</summary>'
            ),
            "<ul>",
        ])
        for case_number, (_, record) in enumerate(group_records, start=1):
            status = str(record.get("status") or "")
            status_color = "#12844a" if status == "成功" else "#bd2c22" if status == "失败" else "#667386"
            lines.append(
                f'<li><strong>用例 {case_number}：{html_text(record.get("name", ""))}</strong> '
                f'| <span style="color:{status_color};font-weight:700">{html_text(status)}</span> '
                f'| 原因：{html_text(report_reason(record))}</li>'
            )
        lines.extend(["</ul>", "</details>", ""])

    for group_index, (category, group_records) in enumerate(grouped, start=1):
        lines.extend([
            f'<a id="category-{group_index}"></a>',
            f"## {category}",
            "",
        ])
        for case_number, (_, record) in enumerate(group_records, start=1):
            reason = report_reason(record)
            lines.extend(
                [
                    f"### 用例 {case_number}：{record.get('name', '')}",
                    "",
                    f"- 结果：{markdown_status(record.get('status', ''))}",
                    f"- 成功/失败原因：{reason}",
                    f"- {result_diagnostic_text(record)}",
                    f"- 时间：{record.get('time', '')}",
                    f"- CMD：{record.get('cmd', '')}",
                    f"- UUID：{record.get('uuid', '')}",
                    f"- 型号判定：{profile_evidence_text(record)}",
                    f"- 耗时：{record.get('elapsedMs', '')} ms",
                    f"- 接收条数：{mqtt_timeline_received_count(record)}",
                    f"- MQTT 地址：{record.get('broker', {}).get('host', '')}:{record.get('broker', {}).get('port', '')}",
                    "",
                    "**完整执行流程（按实际顺序）**",
                    "",
                    "```text",
                    render_mqtt_timeline_text(record),
                    "```",
                ]
            )
            if record.get("error"):
                lines.extend(["**错误信息**", "", str(record["error"]), ""])
            lines.append("")
    return "\n".join(lines)


def group_report_records(records: list[dict[str, Any]]) -> list[tuple[str, list[tuple[int, dict[str, Any]]]]]:
    grouped: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, record in enumerate(records, start=1):
        category = str(record.get("category") or "未分类")
        grouped.setdefault(category, []).append((index, record))
    return list(grouped.items())


def markdown_status(status: Any) -> str:
    text = str(status or "")
    if text == "失败":
        return '<span style="display:inline-block;min-width:2.5em;white-space:nowrap;color:#bd2c22;font-weight:700">失败</span>'
    if text == "成功":
        return '<span style="display:inline-block;min-width:2.5em;white-space:nowrap;color:#12844a;font-weight:700">成功</span>'
    return text


def report_reason(record: dict[str, Any]) -> str:
    message = str(record.get("message") or "").strip()
    error = str(record.get("error") or "").strip()
    if message:
        return message
    if error:
        return error
    return "符合用例预期" if record.get("status") == "成功" else "未提供判定说明"


def profile_evidence_text(record: dict[str, Any]) -> str:
    eligibility = record.get("eligibility")
    if not isinstance(eligibility, dict):
        eligibility = {}
    resolution = record.get("profileEvidence")
    if not isinstance(resolution, dict):
        resolution = eligibility.get("profileEvidence")
    if not isinstance(resolution, dict):
        resolution = {}
    if not eligibility and (
        "sendAllowed" in resolution
        or "profileVersion" in resolution
        or "requiredCapabilities" in resolution
    ):
        eligibility = resolution
        nested_resolution = resolution.get("profileEvidence")
        if isinstance(nested_resolution, dict):
            resolution = nested_resolution
    profile = resolution.get("profile")
    if not isinstance(profile, dict):
        profile = {}
    model_id = (
        eligibility.get("modelId")
        or profile.get("modelId")
        or record.get("modelId")
        or "未识别"
    )
    version = (
        eligibility.get("profileVersion")
        or profile.get("version")
        or record.get("profileVersion")
        or "-"
    )
    source = eligibility.get("source") or resolution.get("source") or "-"
    status = eligibility.get("status") or resolution.get("status") or "-"
    result_statuses = eligibility.get("resultStatuses")
    if not isinstance(result_statuses, list):
        result_statuses = []
    reasons = eligibility.get("reasons")
    if not isinstance(reasons, list):
        reasons = []
    decisions = eligibility.get("capabilityDecisions")
    if not isinstance(decisions, list):
        decisions = []
    capability_text = "、".join(
        f"{item.get('capability')}={item.get('status')}"
        for item in decisions
        if isinstance(item, dict) and item.get("capability")
    )
    parts = [
        f"型号={model_id}",
        f"来源={source}",
        f"Profile版本={version}",
        f"判定={status}",
    ]
    if result_statuses:
        parts.append(
            f"结果状态={' + '.join(str(item) for item in result_statuses if item)}"
        )
    if capability_text:
        parts.append(f"Capability={capability_text}")
    if reasons:
        parts.append(f"原因={'；'.join(str(reason) for reason in reasons if reason)}")
    return "；".join(parts)


def mqtt_timeline_steps(record: dict[str, Any]) -> list[dict[str, Any]]:
    timeline = record.get("timeline")
    if isinstance(timeline, list) and timeline:
        return [step for step in timeline if isinstance(step, dict)]
    return [
        {
            "kind": "mqtt",
            "label": record.get("name") or record.get("cmd") or "MQTT 请求",
            "sent": record.get("sent") or {},
            "replyTopic": record.get("replyTopic") or "",
            "received": record.get("received") or [],
            "elapsedMs": record.get("elapsedMs") or 0,
            "error": record.get("error") or "",
        }
    ]


def mqtt_timeline_received_count(record: dict[str, Any]) -> int:
    return sum(
        len(step.get("received") or [])
        for step in mqtt_timeline_steps(record)
        if isinstance(step.get("received"), list)
    )


def render_mqtt_timeline_text(record: dict[str, Any]) -> str:
    blocks: list[str] = []
    for index, step in enumerate(mqtt_timeline_steps(record), start=1):
        label = str(step.get("label") or "未命名步骤")
        kind = str(step.get("kind") or "result")
        lines = [f"步骤 {index}｜{label}"]
        for field, field_label in (("expected", "预期"), ("actual", "实际")):
            if field in step and step.get("error"):
                lines.append(f"{field_label}：{json.dumps(step[field], ensure_ascii=False)}")
        if kind == "mqtt":
            sent = step.get("sent") if isinstance(step.get("sent"), dict) else {}
            received = step.get("received") if isinstance(step.get("received"), list) else []
            lines.extend(
                [
                    "类型：MQTT 请求/回复",
                    f"发送 Topic：{sent.get('topic') or '-'}",
                    "发送数据：",
                    json.dumps(sent.get("payload") or {}, ensure_ascii=False, indent=2),
                    f"接收 Topic：{step.get('replyTopic') or '-'}",
                    f"接收数据（{len(received)} 条，{step.get('elapsedMs') or 0} ms）：",
                    json.dumps(received, ensure_ascii=False, indent=2),
                ]
            )
            if step.get("error"):
                lines.append(f"错误：{step['error']}")
        elif kind == "ble" and record.get("cmd") == "BLE/MQTT 一致性":
            for exchange in ble_frame_exchanges({"name": label, "sent": step.get("sent") or {}, "received": step.get("received") or []}):
                lines.extend([
                    f"完整发送帧: {exchange.get('sent') or '无'}",
                    f"解析：{exchange.get('sentMeaning') or '未发送指令'}", "",
                    f"完整返回帧: {exchange.get('reply') or '无'}",
                    f"解析：{exchange.get('replyMeaning') or '未收到回复'}",
                ])
            if step.get("error"):
                lines.append(f"业务校验：{step['error']}")
        elif kind == "ble":
            sent = step.get("sent") if isinstance(step.get("sent"), dict) else {}
            sent_payload = sent.get("payload") if isinstance(sent.get("payload"), dict) else {}
            received = step.get("received") if isinstance(step.get("received"), list) else []
            lines.extend(
                [
                    "类型：BLE 指令/回复",
                    f"发送目标：{sent.get('topic') or '-'}",
                    f"完整发送帧：{sent_payload.get('rawHex') or '-'}",
                    f"接收目标：{step.get('replyTopic') or '-'}",
                    f"接收数据（{len(received)} 条，{step.get('elapsedMs') or 0} ms）：",
                    json.dumps(received, ensure_ascii=False, indent=2),
                ]
            )
            if step.get("error"):
                lines.append(f"错误：{step['error']}")
        elif kind == "bleStatus":
            lines.append(f"类型：BLE 连接（{step.get('status') or '-'}）")
            detail = step.get("detail") or {}
            lines.append(detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, indent=2))
        elif kind == "robot":
            lines.append("类型：机械臂动作")
        elif kind == "event":
            lines.append("类型：MQTT 通行上报/监听事件")
            received = step.get("received") if isinstance(step.get("received"), list) else []
            if received:
                lines.extend(["上报数据：", json.dumps(received, ensure_ascii=False, indent=2)])
            else:
                lines.append(json.dumps(step.get("detail") or {}, ensure_ascii=False, indent=2))
        else:
            lines.append(f"类型：流程判定（{step.get('status') or '-'}）")
            detail = step.get("detail") or {}
            lines.append(detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, indent=2))
            if step.get("errorCode"):
                lines.append(f"错误码：{step['errorCode']}")
            peak_load = step.get("peakLoad")
            if isinstance(peak_load, (int, float)) and peak_load > 0:
                lines.append(f"峰值负载：{peak_load}")
        blocks.append("\n".join(lines))
    return "\n\n----------------------------------------\n\n".join(blocks)


def markdown_table_text(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def render_html_report(report: dict[str, Any]) -> str:
    if report.get("protocol") == "ble":
        return render_ble_html_report(report)
    summary = report.get("summary") or {}
    records = report.get("records") or []
    summary = {**summary, **summarize_results(records, summary.get("total", 0))}
    protocol_name = "BLE" if report.get("protocol") == "ble" else "MQTT"
    report_suite = str(report.get("suite") or "").strip()
    firmware_versions = report_firmware_versions(report)
    firmware_labels = firmware_version_labels(report)
    report_title = f"{report_suite}测试报告" if report_suite else f"{protocol_name} 协议自动化测试报告"
    sections = []
    for group_index, (category, group_records) in enumerate(group_report_records(records), start=1):
        passed_count = sum(1 for _, record in group_records if record.get("status") == "成功")
        failed_count = sum(1 for _, record in group_records if record.get("status") == "失败")
        details = []
        for index, record in group_records:
            status = str(record.get("status") or "")
            status_class = "passed" if status == "成功" else "failed" if status == "失败" else "other"
            timeline_text = render_mqtt_timeline_text(record)
            details.append(
                f"<details class=\"case-detail\" id=\"case-{index}\">"
                f"<summary><span><b>用例 {index}</b>{html_text(record.get('name', ''))}<small>{html_text(record.get('cmd', ''))}</small></span>"
                f"<span class=\"result {status_class}\">{html_text(status)} · {html_text(RESULT_CATEGORIES[result_category(record)])}</span></summary>"
                f"<p><strong>判定说明：</strong>{html_text(report_reason(record))}</p>"
                f"<p>{html_text(result_diagnostic_text(record))}</p>"
                f"<p><strong>型号判定：</strong>{html_text(profile_evidence_text(record))}</p>"
                f"<p><strong>MQTT 地址：</strong>{html_text(record.get('broker', {}).get('host', ''))}:{html_text(record.get('broker', {}).get('port', ''))}</p>"
                "<h3>完整执行流程（按实际顺序）</h3>"
                f"<pre>{html_text(timeline_text)}</pre>"
                "</details>"
            )
        sections.append(
            f'<details class="category" id="category-{group_index}">'
            '<summary class="category-summary">'
            f'<strong>{html_text(category)}</strong>'
            f'<span class="category-counts"><b>{len(group_records)} 项</b><i class="passed">成功 {passed_count}</i><i class="failed">失败 {failed_count}</i></span>'
            '</summary>'
            f'<div class="category-content">{"".join(details)}</div></details>'
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html_text(report_title)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; color: #20262e; background: #f5f7f8; font: 14px/1.55 "Microsoft YaHei", sans-serif; }}
    main {{ width: min(1440px, calc(100% - 32px)); margin: 24px auto 48px; }}
    h1 {{ margin: 0 0 16px; font-size: 28px; letter-spacing: 0; }}
    .summary {{ display: flex; flex-wrap: wrap; gap: 8px 24px; margin-bottom: 18px; padding: 14px 16px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    .directory-title {{ margin: 20px 0 10px; font-size: 20px; }}
    .directory {{ display: grid; gap: 10px; }}
    .category {{ margin: 0; overflow: hidden; }}
    .category-summary {{ align-items: center; padding: 14px 16px; background: #eef3f6; }}
    .category-summary strong {{ font-size: 17px; }}
    .category-counts {{ display: flex; align-items: center; gap: 16px; }}
    .category-counts b, .category-counts i {{ font-style: normal; white-space: nowrap; }}
    .category-content {{ padding: 2px 12px 12px; border-top: 1px solid #d9dee3; }}
    .result {{ display: inline-block; min-width: 3em; font-weight: 700; text-align: center; white-space: nowrap; }}
    .passed {{ color: #087f46; }}
    .failed {{ color: #bd2c22; }}
    details {{ margin-top: 8px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    summary {{ display: flex; justify-content: space-between; gap: 16px; padding: 12px 14px; cursor: pointer; font-weight: 700; }}
    .case-detail summary > span:first-child {{ display: flex; align-items: center; gap: 10px; }}
    .case-detail summary b {{ color: #667386; font-size: 12px; }}
    .case-detail summary small {{ color: #667386; font-family: Consolas, monospace; font-weight: 400; }}
    details > p, details > h3, details > pre {{ margin-left: 14px; margin-right: 14px; }}
    h3 {{ margin-top: 18px; margin-bottom: 8px; font-size: 15px; }}
    pre {{ overflow: auto; padding: 12px; color: #17212b; background: #f3f5f6; border: 1px solid #e0e4e7; border-radius: 4px; font: 13px/1.5 Consolas, monospace; white-space: pre-wrap; word-break: break-word; }}
    code {{ font-family: Consolas, monospace; }}
    @media (max-width: 640px) {{ main {{ width: calc(100% - 16px); margin-top: 12px; }} h1 {{ font-size: 22px; }} .category-counts {{ gap: 8px; font-size: 12px; }} .case-detail summary > span:first-child {{ align-items: flex-start; flex-direction: column; gap: 2px; }} }}
  </style>
</head>
<body>
  <main>
    <h1>{html_text(report_title)}</h1>
    <section class="summary">
      <span>生成时间：{html_text(report.get('generatedAt', ''))}</span>
      <span>测试方案：{html_text(report_suite or 'MQTT 协议自动化')}</span>
      <span>{html_text(firmware_labels['version'])}：{html_text(firmware_versions['version'])}</span>
      <span>{html_text(firmware_labels['subVersion1'])}：{html_text(firmware_versions['subVersion1'])}</span>
      <span>{html_text(firmware_labels['subVersion2'])}：{html_text(firmware_versions['subVersion2'])}</span>
      <span>总用例数：{html_text(summary.get('total', len(records)))}</span>
      <span>成功：{html_text(summary.get('passed', 0))}</span>
      <span>失败：{html_text(summary.get('failed', 0))}</span>
      <span>失败中未收到回复：{html_text(summary.get('noReply', 0))}</span>
      <span>结果分类（各项互斥）：{html_text(category_summary_text(records))}</span>
    </section>
    <h2 class="directory-title">测试目录</h2>
    <section class="directory" aria-label="按大类折叠的测试目录">{''.join(sections)}</section>
  </main>
</body>
</html>
"""


def html_text(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_ble_html_report(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    records = report.get("records") or []
    summary = {**summary, **summarize_results(records, summary.get("total", 0))}
    firmware_versions = report_firmware_versions(report)
    firmware_labels = firmware_version_labels(report)
    sections = []
    for group_index, (category, group_records) in enumerate(group_report_records(records), start=1):
        passed_count = sum(1 for _, record in group_records if record.get("status") == "成功")
        failed_count = sum(1 for _, record in group_records if record.get("status") == "失败")
        details = []
        for index, record in group_records:
            status = str(record.get("status") or "")
            status_class = "passed" if status == "成功" else "failed" if status == "失败" else "other"
            details.append(
                f"<details class=\"case-detail\" id=\"case-{index}\">"
                f"<summary><span><b>用例 {index}</b>{html_text(record.get('name', ''))}<small>{html_text(record.get('cmd', ''))}</small></span>"
                f"<span class=\"result {status_class}\">{html_text(status)} · {html_text(RESULT_CATEGORIES[result_category(record)])}</span></summary>"
                f"<p><strong>判定说明：</strong>{html_text(report_reason(record))}</p>"
                f"<p>{html_text(result_diagnostic_text(record))}</p>"
                f"<p><strong>型号判定：</strong>{html_text(profile_evidence_text(record))}</p>"
                f"<p><strong>设备：</strong>{html_text(record.get('uuid', ''))}</p>"
                "<h3>发送帧解析</h3>"
                f"<pre>{html_text(render_ble_frame_exchange_text(record))}</pre>"
                "</details>"
            )
        sections.append(
            f'<details class="category" id="category-{group_index}">'
            '<summary class="category-summary">'
            f'<strong>{html_text(category)}</strong>'
            f'<span class="category-counts"><b>{len(group_records)} 项</b><i class="passed">成功 {passed_count}</i><i class="failed">失败 {failed_count}</i></span>'
            '</summary>'
            f'<div class="category-content">{"".join(details)}</div></details>'
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BLE 协议自动化测试报告</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; color: #20262e; background: #f5f7f8; font: 14px/1.55 "Microsoft YaHei", sans-serif; }}
    main {{ width: min(1440px, calc(100% - 32px)); margin: 24px auto 48px; }}
    h1 {{ margin: 0 0 16px; font-size: 28px; letter-spacing: 0; }}
    .summary {{ display: flex; flex-wrap: wrap; gap: 8px 24px; margin-bottom: 18px; padding: 14px 16px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    .directory-title {{ margin: 20px 0 10px; font-size: 20px; }}
    .directory {{ display: grid; gap: 10px; }}
    .category {{ margin: 0; overflow: hidden; }}
    .category-summary {{ align-items: center; padding: 14px 16px; background: #eef3f6; }}
    .category-summary strong {{ font-size: 17px; }}
    .category-counts {{ display: flex; align-items: center; gap: 16px; }}
    .category-counts b, .category-counts i {{ font-style: normal; white-space: nowrap; }}
    .category-content {{ padding: 2px 12px 12px; border-top: 1px solid #d9dee3; }}
    .result {{ display: inline-block; min-width: 3em; font-weight: 700; text-align: center; white-space: nowrap; }}
    .passed {{ color: #087f46; }}
    .failed {{ color: #bd2c22; }}
    details {{ margin-top: 8px; background: #fff; border: 1px solid #d9dee3; border-radius: 6px; }}
    summary {{ display: flex; justify-content: space-between; gap: 16px; padding: 12px 14px; cursor: pointer; font-weight: 700; }}
    .case-detail summary > span:first-child {{ display: flex; align-items: center; gap: 10px; }}
    .case-detail summary b {{ color: #667386; font-size: 12px; }}
    .case-detail summary small {{ color: #667386; font-family: Consolas, monospace; font-weight: 400; }}
    details > p, details > h3, details > pre {{ margin-left: 14px; margin-right: 14px; }}
    h3 {{ margin-top: 18px; margin-bottom: 8px; font-size: 15px; }}
    pre {{ overflow: auto; padding: 12px; color: #17212b; background: #f3f5f6; border: 1px solid #e0e4e7; border-radius: 4px; font: 13px/1.5 Consolas, monospace; white-space: pre-wrap; word-break: break-word; }}
    code {{ font-family: Consolas, monospace; }}
    @media (max-width: 640px) {{ main {{ width: calc(100% - 16px); margin-top: 12px; }} h1 {{ font-size: 22px; }} .category-counts {{ gap: 8px; font-size: 12px; }} .case-detail summary > span:first-child {{ align-items: flex-start; flex-direction: column; gap: 2px; }} }}
  </style>
</head>
<body>
  <main>
    <h1>BLE 协议自动化测试报告</h1>
    <section class="summary">
      <span>生成时间：{html_text(report.get('generatedAt', ''))}</span>
      <span>测试方案：{html_text(report.get('suite', 'BLE 自动化'))}</span>
      <span>{html_text(firmware_labels['version'])}：{html_text(firmware_versions['version'])}</span>
      <span>{html_text(firmware_labels['subVersion1'])}：{html_text(firmware_versions['subVersion1'])}</span>
      <span>{html_text(firmware_labels['subVersion2'])}：{html_text(firmware_versions['subVersion2'])}</span>
      <span>总用例数：{html_text(summary.get('total', len(records)))}</span>
      <span>成功：{html_text(summary.get('passed', 0))}</span>
      <span>失败：{html_text(summary.get('failed', 0))}</span>
      <span>失败中未收到回复：{html_text(summary.get('noReply', 0))}</span>
      <span>结果分类（各项互斥）：{html_text(category_summary_text(records))}</span>
    </section>
    <h2 class="directory-title">测试目录</h2>
    <section class="directory" aria-label="按大类折叠的测试目录">{''.join(sections)}</section>
  </main>
</body>
</html>
"""


def render_ble_markdown_report(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    records = report.get("records") or []
    summary = {**summary, **summarize_results(records, summary.get("total", 0))}
    firmware_versions = report_firmware_versions(report)
    firmware_labels = firmware_version_labels(report)
    lines = [
        "# BLE 协议自动化测试报告",
        "",
        f"- 生成时间：{report.get('generatedAt', '')}",
        f"- 测试方案：{report.get('suite', 'BLE 自动化')}",
        f"- {firmware_labels['version']}：{firmware_versions['version']}",
        f"- {firmware_labels['subVersion1']}：{firmware_versions['subVersion1']}",
        f"- {firmware_labels['subVersion2']}：{firmware_versions['subVersion2']}",
        f"- 总用例数：{summary.get('total', len(records))}",
        f"- 成功：{summary.get('passed', 0)}",
        f"- 失败：{summary.get('failed', 0)}",
        f"- 失败中未收到回复：{summary.get('noReply', 0)}",
        f"- 结果分类（各项互斥）：{category_summary_text(records)}",
        "",
        "| 序号 | 时间 | 用例 | CMD | 设备 | 结果 | 耗时(ms) | 接收条数 |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: |",
    ]
    for index, record in enumerate(records, start=1):
        lines.append(
            "| {index} | {time} | {name} | {cmd} | {uuid} | {status} | {elapsed} | {received} |".format(
                index=index,
                time=record.get("time", ""),
                name=record.get("name", ""),
                cmd=record.get("cmd", ""),
                uuid=record.get("uuid", ""),
                status=markdown_status(record.get("status", "")),
                elapsed=record.get("elapsedMs", ""),
                received=len(record.get("received") or []),
            )
        )

    for index, record in enumerate(records, start=1):
        lines.extend(
            [
                "",
                f"## 用例 {index}：{record.get('name', '')}",
                "",
                f"- 结果：{markdown_status(record.get('status', ''))}",
                f"- 说明：{report_reason(record)}",
                f"- {result_diagnostic_text(record)}",
                f"- 设备：{record.get('uuid', '')}",
                f"- 型号判定：{profile_evidence_text(record)}",
                "### 发送帧解析",
                "",
                "```text",
                render_ble_frame_exchange_text(record),
                "```",
            ]
        )
        if record.get("error"):
            lines.extend(["", "### 错误信息", "", str(record["error"])])
    lines.append("")
    return "\n".join(lines)


def ble_sent_frame(record: dict[str, Any]) -> str:
    frames = [item["sent"] for item in ble_frame_exchanges(record) if item.get("sent")]
    return " | ".join(frames)


def ble_reply_frame(record: dict[str, Any]) -> str:
    frames = [item["reply"] or "无" for item in ble_frame_exchanges(record)]
    return " | ".join(frames)


def ble_frame_exchanges(record: dict[str, Any]) -> list[dict[str, str]]:
    payload = record.get("sent", {}).get("payload", {})
    exchanges: list[dict[str, str]] = []

    def clean_label(label: Any) -> str:
        text = str(label or record.get("name") or "BLE 请求").strip()
        if text.startswith("BLE "):
            text = text[4:].strip()
        return text[2:].strip() if text.startswith("发送") else text

    def describe_reply(action: str, raw: str) -> str:
        if not raw:
            return f"设备未返回{action}应答"
        try:
            payload = ble_protocol.parse_outer_response(raw).as_dict()
        except (ble_protocol.ProtocolError, ValueError):
            return f"设备返回{action}应答，但帧解析失败"
        network_event = payload.get("networkEvent")
        if isinstance(network_event, dict):
            code = str(network_event.get("code") or "")
            text = str(network_event.get("text") or code or "未知网络状态")
            wifi_only = network_event.get("wifiConnected") and not network_event.get("mqttConnected")
            return f"设备上报{text}{f'（code={code}）' if code else ''}" + ("；WiFi 已连接，MQTT 尚未连接成功" if wifi_only else "")
        status = str(payload.get("status") or "")
        status_text = str(payload.get("statusText") or "")
        if status == "0x00" and payload.get("command") == "0x17":
            return "设备已接收 WiFi/MQTT 配置（status=0x00）；连接结果以网络状态上报为准"
        if status == "0x00":
            meaning = f"设备返回{action}成功（status=0x00）"
        elif payload.get("command") == "0x13" and status in ("0x13", "0x21"):
            meaning = f"设备返回{action}：status={status}，未查询到匹配的白名单，按空结果处理"
        elif payload.get("command") == "0x14" and status in ("0x13", "0x26"):
            meaning = f"设备返回{action}：status={status}，未查询到匹配的通行记录，按空结果处理"
        elif status:
            suffix = f"，{status_text}" if status_text else ""
            meaning = f"设备返回{action}失败（status={status}{suffix}）"
        else:
            meaning = f"设备返回{action}应答"
        plain_lines = ble_plain_lines(payload)
        return f"{meaning}；{'；'.join(plain_lines)}" if plain_lines else meaning

    def describe_reply_sequence(action: str, replies: list[str]) -> str:
        payloads = []
        for raw in replies:
            try:
                payloads.append(ble_protocol.parse_outer_response(raw).as_dict())
            except (ble_protocol.ProtocolError, ValueError):
                continue
        generic_error = next(
            (
                payload
                for payload in payloads
                if payload.get("command") == "0xFF" and payload.get("status") not in (None, "0x00")
            ),
            None,
        )
        successful_business = next(
            (
                payload
                for payload in payloads
                if payload.get("command") != "0xFF" and payload.get("status") == "0x00"
            ),
            None,
        )
        if generic_error and successful_business and not any(
            item.get("command") == "0x17" or item.get("networkEvent") for item in payloads
        ):
            plain_lines = ble_plain_lines(successful_business)
            detail = f"；{'；'.join(plain_lines)}" if plain_lines else ""
            return f"设备返回{action}成功（status=0x00）{detail}"
        return "；".join(describe_reply(action, value) for value in replies)

    def add(
        label: Any,
        sent: Any,
        reply: Any,
        *,
        wait_reply: bool | None = None,
        status: str = "",
        error: str = "",
        elapsed_ms: Any = None,
        push_interval_ms: Any = None,
        allow_empty: bool = False,
        reply_meaning_override: str = "",
        sent_meaning_override: str = "",
    ) -> None:
        sent_text = str(sent or "")
        replies = [str(value or "") for value in (reply if isinstance(reply, list) else [reply]) if value]
        reply_text = "\n".join(replies)
        if not sent_text and not reply_text and not allow_empty:
            return
        action = clean_label(label)
        if reply_meaning_override:
            reply_meaning = reply_meaning_override
        elif replies:
            reply_meaning = describe_reply_sequence(action, replies)
        elif wait_reply is False:
            reply_meaning = "该中间数据包按协议允许无应答"
        else:
            reply_meaning = describe_reply(action, "")
        if error:
            reply_meaning = f"{reply_meaning}；错误={error}"
        exchanges.append(
            {
                "label": f"发送{action}",
                "sent": sent_text,
                "reply": reply_text,
                "sentMeaning": sent_meaning_override or f"平台向设备发送{action}指令",
                "replyMeaning": reply_meaning,
            }
        )

    physical_actions: list[dict[str, Any]] = []

    def collect_actions(item: Any) -> None:
        if not isinstance(item, dict):
            return
        for action in item.get("actions") or []:
            if not isinstance(action, dict):
                continue
            if action.get("kind") == "ble":
                physical_actions.append(action)
            for message in action.get("messages") or []:
                collect_actions(message)
        for message in item.get("messages") or []:
            collect_actions(message)

    for item in record.get("received") or []:
        collect_actions(item)

    case_retry = payload.get("caseRetry")
    if isinstance(case_retry, dict) and case_retry.get("attempted"):
        attempts = case_retry.get("attempts") or []
        first = attempts[0] if attempts and isinstance(attempts[0], dict) else {}
        first_result = first.get("result") if isinstance(first.get("result"), dict) else {}
        first_built = first.get("built") if isinstance(first.get("built"), dict) else {}
        first_published = first_result.get("published") if isinstance(first_result.get("published"), dict) else {}
        first_payload = first_published.get("payload") if isinstance(first_published.get("payload"), dict) else {}
        if not first_payload:
            first_payload = first_built.get("payload") if isinstance(first_built.get("payload"), dict) else {}
        add(
            f"首次执行：{record.get('name') or 'BLE 请求'}",
            first_payload.get("rawHex"),
            ble_reply_frames(first_result.get("received") or []),
            allow_empty=True,
            error=str(case_retry.get("reason") or first_result.get("error") or ""),
        )
        for recovery in case_retry.get("recoveries") or []:
            if not isinstance(recovery, dict):
                continue
            add(
                "自动恢复机械臂状态",
                "",
                "",
                allow_empty=True,
                sent_meaning_override="工具执行关门轨迹并点击锁定键",
                reply_meaning_override=str(recovery.get("message") or "机械臂状态恢复完成"),
                error="" if recovery.get("status") == "passed" else "未完整确认关门和关锁",
            )

    for item in payload.get("preparations") or []:
        add(item.get("label") or "准备请求", item.get("sentFrame"), item.get("receivedFrame"))

    connection_recovery = payload.get("connectionRecovery")
    if isinstance(connection_recovery, dict):
        status = str(connection_recovery.get("status") or "")
        reason = str(connection_recovery.get("reason") or connection_recovery.get("error") or "")
        add(
            "执行前 BLE 自动重连",
            "",
            "",
            status=status,
            error=reason if status != "ok" else "",
            elapsed_ms=connection_recovery.get("elapsedMs"),
            allow_empty=True,
            reply_meaning_override=(
                f"执行前检测到 {reason}，BLE 已重新扫描、连接、订阅 Notify 并认证"
                if status == "ok"
                else "执行前 BLE 自动重连未完成"
            ),
            sent_meaning_override="工具执行 BLE 连接恢复流程",
        )

    all_execution_steps = payload.get("steps") or []
    resource_steps = (
        all_execution_steps
        if (
            str(record.get("cmd") or "").upper() == "0XA4"
            or payload.get("resourceMetadata")
            or any(
                isinstance(item, dict) and item.get("sentFrame")
                for item in all_execution_steps
            )
        )
        else []
    )
    connection_steps = [] if resource_steps else all_execution_steps
    resource_metadata = payload.get("resourceMetadata")
    if resource_steps and isinstance(resource_metadata, dict):
        file_type = int(resource_metadata.get("fileType") or 0)
        add(
            "资源文件校验",
            "",
            "",
            allow_empty=True,
            sent_meaning_override=(
                f"工具读取资源文件 {resource_metadata.get('name') or '(未记录文件名)'}，"
                f"类型=0x{file_type:02X}，大小={resource_metadata.get('size') or 0} 字节，"
                f"MD5={resource_metadata.get('md5') or ''}"
            ),
            reply_meaning_override=(
                f"文件目标版本={resource_metadata.get('expectedVersion') or '(非固件资源)'}"
            ),
        )
    for item in resource_steps:
        sent_frame = item.get("sentFrame") if isinstance(item, dict) else {}
        sent_hex = sent_frame.get("rawHex") if isinstance(sent_frame, dict) else sent_frame
        add(
            item.get("label") or "资源传输步骤",
            sent_hex,
            ble_reply_frames(item.get("received") or []),
            wait_reply=item.get("waitReply"),
            status=str(item.get("status") or ""),
            error=str(item.get("error") or ""),
            elapsed_ms=item.get("elapsedMs"),
            push_interval_ms=item.get("pushIntervalMs"),
            allow_empty=True,
        )

    physical_sent_frames = {
        str(action.get("payload", {}).get("rawHex") or "")
        for action in physical_actions
        if isinstance(action.get("payload"), dict)
    }
    main_sent = str(payload.get("rawHex") or "")
    if not resource_steps and main_sent and main_sent not in physical_sent_frames:
        add(
            record.get("name") or "主请求",
            main_sent,
            ble_stage_reply_frames(record.get("received") or [], "主请求回复"),
        )
    for item in connection_steps:
        if not isinstance(item, dict):
            continue
        add(
            item.get("label") or "BLE 后续流程",
            "",
            "",
            status=str(item.get("status") or ""),
            elapsed_ms=item.get("elapsedMs"),
            allow_empty=True,
            sent_meaning_override="工具执行设备恢复后的 BLE 连接流程",
            reply_meaning_override=(
                "BLE 已重新扫描、连接、订阅 Notify 并认证"
                if item.get("status") == "ok"
                else "BLE 后续流程未完成"
            ),
        )

    for action in physical_actions:
        raw_action_payload = action.get("payload")
        action_payload: dict[str, Any] = raw_action_payload if isinstance(raw_action_payload, dict) else {}
        add(
            action.get("name") or "BLE 请求",
            action_payload.get("rawHex"),
            ble_reply_frames(action.get("received") or []),
        )

    for item in payload.get("verifications") or []:
        add(item.get("label") or "验证请求", item.get("sentFrame"), item.get("receivedFrame"))
    for item in payload.get("restorations") or []:
        add(item.get("label") or "恢复请求", item.get("sentFrame"), item.get("receivedFrame"))
        add(
            f"{item.get('label') or '恢复请求'}确认",
            item.get("confirmationSentFrame"),
            item.get("confirmationReceivedFrame"),
        )
    if isinstance(case_retry, dict) and case_retry.get("attempted"):
        passed = record.get("status") == "成功"
        add(
            "自动重试最终结果",
            "",
            "",
            allow_empty=True,
            sent_meaning_override="工具已完成第 2 次完整用例执行",
            reply_meaning_override=(
                f"第 2 次执行{'成功' if passed else '失败'}："
                f"{record.get('message') or record.get('error') or ('用例通过' if passed else '用例未通过')}"
            ),
        )
    return exchanges


def first_ble_reply_frame(messages: list[Any]) -> str:
    for message in flatten_ble_report_messages(messages):
        payload = message.get("payload") if isinstance(message, dict) else {}
        if isinstance(payload, dict):
            return str(payload.get("outerRawHex") or payload.get("rawHex") or "")
    return ""


def ble_reply_frames(messages: list[Any]) -> list[str]:
    frames = []
    for message in flatten_ble_report_messages(messages):
        payload = message.get("payload") if isinstance(message, dict) else {}
        if isinstance(payload, dict):
            raw = str(payload.get("outerRawHex") or payload.get("rawHex") or "")
            if raw:
                frames.append(raw)
    return frames


def ble_stage_reply_frames(messages: list[Any], stage: str) -> list[str]:
    staged = [
        item
        for item in messages
        if isinstance(item, dict) and str(item.get("阶段") or "") == stage
    ]
    if staged:
        return ble_reply_frames(staged)
    direct = [item for item in messages if not (isinstance(item, dict) and item.get("阶段"))]
    return ble_reply_frames(direct)


def flatten_ble_report_messages(messages: list[Any]) -> list[dict[str, Any]]:
    output = []
    for item in messages:
        if isinstance(item, dict) and isinstance(item.get("messages"), list):
            output.extend(flatten_ble_report_messages(item["messages"]))
        elif isinstance(item, dict):
            output.append(item)
    return output


def render_ble_sent_text(record: dict[str, Any]) -> str:
    payload = record.get("sent", {}).get("payload", {})
    return "\n".join(
        [
            f"命令字: {payload.get('command', record.get('cmd', '-'))}",
            f"内层包头: {payload.get('headerHex') or '(无)'}",
            f"数据区: {payload.get('dataHex') or '(空)'}",
            f"内层帧: {payload.get('innerRawHex') or '-'}",
            f"完整发送帧: {payload.get('rawHex') or '-'}",
            f"BCC: {payload.get('bcc') or '-'}",
        ]
    )


def render_ble_frame_exchange_text(record: dict[str, Any]) -> str:
    exchanges = ble_frame_exchanges(record)
    if not exchanges:
        return "无发送/返回帧"
    blocks = []
    for index, item in enumerate(exchanges, start=1):
        blocks.append(
            "\n".join(
                [
                    f"#{index} {item.get('label') or ''}",
                    f"完整发送帧: {item.get('sent') or '无'}",
                    f"解析：{item.get('sentMeaning') or 'BLE 指令'}",
                    "",
                    f"完整返回帧: {item.get('reply') or '无'}",
                    f"解析：{item.get('replyMeaning') or 'BLE 应答'}",
                ]
            )
        )
    return "\n\n".join(blocks)


def render_ble_received_plain_text(messages: list[Any]) -> str:
    flattened = flatten_ble_report_messages(messages)
    if not flattened:
        return "无返回帧"
    blocks = []
    for index, item in enumerate(flattened, start=1):
        payload = item.get("payload") if isinstance(item, dict) else {}
        if not isinstance(payload, dict):
            blocks.append(f"#{index}\n完整返回帧: {payload}\n明文转换:\n  (无)")
            continue
        plain_lines = ble_plain_lines(payload)
        blocks.append(
            "\n".join(
                [
                    f"#{index}",
                    f"完整返回帧: {payload.get('outerRawHex') or payload.get('rawHex') or '无'}",
                    "明文转换:",
                    "\n".join(f"  {line}" for line in plain_lines) if plain_lines else "  (无)",
                ]
            )
        )
    return "\n\n".join(blocks)


def render_ble_received_text(messages: list[Any]) -> str:
    flattened = flatten_ble_report_messages(messages)
    if not flattened:
        return "未收到 BLE Notify"
    blocks = []
    for index, item in enumerate(flattened, start=1):
        payload = item.get("payload") if isinstance(item, dict) else {}
        if not isinstance(payload, dict):
            blocks.append(f"#{index}\n原始数据: {payload}")
            continue
        tlv_lines = []
        for tlv in payload.get("tlv") or []:
            plain = ble_plain_text(payload, tlv)
            suffix = f"  明文={plain}" if plain else f"  {tlv.get('valueText') or ''}"
            tlv_lines.append(f"  {tlv.get('tag', '-')} L={tlv.get('length', '-')} V={tlv.get('valueHex') or '(空)'}{suffix}".rstrip())
        plain_lines = ble_plain_lines(payload)
        blocks.append(
            "\n".join(
                [
                    f"#{index}",
                    f"命令字: {payload.get('command', '-')}",
                    f"状态: {payload.get('status', '-')}",
                    f"数据区: {payload.get('dataHex') or '(空)'}",
                    "TLV:",
                    "\n".join(tlv_lines) if tlv_lines else "  (无)",
                    "明文转换:",
                    "\n".join(f"  {line}" for line in plain_lines) if plain_lines else "  (无)",
                    f"内层返回帧: {payload.get('rawHex') or '-'}",
                    f"完整返回帧: {payload.get('outerRawHex') or payload.get('rawHex') or '-'}",
                    f"BCC: {payload.get('outerBcc') or '-'}",
                ]
            )
        )
    return "\n\n".join(blocks)


def ble_plain_lines(payload: dict[str, Any]) -> list[str]:
    business_lines = payload.get("businessLines")
    if isinstance(business_lines, list):
        return [str(line) for line in business_lines if str(line).strip()]
    structured = ble_structured_plain_lines(payload)
    if structured:
        return structured
    lines = []
    for tlv in payload.get("tlv") or []:
        plain = ble_plain_text(payload, tlv)
        value_hex = str(tlv.get("valueHex") or "").strip()
        lines.append(plain or f"{tlv.get('tag', '-')}：原始值 {value_hex or '(空)'}")
    return lines


def ble_structured_plain_lines(payload: dict[str, Any]) -> list[str]:
    wifi_list = payload.get("wifiList")
    if isinstance(wifi_list, list):
        if not wifi_list:
            return ["WiFi 列表为空"]
        return [
            (
                f"{index}. SSID={item.get('ssid') or '-'} "
                f"BSSID={item.get('bssid') or '-'} "
                f"RSSI={item.get('rssi', '-')}dBm "
                f"安全={item.get('securityText') or item.get('security')}"
            )
            for index, item in enumerate(wifi_list, start=1)
            if isinstance(item, dict)
        ]
    event = payload.get("networkEvent")
    if isinstance(event, dict):
        return [f"网络状态上报：{event.get('text') or event.get('code') or '-'}"]
    state = payload.get("networkState")
    if isinstance(state, dict):
        lines = [
            f"网络状态：{state.get('text') or state.get('code') or '-'}",
            f"MQTT 已连接：{'是' if state.get('mqttConnected') else '否'}",
        ]
        for key in ("ip", "gateway", "dns0", "dns1"):
            if state.get(key):
                lines.append(f"{key}: {state[key]}")
        return lines
    return []


def ble_plain_text(payload: dict[str, Any], tlv: dict[str, Any]) -> str:
    value_hex = str(tlv.get("valueHex") or "").replace(" ", "")
    if not value_hex:
        return ""
    try:
        raw = bytes.fromhex(value_hex)
    except ValueError:
        return ""
    try:
        tag = int(str(tlv.get("tag") or "0"), 16)
        command = int(str(payload.get("command") or "0"), 16)
    except ValueError:
        return ""
    return ble_protocol.decode_ble_tlv_business_text(command, tag, raw)
