"""Replay sanitized BLE replies through the production verdicts, without hardware."""

import json
import subprocess
from pathlib import Path

import pytest

import ble_protocol
from automation.cases import BLE_PRESETS
from automation import ble_runtime
from automation.reporting import render_ble_frame_exchange_text


ROOT = Path(__file__).resolve().parents[1]


def run_judgement(expression):
    script = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import * as domain from './web/ble-domain.mjs';
import * as common from './web/domain.mjs';
import * as workflow from './web/ble-workflows.mjs';
import * as diagnostics from './web/result-diagnostics.mjs';
import * as automationJudgement from './web/automation-judgement.mjs';
const context = vm.createContext({...common, ...domain, ...workflow, ...diagnostics, automationJudgement, state:{protocol:'ble'}});
const source = fs.readFileSync('web/app.js','utf8');
for (const name of ['judgeResult','normalizeBleStatus','expectedBleStatuses','normalizeHexText',
  'judgeBleCaseData','expectedBleTags','normalizeBleTag','firstBlePayload',
  'bleReplyPayloads','flattenBleReceived','judgeClosure','judgeBleVerificationData',
  'buildRequest','updateBleAdvertiseUi','judgePreparations','judgeRestorations',
  'judgeCaseData','addRecord','recordStatusClass','resultCodeLabel','isSuccessExpectedCode']) {
  const start = source.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`Missing production function ${name}`);
  const end = source.indexOf('\nfunction ',start + 1);
  vm.runInContext(source.slice(start,end < 0 ? undefined : end),context);
}
console.log(JSON.stringify(vm.runInContext(EXPRESSION,context)));
""".replace("EXPRESSION", json.dumps(expression))
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


def test_all_builtin_record_queries_accept_only_their_empty_result_codes():
    cases = {key: value["command"] for key, value in BLE_PRESETS.items()
             if value.get("command") in (0x13, 0x14)}
    cases.update({"whitelist.queryAll": 0x13, "whitelist.queryBluetooth": 0x13,
                  "access.queryBluetoothRecords": 0x14})
    codes = run_judgement(f"Object.fromEntries(Object.keys({json.dumps(cases)}).map(id => [id, bleExpectedCodeForCase(id)]))")
    for case_id, command in cases.items():
        assert codes[case_id] == ("0x00|0x13|0x21" if command == 0x13 else "0x00|0x13|0x26")


@pytest.mark.parametrize("status", ["0x00", "0x13", "0x21", "0x01", "0x03", "0x26"])
def test_fingerprint_query_verdict_and_message_preserve_actual_status(status):
    verdicts = run_judgement("(() => {"
        f"const payload = {{command:'0x13', status:{json.dumps(status)}, dataHex:'00 00 03 00'}};"
        "const result = {ok:true,received:[{payload}]};"
        "const reply = judgeResult(result,{command:'0x13'},bleExpectedCodeForCase('whitelist.queryFingerprint'));"
        "return {reply,data:reply.passed ? judgeBleCaseData({id:'whitelist.queryFingerprint'}, {cmd:'0x13'}, result) : null};"
        "})()")
    assert verdicts["reply"]["passed"] is (status in {"0x00", "0x13", "0x21"})
    if status in {"0x13", "0x21"}:
        assert verdicts["data"]["passed"] is True
        assert verdicts["data"]["code"] == status
        assert "按空结果处理" in verdicts["data"]["message"]
        assert "status=0x00" not in verdicts["data"]["message"]


def test_empty_reply_echo_is_not_evidence_that_credential_exists():
    results = run_judgement("['bleContainsHex','bleNotContainsHex'].map(kind => "
        "judgeBleVerificationPayloads([{command:'0x13',status:'0x21',dataHex:'313233343536'}],"
        "{cmd:'0x13'},kind,{valueText:'123456'}))")
    assert results[0]["passed"] is False
    assert results[1]["passed"] is True


def test_delete_query_closure_accepts_empty_fingerprint_and_whitelist_results():
    results = run_judgement("['whitelist.deleteFingerprint','whitelist.deleteAll'].map(id => {"
        "const steps = buildBleVerificationRequests({id},{testPasswords:{primary:'918273'},buildRequest:caseId=>({caseId,cmd:'0x13'})});"
        "steps[0].result = {ok:true,published:{payload:{command:'0x13'}},"
        "received:[{payload:{command:'0x13',status:'0x21',dataHex:'00 00 03 00'}}]};"
        "return judgeClosure(steps);})")
    assert all(result["passed"] for result in results)


def test_reported_binding_config_and_missing_tlv_failures_remain_failures():
    results = run_judgement("({"
        "binding:judgeResult({ok:true,received:[{payload:{command:'0x02',status:'0x01'}}]},"
        "{command:'0x02'},'0x00'),"
        "alerts:judgeBleCaseData({id:'config.queryAlerts',cmd:'0x07',matchData:[{tag:'0x14'}]},"
        "{cmd:'0x07'},{received:[{payload:{command:'0x07',status:'0x00',tlv:[]}}]}),"
        "advertise:judgeBleVerificationData({request:{cmd:'0x07'},kind:'bleTlvEquals',"
        "expected:{tag:'0x08',valueHex:'E803D007'},"
        "result:{received:[{payload:{command:'0x07',status:'0x00',tlv:[{tag:'0x08',valueHex:'EE 02 20 03'}]}}]}})"
        "})")
    assert all(result["passed"] is False for result in results.values())


@pytest.mark.parametrize("raw, empty", [
    ("55 AA 0F 00 0C 00 00 00 30 13 21 04 00 00 00 03 00 35 CC", True),
    ("55 AA 0F 00 0B 00 00 00 30 02 01 03 00 01 01 11 11 CB", False),
])
def test_report_frame_explanation_distinguishes_empty_query_from_device_error(raw, empty):
    payload = ble_protocol.parse_outer_response(raw).as_dict()
    payload["outerRawHex"] = raw
    rendered = render_ble_frame_exchange_text({
        "name": "测试查询", "sent": {"payload": {"rawHex": "01 02 00 05 00 06"}},
        "received": [{"payload": payload}],
    })
    assert ("按空结果处理" in rendered) is empty
    assert ("失败（status=0x01，数据包错误）" in rendered) is not empty


@pytest.mark.parametrize("case_id, expected", [
    ("bind.bindApp", "55AA0F20000000300219000101220206303030303034030C303030303031D85F77000001C6E0"),
    ("bind.unbindApp", "55AA0F1200000030020B00010120020630303030303429D2"),
    ("devInfo.queryBindStatus", "55AA0F0900000030010200050006C9"),
    ("config.queryAlerts", "55AA0F0900000030070200160013C9"),
])
def test_corrected_requests_match_user_verified_frames(case_id, expected):
    result = ble_runtime.build_ble_message({
        "caseId": case_id, "uuid": "000004", "bleBindingTargetSn": "000001",
        "ble": {"headerMode": "none"},
    })
    assert result["payload"]["rawHex"].replace(" ", "") == expected


@pytest.mark.parametrize("target", ["", "1", "00000G", "00000100", "00 001", 1])
def test_binding_rejects_invalid_target_before_sending(target):
    with pytest.raises(ble_protocol.ProtocolError, match="绑定目标 SN"):
        ble_runtime.build_ble_message({"caseId":"bind.bindApp", "uuid":"000004", "bleBindingTargetSn":target})


def test_binding_uses_session_sn_and_derives_each_target_mac(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "offline-test", SimpleNamespace(
        connection_metadata={"matchedDevice":{"sn":"000004"}}))
    request = {"caseId":"bind.bindApp", "sessionId":"offline-test", "uuid":"999999",
               "bleBindingTargetSn":"00abcd", "ble":{"headerMode":"none"}}
    preset = ble_runtime.ble_preset_for_request(request["caseId"], request)
    assert preset["tlv"][1]["valueHex"] == b"000004".hex().upper()
    assert preset["tlv"][2]["valueHex"] == (b"00ABCD" + bytes.fromhex("D85F7700ABCD")).hex().upper()
    assert BLE_PRESETS["bind.bindApp"]["tlv"] == [{"tag":1, "value":0x22}]
    request.update(caseId="bind.unbindApp", bleBindingTargetSn="")
    assert len(ble_runtime.ble_preset_for_request(request["caseId"], request)["tlv"]) == 2


def test_tamper_query_and_switch_closures_use_tag_16():
    raw = "55AA0F000B000000300700030016010013CB"
    payload = ble_protocol.parse_outer_response(raw).as_dict()
    assert "防拆报警：关闭" in payload["businessLines"]
    for case_id, value in [("config.alertsOff", "00"), ("config.alertsOn", "01")]:
        built = ble_runtime.build_ble_message({"caseId":case_id, "ble":{"headerMode":"none"}})
        assert built["payload"]["dataHex"] == f"16 01 {value}"
    results = run_judgement("['config.alertsOff','config.alertsOn'].map((id,index)=>{"
        "const steps=buildBleVerificationRequests({id},{buildRequest:caseId=>({caseId,cmd:'0x07'})});"
        "steps[0].result={ok:true,published:{payload:{command:'0x07'}},received:[{payload:"
        "{command:'0x07',status:'0x00',tlv:[{tag:'0x16',valueHex:index?'01':'00'}]}}]};"
        "return judgeClosure(steps);})")
    assert all(result["passed"] for result in results)


def test_binding_form_passes_target_and_connected_sn_without_affecting_unbind():
    result = run_judgement("(() => {"
        "globalThis.fields={bleBindingTargetSn:{value:'00abcd'},bleBindingTargetMac:{value:''},"
        "uuid:{value:'999999'},bleTimeout:{value:5}};"
        "globalThis.connectedBleDevice=()=>({sn:'000004'});"
        "globalThis.buildBleConfig=()=>({});globalThis.protocolMqttConnection=()=>({});"
        "globalThis.selectedCaseIds=()=>['bind.bindApp'];"
        "state.presets={'bind.bindApp':{command:2},'bind.unbindApp':{command:2}};"
        "updateBleAdvertiseUi();const mac=fields.bleBindingTargetMac.value;"
        "const bind=buildRequest('bind.bindApp');fields.bleBindingTargetSn.value='';"
        "const unbind=buildRequest('bind.unbindApp');"
        "let invalid=false;try{buildRequest('bind.bindApp')}catch{invalid=true}"
        "return {mac,bind,unbind,invalid};})()")
    assert result["mac"] == "D85F7700ABCD"
    assert result["bind"]["bleBindingTargetSn"] == "00ABCD"
    assert result["bind"]["uuid"] == "000004"
    assert "bleBindingTargetSn" not in result["unbind"]
    assert result["invalid"] is True


def test_empty_binding_parameters_are_skipped_for_both_selected_operations():
    values = run_judgement("['bind.bindApp','bind.unbindApp','devInfo.queryBindStatus'].map(id=>"
        "({missing:bleBindingInputIssue(id,''),invalid:bleBindingInputIssue(id,'00000Z'),"
        "valid:bleBindingInputIssue(id,'000001')}))")
    for value in values[:2]:
        assert "未填写" in value["missing"]
        assert "未发送设备命令" in value["invalid"]
        assert value["valid"] == ""
    assert values[2] == {"missing":"", "invalid":"", "valid":""}


@pytest.mark.parametrize("model_id, writable", [('001', True), ('002', True), ('K004', False), ('004_FP', False)])
def test_advertising_write_capability_does_not_disable_queries(monkeypatch, model_id, writable):
    from types import SimpleNamespace
    from automation.device_profiles import load_device_profile_catalog
    catalog = load_device_profile_catalog()
    # Use actual published manufacturer IDs so model aliases follow the same gate.
    profile = catalog.get_profile(model_id)
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, 'advertise-offline', SimpleNamespace(manufacturer_id=profile.manufacturer_id))
    for case_id, allowed in [('config.queryBleAdvertise',True),('config.setBleAdvertise',writable)]:
        decision = ble_runtime.ble_case_eligibility({'caseId':case_id,'sessionId':'advertise-offline'})
        assert decision['sendAllowed'] is allowed
        if not allowed:
            monkeypatch.setattr(ble_runtime, 'run_ble_visual_case', lambda _: pytest.fail('transport called'))
            result = ble_runtime.run_ble_visual_case_with_profile({'caseId':case_id,'sessionId':'advertise-offline'})
            assert result['sent'] is False
