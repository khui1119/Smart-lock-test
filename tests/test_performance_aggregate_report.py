import json
import base64
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import Workbook, load_workbook

from mqtt_protocol import ProtocolError
from automation import performance_aggregate_report as aggregate
from automation import performance_reporting as reports


def _ble_record(identity="ble-1"):
    metrics = {"scanMs": 10, "connectMs": 20, "serviceMs": 30, "notifyMs": 5, "authMs": 10, "totalMs": 75}
    return {
        "id": identity, "kind": "ble-performance", "testType": "timing",
        "config": {"scenario": "近距离", "target": "000004", "thresholds": {"maxFailureRate": 0}, "authKeyHex": "SECRET"},
        "elapsedSeconds": 2, "summary": {"requested": 2, "succeeded": 2, "failed": 0, "metrics": metrics},
        "evaluation": {"passed": True, "message": "通过", "checks": []},
        "events": [{"type": "sample", "sample": 1, "metrics": {**metrics, "totalMs": 70}}, {"type": "sample", "sample": 2, "metrics": {**metrics, "totalMs": 80}}],
        "transmitted": [{"command": "run"}],
    }


def _wifi_record(identity="wifi-1"):
    return {
        "id": identity, "kind": "wifi-performance", "testType": "ping",
        "config": {"scenario": "隔墙", "target": "000005", "thresholds": {"maxAverageMs": 100, "maxLossPercent": 1}, "mqtt": {"password": "SECRET"}},
        "elapsedSeconds": 3, "summary": {"sent": 10, "received": 9, "averageMs": 12.5, "p95Ms": 18, "maxMs": 20, "lossPercent": 10},
        "evaluation": {"passed": False, "message": "未通过", "checks": []}, "events": [],
    }


def _source(record):
    return {"name": f"{record['id']}.json", "content": json.dumps({"generatedAt": "2026-09-11T12:00:00", "record": record})}


def _manual_xlsx(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "性能汇总"
    for row in rows:
        sheet.append(row)
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    return {"name": "手写报告.xlsx", "encoding": "base64", "content": base64.b64encode(stream.getvalue()).decode()}


def test_manual_xlsx_and_csv_rows_can_join_platform_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    manual = _manual_xlsx([
        ["测试场景", "类别", "测试类型", "设备 SN", "判定条件", "判定", "测试时长（秒）", "自定义温度（℃）"],
        ["手写场景", "环境记录", "人工检查", "000004", "温度 <= 50", "通过", 12, 36.5],
    ])
    csv_source = {"name": "补充.csv", "content": "测试场景,测试类型,判定,备注\n远距离,人工复核,失败,信号弱\n"}
    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(_ble_record()), manual, csv_source], "formats": ["xlsx", "json"], "includeDetails": False,
    })
    assert result["recordCount"] == 3
    workbook = load_workbook(result["xlsx"], data_only=True)
    sheet = workbook.worksheets[0]
    headers = [cell.value for cell in sheet[1]]
    rows = [{header: sheet.cell(row, index + 1).value for index, header in enumerate(headers)} for row in (2, 3, 4)]
    assert rows[1]["测试场景"] == "手写场景"
    assert rows[1]["测试类型"] == "人工检查"
    assert rows[1]["自定义温度（℃）"] == 36.5
    assert rows[2]["备注"] == "信号弱"
    workbook.close()
    saved = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert [record["kind"] for record in saved["records"]] == ["ble-performance", "manual-performance", "manual-performance"]


def test_manual_table_without_standard_headers_keeps_custom_values(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    manual = _manual_xlsx([["名称", "名称", None], ["自写", "通过", 36.5]])
    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(_ble_record()), manual], "formats": ["xlsx"],
    })
    workbook = load_workbook(result["xlsx"], data_only=True)
    sheet = workbook.worksheets[0]
    headers = [cell.value for cell in sheet[1]]
    row = {header: sheet.cell(3, index + 1).value for index, header in enumerate(headers)}
    assert row["测试场景"] == "手写报告"
    assert row["类别"] == "手写报告"
    assert row["测试类型"] == "自写报告"
    assert row["名称"] == "自写"
    assert row["名称 2"] == "通过"
    assert row["列 3"] == 36.5
    workbook.close()


def test_manual_single_row_is_kept_and_empty_table_is_rejected():
    records = aggregate._manual_records([["只有一行", 123]], "我的记录.csv")
    assert len(records) == 1
    assert records[0]["config"]["scenario"] == "我的记录"
    assert records[0]["manual"]["metrics"] == {"列 1": "只有一行", "列 2": 123}
    with pytest.raises(ProtocolError, match="没有数据"):
        aggregate._manual_records([[None, ""]], "空表.xlsx")


def test_mixed_ble_wifi_aggregate_exports_selected_formats_and_details(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(_ble_record()), _source(_wifi_record())],
        "formats": ["xlsx", "html", "md", "json"], "includeDetails": True,
    })

    assert result["recordCount"] == 2 and result["includeDetails"] is True
    assert all(Path(result[key]).is_file() for key in ("xlsx", "html", "markdown", "json"))
    assert "近距离" in Path(result["html"]).read_text(encoding="utf-8")
    assert "隔墙" in Path(result["markdown"]).read_text(encoding="utf-8")
    saved = Path(result["json"]).read_text(encoding="utf-8")
    assert "SECRET" not in saved
    payload = json.loads(saved)
    assert {item["kind"] for item in payload["records"]} == {"ble-performance", "wifi-performance"}

    workbook = load_workbook(result["xlsx"], data_only=True)
    assert workbook.sheetnames[0:2] == ["性能汇总", "详细数据"]
    assert "原始事件" in workbook.sheetnames
    summary = workbook["性能汇总"]
    headers = [cell.value for cell in summary[1]]
    assert headers.index("判定条件") < headers.index("判定")
    assert "最短 / 平均 / 最长耗时（ms）" in headers
    assert "平均时延（ms）" in headers
    assert all(cell.value not in {None, ""} for row in summary.iter_rows() for cell in row)
    assert Path(result["xlsx"]).name == "性能测试报告汇总.xlsx"
    assert summary.max_row == 3 and summary.row_dimensions[1].height == 42
    assert summary.column_dimensions["A"].width >= 12
    assert workbook["原始事件"].max_row == 4
    workbook.close()


def test_ble_stress_type_verdict_and_metrics_are_not_duplicated(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    stress = _ble_record("ble-stress")
    stress.update(
        testType="stress",
        summary={"commandSent": 10, "commandSucceeded": 9, "commandFailed": 1, "lossPercent": 10,
                 "minRttMs": 10, "averageRttMs": 15, "maxRttMs": 20,
                 "rssiMin": -70, "rssiAverage": -65, "rssiMax": -60},
        evaluation={"passed": False, "message": "自定义失败消息", "checks": [
            {"name": "指令失败率", "actual": 10, "operator": "<=", "limit": 1, "passed": False},
        ]},
        events=[{"type": "query-result", "success": True, "rttMs": 10}, {"type": "query-result", "success": True, "rttMs": 20}],
    )
    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(stress), _source(_wifi_record())], "formats": ["xlsx"], "includeDetails": False,
    })
    workbook = load_workbook(result["xlsx"], data_only=True)
    sheet = workbook.worksheets[0]
    headers = [cell.value for cell in sheet[1]]
    row = {header: sheet.cell(2, index + 1).value for index, header in enumerate(headers)}
    assert row["测试类型"] == "BLE 连续业务压力测试"
    assert row["判定"] == "失败"
    assert "指令失败率：10 <= 1（失败）" in row["判定条件"]
    assert row["发送 / 成功 / 失败"] == "10 / 9 / 1"
    assert row["最短 / 平均 / 最长耗时（ms）"] == "RTT：10 / 15 / 20"
    assert headers.count("最短 / 平均 / 最长耗时（ms）") == 1
    assert row["接收 RSSI 最弱 / 平均 / 最强（dBm）"] == "-70 / -65 / -60"
    assert {"指令发送", "指令成功", "指令失败", "平均 RTT（ms）", "峰值 RTT（ms）"}.isdisjoint(headers)
    assert sum("RSSI" in header for header in headers) == 1
    assert "连续应答驱动" not in headers
    assert sheet.sheet_view.showGridLines is True
    workbook.close()


def test_ble_concurrency_xlsx_contains_each_business_instruction(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)

    def concurrency_record(identity):
        record = _ble_record(identity)
        record.update(
            testType="ble-concurrency",
            summary={
                "requestedConcurrentClients": 3, "verifiedConcurrentClients": 3,
                "clientsSucceeded": 3, "clientsFailed": 0, "clientsStopped": 0,
                "querySent": 900, "querySucceeded": 900, "queryFailed": 0,
                "businessSent": 900, "businessSucceeded": 899, "businessFailed": 1,
                "businessFailureRate": 0.111,
                "instructionStats": [
                    {"operation": "all-config", "name": "查询全部配置", "sent": 300,
                     "succeeded": 300, "failed": 0, "averageRttMs": 25, "maxRttMs": 55},
                    {"operation": "device-info", "name": "查询设备信息", "sent": 300,
                     "succeeded": 299, "failed": 1, "averageRttMs": 30, "maxRttMs": 80},
                    {"operation": "lock", "name": "关锁", "sent": 150,
                     "succeeded": 150, "failed": 0, "averageRttMs": 35, "maxRttMs": 65},
                    {"operation": "unlock", "name": "开锁", "sent": 150,
                     "succeeded": 150, "failed": 0, "averageRttMs": 34, "maxRttMs": 60},
                ],
            },
            events=[],
        )
        return record

    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(concurrency_record("ble-concurrency-1")),
                  _source(concurrency_record("ble-concurrency-2"))],
        "formats": ["xlsx"], "includeDetails": False,
    })
    workbook = load_workbook(result["xlsx"], data_only=True)
    sheet = workbook.worksheets[0]
    headers = [cell.value for cell in sheet[1]]
    row = {header: sheet.cell(2, index + 1).value for index, header in enumerate(headers)}
    counts = row["各业务指令发送/成功/失败（次）"]
    rtts = row["各业务指令平均/最长 RTT（ms）"]
    assert all(name in counts for name in ("查询全部配置", "查询设备信息", "关锁", "开锁"))
    assert "查询设备信息：300 / 299 / 1" in counts
    assert "查询全部配置：25.00 / 55.00" in rtts
    assert "查询设备信息：30.00 / 80.00" in rtts
    workbook.close()


def test_summary_only_writes_only_requested_format(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(_ble_record()), _source(_wifi_record())],
        "formats": ["xlsx"], "includeDetails": False,
    })
    assert set(result["files"]) == {"xlsx"}
    assert "html" not in result and "viewUrl" not in result
    workbook = load_workbook(result["xlsx"], data_only=True)
    assert workbook.sheetnames == ["性能汇总"]
    workbook.close()


@pytest.mark.parametrize("formats", [[], ["pdf"], "xlsx"])
def test_invalid_format_does_not_write_files(tmp_path, monkeypatch, formats):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    with pytest.raises(ProtocolError, match="格式"):
        aggregate.generate_performance_aggregate_report({"files": [_source(_ble_record()), _source(_wifi_record())], "formats": formats})
    assert not list(tmp_path.iterdir())


def test_duplicate_and_unsupported_reports_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    source = _source(_ble_record())
    with pytest.raises(ProtocolError, match="重复"):
        aggregate.generate_performance_aggregate_report({"files": [source, source], "formats": ["xlsx"]})
    bad = {"content": json.dumps({"record": {"id": "x", "kind": "mqtt-protocol"}})}
    with pytest.raises(ProtocolError, match="蓝牙性能和 WiFi 性能"):
        aggregate.generate_performance_aggregate_report({"files": [source, bad], "formats": ["xlsx"]})
    assert not list(tmp_path.iterdir())


def test_http_route_aggregates_without_hardware(monkeypatch):
    from mqtt_visual_runner import Handler

    calls = []
    monkeypatch.setattr("mqtt_visual_runner.generate_performance_aggregate_report", lambda body: {"ok": True, "received": body})
    body = {"files": [{}, {}], "formats": ["xlsx"]}
    handler = SimpleNamespace(path="/api/performance/aggregate-report", read_json=lambda: body, write_json=lambda payload, **kwargs: calls.append(payload))
    Handler.do_POST(handler)
    assert calls == [{"ok": True, "received": body}]


def test_http_body_limit_covers_aggregate_route():
    from mqtt_visual_runner import Handler

    handler = SimpleNamespace(path="/api/performance/aggregate-report", headers={"Content-Length": str(101 * 1024 * 1024)})
    with pytest.raises(ProtocolError, match="请求过大"):
        Handler.read_json(handler)
    assert handler.close_connection


def test_wifi_suite_recursively_removes_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    suite = {
        "id": "suite-1", "kind": "wifi-performance-suite", "testType": "wifi-suite",
        "config": {"scenario": "全套", "token": "TOP_SECRET"},
        "records": [_wifi_record("suite-ping"), {**_wifi_record("suite-tcp"), "testType": "tcp", "summary": {"averageRate": 12}}],
    }
    result = aggregate.generate_performance_aggregate_report({
        "files": [_source(_ble_record()), _source(suite)], "formats": ["json"], "includeDetails": True,
    })
    saved = Path(result["json"]).read_text(encoding="utf-8")
    assert "TOP_SECRET" not in saved
    assert "SECRET" not in saved


def test_all_wifi_report_types_and_multi_records_are_aggregated(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    records = []
    summaries = {
        "ping": {"sent": 10, "received": 10, "averageMs": 8, "p95Ms": 12, "maxMs": 14, "lossPercent": 0},
        "tcp": {"averageRate": 22, "peakRate": 25, "intervals": [{}], "exitCode": 0},
        "udp": {"averageRate": 8, "peakRate": 9, "jitterMs": 2, "lossPercent": 0},
        "stress": {"tcp": {"averageRate": 18, "peakRate": 20}, "ping": {"averageMs": 9, "lossPercent": 0}},
        "mqtt-blocking": {"tcp": {"averageRate": 16, "peakRate": 18}, "ping": {"averageMs": 10, "lossPercent": 0}, "mqtt": {"sent": 5, "received": 5, "lossPercent": 0, "averageRttMs": 20, "p95RttMs": 25, "maxRttMs": 30}},
        "mqtt-concurrency": {"mqtt": {"totalRequests": 20, "succeeded": 20, "timedOut": 0, "tps": 10, "averageRttMs": 15, "p95RttMs": 20, "maxRttMs": 25, "lossPercent": 0}},
        "wifi-stability": {"mqtt": {"averageRttMs": 12, "deviceDisconnectReports": 0, "brokerDisconnects": 0, "business": {}}},
    }
    for index, (test_type, summary) in enumerate(summaries.items(), 1):
        record = _wifi_record(f"wifi-{index}")
        record.update(testType=test_type, summary=summary)
        records.append(record)
    multi = {
        "id": "wifi-multi-1", "kind": "wifi-performance", "testType": "wifi-multi",
        "config": {"scenario": "两台并行"}, "evaluation": {"passed": True, "message": "通过"},
        "records": [{**_wifi_record("multi-a"), "config": {"target": "000004"}}, {**_wifi_record("multi-b"), "config": {"target": "000005"}}],
    }
    sources = [_source(record) for record in records] + [_source(multi)]
    result = aggregate.generate_performance_aggregate_report({"files": sources, "formats": ["xlsx"], "includeDetails": False})
    workbook = load_workbook(result["xlsx"], data_only=True)
    sheet = workbook.worksheets[0]
    headers = [cell.value for cell in sheet[1]]
    assert sheet.max_row == 10
    assert {"平均时延（ms）", "平均吞吐（Mbps）", "抖动（ms）", "MQTT 平均 RTT（ms）", "总请求量（条）"}.issubset(headers)
    workbook.close()


def test_xlsx_failure_leaves_no_partial_report_files(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    monkeypatch.setattr(aggregate, "_write_xlsx", lambda *_args: (_ for _ in ()).throw(ProtocolError("xlsx failed")))
    with pytest.raises(ProtocolError, match="xlsx failed"):
        aggregate.generate_performance_aggregate_report({
            "files": [_source(_ble_record()), _source(_wifi_record())],
            "formats": ["html", "md", "json", "xlsx"], "includeDetails": True,
        })
    assert not list(tmp_path.iterdir())


def test_original_workbook_and_custom_name_are_preserved(tmp_path, monkeypatch):
    import zipfile
    from openpyxl.styles import PatternFill
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "我自己的报告"
    sheet.merge_cells("A1:C1")
    sheet["A1"] = "自定义标题"
    sheet["A1"].fill = PatternFill("solid", fgColor="FFCC00")
    sheet["A2"] = "=1+2"
    sheet.column_dimensions["A"].width = 35
    workbook.create_sheet("第二页")["B2"] = "保留全部工作表"
    stream = io.BytesIO()
    workbook.save(stream)
    source = {"name": "原稿.xlsx", "encoding": "base64", "content": base64.b64encode(stream.getvalue()).decode()}
    result = aggregate.generate_performance_aggregate_report({"files": [_source(_ble_record()), source], "formats": ["xlsx", "html", "md"], "reportName": "我的测试"})
    assert Path(result["xlsx"]).name == "我的测试.xlsx"
    saved = load_workbook(result["xlsx"], data_only=False)
    assert saved["我自己的报告"]["A2"].value == "=1+2"
    assert str(saved["我自己的报告"].merged_cells) == "A1:C1"
    assert saved["我自己的报告"]["A1"].fill.fgColor.rgb == "00FFCC00"
    assert saved["第二页"]["B2"].value == "保留全部工作表"
    saved.close()
    with zipfile.ZipFile(result["originals"]) as archive:
        assert archive.read("1/原稿.xlsx") == stream.getvalue()
    md = Path(result["markdown"]).read_text(encoding="utf-8")
    assert "# 我的测试" in md and "**判定条件**" in md
    assert all(line.count(" | ") <= 3 for line in md.splitlines() if line.startswith("| "))
    second = aggregate.generate_performance_aggregate_report({"files": [_source(_ble_record()), source], "formats": ["xlsx"], "reportName": "我的测试"})
    assert second["xlsx"] != result["xlsx"]
    assert second["downloadNames"]["xlsx"] == "我的测试.xlsx"
    assert result["downloadNames"]["markdown"] == "我的测试.md"
    assert "&gt;" not in md and "&lt;" not in md and "<br>" not in md


def test_detail_formatting_scans_dimensions_only_once(monkeypatch):
    from openpyxl.worksheet.worksheet import Worksheet
    sheet = Workbook().active
    sheet.append(["序号", "内容"])
    for index in range(2000):
        sheet.append([index, "完整明细"])
    scans = []
    original = Worksheet.max_column.fget
    monkeypatch.setattr(Worksheet, "max_column", property(lambda self: (scans.append(1), original(self))[1]))
    aggregate._style_sheet(sheet, [12, 30])
    assert len(scans) == 1
    assert sheet.cell(2001, 2).value == "完整明细"
    assert sheet.cell(2001, 2).alignment.wrap_text


def test_xlsx_detail_rows_contain_samples_not_internal_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    result = aggregate.generate_performance_aggregate_report({"files": [_source(_ble_record()), _source(_wifi_record())], "formats": ["xlsx"], "includeDetails": True})
    book = load_workbook(result["xlsx"], data_only=True)
    sheet = book["详细数据"]
    headers = [cell.value for cell in sheet[1]]
    assert "轮次" in headers
    assert {"数据路径", "项目名称", "值"}.isdisjoint(headers)
    assert sheet.max_row == 3
    assert sheet.cell(2, 5).value == "1"
    assert sheet.cell(3, 5).value == "2"
    assert not any(str(cell.value).startswith(("config.", "summary.", "evaluation.")) for row in sheet for cell in row)
    book.close()
