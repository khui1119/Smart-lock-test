import copy
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from mqtt_protocol import ProtocolError
from automation import ble_offline_import as offline
from automation import performance_reporting as reports


TARGETS = ["SN-A", "SN-B"]


def _rows(status="completed"):
    manifest = {"type": "manifest", "format": "bleperf", "version": 2, "id": "batch-id",
                "firmware": "test", "testType": "timing",
                "config": {"target": TARGETS[0], "targets": TARGETS, "wifiDuringTest": "off",
                           "scenario": "batch", "thresholds": {}}}
    rows = [manifest]
    index = 1
    for device_index, target in enumerate(TARGETS):
        rows.append({"type": "sample", "id": "batch-id", "eventIndex": index,
                     "deviceIndex": device_index, "target": target, "sample": 1,
                     "scanRssi": -50, "metrics": {"scanMs": 1, "connectMs": 2,
                     "serviceMs": 1, "notifyMs": 1, "authMs": 1, "totalMs": 6}})
        index += 1
        rows.append({"type": "device-result", "id": "batch-id", "eventIndex": index,
                     "deviceIndex": device_index, "target": target, "status": status,
                     "elapsedMs": 10, "summary": {"requested": 1, "succeeded": 1,
                     "failed": 0, "txPowerVerified": True, "actualTxPowerDbm": 9, "metrics": {"totalMs": 6}}})
        index += 1
    rows.append({"type": "result", "id": "batch-id", "eventIndex": index,
                 "status": status, "summary": {}})
    return rows


def _body(rows):
    return {"content": "\n".join(json.dumps(row) for row in rows) + "\n"}


def _scene(scene, identity):
    rows = _rows()
    rows[0]["config"]["scenario"] = scene
    for row in rows:
        row["id"] = identity
    return _body(rows)


def test_multi_scenario_report_contains_all_devices_and_failed_verdict(monkeypatch, tmp_path):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    first = _scene("近距离", "scene-1")
    rows = _rows("stopped")
    rows[0]["config"]["scenario"] = "隔墙 <script>alert(1)</script>"
    for row in rows:
        row["id"] = "scene-2"
    result = offline.generate_ble_offline_report({"files": [first, _body(rows)]})
    assert not result["evaluation"]["passed"]
    assert Path(result["xlsx"]).name.startswith("近距离_隔墙 _script_alert(1)_script_BLE 连接时长_BLE多场景总报告_")
    assert "记录 2 份" in result["evaluation"]["message"]
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert len(payload["records"]) == 2
    assert payload["records"][0]["evaluation"]["passed"]
    assert not payload["records"][1]["evaluation"]["passed"]
    rendered = Path(result["html"]).read_text(encoding="utf-8")
    assert rendered.count("<html") == 1 and rendered.count("<body>") == 1
    assert "<script>alert(1)</script>" not in rendered
    assert "近距离" in rendered and "隔墙" in rendered
    assert "SN-A" in rendered and "SN-B" in rendered
    assert "场景与设备对比" in rendered and "阈值判定明细" in rendered
    assert "隔墙" in Path(result["markdown"]).read_text(encoding="utf-8")
    workbook = load_workbook(result["xlsx"], read_only=False, data_only=True)
    sheet = workbook["性能汇总"]
    headers = [cell.value for cell in sheet[1]]
    assert headers == ["场景 / 记录", "设备 SN", "测试类型", "发送/成功/失败",
                       "最短 / 平均 / 最长连接时长（ms）", "接收 RSSI 最弱/平均/最强（dBm）", "断链"]
    assert sheet.max_row == 5
    assert sheet["B2"].value == "SN-A" and sheet["B3"].value == "SN-B"
    assert sheet["E2"].value == "6 / 6 / 6"
    assert "A2:A3" in {str(item) for item in sheet.merged_cells.ranges}
    workbook.close()


def test_xlsx_summary_adds_rtt_only_for_query_tests(monkeypatch, tmp_path):
    from automation import ble_scenario_report

    rows = [
        ("连接", {"testType": "timing", "config": {"target": "000004"},
                 "summary": {"requested": 2, "succeeded": 2, "failed": 0, "metrics": {"totalMs": 15},
                             "rssiMin": -80, "rssiAverage": -75, "rssiMax": -70},
                 "events": [{"type": "sample", "metrics": {"totalMs": 10}}, {"type": "sample", "metrics": {"totalMs": 20}}]}),
        ("压测", {"testType": "stress", "config": {"target": "000004"},
                 "summary": {"querySent": 2, "querySucceeded": 2, "queryFailed": 0, "averageRttMs": 7,
                             "maxRttMs": 9, "rssiMin": -82, "rssiAverage": -76, "rssiMax": -71, "disconnects": 1},
                 "events": [{"type": "query-result", "success": True, "rttMs": 5}, {"type": "query-result", "success": True, "rttMs": 9}]})
    ]
    monkeypatch.setattr(ble_scenario_report, "_report_rows", lambda _records: rows)
    path = tmp_path / "dynamic.xlsx"

    ble_scenario_report._write_xlsx([], path)

    workbook = load_workbook(path, data_only=True)
    sheet = workbook["性能汇总"]
    headers = [cell.value for cell in sheet[1]]
    assert "设备 SN" not in headers
    assert "最短 / 平均 / 最长连接时长（ms）" in headers
    assert "最短 / 平均 / 最长 RTT（ms）" in headers
    assert sheet.cell(2, headers.index("最短 / 平均 / 最长连接时长（ms）") + 1).value == "10 / 15 / 20"
    assert sheet.cell(3, headers.index("最短 / 平均 / 最长 RTT（ms）") + 1).value == "5 / 7 / 9"
    assert sheet.sheet_view.showGridLines is True
    workbook.close()


@pytest.mark.parametrize("files", [[], [{}], [{}, {}], [_scene("A", "same"), _scene("A", "same")],
                                   [_scene("A", "a"), {"content": "broken"}], [{}] * 51])
def test_multi_scenario_invalid_sources_do_not_write_reports(monkeypatch, tmp_path, files):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    with pytest.raises(ProtocolError):
        offline.generate_ble_offline_report({"files": files})
    assert not list(tmp_path.iterdir())


def test_multi_scenario_combined_size_limit(monkeypatch, tmp_path):
    from automation import ble_scenario_report
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    monkeypatch.setattr(ble_scenario_report, "MAX_FILE_BYTES", 5)
    with pytest.raises(ProtocolError, match="合计"):
        offline.generate_ble_offline_report({"files": [{"content": "中文"}, {"content": "x"}]})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("test_type", sorted(offline.TEST_TYPES))
def test_scenario_report_mixes_v1_types_with_v2_and_preserves_sn(monkeypatch, tmp_path, test_type):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    source = _rows()
    single = [source[0], source[1], source[2]]
    single[0].update(version=1, testType=test_type)
    single[0]["config"].update(target="000004", scenario="单设备")
    single[0]["config"].pop("targets")
    single[-1]["type"] = "result"
    for row in single:
        row["id"] = "single"
        row.pop("deviceIndex", None)
        row.pop("target", None)
    result = offline.generate_ble_offline_report({"files": [_body(single), _scene("多设备", "multi")]})
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert len(payload["records"]) == 2
    assert payload["records"][0]["config"]["target"] == "000004"
    for field in ("html", "markdown"):
        content = Path(result[field]).read_text(encoding="utf-8")
        assert "000004" in content and "SN-A" in content and "SN-B" in content


def test_v2_true_grouping_and_shape():
    record = offline.import_ble_record(_body(_rows()))["record"]
    assert record["testType"] == "ble-multi"
    assert record["evaluation"]["passed"]
    assert record["config"]["targets"] == TARGETS
    assert record["config"]["target"] == TARGETS[0]
    assert record["config"]["parallelDeviceCount"] == 2
    assert [item["target"] for item in record["records"]] == TARGETS
    assert all(item["events"] and item["target"] in TARGETS for item in record["records"])


@pytest.mark.parametrize("mutate", [
    lambda r: r[1].update({"deviceIndex": 1}),
    lambda r: r[1].update({"target": "WRONG"}),
    lambda r: r[1].update({"eventIndex": 9}),
    lambda r: r.insert(-1, copy.deepcopy(r[1])),
    lambda r: r.__setitem__(-1, {**r[-1], "eventIndex": 1}),
])
def test_v2_rejects_bad_device_or_global_contract(mutate):
    rows = _rows()
    mutate(rows)
    with pytest.raises(ProtocolError):
        offline.import_ble_record(_body(rows))


def test_v2_rejects_same_id_wrong_index_and_events_after_terminal():
    rows = _rows()
    rows[2]["deviceIndex"] = 1
    with pytest.raises(ProtocolError):
        offline.import_ble_record(_body(rows))
    rows = _rows()
    rows.insert(-1, {"type": "sample", "id": "batch-id", "eventIndex": 5,
                     "deviceIndex": 0, "target": "SN-A"})
    with pytest.raises(ProtocolError):
        offline.import_ble_record(_body(rows))


@pytest.mark.parametrize("status", ["failed", "stopped"])
def test_v2_failure_and_stop_never_pass(status):
    record = offline.import_ble_record(_body(_rows(status)))["record"]
    assert not record["evaluation"]["passed"]


def test_v2_bad_tail_and_missing_final_rejected():
    recovered = offline.import_ble_record({"content": _body(_rows())["content"][:-2] + "{"})["record"]
    assert not recovered["offline"]["complete"]
    recovered = offline.import_ble_record(_body(_rows()[:-1]))["record"]
    assert not recovered["offline"]["complete"]


def test_v2_report_saves_total_and_each_device(monkeypatch, tmp_path):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    calls = []
    real = reports.save_performance_report
    monkeypatch.setattr(offline, "save_performance_report", lambda payload: (calls.append(payload["record"]) or real(payload)))
    result = offline.generate_ble_offline_report(_body(_rows()))
    assert result["ok"] and len(calls) == 3
    assert len(result["devices"]) == 2
    assert all(Path(item["json"]).is_file() for item in result["devices"])


def test_v2_secret_scrubbed_deeply():
    rows = _rows()
    rows[0]["config"]["nested"] = [{"authKey": "PRIVATE", "x": {"token": "PRIVATE"}}]
    record = offline.import_ble_record(_body(rows))["record"]
    assert "PRIVATE" not in json.dumps(record)


@pytest.mark.parametrize("failure", [None, "power", "stopped", "storage"])
def test_threshold_tables_only_show_performance_checks_without_changing_verdict(monkeypatch, tmp_path, failure):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    rows = _rows()
    if failure == "power":
        rows[2]["summary"]["txPowerVerified"] = False
    elif failure == "stopped":
        rows[2]["status"] = "stopped"
    elif failure == "storage":
        rows[-1]["summary"]["storageError"] = True
    result = offline.generate_ble_offline_report(_body(rows))
    assert result["evaluation"]["passed"] is (failure is None)
    for output, count in [(result, 4), *((child, 2) for child in result["devices"])]:
        payload = json.loads(Path(output["json"]).read_text(encoding="utf-8"))
        record = payload["record"]
        before = copy.deepcopy(record)
        section, markdown = reports._threshold_sections(record)
        assert section.count("<tr>") == count + 1
        for text in (section, "\n".join(markdown)):
            assert "总连接时长" in text and "连接失败率" in text
            assert all(name not in text for name in ("连接发射功率已验证", "脱机测试完整完成", "批次完整完成"))
        assert record == before
        assert "连接发射功率已验证" in json.dumps(record, ensure_ascii=False)
        for field in ("html", "markdown"):
            rendered = Path(output[field]).read_text(encoding="utf-8")
            assert "阈值判定明细" in rendered
            assert section in rendered if field == "html" else "\n".join(markdown) in rendered


@pytest.mark.parametrize("remove_index", [1, 2, 4, 5])
def test_v2_recovers_missing_samples_or_terminals_without_passing_any_child(remove_index):
    rows = _rows()
    rows.pop(remove_index)
    record = offline.import_ble_record(_body(rows))["record"]
    assert len(record["records"]) == 2
    assert not record["evaluation"]["passed"]
    assert not record["offline"]["complete"]
    assert all(not child["evaluation"]["passed"] for child in record["records"])


def test_v2_completed_batch_does_not_override_failed_child_or_failed_threshold():
    rows = _rows()
    rows[2]["status"] = "failed"
    record = offline.import_ble_record(_body(rows))["record"]
    assert record["offline"]["complete"]
    assert not record["evaluation"]["passed"]
    rows = _rows()
    rows[2]["summary"]["txPowerVerified"] = False
    assert not offline.import_ble_record(_body(rows))["record"]["evaluation"]["passed"]


@pytest.mark.parametrize("update", [{"version": 2.0}, {"format": "wrong"}, {"type": "bad"}, {"config": []},
                                  {"config": {"targets": ["same", "SAME"], "wifiDuringTest": "off"}}])
def test_v2_manifest_types_rejected(update):
    rows = _rows()
    rows[0].update(update)
    with pytest.raises(ProtocolError):
        offline.import_ble_record(_body(rows))


def test_v2_batch_storage_error_blocks_every_child_and_tail_after_result_rejected():
    rows = _rows()
    rows[-1]["summary"]["storageError"] = True
    record = offline.import_ble_record(_body(rows))["record"]
    assert all(not child["evaluation"]["passed"] for child in record["records"])
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": _body(_rows())["content"] + "{"})


def test_v2_interleaved_samples_stay_with_their_own_device():
    rows = _rows()
    rows[1]["metrics"]["totalMs"] = 11
    rows[3]["metrics"]["totalMs"] = 22
    rows[2], rows[3] = rows[3], rows[2]
    for index, event in enumerate(rows[1:], 1):
        event["eventIndex"] = index
    record = offline.import_ble_record(_body(rows))["record"]
    assert [child["events"][0]["metrics"]["totalMs"] for child in record["records"]] == [11, 22]
    assert record["evaluation"]["passed"]
