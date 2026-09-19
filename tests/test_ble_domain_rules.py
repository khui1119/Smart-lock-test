import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_ble_domain(expression: str):
    module_uri = (ROOT / "web" / "ble-domain.mjs").as_uri()
    script = f'import * as domain from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def test_ble_case_capabilities_follow_automatically_detected_device_type():
    profiles = json.dumps(
        {
            "default": {"capabilities": ["resource.type2"]},
            "001": {"capabilities": ["resource.type2"]},
            "002": {"capabilities": ["resource.type2"]},
            "004_FP": {"capabilities": []},
        }
    )
    item = "{id:'resource.type2.full',requiredCapabilities:['resource.type2']}"

    assert run_ble_domain(
        f"domain.bleCaseSupportedForDevice({item},'L001',{profiles})"
    ) is True
    assert run_ble_domain(
        f"domain.bleCaseSupportedForDevice({item},'L002',{profiles})"
    ) is True
    assert run_ble_domain(
        f"domain.bleCaseSupportedForDevice({item},'K004_FP',{profiles})"
    ) is False


def test_wifi_list_accepts_successful_parsed_device_reply_without_rssi_statistics():
    verdict = run_ble_domain(
        "domain.judgeBleWifiList('wifi.list',"
        "{status:'0x00',wifiList:[{rssi:-29},{rssi:-60},{rssi:-71}]})"
    )

    assert verdict == {
        "passed": True,
        "code": "0x00",
        "message": "status=0x00，已解析 3 条 WiFi",
    }


def test_wifi_list_still_fails_when_reply_cannot_be_parsed():
    verdict = run_ble_domain(
        "domain.judgeBleWifiList('wifi.list',{status:'0x00'})"
    )

    assert verdict == {
        "passed": False,
        "code": "0x00",
        "resultCategory": "malformed-reply",
        "message": "WiFi 列表回复未完成解析",
    }


def test_ble_reply_selection_prefers_success_for_requested_command():
    payload = run_ble_domain(
        "domain.selectBleReplyPayload(["
        "{command:'0xFF',status:'0x03'},"
        "{command:'0x01',status:'0x00',dataHex:'0D050000000000'}"
        "],'0x01',['0x00'])"
    )

    assert payload == {
        "command": "0x01",
        "status": "0x00",
        "dataHex": "0D050000000000",
    }


def test_ble_whitelist_absence_status_ignores_echoed_query_credential():
    verdict = run_ble_domain(
        "domain.bleAbsenceStatusMeansMissing("
        "{command:'0x13',status:'0x21',dataHex:'0054455354505744303031'})"
    )

    assert verdict is True


def test_wifi_scan_off_verification_uses_matching_command_and_accepts_empty_list():
    verdict = run_ble_domain(
        "domain.judgeBleVerificationPayloads(["
        "{command:'0x19',status:'0x00',dataHex:'00'},"
        "{command:'0x1A',status:'0x00',wifiList:[]}"
        "],{command:0x1A},'bleWifiListEmpty',{})"
    )

    assert verdict == {"passed": True}


def test_replaced_password_verification_uses_matching_query_reply():
    verdict = run_ble_domain(
        "domain.judgeBleVerificationPayloads(["
        "{command:'0x18',status:'0x00',dataHex:''},"
        "{command:'0x13',status:'0x00',dataHex:'0006313335373930'}"
        "],{command:0x13},'bleContainsHex',{valueText:'135790'})"
    )

    assert verdict == {"passed": True}
