"""Offline regression for shared workspace navigation and delayed catalogs."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_protocol_navigation_and_out_of_order_catalogs():
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const app=fs.readFileSync('web/app.js','utf8'),performance=fs.readFileSync('web/performance.mjs','utf8');
const state={protocol:'ble',bleSessionId:'connected',running:false,liveListenSessionId:'',protocolResults:{},records:[],executionLog:[]};
const noop=()=>{};
const fields=new Proxy({}, {get:(o,k)=>o[k] ||= {classList:{toggle:noop}}});
const pending=[];
const context=vm.createContext({state,fields,fetch:url=>new Promise(resolve=>pending.push({url,resolve})),
loadMqttCaseCatalog:async()=>{},loadBleCaseCatalog:async()=>{},
applyMqttCaseCatalog:()=>{state.cases=state.mqttSourceCases},applyBleCaseCatalog:()=>{state.cases=state.bleSourceCases},
updateBleUpgradeUi:noop,updateAutomationModeUi:noop,renderCases:noop,renderSummary:noop,renderDetail:noop,
renderExecutionLog:noop,setStatus:noop,updateBleConnectionUi:noop,suiteLabel:()=>state.protocol});
vm.runInContext(app.slice(app.indexOf('let caseLoadVersion'),app.indexOf('function applyBleCaseCatalog')),context);
vm.runInContext(app.slice(app.indexOf('async function switchProtocol'),app.indexOf('function activeSuite')),context);
(async()=>{
 const mqtt=vm.runInContext("switchProtocol('mqtt')",context);
 assert.equal(state.protocol,'mqtt');assert.equal(state.bleSessionId,'connected');
 const ble=vm.runInContext("switchProtocol('ble')",context);
 assert.equal(pending[0].url,'/api/presets');assert.equal(pending[1].url,'/api/ble/presets');
 pending[1].resolve({json:async()=>({cases:['ble-case']})});await ble;
 pending[0].resolve({json:async()=>({cases:['mqtt-case']})});await mqtt;
 assert.deepEqual(state.cases,['ble-case']);
 state.running=true;await vm.runInContext("switchProtocol('mqtt')",context);assert.equal(state.protocol,'ble');
 // Run both production click registrations in capture/bubble order.
 const listeners=[];const button={dataset:{workspace:'mqtt'},addEventListener:(_,fn,options)=>listeners.push({fn,capture:!!options?.capture})};
 context.fields={mqttTab:button,bleTab:{addEventListener:noop}};context.navButtons=[button];
 let workspace='ble';context.setWorkspace=value=>workspace=value;
 vm.runInContext(app.slice(app.indexOf('  [fields.mqttTab, fields.bleTab]'),app.indexOf('  fields.protocolSuite.addEventListener')),context);
 vm.runInContext(performance.slice(performance.indexOf('navButtons.forEach((button) => button.addEventListener'),performance.indexOf('function bindPerformanceTabs')),context);
 const event={defaultPrevented:false,preventDefault(){this.defaultPrevented=true}};
 listeners.sort((a,b)=>Number(b.capture)-Number(a.capture)).forEach(({fn})=>fn(event));
 assert.equal(workspace,'ble');assert.equal(event.defaultPrevented,true);
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr
