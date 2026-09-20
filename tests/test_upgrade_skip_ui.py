"""Regression checks for skipped firmware upgrades and the shared run-bar layout."""

from pathlib import Path

from test_ble_empty_query_results import run_judgement


ROOT = Path(__file__).resolve().parents[1]


def test_same_version_upgrade_is_skipped_in_production_verdict():
    verdict = run_judgement(
        "judgeResult("
        "{ok:true,upgradeSkipped:true,currentVersion:'K002_V20_2.0.26'}, {}, '0x00')"
    )
    assert verdict["passed"] is False
    assert verdict["resultCategory"] == "skipped"


def test_run_status_occupies_a_full_row_below_run_controls():
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    run_status = styles.split(".run-status", 1)[1].split("}", 1)[0]
    assert "flex: 0 0 100%" in run_status
    assert "margin-left: 0" in run_status

def test_skipped_upgrade_records_and_summary_for_both_protocols():
    results = run_judgement("""(() => {
      buildSentSummary = sent => sent;
      buildReceivedSummary = received => received;
      buildMqttTimeline = () => [];
      maskBroker = value => value;
      expectedReplyTopic = () => '';
      deviceProfileManager = {evaluateCase: () => ({})};
      appendResultRecord = record => state.records.push(record);
      return ['ble','mqtt'].map(protocol => {
        state.protocol=protocol;state.records=[];
        const request={cmd:protocol==='ble'?'0xA4':'upgradeFirmware',expectedCode:protocol==='ble'?'0x00':'000000'};
        addRecord({id:'upgrade',title:'升级'},request,{payload:{}},{ok:true,upgradeSkipped:true,currentVersion:'2.0',mainRequestExecuted:false});
        const summary=summarizeResults(state.records);
        const record=state.records[0];
        addRecord({id:'upgrade'},request,{payload:{}},{ok:false,error:'failed',upgradeSkipped:true});
        return {record,summary,failure:state.records[1]};
      });
    })()""")
    for result in results:
        assert result['record']['status'] == '已跳过'
        assert result['record']['resultCategory'] == 'skipped'
        assert result['summary']['skipped'] == 1
        assert result['summary']['passed'] == 0
        assert result['record']['sent']['payload']['状态'] == '主请求未发送'
        assert result['failure']['status'] == '失败'


def test_mqtt_same_version_queries_snapshot_but_never_sends_upgrade():
    import subprocess
    script = r'''
import fs from 'node:fs';import vm from 'node:vm';import assert from 'node:assert/strict';import * as domain from './web/domain.mjs';
const source=fs.readFileSync('web/app.js','utf8');
const request={cmd:'upgradeFirmware',expectedUpgradeVersion:'2.0',upgradeVersionKey:'sysInfo.version'};
let queried=false,builds=0;
const context=vm.createContext({...domain,state:{protocol:'mqtt'},buildRequest:()=>({...request}),
 isSharedPhysicalCredentialCase:()=>false,isFirstSharedPhysicalCredentialConfigurationCase:()=>false,
 postJson:async url=>{assert.equal(url,'/api/build');builds++;return {ok:true,payload:{cmd:'upgradeFirmware'}};},
 buildPreparationRequests:()=>[{kind:'actionConfigSnapshot',actionName:'升级',request:{cmd:'getConfig'}}],
 executeMqttPreparationStep:async(prep,build,run,records)=>{queried=true;const r={...prep,built:{ok:true},result:{ok:true,received:[{payload:{data:{sysInfo:{version:'2.0'}}}}]}};records.push(r);return r;},
 judgeResult:()=>({passed:true}),judgeCaseData:()=>({passed:true}),firstReplyPayload:received=>received[0].payload,
 appendExecutionLog:()=>{},
});
const start=source.indexOf('async function executeCaseWithClosure(');const rest=source.slice(start);const end=rest.slice(1).search(/\n(?:async )?function /)+1;
vm.runInContext(rest.slice(0,end),context);
const out=await vm.runInContext("executeCaseWithClosure('upgradeFirmware.main',{}, {result:{}})",context);
assert(queried);assert.equal(builds,1);assert(out.result.upgradeSkipped);assert.equal(out.result.mainRequestExecuted,false);
assert.equal(out.result.preparations.length,1);
assert.equal(domain.mqttUpgradeSkipResult({...request,configBeforeAction:{sysInfo:{version:'1.0'}}}),null);
assert.equal(domain.mqttUpgradeSkipResult({...request,allowInvalid:true,configBeforeAction:{sysInfo:{version:'2.0'}}}),null);
'''
    completed = subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    assert completed.returncode == 0,completed.stderr
