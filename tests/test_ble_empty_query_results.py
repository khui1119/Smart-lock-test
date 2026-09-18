"""Replay sanitized BLE replies through the production verdicts, without hardware."""

import json
import subprocess
from pathlib import Path

import pytest

import ble_protocol
from automation.cases import BLE_PRESETS
from automation.reporting import render_ble_frame_exchange_text


ROOT = Path(__file__).resolve().parents[1]


def run_judgement(expression):
    script = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import * as domain from './web/ble-domain.mjs';
import * as workflow from './web/ble-workflows.mjs';
import * as automationJudgement from './web/automation-judgement.mjs';
const context = vm.createContext({...domain, ...workflow, automationJudgement, state:{protocol:'ble'}});
const source = fs.readFileSync('web/app.js','utf8');
for (const name of ['judgeResult','normalizeBleStatus','expectedBleStatuses',
  'judgeBleCaseData','expectedBleTags','normalizeBleTag','firstBlePayload',
  'bleReplyPayloads','flattenBleReceived','judgeClosure','judgeBleVerificationData']) {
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
        "const steps = buildBleVerificationRequests({id},{buildRequest:caseId=>({caseId,cmd:'0x13'})});"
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
