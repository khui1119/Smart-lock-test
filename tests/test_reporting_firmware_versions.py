import json

from automation import reporting


def get_config_record(data, *, code="000000", reply_cmd="getConfig"):
    return {
        "cmd": "getConfig",
        "sent": {"payload": {"cmd": "getConfig"}},
        "received": [{
            "payload": {
                "cmd": reply_cmd,
                "code": code,
                "data": data,
            },
        }],
    }


def test_extract_firmware_versions_from_query_config_records():
    records = [
        get_config_record({
            "sysInfo": {
                "version": "front-1.0.0",
                "subVersion1": "rear-2.0.0",
                "subVersion2": "wifi-3.0.0",
            },
        }),
        get_config_record({"version": "front-1.0.1"}),
    ]

    assert reporting.extract_firmware_versions(records) == {
        "version": "front-1.0.1",
        "subVersion1": "rear-2.0.0",
        "subVersion2": "wifi-3.0.0",
    }


def test_extract_firmware_versions_ignores_non_query_and_failed_replies():
    non_query = get_config_record({"version": "wrong-command"})
    non_query["sent"]["payload"]["cmd"] = "setConfig"
    records = [
        non_query,
        get_config_record({"version": "failed"}, code="100001"),
        get_config_record({"version": "wrong-reply"}, reply_cmd="setConfig"),
    ]

    assert reporting.extract_firmware_versions(records) == {
        "version": "",
        "subVersion1": "",
        "subVersion2": "",
    }


def test_save_report_persists_firmware_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(reporting, "REPORT_ROOT", tmp_path)
    result = reporting.save_report({
        "protocol": "mqtt",
        "records": [get_config_record({
            "sysInfo": {
                "version": "front-1",
                "subVersion1": "rear-2",
                "subVersion2": "wifi-3",
            },
        })],
    })

    payload = json.loads(tmp_path.joinpath(result["json"]).read_text(encoding="utf-8"))
    assert payload["firmwareVersions"] == {
        "version": "front-1",
        "subVersion1": "rear-2",
        "subVersion2": "wifi-3",
    }


def test_report_headers_show_three_firmware_versions():
    report = {
        "protocol": "mqtt",
        "records": [get_config_record({
            "sysInfo": {
                "version": "front-1",
                "subVersion1": "rear-2",
                "subVersion2": "wifi-3",
            },
        })],
    }

    markdown = reporting.render_markdown_report(report)
    rendered = reporting.render_html_report(report)

    for label, value in (
        ("前锁固件版本", "front-1"),
        ("后锁固件版本", "rear-2"),
        ("WiFi 固件版本", "wifi-3"),
    ):
        assert f"- {label}：{value}" in markdown
        assert f"<span>{label}：{value}</span>" in rendered


def test_001_report_headers_use_bluetooth_and_infineon_labels():
    record = get_config_record({
        "sysInfo": {
            "version": "L001_V11_2.3.4",
            "subVersion1": "vg001_v11_lock_touch_1.0.13",
            "subVersion2": "wifi-1.2.0",
        },
    })
    record["profileEvidence"] = {"profile": {"modelId": "001"}}
    report = {"protocol": "mqtt", "records": [record]}

    markdown = reporting.render_markdown_report(report)
    rendered = reporting.render_html_report(report)

    for label, value in (
        ("蓝牙固件版本", "L001_V11_2.3.4"),
        ("英飞凌固件版本", "vg001_v11_lock_touch_1.0.13"),
        ("WiFi 固件版本", "wifi-1.2.0"),
    ):
        assert f"- {label}：{value}" in markdown
        assert f"<span>{label}：{value}</span>" in rendered


def test_ble_report_headers_keep_empty_firmware_version_fields():
    report = {"protocol": "ble", "records": []}

    markdown = reporting.render_markdown_report(report)
    rendered = reporting.render_html_report(report)

    for label in ("前锁固件版本", "后锁固件版本", "WiFi 固件版本"):
        assert f"- {label}：\n" in markdown
        assert f"<span>{label}：</span>" in rendered


def test_extract_l002_firmware_versions_from_ble_version_queries():
    profile_evidence = {"profile": {"modelId": "002"}}
    records = []
    for case_id, tag, value in (
        ("devInfo.queryVersion", "0x02", "Debug_K002_V20_2.0.26"),
        ("devInfo.querySubVersion", "0x08", "L002_DB_V20_2.0.38"),
        ("devInfo.querySubVersion2", "0x09", "lock_wifi_1.1.20"),
    ):
        records.append({
            "caseId": case_id,
            "profileEvidence": profile_evidence,
            "received": [{
                "payload": {
                    "command": "0x01",
                    "status": "0x00",
                    "tlv": [{"tag": tag, "valueText": value}],
                },
            }],
        })

    assert reporting.extract_firmware_versions(records) == {
        "version": "Debug_K002_V20_2.0.26",
        "subVersion1": "L002_DB_V20_2.0.38",
        "subVersion2": "lock_wifi_1.1.20",
    }


def test_ble_non_version_query_does_not_fill_report_header():
    records = [{
        "caseId": "devInfo.queryAll",
        "profileEvidence": {"profile": {"modelId": "002"}},
        "received": [{
            "payload": {
                "command": "0x01",
                "status": "0x00",
                "tlv": [{"tag": "0x02", "valueText": "not-selected-version-query"}],
            },
        }],
    }]

    assert reporting.extract_firmware_versions(records) == {
        "version": "",
        "subVersion1": "",
        "subVersion2": "",
    }
