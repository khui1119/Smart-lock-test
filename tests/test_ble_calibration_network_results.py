"""User-provided 002 calibration frames and network acknowledgement regressions."""
import json
import subprocess
from pathlib import Path

import pytest
import ble_protocol as ble
from automation import ble_runtime, reporting
from automation.cases import BLE_PRESETS, list_ble_cases
from automation.device_profiles import load_device_profile_catalog
from test_ble_empty_query_results import run_judgement

ROOT = Path(__file__).resolve().parents[1]


def test_002_calibration_exact_frame_and_model_capability():
    preset = BLE_PRESETS['calibrate.autoLock']
    assert preset['dangerous']
    # The production transparent wrapper is selected by the runner defaults.
    built = ble_runtime.build_ble_message({'caseId':'calibrate.autoLock','modelId':'002'})
    assert built['payload']['rawHex'].replace(' ', '') == '55AA0F0900000030050200040003C9'
    catalog = load_device_profile_catalog(strict=True)
    for model in ('001','002','004_FP','K004'):
        profile = catalog.resolve_model(model).profile
        decision = catalog.evaluate_required_capabilities(profile, ['calibration.auto'])
        assert decision.allows_execution == (model == '002')
        assert ('calibrate.autoLock' in {c['id'] for c in list_ble_cases(model)}) == (model == '002')


@pytest.mark.parametrize('status,data,passed', [(0,'0400',True),(0x28,'0400',False),(0,'',False),(0,'0200',False)])
def test_calibration_confirmation_and_failure(status,data,passed):
    payload = {'command':'0x05','status':f'0x{status:02X}','dataHex':data}
    if passed:
        payload = ble.parse_outer_response('55AA0F000A0000003005000200040003CA').as_dict()
    result = run_judgement(f"(() => {{const result={{ok:true,received:[{{payload:{json.dumps(payload)}}}]}}; const reply=judgeResult(result,{{command:'0x05'}},'0x00');return reply.passed ? judgeBleCaseData({{id:'calibrate.autoLock'}},{{cmd:'0x05'}},result):reply;}})()")
    assert result['passed'] is passed


def outer(command, status=0, data=b''):
    inner=ble.build_response(command,status,data,b'')
    return ble.build_response(0x0F,0,ble.OUTER_P3_TRANSPARENT+inner,ble.HEADER_55AA)


@pytest.mark.parametrize('code',[4,5,6,7,0xF1])
def test_network_report_preserves_progress_and_never_calls_ack_connection_success(code):
    frames=[outer(0x17),outer(0x70,0,ble.tlv(1,code)),outer(0xFF,3)]
    payloads=[dict(ble.parse_outer_response(frame).as_dict(),outerRawHex=ble.bytes_to_hex(frame)) for frame in frames]
    record={'name':'配置 WiFi 和 MQTT','cmd':'0x17','sent':{'payload':{'rawHex':'CONFIG_TX'}},'received':[{'payload':p} for p in payloads]}
    rendered=reporting.render_ble_frame_exchange_text(record)
    assert '设备返回配置 WiFi 和 MQTT成功' not in rendered
    assert '设备已接收 WiFi/MQTT 配置' in rendered
    assert ble.decode_network_status(code)['text'] in rendered
    if code in (4,5,6): assert 'WiFi 已连接，MQTT 尚未连接成功' in rendered
    script=r'''
import fs from 'node:fs';import vm from 'node:vm';import * as domain from './web/ble-domain.mjs';
const source=fs.readFileSync('web/app.js','utf8');
const context=vm.createContext({...domain,formatBlePlain:()=>'',hexToBytes:s=>(s.match(/../g)||[]).map(x=>parseInt(x,16))});
for(const name of ['cleanBleActionLabel','bleReplyStatusFromFrame','bleFrameExchanges','bleStageReplyPayloads','bleReplyPayloads','flattenBleReceived']) {
 const start=source.indexOf(`function ${name}(`);const end=source.indexOf('\nfunction ',start+1);vm.runInContext(source.slice(start,end),context);
}
console.log(JSON.stringify(vm.runInContext('bleFrameExchanges('+fs.readFileSync(0,'utf8')+')',context)));
'''
    completed=subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,input=json.dumps(record),capture_output=True,text=True,encoding='utf-8',check=True)
    ui=json.loads(completed.stdout)[0]['replyMeaning']
    assert '设备返回配置 WiFi 和 MQTT成功' not in ui
    assert '设备已接收 WiFi/MQTT 配置' in ui
    assert ble.decode_network_status(code)['text'] in ui
