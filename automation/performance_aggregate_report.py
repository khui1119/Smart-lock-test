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
        return _manual_records([list(row) for row in sheet.iter_rows(values_only=True)], source_name)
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
        return _manual_records(list(csv.reader(io.StringIO(content.lstrip("\ufeff")))), name)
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


def _html_report(records: list[dict], generated: str, include_details: bool) -> str:
    rows, columns, values = _table_data(records)
    headers = [label for _key, label in columns]
    summary = reports._wifi_table_html("报告汇总", headers, values)
    passed = sum((row["record"].get("evaluation") or {}).get("passed") is True for row in rows)
    details = []
    if include_details:
        for index, record in enumerate(records, 1):
            if record.get("kind") == "manual-performance":
                continue
            rendered = reports._html({"generatedAt": generated, "record": record})
            body = rendered.split("<body>", 1)[1].rsplit("</body>", 1)[0]
            scene = str((record.get("config") or {}).get("scenario") or f"报告 {index}")
            details.append(f'<section class="aggregate-detail"><h2>{index}. {html.escape(scene)}</h2>{body}</section>')
    template_record = next((record for record in records if record.get("kind") != "manual-performance"), {
        "kind": "wifi-performance", "testType": "ping", "config": {}, "summary": {},
        "evaluation": {"passed": None, "message": "未判定", "checks": []},
    })
    template = reports._html({"generatedAt": generated, "record": template_record})
    head = template.split("<body>", 1)[0]
    head = re.sub(r"<title>.*?</title>", "<title>性能测试报告汇总</title>", head, count=1, flags=re.S)
    body = f"<h1>性能测试报告汇总</h1><p>{html.escape(generated)}</p><p>记录 {len(rows)} 条 · 通过 {passed} · 未通过 {len(rows) - passed}</p>{summary}{''.join(details)}"
    return f"{head}<body>{body}</body></html>"


def _markdown_report(records: list[dict], generated: str, include_details: bool) -> str:
    rows, columns, values = _table_data(records)
    headers = [label for _key, label in columns]
    cell = lambda value: str(value).replace("|", "\\|").replace("\n", "<br>")
    passed = sum((row["record"].get("evaluation") or {}).get("passed") is True for row in rows)
    lines = ["# 性能测试报告汇总", "", generated, "", f"记录 {len(rows)} 条 · 通过 {passed} · 未通过 {len(rows) - passed}", "",
             "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines.extend("| " + " | ".join(cell(value) for value in row) + " |" for row in values)
    if include_details:
        for index, record in enumerate(records, 1):
            if record.get("kind") == "manual-performance":
                continue
            scene = str((record.get("config") or {}).get("scenario") or f"报告 {index}")
            lines.extend(["", f"## {index}. {scene}", "", reports._markdown({"generatedAt": generated, "record": record})])
    return "\n".join(lines)


def _flatten(value: object, prefix: str = ""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _flatten(child, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, list):
        for index, child in enumerate(value, 1):
            yield from _flatten(child, f"{prefix}[{index}]")
    else:
        yield prefix, value


def _style_sheet(sheet, widths: list[int]) -> None:
    # Preserve Excel's default worksheet appearance outside the used table.
    # Hiding gridlines makes the unused area look like an accidental white
    # fill, especially when the report is opened at a wide zoom level.
    sheet.sheet_view.showGridLines = True
    sheet.freeze_panes = "A2"
    header_fill = PatternFill("solid", fgColor="EAF0F6")
    thin = Side(style="thin", color="D5DEE8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = Font(name="Microsoft YaHei", size=11, bold=True, color="17365D")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    sheet.row_dimensions[1].height = 42
    for row_index in range(2, sheet.max_row + 1):
        wrapped_lines = max(
            1,
            *(max(1, (len(str(cell.value or "")) * 2 + max(width, 1) - 1) // max(width, 1))
              for cell, width in zip(sheet[row_index], widths)),
        )
        sheet.row_dimensions[row_index].height = min(90, max(30, wrapped_lines * 18))
        for cell in sheet[row_index]:
            cell.font = Font(name="Microsoft YaHei", size=10, color="17365D")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[sheet.cell(1, index).column_letter].width = width
    if sheet.max_row > 1:
        sheet.auto_filter.ref = sheet.dimensions


def _write_xlsx(records: list[dict], path: Path, include_details: bool) -> None:
    rows, columns, values = _table_data(records)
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
        details = workbook.create_sheet("详细数据")
        details.append(["报告序号", "测试场景", "测试类型", "设备 SN", "数据路径", "值"])
        for row in rows:
            source = row["source"]
            record = row["record"]
            for section in ("config", "summary", "evaluation"):
                for key, value in _flatten(record.get(section) or {}, section):
                    details.append([source, row["scene"], row["type"], row["target"], key, "-" if value is None else value if isinstance(value, (str, int, float, bool)) else json.dumps(value, ensure_ascii=False)])
        _style_sheet(details, [12, 26, 20, 18, 42, 36])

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
    leaves = [record for _source, record in _leaf_records(records)]
    scenes = "_".join(dict.fromkeys(str((record.get("config") or {}).get("scenario") or "未命名场景").strip() for record in leaves))
    types = "_".join(dict.fromkeys(str((record.get("manual") or {}).get("type") or reports._report_test_type_name(record)) for record in leaves))
    label = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f.]+', "_", f"{scenes}_{types}").strip(" _")[:140]
    stem = f"{label}_性能测试报告汇总_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:12]}"
    paths = {item: reports.REPORT_ROOT / f"{stem}.{item}" for item in formats}
    rendered = {}
    if "json" in paths:
        rendered["json"] = json.dumps(payload, ensure_ascii=False, indent=2)
    if "md" in paths:
        rendered["md"] = _markdown_report(records, generated, include_details)
    if "html" in paths:
        rendered["html"] = _html_report(records, generated, include_details)
    with tempfile.TemporaryDirectory(prefix="aggregate-", dir=reports.REPORT_ROOT) as stage_dir:
        stage_root = Path(stage_dir)
        staged = {item: stage_root / path.name for item, path in paths.items()}
        for item, content in rendered.items():
            staged[item].write_text(content, encoding="utf-8")
        if "xlsx" in staged:
            _write_xlsx(records, staged["xlsx"], include_details)
        for item, path in paths.items():
            staged[item].replace(path)
    result = {"ok": True, "includeDetails": include_details, "recordCount": len(records), "files": {key: str(value) for key, value in paths.items()}}
    result.update({"markdown" if key == "md" else key: str(value) for key, value in paths.items()})
    if "html" in paths:
        result["viewUrl"] = "/reports/" + quote(paths["html"].name)
    return result
