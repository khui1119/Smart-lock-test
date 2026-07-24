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


def test_strong_wifi_list_accepts_successful_parsed_device_reply():
    verdict = run_ble_domain(
        "domain.judgeBleWifiList('wifi.listStrong',"
        "{status:'0x00',wifiList:[{rssi:-29},{rssi:-60},{rssi:-71}]})"
    )

    assert verdict == {
        "passed": True,
        "code": "0x00",
        "message": "status=0x00，已解析 3 条 WiFi，其中 1 条 RSSI 低于 -60dBm",
    }


def test_strong_wifi_list_uses_strictly_below_threshold_for_notice():
    verdict = run_ble_domain(
        "domain.judgeBleWifiList('wifi.listStrong',"
        "{status:'0x00',wifiList:[{rssi:-29},{rssi:-60}]})"
    )

    assert verdict["passed"] is True
    assert verdict["message"] == "status=0x00，已解析 2 条 WiFi"


def test_wifi_list_still_fails_when_reply_cannot_be_parsed():
    verdict = run_ble_domain(
        "domain.judgeBleWifiList('wifi.listStrong',{status:'0x00'})"
    )

    assert verdict == {
        "passed": False,
        "code": "0x00",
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
