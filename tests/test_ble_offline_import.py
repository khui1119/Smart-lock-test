import json
from pathlib import Path

import pytest

from mqtt_protocol import ProtocolError
from automation import ble_offline_import as offline
from automation import performance_reporting as reports


def recording(test_type="timing", status="completed"):
    manifest = {"type": "manifest", "format": "bleperf", "version": 1, "id": "offline-test",
                "firmware": "ESP32_BLE_OFFLINE_TEST", "testType": test_type,
                "config": {"target": "TEST01", "scenario": "离线模拟", "samples": 1,
                           "txPowerDbm": 9, "wifiDuringTest": "off", "thresholds": {"maxFailureRate": 1}}}
    power = {"type": "tx-power", "id": manifest["id"], "eventIndex": 1, "scope": "connection",
             "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9, "success": True}
    sample = {"type": "sample", "id": manifest["id"], "eventIndex": 2, "sample": 1,
              "scanRssi": -55, "metrics": {"scanMs": 10, "connectMs": 20, "serviceMs": 30,
                                           "notifyMs": 5, "authMs": 10, "totalMs": 75}}
    result = {"type": "result", "id": manifest["id"], "eventIndex": 3, "status": status,
              "elapsedMs": 1000, "summary": {"requested": 1, "succeeded": 1, "failed": 0,
                                            "metrics": sample["metrics"], "averageMetrics": sample["metrics"],
                                            "querySucceeded": 1, "queryFailed": 0, "maxRttMs": 30,
                                            "disconnects": 0}}
    return [manifest, power, sample, result]


def encode(rows):
    return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"


@pytest.mark.parametrize("test_type", sorted(offline.TEST_TYPES))
def test_import_reuses_report_pipeline_for_every_mode(test_type, tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    record = offline.import_ble_record({"content": encode(recording(test_type))})["record"]
    assert record["evaluation"]["passed"]
    assert record["summary"]["txPowerVerified"]
    assert record["summary"]["rssiAverage"] == -55
    assert record["elapsedSeconds"] == 1
    result = reports.save_performance_report({"record": record})
    assert all(Path(result[key]).is_file() for key in ("html", "markdown", "json"))
    html = Path(result["html"]).read_text(encoding="utf-8")
    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    for text in (html, markdown):
        assert "脱机文件导入" not in text and "ESP32_BLE_OFFLINE_TEST" not in text
        assert "RSSI 方向" not in text and "请求连接发射功率" not in text
        assert "连接功率回读" not in text and "测试时 Wi-Fi" not in text
    assert "<h3>ESP32</h3>" not in html
    assert "### ESP32" not in markdown
    saved = json.loads(Path(result["json"]).read_text(encoding="utf-8"))["record"]
    assert saved["offline"]["firmware"] == "ESP32_BLE_OFFLINE_TEST"
    assert saved["summary"]["txPowerVerified"]
    if test_type == "timing":
        assert "每轮详细数据" in html and "0.07 s" in html
        assert "<h3>连接样本数</h3>" in html and "### 连接样本数" in markdown


@pytest.mark.parametrize("status", ["stopped", "failed"])
def test_stopped_and_failed_never_pass_even_with_good_metrics(status, tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    record = offline.import_ble_record({"content": encode(recording(status=status))})["record"]
    assert not record["evaluation"]["passed"]
    result = reports.save_performance_report({"record": record})
    saved = json.loads(Path(result["json"]).read_text(encoding="utf-8"))["record"]
    assert not saved["evaluation"]["passed"]
    assert saved["summary"]["recordStatus"] == status


@pytest.mark.parametrize("tail", ["", '{"type":"result"'])
def test_power_loss_recovers_prior_events_without_fake_completion(tail):
    content = encode(recording()[:-1]) + tail
    record = offline.import_ble_record({"content": content})["record"]
    assert len(record["events"]) == 2
    assert record["status"] == "interrupted"
    assert not record["offline"]["complete"]
    assert not record["evaluation"]["passed"]


def test_malformed_middle_mixed_sessions_and_duplicate_results_are_rejected():
    rows = recording()
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(rows[:2]) + "bad\n" + encode(rows[2:])})
    rows[2]["id"] = "other-run"
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(rows)})
    rows = recording()
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(rows + [rows[-1]])})
    rows[2]["eventIndex"] = 4
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(rows)})


def test_power_failure_and_storage_error_cannot_pass():
    rows = recording()
    rows[1]["success"] = False
    assert not offline.import_ble_record({"content": encode(rows)})["record"]["evaluation"]["passed"]
    rows = recording()
    rows[-1]["summary"]["storageError"] = True
    assert not offline.import_ble_record({"content": encode(rows)})["record"]["offline"]["complete"]


def test_storage_queue_loss_recovers_remaining_data_but_cannot_pass():
    rows = recording()
    rows.pop(2)
    record = offline.import_ble_record({"content": encode(rows)})["record"]
    assert len(record["events"]) == 2
    assert record["offline"]["missingEvents"]
    assert not record["offline"]["complete"]
    assert not record["evaluation"]["passed"]


def test_http_import_route_does_not_open_a_hardware_session():
    from types import SimpleNamespace
    from mqtt_visual_runner import Handler

    replies = []
    handler = SimpleNamespace(path="/api/performance/ble/import",
                              read_json=lambda: {"content": encode(recording())},
                              write_json=lambda payload, **kw: replies.append(payload))
    Handler.do_POST(handler)
    assert replies[0]["ok"]
    assert replies[0]["record"]["offline"]["complete"]


@pytest.mark.parametrize("status", ["completed", "stopped", "failed", "interrupted"])
def test_one_request_generates_offline_report_without_live_session(status, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mqtt_visual_runner import Handler

    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    rows = recording(status=status)
    if status == "interrupted":
        rows.pop()
    replies = []
    handler = SimpleNamespace(path="/api/performance/ble/offline-report",
                              read_json=lambda: {"content": encode(rows)},
                              write_json=lambda payload, **kw: replies.append(payload))
    Handler.do_POST(handler)
    result = replies[0]
    assert result["ok"] and result["scenario"] == "离线模拟"
    assert "record" not in result  # Large events need not be sent back to the browser.
    saved = json.loads(Path(result["json"]).read_text(encoding="utf-8"))["record"]
    assert saved["evaluation"]["passed"] == (status == "completed")
    assert result["evaluation"] == saved["evaluation"]
    assert all(Path(result[key]).is_file() for key in ("html", "markdown", "json"))


def test_bad_file_does_not_create_report(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    with pytest.raises(ProtocolError):
        offline.generate_ble_offline_report({"content": "{}"})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("path", ["/api/performance/ble/import", "/api/performance/ble/offline-report"])
def test_offline_http_body_limit_precedes_read(path):
    from types import SimpleNamespace
    from mqtt_visual_runner import Handler

    handler = SimpleNamespace(path=path, headers={"Content-Length": str(101 * 1024 * 1024)})
    with pytest.raises(ProtocolError, match="请求过大"):
        Handler.read_json(handler)
    assert handler.close_connection


def test_secrets_removed_at_all_depths_and_html_escaped(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    rows = recording()
    rows[0]["config"]["authKey"] = "PRIVATE_TEST_VALUE"
    rows[2]["nested"] = [{"authKeyHex": "PRIVATE_TEST_VALUE"}]
    rows[0]["config"]["scenario"] = '<script>alert("test")</script>'
    record = offline.import_ble_record({"content": encode(rows)})["record"]
    assert "PRIVATE_TEST_VALUE" not in json.dumps(record)
    result = reports.save_performance_report({"record": record})
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert '<script>alert("test")</script>' not in html


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"type":"manifest","format":"bleperf","version":99}'])
def test_invalid_file_rejected(content):
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": content})


def test_limits_and_numeric_validation(monkeypatch):
    rows = recording()
    rows[0]["config"]["thresholds"]["maxFailureRate"] = True
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(rows)})
    rows = recording()
    rows[1]["actualTxPowerDbm"] = float("nan")
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(rows)})
    monkeypatch.setattr(offline, "MAX_FILE_BYTES", 2)
    with pytest.raises(ProtocolError):
        offline.import_ble_record({"content": encode(recording())})


@pytest.mark.parametrize("scene", ['隔墙 5 米', '../CON.测试:/\\*?"<>|\n', '很长的测试场景' * 80])
def test_offline_report_names_use_safe_scene_and_do_not_overwrite(scene, tmp_path, monkeypatch):
    from urllib.parse import unquote

    monkeypatch.setattr(reports, "REPORT_ROOT", tmp_path)
    rows = recording()
    rows[0]["config"]["scenario"] = scene
    record = offline.import_ble_record({"content": encode(rows)})["record"]
    first = reports.save_performance_report({"record": record})
    original = Path(first["json"]).read_bytes()
    second = reports.save_performance_report({"record": record})
    assert first["json"] != second["json"]
    assert Path(first["json"]).read_bytes() == original
    for kind in ("json", "markdown", "html"):
        path = Path(first[kind])
        assert path.parent == tmp_path and path.is_file()
        assert len(path.name) < 100
        assert not any(c in path.name for c in '<>:"/\\|?*\n')
    assert unquote(first["viewUrl"]) == '/reports/' + Path(first["html"]).name
    if scene == '隔墙 5 米':
        assert Path(first["html"]).name.startswith('隔墙 5 米_')


def test_chinese_report_url_decodes_before_safe_file_lookup(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import mqtt_visual_runner as runner

    monkeypatch.setattr(runner, 'REPORT_ROOT', tmp_path)
    looked_up = []
    handler = SimpleNamespace(path='/reports/%E9%9A%94%E5%A2%99%205%E7%B1%B3.html',
                              serve_file=lambda root, name: looked_up.append((root, name)))
    runner.Handler.do_GET(handler)
    assert looked_up == [(tmp_path, '隔墙 5米.html')]
    errors = []
    runner.Handler.serve_file(SimpleNamespace(send_error=errors.append), tmp_path, '../outside.html')
    assert errors == [404]
