from pathlib import Path
import json
import subprocess

from automation import reporting

ROOT = Path(__file__).resolve().parents[1]


def test_consistency_steps_and_report_share_protocol_evidence(tmp_path, monkeypatch):
    script = r'''
import assert from 'node:assert/strict';
import {consistencyRecord, consistencySummary, renderConsistencyDetail} from './web/consistency-results.mjs';
const item = {id:'config.test',title:'测试 <script>',category:'配置',passed:false,steps:[
 {name:'MQTT 修改',protocol:'mqtt',passed:true,result:{published:{topic:'command/mock',payload:{cmd:'setConfig'}},received:[{topic:'reply/mock',payload:{code:'000000'}}]}},
 {name:'BLE 回查',protocol:'ble',passed:false,expected:1,actual:0,error:'值不符',result:{published:{payload:{rawHex:'55 AA 01'}},received:[{payload:{outerRawHex:'55 AA 02',status:'0x00',tlv:[{tag:'0x02',valueHex:'00'}]}}]}}
]};
const record=consistencyRecord(item,{uuid:'mock-device',modelId:'002'});
assert.equal(record.status,'失败');
assert.deepEqual(record.timeline.map(step=>step.kind),['mqtt','ble']);
const html=renderConsistencyDetail(item);
assert(html.includes('步骤 1'));assert(html.includes('步骤 2'));assert(html.includes('值不符'));
assert(!html.includes('<script>'));
assert(html.indexOf('setConfig') < html.indexOf('55 AA 01'));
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
        assert 'setConfig' in content and '55 AA 01' in content and '55 AA 02' in content
        assert 'BLE/MQTT 一致性' in content
        assert '值不符' in content
