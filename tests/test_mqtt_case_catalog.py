import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_catalog(expression: str):
    module_uri = (ROOT / "web" / "mqtt-case-catalog.mjs").as_uri()
    script = f'import * as catalog from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def test_custom_workflow_requires_two_main_steps():
    valid = run_catalog(
        "catalog.validStoredCustomMqttCase({"
        "id:'custom.mqtt.flow',title:'闭环',caseType:'workflow',workflowSteps:["
        "{phase:'main',cmd:'insertPermission',expectedCode:'000000'},"
        "{phase:'main',cmd:'getPermission',expectedCode:'000000'}]})"
    )
    invalid = run_catalog(
        "catalog.validStoredCustomMqttCase({"
        "id:'custom.mqtt.flow',title:'闭环',caseType:'workflow',workflowSteps:["
        "{phase:'main',cmd:'insertPermission',expectedCode:'000000'}]})"
    )

    assert valid is True
    assert invalid is False


def test_custom_case_catalog_filters_invalid_records():
    catalog = run_catalog(
        "catalog.readMqttCaseCatalog({getItem:()=>JSON.stringify({cases:["
        "{id:'custom.mqtt.ok',title:'查询',cmd:'getConfig',expectedCode:'000000'},"
        "{id:'bad',title:'坏用例',cmd:'getConfig',expectedCode:'000000'}"
        "],hiddenCaseIds:['a','a','']})})"
    )

    assert [item["id"] for item in catalog["cases"]] == ["custom.mqtt.ok"]
    assert catalog["hiddenCaseIds"] == ["a"]


def test_ble_custom_case_normalizes_single_request_and_expected_reply():
    module_uri = (ROOT / "web" / "ble-case-catalog.mjs").as_uri()
    expression = (
        "catalog.normalizeBleCase({id:'custom.ble.nfc',title:'新增NFC',category:'NFC',"
        "command:'0x10',dataHex:'01 04 aa bb',expectedStatus:'0',expectedDataHex:'00 ff',"
        "requiredCapabilities:['credential.nfc'],suites:['protocol']})"
    )
    script = f'import * as catalog from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    record = json.loads(result.stdout)

    assert record["command"] == 0x10
    assert record["dataHex"] == "0104AABB"
    assert record["expectedStatus"] == "0x00"
    assert record["expectedDataHex"] == "00FF"
    assert record["requiredCapabilities"] == ["credential.nfc"]
