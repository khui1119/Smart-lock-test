"""Replay empty tamper readbacks and production BLE polling without hardware."""
import json
import subprocess
from pathlib import Path

import pytest
import ble_protocol
from test_ble_empty_query_results import run_judgement

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('data,category', [('1600','malformed-reply'),('160100','passed'),('160101','verification-mismatch')])
def test_tamper_readback_separates_empty_from_opposite_state(data,category):
    inner=ble_protocol.build_response(7,0,bytes.fromhex(data),b'')
    payload=ble_protocol.parse_response(inner,b'').as_dict()
    result=run_judgement("(() => {const steps=buildBleVerificationRequests({id:'config.alertsOff'},{buildRequest:caseId=>({caseId,cmd:'0x07'})});"
        f"steps[0].result={{ok:true,published:{{payload:{{command:'0x07'}}}},received:[{{payload:{json.dumps(payload)}}}]}};"
        "return judgeClosure(steps);})()")
    assert result['passed'] == (category == 'passed')
    if category != 'passed': assert result['resultCategory'] == category
    if data == '1600': assert '未返回状态值' in result['message']


def test_ble_polling_waits_for_value_and_obeys_stop():
    script=r'''
import fs from 'node:fs';import vm from 'node:vm';import assert from 'node:assert/strict';
import * as domain from './web/ble-domain.mjs';
const source=fs.readFileSync('web/app.js','utf8');
let calls=0,clock=0,stop=false;
const state={protocol:'ble',stopRequested:false};
const context=vm.createContext({...domain,state,Date:{now:()=>clock},
 setStatus:()=>{},sleep:async ms=>{clock+=ms;if(stop)state.stopRequested=true;},
 postJson:async()=>{calls++;return {ok:true,published:{payload:{command:'0x07'}},received:[{payload:{command:'0x07',status:'0x00',tlv:[{tag:'0x16',valueHex:calls===1?'':'00'}]}}]};},
 judgeResult:()=>({passed:true}),judgeVerificationData:()=>{throw Error('BLE used MQTT validation');},
 firstBlePayload:received=>received[0]?.payload,bleReplyPayloads:received=>received.map(x=>x.payload),
});
for(const name of ['judgeBleVerificationData','normalizeBleTag','normalizeHexText']){
 const start=source.indexOf(`function ${name}(`),end=source.indexOf('\nfunction ',start+1);vm.runInContext(source.slice(start,end),context);
}
const start=source.indexOf('async function runVerificationRequestWithPolling('),end=source.indexOf('\nasync function ',start+1);
vm.runInContext(source.slice(start,end),context);
const expression="runVerificationRequestWithPolling({request:{cmd:'0x07'},kind:'bleTlvEquals',expected:{tag:'0x16',valueHex:'00'},timeoutMs:3000,intervalMs:500})";
await vm.runInContext(expression,context);assert.equal(calls,2);
calls=0;clock=0;stop=true;await vm.runInContext(expression,context);assert.equal(calls,1);
'''
    result=subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    assert result.returncode == 0,result.stderr
