"""Aggregate saved BLE and WiFi performance records without touching hardware."""
from __future__ import annotations

import html
import base64
import csv
import hashlib
import io
import json
import re
import tempfile
import zipfile
from copy import copy
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from mqtt_protocol import ProtocolError
from automation import performance_reporting as reports
from automation.ble_offline_import import _clean, import_ble_record
from automation.ble_scenario_report import _count_values, _time_values


MAX_FILES = 50
MAX_BYTES = 100 * 1024 * 1024
FORMATS = {"html", "md", "json", "xlsx"}
RECORD_KINDS = {"ble-performance", "wifi-performance", "wifi-performance-suite", "manual-performance"}
BASE_COLUMNS = [
    ("scene", "测试场景"),
    ("category", "类别"),
    ("type", "测试类型"),
    ("target", "设备 SN"),
    ("condition", "判定条件"),
    ("verdict", "判定"),
    ("elapsed", "测试时长（秒）"),
]


def _safe_record(record: dict) -> dict:
    record = _clean(record)
    if not isinstance(record, dict) or record.get("kind") not in RECORD_KINDS:
        raise ProtocolError("仅支持蓝牙性能和 WiFi 性能报告数据")
    if record.get("kind") == "manual-performance":
        return record
    if record.get("kind") == "wifi-performance-suite":
        children = record.get("records") or []
        if not children:
            raise ProtocolError("WiFi 总报告没有测试记录")
        clean = dict(record)
        clean["records"] = [_safe_record(item) for item in children]
        return clean
    return reports._safe_report_record(record)


def _cell(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _manual_records(rows: list[list[object]], source_name: str) -> list[dict]:
    rows = [list(row) for row in rows if any(_has_value(value) for value in row)]
    if not rows:
        raise ProtocolError("手写表格没有数据")
    width = max(len(row) for row in rows)
    first = rows[0] + [None] * (width - len(rows[0]))
    has_header = len(rows) > 1 and all(not _has_value(value) or isinstance(value, str) for value in first)
    raw_headers = [str(value or "").strip() for value in first] if has_header else ["" for _ in range(width)]
    headers, counts = [], {}
    for index, header in enumerate(raw_headers, 1):
        base = header or f"列 {index}"
        counts[base] = counts.get(base, 0) + 1
        headers.append(base if counts[base] == 1 else f"{base} {counts[base]}")
    data_rows = rows[1:] if has_header else rows
    source_scene = Path(source_name).stem or "自写报告"
    records = []
    for row_number, values in enumerate(data_rows, 2 if has_header else 1):
        item = {header: _cell(values[index]) if index < len(values) else None
                for index, header in enumerate(headers)}
        if not any(_has_value(value) for value in item.values()):
            continue
        scene = str(item.get("测试场景") or source_scene).strip()
        test_type = str(item.get("测试类型") or "自写报告").strip()
        verdict = str(item.get("判定") or "未判定").strip()
        passed = True if verdict.lower() in {"通过", "合格", "pass", "passed", "成功"} else False if verdict.lower() in {"失败", "不通过", "fail", "failed", "未通过"} else None
        reserved = {"测试场景", "类别", "测试类型", "设备 SN", "判定条件", "判定", "测试时长（秒）"}
        digest = hashlib.sha256(json.dumps([source_name, row_number, item], ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:20]
        records.append({
            "id": f"manual-{digest}", "kind": "manual-performance", "testType": "manual",
            "config": {"scenario": scene, "target": str(item.get("设备 SN") or "-")},
            "elapsedSeconds": item.get("测试时长（秒）"),
            "evaluation": {"passed": passed, "message": verdict, "checks": []},
            "manual": {
                "category": str(item.get("类别") or "手写报告"), "type": test_type,
                "condition": str(item.get("判定条件") or "未配置判定条件"), "verdict": verdict,
                "metrics": {key: value for key, value in item.items() if key not in reserved and _has_value(value)},
            },
        })
    if not records:
        raise ProtocolError("手写表格没有可汇总的数据行")
    return records


def _parse_xlsx(content: str, source_name: str) -> list[dict]:
    try:
        raw = base64.b64decode(content, validate=True)
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:
        raise ProtocolError("XLSX 文件无法读取或已经损坏") from exc
    try:
        sheet = workbook["性能汇总"] if "性能汇总" in workbook.sheetnames else workbook.active
        records = _manual_records([list(row) for row in sheet.iter_rows(values_only=True)], source_name)
        records[0]["manual"]["original"] = {"name": source_name, "encoding": "base64", "content": content}
        return records
    finally:
        workbook.close()


def _parse_file(item: dict) -> list[dict]:
    content = item["content"]
    name = str(item.get("name") or "").strip()
    suffix = Path(name).suffix.lower()
    if suffix == ".xlsx":
        if item.get("encoding") != "base64":
            raise ProtocolError("XLSX 文件编码错误")
        return _parse_xlsx(content, name)
    if suffix == ".csv":
        records = _manual_records(list(csv.reader(io.StringIO(content.lstrip("\ufeff")))), name)
        records[0]["manual"]["original"] = {"name": name, "content": content}
        return records
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return [_safe_record(import_ble_record({"content": content})["record"])]
    if not isinstance(payload, dict):
        raise ProtocolError("报告 JSON 顶层必须是对象")
    if isinstance(payload.get("record"), dict):
        return [_safe_record(payload["record"])]
    if payload.get("kind") in {"performance-aggregate", "ble-scenario-report"}:
        records = payload.get("records") or []
        if not records:
            raise ProtocolError("汇总报告没有测试记录")
        return [_safe_record(item) for item in records]
    return [_safe_record(payload)]


def _read_records(files: object) -> list[dict]:
    if not isinstance(files, list) or not 2 <= len(files) <= MAX_FILES:
        raise ProtocolError("报告汇总请选择 2～50 个文件")
    if any(not isinstance(item, dict) or not isinstance(item.get("content"), str) for item in files):
        raise ProtocolError("报告文件格式错误")
    try:
        sizes = [len(base64.b64decode(item["content"], validate=True)) if item.get("encoding") == "base64" else len(item["content"].encode("utf-8")) for item in files]
    except ValueError:
        raise ProtocolError("报告文件编码错误") from None
    if sum(sizes) > MAX_BYTES:
        raise ProtocolError("所选文件合计超过 100 MiB")
    records, seen = [], set()
    for index, item in enumerate(files, 1):
        try:
            parsed = _parse_file(item)
        except (ProtocolError, ValueError) as exc:
            raise ProtocolError(f"第 {index} 个文件：{exc}") from None
        for record in parsed:
            identity = str(record.get("id") or "").strip()
            if not identity:
                raise ProtocolError(f"第 {index} 个文件缺少记录 ID")
            if identity in seen:
                raise ProtocolError(f"第 {index} 个文件包含重复记录，请勿重复选择同一报告")
            seen.add(identity)
            records.append(record)
    return records


def _leaf_records(records: list[dict]):
    for source_index, record in enumerate(records, 1):
        if record.get("kind") == "wifi-performance-suite":
            children = record.get("records") or []
        elif record.get("testType") in {"ble-multi", "wifi-multi"}:
            children = record.get("records") or []
        else:
            children = [record]
        parent_config = record.get("config") or {}
        for child in children:
            if not isinstance(child, dict):
                continue
            clean = dict(child)
            clean["config"] = {"scenario": parent_config.get("scenario"), **(child.get("config") or {})}
            yield source_index, clean


def _has_value(value: object) -> bool:
    return value is not None and str(value).strip() not in {"", "-", "- / -", "- / - / -"}


def _metric_values(record: dict) -> dict[str, object]:
    if record.get("kind") == "manual-performance":
        return dict((record.get("manual") or {}).get("metrics") or {})
    test_type = str(record.get("testType") or "")
    summary = record.get("summary") or {}
    values: dict[str, object] = {}
    if record.get("kind") == "ble-performance":
        values["发送 / 成功 / 失败"] = _count_values(record)
        if test_type in {"timing", "cycle"}:
            values["最短 / 平均 / 最长耗时（ms）"] = "连接：" + _time_values(record, True)
        if test_type in {"stability", "stress", "parametersweep"}:
            values["最短 / 平均 / 最长耗时（ms）"] = "RTT：" + _time_values(record, False)
    redundant = {
        "timing": {"成功样本", "失败样本", "平均连接准备总时长（s）"},
        "cycle": {"请求轮数", "成功轮数", "失败轮数", "平均总连接时长（s）"},
        "stability": {"心跳成功", "心跳失败"},
        "stress": {"指令发送", "指令成功", "指令失败", "平均 RTT（ms）", "峰值 RTT（ms）", "连续应答驱动"},
        "parametersweep": {"指令发送", "指令成功", "指令失败", "平均 RTT（ms）", "峰值 RTT（ms）", "连续应答驱动"},
    }.get(test_type, set())
    for label, value in reports._rows(summary, test_type):
        # The canonical BLE latency summary above owns this metric.  Some
        # legacy row providers expose another aggregate latency label; keep
        # one stable column per meaning so mixed reports cannot grow a second
        # RTT column.
        if label in redundant or ("最短 / 平均 / 最长耗时（ms）" in values and label in {
            "最短 / 平均 / 最长 RTT（ms）", "最低/平均/峰值 RTT（ms）",
            "平均/峰值 RTT（ms）", "平均 RTT（ms）", "峰值 RTT（ms）",
        }):
            continue
        if "RSSI" in label:
            continue
        label = {"断线次数": "断链次数", "重连次数": "成功重连次数"}.get(label, label)
        if _has_value(value):
            values.setdefault(label, value)
    if any(_has_value(summary.get(key)) for key in ("rssiMin", "rssiAverage", "rssiMax")):
        values["接收 RSSI 最弱 / 平均 / 最强（dBm）"] = " / ".join(
            reports._report_scalar(summary.get(key)) for key in ("rssiMin", "rssiAverage", "rssiMax")
        )
    if test_type == "wifi-stability":
        for check in (record.get("evaluation") or {}).get("checks") or []:
            if isinstance(check, dict) and check.get("name") and _has_value(check.get("actual")):
                values[str(check["name"])] = check["actual"]
    return values


def _evaluation_condition(evaluation: dict) -> str:
    checks = []
    for check in evaluation.get("checks") or []:
        if not isinstance(check, dict) or not check.get("name"):
            continue
        actual = reports._report_scalar(check.get("actual"))
        limit = reports._report_scalar(check.get("limit"))
        result = "通过" if check.get("passed") is True else "失败"
        checks.append(f"{check['name']}：{actual} {check.get('operator') or '-'} {limit}（{result}）")
    return "；".join(checks) or "未配置判定条件"


def _verdict(evaluation: dict) -> str:
    if evaluation.get("passed") is True:
        return "通过"
    if evaluation.get("passed") is False:
        return "失败"
    return "未判定"


def _table_data(records: list[dict]):
    rows, metric_labels = [], []
    for source_index, record in _leaf_records(records):
        config = record.get("config") or {}
        metrics = _metric_values(record)
        for label in metrics:
            if label not in metric_labels:
                metric_labels.append(label)
        target = config.get("deviceName") or config.get("target") or config.get("sn") or "-"
        manual = record.get("manual") or {}
        row = {
            "source": source_index,
            "scene": config.get("scenario") or "-",
            "category": manual.get("category") or ("蓝牙性能" if record.get("kind") == "ble-performance" else "WiFi 性能"),
            "type": manual.get("type") or reports._report_test_type_name(record),
            "target": str(target),
            "condition": manual.get("condition") or _evaluation_condition(record.get("evaluation") or {}),
            "verdict": manual.get("verdict") or _verdict(record.get("evaluation") or {}),
            "elapsed": record.get("elapsedSeconds"),
            "metrics": metrics,
            "record": record,
        }
        rows.append(row)
    include_target = len({row["target"] for row in rows if row["target"] != "-"}) > 1 or any(row["target"] != "-" for row in rows)
    leading_metrics = ["发送 / 成功 / 失败", "最短 / 平均 / 最长耗时（ms）"]
    metric_labels = [label for label in leading_metrics if label in metric_labels] + [label for label in metric_labels if label not in leading_metrics]
    columns = [item for item in BASE_COLUMNS if item[0] != "target" or include_target]
    columns.extend((f"metric:{label}", label) for label in metric_labels)
    values = [[value if value is not None and str(value).strip() else "-" for value in
               (row["metrics"].get(key[7:], "-") if key.startswith("metric:") else row[key] for key, _label in columns)]
              for row in rows]
    return rows, columns, values


def _compact_record(record: dict) -> dict:
    keep = {key: record.get(key) for key in ("id", "kind", "testType", "status", "config", "elapsedSeconds", "summary", "evaluation", "manual", "error") if key in record}
    if record.get("records"):
        keep["records"] = [_compact_record(item) for item in record["records"] if isinstance(item, dict)]
    return keep


def _reading_sections(records: list[dict]):
    rows, _columns, _values = _table_data(records)
    for index, row in enumerate(rows, 1):
        fields = [(label, row[key]) for key, label in BASE_COLUMNS if _has_value(row[key])]
        fields.extend((label, value) for label, value in row["metrics"].items() if _has_value(value))
        yield index, row, fields


def _html_report(records: list[dict], generated: str, include_details: bool, title: str = "性能测试报告汇总") -> str:
    esc = lambda value: html.escape(str(value)).replace("\n", "<br>")
    sections = list(_reading_sections(records))
    overview = "".join(f'<tr><td><a href="#report-{i}">{i}. {esc(row["scene"])}</a></td><td>{esc(row["type"])}</td><td>{esc(row["verdict"])}</td></tr>' for i, row, _ in sections)
    content = []
    for i, row, fields in sections:
        table = "".join(f"<tr><th scope='row'>{esc(label)}</th><td>{esc(value)}</td></tr>" for label, value in fields)
        content.append(f'<section id="report-{i}"><h2>{i}. {esc(row["scene"])}</h2><table class="metrics">{table}</table></section>')
        if include_details and row["record"].get("kind") != "manual-performance":
            detail = reports._html({"generatedAt": generated, "record": row["record"]})
            content.append('<details><summary>展开原始测试详情</summary>' + detail.split("<body>", 1)[1].rsplit("</body>", 1)[0] + '</details>')
    originals = []
    for original in _originals(records):
        encoded = original["content"] if original.get("encoding") == "base64" else base64.b64encode(original["content"].encode("utf-8")).decode()
        originals.append(f'<li><a download="{esc(original["name"])}" href="data:application/octet-stream;base64,{html.escape(encoded, quote=True)}">{esc(original["name"])}（完整原文件）</a></li>')
    if originals:
        content.insert(0, '<section><h2>手写报告原件</h2><p>原工作表和排版保留在原文件中，可下载查看。</p><ul>' + ''.join(originals) + '</ul></section>')
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title>
<style>body{{margin:0;background:#f4f6f8;color:#172b42;font:16px/1.65 'Microsoft YaHei',sans-serif}}main{{max-width:1080px;margin:auto;padding:32px 24px}}section,.overview{{background:white;padding:24px;margin:24px 0;border:1px solid #dbe2ea;border-radius:10px}}h1{{font-size:28px}}h2{{font-size:21px;overflow-wrap:anywhere}}table{{border-collapse:collapse;width:100%;table-layout:fixed}}th,td{{padding:10px 14px;border:1px solid #dbe2ea;text-align:left;vertical-align:top;overflow-wrap:anywhere;white-space:pre-wrap}}th{{background:#edf2f7}}.metrics th{{width:34%}}a{{color:#165b99}}details{{margin:20px 0}}@media(max-width:600px){{main{{padding:16px 8px}}section,.overview{{padding:12px}}th,td{{padding:8px}}}}@media print{{body{{background:white}}main{{max-width:none;padding:0}}tr{{break-inside:avoid}}}}</style></head><body><main><h1>{esc(title)}</h1><p>{esc(generated)} · 共 {len(sections)} 条记录</p><div class="overview"><h2>报告总览</h2><table><thead><tr><th>测试场景</th><th>测试类型</th><th>判定</th></tr></thead><tbody>{overview}</tbody></table></div>{''.join(content)}</main></body></html>"""


def _markdown_report(records: list[dict], generated: str, include_details: bool, title: str = "性能测试报告汇总") -> str:
    text = lambda value: str(value).replace("\r", "").replace("<br>", "\n")
    sections = list(_reading_sections(records))
    lines = [f"# {text(title)}", "", f"生成时间：{generated}", "", f"共 {len(sections)} 条记录", "", "## 报告总览", ""]
    lines.extend(f'{index}. {text(row["scene"])} · {text(row["type"])} · {text(row["verdict"])}' for index, row, _ in sections)
    for index, row, fields in sections:
        lines.extend(["", f'## {index}. {text(row["scene"])}', ""])
        for label, value in fields:
            value = text(value)
            if label == "判定条件":
                value = value.replace("；", "\n")
            parts = value.splitlines() or [""]
            lines.append(f"- **{text(label)}**：{parts[0]}")
            lines.extend(f"  {part}" for part in parts[1:])
            lines.append("")
        if include_details and row["record"].get("kind") != "manual-performance":
            detail = reports._markdown({"generatedAt": generated, "record": row["record"]})
            detail = re.sub(r"^(#{1,4}) ", r"##\1 ", detail, flags=re.M)
            lines.extend(["", "### 测试详情", "", detail])
    return "\n".join(lines)


def _originals(records: list[dict]):
    for record in records:
        original = (record.get("manual") or {}).get("original")
        if original:
            yield original


def _append_original_sheets(workbook, records, skip_first=False):
    xlsx_index = 0
    for original in _originals(records):
        if not original["name"].lower().endswith(".xlsx"):
            continue
        xlsx_index += 1
        if skip_first and xlsx_index == 1:
            continue
        source = load_workbook(io.BytesIO(base64.b64decode(original["content"])), data_only=False)
        try:
            for source_sheet in source:
                title = re.sub(r'[\\/*?:\[\]]', '_', source_sheet.title)[:31]
                target = workbook.create_sheet(title)
                for row in source_sheet:
                    for cell in row:
                        dest = target.cell(cell.row, cell.column, cell.value)
                        if cell.has_style:
                            dest.font, dest.fill, dest.border = copy(cell.font), copy(cell.fill), copy(cell.border)
                            dest.alignment, dest.protection = copy(cell.alignment), copy(cell.protection)
                            dest.number_format = cell.number_format
                        if cell.comment:
                            dest.comment = copy(cell.comment)
                        if cell.hyperlink:
                            dest._hyperlink = copy(cell.hyperlink)
                for key, dim in source_sheet.row_dimensions.items():
                    target.row_dimensions[key] = copy(dim)
                for key, dim in source_sheet.column_dimensions.items():
                    target.column_dimensions[key] = copy(dim)
                for merged in source_sheet.merged_cells.ranges:
                    target.merge_cells(str(merged))
                target.freeze_panes = source_sheet.freeze_panes
                target.sheet_view.showGridLines = source_sheet.sheet_view.showGridLines
                target.sheet_properties = copy(source_sheet.sheet_properties)
                target.page_setup = copy(source_sheet.page_setup)
                target.page_margins = copy(source_sheet.page_margins)
                target.print_options = copy(source_sheet.print_options)
        finally:
            source.close()


def _detail_tables(record: dict):
    summary = record.get("summary") or {}
    kind, test_type = record.get("kind"), record.get("testType")
    if kind == "ble-performance" and test_type in {"timing", "cycle"}:
        headers, values = reports._ble_timing_detail_rows(record)
        yield "连接明细", headers, values
    if test_type == "ble-concurrency":
        yield "客户端明细", ["并发数", "轮次", "串口", "客户端结果", "连接准备总时长（ms）", "心跳发送/成功/失败（次）", "心跳 RTT 最短/平均/P95/最长（ms）", "业务发送/成功/失败（次）", "业务 RTT 最短/平均/P95/最长（ms）", "断线/重连", "原因"], reports._ble_round_rows(summary.get("stages") or [])
    if test_type == "mqtt-concurrency":
        for label, table in zip(("并发结果", "回复质量", "链路耗时"), reports._mqtt_concurrency_tables((summary.get("mqtt") or {}).get("stages") or [])):
            yield label, *table
    stats = summary.get("instructionStats") or []
    if stats:
        yield "指令明细", ["指令", "发送次数", "成功次数", "失败次数", "平均 RTT（ms）", "最长 RTT（ms）", "失败原因"], [[item.get("name") or item.get("operation"), item.get("sent"), item.get("succeeded"), item.get("failed"), item.get("averageRttMs"), item.get("maxRttMs"), reports._ble_failure_reason_text(item)] for item in stats]
    groups = [event for event in record.get("events") or [] if event.get("type") == "sweep-result"]
    if groups:
        yield "参数组合明细", ["组", "请求 MTU", "实际 MTU", "请求连接间隔（ms）", "实际连接间隔（ms）", "成功次数", "失败次数", "最长 RTT（ms）"], [[event.get("group"), event.get("requestedMtu"), event.get("actualMtu"), event.get("requestedConnectionIntervalMs"), event.get("actualConnectionIntervalMs"), (event.get("summary") or {}).get("querySucceeded"), (event.get("summary") or {}).get("queryFailed"), (event.get("summary") or {}).get("maxRttMs")] for event in groups]
    if kind == "wifi-performance" and test_type in {"tcp", "stress", "mqtt-blocking"}:
        headers, values = reports._wifi_tcp_connection_rows(record)
        yield "TCP连接明细", headers, values


def _style_sheet(sheet, widths: list[int]) -> None:
    # Preserve Excel's default worksheet appearance outside the used table.
    # Hiding gridlines makes the unused area look like an accidental white
    # fill, especially when the report is opened at a wide zoom level.
    sheet.sheet_view.showGridLines = True
    sheet.freeze_panes = "A2"
    header_fill = PatternFill("solid", fgColor="EAF0F6")
    thin = Side(style="thin", color="D5DEE8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    row_count, column_count = sheet.max_row, sheet.max_column
    header_font = Font(name="Microsoft YaHei", size=11, bold=True, color="17365D")
    body_font = Font(name="Microsoft YaHei", size=10, color="17365D")
    alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for cell in next(sheet.iter_rows(min_row=1, max_row=1, max_col=column_count)):
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = alignment
        cell.border = border
    sheet.row_dimensions[1].height = 42
    for row_index, cells in enumerate(sheet.iter_rows(min_row=2, max_row=row_count, max_col=column_count), 2):
        wrapped_lines = max(
            1,
            *(max(1, (len(str(cell.value or "")) * 2 + max(width, 1) - 1) // max(width, 1))
              for cell, width in zip(cells, widths)),
        )
        sheet.row_dimensions[row_index].height = min(90, max(30, wrapped_lines * 18))
        for cell in cells:
            cell.font = body_font
            cell.alignment = alignment
            cell.border = border
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[sheet.cell(1, index).column_letter].width = width
    if sheet.max_row > 1:
        sheet.auto_filter.ref = sheet.dimensions


def _write_xlsx(records: list[dict], path: Path, include_details: bool) -> None:
    rows, columns, values = _table_data(records)
    first_original = next((item for item in _originals(records) if item["name"].lower().endswith(".xlsx")), None)
    if first_original:
        workbook = load_workbook(io.BytesIO(base64.b64decode(first_original["content"])), data_only=False)
        # Keep the original workbook intact and add a separate generated summary.
        summary = workbook.create_sheet("性能汇总", 0)
    else:
        workbook = Workbook()
        summary = workbook.active
        summary.title = "性能汇总"
    headers = [label for _key, label in columns]
    summary.append(headers)
    for row in values:
        summary.append(row)
    widths = [min(36, max(12, len(str(label)) * 2, *(len(str(row[index])) for row in values))) for index, label in enumerate(headers)]
    _style_sheet(summary, widths)

    if include_details:
        detail_sheets = {}
        for row in rows:
            tables = [(name, headers, values) for name, headers, values in _detail_tables(row["record"]) if values]
            if not tables:
                # Reports without per-round samples retain their actual result values.
                metrics = row["metrics"]
                tables = [(row["type"], ["判定", *metrics], [[row["verdict"], *metrics.values()]])]
            for name, headers, values in tables:
                key = (name, tuple(headers))
                if key not in detail_sheets:
                    sheet = workbook.create_sheet("详细数据" if not detail_sheets else name[:31])
                    sheet.append(["报告序号", "测试场景", "测试类型", "设备 SN", *headers])
                    detail_sheets[key] = sheet
                sheet = detail_sheets[key]
                for values_row in values:
                    sheet.append([row["source"], row["scene"], row["type"], row["target"], *["-" if value is None else value for value in values_row]])
        for sheet in detail_sheets.values():
            _style_sheet(sheet, [12, 26, 24, 18] + [24] * (sheet.max_column - 4))

        raw_rows = []
        for row in rows:
            for kind in ("events", "transmitted"):
                for index, value in enumerate(row["record"].get(kind) or [], 1):
                    raw_rows.append([row["source"], row["scene"], row["type"], row["target"], kind, index, json.dumps(value, ensure_ascii=False, separators=(",", ":"))])
        if raw_rows:
            if len(raw_rows) >= 1_048_576:
                raise ProtocolError("详细数据超过 Excel 行数限制，请减少报告或取消详细数据")
            raw = workbook.create_sheet("原始事件")
            raw.append(["报告序号", "测试场景", "测试类型", "设备 SN", "数据类型", "序号", "内容"])
            for item in raw_rows:
                raw.append(item)
            _style_sheet(raw, [12, 24, 20, 18, 14, 10, 80])
    _append_original_sheets(workbook, records, skip_first=first_original is not None)
    workbook.active = 0
    workbook.save(path)


def generate_performance_aggregate_report(body: dict) -> dict:
    records = _read_records(body.get("files"))
    formats = body.get("formats")
    if not isinstance(formats, list) or not formats or any(item not in FORMATS for item in formats):
        raise ProtocolError("请选择有效的报告格式")
    formats = list(dict.fromkeys(formats))
    include_details = body.get("includeDetails") is True
    generated = datetime.now().isoformat(timespec="seconds")
    safe_records = records if include_details else [_compact_record(record) for record in records]
    payload = {"generatedAt": generated, "kind": "performance-aggregate", "includeDetails": include_details, "records": safe_records}
    reports.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    title = str(body.get("reportName") or "性能测试报告汇总").strip()
    if not title or len(title) > 80 or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', title) or title.endswith((".", " ")):
        raise ProtocolError("报告名称请填写 1～80 个字符，不能包含路径或特殊文件名符号")
    if title.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        raise ProtocolError("请使用其他报告名称")
    stem = title
    if any((reports.REPORT_ROOT / f"{stem}.{ext}").exists() for ext in [*formats, "zip"]):
        stem = f"{title}_{uuid4().hex[:6]}"
    paths = {item: reports.REPORT_ROOT / f"{stem}.{item}" for item in formats}
    originals = list(_originals(records))
    if originals:
        paths["originals"] = reports.REPORT_ROOT / f"{stem}.zip"
    rendered = {}
    if "json" in paths:
        rendered["json"] = json.dumps(payload, ensure_ascii=False, indent=2)
    if "md" in paths:
        rendered["md"] = _markdown_report(records, generated, include_details, title)
        if originals:
            rendered["md"] += "\n\n## 手写报告原件\n\n[下载完整原报告](" + quote(paths["originals"].name) + ")\n"
    if "html" in paths:
        rendered["html"] = _html_report(records, generated, include_details, title)
    with tempfile.TemporaryDirectory(prefix="aggregate-", dir=reports.REPORT_ROOT) as stage_dir:
        stage_root = Path(stage_dir)
        staged = {item: stage_root / path.name for item, path in paths.items()}
        for item, content in rendered.items():
            staged[item].write_text(content, encoding="utf-8")
        if "xlsx" in staged:
            _write_xlsx(records, staged["xlsx"], include_details)
        if originals:
            with zipfile.ZipFile(staged["originals"], "w", zipfile.ZIP_DEFLATED) as archive:
                for index, original in enumerate(originals, 1):
                    raw = base64.b64decode(original["content"]) if original.get("encoding") == "base64" else original["content"].encode("utf-8")
                    archive.writestr(f"{index}/{Path(original['name']).name}", raw)
        for item, path in paths.items():
            staged[item].replace(path)
    result = {"ok": True, "includeDetails": include_details, "recordCount": len(records), "files": {key: str(value) for key, value in paths.items()}}
    result["downloadNames"] = {"markdown" if key == "md" else key: f"{title}.{'zip' if key == 'originals' else key}" for key in paths}
    result.update({"markdown" if key == "md" else key: str(value) for key, value in paths.items()})
    if "html" in paths:
        result["viewUrl"] = "/reports/" + quote(paths["html"].name)
    return result
