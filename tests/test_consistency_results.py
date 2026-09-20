from pathlib import Path
import json
import subprocess

from automation import reporting

ROOT = Path(__file__).resolve().parents[1]


def test_consistency_steps_and_report_share_protocol_evidence(tmp_path, monkeypatch):
    script = r'''
import assert from 'node:assert/strict';
import {consistencyRecord, consistencySummary, renderConsistencyDetail, formatConsistencyFlow} from './web/consistency-results.mjs';
const item = {id:'config.test',title:'测试 <script>',category:'配置',passed:false,steps:[
 {name:'MQTT 修改',protocol:'mqtt',passed:true,result:{published:{topic:'command/mock',payload:{cmd:'setConfig'}},received:[{topic:'reply/mock',payload:{code:'000000'},receivedAt:1789891318.698484,raw:'{"code":"000000"}',retain:false}],elapsedMs:167}},
 {name:'BLE 回查',protocol:'ble',passed:false,expected:1,actual:0,error:'值不符',result:{published:{payload:{rawHex:'55 AA 0F 09 00 00 00 30 07 02 00 02 00 07 C9'}},received:[{payload:{outerRawHex:'55 AA 0F 00 0B 00 00 00 30 07 00 03 00 02 01 01 06 CB',status:'0x00',businessLines:['锁声音：开启'],tlv:[{tag:'0x02',valueHex:'00'}]}}]}}
]};
const record=consistencyRecord(item,{uuid:'mock-device',modelId:'002'});
assert.equal(record.status,'失败');
assert.deepEqual(record.timeline.map(step=>step.kind),['mqtt','ble']);
const html=renderConsistencyDetail(item);
assert(html.includes('步骤 1'));assert(html.includes('步骤 2'));assert(html.includes('值不符'));
assert(!html.includes('<script>'));
assert.equal((html.match(/<pre/g)||[]).length,1);
const flow=formatConsistencyFlow(item);
assert(flow.includes('类型：MQTT 请求/回复'));
assert(flow.includes('接收数据（1 条，167 ms）'));
for(const field of ['receivedAt','raw','retain'])assert(flow.includes(field));
assert(flow.includes('完整发送帧: 55 AA 0F 09 00 00 00 30 07 02 00 02 00 07 C9'));
assert(flow.includes('完整返回帧: 55 AA 0F 00 0B 00 00 00 30 07 00 03 00 02 01 01 06 CB'));
assert(flow.includes('设备返回回查成功（status=0x00）；锁声音：开启'));
assert(flow.includes('────────────────────────────────────────'));
assert(!flow.includes('"businessLines"'));
assert(html.indexOf('setConfig') < html.indexOf('55 AA 0F 09 00 00 00 30 07 02 00 02 00 07 C9'));
assert.equal(consistencySummary([item,{passed:true},{resultCategory:'skipped'}]).failed,1);
assert.equal(consistencySummary([item,{passed:true},{resultCategory:'skipped'}]).skipped,1);
console.log(JSON.stringify(record));
'''
    result = subprocess.run(['node', '--input-type=module', '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True)
    record = json.loads(result.stdout)
    monkeypatch.setattr(reporting, 'REPORT_ROOT', tmp_path)
    exported = reporting.save_report({'protocol': 'consistency', 'suite': 'BLE/MQTT 一致性', 'records': [record]})
    assert Path(exported['json']).name.startswith('consistency_report_')
    payload = json.loads(Path(exported['json']).read_text(encoding='utf-8'))
    assert payload['summary']['failed'] == 1
    for key in ('html', 'markdown'):
        content = Path(exported[key]).read_text(encoding='utf-8')
        assert '步骤 1' in content and '步骤 2' in content
        assert 'setConfig' in content and '55 AA 0F 09 00 00 00 30 07 02 00 02 00 07 C9' in content and '55 AA 0F 00 0B 00 00 00 30 07 00 03 00 02 01 01 06 CB' in content
        assert 'BLE/MQTT 一致性' in content
        assert '值不符' in content
        assert '锁声音：开启' in content
        assert 'receivedAt' in content and 'retain' in content
