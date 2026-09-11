"""Offline multi-scenario reports; every source keeps its own verdict."""
import html
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from mqtt_protocol import ProtocolError
from automation import performance_reporting as reports
from automation.ble_offline_import import MAX_FILE_BYTES, import_ble_record


_CONNECTION_TYPES = {"timing", "cycle"}
_RTT_TYPES = {"stability", "stress", "parametersweep"}


def _report_rows(records):
    rows = []
    for record in records:
        scene = str((record.get("config") or {}).get("scenario") or "-")
        children = record.get("records") or [] if record.get("testType") == "ble-multi" else [record]
        for child in children:
            if isinstance(child, dict):
                rows.append((scene, child))
    return rows


def _numbers(values):
    return [number for value in values if (number := reports._number(value)) is not None]


def _time_values(record, connection):
    summary = record.get("summary") or {}
    if connection:
        values = _numbers(
            (event.get("metrics") or {}).get("totalMs")
            for event in record.get("events") or []
            if isinstance(event, dict) and event.get("type") == "sample"
        )
        average = reports._number((summary.get("metrics") or summary.get("averageMetrics") or {}).get("totalMs"))
    else:
        values = _numbers(
            event.get("rttMs")
            for event in record.get("events") or []
            if isinstance(event, dict) and event.get("type") == "query-result" and event.get("success") is True
        )
        average = reports._number(summary.get("averageRttMs"))
    minimum = min(values, default=reports._number(summary.get("minRttMs")))
    maximum = max(values, default=reports._number(summary.get("maxRttMs")))
    return " / ".join(reports._report_scalar(value) for value in (minimum, average, maximum))


def _count_values(record):
    summary = record.get("summary") or {}
    sent = summary.get("commandSent", summary.get("querySent", summary.get("requested")))
    succeeded = summary.get("commandSucceeded", summary.get("querySucceeded", summary.get("succeeded")))
    failed = summary.get("commandFailed", summary.get("queryFailed", summary.get("failed")))
    if sent is None and reports._number(succeeded) is not None and reports._number(failed) is not None:
        sent = reports._number(succeeded) + reports._number(failed)
    return " / ".join(reports._report_scalar(value) for value in (sent, succeeded, failed))


def _xlsx_columns(rows):
    types = {str(record.get("testType") or "") for _scene, record in rows}
    targets = {
        str((record.get("config") or {}).get("deviceName") or (record.get("config") or {}).get("target") or "-")
        for _scene, record in rows
    }
    columns = [("scene", "场景 / 记录", 24)]
    if len(targets) > 1:
        columns.append(("target", "设备 SN", 16))
    columns.extend([("type", "测试类型", 18), ("counts", "发送/成功/失败", 18)])
    if types & _CONNECTION_TYPES:
        columns.append(("connection", "最短 / 平均 / 最长连接时长（ms）", 36))
    if types & _RTT_TYPES:
        columns.append(("rtt", "最短 / 平均 / 最长 RTT（ms）", 32))
    if any(any((record.get("summary") or {}).get(key) is not None for key in ("rssiMin", "rssiAverage", "rssiMax")) for _scene, record in rows):
        columns.append(("rssi", "接收 RSSI 最弱/平均/最强（dBm）", 31))
    if any(str(record.get("testType") or "") in _CONNECTION_TYPES | _RTT_TYPES for _scene, record in rows):
        columns.append(("disconnects", "断链", 10))
    return columns


def _write_xlsx(records, path: Path):
    rows = _report_rows(records)
    columns = _xlsx_columns(rows)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "性能汇总"
    # Keep the default Excel grid outside the formatted report table.
    sheet.sheet_view.showGridLines = True
    sheet.freeze_panes = "A2"
    sheet.append([label for _key, label, _width in columns])
    for scene, record in rows:
        config, summary = record.get("config") or {}, record.get("summary") or {}
        test_type = str(record.get("testType") or "")
        values = {
            "scene": scene,
            "target": str(config.get("deviceName") or config.get("target") or "-"),
            "type": reports._report_test_type_name(record),
            "counts": _count_values(record),
            "connection": _time_values(record, True) if test_type in _CONNECTION_TYPES else "-",
            "rtt": _time_values(record, False) if test_type in _RTT_TYPES else "-",
            "rssi": " / ".join(reports._report_scalar(summary.get(key)) for key in ("rssiMin", "rssiAverage", "rssiMax")),
            "disconnects": summary.get("disconnects", 0),
        }
        sheet.append([values[key] for key, _label, _width in columns])

    header_fill = PatternFill("solid", fgColor="EAF0F6")
    alternate_fill = PatternFill("solid", fgColor="F4F7FA")
    thin = Side(style="thin", color="333333")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = Font(name="Microsoft YaHei", size=11, bold=True, color="17365D")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    sheet.row_dimensions[1].height = 42
    for row_index in range(2, sheet.max_row + 1):
        sheet.row_dimensions[row_index].height = 32
        for cell in sheet[row_index]:
            cell.font = Font(name="Microsoft YaHei", size=10, color="17365D")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
    for column_index, (_key, _label, width) in enumerate(columns, 1):
        sheet.column_dimensions[sheet.cell(1, column_index).column_letter].width = width

    scene_column = next(index for index, (key, _label, _width) in enumerate(columns, 1) if key == "scene")
    group_start = 2
    group_index = 0
    while group_start <= sheet.max_row:
        group_end = group_start
        while group_end < sheet.max_row and sheet.cell(group_end + 1, scene_column).value == sheet.cell(group_start, scene_column).value:
            group_end += 1
        if group_index % 2:
            for row_index in range(group_start, group_end + 1):
                for cell in sheet[row_index]:
                    cell.fill = alternate_fill
        if group_end > group_start:
            sheet.merge_cells(start_row=group_start, start_column=scene_column, end_row=group_end, end_column=scene_column)
            merged = sheet.cell(group_start, scene_column)
            merged.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            merged.border = border
        group_start = group_end + 1
        group_index += 1
    workbook.save(path)


def generate_scenario_report(files):
    if not isinstance(files, list) or not 2 <= len(files) <= 50:
        raise ProtocolError("总报告请选择 2～50 个文件")
    if any(not isinstance(item, dict) or not isinstance(item.get("content"), str) for item in files):
        raise ProtocolError("场景文件格式错误")
    if sum(len(item["content"].encode("utf-8")) for item in files) > MAX_FILE_BYTES:
        raise ProtocolError("所选文件合计超过 16 MiB")
    records, seen = [], set()
    for index, item in enumerate(files, 1):
        try:
            record = import_ble_record({"content": item["content"]})["record"]
        except ProtocolError as exc:
            raise ProtocolError(f"第 {index} 个文件：{exc}") from None
        if record["id"] in seen:
            raise ProtocolError(f"第 {index} 个文件的记录 ID 重复，请勿重复选择同一记录")
        seen.add(record["id"])
        records.append(reports._safe_report_record(record))

    generated = datetime.now().isoformat(timespec="seconds")
    passed = sum(record["evaluation"]["passed"] is True for record in records)
    message = f"记录 {len(records)} 份 · 通过 {passed} · 未通过 {len(records) - passed}"
    headers = ["场景 / 记录", "设备 SN", "测试类型", "判定", "发送/成功/失败",
               "连接时长或 RTT（ms）", "接收 RSSI 最弱/平均/最强（dBm）", "断链", "说明"]
    rows, sections, md_sections = [], [], []
    template = ""
    for index, record in enumerate(records, 1):
        scene = record["config"]["scenario"]
        for child in record.get("records", []) if record["testType"] == "ble-multi" else [record]:
            test_type = reports._report_test_type_name(child)
            values = reports._ble_multi_device_values(child)
            rows.append([f"{index}. {scene}", values[0], test_type, *values[1:]])
        payload = {"generatedAt": generated, "record": record}
        rendered = reports._html(payload)
        template = template or rendered
        body = rendered.split("<body>", 1)[1].rsplit("</body>", 1)[0]
        sections.append(f'<section id="scenario-{index}"><h2>{index}. {html.escape(scene)}</h2>{body}</section>')
        md_sections.append(f"\n## {index}. {scene}\n\n" + reports._markdown(payload))

    overview = reports._wifi_table_html("场景与设备对比", headers, rows)
    note = "连接计时显示最低/平均/峰值连接时长；其他测试显示平均/峰值 RTT。不同类型、参数和阈值不合并计算。"
    body = f"<h1>BLE 多场景总报告</h1><p>{html.escape(generated)}</p><p>{message}</p><p>{note}</p>{overview}" + "".join(sections)
    head = template.split("<body>", 1)[0]
    title_start, title_end = head.index("<title>"), head.index("</title>")
    head = head[:title_start] + "<title>BLE 多场景总报告" + head[title_end:]
    html_text = head + "<body>" + body + "</body></html>"
    def md_cell(value):
        return str(value).replace("|", "\\|").replace("\n", "<br>")
    markdown = ["# BLE 多场景总报告", "", message, "", note, "",
                "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    markdown.extend("| " + " | ".join(md_cell(value) for value in row) + " |" for row in rows)
    markdown.extend(md_sections)
    evaluation = {"passed": passed == len(records), "message": message}
    payload = {"generatedAt": generated, "kind": "ble-scenario-report", "evaluation": evaluation, "records": records}
    # Validate and render all sources before creating any output files.
    reports.REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    scenes = list(dict.fromkeys(str((record.get("config") or {}).get("scenario") or "").strip() for record in records))
    scene_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f.]+', "_", "_".join(scenes)).strip(" _")[:80] or "未命名场景"
    types = list(dict.fromkeys(reports._report_test_type_name(child) for record in records for _scene, child in _report_rows([record])))
    type_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f.]+', "_", "_".join(types)).strip(" _")[:80] or "未命名类型"
    stem = f"{scene_stem}_{type_stem}_BLE多场景总报告_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:12]}"
    paths = {ext: reports.REPORT_ROOT / f"{stem}.{ext}" for ext in ("html", "md", "json", "xlsx")}
    _write_xlsx(records, paths["xlsx"])
    paths["html"].write_text(html_text, encoding="utf-8")
    paths["md"].write_text("\n".join(markdown), encoding="utf-8")
    paths["json"].write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "html": str(paths["html"]), "markdown": str(paths["md"]), "json": str(paths["json"]), "xlsx": str(paths["xlsx"]),
            "viewUrl": "/reports/" + quote(paths["html"].name), "scenario": "多场景总报告", "evaluation": evaluation}
