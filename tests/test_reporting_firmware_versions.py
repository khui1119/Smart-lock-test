import json
from pathlib import Path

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
        assert f"- {label}：未读取" in markdown
        assert f"<span>{label}：未读取</span>" in rendered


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


def test_ble_firmware_summary_and_individual_subdevice_reads_render_in_all_formats(tmp_path):
    profile_evidence = {"profile": {"modelId": "002"}}
    record = {
        "caseId": "devInfo.queryFirmwareSummary",
        "profileEvidence": profile_evidence,
        "received": [{
            "payload": {
                "command": "0x01",
                "status": "0x00",
                "tlv": [
                    {"tag": "0x02", "valueText": "main-v2"},
                    {"tag": "0x08", "valueText": "rear-v8"},
                    {"tag": "0x09", "valueText": "wifi-v9"},
                ],
            },
        }],
    }
    expected = {"version": "main-v2", "subVersion1": "rear-v8", "subVersion2": "wifi-v9"}
    assert reporting.extract_firmware_versions([record]) == expected

    result = reporting.save_report({"protocol": "ble", "records": [record]}, tmp_path)
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    markdown = Path(result["markdown"]).read_text(encoding="utf-8")
    rendered = Path(result["html"]).read_text(encoding="utf-8")
    assert payload["firmwareVersions"] == expected
    for label, value in (("前锁固件版本", "main-v2"), ("后锁固件版本", "rear-v8"), ("WiFi 固件版本", "wifi-v9")):
        assert f"- {label}：{value}" in markdown
        assert f"<span>{label}：{value}</span>" in rendered


def test_ble_individual_main_and_subdevice_reads_can_be_mixed():
    records = [
        {
            "caseId": "devInfo.queryVersion",
            "profileEvidence": {"profile": {"modelId": "002"}},
            "received": [{"payload": {"command": "0x01", "status": "0x00", "tlv": [{"tag": "0x02", "valueText": "main"}]}}],
        },
        {
            "caseId": "devInfo.querySubVersion",
            "profileEvidence": {"profile": {"modelId": "002"}},
            "received": [{"payload": {"command": "0x01", "status": "0x00", "tlv": [{"tag": "0x08", "valueText": "rear"}]}}],
        },
        {
            "caseId": "devInfo.querySubVersion2",
            "profileEvidence": {"profile": {"modelId": "002"}},
            "received": [{"payload": {"command": "0x01", "status": "0x00", "tlv": [{"tag": "0x09", "valueText": "wifi"}]}}],
        },
    ]
    assert reporting.extract_firmware_versions(records) == {
        "version": "main", "subVersion1": "rear", "subVersion2": "wifi",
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


def test_grouped_ble_version_replies_are_saved_and_rendered(tmp_path):
    for model in ('001', '002', 'K004', '004_FP'):
        record = {
            'caseId': 'devInfo.queryVersion',
            'profileEvidence': {'profile': {'modelId': model}},
            'received': [{'阶段': '主请求回复', 'messages': [
                {'messages': [{'payload': {
                    'command': '0x01', 'status': '0x00',
                    'tlv': [{'tag': '0x02', 'valueHex': b'BLE-test-v1'.hex()}],
                }}]},
                {'payload': {'command': '0x01', 'status': '0x01',
                    'tlv': [{'tag': '0x02', 'valueText': 'failed-version'}]}},
                {'payload': {'command': '0x07', 'status': '0x00',
                    'tlv': [{'tag': '0x02', 'valueText': 'wrong-command'}]}},
            ]}],
        }
        result = reporting.save_report({'protocol': 'ble', 'records': [record]}, tmp_path / model)
        saved = json.loads(Path(result['json']).read_text(encoding='utf-8'))
        assert saved['firmwareVersions'] == {'version': 'BLE-test-v1', 'subVersion1': '', 'subVersion2': ''}
        label = reporting.firmware_version_labels(saved)['version']
        assert f'- {label}：BLE-test-v1' in Path(result['markdown']).read_text(encoding='utf-8')
        assert f'<span>{label}：BLE-test-v1</span>' in Path(result['html']).read_text(encoding='utf-8')


def test_004_fp_reports_only_show_bluetooth_firmware():
    for model in ('004_FP', 'K004_FP'):
        for transport in ('ble', 'mqtt'):
            report = {
                'protocol': transport,
                'records': [{'modelId': model}],
                'firmwareVersions': {'version': 'fp-v1', 'subVersion1': 'stale-rear', 'subVersion2': 'stale-wifi'},
            }
            assert reporting.firmware_version_labels(report) == {'version': '蓝牙固件版本'}
            for rendered in (reporting.render_markdown_report(report), reporting.render_html_report(report)):
                assert '蓝牙固件版本：fp-v1' in rendered
                for absent in ('后锁固件版本', 'WiFi 固件版本', 'stale-rear', 'stale-wifi'):
                    assert absent not in rendered


def test_imported_model_reports_actual_single_app_firmware(tmp_path):
    for model in ('VF105', 'NEW_MODEL'):
        record = get_config_record({'sys': {'appVersion': 'app-1.2.3'}})
        record['profileEvidence'] = {'modelId': model, 'source': 'manual'}
        result = reporting.save_report({'protocol': 'mqtt', 'records': [record]}, tmp_path / model)
        saved = json.loads(Path(result['json']).read_text(encoding='utf-8'))
        assert saved['firmwareVersionLabels'] == {'version': '固件版本'}
        assert saved['firmwareVersions']['version'] == 'app-1.2.3'
        for path in (result['markdown'], result['html']):
            rendered = Path(path).read_text(encoding='utf-8')
            assert '固件版本：app-1.2.3' in rendered
            assert all(label not in rendered for label in ('前锁固件', '后锁固件', 'WiFi 固件'))


def test_new_model_without_version_is_not_assumed_to_have_three_firmwares():
    report = {'records': [{'modelId': 'NEW_MODEL'}]}
    assert reporting.firmware_version_labels(report) == {'version': '固件版本'}
    assert '固件版本：未读取' in reporting.render_markdown_report(report)


def test_actual_version_takes_precedence_over_saved_summary():
    record = get_config_record({'sys': {'appVersion': 'actual'}})
    assert reporting.report_firmware_versions({'records': [record], 'firmwareVersions': {'version': 'stale'}})['version'] == 'actual'
    record['received'][0]['payload']['code'] = '100000'
    assert reporting.extract_firmware_versions([record])['version'] == ''


def test_unknown_model_multiple_firmwares_are_not_named_as_lock_parts():
    record = get_config_record({'version': 'main', 'subVersion1': 'child'})
    record['modelId'] = 'NEW_MODEL'
    assert reporting.firmware_version_labels({'records': [record]}) == {
        'version': '固件版本', 'subVersion1': '固件版本（subVersion1）'}
