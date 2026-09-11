import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_ble_workflow(expression: str):
    module_uri = (ROOT / "web" / "ble-workflows.mjs").as_uri()
    script = f'import * as workflow from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def test_ble_expected_codes_are_centralized_by_case():
    values = run_ble_workflow("["
        "workflow.bleExpectedCodeForCase('restore.reboot'),"
        "workflow.bleExpectedCodeForCase('restore.factoryConfig'),"
        "workflow.bleExpectedCodeForCase('whitelist.addPassword'),"
        "workflow.bleExpectedCodeForCase('whitelist.addPassword.combined'),"
        "workflow.bleExpectedCodeForCase('whitelist.queryAllPasswords'),"
        "workflow.bleExpectedCodeForCase('whitelist.queryPasswordNotFound'),"
        "workflow.bleExpectedCodeForCase('access.queryPasswordRecords'),"
        "workflow.bleExpectedCodeForCase('whitelist.deletePassword'),"
        "workflow.bleExpectedCodeForCase('access.deleteRecords'),"
        "workflow.bleExpectedCodeForCase('config.soundOn')"
        "]")

    assert values == [
        "0x00",
        "0x00",
        "0x00|0x1F",
        "0x00|0x1F",
        "0x00|0x13|0x21",
        "0x00|0x13|0x21",
        "0x00|0x13|0x26",
        "0x00|0x13|0x21",
        "0x00|0x13|0x26",
        "",
    ]


def test_ble_password_preparation_uses_protocol_case_requests():
    preparation = run_ble_workflow(
        "workflow.buildBlePreparationRequests({id:'whitelist.updatePassword'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})})[0]"
    )

    assert preparation["request"] == {"caseId": "whitelist.addPassword"}
    assert preparation["acceptableCodes"] == ["0x00", "0x1E", "0x1F"]
    assert preparation["confirmation"]["request"] == {"caseId": "whitelist.queryPassword"}
    assert preparation["confirmation"]["expected"] == {"valueText": "123456"}


def test_ble_password_replacement_does_not_repeat_old_password_addition():
    preparation = run_ble_workflow(
        "workflow.buildBlePreparationRequests({id:'whitelist.replacePassword'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})})"
    )

    assert preparation == []


def test_ble_physical_preparation_and_cleanup_share_same_password_case():
    value = run_ble_workflow(
        "({prepare:workflow.buildBlePreparationRequests("
        "{id:'config.keyboardOn.physical',physicalScenario:'mqttPasswordDoor'},"
        "{presets:{'config.keyboardOn.physical':{physicalPasswords:['123456']}},buildRequest:(caseId)=>({caseId})}),"
        "restore:workflow.buildBleRestorationRequests("
        "{id:'config.keyboardOn.physical',physicalScenario:'mqttPasswordDoor'},"
        "{presets:{'config.keyboardOn.physical':{physicalPasswords:['123456']}},buildRequest:(caseId)=>({caseId})})})"
    )

    assert value["prepare"][0]["request"] == {"caseId": "whitelist.addPassword.physical"}
    assert value["restore"][0]["request"] == {"caseId": "whitelist.deletePassword.physical"}
    assert value["restore"][0]["acceptableCodes"] == ["0x00", "0x13", "0x21"]


def test_ble_verification_supports_protocol_alias_and_multi_step_closure():
    values = run_ble_workflow(
        "({alias:workflow.buildBleVerificationRequests({id:'alias.unlock'},"
        "{presets:{'alias.unlock':{protocolCaseId:'control.unlock'}},buildRequest:(caseId)=>({caseId})}),"
        "network:workflow.buildBleVerificationRequests({id:'net.configWifiMqtt'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})}),"
        "replace:workflow.buildBleVerificationRequests({id:'whitelist.replacePassword'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})})})"
    )

    assert [item["request"]["caseId"] for item in values["alias"]] == ["devInfo.queryLockStatus"]
    assert values["alias"][0]["timeoutMs"] == 12000
    assert values["alias"][0]["intervalMs"] == 2000
    assert [item["kind"] for item in values["network"]] == ["bleTlvContains"]
    assert values["network"][0]["label"] == "MQTT 连接成功后查询确认 WiFi/MQTT 配置"
    assert values["replace"][0]["request"] == {"caseId": "whitelist.queryReplacedPassword"}
    assert values["replace"][0]["expected"]["valueText"] == "135790"


def test_ble_advertise_verification_uses_requested_intervals():
    verification = run_ble_workflow(
        "workflow.buildBleVerificationRequests({id:'config.setBleAdvertise'},"
        "{presets:{},buildRequest:(caseId)=>({caseId}),bleAdvertiseMin:1234,bleAdvertiseMax:5678})[0]"
    )

    assert verification["request"] == {"caseId": "config.queryBleAdvertise"}
    assert verification["expected"]["valueHex"] == "D2042E16"


def test_ble_password_whitelist_limit_variants_have_query_closure():
    values = run_ble_workflow(
        "['effectiveTime','count','period','period2','period3','week','combined'].map((suffix)=>"
        "workflow.buildBleVerificationRequests({id:`whitelist.addPassword.${suffix}`},"
        "{presets:{},buildRequest:(caseId)=>({caseId})})[0])"
    )

    assert [item["request"]["caseId"] for item in values] == [
        "whitelist.addPassword.effectiveTime.query",
        "whitelist.addPassword.count.query",
        "whitelist.addPassword.period.query",
        "whitelist.addPassword.period2.query",
        "whitelist.addPassword.period3.query",
        "whitelist.addPassword.week.query",
        "whitelist.addPassword.combined.query",
    ]
    assert [item["expected"]["valueText"] for item in values] == [
        "246801",
        "246802",
        "246803",
        "246804",
        "246805",
        "246806",
        "246807",
    ]


def test_ble_wifi_scan_cases_do_not_duplicate_list_queries_or_restore_scan():
    value = run_ble_workflow(
        "({on:workflow.buildBleVerificationRequests({id:'wifi.scanOn'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})}),"
        "off:workflow.buildBleVerificationRequests({id:'wifi.scanOff'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})}),"
        "restore:workflow.buildBleRestorationRequests({id:'wifi.scanOff'},"
        "{presets:{},buildRequest:(caseId)=>({caseId})})})"
    )

    assert value == {"on": [], "off": [], "restore": []}


def test_ble_switch_cases_do_not_restore_the_opposite_state():
    restorations = run_ble_workflow(
        "['config.soundOff','config.autoUnlockOff','config.autoLockOff',"
        "'config.keyboardOff','config.alertsOff','wifi.scanOff'].map("
        "(id)=>workflow.buildBleRestorationRequests({id},"
        "{presets:{},buildRequest:(caseId)=>({caseId})}))"
    )

    assert restorations == [[], [], [], [], [], []]
